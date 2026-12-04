"""不依赖 pytest：python3 tests/test_smoke.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from repodedup.index import HybridIndex
from repodedup.search import Deduper, parse_target
from repodedup.text import tokenize

DATA = ROOT / "data"


def test_tokenize():
    assert tokenize("scverse/squidpy") == ["scverse", "squidpy"]
    assert tokenize("scanpy-python") == ["scanpy"]
    assert tokenize("ScanPy") == ["scanpy"]


def test_parse():
    assert parse_target("scverse/squidpy#355") == ("scverse/squidpy", 355)
    assert parse_target("https://github.com/COMBINE-lab/salmon/pull/216") == ("combine-lab/salmon", 216)
    assert parse_target("omicverse/omicverse 20") == ("omicverse/omicverse", 20)
    assert parse_target("Squidpy") == ("squidpy", None)


def test_exact_and_fuzzy():
    d = Deduper(DATA / "task_index.db", DATA / "hybrid")
    dup = d.check("scverse/squidpy#355")
    assert dup["status"] == "DUP" and dup["exact_hits"], dup
    known = d.check("satijalab/seurat")
    assert known["status"] == "KNOWN" and known["repo_used_prs"] > 100
    new = d.check("somelab/definitely-new#1")
    assert new["status"] == "NEW"


def test_index_roundtrip():
    idx = HybridIndex.load(DATA / "hybrid")
    top = idx.search("pyDESeq2", k=3)
    assert top[0]["repo"].lower() == "scverse/pydeseq2", top[0]
    top2 = idx.search("scverse/squidpy", k=3, mode="lexical")
    assert top2[0]["repo"].lower() == "scverse/squidpy", top2[0]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
