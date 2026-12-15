"""A translation batch streamed back: the page hears how many translations have come in."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from translation_provider import ModelConfig, ModelError, complete

ADVICE = {"speaker": "", "listener": "",
          "lettering": {"tone": "平静", "style": "dialogue", "weight": "normal", "size_percent": 100,
                        "family": "Noto Sans CJK SC", "font_reason": "普通对白。"}}


def reply(ids):
    return json.dumps({"translations": [{"id": i, "text": f"译文 {i}", **ADVICE} for i in ids]}, ensure_ascii=False)


class Streaming(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        mode = self.server.mode
        if body.get("stream") and mode == "refuse":
            return self.answer(400, b'{"error":{"message":"stream_options is not supported"}}', "application/json")
        content = reply(self.server.ids)
        if not body.get("stream") or mode == "whole":
            envelope = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 12}}
            return self.answer(200, json.dumps(envelope).encode(), "application/json")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        chunks = [{"choices": [{"delta": {"reasoning_content": "先读上下文。"}}]}]
        cut = [0] + [content.index(f'"id": {i}') for i in self.server.ids[1:]] + [len(content)]
        chunks += [{"choices": [{"delta": {"content": content[a:b]}}]} for a, b in zip(cut, cut[1:])]
        chunks.append({"choices": [{"delta": {}, "finish_reason": mode if mode == "length" else "stop"}]})
        chunks.append({"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 12}})
        self.wfile.write(b": keep-alive\n\n")
        for chunk in chunks:
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            self.server.pause.wait(self.server.gap)
        self.wfile.write(b"data: [DONE]\n\n")

    def answer(self, status, data, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class StreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Streaming)
        cls.server.pause = threading.Event()
        cls.thread = threading.Thread(target=cls.server.serve_forever, args=(0.01,), daemon=True)
        cls.thread.start()
        cls.config = ModelConfig(f"http://127.0.0.1:{cls.server.server_port}/v1", "stand-in", "k")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.server.bodies, self.server.ids, self.server.mode, self.server.gap = [], [1, 2, 3], "stream", 0.05
        self.heard = []
        self.messages = [{"role": "user", "content": "三句对白。"}]

    def run_batch(self):
        return complete(self.config, self.messages, self.server.ids, on_reply=lambda *a: self.heard.append(a))

    def test_the_count_climbs_as_translations_arrive_and_the_reply_is_the_same(self):
        result = self.run_batch()
        self.assertEqual(result.texts, {1: "译文 1", 2: "译文 2", 3: "译文 3"})
        self.assertEqual((result.input_tokens, result.output_tokens), (30, 12))
        self.assertEqual(self.server.bodies[0]["stream"], True)
        self.assertEqual(self.server.bodies[0]["stream_options"], {"include_usage": True})
        counts = [received for received, _thinking in self.heard]
        self.assertEqual(counts, sorted(counts))                    # never runs backwards
        self.assertEqual(self.heard[0], (0, False))
        self.assertIn((0, True), self.heard)                        # reasoning before any translation
        self.assertTrue(any(0 < received < 3 for received in counts))
        self.assertEqual(self.heard[-1], (3, False))
        self.assertEqual(len(self.heard), len(set(self.heard)))         # each change heard once

    def test_a_service_that_refuses_streaming_is_asked_again_plainly(self):
        self.server.mode = "refuse"
        result = self.run_batch()
        self.assertEqual(result.texts[3], "译文 3")
        self.assertEqual([body["stream"] for body in self.server.bodies], [True, False])
        self.assertNotIn("stream_options", self.server.bodies[1])

    def test_a_service_that_answers_whole_is_read_whole(self):
        self.server.mode = "whole"
        result = self.run_batch()
        self.assertEqual(result.texts[1], "译文 1")
        self.assertEqual(len(self.server.bodies), 1)

    def test_a_streamed_reply_cut_off_by_length_still_fails_with_its_tokens(self):
        self.server.mode, self.server.gap = "length", 0
        with self.assertRaisesRegex(ModelError, "长度上限") as caught:
            self.run_batch()
        self.assertEqual((caught.exception.input_tokens, caught.exception.output_tokens), (30, 12))

    def test_without_a_listener_the_request_is_the_plain_one(self):
        complete(self.config, self.messages, self.server.ids)
        self.assertEqual(self.server.bodies, [{"model": "stand-in", "messages": self.messages, "stream": False}])


if __name__ == "__main__":
    unittest.main()
