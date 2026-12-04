"""用 gh CLI 走 GraphQL 补仓库描述（比手写 HTTP 稳，天然复用 gh 的认证与代理）。

    python3 enrich_gh.py                 # → data/gh_meta.jsonl（逐批落盘）
    python3 enrich_gh.py --merge         # 合并进 data/repos_enriched.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
OUT = DATA / "gh_meta.jsonl"
BATCH = 80
FIELDS = ("nameWithOwner description stargazerCount isArchived "
          "primaryLanguage{name} repositoryTopics(first:10){nodes{topic{name}}}")


def query_for(chunk: list[str]) -> str:
    parts = []
    for i, full in enumerate(chunk):
        owner, name = full.split("/", 1)
        parts.append(f'r{i}: repository(owner:"{owner}", name:"{name}") {{ {FIELDS} }}')
    return "query {\n" + "\n".join(parts) + "\n}"


def call(q: str) -> dict:
    p = subprocess.run(["gh", "api", "graphql", "-f", f"query={q}"],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout)[:200])
    return json.loads(p.stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()

    if a.merge:
        rows = list(csv.DictReader((DATA / "used_repos.csv").open()))
        meta = {}
        if OUT.exists():
            for line in OUT.open():
                line = line.strip()
                if line:
                    n = json.loads(line)
                    meta[n["nameWithOwner"].lower()] = n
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
        print(f"{dest}: {sum(1 for r in out if r['description'])}/{len(out)} 有描述")
        return 0

    rows = list(csv.DictReader((DATA / "used_repos.csv").open()))
    repos = [r["repo"] for r in rows]
    done = {}
    if OUT.exists():
        for line in OUT.open():
            line = line.strip()
            if line:
                n = json.loads(line)
                done[n["nameWithOwner"].lower()] = n
    print(f"已缓存 {len(done)}，共 {len(repos)}", flush=True)

    def fetch(chunk: list[str], fh) -> int:
        """批量取；整批报错就二分，单个仓库仍失败则跳过（已删/改名）。"""
        if not chunk:
            return 0
        try:
            payload = call(query_for(chunk))
        except Exception as e:
            if len(chunk) == 1:
                print(f"    跳过 {chunk[0]}（{str(e)[:60]}）", flush=True)
                return 0
            mid = len(chunk) // 2
            time.sleep(0.3)
            return fetch(chunk[:mid], fh) + fetch(chunk[mid:], fh)
        n = 0
        for node in (payload.get("data") or {}).values():
            if node and node.get("nameWithOwner"):
                fh.write(json.dumps(node, ensure_ascii=False) + "\n")
                done[node["nameWithOwner"].lower()] = node
                n += 1
        fh.flush()
        return n

    with OUT.open("a") as fh:
        for i in range(0, len(repos), BATCH):
            chunk = [r for r in repos[i:i + BATCH] if r.lower() not in done]
            if not chunk:
                continue
            fetch(chunk, fh)
            print(f"  {min(i+BATCH, len(repos))}/{len(repos)} 命中 {len(done)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
