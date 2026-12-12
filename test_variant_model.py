import json
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path

from storage import Bubble, Project
from test_translation_provider import Endpoint, choice
from translation_provider import ModelConfig, ModelError
from variant_model import build_short_request, get_short, parse_short, review_short


class ShortTranslationTests(unittest.TestCase):
    def test_review_flags_directional_project_terms_and_complete_number_tokens(self):
        bubble = Bubble(1, 1, [], speaker="Mia", listener="Vale", translation_language="zh-Hans")
        metadata = {"reference_language": "zh-Hans", "relationships": [
            {"speaker": "Mia", "listener": "Vale", "address": "主管"},
            {"speaker": "Vale", "listener": "Mia", "address": "小妹"},
            {"speaker": "Mia", "listener": "Jo", "address": "哥"}],
            "glossary": [{"source": "cord", "target": "牵线"}, {"source": "switch", "target": "PLAY"}]}
        full = "主管，小妹说哥得在１点10分拉牵线，PLAYER 到 1 号门。"
        short = "10点1分到10号门。"
        notes = review_short(full, short, bubble, metadata)
        combined = "\n".join(notes)
        for item in ("「主管」", "「牵线」", "「1点10分」", "「10点1分」", "「1」", "「10」"):
            self.assertIn(item, combined)
        for absent in ("小妹", "「哥」", "PLAY"):
            self.assertNotIn(absent, combined)
        self.assertEqual(review_short(full, full, bubble, metadata), [])
        self.assertEqual(review_short("1:10 拉牵线。", "１：１０拉牵线", bubble, metadata), [])
        self.assertEqual(review_short("主管牵线。", "您来办。", replace(bubble, translation_language="ja"), metadata), [])
        self.assertEqual(review_short("等10分钟。", "等十分钟。", bubble, metadata),
                         ["两版数字或时间写法有差异（「10」），请核对数值及单位；等义写法可保留。"])

    def test_friend_supervisor_and_next_page_setup_reach_both_requests(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Project.create(Path(temp) / "chapter.comicproj")
            try:
                first = project.add_page("1.png", b"page1")
                last = project.add_page("2.png", b"page2")
                def add(page, source, speaker, listener, translated):
                    bubble = project.add_bubble(page.id, [(0, 0), (10, 0), (0, 10)])
                    project.update_bubble(replace(bubble, source=source, speaker=speaker, listener=listener))
                    return project.set_translation(project.bubbles(page.id)[-1], translated, "confirmed", "zh-Hans")
                friend = add(first, "Pull a few strings?", "Mia", "Jo", "你能帮着牵几根线吗？")
                manager = add(first, "Pull a few strings?", "Mia", "Vale", "主管，您能帮着牵几根线吗？")
                reveal = add(last, "A real cord! That's how you moved the curtain.", "Jo", "Mia",
                             "原来你说的是幕布的牵线！")
                relations = [{"speaker": "Mia", "listener": "Jo", "relationship": "多年的好友", "address": "你"},
                             {"speaker": "Mia", "listener": "Vale", "relationship": "试岗员工对主管", "address": "您"}]
                project.save_translation_metadata({
                    "reference_language": "zh-Hans", "synopsis": "剧院义演", "chapter_summary": "最后一页揭开幕布机关。",
                    "relationships": relations, "characters": [{"name": "Mia", "voice": "故作轻松"}],
                    "glossary": [{"source": "cord", "target": "牵线"}]})
                for target in (friend, manager):
                    messages = build_short_request(project, target, target.translation)
                    prompt = messages[0]["content"]
                    content = json.loads(messages[1]["content"])
                    self.assertIn("不提前解释谜底", prompt)
                    self.assertIn("原样返回完整稿", prompt)
                    self.assertEqual(content["target"]["full"], target.translation)
                    self.assertEqual(content["target"]["listener"], target.listener)
                    self.assertEqual(content["target"]["speaker"], "Mia")
                    self.assertEqual(content["relationships"], relations)
                    self.assertEqual(content["dialogue"][-1]["source"], reveal.source)
                    self.assertEqual(content["dialogue"][-1]["reference_translation"], reveal.translation)
                    self.assertEqual(content["glossary"][0]["target"], "牵线")
                    self.assertEqual(content["target_language"], "zh-Hans")
                self.assertEqual(project.bubbles(first.id), [friend, manager])
                with self.assertRaises(ModelError):
                    build_short_request(project, friend, " ")
            finally:
                project.close()

    def test_strict_json_contract_including_exact_full_text(self):
        self.assertEqual(parse_short('{"short":"您先请。"}'), "您先请。")
        self.assertEqual(parse_short('```json\n{"short":"您先请。"}\n```'), "您先请。")
        for bad in (None, '{"short":123}', '{"short":" "}', '{"short":"甲","extra":"乙"}', '["短"]',
                    '{"short":"甲","short":"乙"}', '{"short":"甲"} 以下为理由', json.dumps({"short": "\ud800"}), '好的。'):
            with self.subTest(bad=bad), self.assertRaises(ModelError):
                parse_short(bad)

    def test_short_request_real_http_roundtrip_and_truncated_reply(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        server.calls = []
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            config = ModelConfig(f"http://127.0.0.1:{server.server_port}", "local", "local-test")
            messages = [{"role": "user", "content": "含前后文的测试"}]
            server.reply = choice({"short": "您过目。"})
            self.assertEqual(get_short(config, messages), "您过目。")
            self.assertEqual(server.calls[0][0], "/v1/chat/completions")
            self.assertEqual(server.calls[0][2]["messages"], messages)
            server.reply = choice({"short": "您"}, finish_reason="length")
            with self.assertRaisesRegex(ModelError, "截断"):
                get_short(config, messages)
        finally:
            server.shutdown()
            worker.join()
            server.server_close()
