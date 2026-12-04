"""阶段 7：抽样验收——oracle patch 能 apply、oracle 得 1.0、负例得分更低。"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from .paths import Workdir


def _run(cmd, cwd=None, timeout=300, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)


def _sample(rows: list[dict], per_repo: int, seed: int, tier: str) -> list[dict]:
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r["tier"] == tier:
            by.setdefault(r["repo"], []).append(r)
    rng = random.Random(seed)
    out = []
    for lst in by.values():
        rng.shuffle(lst)
        out += lst[:per_repo]
    return out


def validate(wd: Workdir, per_repo: int = 2, seed: int = 11, tier: str = "A") -> dict:
    if not wd.manifest.exists():
        raise SystemExit(f"缺少 {wd.manifest}：先跑 audit")
    rows = [json.loads(line) for line in wd.manifest.read_text().splitlines() if line.strip()]
    sample = _sample(rows, per_repo, seed, tier)
    print(f"sample {len(sample)} tasks over {len({r['repo'] for r in sample})} repos", flush=True)

    results = []
    for r in sample:
        d = wd.tasks / r["task"]
        try:
            t = tomllib.loads((d / "task.toml").read_text())
            repo = t["metadata"]["repo2env"]["repo"]
            base = t["metadata"]["repo2env"]["ref"]
            o, n = repo.split("/")
            cdir = wd.clones / f"{o}__{n}"
            rec = {"task": r["task"], "repo": repo, "apply": False,
                   "oracle_reward": None, "neg_reward": None}
            if not cdir.exists():
                rec["note"] = "no clone"
                results.append(rec)
                continue
            tmp = Path(tempfile.mkdtemp(prefix="val-"))
            try:
                with (tmp / "t.tar").open("wb") as f:
                    p = subprocess.run(["git", "-C", str(cdir), "archive", base],
                                       stdout=f, stderr=subprocess.PIPE)
                if p.returncode != 0:
                    rec["note"] = "archive_fail " + p.stderr.decode()[:80]
                    results.append(rec)
                    continue
                subprocess.run(["tar", "-xf", str(tmp / "t.tar"), "-C", str(tmp)], check=True)
                patch = (d / "tests/oracle.patch").read_bytes()
                (tmp / "o.patch").write_bytes(patch)
                ap = _run(["git", "apply", "--check", "-p1", str(tmp / "o.patch")], cwd=tmp)
                rec["apply"] = ap.returncode == 0
                if ap.returncode != 0:
                    rec["note"] = "apply: " + ap.stderr[:100]

                out = tmp / "out"
                out.mkdir()
                env = dict(os.environ, R2E_W_JUDGE="0")
                _run([sys.executable, str(d / "tests/verifier.py"), str(tmp / "o.patch"),
                      str(tmp / "o.patch"), str(d / "instruction.md"), "--out-dir", str(out)], env=env)
                dj = out / "reward-details.json"
                rec["oracle_reward"] = json.loads(dj.read_text())["diagnostic_similarity"] if dj.exists() else None

                parts = re.split(r"(?m)^(?=diff --git )", patch.decode("utf-8", "replace"))
                neg = "\n".join(parts[:-1]) if len(parts) > 2 else ""
                (tmp / "n.patch").write_text(neg)
                _run([sys.executable, str(d / "tests/verifier.py"), str(tmp / "o.patch"),
                      str(tmp / "n.patch"), str(d / "instruction.md"), "--out-dir", str(out)], env=env)
                dj2 = out / "reward-details.json"
                rec["neg_reward"] = json.loads(dj2.read_text())["diagnostic_similarity"] if dj2.exists() else None
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            results.append(rec)
            print(f"{str(rec['apply']):5s} oracle={rec['oracle_reward']} neg={rec['neg_reward']} "
                  f"{rec['task']} {rec.get('note', '')}", flush=True)
        except Exception as e:
            results.append({"task": r["task"], "repo": r.get("repo"), "error": f"{type(e).__name__}: {e}"[:160]})

    (wd.root / "validation.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    ok = sum(1 for r in results if r.get("apply"))
    one = sum(1 for r in results if r.get("oracle_reward") == 1.0)
    low = sum(1 for r in results if (r.get("neg_reward") or 0) < (r.get("oracle_reward") or 0))
    print(f"\nSUMMARY apply {ok}/{len(results)}  oracle=1.0 {one}/{len(results)}  "
          f"neg<pos {low}/{len(results)}")
    return {"sampled": len(results), "apply": ok, "oracle_1": one, "neg_lt_pos": low}
