"""数字核对：中文稿里的每个数字都必须能在原始材料里找到，否则视为没有依据。

支持各语言的数量级写法互换，例如 $22.6 billion = 226 亿、3645億円 = 3645 亿、1조달러 = 1 万亿。
"""
from __future__ import annotations

import re

from .common import norm

_MAG = {
    "万亿": 1e12, "兆": 1e12, "千亿": 1e11, "百亿": 1e10, "十亿": 1e9, "亿": 1e8, "億": 1e8, "千万": 1e7, "百万": 1e6, "十万": 1e5, "万": 1e4,
    "조": 1e12, "억": 1e8, "만": 1e4,
    "trillion": 1e12, "trn": 1e12, "tn": 1e12, "t": 1e12, "billion": 1e9, "bln": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mln": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3,
    "billionen": 1e12, "milliarden": 1e9, "milliarde": 1e9, "mrd": 1e9, "millionen": 1e6, "mio": 1e6,
    "billones": 1e12, "miles de millones": 1e9, "mil millones": 1e9, "millones": 1e6, "millón": 1e6, "mil": 1e3,
    "trilhões": 1e12, "trilhão": 1e12, "bilhões": 1e9, "bilhão": 1e9, "milhões": 1e6, "milhão": 1e6,
    "milliards": 1e9, "milliard": 1e9, "millions": 1e6, "mille": 1e3, "miliardi": 1e9, "milioni": 1e6, "miljard": 1e9, "miljoen": 1e6, "miljarder": 1e9, "miljoner": 1e6,
    "трлн": 1e12, "триллион": 1e12, "млрд": 1e9, "миллиард": 1e9, "млн": 1e6, "миллион": 1e6, "тыс": 1e3, "тысяч": 1e3,
    "bln.": 1e9, "mld": 1e9, "miliard": 1e9, "milion": 1e6, "tys": 1e3, "trilyon": 1e12, "milyar": 1e9, "milyon": 1e6, "bin": 1e3,
}
_CJK_MAG = "|".join(sorted((k for k in _MAG if ord(k[0]) > 0x2E7F), key=len, reverse=True))
_LAT_MAG = "|".join(re.escape(k) for k in sorted((k for k in _MAG if ord(k[0]) <= 0x2E7F), key=len, reverse=True))
_NUM = re.compile(rf"(\d[\d,. ]*\d|\d)\s*[-‑]?(?:({_CJK_MAG})|({_LAT_MAG})(?:es|en|a|y|ов|а|ów|y|i)?(?![a-zа-яß]))?")
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "dozen": 12, "twelve": 12, "twenty": 20,
          "hundred": 100, "half": 50, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_WORD_MAG = re.compile(r"\b(a|one|two|three|four|five|six|seven|eight|nine|ten)[ -](trillion|billion|million|thousand)\b")


def _readings(s: str) -> set[float]:
    """“1.199”可能是 1.199 也可能是 1199；“1,5”可能是 1.5。两种读法都接受。"""
    s = s.replace(" ", "")
    out = set()
    for t in {s.replace(",", ""), s.replace(".", "").replace(",", "."), s.replace(",", "").replace(".", "") if re.search(r"[.,]\d{3}$", s) else s.replace(",", "")}:
        try:
            out.add(float(t))
        except ValueError:
            pass
    return out


def values(source: str) -> set[float]:
    t = norm(source)
    out: set[float] = set()
    prev_end, prev_vals, prev_mag = -9, set(), 0.0
    for m in _NUM.finditer(t):
        raw = _readings(m.group(1))
        for piece in re.split(r"[ ,]+", m.group(1)):        # “12, 2027”这类连写拆开也算
            raw |= _readings(piece) if piece else set()
        out |= raw
        u = m.group(2) or m.group(3)
        if u:
            mag = _MAG[u]
            vals = {r * mag for r in raw}
            if m.start() - prev_end <= 1 and prev_mag > mag:   # “1조 2000억”“3亿5000万”相加
                vals |= {a + b for a in prev_vals for b in vals}
            out |= vals
            prev_end, prev_vals, prev_mag = m.end(), vals, mag
    for w, v in _WORDS.items():
        if (re.search(rf"\b{w}\b", t) if w.isascii() else w in t):
            out.add(float(v))
    for a, b in _WORD_MAG.findall(t):
        out.add((1 if a == "a" else _WORDS[a]) * _MAG[b])
    return out


_ZH_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(万亿|千亿|百亿|千万|百万|亿|万)?\s*(%|％|个?百分点|纳米|nm|倍|年|月|日|号|家|个|项|款|条|次|人|gb|tb|w\b|mhz|ghz)?", re.I)
_CODE = re.compile(r"[A-Za-z][A-Za-z+-]*[ -]?\d+[\dA-Za-z+]*|\d+[A-Za-z]{1,4}\d*")
_APPROX = re.compile(r"(约|近|超|逾|超过|将近|大约|接近|多达|至少|高达|突破)\s*(?:[^\d\s]{0,3})$")


def unsupported(text: str, source: str, days: set[int] = frozenset(), year: int = 0) -> list[str]:
    """返回 text 里在 source 中找不到依据的数字（原样字符串）。days 是相关报道的日期，用来放行“12 月 20 日”。"""
    if not text:
        return []
    vals = values(source)
    flat = re.sub(r"[\s-]+", "", norm(source))
    bad = []
    codes = []
    for m in _CODE.finditer(text):                            # 产品型号：RTX 5090、HBM4E、B300
        c = re.sub(r"[\s-]+", "", norm(m.group(0)))
        codes.append(m.span())
        if c in flat or re.fullmatch(r"q[1-4]|h[12]|\d+(?:nm|gb|tb|mhz|ghz|gw|mw|kw|w|v|k|g|t|m|b|x|d|p|mm|cm|ms|gbps|tbps)", c):
            if c in flat or re.match(r"[qh]", c):
                continue
            n = float(re.match(r"\d+", c).group(0))
            if n in vals:
                continue
        plain = re.fullmatch(r"([a-z+]+)(\d+)", c)                # “MI450”可以由“MI 系列…450”佐证；带后缀的（HBM4E）必须原样出现
        if not (plain and float(plain.group(2)) in vals and plain.group(1) in flat):
            bad.append(m.group(0).strip())
    for m in _ZH_NUM.finditer(text):
        if any(a <= m.start(1) < b for a, b in codes):
            continue
        n = float(m.group(1).replace(",", ""))
        mag, unit = m.group(2), (m.group(3) or "").lower()
        if mag:
            v = n * _MAG[mag]
            tol = 0.035 if _APPROX.search(text[: m.start()]) or text[m.end():m.end() + 1] in ("多", "余") else 0.006
            if not any(abs(v - s) <= tol * abs(v) for s in vals if s):
                bad.append(m.group(0).strip())
            continue
        if n in vals:
            continue
        if unit == "月" and n <= 12:
            continue
        if unit in ("日", "号") and n in days:
            continue
        if unit == "年" and year and abs(n - year) <= 1:
            continue
        if n <= 10 and n == int(n) and unit not in ("%", "％", "纳米", "nm", "gb", "tb"):
            continue
        if not unit.startswith("年") and any(abs(n - s) <= 0.006 * n for s in vals if s) and n >= 100:
            continue
        bad.append(m.group(0).strip())
    return list(dict.fromkeys(bad))


def drop_sentences(text: str, bad: list[str]) -> str:
    """删掉含有无依据数字的句子，保留其余句子。"""
    parts = re.findall(r"[^。！？；]+[。！？；]?", text)
    keep = [p for p in parts if not any(b in p for b in bad)]
    out = "".join(keep).strip()
    return out[:-1] + "。" if out.endswith("；") else out
