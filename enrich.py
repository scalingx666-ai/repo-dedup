"""给仓库表补 GitHub 描述与 topics（GraphQL 别名批量，100 个仓库/请求）。

这一步决定「向量通道」有没有用：没有描述文本，索引里只有仓库名，
语义查询（"spatial transcriptomics deconvolution"）就退化成关键词匹配。

用法：
    export GITHUB_TOKEN=$(gh auth token)
    python3 enrich.py                    # → data/repos_enriched.csv
    python3 build_hybrid.py --enriched   # 用带描述的版本重建索引
"""
from __future__ import annotations

import csv
import json
import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
API = "https://api.github.com/graphql"
BATCH = 100

FIELDS = ("nameWithOwner description stargazerCount isArchived "
          "primaryLanguage{name} repositoryTopics(first:10){nodes{topic{name}}}")


def build_query(chunk: list[str]) -> str:
    parts = []
    for i, full in enumerate(chunk):
        owner, name = full.split("/", 1)
        owner = owner.replace('"', "")
        name = name.replace('"', "")
        parts.append(f'r{i}: repository(owner:"{owner}", name:"{name}") {{ {FIELDS} }}')
    return "query {\n" + "\n".join(parts) + "\n}"


def gql(token: str, query: str) -> dict:
    body = json.dumps({"query": query}).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Authorization": f"bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "repo-dedup-enrich",
    })
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=90, context=ctx) as r:
        return json.load(r)


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("缺少 GITHUB_TOKEN（classic PAT 带 public_repo 即可）", file=sys.stderr)
        return 2

    rows = list(csv.DictReader((DATA / "used_repos.csv").open()))
    repos = [r["repo"] for r in rows]
    meta: dict[str, dict] = {}
    for i in range(0, len(repos), BATCH):
        chunk = repos[i:i + BATCH]
        q = build_query(chunk)
        for attempt in range(4):
            try:
                payload = gql(token, q)
                if "errors" in payload:
                    print(f"  批次 {i//BATCH} 部分错误: {str(payload['errors'][:1])[:110]}", file=sys.stderr)
                for node in (payload.get("data") or {}).values():
                    if node and node.get("nameWithOwner"):
                        meta[node["nameWithOwner"].lower()] = node
                break
            except Exception as e:
                wait = 5 * (attempt + 1)
                print(f"  批次 {i//BATCH} 失败（{str(e)[:60]}），{wait}s 后重试", file=sys.stderr)
                time.sleep(wait)
        print(f"  {min(i+BATCH, len(repos))}/{len(repos)}  命中 {len(meta)}", flush=True)

    out = []
    for r in rows:
        m = meta.get(r["repo"].lower(), {})
        topics = " ".join(t["topic"]["name"] for t in (m.get("repositoryTopics") or {}).get("nodes", []))
        out.append({**r,
                    "description": (m.get("description") or "").replace("\n", " "),
                    "topics": topics,
                    "stars": m.get("stargazerCount", ""),
                    "archived": m.get("isArchived", ""),
                    "language": (m.get("primaryLanguage") or {}).get("name", "")})
    dest = DATA / "repos_enriched.csv"
    with dest.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    filled = sum(1 for r in out if r["description"])
    print(f"写入 {dest}，{filled}/{len(out)} 个仓库拿到描述")
    return 0


if __name__ == "__main__":
    sys.exit(main())
