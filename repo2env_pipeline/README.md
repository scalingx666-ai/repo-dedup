# repo → Harbor 环境流水线

把「一个 GitHub 仓库里已合并的 PR」批量转成 Harbor 任务（`task.toml + Dockerfile + instruction + oracle patch + verifier`），
**在生成之前先用 `repo-dedup` 把已经做过的 `(repo, PR)` 剔掉**。

这套阶段划分是从实际跑过的 lifesci 领域生产（37 个仓库 → 3,098 个任务）里拆出来的，
生成核心用 [huggingface/Repo2RLEnv](https://github.com/huggingface/Repo2RLEnv) 的 `pr_diff` 管线（`repo2rlenv>=0.9.6`）。

## 安装

```bash
pip install -e ".[pipeline]"        # 装 repo-dedup + repo2rlenv
gh auth status                      # 所有 GitHub 访问都走 gh CLI，不读环境变量里的 token
```

## 一条命令

```bash
r2e-pipeline --workdir ./r2e-work run --org lifesci-med-chem --dataset domain-repo-envs
```

## 分阶段

| 阶段 | 命令 | 输入 → 输出 | 做什么 |
|---|---|---|---|
| 1 发现 | `r2e-pipeline search --preset lifesci` | GitHub → `candidates_raw.json` | 20 组 topic/关键词检索，按 star 与更新时间粗筛 |
| 2 选池 | `r2e-pipeline shortlist --min-merged 40` | `candidates_raw.json` → `candidates_scored.json`、`pool.json` | 剔除 awesome-list / 教程 / 超大仓 / 无语言，打分排序，查每仓 merged PR 数 |
| 3 采 PR | `r2e-pipeline collect --pages 2` | `pool.json` → `meta/<owner>__<repo>.json` | GraphQL 拉 merged PR（标题/正文/base/head/changed files），逐仓落盘可续跑 |
| 4 抓 diff | `r2e-pipeline diffs --per-repo 120` | `meta/` → `diffs/<owner>__<repo>/<pr>.diff` | blobless clone + 只 fetch `refs/pull/*/head`，`git diff base...head`，超 500KB 丢 |
| 5 **查重闸门** | `r2e-pipeline gate` | `meta/` + `diffs/` → `gate_preview.json` | 只报告：多少候选已经在 HF 数据集里 |
| 6 生成 | `r2e-pipeline generate --org X --dataset Y` | `meta/` + `diffs/` → `tasks/` | 预过滤 → 查重（`dup` 直接跳过）→ 调 `pr_diff` 生成；写 `gate_report.json` |
| 7 审计 | `r2e-pipeline audit` | `tasks/` → `manifest.jsonl` | 10 个必需文件齐不齐、oracle 与 solution 是否一致、A/B/C 分层 |
| 8 验收 | `r2e-pipeline validate --tier A --per-repo 2` | `tasks/` + `clones/` → `validation.json` | 抽样：`git apply --check` 通过、oracle 得 1.0、负例（去掉最后一个 hunk）得分更低 |

`r2e-pipeline --workdir X <cmd> --json` 会额外输出一行机器可读摘要（阶段、计数），方便流水线编排。

## 查重接在哪

`generate` 不是「先全做完再查」，而是在**每个候选进 `pr_diff` 之前**判一次：

```python
r = deduper.check(f"{repo}#{pr}", fuzzy=False)   # 精确层，0.1ms，不用 sklearn
if r["verdict"] == "dup":
    continue                                    # 记进 gate_report.json
```

- 默认索引目录：`--dedup-data`，否则 `./data` 或 `~/.cache/repo-dedup`（缺了自动从 HF 拉）。
- 查重不可用（离线 / 没装依赖）时会打印明确警告并在 `gate_report.json.dedup` 记录原因，**不会静默当成没重复**。
- 想跳过查重：`--no-dedup`。

实测（MDAnalysis 一个仓库、158 个候选 PR）：**118 个已在数据集里（75%），只有 40 个是新的**——
不做这一步，四分之三的生成算力是重复劳动。

## 预过滤规则（生成前）

- draft、未合并、无 `base_sha` → 丢
- 改动文件数 > 5 → 丢（单文件或小改动才适合做 SWE 任务）
- 标题像 `revert` / `chore(deps)` / `Bump` / dependabot / renovate → 丢
- 全落在 `tests/` 或 `docs/`、markdown/rst → 丢
- 标题少于 5 个词且正文为空 → 丢（instruction 没有可写的信息）

## 目录契约

```
r2e-work/
  candidates_raw.json      search
  candidates_scored.json   shortlist
  pool.json                选中的仓库（可以手工增删）
  meta/*.json              collect（有 prs/pages/end_cursor，可续跑）
  diffs/<owner>__<repo>/   diffs（空文件表示这个 PR 的 diff 不可用）
  clones/                  blobless 克隆缓存，可随时删
  tasks/<task>/            generate 产物
  gate_preview.json        gate
  gate_report.json         generate（哪些 PR 因重复被跳）
  gen_stats.json           generate（每仓 candidates/emitted）
  manifest.jsonl           audit
  validation.json          validate
```

所有阶段只认 `--workdir`，没有写死的绝对路径；`clone_skip.txt` 记录克隆失败的仓库，重跑自动跳过。

## 已知限制

- `meta/` 与 `diffs/` 是中间态，**不进 git**；`tasks/` 是产物，按需发布。
- `validate` 依赖 `clones/` 里有对应仓库；换机器要重新 `diffs` 或单独 clone。
- 只处理 merged PR；close 掉的和 draft 的直接过滤，宁缺毋滥。
- `shortlist` 的 `merged PR 数` 走 search API，有速率限制；仓库多时建议 `--no-count-prs` 后人工定 pool。
- 生成的 Dockerfile 固定 `base_sha`，但基础镜像仍需你侧推送到 registry（`pr_diff` 只写文件，不 build 不 push）。
