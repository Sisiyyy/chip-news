"""X（推特）官方接口，按读取条数付费。设置了环境变量 X_BEARER_TOKEN 才启用，账号名单在 config/x.json。

X 的开发者规则不允许公开存放帖子原文，原文也不能改动后展示。因此原文只在内存里交给编辑模型写中文稿，
存盘和网页上都只有“某账号在 X 的帖子”和链接（见 run.save_state）。这些内容不得用于训练模型。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import urllib.error
from urllib.parse import urlencode

from .common import CONFIG, from_iso, iso, load, now, parse_date
from .net import http_get
from .pages import PageError

API = "https://api.x.com/2/tweets/search/recent"
USD_PER_POST = 0.005         # 官方价格，2026 年 12 月
MIN_PAGE = 10                # 接口规定一次至少取 10 条
_STOP = {401: "X 密钥无效", 402: "X 账户余额不足", 403: "X 密钥没有权限", 429: "X 请求过于频繁"}
_LANGS = {"en", "zh", "ja", "ko", "de", "fr", "es", "pt", "it", "ru", "pl", "nl", "tr"}


def _token() -> str:
    return (os.environ.get("X_BEARER_TOKEN") or "").strip()


def enabled() -> bool:
    return bool(_token())


def sources() -> list[dict]:
    """把账号名单变成信源列表。"""
    c = load(CONFIG / "x.json")
    return [dict(id="x:" + a["x"].lower(), name=a["name"] + "（X）", url="https://x.com/" + a["x"], x=a["x"], lang=a.get("lang", "en"), region=a["region"],
                 kind=a["kind"], core=False, weight=a.get("weight", 1), query=c["filter"] if a.get("filter") else "") for a in c["accounts"]]


class Meter:
    """按 UTC 日累计读取条数（X 也按 UTC 日计费），到上限就停；密钥或余额出错后，本轮不再请求。"""

    def __init__(self, state: dict):
        self.rec = state.setdefault("x_usage", {})
        day = now().strftime("%Y-%m-%d")
        if self.rec.get("day") != day:
            self.rec.update(day=day, n=0)
        self.limit = int(load(CONFIG / "x.json")["posts_per_day"])
        self.stop = ""


def fetch(src: dict, cache: dict, since: dt.datetime, meter: Meter) -> tuple[list[dict], dict, int]:
    """取一个账号的新帖子，不含转发和回复。返回 (帖子, 下次从哪里开始, 读取条数)。"""
    left = meter.limit - meter.rec["n"]
    if meter.stop or left < MIN_PAGE:
        raise PageError(meter.stop or "到了 X 的每日读取上限")
    t = now()
    start = max(from_iso(cache["t"]) if cache.get("t") else t - dt.timedelta(hours=24), since)
    query = " ".join(x for x in ("from:" + src["x"], src.get("query"), "-is:retweet -is:reply") if x)
    url = API + "?" + urlencode({"query": query, "max_results": min(100, left), "start_time": iso(start), "post.fields": "created_at,entities,lang,note_post"})
    try:
        raw = http_get(url, {"Accept": "application/json"}, 15, bearer=_token())[2]
    except urllib.error.HTTPError as e:
        if e.code in _STOP:
            meter.stop = _STOP[e.code]
            e.close()
            raise PageError(meter.stop) from None
        raise
    posts = json.loads(raw).get("data") or []
    meter.rec["n"] += len(posts)
    items = []
    for p in posts:
        note = p.get("note_post") or {}                       # 长帖的全文在这里
        text = re.sub(r"\s*https://t\.co/\w+", "", note.get("text") or p.get("text") or "").strip()
        cards = " ".join(f"{u.get('title') or ''} {u.get('description') or ''}".strip() for u in (note.get("entities") or p.get("entities") or {}).get("urls") or []).strip()
        lang = p.get("lang")
        if text or cards:
            items.append(dict(title=(text or cards).split("\n")[0][:160], url=f"https://x.com/{src['x']}/status/{p['id']}", excerpt=f"{text} {cards}".strip(),
                              date=parse_date(p.get("created_at")), lang=lang if lang in _LANGS else None, label=f"@{src['x']} 在 X 的帖子"))
    return items, {"t": iso(t - dt.timedelta(seconds=60))}, len(posts)


def forget(state: dict) -> None:
    """上次没写成稿的帖子，原文没有存盘，写不下去了：从库里去掉，并把读取位置退回去，这一轮重新取。"""
    A, E = state["articles"], state["events"]
    for a in [a for a in A.values() if a.get("x") and not a.get("drop")]:
        ev = E.get(a.get("ev"))
        if ev and ev.get("level") in ("full", "brief"):
            continue
        if ev:
            ev["arts"].remove(a["id"])
            if not ev["arts"]:
                del E[ev["id"]]
        del A[a["id"]]
        rec = state["http"].setdefault(a["src"], {})
        rec["t"] = min(rec.get("t") or a["time"], a["time"])
