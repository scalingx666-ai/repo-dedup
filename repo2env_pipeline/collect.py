"""阶段 3：把一个仓库的 merged PR 元数据抓到 meta/<owner>__<repo>.json（可续跑）。"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import gh
from .paths import Workdir


def _norm(node: dict, owner: str, name: str) -> dict:
    files = [f["path"] for f in ((node.get("files") or {}).get("nodes") or []) if f and f.get("path")]
    body = node.get("body") or ""
    return {
        "number": node["number"], "title": node.get("title") or "", "body": body[:12000],
        "url": node.get("url") or f"https://github.com/{owner}/{name}/pull/{node['number']}",
        "merged_at": node.get("mergedAt"), "is_draft": bool(node.get("isDraft")),
        "base_sha": node.get("baseRefOid") or "", "head_sha": node.get("headRefOid") or "",
        "base_ref": node.get("baseRefName") or "", "changed_files": files,
    }


def collect_repo(wd: Workdir, repo: str, pages: int = 2) -> tuple[str, int]:
    owner, name = repo.split("/", 1)
    mp = wd.meta / f"{owner}__{name}.json"
    state = {"repo": repo, "prs": [], "end_cursor": None, "has_next": False, "pages": 0, "error": None}
    if mp.exists():
        try:
            state = json.loads(mp.read_text())
        except json.JSONDecodeError:
            pass
    if state.get("pages", 0) >= pages or (state.get("pages", 0) > 0 and not state.get("has_next")):
        return "done", len(state["prs"])

    cursor, seen = state.get("end_cursor"), {p["number"] for p in state["prs"]}
    while state["pages"] < pages:
        if state["pages"] > 0 and not state.get("has_next"):
            break
        obj = gh.pr_page(owner, name, cursor)
        if obj == "SKIP":
            state["error"] = "skip"
            break
        if not obj or "pullRequests" not in obj:
            state["error"] = "empty_or_transient"
            break
        conn = obj["pullRequests"]
        for nd in conn.get("nodes") or []:
            if not nd or nd["number"] in seen:
                continue
            seen.add(nd["number"])
            state["prs"].append(_norm(nd, owner, name))
        pi = conn.get("pageInfo") or {}
        cursor = pi.get("endCursor")
        state["end_cursor"] = cursor
        state["has_next"] = bool(pi.get("hasNextPage"))
        state["pages"] += 1
        if not state["has_next"]:
            break
    mp.write_text(json.dumps(state, ensure_ascii=False))
    return "ok", len(state["prs"])


def collect(wd: Workdir, pages: int = 2, workers: int = 5) -> dict:
    wd.ensure()
    pool = json.loads(wd.pool.read_text()) if wd.pool.exists() else []
    repos = [r["repo"] if isinstance(r, dict) else r for r in pool]
    if not repos:
        raise SystemExit(f"{wd.pool} 是空的：先跑 shortlist，或手写一个 repo 列表")
    print(f"collect {len(repos)} repos, pages<={pages}", flush=True)
    counts: dict[str, int] = {}
    total = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(collect_repo, wd, r, pages): r for r in repos}
        for i, f in enumerate(as_completed(futs), 1):
            st, n = f.result()
            counts[st] = counts.get(st, 0) + 1
            total += n
            if i % 10 == 0 or i == len(repos):
                print(f"  {i}/{len(repos)} {counts} prs={total}", flush=True)
    return {"repos": len(repos), "prs": total, **counts}
