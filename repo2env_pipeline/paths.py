"""流水线的工作目录约定。

所有阶段只认一个 `--workdir`，不在代码里写死绝对路径：

    <workdir>/
      candidates_raw.json      search 输出
      candidates_scored.json   shortlist 输出
      pool.json                shortlist 选出的仓库池（可以手工改）
      meta/<owner>__<repo>.json  collect 输出（PR 元数据，可续跑）
      diffs/<owner>__<repo>/<pr>.diff  diffs 输出
      clones/                  git 裸克隆缓存（可删，删了重拉）
      tasks/<task-name>/       generate 输出（Harbor 环境）
      gate_report.json         gate 输出（哪些 (repo,PR) 因重复被丢）
      manifest.jsonl           audit 输出（任务级清单 + A/B/C 分层）
      validation.json          validate 输出
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Workdir:
    root: Path

    def __post_init__(self):
        self.root = Path(self.root).expanduser().resolve()

    def p(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def meta(self) -> Path:
        return self.p("meta")

    @property
    def diffs(self) -> Path:
        return self.p("diffs")

    @property
    def tasks(self) -> Path:
        return self.p("tasks")

    @property
    def clones(self) -> Path:
        return self.p("clones")

    @property
    def pool(self) -> Path:
        return self.p("pool.json")

    @property
    def raw(self) -> Path:
        return self.p("candidates_raw.json")

    @property
    def scored(self) -> Path:
        return self.p("candidates_scored.json")

    @property
    def manifest(self) -> Path:
        return self.p("manifest.jsonl")

    def ensure(self) -> "Workdir":
        for d in (self.root, self.meta, self.diffs, self.tasks, self.clones):
            d.mkdir(parents=True, exist_ok=True)
        return self
