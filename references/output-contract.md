# 输出契约（result.json 与图谱文件）

`/app/output/result.json` 是唯一必需的机器可读交付，图谱本体随 result.json
的 `contract.graph.files` 一起交付。本文件说明字段、状态判定与常见错误。

## 1. 顶层结构

```json
{
  "case_id": "case-xxx",
  "status": "success | partial | unable",
  "skill": {"name": "paper-knowledge-graph", "version": "..."},
  "contract": {"graph": {...}, "queries": {...}},
  "sources": [{"path": "...", "sha256": "...", "chars": ...}],
  "graph": {
    "graph_id": "...", "schema": "kg-v1",
    "counts": {"nodes": 51, "edges": 56, "nodes_by_type": {...},
               "edges_by_predicate": {...}, "classes": 20, "instances": 31,
               "merged_keys": 1, "blocked_merges": 6, "conflicts": 5},
    "files": ["graph.json", "graph.graphml", "nodes.csv", "edges.csv", "graph.svg"]
  },
  "queries": {"counts": {"executed": 6, "answered": 6}, "items": [...]},
  "build": {"status": "ok", "errors": 0, "messages": [...]}
}
```

## 2. 图谱文件

| 文件 | 内容 |
|---|---|
| `graph.json` | 节点表 + 边表，**每条边带 verbatim 引文与锚点**（论文 id + 段落 + 字符跨度） |
| `graph.graphml` | 同一张图的 GraphML 导出（可导入 yEd/Gephi） |
| `nodes.csv` / `edges.csv` | 扁平表格式导出，可直接进 pandas / 数据库 |
| `graph.svg` | 图的静态渲染（评审无需登录即可查看） |

## 3. 节点与边的证据义务

- **节点**：类型必须来自 `assets/entity-types.json` 的封闭词表；实例节点带
  `source`（论文 + 段落 + 原文片段）。
- **边**：谓词来自 `assets/relation-types.json`；每条边必须携带
  `quote`（原文逐字引用）与 `anchor`（文件内位置）。审计逐条复检：
  引文在原文中找不到、跨度不匹配、谓词方向与原文相反的边直接丢弃并留错误码。
- **合并**：同名实体合并必须命中 `assets/merge-rules.json` 的规则；
  被规则拒绝的合并（blocked_merges）保留记录，不许静默平均。

## 4. 状态判定

| status | 条件 |
|---|---|
| `success` | 管线跑通、审计 0 error、所有查询有结论（answered 或明确 unanswerable） |
| `partial` | 部分材料无法解析或证据不足，`build.messages` 与 `qa-report` 说明缺口 |
| `unable` | 输入缺失或全部不可解析；**不编造节点与边** |

## 5. 常见错误

| 错误 | 后果 |
|---|---|
| 边没有 verbatim 引文 | 审计丢弃该边（可核验性不达标） |
| 谓词不在词表 | 审计报 vocabulary-violation |
| 合并无规则依据 | blocked_merges +1，图上保持分离 |
| 查询无结果却写 answered | qa-report 记 unanswerable-mismatch |
