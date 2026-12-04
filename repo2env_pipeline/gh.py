"""GitHub 访问：全部走 `gh` CLI（不自带 token，不在代码里存凭据）。"""
from __future__ import annotations

import json
import subprocess
import time
import sys

RETRY_HINTS = ("rate limit", "429", "secondary", "abuse", "502", "503", "timeout", "internal")


def gh(args: list[str], retries: int = 5, timeout: int = 90):
    """调用 gh，限流/5xx 指数退避；其余错误返回 None。"""
    for i in range(retries):
        try:
            p = subprocess.run(["gh"] + args, capture_output=True, text=True, timeout=timeout)
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            time.sleep(2 * (i + 1))
            if i == retries - 1:
                print(f"gh failed: {e}", file=sys.stderr)
                return None
            continue
        if p.returncode == 0:
            try:
                return json.loads(p.stdout)
            except json.JSONDecodeError:
                time.sleep(1)
                continue
        low = (p.stderr or "").lower()
        if any(k in low for k in RETRY_HINTS):
            time.sleep(5 * (i + 1))
            continue
        print(f"gh error: {p.stderr.strip()[:200]}", file=sys.stderr)
        return None
    return None


PR_QUERY = """query($o:String!,$n:String!,$c:String){repository(owner:$o,name:$n){
pullRequests(states:MERGED,first:100,orderBy:{field:UPDATED_AT,direction:DESC},after:$c){
nodes{number title body url mergedAt isDraft baseRefOid headRefOid baseRefName files(first:12){nodes{path}}}
pageInfo{hasNextPage endCursor}}}}"""


def pr_page(owner: str, name: str, cursor: str | None):
    args = ["api", "graphql", "-f", f"query={PR_QUERY}", "-F", f"o={owner}", "-F", f"n={name}"]
    if cursor:
        args += ["-F", f"c={cursor}"]
    d = gh(args)
    if not isinstance(d, dict):
        return None
    if "errors" in d:
        return "SKIP"
    return (d.get("data") or {}).get("repository")


def search_repos(query: str, pages: int = 3, per_page: int = 50) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        d = gh(["api", "-X", "GET", "search/repositories", "-f", f"q={query}", "-f", "sort=stars",
                "-f", "order=desc", "-f", f"per_page={per_page}", "-f", f"page={page}"])
        if not d:
            break
        items = d.get("items") or []
        out += items
        if len(items) < per_page:
            break
        time.sleep(1.2)
    return out


def count_issues(query: str) -> int:
    d = gh(["api", "-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=1"])
    return int((d or {}).get("total_count", 0))


def repo_meta(repo: str) -> dict | None:
    return gh(["api", f"repos/{repo}"])


def rate_limit() -> dict:
    return gh(["api", "rate_limit"]) or {}
