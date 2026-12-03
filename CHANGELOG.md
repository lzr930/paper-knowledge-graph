# CHANGELOG

版本口径：`1.0.x` 只修 bug，不改输出契约；`1.x.0` 会改变 `result.json` 的字段或审计集合。

## 1.0.0 — 2026-12-04

首个可运行版本。七步管线（intake / extract / review / build / query / export / audit / assemble）、25 项审计、6 个查询、42 项回归、包级体检。

**这一版能做什么**

- 输入：`case.json` + `material.json`（或 `primary/secondary-material.json`）+ 可选 `corpus-manifest.json`；段落 ID 缺失时合成并标注。
- 输出：`result.json`、`graph.json`、`graph.graphml`、`graph.svg`、`nodes/edges/evidence.csv`、`graph.md`、`queries.json`、`qa-report.json`、`uncertainty.json`、`SHA256SUMS`。
- 证据：每条边 `source_id + paragraph_id + offset + quote + locator` 五件套，可重算。
- 合并：类自动合并、实例同名阻断并记依据（6 条规则）。
- 冲突：4 种处置，`resolved` 只对 `unresolved_keep_both` 为假。
- 查询：共享概念 / 跨篇数值与可比性 / 冲突 / 单来源 / 邻域 / 定位回查。

**验证过的数字**

| 场景 | 结果 |
|-|-|
| 示例语料（2 篇 CC BY，109 段），人工审阅 patches | 51 节点 / 56 边 / 25 项审计 0 错 0 警 / 6 查询全答 / `status: success` |
| 同一语料，无 patches（auto 回退） | 31 节点 / 44 边 / 0 错 4 警 / `status: partial` |
| `tests/fixtures/mini`（两篇 5 段合成） | 14 节点 / 12 边 / 25 项 0 错 0 警 |
| 确定性 | 固定 `--built-at`，两次运行 `graph.json` 逐字节相同 |
| 回归 | `selfcheck.py` 42 项全通过，含 9 类篡改负例 |

**已知问题（不打算在 1.0.x 修，因为修法会改契约）**

1. **auto 回退覆盖率有限**。词表外的指标与实体不会被抽到；示例语料上 auto 只到 31 节点 / 44 边，约为审阅版的 60%。这是精度换召回的有意取舍，`review_mode` 会标明。
2. **`INSTANCE_OF_PRESENT` 在 auto 下会告警**。像 `sewage sludge`、`rice husk` 这种原料没有上位类可指，`Pseudomonas sp.` 也没有；共 4 条 warning → `status: partial`。不为了清零而编造上位类。
3. **比较类关系（`higher_than/lower_than`）auto 不生成**。它需要判断"两侧是否同一实验"，规则做不到，交给人。
4. **表格与图里的数值不在图上**。语料只有正文文本层，`uncertainty.unreported` 会明说，不推断。
5. **不做单位换算**。`cmolc/kg` 与 `%` 各按原文保留，`q2` 遇到不同单位时给 `comparable: false` 而不是换算后排名。
6. **中文语料支持未在真实论文上验证**。句切分与线索词覆盖中英文，但示例语料是英文的。

**这一版改过的错**（都留了回归）

| 问题 | 症状 | 现在的做法 |
|-|-|-|
| 上下标丢失 | `H2O2` 被读成 `H` | `text_of` 保留 `sup/sub` 字符，只去位置属性 |
| 物种缩写误断句 | `Chlorella sp.` 被切成两句 | `TAXON_ABBREVIATIONS` 按后文是否大写判定 |
| 数值候选爆炸 | 75 条里大量 `using = 0.1 mol` | 数字前 48 字符内必须有指标名词，且不能紧跟 `=`／`(` |
| 单位导致同物不同键 | `Cd removal efficiency (%)` 与 `Cd removal efficiency` 不合并 | 引入 `label_key`，先剥括号内单位再折叠 |
| 把类当测量主体 | pH 值挂到 `pH` 类上 | 生成实例节点；`CLASS_NEVER_HOLDS_VALUE` 守线 |
| 跨篇比较被放过 | 比较边两侧来自不同论文却通过 | 用节点自身证据（不是 `source_ids`）判断，`CROSS_PAPER_COMPARISON` 拒收 |
| 无 DOI 被判身份冲突 | 两篇都没 DOI 时 `SOURCE_IDENTITY` 报错 | 只对**共享**的元数据报错，缺失交给 intake 告警 |
| 边界值当点估计 | `exceeding 90%` 记成 90.0 | `literal.comparator: ">"`，`quantity: lower_bound_efficiency`，`q2` 原样呈现 |
