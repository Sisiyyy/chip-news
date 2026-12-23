"""第 5 步 GPU 周度研究报告：每周一份。以本周最热的 GPU 话题为焦点做研究（问题、框架、机制、情景、主体影响），
其余话题写成“信号—含义—判断”，新闻只当证据用，不逐条复述（Markdown）。

只研究 GPU：材料只取 GPU 相关的稿件；存储、封装、政策等赛道的稿件，要编辑写明了对 GPU 的影响或涉及 GPU 厂商才收。

格式参照用户提供的行业研究报告：标题带日期，执行摘要和判断表在前，再分章节展开。读者是 GPU 行业的专业人士：
信息密度优先，多用表格和 Mermaid 图表（象限图、产业链流程图、柱状图、时间线），不反复交代信息源。
材料只用本站已核对过的稿件；报告里的数字逐行核对，找不到依据的句子、表格行或整张图删掉；图表先查语法，不合格的去掉；参考来源和链接由程序附上。
网站上只显示标题、摘要和主要结论，完整版是 site/data/reports/ 下的 .md 文件，可以下载。
"""
from __future__ import annotations

import datetime as dt
import math
import os
import re
from collections import Counter

from . import numbers as num
from . import taxonomy as tx
from .common import BJT, SITE, from_iso, iso, load, log, save
from .editor import _DATA_RULE, _arr, _obj, _tidy, S, score

KEEP = 30                  # 网站上保留最近多少份
EVERY_HOURS = 7 * 24 - 2   # 每周一份；减 2 小时，让它落在每周同一天的同一轮更新
RETRY_HOURS = 6            # 没写成的话，隔多久再试
MIN_EVENTS = 10            # 一周的 GPU 稿件少于这么多就不写
PER_TOPIC = 12             # 每个话题最多取几条
MAX_EVENTS = 80
MAKERS = {"nvidia", "amd", "moorethreads", "metax", "biren", "iluvatar", "enflame", "cambricon", "hygon"}

_gpuish = lambda e: tx.TRACKS[e["track"]]["gpu"] or bool(e.get("gpu")) or bool(MAKERS & set(e.get("companies") or []))
# 话题：id、名称、范围、图标（用赛道图标）、哪些稿件算
TOPICS = [
    ("dc", "数据中心 GPU", "英伟达、AMD、英特尔等的数据中心 GPU：产品、路线图、出货与价格", "gpu", lambda e: e["track"] == "gpu"),
    ("cn", "国产 GPU", "摩尔线程、沐曦、壁仞、燧原、天数智芯、海光、寒武纪、华为昇腾等", "cngpu", lambda e: e["track"] == "cngpu"),
    ("cloud", "GPU 算力需求与云", "云厂商与 AI 数据中心的 GPU 采购、算力租赁价格、资本开支和供电", "cloud", lambda e: e["track"] == "cloud"),
    ("supply", "GPU 供应链", "HBM、CoWoS 等先进封装、晶圆代工和互联对 GPU 供给的约束", "packaging",
     lambda e: e["track"] in ("memory", "packaging", "foundry", "link", "equipment") and _gpuish(e)),
    ("policy", "GPU 与出口管制", "出口管制、关税、审查和合规对 GPU 销售与流向的影响", "policy", lambda e: e["track"] == "policy" and _gpuish(e)),
    ("gaming", "游戏与消费级 GPU", "GeForce、Radeon、Arc 等显卡的发布、价格、供货与驱动", "gaming", lambda e: e["track"] == "gaming"),
    ("asic", "GPU 的竞争者：ASIC 与 TPU", "谷歌 TPU、亚马逊 Trainium 等自研芯片对 GPU 的替代与竞争", "asic", lambda e: e["track"] == "asic"),
    ("capital", "GPU 厂商财报与资本", "GPU 厂商的财报、指引、融资、并购和股价大幅波动", "capital", lambda e: e["track"] == "capital" and _gpuish(e)),
]
TOPIC = {t[0]: t for t in TOPICS}

SCHEMA = _obj({"title": S, "summary": S, "points": _arr(S), "body": S})

_REPORT_STYLE = f"""写作要求：
- 读者是 GPU 行业的专业人士（芯片设计、供应链、云厂商、产业研究）。信息密度优先：每句话都带新信息，多用数字、型号、规格、份额、价格、产能和时间表；不写常识性背景、过渡句和套话，后面的章节不重复执行摘要。
- 术语用业内通行写法，不解释基础概念，如 HBM3E、CoWoS-L、TDP、FP8、NVLink、Scale-up、Capex、ASP、良率。公司用大陆通行译名（英伟达、台积电、SK 海力士），型号、制程保留原文。正文里中文与英文、数字之间空一格。
- 确定的事实直接陈述，不写“据某某报道”；只有传闻、未经证实或各方说法不一致时才点明出处或标“传闻”。
- 判断要有依据，措辞克制（“我们判断”“可能”）；可以判断需求、供给、价格和竞争格局的走向，但不推荐个股、不预测股价。
- 只用输入里的信息，数字、型号、日期、金额照录，不自行换算单位或货币，不补充输入之外的数据。
- 不写个人私生活；对个人的指控只写官方已公开的程序和当事方回应，未经司法认定的写“被指”“涉嫌”；涉案者若不是现任企业负责人或公职人员，只写身份，不写姓名。
- 涉及两岸、领土和选举的表述保持中性，只转述各方说法；台湾的官方机构写作“台湾方面”。
- {_DATA_RULE}"""

SYSTEM = f"""你是 GPU 行业的资深研究员，为 GPU 行业的专业读者写周度研究报告。输入是本周 GPU 相关的新闻稿件（按话题分组，每条带编号 [n]）、本周焦点话题，以及上期报告的核心判断（如有）。
这是研究报告，不是新闻汇总：要提出问题、给出判断并论证。新闻是证据，用来支撑或修正判断；不要逐条复述新闻，同一事实只在最能说明问题的地方出现一次。
输出：
- title：本周最重要的研究判断，一句话，不超过 32 个字。
- summary：120 到 200 字，写结论和最关键的依据，网站会单独显示。
- points：3 到 5 条核心结论，每条一句，是判断而不是新闻，含关键数字。
- body：Markdown 正文。不写一级标题，不写参考来源（程序附上）。结构：
  ## 执行摘要
  编号列出核心结论，每条写清“判断、依据、对 GPU 的影响”。然后一张判断表，列为：细分方向、核心判断、综合优先级、确定性、上限、判断依据。综合优先级指是否值得深入研究跟踪，确定性指趋势和商业模式的确定程度，上限指该方向对 GPU 产业价值的上限，都用“高、中高、中、中低、低”。表后紧跟一张象限图，横轴确定性，纵轴综合优先级。
  ## 一、研究问题与框架
  提出本周焦点下 2 到 3 个关键研究问题，说明用什么框架回答（供需、价值链、竞争格局、情景分析等），不超过两段。
  ## 二、焦点研究
  围绕研究问题展开 3 到 5 个小节，标题形如“### 1. …”，写成论证而不是新闻。可以包括：
  - 机制：变化通过什么路径影响 GPU 的需求、供给、价格和竞争；
  - 定量拆解：用输入里的数字做对比表，说明规模、份额、产能、价格之间的关系；
  - 情景：基准、乐观、悲观三种情景各自的触发条件，以及对 GPU 出货、价格、格局的影响方向和程度，用表格；
  - 主体影响：英伟达、AMD、国产 GPU 厂商、云厂商、服务器厂商、上游供应链各自受到的影响和可能的应对，用表格。
  ## 三、产业链结构性变化
  一张流程图画出传导路径；一张表，列为：环节、结构性变化、议价力或价值量变化、判断。
  ## 四、其他方向的研究要点
  焦点以外的话题写成一张表，列为：方向、信号、含义、判断；每个话题 2 到 3 行，不罗列新闻。
  ## 五、关键数据
  一张表，列为：指标、数值、口径或说明；只收输入里明确给出的数字。有 3 个以上同口径、可比较的数字时，再画一张柱状图。
  ## 六、趋势判断与研究结论
  分需求、供给、价格、竞争格局四个小节，每节写判断、核心逻辑和证伪条件（出现什么信号说明判断错了）。有上期判断时，说明本周是强化、维持还是修正。
  ## 七、风险与跟踪清单
  一张表，列为：事项、当前状态、观察节点、影响；再画一张时间线图，列接下来的关键节点。
- 图表用 Mermaid 代码块，只用下面四种，严格照格式。图里的文字不要用双引号、方括号、圆括号、冒号和分号；流程图的节点编号只用一个大写字母。
  象限图（坐标在 0 到 1 之间，和判断表一致）：
  ```mermaid
  quadrantChart
      title 关注度与确定性
      x-axis 确定性低 --> 确定性高
      y-axis 关注度低 --> 关注度高
      quadrant-1 重点跟踪
      quadrant-2 高关注待验证
      quadrant-3 观察
      quadrant-4 确定但影响有限
      细分方向甲: [0.55, 0.85]
      细分方向乙: [0.30, 0.40]
  ```
  流程图：
  ```mermaid
  flowchart LR
      A[变化甲] --> B[影响乙]
      B --> C[影响丙]
  ```
  柱状图（数值照录输入里的数字，单位一致；标题和横轴标签不含空格）：
  ```mermaid
  xychart-beta
      title 标题
      x-axis [甲, 乙, 丙]
      y-axis 单位
      bar [1, 2, 3]
  ```
  时间线（最多 8 个节点）：
  ```mermaid
  timeline
      title 关键节点
      12月18日 : 事件甲
      12月21日 : 事件乙
  ```
- 可以运用行业常识解释机制、技术原理和产业结构；具体事实、数字、日期和公司动态只能来自输入，输入里没有的最新情况不写，拿不准的常识不写。
- 依据编号写在段落或表格行末尾，如 [3][7]，不必每句都标。
- 只研究 GPU：每部分都落到 GPU 的需求、供给、性能、价格和竞争上，与 GPU 无关的芯片话题不展开。
- 正文 6000 到 9000 字，不含图表代码。
{_REPORT_STYLE}"""


def md_date(s: str) -> str:
    d = from_iso(s).astimezone(BJT)
    return f"{d.year} 年 {d.month} 月 {d.day} 日"


def _dir():
    return SITE / "data" / "reports"


def index() -> list[dict]:
    return load(SITE / "data" / "reports.json") or []


def due(state: dict, t: dt.datetime) -> bool:
    idx = index()
    if idx and t - from_iso(idx[0]["d"]) < dt.timedelta(hours=EVERY_HOURS):
        return False
    tried = state.get("report_try")
    return not tried or t - from_iso(tried) >= dt.timedelta(hours=RETRY_HOURS)


def _pool(state: dict, t: dt.datetime) -> dict[str, list[dict]]:
    """各话题近一周写好稿的事件，按头条分数从高到低。"""
    since = iso(t - dt.timedelta(days=7))
    evs = [e for e in state["events"].values() if e.get("level") in ("full", "brief") and e.get("title") and e.get("last", "") >= since]
    out = {tid: sorted((e for e in evs if f(e)), key=lambda e: -score(e, t)) for tid, _, _, _, f in TOPICS}
    return {k: v for k, v in out.items() if v}


def week(state: dict, t: dt.datetime) -> list[tuple[str, list[dict]]]:
    """本周各 GPU 话题和各自最重要的稿件，按热度从高到低；第一个就是本周焦点。"""
    pool = _pool(state, t)
    heat = Counter({k: sum(e["imp"] ** 2 * (1 + math.log2(1 + e["outlets"])) for e in v) for k, v in pool.items()})
    out, total = [], 0
    for k, _ in heat.most_common():
        take = pool[k][:min(PER_TOPIC, MAX_EVENTS - total)]
        if take:
            out.append((k, take))
            total += len(take)
    return out


def _material(groups: list[tuple[str, list[dict]]]) -> tuple[str, str, list[dict]]:
    """返回 (给模型的材料, 用来核对数字的原文, 按编号排好的稿件)。"""
    rows, extra, evs = [], [], []
    for k, group in groups:
        rows.append(f"【{TOPIC[k][1]}】")
        for e in group:
            evs.append(e)
            n = len(evs)
            head = f"[{n}] {from_iso(e['first']).astimezone(BJT):%m-%d}｜{e['outlets']} 家报道" + ("｜官方" if e.get("official") else "") + ("｜传闻" if e.get("rumor") else "")
            parts = [head, "标题：" + e["title"]]
            if e.get("summary"):
                parts.append("摘要：" + e["summary"])
            if e.get("points"):
                parts.append("要点：" + "；".join(e["points"]))
            if e.get("why"):
                parts.append("解读：" + e["why"])
            if e.get("gpu"):
                parts.append("对算力的影响：" + e["gpu"])
            if e.get("companies"):
                parts.append("公司：" + "、".join(tx.COMPANIES[c]["zh"] if c in tx.COMPANIES else c for c in e["companies"]))
            rows.append("\n".join(parts))
            extra += [s["t"] for s in e["sources"][:8]]
    text = "\n\n".join(rows)
    return text, text + "\n" + "\n".join(extra), evs


_FENCE = re.compile(r"```mermaid[ \t]*\n(.*?)\n```", re.S)
_LABEL = r'[^\[\]"():;\n]+'
_PT = re.compile(r"^[^:\[\]\"\n]+:\s*\[\s*(?:0(?:\.\d+)?|1(?:\.0+)?)\s*,\s*(?:0(?:\.\d+)?|1(?:\.0+)?)\s*\]$")
_NODE = rf"[A-Z](?:\[{_LABEL}\]|\({_LABEL}\)|\{{{_LABEL}\}})?"
_EDGE = re.compile(rf"^{_NODE}(?:\s*(?:-->|---|-\.->|==>)(?:\|{_LABEL}\|)?\s*{_NODE})*$")


def _chart_ok(code: str) -> bool:
    """只认四种图，逐行查语法；不合格的整张图去掉，免得读者看到一块报错。"""
    lines = [x.strip() for x in code.strip().splitlines() if x.strip() and not x.strip().startswith("%%")]
    if not lines:
        return False
    kind, rest = lines[0], lines[1:]
    if kind == "quadrantChart":
        ok = all(_PT.match(x) or re.match(r"^(?:title|x-axis|y-axis|quadrant-[1-4])\s+[^\[\]\"]+$", x) for x in rest)
        return ok and sum(bool(_PT.match(x)) for x in rest) >= 2
    if kind in ("flowchart LR", "flowchart TD", "flowchart TB", "graph LR", "graph TD"):
        return bool(rest) and all(_EDGE.match(x) for x in rest) and any("--" in x or "==" in x for x in rest)
    if kind == "xychart-beta":
        xs = [x for x in rest if x.startswith("x-axis")]
        series = [re.fullmatch(r"(?:bar|line)\s*\[([^\]]+)\]", x) for x in rest if re.match(r"(?:bar|line)\b", x)]
        m = re.fullmatch(r"x-axis\s*\[([^\]]+)\]", xs[0]) if len(xs) == 1 else None
        if not m or not series or not all(series):
            return False
        n = len(m.group(1).split(","))
        nums = [[v.strip() for v in s.group(1).split(",")] for s in series]
        others = [x for x in rest if not re.match(r"(?:x-axis|y-axis|title|bar|line)\b", x)]
        return n >= 2 and not others and all(len(v) == n and all(re.fullmatch(r"-?\d+(?:\.\d+)?", x) for x in v) for v in nums)
    if kind == "timeline":
        return all(re.match(r"^title\s+\S", x) or re.match(r"^[^:]+\s:\s.+$", x) or re.match(r"^:\s.+$", x) for x in rest) and len(rest) >= 2
    return False


_NUMV = r"-?\d+(?:\.\d+)?"


def _quote(code: str) -> str:
    """象限图、柱状图里的中文要加英文双引号 Mermaid 才认（2026 年 12 月用 mermaid 11.4.1 实测），这里统一补上。"""
    lines = code.split("\n")
    kind = lines[0].strip()
    if kind not in ("quadrantChart", "xychart-beta"):
        return code
    q = lambda v: '"' + v.strip() + '"'
    out = [lines[0]]
    vals = [float(v) for x in lines for m in [re.fullmatch(r"\s*(?:bar|line)\s*\[(.+)\]\s*", x)] if m for v in m[1].split(",")]
    top = math.ceil(max(vals + [0]) * 1.12) or 1             # 纵轴从 0 开始，免得截断的坐标轴夸大差别
    rng = f" {min(0, math.floor(min(vals + [0])))} --> {top}"
    for raw in lines[1:]:
        ind, x = re.match(r"(\s*)(.*)", raw).groups()
        x = x.replace('"', "").strip()
        if kind == "quadrantChart" and x.startswith("title "):
            pass                                              # 象限图的标题照原样，加引号反而会显示出来
        elif kind == "xychart-beta" and re.fullmatch(r"y-axis\s+[^-\d][^>]*", x) and "-->" not in x:
            x = f"y-axis {q(x[6:])}{rng}"
        elif m := re.fullmatch(r"(title|quadrant-[1-4])\s+(.+)", x):
            x = f"{m[1]} {q(m[2])}"
        elif m := re.fullmatch(r"([xy]-axis)\s*\[(.+)\]", x):
            x = f"{m[1]} [" + ", ".join(q(v) for v in m[2].split(",")) + "]"
        elif m := re.fullmatch(rf"([xy]-axis)\s+(.+?)\s+({_NUMV})\s*-->\s*({_NUMV})", x):
            x = f"{m[1]} {q(m[2])} {m[3]} --> {m[4]}"
        elif m := re.fullmatch(r"([xy]-axis)\s+(.+?)\s*-->\s*(.+)", x):
            x = f"{m[1]} {q(m[2])} --> {q(m[3])}"
        elif m := re.fullmatch(r"([xy]-axis)\s+(.+)", x):
            x = f"{m[1]} {q(m[2])}"
        elif kind == "quadrantChart" and (m := re.fullmatch(r"([^:]+?)\s*:\s*(\[.*\])", x)):
            x = f"{q(m[1])}: {m[2]}"
        out.append(ind + x)
    if kind == "xychart-beta" and not any(re.match(r"\s*y-axis", x) for x in out):
        k = next(i for i, x in enumerate(out) if re.match(r"\s*x-axis", x))
        out.insert(k + 1, "    y-axis" + rng)
    return "\n".join(out)


def _charts(body: str, source: str, days: set[int], year: int) -> tuple[str, list[str], int]:
    """把合格、数字有依据的图表换成占位符先存起来，其余代码块和落单的围栏去掉。返回 (正文, 图表, 去掉几张)。"""
    keep, dropped = [], 0

    def take(m):
        nonlocal dropped
        code = m.group(1).strip("\n")
        if code.lstrip().startswith(("quadrantChart", "xychart-beta")):
            code = code.replace('"', "")          # 模型自己加的引号先去掉，查完再统一补
        text = re.sub(r"\[\s*[01](?:\.\d+)?\s*,\s*[01](?:\.\d+)?\s*\]", "", code) if code.lstrip().startswith("quadrantChart") else code
        text = re.sub(r"(?m)^\s*(?:quadrantChart|xychart-beta|timeline|flowchart \w+|graph \w+|quadrant-[1-4])", "", text)
        if _chart_ok(code) and not num.unsupported(text, source, days, year):
            keep.append("```mermaid\n" + _quote(code) + "\n```")
            return f"\x00{len(keep) - 1}\x00"
        dropped += 1
        return ""
    body = _FENCE.sub(take, body)
    body = re.sub(r"```[^\n]*\n.*?\n```", "", body, flags=re.S)          # 其他代码块不要
    body = re.sub(r"(?m)^[ \t]*```mermaid[^\n]*\n(?:[^\n]*\S[^\n]*\n?)*", "", body)   # 没写完的图（只有开头没有结尾）连同图里的文字去掉
    body = re.sub(r"(?m)^\s*```.*$", "", body)                            # 其余落单的围栏去掉，里面的文字照常核对
    return body, keep, dropped


def _check(body: str, source: str, days: set[int], year: int) -> tuple[str, int]:
    """逐行核对数字：表格行和标题行整行去掉，段落和列表项只删掉那一句。"""
    out, dropped = [], 0
    for line in body.splitlines():
        bad = num.unsupported(re.sub(r"\[\d+\]|\x00\d+\x00", "", line), source, days, year)
        if not bad:
            out.append(line)
            continue
        dropped += 1
        if re.match(r"\s*(?:\||#)", line):
            continue
        lead = re.match(r"\s*(?:[-*]|\d+[.、)])\s+|\s*", line).group(0)
        rest = num.drop_sentences(line[len(lead):], bad)
        if rest.strip():
            out.append(lead + rest)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(), dropped


def _refs(evs: list[dict], used: list[int], base: str) -> str:
    lines = ["## 附录：参考来源", ""]
    for n in used:
        e = evs[n - 1]
        links = "、".join(f"[{s['n']}]({s['u']})" for s in e["sources"][:3])
        site = f"；[本站]({base}#{e['id']})" if base else ""
        lines.append(f"[{n}] {e['title']}（{from_iso(e['first']).astimezone(BJT):%Y-%m-%d}，{e['outlets']} 家报道）：{links}{site}")
        lines.append("")
    return "\n".join(lines).strip()


def make(state: dict, llm, t: dt.datetime) -> dict | None:
    """写一份报告，写进 site/data/reports/ 并更新 reports.json。没写成返回 None。"""
    groups = week(state, t)
    if sum(len(g) for _, g in groups) < MIN_EVENTS:
        log("GPU 周度研究报告：本周 GPU 稿件太少，这次不写")
        return None
    state["report_try"] = iso(t)
    focus = groups[0][0]
    name, scope = TOPIC[focus][1], TOPIC[focus][2]
    text, source, evs = _material(groups)
    first, last = min(e["first"] for e in evs), max(e["last"] for e in evs)
    a, z = from_iso(first).astimezone(BJT), from_iso(last).astimezone(BJT)
    span = f"{a.year} 年 {a.month} 月 {a.day} 日至" + (f" {z.month} 月 {z.day} 日" if z.year == a.year else f" {z.year} 年 {z.month} 月 {z.day} 日")
    date = t.astimezone(BJT)
    rid = f"{date:%Y%m%d}-week"
    prev = next((x for x in index() if x["id"] != rid), None)
    last = f"【上期核心判断】{md_date(prev['d'])}：{prev['t']}\n" + "\n".join("- " + p for p in prev.get("p", [])) + "\n\n" if prev else ""
    user = (f"当前时间（北京）：{t.astimezone(BJT):%Y-%m-%d %H:%M}\n时间范围：{span}\n本周焦点：{name}（{scope}）\n"
            f"话题顺序：{'、'.join(TOPIC[k][1] for k, _ in groups)}\n\n{last}【稿件】\n{text}")
    old = llm.cfg.get("timeout")
    llm.cfg["timeout"] = max(old or 0, 1500)            # 研究报告要想、要写十来分钟，单独放宽
    try:
        r = llm.ask(f"GPU 周度研究报告 {len(evs)} 条", SYSTEM, user, SCHEMA, llm.cfg["effort"].get("report", "medium"), 32000)
    finally:
        llm.cfg["timeout"] = old
    if not r or not r.get("body"):
        return None
    days = {d.day for e in evs for x in (e["first"], e["last"]) for d in (from_iso(x), from_iso(x).astimezone(BJT), from_iso(x) - dt.timedelta(days=1))}
    body, charts, bad_charts = _charts(r["body"], source, days, t.year)
    body, dropped = _check(body, source, days, t.year)
    clean = lambda s: num.drop_sentences(s, b) if (b := num.unsupported(re.sub(r"\[\d+\]", "", s), source, days, t.year)) else s
    nocite = lambda s: _tidy(re.sub(r"\s*\[\d+\]", "", s))       # 网站上的摘要不带引用编号
    summary = clean(nocite(r["summary"]))
    points = [x for p in r["points"] if (x := clean(nocite(p)))]
    valid = lambda m: m.group(0) if 1 <= int(m.group(1)) <= len(evs) else ""
    body = re.sub(r"\s*\[(\d+)\]", valid, body)                 # 编号超出范围的引用去掉（图表还在占位符里，不会误伤）
    used = sorted({int(n) for n in re.findall(r"\[(\d+)\]", body)})
    body = re.sub(r"\s*((?:\[\d+\])+)", r"<sup>\1</sup>", body)    # 引用编号改成上标
    body = re.sub(r"\x00(\d+)\x00", lambda m: charts[int(m.group(1))], body)
    base = (os.environ.get("CHIP_SITE_URL") or "").rstrip("/")
    title = nocite(r["title"]).rstrip("。")
    md = "\n\n".join([f"# GPU 周度研究报告_{date:%Y%m%d}", body, _refs(evs, used, base + "/" if base else ""),
                      f"本报告由 AI 根据 {span}的公开报道生成。"]) + "\n"
    _dir().mkdir(parents=True, exist_ok=True)
    (_dir() / f"{rid}.md").write_text(md, encoding="utf-8")
    words = len(re.sub(r"```mermaid.*?```", "", body, flags=re.S))
    entry = dict(id=rid, d=iso(t), c=focus, k=TOPIC[focus][3], n=name, t=title, s=summary, p=points[:5], f=f"reports/{rid}.md", dl=f"GPU周度研究报告_{date:%Y%m%d}.md",
                 e=len(evs), w=words, g=len(charts), tb=len(re.findall(r"(?m)^\|\s*-{3}", body)))
    idx = [entry] + [x for x in index() if x["id"] != rid]
    idx = idx[:KEEP]
    keep = {x["id"] + ".md" for x in idx}
    for p in _dir().glob("*.md"):
        if p.name not in keep:
            p.unlink()
    save(SITE / "data" / "reports.json", idx, lines=True)
    log(f"GPU 周度研究报告：本周焦点 {name}，{len(evs)} 条稿件，正文 {words} 字，{entry['tb']} 张表、{len(charts)} 张图，引用 {len(used)} 条"
        + (f"，删去 {dropped} 处无依据的数字" if dropped else "") + (f"，去掉 {bad_charts} 张不合格的图" if bad_charts else ""))
    return entry
