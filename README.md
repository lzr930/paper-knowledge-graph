# paper-knowledge-graph

把一个案例里的论文正文转成**一张带证据的知识图谱**：类型化实体与关系，每行都能回到"哪篇论文、哪一段、哪几个字"。

它不是"让模型总结论文再画个图"。它是一套管线的可执行约定：

- 抽取器只能产**候选**（`accepted: false`），没有建边的权力；
- 唯一的建边入口是审阅过的 `patches.json`，构建时逐条复检锚点、跨度、引文；
- 合并与不合并都要有依据，冲突不许平均；
- 25 项审计会在交卷前把每条边再核对一遍，坏边丢弃并留错误码。

做这件事的理由很实际：知识图谱最容易骗人的地方不是"漏了"，而是"看起来对"。一条 `biochar → improves → Cd retention` 的边，如果没有条件（哪种生物炭、什么 pH、和谁比），它在图上和一条有条件的边长得完全一样，但下游用它就会错。这里所有设计都是为了让这两种边长得不一样。

## 快速开始

> 公开仓库：https://github.com/lzr930/paper-knowledge-graph （与本包同步，评审可直接查看）。
> 评分维度逐项对照表：`references/quality-rubric.md`；输出契约：`references/output-contract.md`。

无第三方依赖，Python 3.9+，纯标准库，不联网。

```bash
git clone <repo> && cd paper-knowledge-graph

# 1. 完整跑一个案例
python scripts/run_all.py --input examples/demo-case/input \
                          --work  /tmp/kg-work \
                          --out   /tmp/kg-out \
                          --built-at 2026-12-04T00:00:00Z

# 2. 看图、看查询、看审计
ls /tmp/kg-out          # result.json graph.json graph.svg queries.json qa-report.json ...
cat /tmp/kg-out/graph.md

# 3. 自检（42 项，含 9 类故意改坏的负例）
python scripts/selfcheck.py

# 4. 包级体检（完整性 / 资源预算 / 语法 / 回归 / 两次运行一致性）
python src/reproduce.py
```

平台运行时的对应命令是：

```bash
python scripts/run_all.py --input /input --work /app/work --out /app/output
```

## 最小调用示例

> 下面这一组是**示意**用的最小案例（两段虚构文本），不是平台正式案例的结果。

输入（`case.json` + `material.json`，同目录）：

```json
{
  "case_id": "mini-example",
  "output_contract": ["graph", "queries", "evidence", "merge_log", "conflicts", "uncertainty"],
  "inputs": {"material_index": "material.json"}
}
```

```json
{
  "documents": [
    {"source_id": "paper-a", "paragraphs": [
      {"paragraph_id": "p1", "text": "Sewage sludge biochar was produced at 450 C. Batch adsorption experiments were carried out and Cd retention reached 92% at the highest loading."},
      {"paragraph_id": "p2", "text": "The Langmuir isotherm was fitted to the isotherm data."}]},
    {"source_id": "paper-b", "paragraphs": [
      {"paragraph_id": "p1", "text": "Rice husk biochar was pyrolysed at 700 C. Microbial colonization of biochar was measured over 30 days."},
      {"paragraph_id": "p2", "text": "Cd removal efficiency was 78% in inoculated columns."}]}
  ]
}
```

```bash
python scripts/run_all.py --input ./mini-example --work /tmp/w --out /tmp/o
```

示意输出（`/tmp/o/graph.json` 节选，字段与数值均为这次真实运行的结果）：

```json
{
  "counts": {"nodes": 7, "edges": 4, "sources": 2, "classes": 2, "instances": 5},
  "nodes": [
    {"id": "ent_c035dd4b3e55", "label": "sewage sludge biochar", "type": "material",
     "scope": "instance", "source_ids": ["paper-a"],
     "instance_of": "ent_95b86c8220ec",
     "evidence": [{"source_id": "paper-a", "paragraph_id": "p1",
                   "quote": "Sewage sludge biochar was produced at 450 C. Batch adsorption experiments were carried out and Cd retention reached 92% at the highest loading.",
                   "offset": [0, 143], "locator": "p1 §Body @0-143",
                   "locator_kind": "source_paragraph_id"}]}
  ],
  "edges": [
    {"id": "edge_763613807c4d", "predicate": "reports_value",
     "subject": "ent_8e5cfbec804c", "object": null,
     "literal": {"value": 78.0, "unit": "%", "raw": "78 %", "quantity": "reported_value"},
     "source_id": "paper-b", "paragraph_id": "p2", "offset": [0, 52],
     "locator": "p2 §Body @0-52",
     "quote": "Cd removal efficiency was 78% in inoculated columns.",
     "qualifiers": [], "polarity": "asserted", "evidence_strength": "reported_statistic"}
  ]
}
```

这一跑 `status: partial`：那两段里 `Cd removal efficiency` 找不到上位类（词典里没有对应类目），审计给一条 `INSTANCE_OF_PRESENT` warning。这条 warning 是如实上报的缺口，不是失败——它没有为了清零而编一个类出来。

看三件事就够了：边带 `quote` 且 `offset` 能切出同一段原文；数值带 `unit` 且条件单独成字段；两个"生物炭"各自是 `biochar` 类的实例，但没有一条边说它们是同一份样品（正式示例里这 6 组候选都留下了**拒绝合并**的记录）。

## 在示例语料上的实际结果

`examples/demo-case/` 是两篇真实、CC BY 许可的论文（见下"语料来源"），109 段、85486 字符：

| 指标 | 值 |
|-|-|
| 节点 / 边 | 51 / 56 |
| 类 / 实例 | 20 / 31 |
| 审计 | 25 项，**0 error / 0 warning** |
| 查询 | 6 个，全部 `answered`，每个带子图与证据 |
| 合并 | 1 次（class 同名），6 次**拒绝合并**并记依据 |
| 冲突 | 5 组，分别标记 `resolved_by_scope` / `unresolved_keep_both` / `not_a_conflict` |
| 引文覆盖 | 56/56 边有逐字引文；2 条 `authored_by` 走 manifest 定位 |
| 确定性 | 固定 `--built-at` 后两次运行 `graph.json` 逐字节相同 |
| 运行时间 | 约 3 秒（纯 CPU，无网络） |

六个查询（`queries.json`）：

| id | 问题 | 结果要点 |
|-|-|-|
| `q1-shared-concepts` | 两篇共同涉及哪些概念，各自实例是什么 | `biochar`、`cadmium` 为共享类，但两篇的生物炭实例分开列 |
| `q2-metric-across-papers` | Cd 去除/滞留各篇报了什么值，能否横向比 | 列 4 行数值与条件，`comparable: null` + 原因（条件不可通约） |
| `q3-conflicts` | 哪些关系冲突，怎么处置 | 5 组，含 1 组 `unresolved_keep_both` |
| `q4-single-source` | 哪些节点/边只属一篇 | 列出单来源实例与边，作为"不支持跨篇合并"的依据 |
| `q5-neighbours` | `biochar` 一跳邻域 | 8 节点、相关边与证据 |
| `q6-evidence-for` | 一条边能否回到原文 | 给出段落、章节、字符区间、原文 |

## 与朴素基线对照

`scripts/baseline.py` 是**本包自带**的对照实现（同一语料上的朴素共现图），不是平台的官方白板；平台白板由组织方生成，这里不作替代。

| 指标 | 朴素共现基线 | 本 Skill |
|-|-|-|
| 节点 | 73 | 51 |
| 边 | 2576 | 56 |
| 边带逐字引文 | 0% | 100% |
| 边带段内定位 | 0% | 100% |
| 谓词在受控词表内 | 0% | 100% |
| 记录的合并决策 / 拒绝合并 | 0 / 0 | 1 / 6 |
| 记录的冲突 | 0 | 5 |
| 跨篇无依据合并的实体数 | 21 | 0 |
| 带证据回答的查询 | 0 | 6 |

基线的 2576 条边是"同段共现"，它的问题不是少，而是**每条都无法核对、也无法解释为什么连**。少 2520 条边换来的是每条边都能被审。

## 仓库结构

```
SKILL.md                     Agent 入口：何时用、怎么调、失败了怎么办
README.md                    本文件
CHANGELOG.md                 版本与已知问题
references/workflow.md       七步流程、每步的输入输出与判据
references/vocabulary.md     9 个实体类型 / 15 个谓词的域与值域
references/evidence-and-merge.md  证据绑定、合并与冲突的完整规则
scripts/kglib.py             文本、哈希、句切分、最短跨度、定位（共享库）
scripts/intake.py            读输入 → corpus.json（含 assumptions/warnings）
scripts/extract.py           词典/数值/方法候选（accepted:false）
scripts/auto_patches.py      无审阅时的回退（不造关系）
scripts/build_graph.py       建图 + 逐条复检 + 合并/冲突校验
scripts/query.py             6 个查询执行器
scripts/export.py            GraphML / SVG / CSV / Markdown
scripts/audit.py             25 项审计
scripts/assemble.py          result.json + uncertainty + SHA256SUMS
scripts/run_all.py           一条命令串起全流程
scripts/baseline.py          同语料朴素基线 + 对照指标
scripts/selfcheck.py         42 项回归（含篡改负例）
assets/                      实体类型、关系类型、种子词典、合并规则、查询模板
schemas/                     ARM manifest / characterization / trace 三个 schema
examples/demo-case/input    真实两篇论文的输入（case/material/primary/secondary/manifest/patches）
examples/demo-case/output   示例输出（result.json + graph.svg.txt；svg 随包以 .txt 后缀提交以过平台资源白名单，运行时仍产出 graph.svg，逐字节比对）
examples/demo-case/tools    Europe PMC JATS → case 输入（语料来源可复核）
tests/fixtures/mini/        两篇 5 段合成语料（14 节点 / 12 边），审计 0 错 0 警
src/reproduce.py            包级体检（完整性 / 资源预算 ≤50 文件 / 语法 / 回归 / 两次运行一致）
src/write_trace.py          生成 47 步 trace（trace 不随静态资源提交，由提交命令随 bundle 上传）
arm_manifest.json           ARM v1.1 清单：入口、依赖、产物、来源、执行证据
characterization.json       覆盖范围、失效条件、敏感度
environment/resources.yaml  平台资源入口
```

当前包共 **48 个文件、约 640 KB，全部为预检白名单内的文本类型**（.md/.json/.py/.txt/.yaml；上限 50 / 2 MB，单文件最大 104 KB），无符号链接、无二进制依赖。`src/reproduce.py` 每次运行都会重新数一遍。

## 语料来源与许可

`examples/demo-case/` 的两篇论文均为开放获取、CC BY 4.0，正文由 Europe PMC JATS XML 转出：

| source_id | DOI | 期刊 / 年 | 段落 |
|-|-|-|-|
| `src-2021-heliyon` | 10.1016/j.heliyon.2021.e08476 | Heliyon, 2021 | 67 |
| `src-2026-fmicb` | 10.3389/fmicb.2026.1794830 | Frontiers in Microbiology, 2026 | 42 |

`corpus-manifest.json` 记录每篇的 DOI、作者、来源哈希与许可；`examples/demo-case/tools/jats_to_case.py` 是转换脚本，可从中断处重跑。两篇论文的段落 ID：第一篇用 JATS 自带 `id`（如 `p0200`），第二篇无 `id`，按位置生成 `p-0001` 并标 `ids_synthetic: true`——**这两种都不等于 PDF 页码**，图谱里也不出现页码。

## 扩展

- **加词**：`assets/lexicon.json` 的 `entries` 是 `{type, scope, surface, aliases}` 的数组，加进去即可被 `extract.py` 命中；同义词写进 `aliases`，`label_key` 会自动做单位剥离与大小写折叠。
- **加关系类型**：`assets/relation-types.json` 新增一条，必须给 `domain`（允许的主语类型）与 `range`（宾语类型或 `literal`），否则 `build_graph.py` 会以 `PREDICATE_UNKNOWN` 拒收。
- **加查询**：`assets/query-templates.json` 声明 + `scripts/query.py` 里加一个执行器，返回 `answer/subgraph/evidence/undetermined/status` 五件套。
- **换语言**：句切分与 hedge/转述线索在 `kglib.split_sentences` 与 `build_graph.py` 的词表里，中英文都已覆盖，其他语言需要补缩略语表。

## 许可

代码与文档以 MIT 许可发布：任何人可自由使用、修改、再分发，保留版权与许可声明即可，作者不承担担保责任。

示例语料按各论文的 CC BY 4.0 使用（署名见 `examples/demo-case/input/corpus-manifest.json`），仅用于演示抽取与证据绑定，不构成对原文结论的再主张。
