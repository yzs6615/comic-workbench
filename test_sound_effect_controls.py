import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

from app import Workbench
from sound_effect_dialog import SoundEffectDialog
from storage import Project


class SoundEffectControlsTest(unittest.TestCase):
    def test_draw_edit_toggle_move_and_cancel(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            project = Project.create(Path(directory) / "chapter.comicproj")
            window = Workbench()
            try:
                image = QImage(320, 180, QImage.Format.Format_RGB32)
                image.fill(QColor("white"))
                buffer = QBuffer()
                buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                image.save(buffer, "PNG")
                project.add_page("1.png", bytes(buffer.data()))
                window.use_project(project)
                button = window.sound_effects_button
                corners = [(25, 25), (125, 25), (125, 100), (25, 100)]
                def enter(dialog):
                    dialog.words.setPlainText("咔哒")
                    dialog.size.setValue(28)
                    return QDialog.DialogCode.Accepted
                with patch.object(SoundEffectDialog, "exec", enter):
                    button.populate()
                    button.menu().actions()[0].trigger()
                    window.create_region(corners)
                effect, = project.sound_effects(window.page_id)
                self.assertEqual((effect.text, effect.font_size, effect.width), ("咔哒", 28, 100))
                self.assertFalse(project.bubbles(window.page_id))
                def cancel(dialog):
                    dialog.words.setPlainText("不保存")
                    return QDialog.DialogCode.Rejected
                with patch.object(SoundEffectDialog, "exec", cancel):
                    button.edit(effect)
                self.assertEqual(button.effects, [effect])
                button.populate()
                group = button.menu().actions()[-1].menu()
                next(a for a in group.actions() if a.isCheckable()).trigger()
                self.assertFalse(button.effects[0].visible)
                button.draw(button.effects[0])
                window.create_region([(x + 10, y + 20) for x, y in corners])
                updated, = project.sound_effects(window.page_id)
                self.assertEqual((updated.x, updated.y, updated.id, updated.visible), (35, 45, effect.id, False))
                button.populate()
                eye = next(a for a in button.menu().actions() if a.isCheckable())
                eye.trigger()
                self.assertFalse(project.sound_effect_layer_visible(window.page_id))
                eye.trigger()
                self.assertTrue(project.sound_effect_layer_visible(window.page_id))
                self.assertFalse(project.sound_effects(window.page_id)[0].visible)
            finally:
                window.close()
