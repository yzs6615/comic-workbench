"""Window shell pieces that can be checked without opening a window."""
import unittest

from server.shell import IMAGE_TYPES, PROJECT_TYPES, ShellApi, initial_size
from server.win_frame import RESIZE_EDGES, edge_code, hex_to_colorref


class ShellPiecesTest(unittest.TestCase):
    def test_colorref_is_bgr(self):
        self.assertEqual(hex_to_colorref("#C93B2B"), 0x2B3BC9)
        self.assertEqual(hex_to_colorref("2A2A2E"), 0x2E2A2A)

    def test_resize_edges_map_to_hit_test_codes(self):
        self.assertEqual(edge_code("left"), 10)
        self.assertEqual(edge_code("bottomright"), 17)
        self.assertEqual(len(RESIZE_EDGES), 8)
        with self.assertRaises(ValueError):
            edge_code("middle")

    def test_api_exposes_methods_only(self):
        # pywebview serialises public attributes to the page; the shell must stay private.
        api = ShellApi(object())
        self.assertEqual([name for name in vars(api) if not name.startswith("_")], [])
        for name in ("minimize", "toggle_maximize", "close", "start_drag", "start_resize",
                     "set_theme", "pick_images", "pick_folder", "pick_project", "pick_new_project", "read_clipboard",
                     "pick_save", "pick_projects"):
            self.assertTrue(callable(getattr(api, name)))

    def test_file_type_filters_parse_in_pywebview(self):
        from webview.util import parse_file_type
        for spec in IMAGE_TYPES + PROJECT_TYPES:
            description, extensions = parse_file_type(spec)
            self.assertTrue(description and extensions)

    def test_initial_size_respects_minimum(self):
        width, height = initial_size()
        self.assertGreaterEqual(width, 1100)
        self.assertGreaterEqual(height, 700)


if __name__ == "__main__":
    unittest.main()
