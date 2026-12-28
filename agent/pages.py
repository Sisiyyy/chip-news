"""读网页：没有 RSS 的媒体从列表页找新文章，重要事件取正文片段。先看 robots.txt，不允许就不读。

信源配置里有 page 字段的走这里：url 是列表页或站点地图，page 是文章网址的正则，tz 是网站所用的时区。
链接里混着用户名、时间等文字时（如微博），title 给一个正则，从链接里取出标题。
文章页只写日期、不写钟点的网站，day 设为 true，按当天中午记；别的网站读不出钟点就不收，免得把旧文当新闻。
每个网站每轮只打开没看过的文章，最多 OPEN_PER_RUN 篇，一篇一篇来。
"""
from __future__ import annotations

import datetime as dt
import html
import re
import time
from urllib.parse import urljoin

from . import taxonomy as tx
from .common import UTC, canonical, digest, now, parse_date, strip_html
from .net import allowed, get_html

OPEN_PER_RUN = 12
_A = re.compile(r'(?is)<a\b([^>]*?)\bhref\s*=\s*["\']([^"\'#]+)["\']([^>]*)>(.*?)</a>')
_TAIL = re.compile(r"\s*(?:(?:20\d\d[-/.])?\d{1,2}[-/.]\d{1,2}(?:\s+\d{1,2}:\d\d(?::\d\d)?)?|\d+\s*(?:分钟|小时|天)前)\s*$")
_LEAD = re.compile(r"^\s*(?:20\d\d[-/.])?\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d\d(?::\d\d)?\s+")
_STAMP = re.compile(r'(?i)(?:published_time|datePublished|publish_?(?:date|time)|pubdate)\\?["\'][^<>{}]{0,60}?["\']\s*(20\d\d-\d\d-\d\d[T ][\d:.]{4,12}(?:Z|[+-]\d\d:?\d\d)?)')
_FULL = re.compile(r"(20\d\d)\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?\s*(\d{1,2}):(\d\d)")
_DAY = re.compile(r"(20\d\d)\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")
_SHORT = re.compile(r"(?<![\d./-])(\d{1,2})[-/月](\d{1,2})日?\s+(\d{1,2}):(\d\d)(?!\d)")
_CODE = re.compile(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>")


class PageError(Exception):
    """可以直接显示给读者看的失败原因。"""


def _when(text: str, tz: str, t: dt.datetime) -> dt.datetime | None:
    """文字里第一个带钟点的日期；没写年份的按最近的过去算。"""
    if m := _FULL.search(text):
        return parse_date("%s-%02d-%02dT%02d:%s" % (m[1], int(m[2]), int(m[3]), int(m[4]), m[5]), tz)
    if m := _SHORT.search(text):
        for y in (t.year, t.year - 1):
            d = parse_date("%d-%02d-%02dT%02d:%s" % (y, int(m[1]), int(m[2]), int(m[3]), m[4]), tz)
            if d and d <= t + dt.timedelta(days=1):
                return d
    return None


def links(page: str, base: str, pattern: str, tz: str, t: dt.datetime, title_re: str = "") -> list[tuple[str, str, dt.datetime | None]]:
    """从列表页或站点地图取 (网址, 标题, 时间)，保持页面上的顺序；站点地图按更新时间从新到旧。"""
    if "<loc>" in page:
        rows = [(html.unescape(u), "", parse_date(m) if m else None)
                for u, m in re.findall(r"(?s)<loc>\s*([^<\s]+)\s*</loc>(?:\s*<lastmod>\s*([^<\s]+)\s*</lastmod>)?", page) if re.search(pattern, u)]
        return sorted(rows, key=lambda r: r[2] or dt.datetime(2000, 1, 1, tzinfo=UTC), reverse=True)
    out: dict[str, tuple[str, dt.datetime | None]] = {}
    for m in _A.finditer(_CODE.sub(" ", page)):
        url = urljoin(base, html.unescape(m[2].strip()))
        if not re.search(pattern, url):
            continue
        head = (re.search(title_re, m[4]) if title_re else None) or re.search(r"(?is)<h[1-6]\b[^>]*>(.*?)</h[1-6]>", m[4])
        attr = re.search(r'(?i)\btitle\s*=\s*["\']([^"\']{8,})["\']', m[1] + m[3])
        text = strip_html(head[1]) if head else html.unescape(attr[1]).strip() if attr else strip_html(m[4])
        name, d = out.get(url, ("", None))
        d = d or _when(strip_html(m[4]), tz, t)
        if len(name) < 8:                        # 同一篇文章常有图片、标题、摘要几个链接，取第一段像标题的文字
            short = _TAIL.sub("", _LEAD.sub("", text))[:200]
            name = short if len(short) >= 8 else ""
        out[url] = (name, d)
    return [(u, *v) for u, v in out.items()]


def published(page: str, tz: str, t: dt.datetime, day: bool = False) -> dt.datetime | None:
    """文章页上的发布时间：先看结构化标记，再看正文里第一个带钟点的日期；day=True 时再接受只有日期的写法。"""
    d = None
    if m := _STAMP.search(page):
        d = parse_date(m[1], None if re.search(r"(?:Z|[+-]\d\d:?\d\d)$", m[1]) else tz)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _CODE.sub(" ", page)))
    if d is None:
        d = _when(text, tz, t)
    if d is None and day and (m := _DAY.search(text)):
        d = parse_date("%s-%02d-%02dT12:00" % (m[1], int(m[2]), int(m[3])), tz)
    return d if d and d <= t + dt.timedelta(minutes=10) else None


def _title(page: str) -> str:
    m = re.search(r'(?i)<meta[^>]+property=["\']og:title["\'][^>]*content=["\']([^"\']{6,})', page) or re.search(r"(?is)<h1\b[^>]*>(.*?)</h1>", page) or re.search(r"(?is)<title>(.*?)</title>", page)
    return re.sub(r"\s*[-_|｜–—]\s*[^-_|｜–—]{2,16}$", "", strip_html(m[1])) if m else ""


_NOISE = re.compile(r"cookie|subscribe|newsletter|javascript|all rights reserved|订阅|版权所有|扫一扫", re.I)
_CJK = re.compile(r"[\u3040-\u9fff\uac00-\ud7af]")


def paragraphs(page: str, limit: int) -> str:
    """正文段落。先找 <p>；有的网站把正文直接放在 <div> 里，那就按块切开，只留成句的长段。"""
    page = re.sub(r"(?is)<(script|style|noscript|nav|header|footer|aside|form|figure|svg)\b[^>]*>.*?</\1>", " ", page)
    area = re.search(r"(?is)<article[^>]*>(.*?)</article>", page) or re.search(r"(?is)<main[^>]*>(.*?)</main>", page)
    body = area.group(1) if area and len(area.group(1)) > 1500 else page

    def pick(blocks, cjk: int, latin: int) -> str:
        out, size = [], 0
        for b in blocks:
            t = strip_html(b)
            if len(t) < (cjk if _CJK.search(t) else latin) or _NOISE.search(t):
                continue
            out.append(t)
            size += len(t)
            if size > limit:
                break
        return "\n".join(out)[:limit]

    text = pick(re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", body), 18, 45)
    if len(text) < 150:
        blocks = [b for b in re.split(r"(?i)</?(?:div|section|p|li|ul|ol|table|tr|td|h[1-6]|article|br)\b[^>]*>", body) if re.search(r"[。，]|[.,] ", b)]
        text = max(text, pick(blocks, 40, 90), key=len)
    return text


def article_text(url: str, limit: int = 3500) -> str:
    """取正文段落，仅用于写摘要，不在网站上展示原文。失败返回空串。"""
    try:
        return paragraphs(get_html(url), limit) if allowed(url) else ""
    except Exception:
        return ""


def fetch(src: dict, cache: dict, since: dt.datetime) -> tuple[list[dict], dict, int]:
    """返回 (新文章, 要记住的状态, 列表页上的文章数)。cache['seen'] 记录打开过的文章。"""
    t0, t, tz, core = time.time(), now(), src.get("tz") or "+08:00", src["core"]
    if not allowed(src["url"]):
        raise PageError("robots.txt 不允许或读不到")
    found = links(get_html(src["url"], src.get("timeout") or 15), src["url"], src["page"], tz, t, src.get("title", ""))
    if not found:
        raise PageError("列表页结构有变")
    seen = list(cache.get("seen") or [])
    known, items, opened, timed = set(seen), [], 0, 0
    for url, title, d in found:
        k = digest(canonical(url), 10)
        if k in known or (d and d < since):
            continue
        if title and tx.relevance(title, "", core, src.get("wide", False)) < (0 if core else 2):
            continue                             # 综合网站先按标题筛；只写芯片的网站不筛，看了正文再说
        if opened >= OPEN_PER_RUN or time.time() - t0 > 45:
            break                                # 没轮到的下一轮再看
        opened += 1
        time.sleep(0.3)
        try:
            page = get_html(url) if allowed(url) else ""
        except Exception:
            continue                             # 没读到，下一轮再试
        seen.append(k)
        when = published(page, tz, t, src.get("day", False)) or d
        if when is None:                         # 读不出时间就不收，免得把旧文当新闻
            continue
        timed += 1
        if when < since:
            continue
        name = title if len(title) >= 8 and not re.search(r"(?:…|\.{3})$", title) else _title(page) or title
        if name:
            items.append(dict(title=name, url=url, excerpt=paragraphs(page, 700), date=when))
    if opened >= 3 and not timed:
        raise PageError("文章页打不开或读不到时间")
    return items, {"seen": seen[-600:]}, len(found)
