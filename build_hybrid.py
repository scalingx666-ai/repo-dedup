"""从仓库表 + 任务索引建混合索引。

默认用 data/used_repos.csv；`--enriched` 用 enrich.py 产出的
data/repos_enriched.csv（带 description / topics，向量通道才有意义）。
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
from pathlib import Path

from repodedup.index import HybridIndex

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--enriched", action="store_true", help="使用带描述/话题的仓库表")
    a = ap.parse_args()

    src = DATA / ("repos_enriched.csv" if a.enriched else "used_repos.csv")
    if not src.exists():
        raise SystemExit(f"找不到 {src}，先跑 enrich.py")
    con = sqlite3.connect(DATA / "task_index.db")
    prs = dict(con.execute("SELECT repo, COUNT(DISTINCT pr) FROM tasks GROUP BY repo").fetchall())
    rows = []
    with src.open() as f:
        for r in csv.DictReader(f):
            r["used_prs"] = prs.get(r["repo"].lower(), 0)
            rows.append(r)
    idx = HybridIndex.build(rows)
    idx.save(DATA / "hybrid")
    has_desc = sum(1 for r in rows if r.get("description"))
    print(f"repos={len(rows)} dim={idx.dense.shape[1]} vocab={len(idx.bm25.vocab)} "
          f"描述覆盖={has_desc} → {DATA/'hybrid'}")


if __name__ == "__main__":
    main()
