import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from translation_provider import ModelConfig, ModelError, complete, decode_model_reply, decode_translations


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, self.headers.get("Authorization"), json.loads(raw)))
        status, payload, headers = self.server.reply
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass


def choice(content, *, usage=None, finish_reason="stop", refusal=None):
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    payload = {
        "choices": [{"message": {"content": content, "refusal": refusal}, "finish_reason": finish_reason}],
        "usage": usage,
    }
    return 200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), {}


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        cls.thread = threading.Thread(target=cls.server.serve_forever, args=(0.01,), daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.server.calls = []
        self.config = ModelConfig(self.base, "local-chat", "test-secret")
        self.messages = [{"role": "user", "content": "第 1、2 句对白。"}]
        self.advice = {"speaker": "Kai", "listener": "Chief",
                       "lettering": {"tone": "客气", "style": "serif", "weight": "normal", "size_percent": 100,
                                     "family": "Noto Serif CJK SC", "font_reason": "正式问候使用端正的宋体。"}}
        self.sample = {"translations": [{"id": 2, "text": " 您先请。 ", **self.advice},
                                        {"id": 1, "text": "回见！", **self.advice, "listener": ""}]}

    def test_http_request_and_utf8_translations_by_id(self):
        self.server.reply = choice(self.sample, usage={"prompt_tokens": 19, "completion_tokens": 7})
        result = complete(self.config, self.messages, [1, 2])
        self.assertEqual(result.texts, {1: "回见！", 2: "您先请。"})
        self.assertEqual(result.details, {2: self.advice, 1: {**self.advice, "listener": ""}})
        self.assertEqual((result.input_tokens, result.output_tokens), (19, 7))
        self.assertEqual(self.server.calls, [("/v1/chat/completions", "Bearer test-secret",
                          {"model": "local-chat", "messages": self.messages, "stream": False})])
        self.assertNotIn("test-secret", repr(self.config))

    def test_full_endpoint_fenced_json_and_missing_usage(self):
        self.server.reply = choice("```json\n" + json.dumps(self.sample) + "\n```", usage={"completion_tokens": -1})
        result = complete(ModelConfig(self.base + "/local/v1/chat/completions", "test"), self.messages, [2, 1])
        self.assertEqual(self.server.calls[0][:2], ("/local/v1/chat/completions", None))
        self.assertEqual((result.input_tokens, result.output_tokens), (None, None))

    def test_new_response_checks_roles_and_each_lettering_field(self):
        original = self.sample["translations"][0]
        for key, value in [("speaker", None), ("listener", 2), ("lettering", []),
                           ("tone", " "), ("style", ["display"]), ("weight", "light"),
                           ("size_percent", 79), ("size_percent", 126), ("size_percent", True),
                           ("family", None), ("family", "../external.ttf"), ("family", " Noto Serif CJK SC"),
                           ("font_reason", " ")]:
            with self.subTest(key=key, value=value):
                if key in original:
                    malformed = {**original, key: value}
                else:
                    malformed = {**original, "lettering": {**original["lettering"], key: value}}
                self.server.reply = choice({"translations": [malformed]}, usage={"completion_tokens": 29})
                with self.assertRaisesRegex(ModelError, key) as error:
                    complete(self.config, self.messages, [2])
                self.assertEqual(error.exception.output_tokens, 29)
        for size in (80, 125):
            row = {**original, "lettering": {**original["lettering"], "size_percent": size}}
            reply = decode_model_reply(json.dumps({"translations": [row]}), [2])
            self.assertEqual(reply.details[2]["lettering"]["size_percent"], size)

    def test_source_check_is_optional_and_a_malformed_one_is_dropped(self):
        original = self.sample["translations"][0]
        good = {"quote": " 大丈天 ", "fix": "大丈夫", "reason": "「大丈天」不成词。"}
        reply = decode_model_reply(json.dumps({"translations": [{**original, "source_check": good}]}), [2])
        self.assertEqual(reply.details[2]["source_check"],
                         {"quote": "大丈天", "fix": "大丈夫", "reason": "「大丈天」不成词。"})
        plain = decode_model_reply(json.dumps({"translations": [original]}), [2])
        self.assertNotIn("source_check", plain.details[2])
        for bad in (None, "大丈夫", [], {"quote": "", "fix": "x", "reason": ""},
                    {"quote": "同じ", "fix": "同じ", "reason": ""}, {"quote": "a", "fix": 1, "reason": ""},
                    {"quote": "あ" * 41, "fix": "い", "reason": ""}, {"fix": "い", "reason": ""}):
            with self.subTest(bad=bad):
                row = {**original, "source_check": bad}
                reply = decode_model_reply(json.dumps({"translations": [row]}), [2])
                self.assertEqual(reply.texts[2], original["text"].strip())
                self.assertNotIn("source_check", reply.details[2])

    def test_normal_api_rejects_font_outside_target_language_catalog(self):
        self.server.reply = choice(self.sample)
        with self.assertRaisesRegex(ModelError, "family"):
            complete(self.config, self.messages, [1, 2], language="ja")

    def test_chinese_comic_can_select_western_type_for_latin_sound_effect(self):
        row = self.sample["translations"][0]
        row["text"] = "BANG!"
        row["lettering"] = {**row["lettering"], "style": "display", "family": "Bangers"}
        self.server.reply = choice({"translations": [row]})
        self.assertEqual(complete(self.config, self.messages, [2], language="zh-Hans").details[2]["lettering"]["family"],
                         "Bangers")

    def test_archived_text_only_reply_can_still_be_read(self):
        archived = json.dumps({"translations": [{"id": 1, "text": "回见！"}]})
        self.assertEqual(decode_translations(archived, [1]), {1: "回见！"})
        with self.assertRaisesRegex(ModelError, "speaker"):
            decode_model_reply(archived, [1])

    def test_invalid_or_partial_payload_never_returns_translations(self):
        for invalid in [
            {"translations": [{"id": 1, "text": "只返回一条"}]},
            {"translations": [{"id": 1, "text": "重复"}, {"id": 1, "text": "两次"}]},
            {"translations": [{"id": 1, "text": "甲"}, {"id": 3, "text": "乙"}]},
            {"translations": [{"id": True, "text": "甲"}, {"id": 2, "text": "乙"}]},
            {"translations": [{"id": 1, "text": "甲"}, {"id": 2, "text": "  "}]},
            {"translations": ["错误结构"]}, {"result": "无列表"}, "内容不是JSON",
        ]:
            with self.subTest(invalid=invalid):
                self.server.reply = choice(invalid, usage={"prompt_tokens": 33})
                with self.assertRaises(ModelError) as error:
                    complete(self.config, self.messages, [1, 2])
                self.assertEqual(error.exception.input_tokens, 33)

    def test_refusal_truncation_and_raw_http_error_redaction(self):
        for kind, reply, message in [
            ("refusal", choice(None, refusal="secret reasoning"), "拒绝"),
            ("policy", choice(None, finish_reason="content_filter"), "拒绝"),
            ("truncated", choice(self.sample, finish_reason="length"), "截断"),
            ("capacity", (400, b'{"error":{"code":"context_length_exceeded","debug":"test-secret"}}', {}), "上下文"),
            ("auth", (401, b"test-secret", {}), "401"),
            ("ratelimit", (429, b"test-secret", {}), "429"),
            ("gateway", (200, b"<html>test-secret</html>", {}), "格式"),
        ]:
            with self.subTest(kind=kind):
                self.server.reply = reply
                before = len(self.server.calls)
                with self.assertRaisesRegex(ModelError, message) as error:
                    complete(self.config, self.messages, [1])
                self.assertNotIn("secret", str(error.exception))
                self.assertEqual(len(self.server.calls), before + 1)

    def test_redirect_is_not_followed(self):
        self.server.reply = 307, b"test-secret", {"Location": self.base + "/new"}
        with self.assertRaisesRegex(ModelError, "重定向"):
            complete(self.config, self.messages, [1])
        self.assertEqual(len(self.server.calls), 1)

    def test_invalid_destinations_and_ids_rejected_before_sending(self):
        for url in ("http://example.com", self.base + "?token=test-secret",
                    self.base.replace("://", "://admin:test-secret@"), self.base + "#not-secret",
                    "file:///test", "https://example.com:123456", "https://", "http://localhost:0"):
            with self.subTest(url=url), self.assertRaises(ModelError) as error:
                complete(ModelConfig(url, "local"), self.messages, [1])
            self.assertNotIn("test-secret", str(error.exception))
        for ids in ([], [True], [0], [1, 1]):
            with self.subTest(ids=ids), self.assertRaises(ModelError):
                complete(self.config, self.messages, ids)
        self.assertEqual(self.server.calls, [])
