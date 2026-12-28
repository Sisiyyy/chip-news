"""AI for Chips：找出讲“用 AI 来设计、验证、制造、封装和测试芯片”的事件，分到四个方向，网站上单独成栏。

为 AI 计算而造的芯片（GPU、加速器）不算，那是 GPU 专区的事。
每轮只看还没判断过的事件（没有 a4c 字段的），用标题和摘要开头交给模型判断，一次一批，花费很小；
不用模型时按关键词判断。结果存在事件的 a4c 字段：方向 id，或空字符串表示不是。
这一栏的事件保留 90 天（config/watch.json 的 a4c_keep_days），其他新闻只留 7 天。
刚开张时可以补回最近几个月的内容：python3 run.py --a4c-backfill 90，只需运行一次。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from urllib.parse import urlencode

from . import collect, editor, taxonomy as tx
from .common import log, parse_date, strip_html
from .editor import _DATA_RULE, I, _arr, _obj
from .net import allowed, http_get

# 方向 id：名称、网站上用的图标（赛道图标）、范围
AREAS = {
    "design": ("设计与验证", "eda", "AI 驱动的 EDA、用大模型写 RTL 和做验证、布局布线、模拟电路设计"),
    "fab": ("制造与良率", "foundry", "计算光刻与 OPC、掩膜、工艺控制、缺陷检测、良率分析"),
    "test": ("封装与测试", "packaging", "AI 辅助的封装设计、测试向量生成、失效分析"),
    "lab": ("研究与工具", "research", "论文、芯片领域的专用模型、数据集和智能体工具"),
}
SCHEMA = _obj({"hits": _arr(_obj({"n": I, "area": {"type": "string", "enum": list(AREAS)}}))})
SYSTEM = f"""你是芯片行业编辑。下面是新闻事件清单，每行是 编号|标题|摘要开头。找出讲“AI for Chips”的事件：用 AI（机器学习、大模型、智能体等）来设计、验证、制造、封装或测试芯片。
不算：为 AI 计算而造的芯片本身（GPU、AI 加速器、TPU）、数据中心和算力、AI 在其他行业的应用、芯片公司泛泛提到 AI 需求。
对每个命中的事件给出 area：
""" + "\n".join(f"- {k}：{v[0]}，{v[2]}" for k, v in AREAS.items()) + f"""
宁缺毋滥，拿不准的不算。没有命中就返回空数组。{_DATA_RULE}"""

CHUNK = 300
_AI = re.compile(r"\bAI\b|人工智能|机器学习|深度学习|大模型|大语言模型|\bLLMs?\b|智能体|agentic|machine learning|deep learning|neural|reinforcement learning|强化学习|生成式", re.I)
_WORK = re.compile(r"\bEDA\b|设计自动化|design automation|\bRTL\b|Verilog|布局布线|placement|routing|验证|verification|逻辑综合|synthesis|计算光刻|computational lithography|\bOPC\b|"
                   r"掩膜|光罩|photomask|良率|yield|缺陷检测|defect|工艺控制|process control|芯片设计|chip design|模拟电路设计|analog design|测试向量|失效分析", re.I)
_NAMES = re.compile(r"DSO\.ai|VSO\.ai|Synopsys\.ai|Cerebrus|Verisium|cuLitho|AlphaChip|ChipNeMo|Solido", re.I)
# 预筛：连 AI 都没提到的事件不可能属于这一类，直接判否，不交给模型（2026 年 12 月在 1020 个事件上核对过，不漏）
_MAYBE = re.compile(r"AI|(?i:人工智能|机器学习|深度学习|大模型|LLM|智能体|agent|machine learning|deep learning|neural|reinforcement|强化学习|生成式|GPT|智能|自动化|automat|算法|algorithm)|"
                    + _NAMES.pattern)
_FAB = re.compile(r"光刻|lithograph|\bOPC\b|掩膜|光罩|mask|良率|yield|缺陷|defect|检测|inspection|工艺|process control|晶圆厂|\bfab\b|cuLitho", re.I)
_TEST = re.compile(r"封装|packag|测试|test|失效", re.I)
_LAB = re.compile(r"论文|paper|arXiv|研究团队|研究人员|数据集|dataset|benchmark|开源模型", re.I)


def rule(title: str, summary: str = "") -> str:
    """不用模型时的判断：既提到 AI，又提到芯片设计或制造环节（或直接点名相关产品）。"""
    text = f"{title} {summary[:200]}"
    if not (_NAMES.search(text) or (_AI.search(text) and _WORK.search(text))):
        return ""
    return "fab" if _FAB.search(text) else "test" if _TEST.search(title) else "lab" if _LAB.search(text) else "design"


def tag(state: dict, llm) -> int:
    """给还没判断过的事件打标签，返回命中几条。模型这次没答上的留到下一轮。"""
    todo = [e for e in state["events"].values() if "a4c" not in e and e.get("title")]
    for e in todo:
        if not _MAYBE.search(f"{e['title']} {(e.get('summary') or '')[:300]}"):
            e["a4c"] = ""
    todo = [e for e in todo if "a4c" not in e]
    if not todo:
        return 0
    hits = 0
    if not llm.on:
        for e in todo:
            e["a4c"] = rule(e["title"], e.get("summary", ""))
            hits += bool(e["a4c"])
        return hits
    for i in range(0, len(todo), CHUNK):
        part = todo[i: i + CHUNK]
        user = "\n".join(f"{n}|{e['title']}|{(e.get('summary') or '')[:60]}" for n, e in enumerate(part, 1))
        r = llm.ask(f"AI for Chips 筛选 {len(part)} 条", SYSTEM, user, SCHEMA, "low", 8000)
        if r is None:
            continue
        found = {h["n"]: h["area"] for h in r["hits"] if 1 <= h["n"] <= len(part) and h["area"] in AREAS}
        for n, e in enumerate(part, 1):
            e["a4c"] = found.get(n, "")
        hits += len(found)
    if hits:
        log(f"AI for Chips：{len(todo)} 条中有 {hits} 条")
    return hits


# ---------------------------------------------------------------- 补回历史

# 这些站点的 WordPress 接口能按日期列出文章（各站的 robots.txt 都允许）。信源 id：(站点, 检索词)；
# 没有检索词的站本身只写芯片和电子，全部列出；综合性的站只取检索到的文章。
WP = {
    "semieng": ("https://semiengineering.com", ()),
    "semiwiki": ("https://semiwiki.com", ()),
    "eetimes": ("https://www.eetimes.com", ()),
    "edn": ("https://www.edn.com", ()),
    "3dincites": ("https://www.3dincites.com", ()),
    "semidigest": ("https://www.semiconductor-digest.com", ()),
    "siemens-calibre": ("https://blogs.sw.siemens.com/calibre", ()),
    "siemens-verif": ("https://blogs.sw.siemens.com/verificationhorizons", ()),
    "nvidia-blog": ("https://blogs.nvidia.com", ("semiconductor", "chip design", "lithography")),
    "qbitai": ("https://www.qbitai.com", ("芯片设计", "EDA", "光刻")),
}
PAPERS = "arxiv-a4c"          # arXiv 接口按提交时间倒序，一次取 300 篇
PAUSE = 1                     # 同一个站翻页之间停一秒


def _wp(base: str, terms: tuple, since: dt.datetime) -> list[dict]:
    out, seen = [], set()
    for q in terms or ("",):
        for page in range(1, 11):
            u = base + "/wp-json/wp/v2/posts?" + urlencode({"after": since.strftime("%Y-%m-%dT%H:%M:%S"), "per_page": 100, "page": page,
                                                              "_fields": "date_gmt,link,title,excerpt", **({"search": q} if q else {})})
            if not allowed(u):
                raise PermissionError("robots.txt 不允许")
            _, hd, raw = http_get(u, {"Accept": "application/json"}, 30)
            for r in json.loads(raw):
                if r.get("link") and r["link"] not in seen:
                    seen.add(r["link"])
                    out.append(dict(title=strip_html(r["title"]["rendered"])[:300], url=r["link"], excerpt=strip_html(r["excerpt"]["rendered"], 1500),
                                    date=parse_date(r.get("date_gmt", "") + "Z")))
            if page >= int({k.lower(): v for k, v in hd.items()}.get("x-wp-totalpages") or 1):
                break
            time.sleep(PAUSE)
        time.sleep(PAUSE)
    return out


def _pick(arts: list[dict], llm) -> dict[str, str]:
    """补回的文章先逐篇判断，只把属于这一栏的交给后面归并、写稿，不为马上就会过期的其他旧闻付费。"""
    if not llm.on:
        return {a["id"]: rule(a["title"], a["excerpt"]) for a in arts}
    out = {}
    for i in range(0, len(arts), CHUNK):
        part = arts[i: i + CHUNK]
        user = "\n".join(f"{n}|{a['title']}|{a['excerpt'][:150]}" for n, a in enumerate(part, 1))
        r = llm.ask(f"AI for Chips 补回筛选 {len(part)} 条", SYSTEM, user, SCHEMA, "low", 8000)
        for h in (r or {}).get("hits", []):
            if 1 <= h["n"] <= len(part) and h["area"] in AREAS:
                out[part[h["n"] - 1]["id"]] = h["area"]
    return out


def backfill(state: dict, llm, t: dt.datetime, days: int, sources: list[dict]) -> int:
    """补回最近 days 天这一栏的内容，返回这一栏新增几条。各站失败互不影响，失败的写进日志。"""
    since, by_id = t - dt.timedelta(days=days), {s["id"]: s for s in sources}
    got = []
    for sid, (base, terms) in WP.items():
        if sid not in by_id:
            continue
        try:
            items = _wp(base, terms, since)
        except Exception as e:
            log(f"  补回 {by_id[sid]['name']}：失败（{type(e).__name__}）")
            continue
        log(f"  补回 {by_id[sid]['name']}：{len(items)} 篇")
        got += [(by_id[sid], it) for it in items]
    if PAPERS in by_id:
        u = re.sub(r"max_results=\d+", "max_results=300", by_id[PAPERS]["url"])
        try:
            items = collect.parse_feed(http_get(u, timeout=90)[2], u)
            log(f"  补回 {by_id[PAPERS]['name']}：{len(items)} 篇")
            got += [(by_id[PAPERS], it) for it in items]
        except Exception as e:
            log(f"  补回 {by_id[PAPERS]['name']}：失败（{type(e).__name__}）")
    known = state["articles"]
    titles, cand = {a["key"] for a in known.values() if "key" in a}, {}
    for src, it in got:
        d = it["date"]
        if not d or d < since or d > t + dt.timedelta(minutes=5):
            continue
        if tx.relevance(it["title"], it["excerpt"], src["core"], src.get("wide", False)) < 3 or not _MAYBE.search(f"{it['title']} {it['excerpt'][:300]}"):
            continue
        a = collect.article(src, it, d)
        if a["id"] in known or a["id"] in cand or a["key"] in titles:
            continue
        titles.add(a["key"])
        cand[a["id"]] = a
    arts = sorted(cand.values(), key=lambda a: a["time"])
    hits = _pick(arts, llm)
    keep = [a for a in arts if hits.get(a["id"])]
    log(f"AI for Chips 补回：取到 {len(got)} 篇，{len(arts)} 篇是没收过、提到 AI 的芯片文章，其中 {len(keep)} 篇属于这一栏")
    if not keep:
        return 0
    for a in keep:
        known[a["id"]] = a
    before = {k for k, e in state["events"].items() if e.get("a4c")}
    editor.write(state, llm, editor.triage(state, llm, t, hours=days * 24 + 24))
    tag(state, llm)
    return len({k for k, e in state["events"].items() if e.get("a4c")} - before)
