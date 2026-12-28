"""第 4 步 建站：把事件库导出成网站要用的静态数据（JSON、RSS），并把标题和说明写进 index.html。

网站是纯静态的，放在任何静态托管上都能打开。新闻文字全部作为数据输出，由页面以纯文本方式显示。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from email.utils import format_datetime
from html import escape

from . import taxonomy as tx, themes, wechat, xposts
from .common import BJT, SITE, from_iso, iso, load, log, now, save
from .editor import score

REGION = {"US": "美国", "CN": "中国大陆", "TW": "台湾", "HK": "香港", "KR": "韩国", "JP": "日本", "SG": "新加坡", "MY": "马来西亚", "VN": "越南", "IN": "印度", "IL": "以色列", "AE": "阿联酋", "QA": "卡塔尔",
          "GB": "英国", "UK": "英国", "DE": "德国", "FR": "法国", "NL": "荷兰", "BE": "比利时", "IT": "意大利", "ES": "西班牙", "PT": "葡萄牙", "SE": "瑞典", "FI": "芬兰", "NO": "挪威", "DK": "丹麦", "PL": "波兰", "CZ": "捷克",
          "AT": "奥地利", "CH": "瑞士", "IE": "爱尔兰", "RU": "俄罗斯", "UA": "乌克兰", "TR": "土耳其", "CA": "加拿大", "BR": "巴西", "MX": "墨西哥", "AU": "澳大利亚", "EU": "欧盟", "INT": "国际", "GLOBAL": "国际"}
LANG = {"en": "英语", "zh": "中文", "zh-tw": "繁体中文", "ja": "日语", "ko": "韩语", "de": "德语", "fr": "法语", "es": "西班牙语", "pt": "葡萄牙语", "it": "意大利语", "ru": "俄语", "pl": "波兰语", "nl": "荷兰语", "sv": "瑞典语",
        "tr": "土耳其语", "fi": "芬兰语", "vi": "越南语", "cs": "捷克语", "no": "挪威语", "da": "丹麦语"}
KIND = {"official": "企业官方", "policy": "政府与监管", "wire": "通讯社", "trade": "行业媒体", "media": "科技与财经媒体", "analyst": "研究机构", "research": "学术", "community": "社区"}


def _event(e: dict, t: dt.datetime) -> dict:
    out = dict(id=e["id"], t=e["title"], s=e["summary"], p=e["points"], w=e["why"], g=e["gpu"], k=e["track"], i=e["imp"], c=e["companies"], tg=e["tags"],
               cf=e["confidence"], o=e["outlets"], rg=e["regions"], f=e["first"], l=e["last"], sc=round(score(e, t), 1), lv=e["level"], src=e["sources"])
    if e["rumor"]:
        out["r"] = 1
    if e.get("a4c"):
        out["a"] = e["a4c"]                   # AI for Chips 的方向
    return {k: v for k, v in out.items() if v not in ("", [], None)}


def _heat(state: dict, t: dt.datetime) -> tuple[dict, dict]:
    """各赛道近 24 / 72 小时的报道篇数与事件数；各公司近 72 小时的报道篇数。"""
    d1, d3 = iso(t - dt.timedelta(hours=24)), iso(t - dt.timedelta(hours=72))
    heat = {k: dict(a24=0, a72=0, e24=0, top="") for k in tx.TRACKS}
    best: dict[str, float] = {}
    co: Counter = Counter()
    for e in state["events"].values():
        times = [state["articles"][i]["time"] for i in e["arts"] if i in state["articles"]]
        h = heat[e["track"]]
        n1, n3 = sum(x >= d1 for x in times), sum(x >= d3 for x in times)
        h["a24"] += n1
        h["a72"] += n3
        h["e24"] += bool(n1)
        for c in e["companies"]:
            if c in tx.COMPANIES:
                co[c] += n3
        s = score(e, t) + (6 if n1 else 0)
        if e.get("title") and s > best.get(e["track"], -1e9):
            best[e["track"]] = s
            h["top"] = e["id"]
    return heat, dict(co.most_common(40))


def _records(path, rows: list) -> None:
    """一行一条记录：体积没有变化，但人和 git 都看得清改了哪条。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n]\n", encoding="utf-8")
    tmp.replace(path)


def _rss(events: list[dict], digest: dict | None, t: dt.datetime, base: str) -> str:
    items = []
    for e in events:
        body = f"<p>{escape(e['s'])}</p>" if e.get("s") else ""
        if e.get("p"):
            body += "<ul>" + "".join(f"<li>{escape(p)}</li>" for p in e["p"]) + "</ul>"
        body += "<p>来源：" + "、".join(f'<a href="{escape(s["u"], quote=True)}">{escape(s["n"])}</a>' for s in e["src"][:6]) + "</p>"
        link = f"{base}#{e['id']}" if base else e["src"][0]["u"]
        items.append(f"<item><title>{escape(e['t'])}</title><link>{escape(link)}</link><guid isPermaLink=\"false\">{e['id']}</guid>"
                     f"<pubDate>{format_datetime(from_iso(e['f']))}</pubDate><category>{escape(tx.TRACKS[e['k']]['name'])}</category><description>{escape(body)}</description></item>")
    w = tx.WATCH
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
            f"<title>{escape(w['name'])}</title><link>{escape(base or 'http://127.0.0.1:8787/')}</link><description>{escape(w['tagline'])}</description><language>zh-cn</language>"
            f"<lastBuildDate>{format_datetime(t)}</lastBuildDate>\n" + "\n".join(items) + "\n</channel></rss>\n")


def build(state: dict, t: dt.datetime, info: dict) -> dict:
    """info: 本轮运行信息（模型、耗时等）。返回写出的统计。"""
    data = SITE / "data"
    evs = [_event(e, t) for e in state["events"].values() if e.get("title") and e.get("sources")]
    evs.sort(key=lambda e: e["f"], reverse=True)
    cut = iso(t - dt.timedelta(days=tx.WATCH["keep_days"]))
    arch = [e for e in evs if e.get("a") and e["l"] < cut]        # 只有 AI for Chips 的事件会留这么久，单独成文件，页面需要时才用
    evs = [e for e in evs if not (e.get("a") and e["l"] < cut)]
    heat, co = _heat(state, t)
    used = {c for e in evs for c in e.get("c", []) if c in tx.COMPANIES} | set(co)
    hp = {h["id"]: h for h in state.get("health", [])}
    src = load(tx.CONFIG / "sources.json") + [s for s in xposts.sources() + wechat.sources() if s["id"] in hp]
    picked = Counter(a["src"] for a in state["articles"].values() if a.get("ev") and a["time"] >= iso(t - dt.timedelta(hours=72)))
    seen24 = sum(a["time"] >= iso(t - dt.timedelta(hours=24)) for a in state["articles"].values() if a.get("ev"))
    sources = [dict(n=s["name"], u=s["url"], r=REGION.get(s["region"], s["region"]), l=LANG.get(s["lang"], s["lang"]), k=KIND.get(s["kind"], s["kind"]),
                    ok=int(bool(hp.get(s["id"], {}).get("ok"))), st=hp.get(s["id"], {}).get("status", "未运行"), n72=picked[s["id"]]) for s in src]
    digest = state.get("digest")
    day = t.astimezone(BJT).strftime("%Y-%m-%d")
    if digest:
        tops = sorted(evs, key=lambda e: -e["sc"])[:20]
        save(data / "day" / f"{day}.json", dict(day=day, digest=digest, top=[dict(id=e["id"], t=e["t"], s=e.get("s", ""), k=e["k"], o=e["o"], src=e["src"][:4]) for e in tops]))
    days = sorted((p.stem for p in (data / "day").glob("20*.json")), reverse=True)
    meta = dict(v=iso(t), b=iso(now()), name=tx.WATCH["name"], tagline=tx.WATCH["tagline"], digest=digest, days=days,
                tracks=[dict(id=k, n=v["name"], d=v["scope"], g=int(v["gpu"]), **heat[k]) for k, v in tx.TRACKS.items()],
                co={c: dict(n=tx.COMPANIES[c]["zh"], a=co.get(c, 0)) for c in sorted(used, key=lambda c: -co.get(c, 0))}, region=REGION, lang=LANG,
                stat=dict(events=len(evs), reports=sum(len(e["src"]) for e in evs), reports24=seen24, sources=len(src), ok=sum(s["ok"] for s in sources),
                          langs=len({s["lang"].split("-")[0] for s in src}), regions=len({s["region"] for s in src} - {"EU", "INT", "GLOBAL"}), raw=sum(e["lv"] == "raw" for e in evs)),
                model=info.get("model", ""), src=sources, a4c=[dict(id=k, n=v[0], k=v[1], d=v[2]) for k, v in themes.AREAS.items()],
                a4c_n=len(arch) + sum(1 for e in evs if e.get("a")), a4c_days=tx.WATCH.get("a4c_keep_days", 0))
    _records(data / "news.json", evs)
    _records(data / "a4c.json", arch)
    save(data / "meta.json", meta)
    base = (os.environ.get("CHIP_SITE_URL") or "").rstrip("/")
    base = base + "/" if base else ""
    (SITE / "feed.xml").write_text(_rss([e for e in sorted(evs, key=lambda e: e["f"], reverse=True) if e["i"] >= 2 and e["lv"] != "raw"][:80], digest, t, base), encoding="utf-8")
    page = SITE / "index.html"
    if page.exists() and digest:                       # 分享到微信等处时显示的说明，随每期更新
        h = page.read_text(encoding="utf-8")
        desc = escape((digest["headline"] + "。" + digest.get("lede", ""))[:140], quote=True)
        h2 = re.sub(r'(<meta (?:name="description"|property="og:description") content=")[^"]*(">)', lambda m: m.group(1) + desc + m.group(2), h)
        if h2 != h:
            page.write_text(h2, encoding="utf-8")
    size = (data / "news.json").stat().st_size
    log(f"建站：{len(evs)} 个事件，news.json {size / 1024:.0f} KB，meta.json {(data / 'meta.json').stat().st_size / 1024:.0f} KB")
    return dict(events=len(evs), bytes=size)
