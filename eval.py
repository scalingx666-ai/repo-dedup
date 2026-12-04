"""索引质量自评：对已知仓库做「变形查询」，看能否找回原仓库。

变形模拟真实场景：只记得仓库名、大小写写错、分隔符不同、带了 -python 之类后缀。
用法：python3 eval.py [--n 400]
"""
from __future__ import annotations

import argparse
import random
from pathlib import Path

from repodedup.index import HybridIndex

DATA = Path(__file__).resolve().parent / "data"


def variants(repo: str, rng: random.Random) -> dict[str, str]:
    owner, name = repo.split("/")
    out = {"full_path": repo, "name_only": name}
    out["case_noise"] = f"{owner}/{''.join(c.upper() if rng.random() < 0.5 else c for c in name)}"
    sep = name.replace("_", "-") if "_" in name else name.replace("-", "_")
    out["separator"] = f"{owner}/{sep}"
    out["suffix"] = f"{owner}/{name}-python"
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--k", type=int, default=5)
    a = ap.parse_args()

    idx = HybridIndex.load(DATA / "hybrid")
    rng = random.Random(0)
    sample = rng.sample(idx.repos, min(a.n, len(idx.repos)))
    modes = ["lexical", "dense", "name", "hybrid"]
    hits = {m: {v: [0, 0] for v in ("full_path", "name_only", "case_noise", "separator", "suffix")} for m in modes}

    for r in sample:
        target = r["repo"].lower()
        for kind, q in variants(r["repo"], rng).items():
            for m in modes:
                res = idx.search(q, k=a.k, mode=m)
                got = [x["repo"].lower() for x in res]
                hits[m][kind][1] += 1
                if target in got:
                    hits[m][kind][0] += 1

    print(f"样本 {len(sample)} 个仓库，Recall@{a.k}\n")
    header = f"{'query 变形':<14}" + "".join(f"{m:>10}" for m in modes)
    print(header)
    print("-" * len(header))
    for kind in ("full_path", "name_only", "case_noise", "separator", "suffix"):
        row = f"{kind:<14}"
        for m in modes:
            h, t = hits[m][kind]
            row += f"{h / t:>10.3f}"
        print(row)


if __name__ == "__main__":
    main()
