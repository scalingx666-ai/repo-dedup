"""阶段 5：候选 PR → Harbor 环境（调 repo2rlenv 的 pr_diff 管线），生成前先过查重闸门。"""
from __future__ import annotations

import json
import re
import sys
import types
from pathlib import Path

from .paths import Workdir

TEST_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|test_[^/]+\.py)/|^test_|_test\.", re.I)
DOC_RE = re.compile(r"(?:^|/)(?:docs?|examples?)/|\.(?:md|rst|txt|ipynb)$", re.I)
REV_RE = re.compile(r"^revert |^chore\(deps\)|^Bump ", re.I)
NOISE_RE = re.compile(r"(pre-commit autoupdate|update pre-commit|\[pre-commit\.ci\]|dependabot|renovate)", re.I)


def prefilter(p: dict, max_files: int = 5) -> bool:
    if p["is_draft"]:
        return False
    files = p["changed_files"]
    if not files or len(files) > max_files:
        return False
    if not p["merged_at"] or not p["base_sha"]:
        return False
    title = p["title"] or ""
    if REV_RE.match(title) or NOISE_RE.search(title):
        return False
    if len(title.split()) < 5 and not (p["body"] or "").strip():
        return False
    if all(TEST_RE.search(x) for x in files):
        return False
    if all(DOC_RE.search(x) for x in files):
        return False
    return True


def _deduper(data_dir: str | None):
    """返回 (Deduper|None, 说明)。索引缺失时尝试从 HF 拉，失败就退化为不做闸门。"""
    try:
        from repodedup.cli import default_data_dir, ensure_data
        from repodedup.search import Deduper
    except Exception as e:  # pragma: no cover
        return None, f"repodedup 不可用: {e}"
    d = Path(data_dir) if data_dir else default_data_dir()
    try:
        if not (d / "task_index.db").exists():
            ensure_data(d, quiet=True)
        return Deduper(d / "task_index.db", d / "hybrid"), f"index={d}"
    except Exception as e:
        return None, f"索引不可用（{type(e).__name__}: {e}）"


def generate(wd: Workdir, org: str, dataset: str, visibility: str = "public",
             max_files: int = 5, min_loc: int = 3, limit: int = 100000,
             use_dedup: bool = True, dedup_data: str | None = None) -> dict:
    try:
        from repo2rlenv.github import PullRequestSummary
        from repo2rlenv.spec.input import GenerationInput, OutputSpec, PipelineSpec, RepoSpec
        from repo2rlenv.spec.options import PRDiffOptions
        import repo2rlenv.pipelines.pr_diff as pd
    except ImportError as e:
        raise SystemExit(f"需要 repo2rlenv（pip install repo2rlenv>=0.9.6）：{e}")

    wd.ensure()
    deduper, dedup_note = (None, "disabled")
    if use_dedup:
        deduper, dedup_note = _deduper(dedup_data)
        print(f"dedup: {dedup_note}", flush=True)
        if deduper is None:
            print("警告：查重不可用，本次不做重复过滤", file=sys.stderr)

    opts = PRDiffOptions(limit=limit, emit_harbor_env=True, max_files_per_pr=max_files,
                         min_loc_changed=min_loc)
    fake = types.ModuleType("fake_provider")
    pd.provider_for = lambda repo: fake
    pd.resolve_repo_token = lambda repo, auth: None

    gate_rows, stats = [], []
    for mf in sorted(wd.meta.glob("*.json")):
        d = json.loads(mf.read_text())
        repo = d["repo"]
        o, n = repo.split("/", 1)
        prs, diffs, skipped = [], {}, []
        for p in d["prs"]:
            if not prefilter(p, max_files):
                continue
            dp = wd.diffs / f"{o}__{n}" / f"{p['number']}.diff"
            if not dp.exists():
                continue
            # 增量跑：这个 PR 之前已经生成过 env 就跳过（重跑不再生成一遍）
            if (wd.tasks / f"{o}__{n}-{p['number']}").exists():
                continue
            txt = dp.read_text(encoding="utf-8", errors="replace")
            if not txt.strip():
                continue
            if deduper is not None:
                r = deduper.check(f"{repo}#{p['number']}", fuzzy=False)
                if r["verdict"] == "dup":
                    skipped.append({"repo": repo, "pr": p["number"], "dataset": r["matches"][0]["dataset"],
                                    "task_id": r["matches"][0]["task_id"]})
                    continue
            prs.append(PullRequestSummary(
                number=p["number"], title=p["title"] or "", body=p["body"] or "", state="MERGED",
                merged_at=p["merged_at"], base_ref=p["base_ref"] or "HEAD", base_sha=p["base_sha"],
                head_sha=p["head_sha"] or "", is_draft=bool(p["is_draft"]),
                url=p["url"] or f"https://github.com/{o}/{n}/pull/{p['number']}",
                changed_files=p["changed_files"]))
            diffs[p["number"]] = txt
        gate_rows += skipped
        if not prs:
            stats.append({"repo": repo, "candidates": 0, "dup_skipped": len(skipped), "emitted": 0})
            print(f"  {repo:42s} cand=0  dup={len(skipped):3d}", flush=True)
            continue

        fake.list_merged_prs = lambda owner, name, prs=prs, **kw: prs
        fake.fetch_pr_diff = lambda owner, name, number, diffs=diffs, **kw: diffs.get(number, "")
        gi = GenerationInput(
            repo=RepoSpec(url=f"https://github.com/{o}/{n}"),
            pipeline=PipelineSpec(name="pr_diff"),
            output=OutputSpec(destination=str(wd.tasks), org=org, dataset_name=dataset,
                              visibility=visibility))
        before = {x.name for x in wd.tasks.iterdir() if x.is_dir()}
        res = pd.PRDiffPipeline(gi, opts).run(wd.tasks)
        after = {x.name for x in wd.tasks.iterdir() if x.is_dir()}
        stats.append({"repo": repo, "candidates": res.candidates, "dup_skipped": len(skipped),
                      "emitted": res.emitted, "new_dirs": len(after - before),
                      "skip_reasons": getattr(res, "skip_reasons", {})})
        reasons = getattr(res, "skip_reasons", {}) or {}
        top = ",".join(f"{k}:{v}" for k, v in sorted(reasons.items(), key=lambda x: -x[1])[:2])
        print(f"  {repo:42s} cand={res.candidates:4d} dup={len(skipped):3d} emit={res.emitted:4d}"
              f"{('  ' + top) if top else ''}", flush=True)

    report = {"dedup": dedup_note, "skipped": gate_rows, "stats": stats,
              "total_skipped": len(gate_rows)}
    (wd.root / "gate_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    (wd.root / "gen_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    total_dirs = len([x for x in wd.tasks.iterdir() if x.is_dir()])
    print(f"TOTAL dirs {total_dirs} emitted {sum(s.get('emitted', 0) for s in stats)} "
          f"dup_skipped {len(gate_rows)}")
    return {"tasks": total_dirs, "dup_skipped": len(gate_rows)}
