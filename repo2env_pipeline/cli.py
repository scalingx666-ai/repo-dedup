"""r2e-pipeline：repo → Harbor 环境的完整流水线（含生成前查重）。

    r2e-pipeline --workdir ./r2e-work run --org lifesci-med-chem --dataset domain-repo-envs

分阶段跑：

    search → shortlist → collect → diffs → gate → generate → audit → validate
"""
from __future__ import annotations

import argparse
import json
import sys

from . import audit as audit_mod
from . import collect as collect_mod
from . import diffs as diffs_mod
from . import discover, generate as gen_mod, validate as val_mod
from .paths import Workdir

VERSION = "0.1.0"


def _read_only(value: str | None) -> set[str] | None:
    """--only 支持 'a/b,c/d' 或一个每行一个仓库的文件。"""
    if not value:
        return None
    from pathlib import Path

    p = Path(value)
    raw = p.read_text() if p.exists() else value.replace(",", " ")
    return {x.strip() for x in raw.replace(",", " ").split() if x.strip()}


def _gate_preview(wd: Workdir, data_dir: str | None) -> dict:
    from pathlib import Path

    from repodedup.cli import default_data_dir, ensure_data
    from repodedup.search import Deduper

    base = Path(data_dir) if data_dir else default_data_dir()
    if not (base / "task_index.db").exists():
        ensure_data(base, quiet=True)
    deduper = Deduper(base / "task_index.db", base / "hybrid")

    rows, counts = [], {"dup": 0, "candidates": 0}
    for mf in sorted(wd.meta.glob("*.json")):
        m = json.loads(mf.read_text())
        repo = m["repo"]
        o, n = repo.split("/", 1)
        for p in m["prs"]:
            if not gen_mod.prefilter(p):
                continue
            dp = wd.diffs / f"{o}__{n}" / f"{p['number']}.diff"
            if not dp.exists() or not dp.read_text(errors="replace").strip():
                continue
            counts["candidates"] += 1
            r = deduper.check(f"{repo}#{p['number']}", fuzzy=False)
            if r["verdict"] == "dup":
                counts["dup"] += 1
                rows.append({"repo": repo, "pr": p["number"],
                             "dataset": r["matches"][0]["dataset"], "task_id": r["matches"][0]["task_id"]})
    out = {"candidates": counts["candidates"], "dup": counts["dup"],
           "fresh": counts["candidates"] - counts["dup"], "skipped": rows}
    (wd.root / "gate_preview.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"候选 {out['candidates']}，重复 {out['dup']}，可做 {out['fresh']} -> {wd.root / 'gate_preview.json'}")
    return out


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="r2e-pipeline", description="repo -> Harbor env 流水线")
    ap.add_argument("--workdir", default="./r2e-work", help="工作目录（默认 ./r2e-work）")
    ap.add_argument("--dedup-data", help="查重索引目录（默认 ~/.cache/repo-dedup 或 ./data）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 摘要")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="发现候选仓库")
    s.add_argument("--preset", default="lifesci", choices=sorted(discover.PRESETS))
    s.add_argument("--pages", type=int, default=3)
    s.add_argument("--query", action="append", help="追加 GitHub 仓库搜索式，可多次")

    sl = sub.add_parser("shortlist", help="打分过滤并选 pool")
    sl.add_argument("--top", type=int, default=160)
    sl.add_argument("--pool-size", type=int, default=60)
    sl.add_argument("--min-merged", type=int, default=40)
    sl.add_argument("--no-count-prs", action="store_true")

    c = sub.add_parser("collect", help="抓 merged PR 元数据")
    c.add_argument("--pages", type=int, default=2)
    c.add_argument("--workers", type=int, default=5)

    df = sub.add_parser("diffs", help="抓 PR diff")
    df.add_argument("--workers", type=int, default=4)
    df.add_argument("--per-repo", type=int, default=120)
    df.add_argument("--clone-timeout", type=int, default=400)
    df.add_argument("--via-api", action="store_true",
                    help="走 REST diff，不克隆（大仓库/无本地克隆时快得多）")
    df.add_argument("--only", help="只处理这些仓库：逗号分隔，或每行一个的文件")

    g = sub.add_parser("gate", help="只看查重结果，不生成")
    g.set_defaults(no_dedup=False)

    ge = sub.add_parser("generate", help="生成 Harbor 环境（内置查重）")
    ge.add_argument("--org", required=True)
    ge.add_argument("--dataset", required=True)
    ge.add_argument("--visibility", default="public", choices=["public", "private"])
    ge.add_argument("--max-files", type=int, default=5)
    ge.add_argument("--min-loc", type=int, default=3)
    ge.add_argument("--limit", type=int, default=100000)
    ge.add_argument("--no-dedup", action="store_true")

    a = sub.add_parser("audit", help="结构审计 + A/B/C 分层")

    v = sub.add_parser("validate", help="抽样验收")
    v.add_argument("--per-repo", type=int, default=2)
    v.add_argument("--seed", type=int, default=11)
    v.add_argument("--tier", default="A")

    r = sub.add_parser("run", help="串起全流程")
    r.add_argument("--org", required=True)
    r.add_argument("--dataset", required=True)
    r.add_argument("--preset", default="lifesci", choices=sorted(discover.PRESETS))
    r.add_argument("--top", type=int, default=160)
    r.add_argument("--pool-size", type=int, default=60)
    r.add_argument("--pages", type=int, default=2)
    r.add_argument("--per-repo", type=int, default=120)
    r.add_argument("--max-files", type=int, default=5)
    r.add_argument("--no-dedup", action="store_true")
    r.add_argument("--skip", default="", help="跳过的阶段，逗号分隔：search,shortlist,collect,diffs")
    return ap


def _hoist(argv: list[str]) -> list[str]:
    """允许 --workdir/--dedup-data 写在子命令后面（argparse 默认只认前面）。"""
    out, globals_ = [], []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--workdir", "--dedup-data"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{a} 需要一个值")
            globals_ += [a, argv[i + 1]]
            i += 2
            continue
        if a == "--json":
            globals_.append(a)
            i += 1
            continue
        out.append(a)
        i += 1
    return globals_ + out


def main(argv=None) -> int:
    argv = _hoist(list(sys.argv[1:] if argv is None else argv))
    args = build_parser().parse_args(argv)
    wd = Workdir(args.workdir).ensure()
    summary = {"stage": args.cmd, "workdir": str(wd.root), "version": VERSION}

    if args.cmd == "search":
        discover.search(wd, args.preset, args.pages, args.query)
        summary["raw"] = str(wd.raw)
    elif args.cmd == "shortlist":
        summary.update(discover.shortlist(wd, args.top, args.pool_size, args.min_merged,
                                          count_prs=not args.no_count_prs))
    elif args.cmd == "collect":
        summary.update(collect_mod.collect(wd, args.pages, args.workers))
    elif args.cmd == "diffs":
        only = _read_only(args.only)
        if args.via_api:
            summary.update(diffs_mod.fetch_diffs_api(wd, max(args.workers, 8), args.per_repo, only))
        else:
            summary.update(diffs_mod.fetch_diffs(wd, args.workers, args.per_repo,
                                                 args.clone_timeout, only))
    elif args.cmd == "gate":
        summary.update(_gate_preview(wd, args.dedup_data))
    elif args.cmd == "generate":
        summary.update(gen_mod.generate(wd, args.org, args.dataset, args.visibility,
                                        args.max_files, args.min_loc, args.limit,
                                        use_dedup=not args.no_dedup, dedup_data=args.dedup_data))
    elif args.cmd == "audit":
        summary.update(audit_mod.audit(wd))
    elif args.cmd == "validate":
        summary.update(val_mod.validate(wd, args.per_repo, args.seed, args.tier))
    elif args.cmd == "run":
        skip = {s.strip() for s in args.skip.split(",") if s.strip()}
        if "search" not in skip:
            discover.search(wd, args.preset, args.pages)
        if "shortlist" not in skip:
            discover.shortlist(wd, args.top, args.pool_size, 40, count_prs=True)
        if "collect" not in skip:
            collect_mod.collect(wd, args.pages, 5)
        if "diffs" not in skip:
            diffs_mod.fetch_diffs(wd, 4, args.per_repo)
        gen_mod.generate(wd, args.org, args.dataset, "public", args.max_files, 3, 100000,
                         use_dedup=not args.no_dedup, dedup_data=args.dedup_data)
        audit_mod.audit(wd)
        val_mod.validate(wd, 2, 11, "A")

    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
