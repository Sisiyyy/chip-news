"""第 1 步 采集：并发抓取全部信源，解析、筛出芯片新闻，并如实记录每个信源的成败。

- 同一站点的多个 feed 串行抓取，避免对单站造成压力；支持 ETag / Last-Modified 增量。
- 抓取失败记为“覆盖缺口”，不会当成“没有新闻”。
- 没有 RSS 的媒体读列表页（pages.py），X 走官方接口（xposts.py），公众号读用户电脑导出的文件（wechat.py）。
- 没有日期的条目标记 time_known=False，用首次看到的时间排序，页面上会注明。
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import re
import time
import urllib.error
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit

from . import pages, taxonomy as tx, wechat, xposts
from .common import UTC, canonical, digest, iso, log, norm, now, outlet, parse_date, strip_html
from .net import _ROBOTS, http_get

MAX_ITEMS = 160          # 每个 feed 最多看最新的多少条
EXCERPT = 1500


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _root(raw: bytes) -> ET.Element:
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        m = re.search(rb'encoding=["\']([\w-]+)', raw[:200])
        s = raw.decode(m.group(1).decode() if m else "utf-8", "replace")
        s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
        s = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", s)
        s = re.sub(r"^\s*<\?xml[^>]*\?>", "", s.lstrip("\ufeff"), count=1).strip()
        return ET.fromstring(s)


def parse_feed(raw: bytes, base: str, tz: str | None = None) -> list[dict]:
    items = []
    for el in _root(raw).iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        title = link = guid = ""
        bodies, dates = [], {}
        for ch in el:
            t, txt = _local(ch.tag), "".join(ch.itertext())
            if t == "title" and not title:
                title = strip_html(txt)
            elif t == "link":
                href = ch.get("href")
                if href and (ch.get("rel") in (None, "alternate") or not link):
                    link = href
                elif txt.strip():
                    link = txt.strip()
            elif t in ("guid", "id"):
                guid = txt.strip()
            elif t in ("description", "summary", "content", "encoded"):
                bodies.append(txt)
            elif t.startswith("pubdate") or t in ("published", "date", "updated", "issued"):
                dates.setdefault("updated" if t == "updated" else "pub", txt)
        link = link or (guid if guid.startswith("http") else "")
        if not title or not link:
            continue
        link = urljoin(base, link)
        if urlsplit(link).scheme not in ("http", "https"):
            continue
        texts = sorted((strip_html(b, EXCERPT) for b in bodies), key=len, reverse=True)
        items.append(dict(title=title[:300], url=link, excerpt=texts[0] if texts else "",
                          date=parse_date(dates.get("pub") or dates.get("updated") or "", tz)))
    return items


def _hackernews(since: dt.datetime) -> list[dict]:
    """Hacker News 官方检索接口：开发者社区里热议的 GPU / 芯片话题。"""
    out, seen = [], set()
    for q in ("nvidia", "gpu", "tsmc", "semiconductor", "chip"):
        u = (f"https://hn.algolia.com/api/v1/search_by_date?query={q}&tags=story&hitsPerPage=60"
             f"&numericFilters=points%3E40,created_at_i%3E{int(since.timestamp())}")
        for h in json.loads(http_get(u)[2])["hits"]:
            if h["objectID"] in seen or not h.get("title"):
                continue
            seen.add(h["objectID"])
            hn = f"https://news.ycombinator.com/item?id={h['objectID']}"
            out.append(dict(title=h["title"], url=h.get("url") or hn, date=dt.datetime.fromtimestamp(h["created_at_i"], UTC),
                            excerpt=f"Hacker News: {h.get('points', 0)} points, {h.get('num_comments', 0)} comments. " + strip_html(h.get("story_text") or "", 500)))
    return out


def fetch_source(src: dict, cache: dict, since: dt.datetime, meter: xposts.Meter | None = None) -> dict:
    t0 = time.time()
    res = dict(id=src["id"], ok=False, status="", items=[], total=0, http={})
    for attempt in ((1,) if src.get("timeout") else (1, 2)):
        try:
            if "wx" in src:
                res.update(wechat.fetch(src))
                break
            if src["id"] == "hackernews":
                items = _hackernews(since)
            elif src.get("x") or src.get("page"):
                items, res["http"], total = xposts.fetch(src, cache, since, meter) if src.get("x") else pages.fetch(src, cache, since)
                res.update(ok=True, status="ok", items=items, total=total)
                break
            else:
                cond = {}
                if cache.get("etag"):
                    cond["If-None-Match"] = cache["etag"]
                if cache.get("modified"):
                    cond["If-Modified-Since"] = cache["modified"]
                try:
                    _, hd, raw = http_get(src["url"], cond, src.get("timeout") or (12 if attempt == 1 else 18))
                except urllib.error.HTTPError as e:
                    e.close()
                    if e.code == 304:
                        res.update(ok=True, status="304 未更新", http=cache)
                        break
                    raise
                low = {k.lower(): v for k, v in hd.items()}
                items = parse_feed(raw, src["url"], src.get("tz"))
                res["http"] = {k: v for k, v in (("etag", low.get("etag")), ("modified", low.get("last-modified"))) if v}
            res.update(ok=True, status="ok", items=items[:MAX_ITEMS] if len(items) <= MAX_ITEMS else
                       sorted(items, key=lambda i: i["date"] or since, reverse=True)[:MAX_ITEMS], total=len(items))
            break
        except urllib.error.HTTPError as e:
            res["status"] = f"HTTP {e.code}"
            if e.code < 500:
                break
        except ET.ParseError:
            res["status"] = "返回内容不是 RSS"
            break
        except pages.PageError as e:
            res["status"] = str(e)
            break
        except Exception as e:  # 单个信源的任何异常都不能拖垮整轮采集
            res["status"] = "超时" if "timed out" in str(e).lower() else f"{type(e).__name__}"
        if attempt == 1:
            time.sleep(1.5)
    res["sec"] = round(time.time() - t0, 1)
    return res


def article(src: dict, it: dict, d: dt.datetime, known_time: bool = True) -> dict:
    """把信源里的一个条目变成文章记录。key 用来认出不同网址的同一篇文章，会存盘，X 的帖子不能带原文。"""
    aid = digest(canonical(it["url"]))
    home = src.get("outlet") or outlet(it["url"])
    key = home + "|" + (aid if src.get("x") else re.sub(r"\W+", "", norm(it["title"]))[:80])
    text = it["title"] + " \n " + it["excerpt"][:600]
    return dict(id=aid, key=key, title=it["title"], url=it["url"], excerpt=it["excerpt"], time=iso(d), time_known=known_time,
                src=src["id"], name=src["name"], lang=it.get("lang") or src["lang"], region=src["region"], kind=src["kind"], weight=src["weight"],
                outlet=home, co=tx.companies(text), **({"x": 1, "label": it["label"]} if src.get("x") else {}))


def collect(sources: list[dict], state: dict, since: dt.datetime, workers: int = 40) -> tuple[list[dict], list[dict]]:
    """返回 (新文章, 信源健康报告)。state['articles'] 里已有的网址会跳过。"""
    http_cache = state.setdefault("http", {})
    known = state.setdefault("articles", {})
    t_now = now()
    _ROBOTS.clear()          # 循环运行时，每轮重新看一次各站的规则
    meter = xposts.Meter(state) if any(s.get("x") for s in sources) else None
    hosts: dict[str, list[dict]] = {}
    for s in sources:
        hosts.setdefault(outlet(s["url"]), []).append(s)

    def run_host(group):
        out = []
        for i, s in enumerate(group):
            if i:
                time.sleep(0 if "wx" in s else 0.1 if s.get("x") else 0.6)
            out.append((s, fetch_source(s, http_cache.get(s["id"], {}), since, meter)))
        return out

    fresh, health, titles = {}, [], {a["key"] for a in known.values() if "key" in a}
    with cf.ThreadPoolExecutor(workers) as ex:
        groups = list(ex.map(run_host, sorted(hosts.values(), key=len, reverse=True)))
    for src, r in (x for g in groups for x in g):
        kept = in_window = 0
        for it in r["items"]:
            d, known_time = it["date"], True
            if d is None:
                d, known_time = t_now, False
            elif d > t_now + dt.timedelta(minutes=5):
                # 预告或时钟误差：不冒充“刚刚发布”，按抓取时间记，并标记时间不确定
                if d > t_now + dt.timedelta(hours=26):
                    continue
                d, known_time = t_now, False
            if d < since:
                continue
            in_window += 1
            if src.get("skip") and re.search(src["skip"], it["title"]):
                continue
            if tx.relevance(it["title"], it["excerpt"], src["core"], src.get("wide", False)) < 3:
                continue
            a = article(src, it, d, known_time)
            kept += 1
            if a["id"] in known or a["id"] in fresh or a["key"] in titles:
                continue
            titles.add(a["key"])
            fresh[a["id"]] = a
        if r["ok"] and r["http"]:
            http_cache[src["id"]] = r["http"]
        health.append(dict(id=src["id"], ok=r["ok"], status=r["status"], total=r["total"], window=in_window, kept=kept, sec=r["sec"]))
    ok = sum(h["ok"] for h in health)
    log(f"采集：{ok}/{len(health)} 个信源成功，新增 {len(fresh)} 篇芯片报道")
    if meter:
        log(f"X：今日已读 {meter.rec['n']}/{meter.limit} 条，约 ${meter.rec['n'] * xposts.USD_PER_POST:.2f}")
    return sorted(fresh.values(), key=lambda a: a["time"]), health
