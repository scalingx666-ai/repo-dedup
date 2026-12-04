"""两层查重：先主键精确判定，再混合检索做模糊告警。"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .index import HybridIndex

PR_URL = re.compile(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)")
HASH = re.compile(r"^([^/\s#]+)/([^#\s]+)#(\d+)$")


def norm_repo(s: str) -> str:
    s = s.strip()
    for p in ("https://github.com/", "http://github.com/", "github.com/", "git@github.com:"):
        if s.startswith(p):
            s = s[len(p):]
    return s.rstrip("/").removesuffix(".git").lower()


def parse_target(text: str):
    t = text.strip()
    m = PR_URL.search(t)
    if m:
        return norm_repo(f"{m.group(1)}/{m.group(2)}"), int(m.group(3))
    m = HASH.match(t)
    if m:
        return norm_repo(f"{m.group(1)}/{m.group(2)}"), int(m.group(3))
    parts = t.split()
    if len(parts) == 2 and parts[1].isdigit():
        return norm_repo(parts[0]), int(parts[1])
    return norm_repo(t), None


class Deduper:
    def __init__(self, db: Path, index_dir: Path | None = None):
        self.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.index = HybridIndex.load(index_dir) if index_dir and Path(index_dir).exists() else None

    def exact(self, repo: str, pr: int | None):
        if pr is None:
            rows = self.con.execute(
                "SELECT pr FROM tasks WHERE repo=? ORDER BY pr", (repo,)
            ).fetchall()
            return [r[0] for r in rows]
        return self.con.execute(
            "SELECT dataset, task_id FROM tasks WHERE repo=? AND pr=? ORDER BY dataset", (repo, pr)
        ).fetchall()

    def check(self, target: str, k: int = 5) -> dict:
        repo, pr = parse_target(target)
        used_prs = set(self.exact(repo, None))
        hits = self.exact(repo, pr) if pr is not None else []
        if hits:
            status = "DUP"
        elif used_prs and pr is None:
            status = "KNOWN"
        else:
            status = "NEW"
        res = {
            "repo": repo,
            "pr": pr,
            "status": status,
            "exact_hits": [{"dataset": d, "task_id": t} for d, t in hits],
            "repo_used_prs": len(used_prs),
            "similar": [],
        }
        if self.index is not None and repo not in self.index.id_of:
            query = f"{repo} {repo.split('/')[-1]}" + (f" {pr}" if pr else "")
            res["similar"] = [
                {
                    "repo": r["repo"],
                    "score": round(r["score"], 4),
                    "used_prs": int(r["tasks"]),
                    "domain": r.get("primary_domain", ""),
                }
                for r in self.index.search(query, k=k)
                if r["score"] > 0.01
            ]
        return res
