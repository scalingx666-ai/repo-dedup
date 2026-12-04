"""阶段 4：按 base...head 抓 PR diff（稀疏克隆 + 只 fetch refs/pull/*/head）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .paths import Workdir

MAX_DIFF = 500_000


def _git(cwd: Path, args: list[str], timeout: int = 180, env=None):
    try:
        p = subprocess.run(["git", "-C", str(cwd)] + args, capture_output=True, timeout=timeout, env=env)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -9, b"", b"timeout"


def diff_path(wd: Workdir, repo: str, num: int) -> Path:
    o, n = repo.split("/", 1)
    return wd.diffs / f"{o}__{n}" / f"{num}.diff"


def _process(wd: Workdir, mf: Path, per_repo: int, clone_timeout: int, skip: set[str]) -> tuple[str, str, int]:
    d = json.loads(mf.read_text())
    repo = d["repo"]
    if repo in skip:
        return "skipped", repo, 0
    o, n = repo.split("/", 1)
    todo = [p for p in d["prs"][:per_repo] if not diff_path(wd, repo, p["number"]).exists()]
    if not todo:
        return "done", repo, 0

    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    cdir = wd.clones / f"{o}__{n}"
    if not (cdir / ".git").exists():
        if cdir.exists():
            shutil.rmtree(cdir, ignore_errors=True)
        rc, _, err = _git(wd.clones, ["clone", "--no-checkout", "--filter=blob:none", "--quiet",
                                      f"https://github.com/{repo}.git", str(cdir)],
                          timeout=clone_timeout, env=env)
        if rc != 0:
            with (wd.root / "clone_skip.txt").open("a") as f:
                f.write(repo + "\n")
            return "clonefail", repo, 0

    refs = [f"refs/pull/{p['number']}/head:refs/d/{p['number']}" for p in todo]
    for i in range(0, len(refs), 60):
        _git(cdir, ["fetch", "--quiet", "origin"] + refs[i:i + 60], 240, env)

    written = 0
    for p in todo:
        dp = diff_path(wd, repo, p["number"])
        dp.parent.mkdir(parents=True, exist_ok=True)
        b, h = p["base_sha"], p["head_sha"]
        rc, data, _ = _git(cdir, ["--no-pager", "diff", f"{b}...{h}"], 120, env)
        if rc != 0 or not data.startswith(b"diff --git") or len(data) > MAX_DIFF:
            dp.write_bytes(b"")
            continue
        dp.write_bytes(data)
        written += 1
    return "ok", repo, written


def fetch_diffs(wd: Workdir, workers: int = 4, per_repo: int = 120, clone_timeout: int = 400) -> dict:
    wd.ensure()
    skip_file = wd.root / "clone_skip.txt"
    skip = set(skip_file.read_text().split()) if skip_file.exists() else set()
    metas = sorted(wd.meta.glob("*.json"))
    if not metas:
        raise SystemExit(f"{wd.meta} 里没有 PR 元数据：先跑 collect")
    print(f"diffs {len(metas)} repos, per_repo<={per_repo}", flush=True)
    counts: dict[str, int] = {}
    written = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_process, wd, m, per_repo, clone_timeout, skip): m for m in metas}
        for i, f in enumerate(as_completed(futs), 1):
            st, repo, n = f.result()
            counts[st] = counts.get(st, 0) + 1
            written += n
            print(f"  {i}/{len(metas)} {st:9s} {n:4d} {repo}", flush=True)
    return {"repos": len(metas), "written": written, **counts}
