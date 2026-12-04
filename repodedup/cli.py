"""命令行入口：给人和 agent 共用。

    repo-dedup check  scverse/squidpy#355 --json
    repo-dedup gate   plan.txt --todo todo.txt --skip skip.txt
    repo-dedup pool   --repo scverse/squidpy --prs prs.txt
    repo-dedup stats  --json
    repo-dedup ensure                 # 数据缺了就从 HF 拉

退出码：0 正常；2 参数/数据错误；3 `--fail-on-dup` 且命中重复。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

from .search import Deduper

ROOT = Path(__file__).resolve().parent.parent
HF_REPO = "scalingX/repo-dedup-index"


def default_data_dir() -> Path:
    env = os.environ.get("REPO_DEDUP_DATA")
    if env:
        return Path(env)
    if (ROOT / "data" / "task_index.db").exists():
        return ROOT / "data"
    return Path.home() / ".cache" / "repo-dedup"


def ensure_data(data_dir: Path, quiet: bool = False) -> Path:
    db = data_dir / "task_index.db"
    if db.exists():
        return db
    data_dir.mkdir(parents=True, exist_ok=True)
    if not quiet:
        print(f"本地没有索引，从 HF 拉 {HF_REPO} ...", file=sys.stderr)
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        sys.exit("缺少 huggingface_hub，装一下：pip install huggingface_hub")
    snapshot_download(repo_id=HF_REPO, repo_type="dataset", local_dir=str(data_dir),
                      allow_patterns=["task_index.db", "used_repos.csv", "datasets.csv", "hybrid/*"])
    if not db.exists():
        sys.exit(f"下载后仍找不到 {db}")
    return db


def open_deduper(args) -> Deduper:
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    db = data_dir / "task_index.db"
    if not db.exists():
        db = ensure_data(data_dir, quiet=args.quiet)
    index_dir = None if args.no_fuzzy else data_dir / "hybrid"
    return Deduper(db, index_dir)


def render(res: dict, k: int, quiet: bool) -> None:
    if quiet:
        return
    head = f"{res['verdict'].upper():6s} {res['repo'] or res.get('sha', '')}"
    if res.get("pr"):
        head += f"#{res['pr']}"
    head += f"   -> {res['action']}"
    print(head)
    for m in res["matches"]:
        print(f"         已在 {m['dataset'].split('/')[-1]}  task={m['task_id']}")
    if res["verdict"] == "known":
        print(f"         该仓库采过 {res['repo_used_prs']} 个 PR")
    for s in res["similar"][:k]:
        print(f"         ~ {s['similarity']:.3f}  {s['repo']:40s} 已采 {s['used_prs']} PR  {s['domain']}")


def emit(res, args) -> None:
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        render(res, args.k, args.quiet)


def cmd_check(args) -> int:
    d = open_deduper(args)
    targets = list(args.targets)
    if getattr(args, "file", None):
        targets += [t for t in _read_plan(Path(args.file))]
    if not targets:
        sys.exit("check 至少要给一个 target，或用 --file")
    results = [d.check(t, k=args.k, fuzzy=not args.no_fuzzy) for t in targets]
    if args.json:
        if len(results) > 1:
            print(json.dumps(results, ensure_ascii=False, indent=1))
        else:
            emit(results[0], args)
    else:
        for r in results:
            emit(r, args)
        dup = sum(1 for r in results if r["verdict"] == "dup")
        if not args.quiet:
            print(f"\n合计 {len(results)}: dup {dup}, 其余 {len(results) - dup}")
    if args.fail_on_dup and any(r["verdict"] == "dup" for r in results):
        return 3
    return 0


def _read_plan(path: Path) -> list[str]:
    items = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("{"):
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            repo, pr = o.get("repo"), o.get("pr")
            items.append(f"{repo}#{pr}" if pr is not None else str(repo))
        else:
            items.append(line)
    return items


def cmd_gate(args) -> int:
    """给流水线用：吃一份候选清单，吐出 todo / skip 两份。"""
    d = open_deduper(args)
    targets = _read_plan(Path(args.plan))
    todo, skip, rows = [], [], []
    for t in targets:
        r = d.check(t, k=args.k, fuzzy=not args.no_fuzzy)
        rows.append(r)
        (skip if r["verdict"] == "dup" else todo).append(r)

    if args.todo:
        Path(args.todo).write_text("".join(
            f"{r['repo']}#{r['pr']}\n" if r["pr"] is not None else f"{r['repo']}\n" for r in todo))
    if args.skip:
        Path(args.skip).write_text("".join(
            f"{r['repo']}#{r['pr']}\t{r['matches'][0]['dataset']}\n" if r["matches"] else f"{r['repo']}\n"
            for r in skip))
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["repo", "pr", "verdict", "action", "reason", "datasets", "similar_top"])
            for r in rows:
                w.writerow([r["repo"], r["pr"] or "", r["verdict"], r["action"], r["reason"],
                            ";".join(m["dataset"] for m in r["matches"]),
                            ";".join(f"{s['repo']}:{s['similarity']}" for s in r["similar"][:2])])

    summary = {
        "total": len(rows),
        "dup": sum(1 for r in rows if r["verdict"] == "dup"),
        "known": sum(1 for r in rows if r["verdict"] == "known"),
        "new": sum(1 for r in rows if r["verdict"] == "new"),
        "todo": len(todo),
        "skip": len(skip),
    }
    if args.json:
        print(json.dumps({"summary": summary, "results": rows}, ensure_ascii=False, indent=1))
    elif not args.quiet:
        print(f"候选 {summary['total']}: dup {summary['dup']} / known {summary['known']} / new {summary['new']}"
              f"  -> 实做 {summary['todo']}，跳过 {summary['skip']}")
    if args.fail_on_dup and summary["dup"]:
        return 3
    return 0


def cmd_pool(args) -> int:
    """从候选 PR 池里减掉已做过的，输出还能做的。"""
    d = open_deduper(args)
    used = set(d.used_prs(args.repo.lower()))
    cand = [int(x) for x in Path(args.prs).read_text().replace(",", " ").split() if x.isdigit()]
    fresh = [p for p in cand if p not in used]
    if args.json:
        print(json.dumps({"repo": args.repo.lower(), "candidate": len(cand), "used": len(cand) - len(fresh),
                          "fresh": len(fresh), "prs": fresh}, ensure_ascii=False))
    else:
        print(f"{args.repo.lower()}: 候选 {len(cand)}，已做 {len(cand) - len(fresh)}，可做 {len(fresh)}")
        if args.out:
            Path(args.out).write_text("\n".join(map(str, fresh)) + "\n")
        else:
            print(" ".join(map(str, fresh)))
    return 0


def cmd_stats(args) -> int:
    d = open_deduper(args)
    m = d.meta()
    dup_groups = d.con.execute(
        "SELECT COUNT(*) FROM (SELECT repo,pr FROM tasks GROUP BY repo,pr HAVING COUNT(*)>1)").fetchone()[0]
    out = {
        "tasks": int(m.get("tasks", 0)),
        "unique_pr": int(m.get("unique_pr", 0)),
        "repos": int(m.get("repos", 0)),
        "datasets": int(m.get("datasets", 0)),
        "duplicated_pr_groups": dup_groups,
        "fuzzy": d.index is not None,
        "fuzzy_error": d.index_error,
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print(f"任务 {out['tasks']:,} 条 | 唯一 (repo,PR) {out['unique_pr']:,} | repo {out['repos']:,} "
              f"| dataset {out['datasets']}")
        print(f"被重复做过的 (repo,PR): {dup_groups:,} 组 | 模糊层: "
              f"{'on' if out['fuzzy'] else (out['fuzzy_error'] or 'off')}")
    return 0


def cmd_ensure(args) -> int:
    db = ensure_data(Path(args.data_dir) if args.data_dir else default_data_dir(), quiet=args.quiet)
    print(db)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="repo-dedup",
                                 description="repo->env 去重：精确 (repo,PR) 主键 + 混合检索")
    ap.add_argument("--data-dir", help="索引目录（默认 ./data 或 ~/.cache/repo-dedup）")
    ap.add_argument("--no-fuzzy", action="store_true", help="只做精确判定（不需要 numpy/sklearn）")
    ap.add_argument("-k", type=int, default=5, help="相似仓库条数，默认 5")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--quiet", action="store_true", help="不打印过程，只留结果/退出码")
    ap.add_argument("--fail-on-dup", action="store_true", help="命中重复时退出码 3")
    sub = ap.add_subparsers(dest="cmd")

    c = sub.add_parser("check", help="查一个或多个候选")
    c.add_argument("targets", nargs="*", help="owner/repo#123 / PR 链接 / owner/repo / commit sha")
    c.add_argument("--file", help="候选清单，每行一个（兼容旧用法）")
    c.set_defaults(func=cmd_check)

    g = sub.add_parser("gate", help="批量闸门：候选清单 -> todo / skip")
    g.add_argument("plan", help="每行 owner/repo#123 或 JSONL{repo,pr}")
    g.add_argument("--todo", help="可做的写到这个文件")
    g.add_argument("--skip", help="跳过的写到这个文件")
    g.add_argument("--csv", help="逐条判定明细")
    g.set_defaults(func=cmd_gate)

    p = sub.add_parser("pool", help="从 PR 池里减掉已做过的")
    p.add_argument("--repo", required=True)
    p.add_argument("--prs", required=True, help="候选 PR 号文件（空格/逗号/换行分隔）")
    p.add_argument("--out", help="把可做的写进文件")
    p.set_defaults(func=cmd_pool)

    s = sub.add_parser("stats", help="索引规模")
    s.set_defaults(func=cmd_stats)

    e = sub.add_parser("ensure", help="缺数据时从 HF 拉")
    e.set_defaults(func=cmd_ensure)
    return ap


SUBS = {"check", "gate", "pool", "stats", "ensure"}
BOOL_FLAGS = {"--json": "json", "--quiet": "quiet", "--no-fuzzy": "no_fuzzy", "--fail-on-dup": "fail_on_dup"}
VAL_FLAGS = {"--data-dir": "data_dir", "-k": "k"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # 兼容旧用法：dedup.py owner/repo#1 --stats
    if "--stats" in argv:
        argv = ["stats"] + [a for a in argv if a != "--stats"]

    # 全局参数允许写在子命令后面（argparse 默认不行），先摘出来
    rest, g = [], {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in BOOL_FLAGS:
            g[BOOL_FLAGS[a]] = True
        elif a in VAL_FLAGS:
            if i + 1 >= len(argv):
                sys.exit(f"{a} 需要一个值")
            g[VAL_FLAGS[a]] = argv[i + 1]
            i += 1
        else:
            rest.append(a)
        i += 1

    if rest and not rest[0].startswith("-") and rest[0] not in SUBS:
        rest.insert(0, "check")
    ap = build_parser()
    args = ap.parse_args(rest)
    for k, v in g.items():
        setattr(args, k, v)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 1
    return args.func(args)
