"""阶段 1-2：发现候选仓库 → 打分过滤 → 选出 pool.json。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import gh
from .paths import Workdir

PRESETS = {
    "lifesci": [
        ("bioinformatics", "topic:bioinformatics stars:>=120 pushed:>=2025-06-01"),
        ("single-cell", "topic:single-cell stars:>=80 pushed:>=2025-06-01"),
        ("genomics", "topic:genomics stars:>=80 pushed:>=2025-06-01"),
        ("spatial-transcriptomics", "spatial transcriptomics stars:>=40 pushed:>=2025-01-01"),
        ("proteomics", "topic:proteomics stars:>=40 pushed:>=2025-01-01"),
        ("structural-biology", "topic:structural-biology stars:>=80 pushed:>=2025-01-01"),
        ("protein", "protein language model stars:>=150 pushed:>=2025-06-01"),
        ("cheminformatics", "topic:cheminformatics stars:>=80 pushed:>=2025-01-01"),
        ("drug-discovery", "topic:drug-discovery stars:>=100 pushed:>=2025-01-01"),
        ("molecular-dynamics", "topic:molecular-dynamics stars:>=80 pushed:>=2025-01-01"),
        ("chemistry", "topic:computational-chemistry stars:>=60 pushed:>=2025-01-01"),
        ("rdkit", "rdkit stars:>=100 pushed:>=2025-06-01"),
        ("medical-imaging", "topic:medical-imaging stars:>=150 pushed:>=2025-06-01"),
        ("clinical-nlp", "clinical NLP stars:>=80 pushed:>=2025-01-01"),
        ("health-informatics", "topic:health-informatics stars:>=60 pushed:>=2025-01-01"),
        ("biomedical", "topic:biomedical stars:>=120 pushed:>=2025-06-01"),
        ("lab-automation", "opentrons OR lab automation stars:>=30 pushed:>=2025-01-01"),
        ("sequencing", "topic:sequencing stars:>=80 pushed:>=2025-01-01"),
        ("microbiome", "topic:microbiome stars:>=50 pushed:>=2025-01-01"),
        ("immunology", "topic:immunology stars:>=40 pushed:>=2025-01-01"),
    ],
}

BAD_NAME = re.compile(r"(awesome|papers?|curated|book|tutorial|course|lecture|roadmap|list-of|cheatsheet)", re.I)
BAD_DESC = re.compile(r"(awesome list|a list of|collection of resources|curated list|learning resources|tutorial series)", re.I)


def search(wd: Workdir, preset: str = "lifesci", pages: int = 3, extra_query: list[str] | None = None) -> Path:
    queries = list(PRESETS.get(preset, []))
    for q in extra_query or []:
        queries.append(("custom", q))
    found: dict[str, dict] = {}
    for tag, q in queries:
        items = gh.search_repos(q, pages=pages)
        for r in items:
            fn = r["full_name"]
            rec = found.setdefault(fn, {
                "repo": fn, "stars": r["stargazers_count"], "language": r.get("language"),
                "pushed_at": r.get("pushed_at"), "archived": r.get("archived"),
                "size_kb": r.get("size"), "topics": r.get("topics") or [],
                "description": (r.get("description") or "")[:300], "tags": [],
            })
            if tag not in rec["tags"]:
                rec["tags"].append(tag)
        print(f"{tag:24s} total={len(found)}", flush=True)
        time.sleep(1.2)
    wd.raw.write_text(json.dumps(list(found.values()), ensure_ascii=False, indent=1))
    return wd.raw


def _keep(r: dict) -> bool:
    if r.get("archived"):
        return False
    if (r.get("size_kb") or 0) > 800_000:
        return False
    name = r["repo"].split("/")[-1]
    if BAD_NAME.search(name):
        return False
    if BAD_DESC.search(r.get("description") or ""):
        return False
    return bool(r.get("language"))


def shortlist(wd: Workdir, top: int = 160, pool_size: int = 60, min_merged: int = 40,
              count_prs: bool = True) -> dict:
    raw = json.loads(wd.raw.read_text())
    cands = [r for r in raw if _keep(r)]
    for r in cands:
        r["score"] = min(r["stars"], 20000) ** 0.45 * (1 + 0.25 * len(r["tags"])) / (1 + r["size_kb"] / 400_000)
    cands.sort(key=lambda r: -r["score"])
    short = cands[:top]
    print(f"filter {len(raw)} -> {len(cands)} -> top {len(short)}")

    if count_prs:
        for i, r in enumerate(short):
            r["merged_prs"] = gh.count_issues(f"repo:{r['repo']} is:pr is:merged")
            r["open_issues"] = gh.count_issues(f"repo:{r['repo']} is:issue is:open")
            if i % 20 == 0:
                print(f"  pr-count {i}/{len(short)}", flush=True)
                wd.scored.write_text(json.dumps(short, ensure_ascii=False, indent=1))
    else:
        for r in short:
            r.setdefault("merged_prs", None)

    wd.scored.write_text(json.dumps(short, ensure_ascii=False, indent=1))
    elig = [r for r in short if (r["merged_prs"] or 0) >= min_merged]
    pool = [{"repo": r["repo"], "merged_prs": r["merged_prs"], "stars": r["stars"],
             "size_kb": r["size_kb"], "tags": r["tags"]} for r in elig[:pool_size]]
    if pool:
        wd.pool.write_text(json.dumps(pool, ensure_ascii=False, indent=1))
    print(f"eligible(>= {min_merged} merged PRs): {len(elig)}; pool written: {len(pool)}")
    for r in elig[:25]:
        print(f"{r['merged_prs']:5d} {r['stars']:7d} {r['size_kb']:8d}KB {r['repo']:48s} {','.join(r['tags'][:3])}")
    return {"candidates": len(cands), "eligible": len(elig), "pool": len(pool)}
