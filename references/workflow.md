# 七步流程

每一步都是一个独立可跑的脚本，输入输出都是磁盘上的 JSON。这样做的理由很实际：一步错了可以只重跑那一步，也可以拿中间产物和另一个人对账。`run_all.py` 只是把它们按顺序串起来，不额外做事。

```
/input ──intake──▶ work/corpus.json
                       │
                       ├──extract──▶ work/candidates.json   (accepted: false)
                       │                    │
                       │             review（人或 Agent）
                       │                    ▼
                       │            work/patches.json       (accepted: true)
                       │                    │
                       └────build_graph─────┴──▶ work/graph.json
                                                   │
                                    query ─────────┼──▶ work/queries.json
                                                   │
                                  export ──────────┼──▶ out/graph.*
                                                   │
                                   audit ──────────┼──▶ work/qa-report.json
                                                   │
                                assemble ──────────┴──▶ out/result.json
```

## 1. intake — 把输入变成一个可寻址的语料

`scripts/intake.py --input /input --out $W`

做三件事：

1. **认形状**。按 `material.json` → `primary/secondary-material.json` → `case.json` 内联段落 的顺序找段落；段落键名接受 `paragraph_id/id/pid/label`，正文接受 `text/body/content`。任何猜出来的东西都进 `assumptions`。
2. **定身份**。每篇的 `source_id / doi / title / authors / year / license / sha256` 只从它自己的条目读。`corpus-manifest.json` 存在时以它为准；缺失时依次尝试材料条目里的同名字段，都没有就空着并告警——**不借用第一篇的身份**。
3. **记风险**。段落 ID 重复、`page` 字段存在、行内公式线性化、材料为空，各写一条。

输出 `corpus.json`：`papers[].paragraphs[]` 每段带 `paragraph_id / section / text / offset_base / ids_synthetic / page_reported`。

判据与失败：

| 情况 | 行为 |
|-|-|
| 一个段落都没有 | `status: unusable`，退出码 **3**，写 `intake-report.json` 说明缺什么 |
| 段落 ID 重复 | 保留第一处，重复处写 warning |
| 有 `page` 字段 | 存成 `page_reported` 并警告"位置是 JATS 段落 ID，不是 PDF 页码" |
| 段落里出现 `$...$`、`<sup>`、`_{}` | 标 `inline_markup_risk`，该段的数值候选会被跳过（线性化后读数不可靠） |
| 无 DOI/作者/标题/许可 | 各一条 warning，不编造 |

## 2. extract — 只提候选，不建边

`scripts/extract.py --corpus $W/corpus.json --out $W/candidates.json`

三类候选：

- **词典命中**：`assets/lexicon.json` 的 surface 与 aliases，按最长匹配、互不重叠，记段落与偏移。
- **数值候选**：`数字 + 单位`，且数字前 48 字符内必须出现指标名词（efficiency/capacity/retention/content/concentration/pH/CEC/…），并且不能紧跟 `=` 或 `(`（那多半是参数而不是结果）。
- **方法线索**：`determined|measured|fitted … by|using|with` 之后的短语，且短语首字母大写或含方法词（spectroscopy/isotherm/ANOVA/pyrolysis…）。

所有候选 `accepted: false`。**这一步没有任何关系边**，因为同一句里出现两个东西不等于它们有关系；这条界线是整个管线的核心，破了它，后面的审计就只是在给噪声盖章。

## 3. review — 唯一能建边的入口

产出 `work/patches.json`。人工/Agent 审阅版与 `auto_patches.py` 回退版都遵守同一个 schema，区别只写进 `review_mode`。

```json
{
  "nodes": [{"key": "cd_retention", "label": "Cd retention (%)", "type": "metric",
             "scope": "instance", "instance_of": "cd_removal_performance",
             "aliases": ["Cd retention"],
             "evidence": [{"source_id": "src-2021-heliyon", "paragraph_id": "p0200",
                           "anchors": ["Cd retention"]}]}],
  "edges": [{"key": "e38", "subject": "ph_a", "predicate": "reports_value",
             "literal": {"value": 6.47, "unit": "pH", "raw": "pH of 6.47",
                         "quantity": "biochar_ph"},
             "source_id": "src-2021-heliyon", "paragraph_id": "p0120",
             "anchors": ["6.47"], "polarity": "asserted",
             "evidence_strength": "direct_experiment",
             "qualifiers": [{"type": "material", "text": "SSB 450", "verbatim": true}]}],
  "merges": [{"a": "...", "b": "...", "basis": "..."}],
  "merge_candidates": [{"a": "...", "b": "...", "decision": "block", "rule": "...", "basis": "..."}],
  "conflicts": [{"id": "cf-1", "type": "...", "handling": "resolved_by_scope",
                 "edges": ["e4", "e5"], "reason": "..."}]
}
```

审阅时只有四个判断：这个词是不是论文里的这个对象、这条关系原文有没有明说、这两个节点是不是一个东西、这个数值是不是这个条件下的。其余（哈希、ID、偏移、引文、格式）都交给脚本。

## 4. build — 逐条复检，不合格就丢

`scripts/build_graph.py --corpus $W/corpus.json --patches $W/patches.json --out $W/graph.json`

对每条边按顺序检查，命中即丢弃该边并记录错误码（不静默修正）：

| 错误码 | 含义 |
|-|-|
| `NODE_TYPE_UNKNOWN` / `PREDICATE_UNKNOWN` | 不在受控词表 |
| `DOMAIN_VIOLATION` / `RANGE_VIOLATION` | 主宾类型不在该谓词允许的范围 |
| `LOCATOR_UNKNOWN` | 引用的段落不存在 |
| `ANCHOR_MISSING` / `EVIDENCE_UNBOUND` | 没有锚点，或锚点无法在段落里围出一个合法跨度 |
| `QUOTE_NOT_VERBATIM` | 引文不是原文子串 |
| `LITERAL_MISSING` / `UNIT_MISSING` | 数值边缺值或缺单位 |
| `CROSS_PAPER_COMPARISON` | 比较的两侧不是同一篇里都有据 |
| `COMPARISON_UNSCOPED` / `CONTRADICTION_UNSCOPED` | 比较没写条件 / 矛盾没写冲突组 |
| `QUALIFIER_NOT_VERBATIM` / `QUALIFIER_BASIS_UNKNOWN` | 限定词既不在引文里，也没指向能支撑它的段落 |
| `MERGE_TYPE_MISMATCH` / `INSTANCE_OF_UNKNOWN` / `INSTANCE_OF_MULTI` | 合并或上位类不成立 |
| `CONFLICT_EDGE_UNKNOWN` | 冲突指向一条已被丢弃的边 |
| `NODE_WITHOUT_EVIDENCE` / `NODE_EVIDENCE_SPAN` | 节点没有证据，或节点证据跨度过长 |

节点 ID 由内容决定：`ent_ + sha256(type, label_key, scope[, source_id])[:12]`。类节点全局唯一，实例节点按论文作用域唯一——两条同名的"生物炭"因此在结构上就不可能变成同一个节点，除非显式合并。

边的 ID 同理：`edge_ + sha256(subject, predicate, object|literal, source, paragraph, folded quote)[:12]`。同样的输入重跑，ID 不变；把引文改一个字，ID 就变，`change_log` 能看出来。

## 5. query — 在图上真的跑

`scripts/query.py --graph $W/graph.json --corpus $W/corpus.json --out $W/queries.json`

六个执行器（见 `assets/query-templates.json`）对图做实际遍历，不是模板填空。每条结果固定五件套：

`answer`（结构化答案）、`subgraph`（用到的节点与边）、`evidence`（引文与定位）、`undetermined`（答不出的部分和原因）、`status`（`answered` / `undetermined`）。

答不上来时 `answer` 为空、`undetermined` 有话说。返回一个空数组假装答了，是最容易犯也最难发现的错。

## 6. export — 给人看，也给工具吃

`scripts/export.py --graph $W/graph.json --out /app/output`

- `graph.graphml`：Gephi/yEd 直接打开，属性完整；
- `graph.svg`：双栏布局，左类右实例，共享类用连线颜色区分来源；数据驱动，节点数与边数变化时自动重排；
- `nodes.csv` / `edges.csv` / `evidence.csv`：一行一条，`evidence.csv` 一行一条引文，便于逐条核对；
- `graph.md`：实体表、关系表、冲突表，人读的摘要。

## 7. audit — 25 项，逐条给判据

`scripts/audit.py --corpus … --graph … --queries … --out $W/qa-report.json`

18 项 error + 7 项 warning，见 `references/evidence-and-merge.md` 末节。退出码 1 表示有 error。

审计不是 build 的重复：build 只看单条边，审计看整张图。比如"一个类节点身上挂着测量值"，单条边看不出问题（域是合法的），只有把图当整体看才发现。

## 8. assemble — 交卷

`scripts/assemble.py --input /input --work $W --out /app/output`

写 `result.json`（`case_id / status / contract / sources / graph / queries / build / qa / merge_log / conflicts / uncertainty / pipeline / outputs`）、`uncertainty.json`、`SHA256SUMS`。

`status` 的判据：

```
qa.errors or build_errors or 没有节点   → failed
warnings or 有查询未答                  → partial
其余                                    → success
```

`SHA256SUMS` 是旁挂文件，不把摘要嵌进 `result.json`——嵌进去就要处理"文件包含自己的摘要"这个自指问题，而那个问题没有诚实的解。
