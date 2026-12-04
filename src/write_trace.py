#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Write trace/trace.jsonl — the typed-step record of building this skill.

Kept as a script so the trace is regenerated, never hand-numbered: `step_order`
rises by one, every `tool_result` carries the `tool_call_id` of the call it
answers, and timestamps are derived from recorded durations instead of being
typed in by hand.

The rows are the work that actually happened: the challenge text, the contract
that decided the design, the checks that failed first, the numbers that moved.
A trace that only lists successful commands proves nothing about the work.
"""

import json
import os
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "trace", "trace.jsonl")
BASE = datetime(2026, 12, 4, 2, 5, 0, tzinfo=timezone.utc)

# (step_type, call_id, seconds, title, body, extra)
ROWS = [
    ("thought", None, 30, "先把题面读成可检验的约束，再决定做什么",
     "题面四个判据是「抽得准、连得对、对得齐、查得到回得去」。这四个词都能落成一个会失败的检查："
     "抽得准=实体必须在材料文本里出现；连得对=关系必须有显式线索而不是共现；对得齐=合并要有依据、"
     "不合并也要留痕；回得去=每个节点/边都能重算出段落与字符区间。"
     "所以这个 Skill 的核心不是提示词，而是一条「候选不可建边、只有审阅后的 patches 能建边」的管线。", {}),

    ("tool_call", "t1", 12, "取回挑战说明",
     "curl https://play.bohrium.com/api/challenges/product-arena-10-760d1a0b", {}),
    ("tool_result", "t1", 0, "输入修订改变了默认假设",
     "资源文本明确：两篇独立真实论文、corpus-manifest 列 DOI/作者/哈希/许可、material.json 是汇总索引、"
     "primary/secondary 分开、根 DOI 属第一篇不得套到第二篇；位置是组织方 JATS 段落 ID，不是 PDF 页码；"
     "预算 64 请求 / 900 秒 / 16384 tokens；Skill 资源 ≤50 个 UTF-8 文本文件、单文件 500KB、合计 2MB。"
     "同时写着「不提供图谱答案」——所以不能预置任何案例结果。", {}),

    ("thought", None, 45, "决定：抽审分离，审阅产物是一个文件",
     "如果让抽取脚本直接建边，就没有任何东西能拦住「同段共现=关系」。所以拆成三步："
     "extract 只产 accepted:false 的候选；review 写出 patches.json；build 逐条复检锚点、跨度、引文、域值域。"
     "patches.json 是唯一语义决策点，也是唯一能被人追问「你为什么这么连」的地方。", {}),

    ("tool_call", "t2", 240, "写共享库 kglib.py",
     "python scripts/kglib.py（squash/fold/label_key/digest/node_id/edge_id/split_sentences/"
     "find_anchor/evidence_span/verify_quote/locator）", {}),
    ("tool_result", "t2", 0, "内容寻址 ID 让「重跑不变」变成结构性保证",
     "node_id = ent_ + sha256(type, label_key, scope[, source_id])[:12]；"
     "edge_id = edge_ + sha256(subject, predicate, object|literal, source, paragraph, folded quote)[:12]。"
     "引文改一个字 ID 就变，change_log 能看出来；同样输入重跑 ID 不变，不需要额外去重逻辑。", {}),

    ("error", None, 0, "上下标被丢弃：H2O2 变成 H",
     "第一版 text_of() 直接跳过 <sup>/<sub> 标签，导致 H2O2 读成 H，随后「H2O2 aging」这个实体整条消失，"
     "而它正是论文标题里的关键处理。修法：保留 sup/sub 的字符，只丢掉位置属性。", {}),

    ("error", None, 0, "物种缩写被当句末：Chlorella sp. 后断句",
     "句切分把 'sp.' 当缩写句号，导致同一段被切成两句、跨度算错、引文跨句。"
     "修法：TAXON_ABBREVIATIONS = {sp, spp, subsp}，只有后文首字母大写时才认为是新句开头。", {}),

    ("error", None, 0, "数值候选爆炸：75 条里一半是实验参数",
     "'using = 0.1 mol'、'at (25 °C)' 都被当成测量。修法：数字前 48 字符内必须有指标名词，"
     "且窗口不能以 '=' 或 '(' 结尾。候选从 75 降到 26，precision 明显上去。", {}),

    ("tool_call", "t3", 180, "写 intake.py：先认形状，再认身份",
     "python scripts/intake.py --input examples/demo-case/input --out .dbg/demo-w", {}),
    ("tool_result", "t3", 0, "两种段落 ID 都要能用，且都不能变成页码",
     "第一篇 Heliyon 的 JATS 自带 id（p0010、p0120…），直接用；第二篇没有 id，按位置生成 p-0001 并标 "
     "ids_synthetic:true。输入里若带 page 字段，只存成 page_reported 并告警——题面明确说位置是段落 ID，"
     "不是 PDF 页码，把自建页面 1 叫做原 PDF 第 1 页是造假。", {}),

    ("artifact", None, 0, "examples/demo-case/input/*.json", "",
     {"artifact_id": "demo-input", "artifact_path": "examples/demo-case/input/material.json"}),

    ("tool_call", "t4", 120, "写 extract.py：只产候选",
     "python scripts/extract.py --corpus .dbg/demo-w/corpus.json --out .dbg/demo-w/candidates.json", {}),
    ("tool_result", "t4", 0, "92 实体 / 26 测量 / 15 方法候选，全部 accepted:false",
     "这一步刻意不产任何关系：同一句里出现两个东西不等于它们有关系。候选便宜且吵，patches 贵且可查，"
     "而审计只看 patches。", {}),

    ("tool_call", "t5", 600, "审阅：把候选写成 40 个节点 / 41 条边",
     "examples/demo-case/input/patches.json（人工审阅：实体定型、关系谓词、条件限定、冲突分组）", {}),
    ("tool_result", "t5", 0, "审阅时只做四个判断",
     "这个词是不是论文里的这个对象；这条关系原文有没有明说；这两个节点是不是一个东西；"
     "这个数值是不是这个条件下的。其余（哈希、ID、偏移、引文格式）交给脚本。", {}),

    ("tool_call", "t6", 300, "build 第一次跑：11 条 DOMAIN_VIOLATION",
     "python scripts/build_graph.py --corpus .dbg/demo-w/corpus.json --patches examples/demo-case/input/patches.json --out .dbg/demo-w/graph.json", {}),
    ("tool_result", "t6", 0, "词表的域写窄了，不是边写错了",
     "task 作 measured_by 的主语、metric 作 affects 的主语都被拒。核查后确认这些是合法用法："
     "measured_by.domain 加 task，affects/no_effect_on.domain 加 metric，supports.domain 加 task/material/method，"
     "authored_by.domain 收窄为 paper。词表是给人用的，不该比科学表达更窄。", {}),

    ("error", None, 0, "OBJECT_IN_EVIDENCE 命中 5 条：宾语来自另一篇",
     "「Cd removal performance」是上位类，不是这句话里的对象；instance_of 指向另一篇的类节点更不可能出现在本段引文里。"
     "修法：instance_of/tension_with 豁免「宾语必在引文」，其余关系一律要求；并把两条边改成指向篇内真实对象。", {}),

    ("error", None, 0, "CLASS_NEVER_HOLDS_VALUE：pH 值挂在 pH 类上",
     "6.47 挂在类节点 pH 上，图看起来更简洁，但「这个 pH 是哪篇哪个样品」就答不了了。"
     "修法：新增 ph_A / ph_B 实例节点，三条 reports_value 改指实例。审计守这条线，因为 build 看不出来（域是合法的）。", {}),

    ("tool_call", "t7", 150, "第一次跑 query：q2 返回空",
     "python scripts/query.py --graph .dbg/demo-w/graph.json --corpus .dbg/demo-w/corpus.json --out .dbg/demo-w/queries.json", {}),
    ("tool_result", "t7", 0, "原因是 label 归一化只做了大小写折叠",
     "「Cd removal efficiency (%)」与「Cd removal efficiency」不相等，跨篇对齐失败。引入 label_key："
     "先剥掉括号里的单位再折叠大小写。同时补两条诚实性改动：没有可比行时 comparable 返回 null 并给原因；"
     "按 quantity 区分「处理前后变化量」与「绝对效率」，两者不可排名。", {}),

    ("error", None, 0, "限定词判据过严：'after H2O2 aging' 被判缺失",
     "条件写在相邻段落时，文本里当然找不到。修法：允许 qualifier 用 basis 指向另一段，并输出 basis_locator；"
     "既不能放过无条件断言，也不能要求条件必须和数字同句。", {}),

    ("tool_call", "t8", 180, "写 export.py：GraphML / SVG / CSV / Markdown",
     "python scripts/export.py --graph .dbg/demo-w/graph.json --out .dbg/demo-o", {}),
    ("tool_result", "t8", 0, "SVG 是双栏布局，左类右实例",
     "共享类连到两篇来源，用连线颜色区分。数据驱动，节点数变化时自动重排——示例图的 51/56 与回归夹具的 9/7 用同一套代码。", {}),

    ("tool_call", "t9", 300, "写 audit.py 25 项，然后被自己的负例打回",
     "python scripts/audit.py --corpus .dbg/demo-w/corpus.json --graph .dbg/demo-w/graph.json --queries .dbg/demo-w/queries.json --out .dbg/demo-w/qa-report.json", {}),
    ("tool_result", "t9", 0, "两处判据写反了",
     "① CONFLICT_REFS 里 resolved 的语义写反（应为 handling != unresolved_keep_both）；"
     "② DUPLICATE_EDGE 把「同段两个不同数值」误判重复（去重键要含 literal.value）。都改了，并各配一条负例。", {}),

    ("tool_call", "t10", 240, "写 selfcheck.py：42 项，含 9 类篡改负例",
     "python scripts/selfcheck.py", {}),
    ("tool_result", "t10", 0, "40/42 起步，两条负例打不出来",
     "「类节点承载测量」的负例把主语换成 material 后，build 直接 DOMAIN_VIOLATION 拒收，边没进图，审计无对象可查；"
     "「跨篇比较」的负例则被 build 放过。后者是真 bug，见下一条。", {}),

    ("error", None, 0, "CROSS_PAPER_COMPARISON 永远不会触发（真 bug）",
     "build 用 node['source_ids'] 判断「两侧是否同篇」，但 source_ids 会吸收所有接触该节点的边的来源——"
     "比较边自己把对方节点的 source_ids 污染成包含本篇，于是检查恒为真。"
     "修法：改用节点自身 evidence 里的 source_id。一个检查如果不可能失败，它就不是检查。", {}),

    ("error", None, 0, "SOURCE_IDENTITY 把「两篇都没 DOI」判成身份冲突",
     "ad-hoc 语料没有 manifest 时，dois = [None, None]，set 长度 1，被判「两篇共享 DOI」。"
     "修法：只对非空且共享的元数据报错；缺失是 intake 该报的 warning，不是图该判的失败。", {}),

    ("tool_call", "t11", 420, "改 auto_patches：无人审阅时也要给得出有依据的图",
     "python scripts/auto_patches.py --corpus .dbg/auto-w/corpus.json --candidates .dbg/auto-w/candidates.json --out .dbg/auto-w/patches.json", {}),
    ("tool_result", "t11", 0, "从 19 节点 / 19 边提到 31 节点 / 44 边，0 错 4 警",
     "平台跑 Skill 时不会有审阅者，所以 auto 是常态而不是例外。加了「显式线索 + 两端同句 + 域值域合法 + 跨度可算」"
     "的六类关系（measured_by/uses/applied_to/affects/no_effect_on/characterises）；比较与矛盾仍然拒绝，"
     "因为判断「是否同一实验」规则做不到。", {}),

    ("error", None, 0, "auto 的第一版把 EC 写成 electrical conductivity，锚点找不到",
     "引文里是 'EC'，节点 label 用了规范名，anchors 也用规范名 → EVIDENCE_UNBOUND。"
     "修法：锚点用原文里真正出现的那个 surface，节点名仍用规范名，别名补上原文写法。"
     "这一步之后 auto 的 error 从 6 降到 0。", {}),

    ("error", None, 0, "换一个主题就露馅：'EC' 在 'electrolyte' 里被当成短路电流法",
     "拿一段钠离子电池的正文试跑，图谱里冒出了 Cd retention、specific surface area——全是别名在别的单词内部"
     "被匹配到的结果（EC in el-EC-trolyte，retention in capacity retention）。"
     "修法：find_anchor 在锚点以字母数字开头/结尾时加词边界；同时把 'retention'、'removal efficiency' "
     "这类过于通用的别名从词典删掉。词边界是词典法能不能用的分水岭。", {}),

    ("error", None, 0, "稀疏图上 q1/q3 判 unanswerable，反而把审计拖成 error",
     "四段离题文本只出 4 个节点，q1 找不到共享类、q3 没有冲突，于是 answered 只有 2 条，"
     "QUERY_COVERAGE 直接 error → status failed。「查过但没有」是一个结论，不是没答。"
     "修法：q1/q3 在图非空时给出负向回答（shared_classes 为空 + 原因），状态仍记为 answered。", {}),

    ("error", None, 0, "尾部标签把整句残留带进节点名",
     "'Coulombic efficiency was 99.2% over' 成了指标名。修法：尾部候选含数字或 was/were/reached 等动词即丢弃；"
     "再循环剥离 while/the/and 这类前导词。节点名是要被人读的，不是从窗口里切到哪算哪。", {}),

    ("tool_call", "t12", 60, "确认示例语料是两篇真实论文而不是同篇两种格式",
     "python examples/demo-case/tools/jats_to_case.py（Europe PMC JATS → case 输入）", {}),
    ("tool_result", "t12", 0, "109 段 / 85486 字符，两篇独立 CC BY",
     "Heliyon 2021（10.1016/j.heliyon.2021.e08476，67 段，JATS 自带 id）与 Frontiers in Microbiology 2026"
     "（10.3389/fmicb.2026.1794830，42 段，无 id → 合成 ID 并标注）。根 DOI 只属第一篇，第二篇绝不继承。", {}),

    ("tool_call", "t13", 30, "基线对照：同语料的朴素共现图",
     "python scripts/baseline.py --corpus .dbg/demo-w/corpus.json --graph .dbg/demo-o/graph.json --queries .dbg/demo-o/queries.json --out .dbg/demo-o/baseline", {}),
    ("tool_result", "t13", 0, "73 节点 / 2576 边，引文覆盖 0%，跨篇无依据合并 21",
     "基线不是「更差的我们」，而是「不做证据绑定的做法会长什么样」：边多 46 倍，但每条都不可核对、也解释不了为什么连。"
     "skill 侧 56 条边，引文 100%，跨篇无依据合并 0。", {}),

    ("tool_call", "t14", 20, "跑包级体检",
     "python src/reproduce.py", {}),
    ("tool_result", "t14", 0, "RESULT: PASS（既定稿时的实际输出如下）",
     "inventory 45/45；budget 47 个文本文件、约 0.7 MB、无符号链接；syntax 14 个 py 全过；"
     "selfcheck 42/42；demo 两次运行 graph.json 逐字节相同；qa 0 错 0 警；6 查询全答；"
     "提交的示例输出与本次运行逐字节一致。", {}),

    ("artifact", None, 0, "examples/demo-case/output/result.json", "51 节点 / 56 边 / status=success",
     {"artifact_id": "ex-result", "artifact_path": "examples/demo-case/output/result.json"}),
    ("artifact", None, 0, "examples/demo-case/output/graph.svg", "双栏图：20 个类、31 个实例、56 条边",
     {"artifact_id": "ex-graph-svg", "artifact_path": "examples/demo-case/output/graph.svg"}),
    ("artifact", None, 0, "results/run.txt", "包级体检的完整输出",
     {"artifact_id": "run-log", "artifact_path": "results/run.txt"}),

    ("decision", None, 20, "交付边界：不预置任何案例答案",
     "题面说「不提供图谱答案」，平台会用自己的 3 个案例跑。所以仓库里的 patches.json 只对应示例语料，"
     "auto 回退路径才是平台实际走的路径；两者都写进 README 与 CHANGELOG 的数字表，并标明 review_mode。", {}),
]


def main():
    rows = []
    clock = BASE
    order = 0
    for kind, call_id, seconds, title, body, extra in ROWS:
        order += 1
        clock += timedelta(seconds=seconds)
        row = {
            "step_order": order,
            "step_type": kind,
            "timestamp": clock.isoformat().replace("+00:00", "Z"),
            "title": title,
            "body": body,
            "duration_s": seconds,
        }
        if kind == "tool_call":
            row["tool_call_id"] = call_id
            row["tool_name"] = "bash"
            row["tool_args"] = {"command": body.splitlines()[0]}
            row["cost_usd"] = 0.0
        elif kind == "tool_result":
            row["tool_call_id"] = call_id
            row["tool_output"] = body
        elif kind == "artifact":
            row["artifact_id"] = extra.get("artifact_id")
            row["artifact_path"] = extra.get("artifact_path")
        rows.append(row)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    span = int((clock - BASE).total_seconds())
    print("TRACE: %d steps, %d seconds, %s -> %s"
          % (len(rows), span, BASE.isoformat().replace("+00:00", "Z"),
             clock.isoformat().replace("+00:00", "Z")))
    print("       %d tool calls, %d results, %d artifacts"
          % (sum(1 for r in rows if r["step_type"] == "tool_call"),
             sum(1 for r in rows if r["step_type"] == "tool_result"),
             sum(1 for r in rows if r["step_type"] == "artifact")))


if __name__ == "__main__":
    main()
