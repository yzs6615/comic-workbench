import base64
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from gen_provider import (
    ImageConfig, ImageConfigurationError, ImageRefusal, ImageServiceError, build_ink_prompt, generate_ink, validate_image_config,
)
from storage import Bubble


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1QAAAABJRU5ErkJggg==")


class EditsFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, self.headers, raw))
        code, data = self.server.reply
        self.send_response(code)
        if code == 307:
            self.send_header("Location", "/elsewhere")
        encoded = json.dumps(data).encode("utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class ImageProviderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), EditsFixture)
        cls.worker = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.025}, daemon=True)
        cls.worker.start()
        cls.config = ImageConfig(f"http://127.0.0.1:{cls.server.server_port}/v1", "my-image-editor", "unit-test-key")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join()
        cls.server.server_close()

    def setUp(self):
        self.server.requests = []

    def test_edit_wire_contract(self):
        self.server.reply = 200, {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}
        self.assertEqual(generate_ink(self.config, "只写「嘘！」", PNG), PNG)
        (path, headers, raw), = self.server.requests
        self.assertEqual(path, "/v1/images/edits")
        self.assertEqual(headers["Authorization"], "Bearer unit-test-key")
        message = BytesParser(policy=policy.default).parsebytes(
            ("Content-Type: " + headers["Content-Type"] + "\r\n\r\n").encode() + raw)
        fields = {p.get_param("name", header="Content-Disposition"): p for p in message.iter_parts()}
        self.assertEqual(set(fields), {"image", "prompt", "model", "output_format"})
        self.assertEqual(fields["prompt"].get_payload(decode=True).decode(), "只写「嘘！」")
        self.assertEqual(fields["image"].get_payload(decode=True), PNG)
        self.assertEqual(fields["image"].get_filename(), "lettering.png")
        self.assertNotIn("unit-test-key", repr(self.config))

    def test_structured_refusal_and_service_failure_are_distinct(self):
        for status, data, kind in [
            (400, {"error": {"code": "moderation_blocked"}}, ImageRefusal),
            (400, {"error": {"message": "Your request was rejected by the safety system."}}, ImageRefusal),
            (200, {"data": [{"refusal": "content policy"}]}, ImageRefusal),
            (403, {"error": {"message": "model not enabled"}}, ImageConfigurationError),
            (429, {"error": {"code": "insufficient_quota"}}, ImageConfigurationError),
            (200, {"data": [{"url": "http://localhost/a.png"}]}, ImageServiceError),
            (200, {"data": [{"b64_json": "$$$$"}]}, ImageServiceError),
        ]:
            with self.subTest(status=status, data=data):
                self.server.reply = status, data
                with self.assertRaises(kind) as caught:
                    generate_ink(self.config, "one", PNG)
                self.assertIs(type(caught.exception), kind)

    def test_redirect_and_oversize(self):
        self.server.reply = 307, {}
        with self.assertRaisesRegex(ImageServiceError, "重定向"):
            generate_ink(self.config, "one", PNG)
        self.assertEqual(len(self.server.requests), 1)
        self.server.reply = 200, {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}
        with patch("gen_provider.MAX_REPLY_BYTES", 16), self.assertRaisesRegex(ImageServiceError, "上限"):
            generate_ink(self.config, "one", PNG)

    def test_remote_transport_and_config(self):
        for address in ("http://example.org/v1", "https://a.invalid/v1?key=secret", "https://x:y@a.invalid"):
            with self.assertRaises(ImageServiceError):
                validate_image_config(ImageConfig(address, "m"))
        valid = validate_image_config(ImageConfig("https://example.org/edge/v1/images/edits", "custom"))
        self.assertEqual(valid, ("https", "example.org", None, "/edge/v1/images/edits"))

    def test_prompt_uses_only_relevant_context_and_current_appearance(self):
        text = "现在？对，现在！"
        b = Bubble(1, 1, [], speaker="甲", listener="乙", translation=text, translation_language="zh-Hans",
                   font_family="LXGW WenKai", font_bold=True, emphasis=((5, 7),))
        meta = {"synopsis": "作品简介", "chapter_summary": "本章剧情", "characters": [{"name": "甲", "voice": "急促"},
                {"name": "丙", "voice": "无关信息"}], "relationships": [{"speaker": "甲", "listener": "乙"}, {"speaker": "乙", "listener": "甲"}]}
        prompt = build_ink_prompt(b, meta, {"lettering": {"tone": "果断", "family": "obsolete"}})
        context = json.loads(prompt.split("\n", 1)[1])
        self.assertEqual(context["text"], text)
        self.assertEqual(context["emphasis"], [{"text": "现在", "start": 5, "end": 7}])
        self.assertFalse(context["whole_line_bold"])
        self.assertEqual(context["tone"], "果断")
        self.assertEqual(context["font_family"], "LXGW WenKai")
        self.assertEqual(context["relationship"], [meta["relationships"][0]])
        self.assertNotIn("无关信息", prompt)
