"""Offline, aligned three-way layout comparison and anonymized human-rating sheets."""
import argparse
import csv
import random
import statistics
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from storage import Project
from variant_fit import scan_page


def measure(path):
    with closing(Project.open(path, readonly=True)) as project:
        lines, sizes = {}, []
        for i, page in enumerate(project.pages(), 1):
            for j, b in enumerate(project.bubbles(page.id), 1):
                lines[i, j] = b.source, b.translation
            sizes.extend(scan_page(project, page.id, i))
        local = [s for s in sizes if s.fit]
        pixels = [s.fit.pixels for s in local if s.fit.complete]
        runs = project.translation_runs()
        return lines, [len(lines), len(sizes), len(local), sum(not s.fit.complete for s in local),
                       sum(s.needs_review(16, 80) for s in local),
                       statistics.median(pixels) if pixels else "", min(pixels, default=""),
                       len(runs), sum(r.get("elapsed_ms") or 0 for r in runs),
                       " / ".join(sorted({r.get("model") or "未知" for r in runs}))]


def save(folder, name, rows):
    with (folder / name).open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        for row in rows:
            writer.writerow(["'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
                             for x in row])


def compare(paths, folder, seed):
    results = [measure(p) for p in paths]
    columns = ["工程", "对白数", "有译文", "本地排版数", "排不下", "需复核", "排入字号中位数px",
               "排入最小字号px", "历史任务数", "历史记录总耗时ms", "历史模型"]
    stats = [columns] + [[p.stem, *r[1]] for p, r in zip(paths, results)]
    rng = random.Random(seed)
    gold = [["页", "句", "匿名组", "工程"]]
    sheet = [["页", "句", "原文", "匿名组", "译文", "语义准确1-5", "口吻贴合1-5", "自然度1-5", "称呼一致1-5", "备注"]]
    sources = {k: text for k, (text, _) in results[0][0].items()}
    if any({k: text for k, (text, _) in lines.items()} != sources for lines, _ in results):
        raise ValueError("工程的页序、对白顺序或原文不一致，不能直接配对。")
    for (page, index), source in sources.items():
        if not all(lines[page, index][1].strip() for lines, _ in results):
            continue
        order = list(range(len(paths)))
        rng.shuffle(order)
        for pos, which in enumerate(order):
            code = chr(65 + pos)
            gold.append([page, index, code, paths[which].stem])
            sheet.append([page, index, source, code, results[which][0][page, index][1], "", "", "", "", ""])
    folder.mkdir(parents=True, exist_ok=False)
    save(folder, "排版统计.csv", stats)
    save(folder, "匿名评分.csv", sheet)
    save(folder, "分组密钥.csv", gold)
    for row in stats:
        print(*row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, help="新建的结果目录")
    parser.add_argument("projects", type=Path, nargs=3)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    app = QApplication([])
    compare(args.projects, args.folder, args.seed)
