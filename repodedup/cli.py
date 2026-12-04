"""CLI：先主键精确判定，再混合检索给相似仓库告警。"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .search import Deduper

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def render(res: dict, k: int) -> None:
    tag = res["status"]
    head = f"{tag:5s} {res['repo']}" + (f"#{res['pr']}" if res["pr"] else "")
    print(head)
    if res["exact_hits"]:
        for h in res["exact_hits"]:
            print(f"       已存在于 {h['dataset'].split('/')[-1]}  task={h['task_id']}")
    elif res["repo_used_prs"]:
        if res["pr"] is None:
            print(f"       该仓库已采过 {res['repo_used_prs']} 个 PR；给个 PR 号才能判断这一个")
        else:
            print(f"       该仓库已采过 {res['repo_used_prs']} 个 PR，但这个 PR 没做过")
    if res["similar"]:
        print("       相似已采仓库（可能是改名/fork/同族，值得先确认）:")
        for s in res["similar"][:k]:
            print(f"         {s['score']:.3f}  {s['repo']:40s} 已采 {s['used_prs']} PR  {s['domain']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="dedup",
        description="task 级去重：精确 (repo,PR) 主键 + 混合检索告警",
    )
    ap.add_argument("targets", nargs="*", help="owner/repo#123 或 PR 链接，或裸 owner/repo")
    ap.add_argument("--file", help="候选清单，每行一个")
    ap.add_argument("--csv", help="判定结果写 CSV")
    ap.add_argument("--json", action="store_true", help="输出 JSON（管道用）")
    ap.add_argument("-k", type=int, default=5, help="相似仓库条数")
    ap.add_argument("--no-fuzzy", action="store_true", help="只做精确判定")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args(argv)

    db = DATA / "task_index.db"
    idx_dir = None if a.no_fuzzy else DATA / "hybrid"
    if not db.exists():
        print(f"缺少 {db}", file=sys.stderr)
        return 2
    d = Deduper(db, idx_dir)

    if a.stats:
        m = dict(d.con.execute("SELECT k, v FROM meta").fetchall())
        print(f"任务 {int(m['tasks']):,} 条 | 唯一 (repo,PR) {int(m['unique_pr']):,} | "
              f"repo {int(m['repos']):,} | dataset {m['datasets']}")
        return 0

    raw = list(a.targets)
    if a.file:
        raw += [l.strip() for l in Path(a.file).read_text().splitlines()
                if l.strip() and not l.strip().startswith("#")]
    if not raw:
        ap.print_help()
        return 1

    results = [d.check(t, k=a.k) for t in raw]
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        for r in results:
            render(r, a.k)
        dup = sum(1 for r in results if r["status"] == "DUP")
        print(f"\n合计 {len(results)}: 已做 {dup}, 未做 {len(results) - dup}")

    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["repo", "pr", "status", "used_prs", "datasets", "task_ids", "top_similar"])
            for r in results:
                w.writerow([r["repo"], r["pr"] or "", r["status"], r["repo_used_prs"],
                            ";".join(h["dataset"] for h in r["exact_hits"]),
                            ";".join(h["task_id"] for h in r["exact_hits"]),
                            ";".join(f"{s['repo']}:{s['score']:.3f}" for s in r["similar"][:3])])
        print(f"明细写入 {a.csv}")
    return 0
