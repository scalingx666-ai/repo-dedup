"""两层查重：先主键精确判定，再混合检索做模糊告警。

规则（对 agent 暴露的就是这三个 verdict）：

- `dup`   —— 这个 (repo, PR) 已经做成过 env，action=skip
- `known` —— 仓库采过，但这个 PR 没采过，action=confirm（可做，但先确认不是重跑）
- `new`   —— 完全没见过，action=build
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

PR_URL = re.compile(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)")
HASH = re.compile(r"^([^/\s#]+)/([^#\s]+)#(\d+)$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")

ACTION = {"dup": "skip", "known": "confirm", "new": "build"}
REASON = {
    "pr_already_mined": "该 (repo, PR) 已在数据集里",
    "repo_seen_pr_new": "仓库采过，但这个 PR 没有",
    "repo_seen_no_pr": "仓库采过，但没给 PR 号，无法判定这一个",
    "unseen": "索引里没有这个仓库/PR",
}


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
    """精确层常驻；模糊层按需加载（没装 sklearn 也能跑精确查重）。"""

    def __init__(self, db: Path, index_dir: Path | None = None):
        self.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.index = None
        self.index_error = None
        if index_dir and Path(index_dir).exists():
            try:
                from .index import HybridIndex  # 延迟导入：numpy/sklearn 只在这一步需要

                self.index = HybridIndex.load(Path(index_dir))
            except Exception as e:  # 缺依赖或缺产物都不该让精确查重失效
                self.index_error = f"{type(e).__name__}: {e}"

    # ---------- 精确层 ----------
    def used_prs(self, repo: str) -> list[int]:
        return [r[0] for r in self.con.execute(
            "SELECT DISTINCT pr FROM tasks WHERE repo=? AND pr IS NOT NULL ORDER BY pr", (repo,))]

    def pr_hits(self, repo: str, pr: int):
        return self.con.execute(
            "SELECT dataset, task_id FROM tasks WHERE repo=? AND pr=? ORDER BY dataset", (repo, pr)).fetchall()

    def sha_hits(self, sha: str):
        return self.con.execute(
            "SELECT repo, pr, dataset, task_id FROM tasks WHERE sha LIKE ? ORDER BY repo",
            (sha.lower() + "%",)).fetchall()

    # ---------- 判定 ----------
    def check(self, target: str, k: int = 5, fuzzy: bool = True) -> dict:
        t = target.strip()
        if SHA.match(t) and "/" not in t:
            return self._check_sha(t)
        repo, pr = parse_target(t)
        used = self.used_prs(repo)
        hits = self.pr_hits(repo, pr) if pr is not None else []

        if hits:
            verdict, reason = "dup", "pr_already_mined"
        elif used and pr is not None:
            verdict, reason = "known", "repo_seen_pr_new"
        elif used:
            verdict, reason = "known", "repo_seen_no_pr"
        else:
            verdict, reason = "new", "unseen"

        res = {
            "repo": repo,
            "pr": pr,
            "verdict": verdict,
            "action": ACTION[verdict],
            "reason": reason,
            "reason_text": REASON[reason],
            "matches": [{"dataset": d, "task_id": tid} for d, tid in hits],
            "repo_used_prs": len(used),
            "similar": [],
        }
        if fuzzy and self.index is not None and verdict == "new":
            query = f"{repo}" + (f" {pr}" if pr else "")
            res["similar"] = [
                {
                    "repo": r["repo"],
                    "similarity": round(r["score"], 3),
                    "used_prs": int(r["tasks"]),
                    "domain": r.get("primary_domain", ""),
                }
                for r in self.index.search(query, k=k)
                if r["score"] >= 0.15
            ]
            # 只有足够像才要求人工确认，0.5 以下基本是噪声
            if res["similar"] and res["similar"][0]["similarity"] >= 0.6:
                res["action"] = "confirm"
                res["reason_text"] += "；但存在相似已采仓库，先确认是不是同一个东西"
        if self.index_error:
            res["fuzzy_unavailable"] = self.index_error
        return res

    def _check_sha(self, sha: str) -> dict:
        hits = self.sha_hits(sha)
        seen = {(h[0], h[1]) for h in hits}
        res = {
            "repo": hits[0][0] if hits else None,
            "pr": hits[0][1] if hits else None,
            "sha": sha,
            "verdict": "dup" if hits else "new",
            "action": ACTION["dup" if hits else "new"],
            "reason": "pr_already_mined" if hits else "unseen",
            "reason_text": f"该 commit 已出现在 {len(seen)} 个 (repo, PR) 里" if hits else "该 commit 没见过",
            "matches": [{"dataset": h[2], "task_id": h[3]} for h in hits],
            "repo_used_prs": len({h[1] for h in hits}),
            "similar": [],
        }
        return res

    # ---------- 元信息 ----------
    def meta(self) -> dict:
        try:
            return dict(self.con.execute("SELECT k, v FROM meta").fetchall())
        except sqlite3.Error:
            return {}
