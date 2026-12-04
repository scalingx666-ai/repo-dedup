"""阶段 6：结构审计 + 任务分层（A/B/C），产出 manifest.jsonl。"""
from __future__ import annotations

import json
import re
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from .paths import Workdir

REQUIRED = ["task.toml", "instruction.md", "solution/patch.diff", "solution/solve.sh",
            "environment/Dockerfile", "tests/test.sh", "tests/verifier.py", "tests/capture.py",
            "tests/oracle.patch", "tests/instruction.md"]
CODE = re.compile(r"\.(py|pyx|pxd|R|r|cpp|cc|c|h|hpp|ts|js|rs|go|java|jl|f|f90|cu)$")
TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_|_test\.", re.I)
DOC = re.compile(r"\.(md|rst|txt|ipynb|png|svg|jpg|csv|tsv|json|yml|yaml|toml|cfg|ini)$", re.I)
MENTION = re.compile(r"@[A-Za-z0-9_-]+")


def loc_of(patch: str) -> int:
    return sum(1 for line in patch.splitlines()
               if (line.startswith("+") and not line.startswith("+++"))
               or (line.startswith("-") and not line.startswith("---")))


def files_of(patch: str) -> list[str]:
    return re.findall(r"^diff --git a/(\S+) b/", patch, re.M)


def body_chars(instruction: str) -> int:
    m = re.search(r"## Description\s*\n(.*?)\n## Task", instruction, re.S)
    body = (m.group(1) if m else "").strip()
    return len(re.sub(r"\s+", " ", MENTION.sub("", body)))


def audit(wd: Workdir) -> dict:
    rows, structure_fail = [], Counter()
    for d in sorted(wd.tasks.iterdir()):
        if not d.is_dir():
            continue
        missing = [r for r in REQUIRED if not (d / r).exists()]
        if missing:
            structure_fail["missing:" + ",".join(missing)] += 1
            continue
        try:
            t = tomllib.loads((d / "task.toml").read_text())
        except Exception:
            structure_fail["toml_parse"] += 1
            continue
        name = t["task"]["name"]
        repo = t["metadata"]["repo2env"].get("repo", "")
        if not name.endswith("/" + d.name):
            structure_fail["name_mismatch"] += 1
        patch = (d / "solution/patch.diff").read_text(errors="replace")
        oracle = (d / "tests/oracle.patch").read_text(errors="replace")
        if patch.strip() != oracle.strip():
            structure_fail["oracle_mismatch"] += 1
        instruction = (d / "instruction.md").read_text(errors="replace")
        files, loc = files_of(patch), loc_of(patch)
        code_files = [f for f in files if CODE.search(f) and not TEST.search(f)]
        bc = body_chars(instruction)
        tier = "C"
        if loc >= 10 and code_files and bc >= 150:
            tier = "A"
        elif code_files and (loc >= 5 or bc >= 80):
            tier = "B"
        rows.append({"task": d.name, "repo": repo, "loc": loc, "files": len(files),
                     "code_files": len(code_files), "body_chars": bc, "tier": tier,
                     "difficulty": t["metadata"].get("difficulty")})

    wd.manifest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    print("tasks", len(rows), "structure issues", dict(structure_fail))
    print("tier", Counter(r["tier"] for r in rows))
    if rows:
        locs = sorted(r["loc"] for r in rows)
        print("loc median", locs[len(locs) // 2], "max", locs[-1])
    by = defaultdict(Counter)
    for r in rows:
        by[r["repo"]][r["tier"]] += 1
    print(f"{'repo':42s} A   B   C  total")
    for repo, c in sorted(by.items()):
        print(f"{repo:42s} {c['A']:3d} {c['B']:3d} {c['C']:3d}  {sum(c.values()):4d}")
    return {"tasks": len(rows), "tiers": dict(Counter(r["tier"] for r in rows)),
            "structure_fail": dict(structure_fail)}
