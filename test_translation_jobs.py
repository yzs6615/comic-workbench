import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from storage import Project
from translation_jobs import plan_translation, run_translation
from translation_provider import ModelConfig


class ScriptedTranslationEndpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        context = json.loads(body["messages"][-1]["content"])
        ids = context["target_ids"]
        self.server.targets.append(ids)
        try:
            texts = self.server.respond(ids)
            content = json.dumps({"translations": texts}, ensure_ascii=False)
            envelope = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                        "usage": self.server.usage}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(envelope).encode())
        except Exception as exc:
            self.server.fixture_errors.append(exc)
            self.send_error(500)

    def log_message(self, *args):
        pass


def translations(ids):
    return [{"id": key, "text": f"译文 {key}", "speaker": "", "listener": "",
             "lettering": {"tone": "平静", "style": "dialogue", "weight": "normal", "size_percent": 100,
                          "family": "ChillRoundF", "font_reason": "此句是平静的熟人对白。"}}
            for key in ids]


class TranslationJobsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chapter.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(self.project.close)
        self.first = self.project.add_page("1.png", b"fixture1").id
        self.second = self.project.add_page("2.png", b"fixture2").id
        self.mentor = self.line(self.first, "Good morning, boss.", "Jamie", "Kim")
        self.friend = self.line(self.second, "Nice work, boss.", "Kim", "Jamie")
        self.aside = self.line(self.second, "Come on.", "Kim", "Jamie")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedTranslationEndpoint)
        self.server.targets = []
        self.server.fixture_errors = []
        self.server.respond = translations
        self.server.usage = {"prompt_tokens": 40, "completion_tokens": 10}
        worker = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.config = ModelConfig(f"http://127.0.0.1:{self.server.server_port}", "scripted-test-model")
        self.progress = []

    def line(self, page, text, speaker, listener):
        bubble = self.project.add_bubble(page, [(0, 0), (10, 0), (0, 10)])
        bubble = replace(bubble, source=text, speaker=speaker, listener=listener)
        self.project.update_bubble(bubble)
        return bubble

    def plan(self, scope="chapter", selected=None, tier="standard", redo=False):
        return plan_translation(self.project, scope, selected.page_id if selected else self.first,
                                selected.id if selected else None, tier, "简体中文", redo)

    def execute(self, plan):
        record = run_translation(self.project, plan, self.config, self.progress.append)
        self.assertEqual(self.server.fixture_errors, [])
        self.assertEqual(record, self.project.translation_runs()[0])
        return record

    def test_missing_id_rolls_back_one_batch_then_retries_only_unfinished_page(self):
        def omit_one_on_second_page(ids):
            if self.friend.id in ids:
                time.sleep(0.02)
            return translations(ids[:-1] if self.friend.id in ids else ids)

        self.server.respond = omit_one_on_second_page
        run = self.execute(self.plan())
        self.assertEqual((run["status"], run["completed_count"], run["requests"]), ("partial", 1, 2))
        self.assertIn("遗漏", run["error"])
        self.assertEqual(self.project.bubbles(self.first)[0].translation, f"译文 {self.mentor.id}")
        self.assertTrue(all(not b.translation for b in self.project.bubbles(self.second)))
        self.assertEqual((run["input_tokens"], run["output_tokens"]), (80, 20))
        self.assertGreaterEqual(run["elapsed_ms"], 19)

        self.server.respond = translations
        retry = self.execute(self.plan())
        self.assertEqual((retry["status"], retry["skipped_count"], retry["completed_count"]), ("success", 1, 2))
        self.assertEqual((retry["input_tokens"], retry["output_tokens"]), (40, 10))
        self.assertEqual(self.server.targets, [[self.mentor.id], [self.friend.id, self.aside.id],
                                              [self.friend.id, self.aside.id]])
        self.assertEqual(len(self.progress), 3)

    def test_selected_redo_preserves_manual_confirmed_and_unselected(self):
        self.project.set_translation(self.mentor, "老师好。", "confirmed", "简体中文")
        edited = replace(self.aside, translation="快点啦。")
        self.project.update_bubble(edited)
        machine = self.project.set_translation(self.friend, "旧的草稿", "machine", "简体中文")
        self.assertFalse(self.plan(scope="selected", selected=self.mentor, redo=True).targets)
        self.assertFalse(self.plan(scope="selected", selected=edited, redo=True).targets)
        changed = replace(machine, listener="老师")
        self.project.update_bubble(changed)
        record = self.execute(self.plan(scope="selected", selected=changed, tier="fine", redo=True))
        self.assertEqual((self.server.targets, record["status"]), ([[machine.id]], "success"))
        self.assertEqual(self.project.bubbles(self.first)[0].translation, "老师好。")
        self.assertEqual([b.translation for b in self.project.bubbles(self.second)], [f"译文 {machine.id}", "快点啦。"])

    def test_failure_with_partial_usage_only_marks_missing_dimension_unknown(self):
        self.server.usage = {"prompt_tokens": 40}
        self.server.respond = lambda ids: []
        result = self.execute(self.plan("selected", self.mentor))
        self.assertEqual((result["status"], result["input_tokens"], result["output_tokens"]), ("failed", 40, None))
        self.assertEqual(self.project.bubbles(self.first)[0].translation, "")

    def _change_in_second_window(self, change):
        def respond(ids):
            # The HTTP request is still awaiting a reply while another editor commits its change.
            other = Project.open(self.path)
            try:
                change(other)
            finally:
                other.close()
            return translations(ids)
        self.server.respond = respond

    def test_role_edited_while_request_in_flight_discards_stale_translation(self):
        def update_listener(other):
            line = other.bubbles(self.first)[0]
            other.update_bubble(replace(line, listener="Head teacher"))
        self._change_in_second_window(update_listener)
        result = self.execute(self.plan("selected", self.mentor, "fine"))
        self.assertEqual((result["status"], result["completed_count"], result["requests"]), ("failed", 0, 1))
        self.assertIn("上下文", result["error"])
        line = self.project.bubbles(self.first)[0]
        self.assertEqual((line.listener, line.translation_state, line.translation), ("Head teacher", "empty", ""))

    def test_distant_plot_edited_during_fine_translation_is_rechecked(self):
        def update_plot(other):
            metadata = other.translation_metadata()
            other.save_translation_metadata({**metadata, "chapter_summary": "后文揭晓两人是亲兄弟。"})
        self._change_in_second_window(update_plot)
        result = self.execute(self.plan("selected", self.mentor, "fine"))
        self.assertEqual((result["status"], result["input_tokens"], result["output_tokens"]), ("failed", 40, 10))
        self.assertEqual(self.project.bubbles(self.first)[0].translation, "")

    def test_later_page_changed_after_preview_is_rejected_before_request(self):
        plan = self.plan("selected", self.mentor, "fine")
        self.project.update_bubble(replace(self.aside, source="He's your brother, after all."))
        result = self.execute(plan)
        self.assertEqual((result["status"], result["requests"], self.server.targets), ("failed", 0, []))
        self.assertEqual(self.project.bubbles(self.first)[0].translation, "")

    def test_manual_font_changed_during_request_is_protected(self):
        def change_font(other):
            line, = other.bubbles(self.first)
            other.update_bubble(replace(line, font_family="LXGW WenKai", font_size=32))
        self._change_in_second_window(change_font)
        result = self.execute(self.plan("selected", self.mentor))
        line, = self.project.bubbles(self.first)
        self.assertEqual((result["completed_count"], result["manual_font_count"], result["lettered_count"]), (1, 1, 0))
        self.assertEqual((line.font_source, line.font_family, line.font_size), ("manual", "LXGW WenKai", 32))
        self.assertEqual(self.project.get_translation_advice(line)["lettering"]["family"], "ChillRoundF")

    def test_model_word_emphasis_and_manual_clear_during_retranslation(self):
        def marked_words(ids):
            rows = translations(ids)
            for row in rows:
                row["text"] = "等等，先别走！"
                row["lettering"]["emphasis"] = [{"quote": "别走", "occurrence": 1}]
                row["lettering"].update(emphasis_cue="urgent", emphasis_rank=1)
            return rows
        self.server.respond = marked_words
        self.assertEqual(self.execute(self.plan("selected", self.mentor))["status"], "success")
        line, = self.project.bubbles(self.first)
        self.assertEqual((line.emphasis, line.emphasis_source, line.font_bold), (((4, 6),), "model", False))
        redo = self.plan("selected", line, redo=True)
        def clear_during_model_call(ids):
            editor = Project.open(self.path)
            try:
                editor.set_manual_emphasis(line, ())
            finally:
                editor.close()
            return marked_words(ids)
        self.server.respond = clear_during_model_call
        self.assertEqual(self.execute(redo)["status"], "success")
        protected, = self.project.bubbles(self.first)
        self.assertEqual((protected.emphasis, protected.emphasis_source), ((), "manual"))
        self.assertEqual(self.project.get_translation_advice(protected)["lettering"]["emphasis"], ((4, 6),))
        self.server.respond = marked_words
        released = self.project.allow_model_emphasis(protected)
        self.assertEqual(self.execute(self.plan("selected", released, redo=True))["status"], "success")
        self.assertEqual(self.project.bubbles(self.first)[0].emphasis, ((4, 6),))

    def test_archived_page_and_ranked_offline_replay(self):
        archive = Path(__file__).parent / "样例" / "WorkBuddy句内强调" / "WorkBuddy首次回复.json"
        rows = json.loads(archive.read_text(encoding="utf-8"))["translations"]
        self.assertEqual(sum(bool(row["lettering"]["emphasis"]) for row in rows), 14)
        page = self.project.add_page("replay.png", b"fixture").id
        lines = [self.line(page, "Archive replay", row["speaker"], row["listener"]) for row in rows]
        for row, line in zip(rows, lines):
            row["id"] = line.id
        self.server.respond = lambda ids: [r for r in rows if r["id"] in ids]
        self.assertEqual(self.execute(self.plan("page", lines[0]))["completed_count"], 14)
        self.assertFalse(any(b.emphasis for b in self.project.bubbles(page)))

        # Controlled stress test: all 14 candidates compete, with the strongest last.
        for i, row in enumerate(rows):
            row["lettering"].update(emphasis_cue="contrast", emphasis_rank=14-i)
        self.assertEqual(self.execute(self.plan("page", lines[0], redo=True))["completed_count"], 14)
        got = self.project.bubbles(page)
        self.assertEqual([b.id for b in got if b.emphasis], [b.id for b in lines[-2:]])

        redo = self.plan("selected", got[0], redo=True)
        self.assertEqual(self.execute(redo)["status"], "success")
        self.assertEqual([b.id for b in self.project.bubbles(page) if b.emphasis], [b.id for b in lines[-2:]])

        # Oversubscribed equal priorities must not turn reading order into priority.
        for row in rows:
            row["lettering"]["emphasis_rank"] = 1
        self.assertEqual(self.execute(self.plan("page", lines[0], redo=True))["status"], "success")
        self.assertFalse(any(b.emphasis for b in self.project.bubbles(page)))

    def test_cross_page_fine_batch_budgets_each_page_separately(self):
        def ranked(ids):
            rows = translations(ids)
            for row in rows:
                row["lettering"].update(emphasis=[{"quote":"译","occurrence":1}],
                                       emphasis_cue="correction", emphasis_rank=1 if row["id"] == self.aside.id else 2)
            return rows
        self.server.respond = ranked
        self.assertEqual(self.execute(self.plan("chapter", tier="fine"))["requests"], 1)
        self.assertEqual([b.id for b in self.project.bubbles(self.first) if b.emphasis], [self.mentor.id])
        self.assertEqual([b.id for b in self.project.bubbles(self.second) if b.emphasis], [self.aside.id])

    def test_split_page_reserves_capacity_and_retries_only_failed_batch(self):
        page = self.project.add_page("many.png", b"fixture").id
        lines = [self.line(page, "Spoken line.", "A", "B") for _ in range(27)]
        def ranked(ids):
            rows = translations(ids)
            for rank, row in enumerate(reversed(rows), 1):
                row["lettering"].update(emphasis=[{"quote": "译", "occurrence": 1}],
                                       emphasis_cue="contrast", emphasis_rank=rank)
            return rows
        self.server.respond = lambda ids: ranked(ids) if len(ids) == 24 else []
        self.assertEqual(self.execute(self.plan("page", lines[0]))["status"], "partial")
        first_batch = [b.id for b in self.project.bubbles(page) if b.emphasis]
        self.assertEqual(first_batch, [b.id for b in lines[20:24]])
        self.server.respond = ranked
        self.assertEqual(self.execute(self.plan("page", lines[0]))["completed_count"], 3)
        self.assertEqual([b.id for b in self.project.bubbles(page) if b.emphasis], [*first_batch, lines[-1].id])

    def test_missing_glyph_retains_font_and_saves_translation(self):
        def missing(ids):
            rows = translations(ids)
            rows[0]["text"] = "他说𠀀。"
            rows[0]["lettering"]["family"] = "ZCOOL KuaiLe"
            return rows
        self.server.respond = missing
        result = self.execute(self.plan("selected", self.mentor))
        line, = self.project.bubbles(self.first)
        self.assertEqual((line.translation, line.font_family), ("他说𠀀。", self.mentor.font_family))
        self.assertEqual((result["lettered_count"], result["uncovered_font_count"]), (0, 1))
        self.assertEqual(self.project.get_translation_advice(line)["lettering"]["family"], "ZCOOL KuaiLe")

    def test_concurrent_manual_translation_rolls_back_other_results_in_same_batch(self):
        def manual_edit(other):
            line = other.bubbles(self.second)[1]
            # Manual input without a target language is absent from the prompt.
            # The guarded database write must still notice the newer translation.
            other.update_bubble(replace(line, translation="刚刚人工改好。"))
        self._change_in_second_window(manual_edit)
        result = self.execute(self.plan(scope="page", selected=self.friend, tier="standard"))
        self.assertEqual((result["status"], result["completed_count"]), ("failed", 0))
        got = self.project.bubbles(self.second)
        self.assertEqual([(b.translation, b.translation_state) for b in got], [("", "empty"), ("刚刚人工改好。", "manual")])

    def test_model_doubts_about_machine_read_source_wait_for_the_user(self):
        machine = replace(self.mentor, source="大丈天ですか", source_origin="ocr")
        self.project.update_bubble(machine)
        typed = replace(self.friend, source="大丈天ですか")
        self.project.update_bubble(typed)

        def doubt_everything(ids):
            rows = translations(ids)
            for row in rows:
                row["source_check"] = {"quote": "大丈天", "fix": "大丈夫", "reason": "「大丈天」不成词。"}
            return rows

        self.server.respond = doubt_everything
        run = self.execute(self.plan())
        self.assertEqual((run["status"], run["source_check_count"]), ("success", 1))
        first, = self.project.bubbles(self.first)
        self.assertEqual((first.source, first.source_origin), ("大丈天ですか", "ocr"))
        self.assertEqual(self.project.source_check(first),
                         {"quote": "大丈天", "fix": "大丈夫", "reason": "「大丈天」不成词。"})
        # Typed-in source text is the user's own, and a quote missing from the source is no doubt.
        self.assertTrue(all(self.project.source_check(b) is None for b in self.project.bubbles(self.second)))
        self.assertEqual(self.project.source_check_places(), [(self.first, self.mentor.id)])
        # A redone translation without a doubt clears the old one.
        self.server.respond = translations
        self.execute(self.plan(scope="page", selected=first, redo=True))
        self.assertEqual(self.project.source_check_places(), [])
