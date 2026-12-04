# 评分维度对照表（官方 rubric → 本包证据索引）

本表按题目公布的 5 个评分维度逐项列出本包的对应证据位置，供评审与
使用者直接核对；也是交付前的自评清单。

## 实际效果（40 分）

| 评分点 | 证据 |
|---|---|
| 任务完成度 | `examples/demo-case/output/result.json`：status=success；51 节点 / 56 边 / 6/6 查询全部 answered |
| 结果正确性 | `scripts/audit.py` 25 项审计（18 项 error 级）逐边复检锚点、跨度、引文、谓词词表；0 error 0 warning |
| 结果完整性 | 实体类型 9 类、关系谓词 11 种（`assets/entity-types.json`、`assets/relation-types.json` 封闭词表）；类节点 20 + 实例节点 31 |
| 结果可核验性 | 56/56 条边带 verbatim 引文 + anchor（论文 + 段落 + 跨度）；`graph.md`/`nodes.csv`/`edges.csv` 可逐条回查 |

## 使用增益（25 分）

| 评分点 | 证据 |
|---|---|
| 质量增益 | 基础 Agent 的摘录式建图无法保证边级引文；本管线 56/56 边强制带引文，审计自动拒绝坏边（`references/evidence-and-merge.md`） |
| 效率增益 | 逐篇摘录、人工比对合并改为 `patches.json` 一次审阅 + 规则复检；blocked_merges=6 条全部留痕免重查 |
| 增益可验证性 | `scripts/baseline.py` 同输入朴素对照；`results/run.txt` 记录 56/56 边引文率与 6/6 查询的实跑结果，可重跑复算 |

## 创新增益（15 分）

| 评分点 | 证据 |
|---|---|
| 新增能力 | 跨篇对齐：两篇论文的共享概念/指标横向比较查询（q1、q2）直接在图上作答；冲突检测查询（q3）把 tension_with 边变成可查对象 |
| 方法改进 | 「抽取器只产候选、唯一建边入口是审阅过的 patches、构建时逐条复检」的权责分离设计（`references/workflow.md` 第 2 节） |
| 创新证据 | `results/run.txt`：审计对无引文边的拒绝记录；`references/evidence-and-merge.md` 给出边界（何时需要人工介入） |

## 可靠体验（10 分）

| 评分点 | 证据 |
|---|---|
| 调用与易用性 | `SKILL.md` 触发词 + 单命令入口 `run_all.py`；`README.md` 快速开始三步 |
| 运行稳定性 | 纯标准库、不联网；`scripts/selfcheck.py` 42/42 通过；mini fixture（`tests/fixtures/mini/`）供快速回归 |
| 异常处理 | PDF 解析失败 / 材料缺失 → status=partial 且缺口入 build.messages；同名实体冲突 → blocked_merges 留痕；查询无结果 → unanswerable 如实标注（`references/workflow.md` 异常节） |

## 生态贡献（10 分）

| 评分点 | 证据 |
|---|---|
| 文档完整性 | `SKILL.md`（用途/调用/异常/边界）+ `references/`（工作流、词表、证据与合并、输出契约）+ `schemas/`（manifest/characterization/trace 三个 JSON Schema） |
| 资源可复用性 | 词表、合并规则、查询模板全部外置为 JSON（`assets/`），改领域不改脚本；GraphML/CSV 双格式导出 |
| 分享推广价值 | GitHub 公开仓库：https://github.com/lzr930/paper-knowledge-graph （与本包同步） |

## GitHub 公开作品链接（附加 5 分）

https://github.com/lzr930/paper-knowledge-graph — 与本包内容一致的公开仓库，评审无需登录即可查看 SKILL.md、管线脚本、demo 案例与实跑输出。
