"""Read a block of Japanese manga text with manga-ocr, offline.

manga-ocr (kha-white/manga-ocr-base, Apache-2.0, trained on Manga109-s) reads a whole text block
in one go, vertical columns included, and copes with hand lettering, small kana and brackets far
better than a general recogniser. It runs here as the ONNX export in models/mangaocr: a ViT
encoder looks at the block once, then a small BERT decoder writes it one character at a time.
It only knows Japanese.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import cv2
import numpy as np


MODEL_DIR = Path(__file__).resolve().with_name("models") / "mangaocr"
ENCODER_PATH = MODEL_DIR / "encoder_model.onnx"
DECODER_PATH = MODEL_DIR / "decoder_model.onnx"
VOCAB_PATH = MODEL_DIR / "vocab.txt"

IMAGE_SIZE = 224
START, END = 2, 3          # [CLS] opens the text, [SEP] ends it (generation_config.json)
MAX_TOKENS = 160           # a balloon holds far fewer characters
# The published settings forbid repeating any three tokens, against runaway loops. Manga repeats
# itself all the time (「大丈夫大丈夫」「サイズ…!? サイズって」「ほら ほら ほら」), so only a
# real loop is cut: a stretch of two or more characters written six times over, of which two stay.
LOOP = 6


def missing_models() -> list[Path]:
    return [path for path in (ENCODER_PATH, DECODER_PATH, VOCAB_PATH) if not path.is_file()]


def _tidy(text: str) -> str:
    """The decoder writes ellipses as runs of dots, marks half width, and may space characters apart."""
    text = "".join(text.split())
    text = re.sub(r"[.．・]{2,}", lambda m: "…" * max(1, round(len(m.group()) / 3)), text)
    return text.translate(str.maketrans("!?~()〈〉", "！？～（）（）"))


def _loop(tokens: list[int]) -> int:
    """How many tokens to drop when the text has started going round in a loop, else 0."""
    for size in range(2, len(tokens) // LOOP + 1):
        stretch = tokens[-size:]
        if all(tokens[-size * (k + 1):len(tokens) - size * k] == stretch for k in range(1, LOOP)):
            return size * (LOOP - 2)
    return 0


class MangaReader:
    def __init__(self):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.log_severity_level = 3
        self.encoder = ort.InferenceSession(str(ENCODER_PATH), options, providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(DECODER_PATH), options, providers=["CPUExecutionProvider"])
        self.encoder_input = self.encoder.get_inputs()[0].name
        self.decoder_inputs = [i.name for i in self.decoder.get_inputs()]
        self.vocab = VOCAB_PATH.read_text(encoding="utf-8").splitlines()
        self.special = {i for i, token in enumerate(self.vocab)
                        if token[:1] + token[-1:] in ("[]", "<>") and len(token) > 2}
        self.lock = threading.Lock()

    @staticmethod
    def _pixels(image: np.ndarray) -> np.ndarray:
        """The block as the model saw its training crops: grey, squeezed to 224 × 224, in [-1, 1]."""
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        shrink = gray.shape[0] > IMAGE_SIZE or gray.shape[1] > IMAGE_SIZE
        square = cv2.resize(gray, (IMAGE_SIZE, IMAGE_SIZE),
                            interpolation=cv2.INTER_AREA if shrink else cv2.INTER_CUBIC).astype(np.float32)
        pixels = (square / 255 - 0.5) / 0.5
        return np.repeat(pixels[None, None], 3, axis=1)

    def read_tokens(self, image: np.ndarray) -> list[tuple[str, float]]:
        """The characters the decoder writes for one block of lettering, each with its probability."""
        if image.size == 0:
            return []
        out = []
        with self.lock:
            hidden = self.encoder.run(None, {self.encoder_input: self._pixels(image)})[0]
            tokens = [START]
            for _ in range(MAX_TOKENS):
                feeds = {"input_ids": np.array([tokens], np.int64), "encoder_hidden_states": hidden}
                if "encoder_attention_mask" in self.decoder_inputs:
                    feeds["encoder_attention_mask"] = np.ones(hidden.shape[:2], np.int64)
                logits = self.decoder.run(None, {k: v for k, v in feeds.items() if k in self.decoder_inputs})[0][0, -1]
                token = int(np.argmax(logits))
                if token == END:
                    break
                tokens.append(token)
                if token not in self.special and token < len(self.vocab):
                    out.append((self.vocab[token], float(1 / np.sum(np.exp(logits - logits[token])))))
                cut = _loop(tokens)
                if cut:
                    del out[-cut:]
                    break
        return out

    def read(self, image: np.ndarray) -> tuple[str, float]:
        """Text of one block of lettering and the mean probability of its characters."""
        tokens = self.read_tokens(image)
        text = "".join(ch for ch, _ in tokens)
        return _tidy(text), float(np.mean([p for _, p in tokens])) if tokens else 0.0


_shared: MangaReader | None = None
_shared_lock = threading.Lock()


def shared_reader() -> MangaReader | None:
    """The one reader per process, or None when its model files are not installed."""
    global _shared
    if missing_models():
        return None
    with _shared_lock:
        if _shared is None:
            _shared = MangaReader()
        return _shared
