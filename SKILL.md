---
name: paper-knowledge-graph
description: 把一批论文正文转成一个带证据的文献知识图谱：类型化实体与关系，每个节点/边都锚定到 source_id + paragraph_id + 原文逐字短引，跨篇别名合并要有依据、不能合并的冲突要留痕，内置 6 个图谱查询和 25 项审计。Build one evidence-bound literature knowledge graph from paper texts. Use when the task asks to 构建文献知识图谱 / 抽取实体与关系并回到原文 / 跨篇实体对齐与别名归一 / 回答关于论文的问题且要给出证据位置. Input is case.json plus material text in JSON (documents[].source_id + paragraphs[].paragraph_id/.text); output is result.json, graph.json, graph.graphml, graph.svg, queries.json and qa-report.json.
---

# paper-knowledge-graph

把一个案例里的论文文本变成**一张可查询、每行都可回原文核对**的图。

核心承诺只有三条，其余都是为它们服务的：

1. **每条边都有引文**。不是"某段提到过"，而是覆盖全部锚点的最短整句，且与 `material` 里的文本逐字一致。
2. **不合并没依据的东西**。类（class）可以同名合并；实例（instance）同名只记录"拒绝合并"及理由——同名不等于同一份样品。
3. **不确定的东西写成不确定**。表里/图里才有的数值不猜，冲突不平均，位置不编造页码。

## 什么时候用

触发：构建/更新文献知识图谱；从论文抽实体、关系、指标数值并要证据；跨篇别名对齐；"这篇论文说了什么，依据在哪"；把一批论文（1–10 篇，已在 1 篇与 2 篇上验证）合到一张图里做查询。

不触发：只需要摘要或翻译；只需要检索相关文献；材料是一张没有文本层的扫描图片（此时本 Skill 会在 intake 阶段以退出码 3 明确失败，不要硬跑）。

## 输入

平台运行时的固定入口是 `/input/case.json`，材料与它同目录。本 Skill 接受两种形状：

**标准形状**（平台案例、`examples/demo-case/` 都是这个）

| 文件 | 作用 | 必需 |
|-|-|-|
| `case.json` | `case_id`、`task`、`output_contract`、`inputs` 指针 | 是 |
| `material.json` | 汇总索引：`documents[].source_id` + `paragraphs[].paragraph_id/.text` | 是（或下面两个之一） |
| `primary-material.json` | 原论文，结构与 `material.json` 相同 | 否 |
| `secondary-material.json` | 新增论文，结构与 `material.json` 相同 | 否 |
| `corpus-manifest.json` | 每篇的 `doi/title/authors/year/license/sha256` | 否，但缺了会降级并告警 |
| `patches.json` | 人工/Agent 审阅过的抽取结果（见下） | 否，缺失时走 auto 回退 |
| `task.md` | 人类可读的任务说明 | 否 |

**宽松形状**：没有 `material.json` 时，`intake.py` 会按形状猜——任何含 `paragraphs` 的数组、或含 `text` 的对象、或 `case.json` 里内联的段落都能读；段落 ID 缺失时生成 `p-0001` 形式的合成 ID 并置 `ids_synthetic: true`。猜出来的东西一律写进 `intake-report.json` 的 `assumptions`，不静默。

输入的红线（`intake.py` 会检查并在报告里说明）：

- **位置是组织方 JATS 段落 ID，不是 PDF 页码。** `page` 字段只保留为 `page_reported` 并告警，永远不会变成 locator。
- 行内公式/上下标被线性化（`H<sub>2</sub>O<sub>2</sub>` → `H2O2`）。数字若只在图像或补充材料里，不推断。
- 根 `DOI/title/authors` 属于第一篇，绝不套到第二篇；每篇的身份只从自己的条目读。

## 一条命令跑完

```bash
python scripts/run_all.py --input /input --work /app/work --out /app/output \
                          --built-at 2026-12-04T00:00:00Z
```

`--built-at` 固定时钟后，同输入两次运行 `graph.json` 逐字节相同（`src/reproduce.py` 就在验证这一点）。退出码：`0` 成功或部分完成，`1` 有 error 级审计或构建错误，`3` 输出不可用（材料为空/无法解析）。

分步跑（调试或只重跑某一步）：

```bash
python scripts/intake.py      --input /input  --out $W
python scripts/extract.py     --corpus $W/corpus.json --out $W/candidates.json
python scripts/build_graph.py --corpus $W/corpus.json --patches $W/patches.json --out $W/graph.json
python scripts/query.py       --graph $W/graph.json --corpus $W/corpus.json --out $W/queries.json
python scripts/export.py      --graph $W/graph.json --out /app/output
python scripts/audit.py       --corpus $W/corpus.json --graph $W/graph.json --queries $W/queries.json --out $W/qa-report.json
python scripts/assemble.py    --input /input --work $W --out /app/output
```

## 输出

`/app/output` 下固定这些文件，`result.json` 是给平台读的总装：

| 文件 | 内容 |
|-|-|
| `result.json` | `case_id` / `status` / `sources` / `graph.counts` / `queries` / `merge_log` / `conflicts` / `uncertainty` / `pipeline` / `change_log` / `outputs` |
| `graph.json` | 完整图：`nodes[]`、`edges[]`、`merge_log[]`、`conflicts[]`、`counts` |
| `graph.graphml` | Gephi/yEd 可打开 |
| `graph.svg` | 双栏图：左类右实例，共享类连到两篇（示例包内以 `graph.svg.txt` 后缀随包，运行时仍为 `graph.svg`） |
| `nodes.csv` / `edges.csv` / `evidence.csv` | 表格视图，`evidence.csv` 一行一条引文 |
| `graph.md` | 人读的摘要（实体表 + 关系表 + 冲突表） |
| `queries.json` | 每个查询的 `answer` / `subgraph` / `evidence[]` / `undetermined[]` / `status` |
| `qa-report.json` | 25 项审计，逐项 `pass` 与命中详情 |
| `uncertainty.json` | `unreported` / `undetermined` / `known_limits` / `intake_assumptions` / `build_warnings` |
| `SHA256SUMS` | 上述文件的校验和（旁挂，不嵌在 result.json 里避免自指） |

`status` 三态：`success`（审计 0 错 0 警且查询全答）、`partial`（有 warning 或查询未答）、`failed`（有 error、构建错误或图空）。平台拿到的永远是这三态之一加原因，不会得到"看起来成功"的空图。

## 七步流程

`intake → extract → review(patches) → build → query → export → audit → assemble`

1. **intake** 读形状、拼语料、记 `assumptions`/`warnings`；材料空则退出码 3，不产生半张图。
2. **extract** 词典命中 + 数值候选 + 方法线索。**只产 `accepted:false` 的候选**——抽取器没有建边的权力。
3. **review** 人（或调用方 Agent）把候选改成 `patches.json`。这是唯一能建边的入口。
4. **build** 逐条复检：锚点在不在、跨度合不合法、引文是否逐字、域/值域是否允许、比较是否跨篇、冲突有没有指向存在的边。不合格的边**丢弃并留错**，不静默修正。
5. **query** 执行 6 个真实查询（见下）。
6. **export** 出 GraphML/SVG/CSV/MD。
7. **audit** 25 项检查（18 error + 7 warning），复核 build 的结论并挑 build 看不到的毛病（如值挂在类节点上）。
8. **assemble** 汇总 `result.json` + `uncertainty.json` + `SHA256SUMS`。

没有 `patches.json` 时 `auto_patches.py` 走回退：只用词典能定型的候选，父类靠"实例标签以类标签结尾"推断，推不出就不建 `instance_of`，**不造关系**。回退结果在 `result.json` 里标 `review_mode: "auto"`，和人工审阅区分开。

## 证据规则（最容易做错的地方）

- 一条边的证据 = `source_id` + `paragraph_id` + `anchors[]` → 由 `kglib.evidence_span()` 求**覆盖全部锚点的最短整句跨度**（最多 2 句，边 ≤420 字符，节点 ≤900 字符）。
- `offset` 是该跨度在段落里的字符区间，`locator` 形如 `P004 §S01 @547-685`，`quote` 是逐字片段。三者必须能互相重算：从 `locator` 取回段落，按 `offset` 切片，应等于 `quote`。
- 关系方向固定为主语→谓语→宾语，`higher_than/lower_than` 的主语是"更高/更低的那一方"。
- 比较类边必须带 `qualifiers`（条件），否则审计报 `COMPARISON_UNSCOPED`；跨篇比较直接被 build 拒收（`CROSS_PAPER_COMPARISON`）。
- `polarity: hypothesised` 的边，引文里必须有 hedge 词（may/suggest/could/可能/推测），否则 `HYPOTHESIS_CUED`。
- 作者自述与他人转述分开：`reported_others` 需要引文里有 "reported by / according to / 报道" 之类线索（warning 级）。

## 合并与冲突

- **class**：`(type, label_key, scope)` 相同即自动合并，`merge_log` 记 `same_folded_label_same_type`。`label_key` 先去掉括号内单位再折大小写——`Cd removal efficiency (%)` 与 `Cd removal efficiency` 同键。
- **instance**：同名**不合并**，只写 `action: "block"`，规则名 `instance_requires_equivalence_statement`。要合并必须在 `merge_candidates` 里给 `basis`（原文里说明二者等同的那句话）。
- `assets/merge-rules.json` 有 6 条规则：3 条允许合并（同名同型同作用域、同篇缩写展开、共享上位类），3 条阻断（实例缺等价陈述、`never_merge` 组、会把两篇的数值/单位/剂量并到一个节点）。阻断也要写 `basis`。
- 冲突四种处置：`resolved_by_scope`（条件不同故不构成冲突）/ `unresolved_keep_both`（真冲突，两条都留）/ `not_a_conflict`（单位或口径不同）/ `keep_separate`（不可比，各留各的）。只有 `unresolved_keep_both` 算"未解决"。

## 内置查询

`assets/query-templates.json` 定义、`scripts/query.py` 执行，全部对图实际跑，结果带子图与证据：

| id | 问什么 |
|-|-|
| `q1-shared-concepts` | 两篇共同涉及哪些类，各自的实例是什么 |
| `q2-metric-across-papers` | 同一指标各篇报了什么值、什么条件，能不能横向比 |
| `q3-conflicts` | 图里哪些关系冲突，各自怎么处置 |
| `q4-single-source` | 哪些节点/边只属一篇，因此不支持跨篇合并 |
| `q5-neighbours` | 给定实体的一跳邻域与证据 |
| `q6-evidence-for` | 给定一条边，回到段落与字符偏移 |

答不上来时 `status` 是 `undetermined` 并给出原因，不返回空数组假装答了。

## 失败了怎么办

| 现象 | 退出码 | Skill 的行为 |
|-|-|-|
| 材料为空/无正文 | 3 | `status: unusable`，报告里写清缺什么；不生成空图 |
| 只有一篇论文 | 0 | 正常出图，`q1` 退化为单篇，跨篇结论标 `undetermined` |
| 没有 manifest | 0 | 降级：`authored_by` 边改为从正文署名句抽取或省略，`warnings` 记一条 |
| 段落 ID 重复 | 0 | 保留第一处，重复处进 `warnings`，不静默覆盖 |
| 边锚点找不到 | 1 | 该边丢弃 + `EVIDENCE_UNBOUND`，其余边照常出图 |
| 引文与原文不符 | 1 | 该边丢弃 + `QUOTE_NOT_VERBATIM` |
| 比较跨了两篇 | 1 | 该边丢弃 + `CROSS_PAPER_COMPARISON` |
| 查询无结果 | 0 | `undetermined` + 原因，计入 `partial` |

error 级失败"丢边不丢图"是有意的：一张 50 条边的图里坏 1 条，交 49 条并可核对，好过整单失败。

## 自查

```bash
python scripts/selfcheck.py   # 42 项：正例 + 9 类篡改负例 + 确定性 + 基线对照
python src/reproduce.py       # 包完整性 + 资源预算 + 语法 + 回归 + 两次运行一致性
```

`selfcheck.py` 的负例是重点：每条审计检查都必须被一个故意改坏的输入**真实触发过一次**，否则无法区分"检查通过"和"检查不会失败"。

## 限制（写在这里，免得下游误用）

- 抽取以词典 + 规则为主，覆盖的是科研文本里高频的实体类型；冷门领域需要往 `assets/lexicon.json` 加词，不保证零漏。
- 不做 PDF 版面解析：给的是文本层。表格与图里的数值不在图上，`uncertainty.unreported` 会明说。
- 不做单位换算、不做跨研究 meta 分析；数值按各文报告原样保留。
- 单案例 64 次模型请求 / 900 秒预算内完成，是因为整条管线只跑脚本、不调模型；`patches.json` 的人工审阅是唯一语义决策点。
