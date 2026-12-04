# repo-dedup

给「从 GitHub 仓库造 RL/SWE 环境」这类流水线用的**双层去重**工具：

1. **精确层**：`(repo, PR)` 主键 + commit sha，判定「这个 task 是不是已经做过了」。
2. **模糊层**：关键词 BM25 + LSA 稠密向量 + 仓库名匹配，三路加权融合，判定「这个仓库是不是某个已采仓库的改名 / fork / 同族」。

数据来自 scalingX 名下 32 个 HF 数据集的 manifest（68,246 个任务 → 65,352 个唯一 `(repo, PR)`，2,144 个仓库），
索引发布在 Hugging Face：`scalingX/repo-dedup-index`。

## 为什么不是纯向量

精确去重比的是**判定**，不是**相似度**。

- 同一个 PR 就是同一个 PR，主键判定 100% 准、零误伤、0.1ms；
- embedding 在「同仓库相邻 PR 改同一个文件」上几乎必然相似 → 假阳，把没做过的 PR 判成重复；
- PR 描述被改写、或只拿到标题时 → 假阴。

所以向量的角色是**召回 + 告警**：把「可能重复」的候选捞出来给人看一眼，最终判定仍然回落到主键。
仓库名查询那 1.000 是名字匹配 + 精确键的功劳；向量在描述性查询上才有独立贡献（0.83 vs 0.75/0.67），见评测。

## 安装

```bash
pip install -e .                    # 得到 repo-dedup 命令（也可以 python3 -m repodedup）
pip install -r requirements.txt     # numpy scikit-learn huggingface_hub
```

数据（`data/`）体积大，没进 git。装好命令后第一次跑会自动从 HF 拉到 `~/.cache/repo-dedup`：

```bash
repo-dedup ensure                   # 也可以手动：huggingface-cli download scalingX/repo-dedup-index --repo-type dataset --local-dir data
export REPO_DEDUP_DATA=/path/to/data  # 想用现成目录就设这个
```

## 用法（人）

```bash
# 精确查一个 task
repo-dedup check scverse/squidpy#355
repo-dedup check https://github.com/COMBINE-lab/salmon/pull/216

# 只知道仓库名：判 known（采过多少 PR），并给相似仓库告警
repo-dedup check pyDESeq2

# 一批候选 + 落 CSV
repo-dedup check --file candidates.txt --csv verdict.csv
```

输出三态：

| verdict | 含义 | `action` | 该怎么做 |
|---|---|---|---|
| `dup` | `(repo, PR)` 已在某个数据集里 | `skip` | 直接跳过 |
| `known` | 仓库采过，但这个 PR 没采过（或没给 PR 号） | `confirm` | 给 PR 号再判，或从该仓库的 PR 池里减掉已用号 |
| `new` | 完全没见过 | `build` | 可以开做；若 similar 里出现高度相似仓库，先确认是不是改名 |

示例：

```
$ repo-dedup check pyDESeq2
NEW    pydeseq2   -> confirm
         ~ 0.970  scverse/pydeseq2   已采 3 PR  肿瘤
```

## 用法（agent / 流水线）

`check` 是单点判定，`gate` 是给流水线的闸门：吃一份候选清单，吐出 `todo` / `skip` 两份。

```bash
# 候选清单：每行 owner/repo#123，或 JSONL {"repo": "...", "pr": 123}
repo-dedup gate plan.txt --todo todo.txt --skip skip.txt --csv judge.csv --json

# 只想知道某仓库哪些 PR 还能做
gh pr list -R grimmelab/xtb --state merged --limit 300 --json number --jq '.[].number' > prs.txt
repo-dedup pool --repo grimme-lab/xtb --prs prs.txt --out fresh.txt
```

固定契约（`--json`）：

```json
{
  "repo": "scverse/squidpy",
  "pr": 355,
  "verdict": "dup",
  "action": "skip",
  "reason": "pr_already_mined",
  "reason_text": "该 (repo, PR) 已在数据集里",
  "matches": [{"dataset": "scalingX/lifesci-...", "task_id": "scverse__squidpy-355"}],
  "repo_used_prs": 187,
  "similar": [{"repo": "scverse/pydeseq2", "similarity": 0.97, "used_prs": 3, "domain": "肿瘤"}]
}
```

- `gate --json` 输出 `{"summary": {...}, "results": [...]}`，`summary` 含 `total/dup/known/new/todo/skip`。
- 退出码：`0` 正常、`2` 参数或数据错误、`3` 只在加了 `--fail-on-dup` 且真有 dup 时出现。
- `--no-fuzzy` 只用 SQLite 精确层，不导入 numpy/sklearn，任何裸 python3 环境都能跑；缺依赖时会退化成精确判定并在 `fuzzy_unavailable` 里说明原因。
- 全局参数（`--json/--quiet/--fail-on-dup/--no-fuzzy/--data-dir/-k`）写在子命令前后都行。

典型接法（repo→env 生成前先过闸门）：

```bash
repo-dedup pool --repo "$REPO" --prs prs.txt --out fresh.txt   # 先减掉做过的 PR
repo-dedup gate <(sed "s|^|$REPO#|" fresh.txt) --todo todo.txt --skip skip.txt
[ -s todo.txt ] || { echo "nothing new, skip pr_diff"; exit 0; }
```

## 方法

**精确层**（`repodedup/search.py`）

- `tasks(repo, pr, sha, task_id, dataset, loc, difficulty)`，`(repo, pr)` 建索引；
- `sha` 单独索引，用于跨 fork / 改名的兜底（`dedup.py --sha`）。

**模糊层**（`repodedup/index.py`）

三路打分，按查询类型自适应加权：

| 查询形态 | BM25 | LSA 向量 | 名字匹配 | 理由 |
|---|---:|---:|---:|---|
| 像仓库名（含 `/` 或 ≤2 个词） | 0.30 | 0.25 | 0.45 | 名字是最强先验 |
| 描述性文字 | 0.30 | 0.45 | 0.25 | 只有向量能跨词表匹配 |

| 通道 | 做法 | 管什么 |
|---|---|---|
| BM25 | 词级倒排，`k1=1.5, b=0.75`，idf `log(1+(N-df+0.5)/(df+0.5))` | 拼写基本对得上的词 |
| LSA 向量 | 词级 TF-IDF（sublinear）→ TruncatedSVD 128 维 → L2 归一 → 余弦 | 描述性查询（`spatial transcriptomics deconvolution`） |
| 名字匹配 | 查询与仓库名的 token 交集 / 并集，同名 1.0、全路径 2.0 | `ScanPy` / `scanpy-python` / `satijalab/seurat` |

分词做了三件事：拆 `owner/repo`、拆 camelCase、把断在语言后缀上的驼峰拼回（`ScanPy → scanpy`），
并额外生成去掉分隔符的粘合词（`pyDESeq2 → pydeseq2`）——这三条覆盖了实测里 90% 的漏召。

仓库文档 = 仓库名 + 领域 + 数据集名 + **GitHub 描述与 topics**（`enrich_gh.py` 补齐，2,144 个仓库里 2,103 个拿到描述）。
没有描述时向量通道退化成近乎随机，这一步不能省。

## 评测

### 1) 仓库名变形（400 个已采仓库 × 5 种变形，Recall@5）

`python3 eval.py`

| 查询变形 | BM25 | LSA | 名字 | 融合 |
|---|---:|---:|---:|---:|
| 完整 `owner/repo` | 1.000 | 0.917 | 1.000 | **1.000** |
| 只有仓库名 | 0.985 | 0.920 | 1.000 | **0.998** |
| 大小写抖动 | 0.925 | 0.532 | 1.000 | **1.000** |
| 分隔符变化 | 1.000 | 0.917 | 1.000 | **1.000** |
| 加 `-python` 后缀 | 1.000 | 0.915 | 0.985 | **1.000** |

> 补描述之前，LSA 这一列只有 0.57–0.71；补完之后 0.92，但大小写抖动的查询仍然掉到 0.53——
> 这类查询靠名字匹配兜住，所以融合结果不受影响。

### 2) 描述性查询（12 条人工标注，top-5 是否命中该领域已知工具）

`python3 eval_text.py`

| 通道 | 命中率 |
|---|---:|
| BM25 | 0.75 |
| LSA | 0.67 |
| **融合** | **0.83** |

> 小样本、标签只要求「top-5 里出现该领域任一个已知工具」，看趋势用。
> 融合在「单细胞 RNA 整合」这类词表不重合的查询上比单通道多命中，正是向量该起的作用。

## 仓库结构

```
dedup.py            CLI 入口（兼容旧用法：dedup.py owner/repo#123）
repodedup/
  __main__.py       python -m repodedup
  text.py           分词、文档文本拼装
  index.py          BM25 / LSA / 名字匹配，三路融合，索引持久化
  search.py         精确层 + 模糊层编排，输出 verdict/action
  cli.py            check / gate / pool / stats / ensure
repo2env_pipeline/  repo → Harbor 环境流水线（见该目录 README）
  discover.py       search / shortlist
  collect.py        collect（GraphQL 拉 PR）
  diffs.py          diffs（blobless clone + git diff）
  generate.py       generate（查重闸门 + repo2rlenv pr_diff）
  audit.py          audit（结构审计 + A/B/C 分层）
  validate.py       validate（抽样验收）
  cli.py            r2e-pipeline 子命令
build_hybrid.py     建索引（--enriched 用带描述的仓库表）
enrich.py           补 GitHub 描述（urllib 版）
enrich_gh.py        补 GitHub 描述（gh CLI 版，二分容错，推荐）
eval.py             仓库名变形评测
eval_text.py        描述性查询评测
tests/test_smoke.py 冒烟测试（python3 tests/test_smoke.py）
data/               索引与仓库表（从 HF 拉）
```

刷新元数据与索引：

```bash
export GITHUB_TOKEN=$(gh auth token)
python3 enrich_gh.py            # 逐批落盘，中断可续
python3 enrich_gh.py --merge     # → data/repos_enriched.csv
python3 build_hybrid.py --enriched
```

## 配套流水线：repo → Harbor 环境

查重只是入口，真正跑生产的是 `repo2env_pipeline`（`r2e-pipeline` 命令）：

```bash
pip install -e ".[pipeline]"
r2e-pipeline --workdir ./r2e-work run --org lifesci-med-chem --dataset domain-repo-envs
```

八个阶段：`search → shortlist → collect → diffs → gate → generate → audit → validate`。
`generate` 在**每个候选 PR 进 `pr_diff` 之前**调一次精确查重，`dup` 的直接跳过并记进 `gate_report.json`。
实测一个仓库 158 个候选里有 118 个（75%）是已经做过的，这一步省掉的就是这部分算力。

细节（每阶段输入输出、预过滤规则、目录契约、限制）见 [`repo2env_pipeline/README.md`](repo2env_pipeline/README.md)。

## 数据

`data/` 与 HF 数据集 `scalingX/repo-dedup-index` 一致：

| 文件 | 内容 |
|---|---|
| `task_index.db` | 68,246 条任务，65,352 个唯一 `(repo, PR)`，SQLite |
| `used_repos.csv` | 2,144 个去重仓库 × 领域 / 数据集数 / 任务数 / 描述 / stars |
| `datasets.csv` | 33 个 repo2env 数据集的规模 |
| `hybrid/` | 混合索引产物（BM25 词表、128 维向量、仓库表） |

## 引用

索引由 scalingX 的 HF 数据集 manifest 展开而来；数据集本身见 <https://huggingface.co/scalingX>。
