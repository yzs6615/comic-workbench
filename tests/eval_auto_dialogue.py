"""Score automatic dialogue finding against translated chapters that list each line's original text.

Each chapter folder needs original/NNN.png and a translation.json of the form
{"pages": [{"page": 1, "entries": [{"original": "…", "type": "对白", "bbox": [x0, y0, x1, y1]}, …]}, …]}.

    python tests/eval_auto_dialogue.py <chapters folder> chapter_038 chapter_039
        [--reader manga,ppocr] [--fixes fixes.json] [--pages 1-12] [--report out.txt]

For every entry the found region overlapping its box most is compared with its original text,
punctuation ignored. Reported per entry type: share found, share read exactly, mean character
error per entry (edit distance / length), and the error over all characters together.

"joined" lines allow for a script that keeps two joined balloons as one entry: the found regions
lying inside the entry's box are read together, in reading order.

--reader compares recognisers on the same detection (each page is detected once).
--fixes names a JSON list of corrections to the scripts, each checked against the page image:
[{"chapter": "chapter_040", "page": 7, "was": "誰かまわず…", "is": "誰彼かまわず…"}, …]; an entry
may also give a corrected "bbox".
"""
import argparse
import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auto_dialogue import box_overlap, image_to_bgr, polygon_box, shared_finder  # noqa: E402


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\s.。、,!?！？…‥・「」『』（）()〜~ー―─\-]", "", text)


def edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def inside(box, outer) -> float:
    """Share of box lying inside outer."""
    w = min(box[2], outer[2]) - max(box[0], outer[0])
    h = min(box[3], outer[3]) - max(box[1], outer[1])
    area = (box[2] - box[0]) * (box[3] - box[1])
    return max(0.0, w) * max(0.0, h) / area if area > 0 else 0.0


def page_set(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    pages = set()
    for part in spec.split(","):
        first, _, last = part.partition("-")
        pages.update(range(int(first), int(last or first) + 1))
    return pages


class Score:
    def __init__(self):
        self.totals: dict[str, Counter] = defaultdict(Counter)
        self.errors: dict[str, float] = defaultdict(float)
        self.lines: list[str] = []
        self.seconds = 0.0
        self.extra = self.found = 0

    def add(self, kind: str, want: str, wrong: int):
        count = self.totals[kind]
        count["found"] += 1
        count["exact"] += wrong == 0
        count["chars"] += len(want)
        count["wrong"] += wrong
        self.errors[kind] += wrong / max(1, len(want))

    def summary(self, expected: Counter, pages: int) -> list[str]:
        out = [f"{pages} pages, {self.seconds / max(1, pages):.2f} s per page"]
        for kind in sorted(expected, key=lambda k: -expected[k]):
            for label in (kind, "joined " + kind):
                count = self.totals[label]
                hit = count["found"]
                out.append(f"{label}\texpected {expected[kind]:4d}  found {hit / expected[kind]:6.1%}"
                           f"  exact {count['exact'] / max(1, hit):6.1%}"
                           f"  char error {self.errors[label] / max(1, hit):.3f}"
                           f"  over all characters {count['wrong'] / max(1, count['chars']):.3f}")
        out.append(f"found regions not in the script: {self.extra} of {self.found}")
        return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("chapters", nargs="+")
    parser.add_argument("--reader", help="recognisers to compare, e.g. manga,ppocr (default: the finder's own)")
    parser.add_argument("--fixes", type=Path, help="corrections to the scripts (see above)")
    parser.add_argument("--pages", help="only these pages, e.g. 1-12,15")
    parser.add_argument("--report", type=Path, help="write every entry's result here (UTF-8); with several "
                                                    "readers, one file each, named after the reader")
    args = parser.parse_args()

    finder = shared_finder()
    readers = args.reader.split(",") if args.reader else [finder.reader]
    fixes = json.loads(args.fixes.read_text(encoding="utf-8")) if args.fixes else []
    wanted = page_set(args.pages)
    detect, cached = finder.detect, {}

    def detect_once(image):
        if cached.get("image") is not image:
            cached.update(image=image, result=detect(image))
        return cached["result"]

    finder.detect = detect_once
    scores = {reader: Score() for reader in readers}
    expected: Counter = Counter()
    pages = 0
    for chapter in args.chapters:
        folder = args.root / chapter
        script = json.loads((folder / "translation.json").read_text(encoding="utf-8"))
        for page in script["pages"]:
            path = folder / "original" / f"{page['page']:03d}.png"
            if not path.exists() or (wanted and page["page"] not in wanted):
                continue
            pages += 1
            image = image_to_bgr(path.read_bytes())
            entries = []
            for entry in page["entries"]:
                original, bbox = entry["original"], entry["bbox"]
                for fix in fixes:
                    if fix["chapter"] == chapter and fix["page"] == page["page"] and fix["was"] == entry["original"]:
                        original, bbox = fix["is"], fix.get("bbox", bbox)
                entries.append((entry.get("type", "?"), original, bbox))
                expected[entries[-1][0]] += 1
            started = time.perf_counter()
            detect_once(image)     # detected once, the time counted for every reader
            detecting = time.perf_counter() - started
            for reader in readers:
                score = scores[reader]
                finder.reader = reader
                started = time.perf_counter()
                found = finder.find(image)
                score.seconds += time.perf_counter() - started + detecting
                boxes = [polygon_box(item.points) for item in found]
                used = set()
                score.lines.append(f"== {chapter} {path.name}: {len(found)} found, {len(entries)} expected")
                for kind, original, bbox in entries:
                    best = max(range(len(found)), key=lambda i: box_overlap(boxes[i], bbox), default=None)
                    if best is None or box_overlap(boxes[best], bbox) <= 0.3:
                        score.lines.append(f"  MISS {kind} | {original}")
                        continue
                    used.add(best)
                    want = normalise(original)
                    wrong = min(len(want), edit_distance(want, normalise(found[best].text)))
                    parts = sorted(i for i in range(len(found)) if i == best or inside(boxes[i], bbox) >= 0.6)
                    joined = "".join(found[i].text for i in parts)
                    score.add(kind, want, wrong)
                    score.add("joined " + kind, want, min(wrong, edit_distance(want, normalise(joined))))
                    state = "OK  " if wrong == 0 else "DIFF"
                    score.lines.append(f"  {state} {kind} {wrong / max(1, len(want)):.2f} | {original} | {found[best].text}")
                score.extra += len(found) - len(used)
                score.found += len(found)
    for reader in readers:
        if len(readers) > 1:
            print(f"--- {reader}")
        print("\n".join(scores[reader].summary(expected, pages)))
        if args.report:
            path = args.report if len(readers) == 1 else args.report.with_name(
                f"{args.report.stem}_{reader}{args.report.suffix}")
            path.write_text("\n".join(scores[reader].lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
