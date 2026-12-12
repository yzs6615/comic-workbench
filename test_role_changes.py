import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from page_edits import store_prepared_page
from preprocessing import PreparedPage
from role_changes import confirm_roles, pending_roles, plan_role_translation
from storage import Project
from translation_jobs import plan_translation, run_translation
from translation_provider import ModelConfig, ModelReply


class RoleChangesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "排练室.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(lambda: self.project.close())
        self.page = self.project.add_page("p.png", b"test").id
        self.config = ModelConfig("", "离线协议测试")

    def line(self, state="machine", language="zh-Hans"):
        bubble = self.project.add_bubble(self.page, [(10, 10), (10, 240), (200, 240)])
        bubble = replace(bubble, source="May I take this?", speaker="米娅", listener="阿乔")
        self.project.update_bubble(bubble)
        return self.project.set_translation(bubble, "我拿走啦？", state, language)

    def reply(self, plan, *, listener="店长"):
        details = {key: dict(speaker="米娅", listener=listener, lettering=dict(
            tone="拘谨", style="serif", family="Noto Serif CJK SC", weight="normal",
            font_reason="见店长时客气问询。", size_percent=100)) for key in plan.targets}
        return ModelReply({key: "请问，我可以拿走吗？" for key in plan.targets}, None, None, details)

    def plan(self, changed):
        return plan_role_translation(self.project, changed, "fine", "zh-Hans")

    def run_plan(self, plan, reply):
        return run_translation(self.project, plan, self.config, lambda _: None,
                               desktop_replies={plan.requests[0].ids[0]: reply})

    def test_only_changed_same_language_machine_text_is_retranslated(self):
        machine, manual, confirmed, untouched, english = (
            self.line(), self.line("manual"), self.line("confirmed"), self.line(), self.line(language="en"))
        initial = [machine, manual, confirmed, untouched, english]
        for bubble, custom in [(machine, True), (manual, False)]:
            self.project.save_short_variant(bubble, "拿走啦？", manual=custom,
                                            expected=self.project.translation_variants(bubble))
        edited = confirm_roles(self.project, initial,
                               {b.id: ("米娅", "店长") for b in (machine, manual, confirmed, english)})
        plan = self.plan(edited)
        self.assertEqual(list(plan.targets), [machine.id])
        self.assertEqual(plan.skipped, 3)
        self.assertEqual(json.loads(plan.requests[0].messages[-1]["content"])["target_ids"], [machine.id])
        record = self.run_plan(plan, self.reply(plan))
        self.assertEqual((record["status"], record["completed_count"]), ("success", 1))
        updated = self.project.bubbles(self.page)
        self.assertEqual(updated[0].font_family, "Noto Serif CJK SC")
        self.assertEqual(self.project.get_translation_advice(updated[0])["lettering"]["tone"], "拘谨")
        for index in (1, 2, 4):
            self.assertEqual(updated[index], replace(initial[index], listener="店长"))
        for bubble in updated[:2]:
            candidate = self.project.translation_variants(bubble)
            self.assertEqual(candidate.short, "拿走啦？")
            self.assertTrue(candidate.short_stale)
        self.assertEqual(updated[3], untouched)
        self.assertEqual([b.id for b in pending_roles(self.project)], [english.id])
        self.assertFalse(self.plan(edited).targets)
        self.assertFalse(confirm_roles(self.project, updated, {machine.id: ("米娅", "店长")}))

    def test_failure_reopen_retry_manual_font_and_concurrent_confirmation(self):
        bubble = replace(self.line(), font_family="ChillRoundF", font_source="manual")
        self.project.update_bubble(bubble)
        short = self.project.save_short_variant(bubble, "拿走？", manual=False,
                                                 expected=self.project.translation_variants(bubble))
        changed = confirm_roles(self.project, [bubble], {bubble.id: ("米娅", "店长")})
        plan = self.plan(changed)
        result = self.run_plan(plan, self.reply(plan, listener="阿乔"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("听话人", result["error"])
        self.project.close()
        self.project = Project.open(self.path)
        fresh = pending_roles(self.project, self.page)
        self.assertEqual(fresh, changed)
        retry = self.plan(fresh)
        result = self.run_plan(retry, self.reply(retry))
        self.assertEqual((result["status"], result["manual_font_count"]), ("success", 1))
        saved, = self.project.bubbles(self.page)
        self.assertEqual(saved.font_family, "ChillRoundF")
        self.assertEqual(self.project.translation_variants(saved).short, short.short)
        first_plan = self.plan(confirm_roles(self.project, [saved], {saved.id: ("米娅", "前辈")}))
        other = Project.open(self.path)
        try:
            speaker, = other.bubbles(self.page)
            other.set_translation(speaker, "别动，这是我改的。", "confirmed", "zh-Hans")
        finally:
            other.close()
        result = self.run_plan(first_plan, self.reply(first_plan))
        self.assertEqual((result["status"], result["requests"]), ("failed", 0))
        self.assertFalse(pending_roles(self.project))
        self.assertEqual(self.project.bubbles(self.page)[0].translation, "别动，这是我改的。")

    def test_stale_manual_choice_rolls_back_whole_selection(self):
        a, b = self.line(), self.line()
        self.project.update_bubble(replace(b, translation="另一窗口校过的稿"), expected=b)
        with self.assertRaises(ValueError):
            confirm_roles(self.project, [a, b], {a.id: ("米娅", "店长"), b.id: ("店长", "米娅")})
        self.assertEqual(self.project.bubbles(self.page)[0], a)
        self.assertFalse(pending_roles(self.project))

    def test_pending_roles_are_scoped_to_the_active_image_version(self):
        old = self.line()
        changed = confirm_roles(self.project, [old], {old.id: ("米娅", "店长")})
        old_plan = self.plan(changed)
        image = QImage(256, 256, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        store_prepared_page(self.project, self.page, PreparedPage(image, QRect(0, 0, 256, 256), 1))
        copied, = pending_roles(self.project)
        self.assertNotEqual(old.id, copied.id)
        self.assertEqual(self.run_plan(old_plan, self.reply(old_plan))["status"], "failed")
        self.assertEqual(list(self.plan([copied]).targets), [copied.id])
        self.project.use_version(self.page, 0)
        self.assertEqual(pending_roles(self.project), changed)

    def test_editor_and_reader_role_changes_queue_only_corrections(self):
        b = self.project.add_bubble(self.page, [(10, 10), (100, 10), (40, 100)])
        typed = replace(b, source="May I?", speaker="Mia")
        self.project.update_bubble(typed, expected=b)
        added = replace(typed, listener="Jo")
        self.project.update_bubble(added, expected=typed)
        self.assertFalse(pending_roles(self.project))
        self.project.update_bubble(replace(added, listener="Boss"), expected=added)
        self.assertEqual([p.id for p in pending_roles(self.project)], [b.id])
        self.project.close()
        self.project = Project.open(self.path)
        pending, = pending_roles(self.project)
        self.project.update_bubble(replace(pending, listener="Jo", translation="我自己改"), expected=pending)
        self.assertFalse(pending_roles(self.project))
        machine = self.line()
        self.project.save_short_variant(machine, "旧短句", manual=False, expected=self.project.translation_variants(machine))
        changed = replace(machine, speaker="", listener="店长")
        self.project.update_bubble(changed, expected=machine)
        self.assertEqual(pending_roles(self.project), [changed])
        self.assertEqual(self.project.translation_variants(changed).short, "旧短句")
        self.project.update_bubble(replace(changed, translation="", speaker="经理"), expected=changed)
        self.assertFalse(pending_roles(self.project))

    def test_reviewed_target_mapping_exact_names_and_explicit_unknown_only_on_scoped_requests(self):
        machine = self.line()
        confirmed = confirm_roles(self.project, [machine], {machine.id: ("Mia", "")})
        plan = self.plan(confirmed)
        messages = plan.requests[0].messages
        self.assertIn("逐字复制", messages[0]["content"])
        self.assertEqual(json.loads(messages[1]["content"])["confirmed_roles"],
                         [{"id": machine.id, "speaker": "Mia", "listener": ""}])
        general = plan_translation(self.project, "selected", self.page, machine.id, "fine", "zh-Hans", redo=True)
        self.assertNotIn("confirmed_roles", json.loads(general.requests[0].messages[-1]["content"]))
        self.assertNotIn("confirmed_roles", general.requests[0].messages[0]["content"])
        reply = self.reply(plan)
        reply.details[machine.id]["speaker"] = "Mia"
        self.assertEqual(self.run_plan(plan, reply)["status"], "failed")
        self.assertEqual(self.plan(pending_roles(self.project)).requests, plan.requests)
        reply.details[machine.id]["listener"] = ""
        self.assertEqual(self.run_plan(plan, reply)["status"], "success")
