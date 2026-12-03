# 证据绑定、合并与冲突

这一份讲三件最容易做假的事：位置、同一性、矛盾。

## 1. 一条边的证据是什么

一条边不是"模型觉得有"，而是四个字段互相咬合：

| 字段 | 例 | 怎么来的 |
|-|-|-|
| `source_id` | `src-2021-heliyon` | intake 分配的论文标识 |
| `paragraph_id` | `p0120` | 组织方 JATS 段落 ID（没有时用合成的 `p-0001`，并标 `ids_synthetic`） |
| `offset` | `[0, 117]` | 引文在该段落文本中的字符区间 |
| `quote` | `The biochars were mostly alkaline, except SWB 650 and SSB 450, which had pH of 6.88 and 6.47, respectively (Table 2).` | 覆盖全部锚点的最短整句跨度 |
| `locator` | `p0120 §Biochar characterization @0-117` | 给人读的同一位置 |

四个字段必须能互相重算：

```
从 locator 取 paragraph_id → 从 corpus 取该段文本 → 按 offset 切片 → 必须逐字等于 quote
```

审计里对应 `EDGE_LOCATOR_RESOLVES`、`QUOTE_VERBATIM`、`OFFSET_MATCHES_QUOTE`。这三项同时通过，才说明"回得去"。

### 最短跨度怎么算

`kglib.evidence_span(text, anchors, max_sentences=2, max_chars=420)`：

1. 在段落里找出每个 anchor 的所有出现位置；
2. 找一个覆盖全部 anchor 一次的最短句窗口（最多 2 句）；
3. 窗口超过 420 字符（节点 900）就判 `too_many`，拒绝。

为什么要"整句"而不是"关键词前后 30 字"：关键词窗口会切出半个从句，读者无法判断条件（"高于 90%" 的"高于"经常在上一句里）。整句至少是一个完整的断言。

### 锚点选择

- 节点：一个 anchor 就够（自身的 surface），最多 3 处证据段落。
- 边：主语 surface + 宾语 surface（数值边是 metric surface + 数字）。两个 anchor 一起定位，跨度自然落在同一句里。

### 三条"必须在引文里"的规则

| 检查 | 要求 | 为什么 |
|-|-|-|
| `OBJECT_IN_EVIDENCE` | 宾语出现在引文里 | 否则这条边可能引的是"提到主语"的句子，宾语来自别处 |
| `LITERAL_IN_EVIDENCE` | 数值出现在引文里 | 防"值从表里抄来，引文却是正文另一句" |
| `SUBJECT_IN_EVIDENCE`（warning） | 主语出现在引文里 | 例外是章节级主语（"CEC of the biofilter system"整节在讲），此时降为 warning |

### 位置的红线

**不写页码。** 语料里只有 JATS 段落 ID，没有 PDF 页面图像。`p. 3, col. 2` 这种定位看起来专业，实际是编的。`NO_FABRICATED_PAGE` 会拦住任何形如 `p. 3` / `page 12` / `第 3 页` 的 locator。输入里若带 `page` 字段，intake 只把它存成 `page_reported` 并告警，不参与定位。

### 公式线性化的处理

输入里的行内公式与上下标被线性化（`H<sub>2</sub>O<sub>2</sub>` → `H2O2`），`$...$` 里的符号失去了运算符。这类段落被标 `inline_markup_risk`，其数值候选被跳过；`FORMULA_LINEARISED_NUMERIC` 检查图里没有来自这些段落的数字。宁缺一个数，不猜一个数。

## 2. 合并：能合的要给依据，不能合的也要留痕

### 允许合并的三种

| 规则 | 条件 | 谁来触发 |
|-|-|-|
| `same_folded_label_same_type` | `label_key` 相同、类型相同、作用域相同 → 合并 | **自动**，`build_graph.py` 直接做 |
| `explicit_abbreviation_definition` | 同一篇里出现 `Full Name (ABBR)` 或 `ABBR (Full Name)` | 审阅者写进 `patches.merges`，审计校验规则名合法 |
| `shared_class_bridge` | 两个类节点指同一个 generic kind（如 `Cd removal efficiency` 与 `Cd removal efficiency (%)`，靠 `label_key` 已能合掉） | 审阅者声明，审计校验 |

后两条为什么不做成自动：缩写展开需要先判断"这个括号里是缩写还是单位"，共享上位类需要判断"两个类是不是同一个概念"；这两件事错一次的代价（把两个对象并成一个）远高于漏合一次的代价（多一个节点）。所以自动只做最保守的那条，其余留给审阅者显式声明。

`label_key` 做的事情：去掉括号里的单位（`Cd removal efficiency (%)` → `Cd removal efficiency`）、折叠大小写、压缩空白。所以 `EC` 与 `ec` 同键，`CEC content` 与 `CEC of the biofilter system` 不同键（前者是量，后者是某个系统里的那个量）。

### 必须阻断的三种

| 规则 | 条件 | 处置 |
|-|-|-|
| `instance_requires_equivalence_statement` | 两个实例同名，但没有一句话说它们是同一个对象 | `action: block`，写 `basis` |
| `never_merge_group` | 命中词典里声明不可合并的组 | `action: block` |
| `numeric_and_condition_isolation` | 合并会把两篇的数值/单位/剂量/温度并到一个节点 | `action: block` |

阻断的记录长这样（`graph.merge_log[]`）：

```json
{"action": "block",
 "rule": "instance_requires_equivalence_statement",
 "candidate_a": "sewage_sludge_biochar",
 "candidate_b": "rice_husk_biochar",
 "basis": "same label family at instance scope, but no sentence states that the two objects are identical",
 "sources": ["src-2021-heliyon", "src-2026-fmicb"]}
```

这是整份交付里最容易被忽略、也最能说明态度的字段：它证明**别名被考虑过并被拒绝**，而不是没看见。"同名就合并"的做法会让图谱看起来干净，然后把两篇的实验条件悄悄混成一个。

`MERGE_JUSTIFIED` 审计要求：每一次合并都有 `rule` 与 `basis`；任何实例节点对之间不得发生合并。

## 3. 冲突：四种处置，只有一种叫未解决

| `handling` | 什么时候用 | 图上怎么表现 |
|-|-|-|
| `resolved_by_scope` | 条件不同，其实不矛盾（450 °C vs 700 °C） | 两条边都留，标同一 `conflict_group`，说明差异来自条件 |
| `not_a_conflict` | 单位或口径不同（干基 vs 湿基） | 两条边都留，说明换算关系，不做换算 |
| `keep_separate` | 不可比（不同实验体系），各留各的 | 两条边都留，不做排序 |
| `unresolved_keep_both` | 真矛盾，同一条件、方向相反 | 两条边都留，标 `resolved: false` |

`resolved = (handling != "unresolved_keep_both")`。这个布尔值在 `query.py` 的 `q3-conflicts` 里直接输出，读者一眼能看到"哪些真没解决"。

**不做的事**：不取平均、不选一个当"更可信"、不用"多数论文支持"投票。三种做法都是在造一条新断言，而这条断言没有任何一篇论文说过。`uncertainty.undetermined` 会写明这一点。

## 4. 查询

六个查询模板在 `assets/query-templates.json`，执行器在 `scripts/query.py`。设计上要求每个查询都能在图谱上真的跑出结果，而不是把答案写死在模板里。

| id | 图上的操作 | 答不出时 |
|-|-|-|
| `q1-shared-concepts` | 找 `source_ids` 覆盖两篇的类节点，再按篇列实例 | 只有一篇时退化为单篇清单 |
| `q2-metric-across-papers` | 找同名指标实例的 `reports_value` 边，按篇分组 | 条件不可通约时 `comparable: null` + 原因，不硬给排名 |
| `q3-conflicts` | 读 `conflicts[]` 与对应边 | 无冲突时明确说"没有记录到冲突"，不给空数组 |
| `q4-single-source` | 找只出现在一篇的节点与边 | 用于回答"为什么不合并" |
| `q5-neighbours` | 给定节点的一跳邻域 | 节点不存在时 `status: undetermined` |
| `q6-evidence-for` | 给定边的 locator / offset / quote | 边不存在时说明 |

每条结果都带 `subgraph`（用到的节点与边 id）与 `evidence`（引文+locator），所以"这句话哪来的"永远能追到段落。

## 5. 25 项审计

18 error + 7 warning。error 影响 `status`（→ `failed`），warning 影响 `partial`。

### 结构（4）
| id | 级别 | 检查 |
|-|-|-|
| `SCHEMA_KEYS` | error | 图有必需的顶层键 |
| `NODE_VOCAB` | error | 节点类型在词表内 |
| `EDGE_VOCAB` | error | 谓词在词表内 |
| `DOMAIN_RANGE` | error | 主宾类型符合谓词的域与值域 |

### 证据（8）
| id | 级别 | 检查 |
|-|-|-|
| `EDGE_LOCATOR_RESOLVES` | error | 每条边指向存在的段落 |
| `QUOTE_VERBATIM` | error | 引文是段落文本的子串 |
| `OFFSET_MATCHES_QUOTE` | error | 偏移切片等于引文 |
| `OBJECT_IN_EVIDENCE` | error | 宾语出现在引文里 |
| `LITERAL_IN_EVIDENCE` | error | 数值出现在引文里 |
| `SUBJECT_IN_EVIDENCE` | warning | 主语出现在引文里 |
| `QUALIFIER_TRACEABLE` | warning | 限定词在引文里，或指向能支撑它的段落 |
| `NO_FABRICATED_PAGE` | error | 没有任何页码型 locator |

### 语义（7）
| id | 级别 | 检查 |
|-|-|-|
| `INSTANCE_OF_PRESENT` | warning | 实例声明了所属的类 |
| `CLASS_NEVER_HOLDS_VALUE` | error | 测量挂在实例上，不挂在类上 |
| `COMPARISON_SAME_EXPERIMENT` | error | 比较有条件，且两侧同篇 |
| `MERGE_JUSTIFIED` | error | 合并有规则与依据；实例未被合并 |
| `CONFLICT_REFS` | error | 冲突指向真实存在的边，处置值合法 |
| `HYPOTHESIS_CUED` | error | `hypothesised` 边的引文里有 hedge 词 |
| `REPORTED_OTHERS_CUED` | warning | 转述他人的边带引述标记 |

### 一致性与覆盖（6）
| id | 级别 | 检查 |
|-|-|-|
| `FORMULA_LINEARISED_NUMERIC` | warning | 没有从线性化段落里读数 |
| `NODE_ID_STABLE` | error | 节点 ID 等于内容哈希 |
| `DUPLICATE_EDGE` | warning | 没有两条边说同一件事 |
| `ORPHAN_NODE` | warning | 内容节点至少有一条边 |
| `SOURCE_IDENTITY` | error | 两篇论文不共享 DOI/标题/作者 |
| `QUERY_COVERAGE` | error | 至少 3 个查询有答案，且答案可追 |

`SOURCE_IDENTITY` 只对**共享**的元数据报错。两篇都没有 DOI 不是"它们是同一篇"，那是 intake 该报的 warning；在这里报错等于因为输入没给元数据就判整张图失败。
