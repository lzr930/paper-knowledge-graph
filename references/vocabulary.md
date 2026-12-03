# 实体与关系词表

词表是闭合的：`build_graph.py` 只接受这里出现过的类型与谓词，其余一律 `NODE_TYPE_UNKNOWN` / `PREDICATE_UNKNOWN` 丢弃。理由很简单——一个抽取器能自己发明谓词，就等于没有谓词：`improves`、`enhances`、`boosts` 会让同一件事在三篇论文里变成三种边，图上再也做不出比较。

机器可读版本在 `assets/entity-types.json` 与 `assets/relation-types.json`，本文是人读版本，两者必须一致。

## 实体类型（9）

| id | 定义 | 典型实例 |
|-|-|-|
| `author` | 论文署名作者 | `Alves Bárbara Samartini Queiroz` |
| `material` | 被研究、制备或施加的物质 | `biochar`、`sewage sludge`、`rice husk`、`cadmium` |
| `method` | 用于制备、表征或测量的程序 | `Langmuir isotherm`、`H2O2 aging`、`pyrolysis` |
| `task` | 论文追求的科学目标或实验类型 | `Cd adsorption`、`bioretention` |
| `metric` | 可测量的量 | `Cd retention (%)`、`CEC`、`pH`、`specific surface area` |
| `condition` | 给测量限定范围的条件 | `450 °C`、`dose 5 g/L`、`pH 5.7` |
| `organism` | 研究中点名的微生物或植物 | `Pseudomonas sp.`、`Trichoderma harzianum` |
| `conclusion` | 作者主张的论断（不是他测到的数） | `aging reduces Cd retention` |
| `paper` | 一篇语料论文，作为来源锚点 | `src-2021-heliyon` |

## 两个作用域

| scope | 含义 | 能否跨篇合并 |
|-|-|-|
| `class` | 用普通名词命名的一类东西（`biochar`、`pH`、`cation exchange capacity`） | 能。同名同型即同一类，自动合并 |
| `instance` | 某篇论文里的具体对象（这篇的稻壳生物炭、这组 16 个生物炭） | 不能。除非原文有一句话说二者等同 |

规矩只有一条，但很硬：**类节点永不承载测量值**。`pH` 这个类是概念，`SSB 450 的 pH 6.47` 才是测量。把 6.47 挂到 `pH` 类上，图会看起来更简洁，然后所有"这个 pH 是哪篇的、哪个样品"的问题都答不了。审计里 `CLASS_NEVER_HOLDS_VALUE` 就是守这条线。

## 关系谓词（15）

方向一律是**主语 → 谓语 → 宾语**。`domain` 是允许的主语类型，`range` 是允许的宾语类型（`literal` 表示宾语是数值而不是节点）。

### 结构与来源

| 谓词 | domain | range | 判据 |
|-|-|-|-|
| `instance_of` | material, method, metric, organism | 同左 | 实例属于类。**唯一允许跨篇的桥**，因为"某篇的稻壳生物炭是一种生物炭"不需要两篇做同一实验 |
| `part_of` | material, method, conclusion | 同左 | 原文说了或直接蕴含的整体-部分 |
| `authored_by` | paper | author | 只用于论文→作者，来源是 manifest，不是正文句子 |

### 方法与任务

| 谓词 | domain | range | 判据 |
|-|-|-|-|
| `uses` | task, material, method | method, material | 主语把宾语当作流程或投入 |
| `measured_by` | metric, task | method | 这个量是用那个方法测出来的。引文里通常有 `measured/determined/fitted … by/using` |
| `applied_to` | material, method, organism | material, organism, condition | 施加、接种、处理于 |
| `characterises` | method | material, metric, task | 方法用于表征某物，不含因果 |

### 数值与比较

| 谓词 | domain | range | 判据 |
|-|-|-|-|
| `reports_value` | metric, material, conclusion | `literal` | 主语被报告了一个数值+单位。**宾语必须是字面量**，不能是另一篇的数值节点——否则两篇的数字会在图上被当成同一个数 |
| `higher_than` | metric, material | metric, material | 主语在记录条件下高于宾语。**两侧必须同篇同实验**，且必须带 `qualifiers` |
| `lower_than` | metric, material | metric, material | 同上，方向相反 |

比较是本词表里最容易被滥用的两条。跨篇比较看起来最有价值，实际上最常出错：两篇的"去除率"往往不是同一初始浓度、同一剂量、同一温度下的同一个量。所以 build 直接拒收跨篇比较（`CROSS_PAPER_COMPARISON`），要求"能不能横向比"由查询层回答，而不是由一条边断言。

### 论断之间

| 谓词 | domain | range | 判据 |
|-|-|-|-|
| `supports` | conclusion, metric, task, material, method | conclusion | 作者把主语当作宾语的证据 |
| `contradicts` | conclusion, metric | conclusion | 同一命题、同一条件下不能同时成立。必须带 `conflict_group` |
| `tension_with` | conclusion, metric | conclusion, metric | 方向不一致但不算推翻（材料、尺度、条件不同）。**保留可见，永不平均** |

`contradicts` 与 `tension_with` 的分界是刻意严格的：只有"同一件事、同一条件、结论相反"才叫矛盾。把不同条件下的差异叫矛盾，会让图谱充满假冲突，读者很快就会学会忽略冲突标记——那比没有冲突标记更糟。

### 因果

| 谓词 | domain | range | 判据 |
|-|-|-|-|
| `affects` | method, material, condition, task, organism, metric | metric, conclusion, task | 引文里必须有显式因果或关联线索（increased/reduced/promoted…）。`polarity` 区分作者自己的数据与转述 |
| `no_effect_on` | 同 `affects` | 同 `affects` | 作者说没有显著变化。**单独成一个谓词**，这样零结果不会被悄悄丢掉，也不会被改写成正面结论 |

零结果在文献里系统性缺失，而它恰恰是判断"某个因素到底有没有用"的关键。给它一个谓词，是为了让它有机会进入图谱。

## 证据强度

每条边带 `evidence_strength`，取值：

| 值 | 含义 |
|-|-|
| `direct_experiment` | 本文自己做的实验 |
| `reported_statistic` | 本文报告的统计量（均值、拟合参数） |
| `literature_report` | 转述他人结果（引文里应有 reported by / according to 之类线索，审计给 warning） |
| `inference` | 由多个句子合成，`uncertainty` 里必须说明 |

## 极性

`polarity`: `asserted`（作者断言）/ `hypothesised`（作者假设、推测）/ `negated`（作者否认）。

`hypothesised` 的边，引文里必须有 hedge 词（may / might / suggest / could / likely / 可能 / 推测 / 或许），否则 `HYPOTHESIS_CUED`。这条检查防的是把"我们推测 X 可能…"抽成 `X affects Y` —— 那是最常见的失真。

## 扩词表

加实体：往 `assets/lexicon.json` 的 `entries` 追加 `{type, scope, surface, aliases}`。同义词写进 `aliases`；`label_key` 会自动做"去括号单位 + 折叠大小写"，所以 `Cd removal efficiency (%)` 与 `Cd removal efficiency` 自动同键，不用手写两遍。

加谓词：往 `assets/relation-types.json` 追加，必须给 `domain`、`range`、`definition`，并在 `scripts/build_graph.py` 的 `DOMAIN_RANGE_FALLBACK`（若有）与 `scripts/audit.py` 的 `EDGE_VOCAB` 同步。加谓词比加实体危险，因为谓词会改变整张图的语义，建议先问：现有 15 个里真的没有能表达它的吗？
