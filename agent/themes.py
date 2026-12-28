"""AI for Chips：找出讲“用 AI 来设计、验证、制造、封装和测试芯片”的事件，分到四个方向，网站上单独成栏。

为 AI 计算而造的芯片（GPU、加速器）不算，那是 GPU 专区的事。
每轮只看还没判断过的事件（没有 a4c 字段的），用标题和摘要开头交给模型判断，一次一批，花费很小；
不用模型时按关键词判断。结果存在事件的 a4c 字段：方向 id，或空字符串表示不是。
"""
from __future__ import annotations

import re

from .common import log
from .editor import _DATA_RULE, I, _arr, _obj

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
