"""流水线冒烟测试（不联网、不需要 repo2rlenv）：python3 tests/test_pipeline.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from repo2env_pipeline.audit import audit
from repo2env_pipeline.cli import _hoist
from repo2env_pipeline.generate import prefilter
from repo2env_pipeline.paths import Workdir


def test_prefilter():
    ok = {"number": 1, "title": "Fix the parser when input is empty", "body": "x" * 200,
          "is_draft": False, "merged_at": "2025-01-01", "base_sha": "a" * 40,
          "changed_files": ["src/parser.py"]}
    assert prefilter(ok)
    assert not prefilter({**ok, "is_draft": True})
    assert not prefilter({**ok, "changed_files": ["a.py", "b.py", "c.py", "d.py", "e.py", "f.py"]})
    assert not prefilter({**ok, "changed_files": ["tests/test_x.py"]})
    assert not prefilter({**ok, "title": "Bump lodash from 4.17.20 to 4.17.21"})


def test_hoist():
    assert _hoist(["audit", "--workdir", "/tmp/x"]) == ["--workdir", "/tmp/x", "audit"]
    assert _hoist(["gate", "--dedup-data", "/d", "--json"]) == ["--dedup-data", "/d", "--json", "gate"]


def _make_task(root: Path):
    d = root / "tasks" / "owner__repo-1"
    (d / "solution").mkdir(parents=True)
    (d / "environment").mkdir()
    (d / "tests").mkdir()
    (d / "task.toml").write_text(
        '[task]\nname = "smoke/owner__repo-1"\n\n'
        '[metadata.repo2env]\nrepo = "owner/repo"\nref = "abc"\n')
    (d / "instruction.md").write_text(
        "## Description\n" + "Fix the thing. " * 20 + "\n## Task\nDo it.\n")
    patch = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
             "@@ -1,10 +1,10 @@\n"
             + "".join(f"-old{i}\n+new{i}\n" for i in range(10)))
    (d / "solution/patch.diff").write_text(patch)
    (d / "tests/oracle.patch").write_text(patch)
    for f in ("solution/solve.sh", "environment/Dockerfile", "tests/test.sh",
              "tests/verifier.py", "tests/capture.py", "tests/instruction.md"):
        (d / f).write_text("")


def test_audit(tmp=Path("/tmp/r2e-audit-test")):
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    wd = Workdir(tmp).ensure()
    _make_task(wd.root)
    out = audit(wd)
    assert out["tasks"] == 1 and out["tiers"].get("A") == 1, out
    row = json.loads(wd.manifest.read_text().strip())
    assert row["repo"] == "owner/repo" and row["loc"] == 20


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
