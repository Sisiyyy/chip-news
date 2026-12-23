"""微信公众号（可选，默认关闭，由 wechat.command 启用）。

微信没有让外部程序读公众号文章的接口，文章页的 robots.txt 也不允许程序读取，所以本程序不访问微信。
做法是用户在自己的电脑上另外运行开源工具 WechRss，它用用户扫码登录的微信读书取回文章目录；
这里只读它的本机数据库，把芯片文章的标题、摘要、时间和链接写进 state/wechat.json，采集时当作普通信源。
登录凭证在 WechRss 自己的目录里，这里不读，也不上传。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

from . import taxonomy as tx
from .common import CONFIG, STATE, UTC, from_iso, iso, load, norm, now, outlet, save, strip_html

FILE = "wechat.json"
STALE_HOURS, OFF_DAYS = 24, 7
_CHIP = re.compile(r"芯|半导体|集成电路|电子|集微|存储|封测|晶圆|eda|eetop|semi|chip", re.I)      # 名字像专写芯片的号，筛选放宽一点
_ISSUE = {"auth_expired": "微信读书登录已失效", "risk_control": "微信读书限制了访问"}
_SAY = {"risk_control": "微信读书限制了这个账号，同步已经停下。建议关掉这个窗口，过几天再说，不要反复扫码重试",
        "auth_expired": "微信读书登录已失效，请在打开的页面里重新扫码"}


# ---------------------------------------------------------------- 在用户电脑上运行

def _link(url: str) -> str:
    """只留文章的固定标识，去掉每次都变的参数；不是公众号文章的链接返回空串。"""
    p = urlsplit((url or "").strip())
    if p.scheme not in ("http", "https") or p.hostname != "mp.weixin.qq.com":
        return ""
    if re.fullmatch(r"/s/[\w-]+", p.path, re.A):
        return "https://mp.weixin.qq.com" + p.path
    q = dict(parse_qsl(p.query))
    if p.path == "/s" and all(q.get(k) for k in ("__biz", "mid", "idx")):
        return "https://mp.weixin.qq.com/s?" + urlencode({k: q[k] for k in ("__biz", "mid", "idx", "sn") if q.get(k)})
    return ""


def read(db: Path) -> list[dict]:
    """从 WechRss 4.3.0 的数据库读出各公众号近三天的芯片文章。以只读方式打开。一次都没同步成功时返回空列表。"""
    t = now()
    since = (t - dt.timedelta(hours=tx.WATCH["lookback_hours"])).timestamp()
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as c:
        issue = (c.execute("SELECT value FROM app_settings WHERE key='account_issue'").fetchone() or [""])[0]
        rows = c.execute("SELECT book_id, name, last_success_at FROM sources WHERE enabled=1 ORDER BY id").fetchall()
        arts = c.execute("SELECT book_id, title, summary, url, publish_at, author FROM articles WHERE publish_at>=? ORDER BY publish_at DESC", (since,)).fetchall()
    if not any(done for _, _, done in rows):
        return []
    out = []
    for book, name, done in rows:
        mine = [a for a in arts if a[0] == book]
        real = Counter(a[5] for a in mine if a[5]).most_common(1)      # 名字以微信读书返回的为准，手工填的可能过时或写错
        name = real[0][0] if real else name or book
        items = []
        for _, title, summary, url, at, _ in mine:
            title, text, link = strip_html(title)[:300], strip_html(summary, 200), _link(url)
            if link and title and tx.relevance(title, text, bool(_CHIP.search(name))) >= 3:
                items.append(dict(title=title, url=link, excerpt=text, time=iso(dt.datetime.fromtimestamp(at, UTC))))
        late = t.timestamp() - done > STALE_HOURS * 3600
        out.append(dict(id=book, name=name, items=items, status=_ISSUE.get(issue) or ("还没有同步成功" if not done else "超过一天没有同步成功" if late else "")))
    return out


def export(data: str) -> str:
    """把公众号文章写进 state/wechat.json，返回给用户看的一句话。内容没变就不重写，免得反复上传。"""
    db = Path(data) / "wechat_mp.db"
    accounts = read(db)
    if not accounts:          # 一次都没成功过：可能还没扫码，也可能一开始就被限制了
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as c:
            issue = (c.execute("SELECT value FROM app_settings WHERE key='account_issue'").fetchone() or [""])[0]
        return _SAY.get(issue) or "还没有取到文章。请在打开的页面里用微信扫码登录，登录后会自动开始同步"
    old, t = load(STATE / FILE) or {}, now()
    if accounts != old.get("accounts") or t - from_iso(old["time"]) > dt.timedelta(hours=STALE_HOURS / 4):
        save(STATE / FILE, dict(time=iso(t), accounts=accounts), lines=True)
    bad = Counter(a["status"] for a in accounts if a["status"])
    for k in ("risk_control", "auth_expired"):
        if _ISSUE[k] in bad:
            return _SAY[k]
    return f"{len(accounts)} 个公众号，近三天有 {sum(len(a['items']) for a in accounts)} 篇芯片文章" + "".join(f"；{n} 个{s}" for s, n in bad.items())


def seed(url: str) -> None:
    """第一次启动时，把 config/wechat.json 里的公众号加进 WechRss；已经有公众号就不动。"""
    http = build_opener(ProxyHandler({}))      # 本机地址不走代理
    with http.open(url + "/api/sources", timeout=10) as r:
        if json.load(r):
            return
    for a in load(CONFIG / FILE)["accounts"]:
        form = dict(source=f"MP_WXS_{a['bid']}", name=a["name"], interval_minutes=360, csrf=os.environ["WECHAT_MP_CSRF_TOKEN"])
        http.open(url + "/sources", urlencode(form).encode(), timeout=10).close()


# ---------------------------------------------------------------- 采集时

def sources() -> list[dict]:
    """把导出的公众号变成信源。没有启用，或停了一周以上，就没有这些信源。"""
    d = load(STATE / FILE)
    hours = (now() - from_iso(d["time"])).total_seconds() / 3600 if d else 0
    if not d or hours > OFF_DAYS * 24:
        return []
    plain = lambda s: norm(s).replace(" ", "")
    sites = [(plain(s["name"]), outlet(s["url"])) for s in load(CONFIG / "sources.json") if s["lang"] == "zh"]
    stopped = f"电脑上的同步停了 {hours:.0f} 小时" if hours > STALE_HOURS else ""
    return [dict(id="wx:" + a["id"], name=a["name"] + "（公众号）", url=a["items"][0]["url"] if a["items"] else "https://mp.weixin.qq.com/", wx=a["items"], status=stopped or a["status"],
                 lang="zh", region="CN", kind="trade", core=bool(_CHIP.search(a["name"])), weight=2,
                 outlet=next((o for n, o in sites if n in plain(a["name"])), "wx:" + plain(a["name"])))      # 同一家媒体的网站和公众号算一家
            for a in d["accounts"]]


def fetch(src: dict) -> dict:
    items = [dict(title=i["title"], url=i["url"], excerpt=i["excerpt"], date=from_iso(i["time"])) for i in src["wx"]]
    return dict(ok=not src["status"], status=src["status"] or "ok", items=items, total=len(items))


if __name__ == "__main__":
    cmd, arg = sys.argv[1:]
    if cmd == "seed":
        seed(arg)
    else:
        print(export(arg))
