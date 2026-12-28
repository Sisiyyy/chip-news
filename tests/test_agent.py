"""不联网、不调用模型的单元测试：python3 -m unittest -v tests.test_agent"""
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import http.server
from pathlib import Path
from urllib.parse import parse_qsl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent import build, cluster, collect, common, editor, llm, net, numbers, pages, reports, themes, wechat, xposts  # noqa: E402
from agent import taxonomy as tx  # noqa: E402

T = dt.datetime(2026, 12, 21, 4, 0, tzinfo=common.UTC)


def art(i, title, excerpt="", outlet="a.com", lang="en", hours=1.0, kind="media", weight=2, **kw):
    a = dict(id=f"a{i}", key=f"k{i}", title=title, url=f"https://{outlet}/{i}", excerpt=excerpt, time=common.iso(T - dt.timedelta(hours=hours)), time_known=True, src=outlet, name=outlet,
             lang=lang, region="US", kind=kind, weight=weight, outlet=outlet, co=tx.companies(title + " " + excerpt))
    a.update(kw)
    return a


def fresh(*arts):
    return dict(http={}, articles={a["id"]: a for a in arts}, events={}, runs=[], health=[], digest=None)


class FakeLLM:
    """按脚本回答的假模型。answers：函数列表，每次调用依次取一个。"""

    def __init__(self, *answers):
        self.answers, self.asked, self.on, self.cost = list(answers), [], True, 0
        self.cfg = common.load(common.CONFIG / "settings.json") | {"parallel": 1, "fetch_text_importance": 9}

    def ask(self, what, system, user, schema, effort="low", max_tokens=0):
        self.asked.append((what, system, user))
        a = self.answers.pop(0) if self.answers else None
        return a(user) if callable(a) else a


class Dates(unittest.TestCase):
    def test_formats(self):
        for s, want in {"Mon, 21 Dec 2026 03:00:00 GMT": "2026-12-21T03:00:00Z", "2026-12-21T11:00:00+08:00": "2026-12-21T03:00:00Z", "2026-12-21 03:00": "2026-12-21T03:00:00Z",
                        "Mon,21 Dec 2026 11:00:00 +0800": "2026-12-21T03:00:00Z", "Dec 21, 2026 3:00pm": "2026-12-21T15:00:00Z", "2026-12-21T03:00:00.123Z": "2026-12-21T03:00:00Z"}.items():
            self.assertEqual(common.iso(common.parse_date(s)), want, s)

    def test_wrong_label(self):
        self.assertEqual(common.iso(common.parse_date("Mon, 21 Dec 2026 11:00:00 GMT", "+08:00")), "2026-12-21T03:00:00Z")

    def test_garbage(self):
        for s in ("", "yesterday", "2026-13-45", None):
            self.assertIsNone(common.parse_date(s))


class Urls(unittest.TestCase):
    def test_canonical(self):
        self.assertEqual(common.canonical("http://www.X.com/a/?utm_source=rss&id=3#top"), common.canonical("https://x.com/a?id=3"))
        self.assertNotEqual(common.canonical("https://x.com/a?id=3"), common.canonical("https://x.com/a?id=4"))

    def test_outlet(self):
        self.assertEqual(common.outlet("https://news.zdnet.co.kr/x"), "zdnet.co.kr")
        self.assertEqual(common.outlet("https://www.tomshardware.com/x"), "tomshardware.com")


class Relevance(unittest.TestCase):
    YES = ["US Senate passes new chip export controls", "三星电子明年HBM出货量份额有望反超SK海力士", "輝達只租不賣 有利鴻海、緯創", "엔비디아 '빈틈' 파고드는 韓NPU", "キオクシアが東芝のSSD工場を買収、半導体需要に対応",
           "Radeon RX 9050 8GB Low Profile launches in Japan", "Grafikkarten werden 2027 teurer", "Micron says memory prices will keep rising", "黄仁勋复职内幕", "Видеокарта Radeon RX 9070 XT"]
    NO = ["Fish and chips prices rise in London", "Best Black Friday deals: RTX 5070 laptop 40% off", "Stretching can prevent sports injuries", "3 Reasons to Buy Nvidia Stock Before 2027", "全社員の年収一律50万円アップ",
          "Bargaining chips in the trade talks", "乐事薯片推出新口味"]

    def test_yes(self):
        for t in self.YES:
            self.assertGreaterEqual(tx.relevance(t, "", False), 3, t)

    def test_no(self):
        for t in self.NO:
            self.assertLess(tx.relevance(t, "", False), 3, t)


class Companies(unittest.TestCase):
    def test_languages(self):
        for t, c in {"輝達與台積電": ["nvidia", "tsmc"], "엔비디아와 SK하이닉스": ["nvidia", "skhynix"], "キオクシア": ["kioxia"], "Arm unveils new CPU": ["arm"]}.items():
            got = tx.companies(t)
            for x in c:
                self.assertIn(x, got, t)

    def test_no_false_hits(self):
        self.assertNotIn("arm", tx.companies("The robot arm lifts boxes"))
        self.assertNotIn("horizon", tx.companies("《极限竞速：地平线 6》将支持 DLSS"))
        self.assertNotIn("meta", tx.companies("a meta analysis of papers"))

    def test_id_from_model(self):
        self.assertEqual(tx.company_id("英伟达"), "nvidia")
        self.assertEqual(tx.company_id("NVIDIA"), "nvidia")
        self.assertIsNone(tx.company_id("某家没听过的公司"))


class Feeds(unittest.TestCase):
    RSS = b"""<?xml version="1.0"?><rss><channel><item><title>Nvidia &amp; TSMC</title><link>https://x.com/1</link><pubDate>Mon, 21 Dec 2026 03:00:00 GMT</pubDate>
      <description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;/p&gt;</description></item><item><title>bad</title><link>javascript:alert(1)</link></item></channel></rss>"""

    def test_parse(self):
        items = collect.parse_feed(self.RSS, "https://x.com/feed")
        self.assertEqual(len(items), 1)                       # javascript: 链接被丢弃
        self.assertEqual(items[0]["title"], "Nvidia & TSMC")
        self.assertEqual(items[0]["excerpt"], "Hello world")

    def test_atom_and_broken_xml(self):
        raw = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A & B</title><link rel="alternate" href="/p"/><updated>2026-12-21T03:00:00Z</updated></entry></feed>'
        it = collect.parse_feed(raw, "https://y.com/feed")[0]
        self.assertEqual((it["title"], it["url"]), ("A & B", "https://y.com/p"))


class Collecting(unittest.TestCase):
    """用本机小服务器模拟：正常源、报错源、重复文章、未来时间。"""

    def setUp(self):
        now = common.now()
        rfc = lambda d: d.strftime("%a, %d %b %Y %H:%M:%S GMT")
        item = lambda n, d, t="Nvidia ships new GPU": f"<item><title>{t} {n}</title><link>https://m.com/{n}</link><pubDate>{rfc(d)}</pubDate></item>"
        feed = ("<rss><channel>" + item(1, now - dt.timedelta(hours=1)) + item(1, now - dt.timedelta(hours=1)) + item(2, now - dt.timedelta(days=30)) + item(3, now + dt.timedelta(hours=3)) + item(4, now, "Cooking tips") + "</channel></rss>").encode()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                ok = self.path == "/ok"
                if ok and self.headers.get("If-None-Match") == "v1":
                    self.send_response(304); self.end_headers(); return
                self.send_response(200 if ok else 403)
                if ok:
                    self.send_header("ETag", "v1")
                self.end_headers()
                self.wfile.write(feed if ok else b"no")

            def log_message(self, *a):
                pass
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.s.server_port}"
        os.environ["no_proxy"] = "127.0.0.1"

    def tearDown(self):
        self.s.shutdown()
        self.s.server_close()

    def test_flow(self):
        base = dict(name="n", lang="en", region="US", kind="media", core=False, weight=1)
        src = [dict(base, id="ok", url=self.url + "/ok"), dict(base, id="bad", url=self.url.replace("127.0.0.1", "localhost") + "/bad")]
        st = {}
        arts, health = collect.collect(src, st, common.now() - dt.timedelta(hours=72))
        self.assertEqual(sorted(a["url"][-1] for a in arts), ["1", "3"])        # 去重、过期、无关都已剔除
        self.assertFalse(next(a for a in arts if a["url"].endswith("3"))["time_known"])   # 未来时间不冒充“刚刚”
        h = {x["id"]: x for x in health}
        self.assertTrue(h["ok"]["ok"])
        self.assertEqual((h["bad"]["ok"], h["bad"]["status"]), (False, "HTTP 403"))        # 失败要记成缺口
        for a in arts:
            st["articles"][a["id"]] = a
        again, health = collect.collect(src[:1], st, common.now() - dt.timedelta(hours=72))
        self.assertEqual((again, health[0]["status"]), ([], "304 未更新"))


class Server:
    """本机小服务器：routes 是 路径 → 内容（文字、字节或 函数(请求) → (状态码, 字节)）。hits 记下每次请求，forms 记下提交的表单。"""

    def __init__(self, routes):
        hits, forms = self.hits, self.forms = [], []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                forms.append(dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode())))
                self.do_GET()

            def do_GET(self):
                hits.append(self.path)
                r = routes.get(self.path.split("?")[0], (404, b""))
                r = r(self) if callable(r) else r
                code, body = r if isinstance(r, tuple) else (200, r)
                self.send_response(code)
                self.send_header("Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html")
                self.end_headers()
                self.wfile.write(body.encode() if isinstance(body, str) else body)

            def log_message(self, *a):
                pass
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.s.server_port}"
        os.environ["no_proxy"] = "127.0.0.1"

    def close(self):
        self.s.shutdown()
        self.s.server_close()


class Pages(unittest.TestCase):
    """没有 RSS 的网站：读列表页和文章页。"""

    def setUp(self):
        self.t = common.now()
        at = lambda h: (self.t - dt.timedelta(hours=h)).astimezone(common.BJT)
        body = "<p>这是一段足够长的正文，讲的是先进封装和存储芯片的产能安排。</p>"
        art = lambda when, extra="": f"<html><head><title>某网</title></head><body><h1>页面标题</h1><div>{when}</div>{body}{extra}</body></html>"
        self.routes = {
            "/robots.txt": "User-agent: *\nDisallow: /private/",
            "/list": f"""<a href="/n/1"><img src="x"></a><a href="/n/1">{at(2):%m-%d %H:%M} 英伟达新款 GPU 开始量产</a><a href="/n/2" title="台积电先进封装扩产计划公布">台积电先进封装…</a>
                <a href="/n/3">城市马拉松周末开跑，三万人参加</a><a href="/n/4">存储芯片价格回顾：去年发生了什么</a><a href="/n/5">没有写时间的半导体旧文</a><a href="/about">关于我们的芯片报道</a>""",
            "/n/1": art("作者：某某"), "/n/2": art(f"{at(5):%Y-%m-%d %H:%M}").replace("<html>", '<html><meta charset="gbk">').encode("gbk"),
            "/n/4": art(f"{at(24 * 300):%Y-%m-%d %H:%M}"), "/n/5": art(""),
        }
        net._ROBOTS.clear()
        self.srv = Server(self.routes)
        self.src = dict(id="p", name="某网", url=self.srv.url + "/list", page=r"/n/\d+$", tz="+08:00", lang="zh", region="CN", kind="trade", core=False, weight=1)
        self.since = self.t - dt.timedelta(hours=72)

    def tearDown(self):
        self.srv.close()

    def test_list_page(self):
        items, mem, total = pages.fetch(self.src, {}, self.since)
        self.assertEqual([i["title"] for i in items], ["英伟达新款 GPU 开始量产", "台积电先进封装扩产计划公布"])     # 标题里的时间已去掉；截断的标题用完整的
        self.assertEqual([round((self.t - i["date"]).total_seconds() / 3600) for i in items], [2, 5])                 # 时间来自列表页、文章页
        self.assertIn("先进封装和存储芯片", items[1]["excerpt"])                                                       # GBK 编码的网页
        self.assertNotIn("/n/3", self.srv.hits)                                                                       # 与芯片无关的不打开
        before = len(self.srv.hits)
        again, mem2, _ = pages.fetch(self.src, mem, self.since)
        self.assertEqual((again, mem2, self.srv.hits[before:]), ([], mem, ["/list"]))                                 # 看过的不再打开

    def test_robots(self):
        self.routes["/robots.txt"] = "User-agent: *\nDisallow: /"
        r = collect.fetch_source(self.src, {}, self.since)
        self.assertEqual((r["ok"], r["items"]), (False, []))
        self.assertIn("robots.txt", r["status"])
        self.assertEqual(self.srv.hits, ["/robots.txt"])
        self.assertEqual(pages.article_text(self.srv.url + "/n/2"), "")

    def test_changed_layout_is_reported(self):
        self.routes["/list"] = "<p>改版了</p>"
        self.assertEqual(collect.fetch_source(self.src, {}, self.since)["status"], "列表页结构有变")
        self.routes["/list"] = "".join(f'<a href="/n/{i}">第 {i} 条半导体行业新闻标题</a>' for i in range(10, 14))
        self.routes.update({f"/n/{i}": "<p>没有时间</p>" for i in range(10, 14)})
        self.assertEqual(collect.fetch_source(self.src, {}, self.since)["status"], "文章页打不开或读不到时间")

    def test_sitemap(self):
        old, new = (common.iso(self.t - dt.timedelta(hours=h)) for h in (500, 1))
        self.routes["/list"] = f"<urlset><url><loc>{self.srv.url}/n/4</loc><lastmod>{old}</lastmod></url><url><loc>{self.srv.url}/n/2</loc><lastmod>{new}</lastmod></url></urlset>"
        items, _, total = pages.fetch(self.src | {"core": True}, {}, self.since)
        self.assertEqual(([i["title"] for i in items], total, "/n/4" in self.srv.hits), (["页面标题"], 2, False))

    def test_title_pattern(self):
        """微博这类页面，链接里混着用户名、时间和点赞数：按 title 规则只取正文开头的标题。"""
        self.routes["/list"] = f'<a href="/n/7"><div class="uname">某号</div><div class="time">{(self.t - dt.timedelta(hours=1)).astimezone(common.BJT):%Y-%m-%d %H:%M}</div><div class="post-text">【英伟达新款 GPU 开始量产】据悉首批出货</div><span>20</span></a>'
        self.routes["/n/7"] = "<p>英伟达新款 GPU 开始量产，首批产品本月出货，主要供应数据中心客户。</p>"
        items, _, _ = pages.fetch(self.src | {"title": r'(?s)class="post-text">\s*【?([^】<]{6,120})'}, {}, self.since)
        self.assertEqual([i["title"] for i in items], ["英伟达新款 GPU 开始量产"])

    def test_body_without_p_tags(self):
        html = "<div>导航</div><div class=x><div>芯片正持续向更大算力和更高集成度演进，先进封装已成为延续性能提升的关键路径，各家都在扩产。</div></div>"
        self.assertIn("关键路径", pages.paragraphs(html, 500))
        self.assertNotIn("导航", pages.paragraphs(html, 500))


class XPosts(unittest.TestCase):
    """X 官方接口：请求格式、每日上限、出错即停，以及帖子原文不存盘、不上网页。"""
    TEXT = "Our new accelerator chip GX900 taped out on 2nm today"

    def setUp(self):
        self.asked, self.reply = [], (200, json.dumps({"data": [dict(id="101", text=self.TEXT + " https://t.co/abc", lang="en", created_at=common.iso(common.now() - dt.timedelta(hours=1)))], "meta": {"result_count": 1}}))

        def search(req):
            q = dict(parse_qsl(req.path.split("?")[1]))
            self.asked.append((req.headers.get("Authorization"), q))
            return '{"meta": {"result_count": 0}}' if "from:Broad" in q["query"] else self.reply
        feed = "<rss><channel><item><title>Kioxia to acquire Toshiba SSD plant, NAND output to rise</title><link>https://m.com/1</link><pubDate>" + (common.now() - dt.timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT") + "</pubDate></item></channel></rss>"
        self.srv = Server({"/search": search, "/feed": feed})
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        common.save(d / "sources.json", [dict(id="m", name="媒体", url=self.srv.url + "/feed", lang="en", region="US", kind="media", core=False, weight=1)])
        common.save(d / "settings.json", common.load(common.CONFIG / "settings.json"))
        common.save(d / "x.json", dict(posts_per_day=25, filter="(GPU OR chip)", accounts=[dict(x="AcmeChips", name="某公司", region="US", kind="official", weight=2), dict(x="Broad", name="某人", region="US", kind="community", filter=True)]))
        import run
        self.run_ = run
        self.old = [(m, k, getattr(m, k)) for m, k in ((run, "CONFIG"), (run, "STATE"), (run, "LLM"), (xposts, "CONFIG"), (xposts, "API"), (build, "SITE"), (wechat, "STATE"), (reports, "SITE"))]
        run.CONFIG = xposts.CONFIG = d
        run.STATE = wechat.STATE = d / "state"
        build.SITE = reports.SITE = d / "site"
        xposts.API = self.srv.url + "/search"
        os.environ["X_BEARER_TOKEN"] = " tok\n"
        self.d = d

    def tearDown(self):
        for m, k, v in self.old:
            setattr(m, k, v)
        os.environ.pop("X_BEARER_TOKEN")
        self.srv.close()
        self.tmp.cleanup()

    def go(self, *answers, on=True):
        m = FakeLLM(*answers)
        m.on, m.backend, m.model, m.calls, m.failed, m.tokens_in, m.tokens_out = on, "api" if on else "none", "m", 1, 0, 0, 0
        self.run_.LLM = lambda cfg: m
        import types
        self.run_.update(types.SimpleNamespace(no_llm=False, build=False, digest=False, hours=None))
        files = {p.name: p.read_text() for p in [self.d / "state/state.json", *(self.d / "site").rglob("*.*")]}
        return m, json.loads(files["state.json"]), files

    @staticmethod
    def triage(user):
        rows = user.split("【新条目】\n")[1].splitlines()
        return {"events": [{"c": [int(r.split("|")[0])], "into": "", "track": "asic" if "GX900" in r else "memory", "imp": 2, "rumor": False} for r in rows], "drop": []}

    @staticmethod
    def brief(user):
        n = {("GX900" in b): i for i, b in enumerate(user.split("### 事件 ")[1:], 1)}
        out = [dict(n=n[False], title="铠侠收购东芝 SSD 工厂", summary="", companies=["铠侠"])]
        return {"events": out + ([dict(n=n[True], title="某公司称 2nm 加速器芯片完成流片", summary="", companies=[])] if True in n else [])}

    def test_text_is_never_stored(self):
        m, st, files = self.go(self.triage, self.brief, None)
        self.assertIn("@AcmeChips 在 X 的帖子：" + self.TEXT, m.asked[0][2])             # 模型看得到原文，也知道是谁说的
        self.assertIn(self.TEXT, m.asked[1][2])
        for name, text in files.items():
            for word in ("taped out", "tapedout", "GX900"):
                self.assertNotIn(word, text, name)                                       # 新闻库和网站文件里都没有
        ev = next(e for e in json.loads(files["news.json"]) if "流片" in e["t"])
        self.assertEqual([(s["t"], s["u"]) for s in ev["src"]], [("@AcmeChips 在 X 的帖子", "https://x.com/AcmeChips/status/101")])
        self.assertIn("某公司（X）", [s["n"] for s in json.loads(files["meta.json"])["src"]])
        self.assertEqual(st["x_usage"]["n"], 1)
        # 第二轮：从上次的位置接着取，已有的不重复写
        first = self.asked[:]
        m, st2, _ = self.go(None)
        self.assertEqual(([x[0] for x in m.asked if x[0] != "导读" and not x[0].startswith("AI for Chips")], len(st2["events"])), ([], len(st["events"])))
        self.assertGreater(self.asked[len(first)][1]["start_time"], first[0][1]["start_time"])

    def test_request(self):
        self.go(self.triage, self.brief, None)
        auth, q = self.asked[0]
        self.assertEqual((auth, q["query"], q["max_results"], q["post.fields"]), ("Bearer tok", "from:AcmeChips -is:retweet -is:reply", "25", "created_at,entities,lang,note_post"))
        self.assertEqual(self.asked[1][1]["query"], "from:Broad (GPU OR chip) -is:retweet -is:reply")
        self.assertRegex(q["start_time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_unwritten_posts_come_back(self):
        """模型没写成稿：原文没存盘，所以下一轮要重新取，而不是拿空材料去写。"""
        _, st, files = self.go(self.triage, None, None)
        self.assertNotIn("GX900", "".join(files.values()))
        self.assertNotIn("在 X 的帖子", files["news.json"])                                # 没有稿子就不显示
        m, st, files = self.go(self.triage, self.brief, None)
        self.assertIn(self.TEXT, m.asked[0][2])
        self.assertIn("流片", files["news.json"])

    def test_off_without_token_or_model(self):
        os.environ["X_BEARER_TOKEN"] = ""
        self.go(lambda u: {"events": [], "drop": [1]}, None)
        os.environ["X_BEARER_TOKEN"] = "tok"
        self.go(on=False)
        self.assertEqual(self.asked, [])

    def test_daily_cap(self):
        st = {}
        src, since = xposts.sources()[0], common.now() - dt.timedelta(hours=72)
        meter = xposts.Meter(st)
        for _ in range(16):
            xposts.fetch(src, {}, since, meter)
        self.assertEqual(self.asked[-1][1]["max_results"], "10")                         # 25 条的上限，读了 15 条，还剩 10 条
        with self.assertRaises(pages.PageError):
            xposts.fetch(src, {}, since, meter)
        self.assertEqual(len(self.asked), 16)
        st["x_usage"]["day"] = "2000-01-01"
        self.assertEqual(xposts.Meter(st).rec["n"], 0)

    def test_bad_key_stops_at_once(self):
        self.reply = (401, "{}")
        _, st, _ = self.go(lambda u: {"events": [], "drop": [1]}, None)
        self.assertEqual(len(self.asked), 1)                                              # 第一个账号报错后，其余的不再请求
        self.assertEqual({h["status"] for h in st["health"] if h["id"].startswith("x:")}, {"X 密钥无效"})


class WeChat(unittest.TestCase):
    """公众号：从 WechRss 的数据库导出，再当作信源采集。表结构照 WechRss 4.3.0，只写用到的列。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = Path(self.tmp.name)
        self.t = common.now()
        self.old = [(m, k, getattr(m, k)) for m, k in ((wechat, "STATE"), (wechat, "CONFIG"), (editor, "article_text"))]
        wechat.STATE, wechat.CONFIG = d / "state", d
        common.save(d / "sources.json", [dict(id="semi", name="半导体 行业观察", url="https://www.semi.com/", lang="zh")])
        self.db = sqlite3.connect(d / "wechat_mp.db")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""CREATE TABLE sources(id INTEGER PRIMARY KEY, book_id TEXT, name TEXT, enabled INTEGER, last_success_at INTEGER);
            CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE articles(book_id TEXT, title TEXT, summary TEXT, url TEXT, publish_at INTEGER, author TEXT);""")

    def tearDown(self):
        self.db.close()
        for m, k, v in self.old:
            setattr(m, k, v)
        self.tmp.cleanup()

    def ago(self, hours):
        return int((self.t - dt.timedelta(hours=hours)).timestamp())

    def fill(self, done=1.0):
        self.db.executemany("INSERT INTO sources(book_id,name,enabled,last_success_at) VALUES(?,?,?,?)", [
            ("MP_WXS_1", "旧名字", 1, done and self.ago(done)), ("MP_WXS_2", "晚点LatePost", 1, done and self.ago(30)), ("MP_WXS_3", "停用的芯片号", 0, 0), ("MP_WXS_4", "半导体行业观察", 1, 0)])
        long = "http://mp.weixin.qq.com/s?__biz=AAA%3D%3D&mid=1&idx=2&sn=ab12&chksm=zz&scene=27#rd"
        self.db.executemany("INSERT INTO articles VALUES(?,?,?,?,?,?)", [
            ("MP_WXS_1", "国产 GPU 厂商<b>流片</b>成功", "晶圆代工厂称良率达标。" * 60, long, self.ago(2), "芯智讯"),
            ("MP_WXS_1", "公司年会抽奖名单", "", "https://mp.weixin.qq.com/s/aaa", self.ago(2), "芯智讯"),
            ("MP_WXS_1", "台积电扩产旧闻", "", "https://mp.weixin.qq.com/s/bbb", self.ago(80), "芯智讯"),
            ("MP_WXS_1", "光刻机新闻，链接不对", "", "https://evil.com/s/ccc", self.ago(2), "芯智讯"),
            ("MP_WXS_1", "光刻机新闻，没有链接", "", "", self.ago(2), "芯智讯"),
            ("MP_WXS_2", "一家公司的管理变革", "文中提到芯片。", "https://mp.weixin.qq.com/s/ddd", self.ago(3), ""),
            ("MP_WXS_2", "英伟达的下一步", "", "https://mp.weixin.qq.com/s/e-_1", self.ago(3), ""),
            ("MP_WXS_3", "半导体新闻", "", "https://mp.weixin.qq.com/s/fff", self.ago(3), "")])
        self.db.commit()

    def saved(self):
        return json.loads((self.d / "state/wechat.json").read_text())

    def test_export(self):
        self.fill()
        self.assertEqual(wechat.export(str(self.d)), "3 个公众号，近三天有 2 篇芯片文章；1 个超过一天没有同步成功；1 个还没有同步成功")
        a, b, c = self.saved()["accounts"]
        self.assertEqual([(x["name"], x["status"], [i["title"] for i in x["items"]]) for x in (a, b, c)], [
            ("芯智讯", "", ["国产 GPU 厂商流片成功"]), ("晚点LatePost", "超过一天没有同步成功", ["英伟达的下一步"]), ("半导体行业观察", "还没有同步成功", [])])      # 名字以返回的为准；无关、过期、链接不对、停用的都不要
        self.assertEqual(a["items"][0]["url"], "https://mp.weixin.qq.com/s?__biz=AAA%3D%3D&mid=1&idx=2&sn=ab12")
        self.assertLessEqual(len(a["items"][0]["excerpt"]), 201)
        self.assertEqual({k for i in a["items"] for k in i}, {"title", "url", "excerpt", "time"})

    def test_rewritten_only_when_changed(self):
        self.fill()
        wechat.export(str(self.d))
        d = self.saved()
        for hours, same in ((1, True), (7, False)):
            stamp = common.iso(self.t - dt.timedelta(hours=hours))
            common.save(self.d / "state/wechat.json", d | {"time": stamp})
            wechat.export(str(self.d))
            self.assertEqual(self.saved()["time"] == stamp, same)

    def test_login_problems(self):
        self.fill(done=0)
        self.assertIn("扫码登录", wechat.export(str(self.d)))
        self.assertFalse((self.d / "state/wechat.json").exists())             # 从没登录过，就不在网站上留下一排失败的信源
        self.db.execute("INSERT INTO app_settings VALUES('account_issue','risk_control')")
        self.db.commit()
        self.assertIn("不要反复扫码", wechat.export(str(self.d)))              # 第一次取文章就被限制：要如实告诉用户，不能还让他扫码
        self.assertFalse((self.d / "state/wechat.json").exists())
        self.db.execute("DELETE FROM app_settings")
        self.db.execute("UPDATE sources SET last_success_at=?", (self.ago(1),))
        for issue, said in (("auth_expired", "重新扫码"), ("risk_control", "不要反复扫码重试")):
            self.db.execute("INSERT OR REPLACE INTO app_settings VALUES('account_issue',?)", (issue,))
            self.db.commit()
            self.assertIn(said, wechat.export(str(self.d)))
            self.assertEqual({s["status"] for s in wechat.sources()}, {wechat._ISSUE[issue]})

    def test_collected_like_other_sources(self):
        item = lambda title, n: dict(title=title, url=f"https://mp.weixin.qq.com/s/{n}", excerpt="", time=common.iso(self.t - dt.timedelta(hours=1)))
        common.save(self.d / "state/wechat.json", dict(time=common.iso(self.t), accounts=[
            dict(id="MP_WXS_1", name="芯智讯", status="", items=[item("英伟达发布新 GPU", 1), item("国产光刻机进展", 2)]), dict(id="MP_WXS_4", name="半导体行业观察", status="", items=[item("英伟达发布新 GPU", 3), item("台积电涨价", 4)])]))
        st = {"articles": {"a0": dict(id="a0", key="semi.com|台积电涨价")}}                 # 同一篇已经从这家媒体的网站收过
        arts, health = collect.collect(wechat.sources(), st, self.t - dt.timedelta(hours=72))
        self.assertEqual(sorted((a["name"], a["outlet"], a["url"][-1]) for a in arts), [("半导体行业观察（公众号）", "semi.com", "3"), ("芯智讯（公众号）", "wx:芯智讯", "1"), ("芯智讯（公众号）", "wx:芯智讯", "2")])
        self.assertEqual([(h["ok"], h["window"], h["kept"]) for h in health], [(True, 2, 2)] * 2)
        read = []
        editor.article_text = lambda url: read.append(url) or ""
        st = fresh(*arts, art(9, "Nvidia launches new GPU", outlet="b.com", time=common.iso(self.t - dt.timedelta(hours=1))))
        m = FakeLLM(lambda u: {"events": [{"c": [i + 1 for i in range(len(u.split("【新条目】\n")[1].splitlines()))], "into": "", "track": "gpu", "imp": 5, "rumor": False}], "drop": []})
        m.cfg["fetch_text_importance"] = 4
        editor.write(st, m, editor.triage(st, m, common.now()))
        self.assertEqual(read, ["https://b.com/9"])                              # 不去读公众号的文章页

    def test_stopped(self):
        d = dict(time=common.iso(self.t - dt.timedelta(hours=30)), accounts=[dict(id="MP_WXS_1", name="芯智讯", status="", items=[])])
        common.save(self.d / "state/wechat.json", d)
        self.assertEqual(collect.collect(wechat.sources(), {}, self.t)[1][0]["status"], "电脑上的同步停了 30 小时")
        common.save(self.d / "state/wechat.json", d | {"time": common.iso(self.t - dt.timedelta(days=8))})
        self.assertEqual(wechat.sources(), [])

    def test_seed(self):
        common.save(self.d / "wechat.json", dict(accounts=[dict(name="芯智讯", bid=11), dict(name="EETOP", bid=22)]))
        os.environ["WECHAT_MP_CSRF_TOKEN"] = "tok"
        routes = {"/api/sources": "[]", "/sources": "ok"}
        s = Server(routes)
        try:
            wechat.seed(s.url)
            self.assertEqual([(f["source"], f["name"], f["csrf"]) for f in s.forms], [("MP_WXS_11", "芯智讯", "tok"), ("MP_WXS_22", "EETOP", "tok")])
            routes["/api/sources"] = '[{"id": 1}]'
            wechat.seed(s.url)
            self.assertEqual(len(s.forms), 2)
        finally:
            s.close()
            os.environ.pop("WECHAT_MP_CSRF_TOKEN")


class Reports(unittest.TestCase):
    """GPU 周度研究报告：选材、数字和图表核对、引用换成参考来源、写出文件和索引、每周一份。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = reports.SITE
        reports.SITE = Path(self.tmp.name)
        iso = common.iso
        def ev(i, track, title, imp=3, gpu=""):
            return dict(id=f"e{i}", track=track, imp=imp, outlets=2, title=title, summary=f"{title}。份额达 40%。", points=["出货 12 万片。"], why="", gpu=gpu,
                        companies=[], tags=[], level="full", rumor=False, official=False, first=iso(T - dt.timedelta(hours=10 + i)), last=iso(T - dt.timedelta(hours=5 + i)),
                        sources=[dict(n="媒体甲", u=f"https://a.com/{i}", t=f"Title {i}", l="en", d=iso(T), k="media")], arts=[])
        E = [ev(i, "gpu", f"英伟达 GPU 消息 {i}", imp=4) for i in range(8)] + [ev(20 + i, "memory", f"HBM 消息 {i}", gpu="影响 GPU 供给") for i in range(7)]
        E += [ev(40 + i, "memory", f"NAND 消息 {i}") for i in range(9)]           # 和 GPU 无关的存储新闻，不算 GPU 话题
        self.st = fresh()
        self.st["events"] = {e["id"]: e for e in E}

    def tearDown(self):
        reports.SITE = self.old
        self.tmp.cleanup()

    @staticmethod
    def answer(user):
        q = "```mermaid\nquadrantChart\n    title 关注度与确定性\n    x-axis 确定性低 --> 确定性高\n    y-axis 关注度低 --> 关注度高\n    数据中心 GPU: [0.7, 0.9]\n    消费级: [0.4, 0.3]\n```"
        flow = "```mermaid\nflowchart LR\n    A[份额达 40%] --> B[出货 12 万片]\n```"
        bad_bar = "```mermaid\nxychart-beta\n    x-axis [甲, 乙]\n    bar [40, 77]\n```"                 # 77 没有依据
        bad_len = "```mermaid\nxychart-beta\n    x-axis [甲, 乙, 丙]\n    bar [40, 12]\n```"             # 横轴和数据个数对不上
        cut = "```mermaid\nflowchart LR\n    A[营收 321 亿美元] --> B[出货]"                              # 没写完的图
        return {"title": "英伟达加速出货[1]", "summary": "本期 GPU 出货增长，份额达 40% [1]。虚构的营收增长 77%。", "points": ["份额达 40% [1]", "利润增长 99% [2]"],
                "body": "## 执行摘要\n1. 份额达 40% [1][2]。另据估计营收 555 亿美元 [3]。\n\n| 细分方向 | 本期变化 | 关注度 | 确定性 | 判断 |\n| --- | --- | --- | --- | --- |\n"
                        "| 数据中心 GPU | 出货 12 万片 [1] | 高 | 中 | 需求强 |\n| 消费级 | 出货 88 万片 [2] | 中 | 中 | 未知 |\n\n" + q + "\n\n## 一、本期关键变化\n### 1. 出货\n"
                        "引用越界的编号要去掉 [99]。\n\n" + flow + "\n\n" + bad_bar + "\n\n" + bad_len + "\n\n## 二、产业链传导\n" + cut + "\n\n## 三、关键数据\n只收有依据的数字。"}

    def test_report(self):
        m = FakeLLM(self.answer)
        r = reports.make(self.st, m, T)
        self.assertEqual((r["c"], r["k"], r["t"], r["g"], r["tb"], r["e"]), ("dc", "gpu", "英伟达加速出货", 2, 1, 15))
        user = m.asked[0][2]
        self.assertIn("本周焦点：数据中心 GPU（", user)
        self.assertNotIn("【上期核心判断】", user)
        self.assertTrue(user.index("【数据中心 GPU】") < user.index("【GPU 供应链】"))      # 各话题都在，最热的在前
        self.assertNotIn("NAND", user)                                                    # 和 GPU 无关的存储新闻不要
        md = (reports.SITE / "data" / r["f"]).read_text()
        self.assertTrue(md.startswith("# GPU 周度研究报告_20261221\n\n## 执行摘要\n"))           # 标题下面直接是正文，没有说明段
        self.assertNotIn("AI", md)                                                         # 文件里不放 AI 说明（用户要求）
        self.assertIn('quadrantChart\n    title 关注度与确定性\n    x-axis "确定性低" --> "确定性高"', md)      # 中文补上双引号 Mermaid 才能画；象限图标题例外
        self.assertIn('    "数据中心 GPU": [0.7, 0.9]', md)
        self.assertIn("    A[份额达 40%] --> B[出货 12 万片]\n```", md)                      # 合格的图原样保留
        for gone in ("xychart-beta", "321 亿", "```mermaid\nflowchart LR\n    A[营收"):
            self.assertNotIn(gone, md)                                                    # 有无依据数字、语法不对、没写完的图都去掉
        self.assertEqual(md.count("```"), 4)
        self.assertIn("## 三、关键数据\n只收有依据的数字。", md)
        self.assertIn("引用越界的编号要去掉。", md)
        for gone in ("555 亿", "88 万片", "[99]", "[3]"):                     # 无依据的句子和表格行删掉；越界和随之删掉的引用不留
            self.assertNotIn(gone, md)
        self.assertIn("| 数据中心 GPU | 出货 12 万片<sup>[1]</sup> |", md)                      # 引用编号是上标
        self.assertIn("份额达 40%<sup>[1][2]</sup>。", md)
        self.assertRegex(md, r"\[1\] 英伟达 GPU 消息 \d+（2026-12-2\d，2 家报道）：\[媒体甲\]\(https://a\.com/\d+\)")
        self.assertEqual((r["s"], r["p"]), ("本期 GPU 出货增长，份额达 40%。", ["份额达 40%"]))
        self.assertEqual(m.cfg["timeout"], common.load(common.CONFIG / "settings.json")["timeout"])    # 放宽的超时用完就还原
        self.assertEqual([x["id"] for x in reports.index()], [r["id"]])
        # 每周一份；下一份会拿到上期的判断，用来说明是强化、维持还是修正
        for days, want in ((1, False), (6, False), (7, True)):
            self.assertEqual(reports.due(self.st, T + dt.timedelta(days=days)), want, days)
        for e in self.st["events"].values():                                              # 下一周的稿件
            e["first"], e["last"] = (common.iso(common.from_iso(e[k]) + dt.timedelta(days=7)) for k in ("first", "last"))
        m2 = FakeLLM(self.answer)
        reports.make(self.st, m2, T + dt.timedelta(days=7))
        self.assertIn("【上期核心判断】2026 年 12 月 21 日：英伟达加速出货\n- 份额达 40%", m2.asked[0][2])

    def test_bar_chart_starts_at_zero(self):
        out = reports._quote('xychart-beta\n    title 需求\n    x-axis [2026年, 2027年]\n    y-axis 万片\n    bar [120.4, 323.2]')
        self.assertEqual(out.splitlines()[1:4], ['    title "需求"', '    x-axis ["2026年", "2027年"]', '    y-axis "万片" 0 --> 362'])
        self.assertIn('    y-axis 0 --> 362', reports._quote('xychart-beta\n    x-axis [甲, 乙]\n    bar [120.4, 323.2]'))

    def test_nothing_to_write(self):
        m = FakeLLM()
        self.st["events"] = {k: v for k, v in self.st["events"].items() if v["track"] != "gpu"}       # 只剩 7 条 GPU 稿件，不够一份周报
        self.assertIsNone(reports.make(self.st, m, T))
        self.assertEqual(m.asked, [])


class AIForChips(unittest.TestCase):
    """AI for Chips：模型判断新事件，判断过的不再问；不用模型时按关键词；网站数据里带方向。"""

    def events(self):
        mk = lambda i, t, s="": dict(id=f"e{i}", title=t, summary=s, track="eda", imp=2, level="brief")
        return {e["id"]: e for e in (mk(1, "新思科技发布 AI 驱动的验证工具"), mk(2, "英伟达发布新一代 AI 加速器"), mk(3, "台积电用机器学习分析缺陷，良率提升"), mk(4, "旧事件", "早就判断过"),
                                                mk(5, "三星扩产 HBM", "新产线明年投产"))}

    def test_model(self):
        st = {"events": self.events()}
        st["events"]["e4"]["a4c"] = ""
        m = FakeLLM(lambda u: {"hits": [{"n": 1, "area": "design"}, {"n": 3, "area": "fab"}, {"n": 9, "area": "lab"}]})
        self.assertEqual(themes.tag(st, m), 2)
        self.assertEqual({k: e["a4c"] for k, e in st["events"].items()}, {"e1": "design", "e2": "", "e3": "fab", "e4": "", "e5": ""})
        self.assertNotIn("旧事件", m.asked[0][2])                                      # 判断过的不再问
        self.assertNotIn("三星扩产", m.asked[0][2])                                    # 连 AI 都没提的不问模型
        self.assertEqual(themes.tag(st, FakeLLM()), 0)
        st2 = {"events": self.events()}
        themes.tag(st2, FakeLLM(None))                                                   # 模型没答上：留到下一轮
        self.assertNotIn("a4c", st2["events"]["e1"])

    def test_rules_without_model(self):
        st, m = {"events": self.events()}, FakeLLM()
        m.on = False
        themes.tag(st, m)
        self.assertEqual([st["events"][k]["a4c"] for k in ("e1", "e2", "e3", "e5")], ["design", "", "fab", ""])
        self.assertEqual(themes.rule("Google DeepMind 用 AlphaChip 设计 TPU 布局"), "design")

    def test_site_data(self):
        with tempfile.TemporaryDirectory() as d:
            old, build.SITE = build.SITE, Path(d)
            try:
                st = fresh(art(1, "Synopsys launches AI-driven EDA for chip verification", outlet="a.com"))
                m = FakeLLM()
                m.on = False
                editor.write(st, m, editor.triage(st, m, T))
                themes.tag(st, m)
                build.build(st, T, {})
                ev = json.loads((Path(d) / "data/news.json").read_text())
                meta = json.loads((Path(d) / "data/meta.json").read_text())
                self.assertEqual((ev[0].get("a"), [a["id"] for a in meta["a4c"]]), ("design", ["design", "fab", "test", "lab"]))
            finally:
                build.SITE = old


    def test_prune_keeps_longer(self):
        st = fresh(*(art(i, f"t{i}", hours=24 * d) for i, d in ((1, 30), (2, 30), (3, 100), (4, 1))))
        st["events"] = {f"e{i}": dict(id=f"e{i}", arts=[f"a{i}"], last=common.iso(T - dt.timedelta(days=d)), a4c=a) for i, d, a in ((1, 30, "design"), (2, 30, ""), (3, 100, "fab"), (4, 1, ""))}
        for a in st["articles"].values():
            a["ev"] = "e" + a["id"][1:]
        editor.prune(st, T, 7, 90)
        self.assertEqual((sorted(st["events"]), sorted(st["articles"])), (["e1", "e4"], ["a1", "a4"]))      # 这一栏留 90 天，其他 7 天

    def test_old_events_in_own_file(self):
        with tempfile.TemporaryDirectory() as d:
            old, build.SITE = build.SITE, Path(d)
            try:
                st = fresh(art(1, "Synopsys launches AI-driven EDA for chip verification", outlet="a.com"),
                           art(2, "Cadence uses machine learning for chip placement and routing", outlet="b.com", hours=24 * 20),
                           art(3, "TSMC raises 3nm wafer prices for 2027", outlet="c.com"))
                m = FakeLLM()
                m.on = False
                editor.write(st, m, editor.triage(st, m, T, hours=24 * 30))
                themes.tag(st, m)
                build.build(st, T, {})
                read = lambda f: json.loads((Path(d) / "data" / f).read_text())
                self.assertEqual((sorted(e.get("a", "") for e in read("news.json")), [e["a"] for e in read("a4c.json")], read("meta.json")["a4c_n"]), (["", "design"], ["design"], 2))
            finally:
                build.SITE = old

    def test_backfill(self):
        posts = [dict(date_gmt=common.iso(T - dt.timedelta(days=d))[:-1], link=f"https://semiengineering.com/p{d}", title={"rendered": t}, excerpt={"rendered": f"<p>{x}</p>"})
                 for d, t, x in ((3, "Agentic AI Speeds Up RTL Verification", "Machine learning closes coverage for chip design teams."),
                                 (40, "AI-Driven OPC Cuts Mask Turnaround", "Deep learning lithography models for the fab."),
                                 (50, "3nm Capacity Tightens at Foundries", "Wafer prices rise as AI demand grows."),
                                 (200, "ML Placement For Old Nodes", "Machine learning placement for chip design."))]
        paper = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2612.00001</id><published>' + common.iso(T - dt.timedelta(days=10)) +
                 '</published><title>LLM Agents for Logic Synthesis</title><summary>We use large language models to tune logic synthesis.</summary>'
                 '<link href="http://arxiv.org/abs/2612.00001" rel="alternate"/></entry></feed>')
        asked = []
        def get(u, headers=None, timeout=15):
            asked.append(u)
            return (200, {"X-WP-TotalPages": "1"}, json.dumps(posts).encode()) if "wp-json" in u else (200, {}, paper.encode())
        srcs = [s for s in common.load(common.CONFIG / "sources.json") if s["id"] in ("semieng", themes.PAPERS)]
        saved = themes.http_get, themes.allowed, themes.PAUSE
        themes.http_get, themes.allowed, themes.PAUSE = get, lambda u: True, 0
        try:
            st, m = fresh(), FakeLLM()
            m.on = False
            self.assertEqual(themes.backfill(st, m, T, 90, srcs), 3)                    # 90 天以前的、不属于这一栏的都不收
            self.assertEqual(sorted(e["a4c"] for e in st["events"].values()), ["design", "design", "fab"])
            self.assertIn("after=" + (T - dt.timedelta(days=90)).strftime("%Y-%m-%dT%H"), asked[0])
            self.assertTrue(any("max_results=300" in u for u in asked))
            self.assertEqual(themes.backfill(st, m, T, 90, srcs), 0)                    # 再运行一次不会重复收
            m2 = FakeLLM(lambda u: {"hits": [{"n": 1, "area": "fab"}]})
            arts = [dict(id="x1", title="AI 光刻", excerpt=""), dict(id="x2", title="AI 布线", excerpt="")]
            self.assertEqual(themes._pick(arts, m2), {"x1": "fab"})                    # 用模型时逐篇判断
        finally:
            themes.http_get, themes.allowed, themes.PAUSE = saved


class Clustering(unittest.TestCase):
    def test_same_story_merges(self):
        filler = [art(100 + i, f"{w} announces unrelated product line {i} for market {w}", outlet=f"f{i}.com") for i, w in enumerate("alpha beta gamma delta omega sigma kappa lambda theta zeta".split())]
        a = [art(1, "Kioxia to acquire Toshiba SSD assembly plant in Philippines", outlet="a.com"), art(2, "Kioxia to Acquire Toshiba's Philippine SSD Assembly Plant", outlet="b.com"),
             art(3, "AMD Radeon RX 9050 low profile card launches in Japan", outlet="c.com")]
        g = cluster.cluster(a + filler)
        where = {x["id"]: i for i, c in enumerate(g) for x in c}
        self.assertEqual(where["a1"], where["a2"])
        self.assertNotEqual(where["a1"], where["a3"])


class Numbers(unittest.TestCase):
    def chk(self, zh, src):
        return numbers.unsupported(zh, src, {20, 21}, 2026)

    def test_supported(self):
        for zh, src in [("投资 226 亿美元，采用 2nm 制程", "TSMC to invest $22.6 billion with 2nm"), ("约 3645 亿日元（22.5 亿美元）", "約3645億円で買収へ 22億5000万米ドル"), ("突破 1 万亿美元", "첫 1조달러"),
                        ("1.2 万亿韩元", "1조 2000억원"), ("售价 1199 欧元", "por 1.199 euros"), ("RTX 5090 售价 1999 美元", "GeForce RTX 5090 at $1,999"), ("每月 5 万片", "50,000 wafers per month"),
                        ("12 月 21 日表决，2027 年生效", "House votes Monday"), ("融资 1.29 亿美元", "raising US$129m")]:
            self.assertEqual(self.chk(zh, src), [], zh)

    def test_unsupported(self):
        for zh, src in [("份额 55%", "share 40%"), ("HBM4E 量产", "HBM4 mass production"), ("内存 256GB", "192 GB memory"), ("融资 12.9 亿美元", "raising US$129m"), ("RTX 5070 发布", "RTX 5080 launched"), ("2035 年投产", "production in 2031")]:
            self.assertTrue(self.chk(zh, src), zh)

    def test_drop(self):
        self.assertEqual(numbers.drop_sentences("甲公司扩产。投资 99 亿美元。明年投产。", ["99 亿"]), "甲公司扩产。明年投产。")


class Editing(unittest.TestCase):
    def test_triage_and_write(self):
        st = fresh(art(1, "Samsung HBM share to hit 40% in 2027", outlet="a.com"), art(2, "삼성전자 내년 HBM 점유율 40%", outlet="b.kr", lang="ko"), art(3, "Best fishing chips rods", outlet="c.com"), art(4, "TSMC says capex rises", outlet="d.com"))

        def tri(user):
            ids = {line.split("|")[3][:9]: int(line.split("|")[0]) for line in user.split("【新条目】\n")[1].splitlines()}
            pick = lambda s: next(v for k, v in ids.items() if k.startswith(s))
            return {"events": [{"c": [pick("Samsung"), pick("삼성")], "into": "", "track": "memory", "imp": 3, "rumor": False}, {"c": [pick("TSMC")], "into": "nope", "track": "foundry", "imp": 2, "rumor": False}], "drop": [pick("Best")]}
        ev = lambda title, summary, **kw: dict(n=1, title=title, summary=summary, companies=["三星"], **kw)
        full = lambda s: {"events": [ev("三星 HBM 份额 2027 年将达 40%！", s, points=["份额 40%。", "营收 77 亿美元。"], why="", gpu="", tags=["HBM"], imp=3)]}
        m = FakeLLM(tri, full("份额达 40%。出货增长 66%。"), full("份额达 40%。出货增长 66%。"), {"events": [ev("台积电提高资本支出", "")]})
        touched = editor.triage(st, m, T)
        self.assertEqual(len(st["events"]), 2)
        self.assertEqual(st["articles"]["a3"].get("drop"), 1)
        editor.write(st, m, touched)
        e = next(x for x in st["events"].values() if x["track"] == "memory")
        self.assertEqual((e["outlets"], e["confidence"], e["title"]), (2, "two", "三星 HBM 份额 2027 年将达 40%"))
        self.assertEqual(e["summary"], "份额达 40%。")          # 66% 查无依据，重写后仍在，删去该句
        self.assertEqual(e["points"], ["份额 40%。"])
        self.assertEqual(e["companies"], ["samsung"])
        self.assertIn("订正", m.asked[2][0])

    def test_model_forgets(self):
        """模型漏掉的条目不能凭空消失：第一次留到下一轮，第二次按规则归档。"""
        st = fresh(art(1, "Nvidia launches a GPU", outlet="a.com"))
        nothing = {"events": [], "drop": []}
        editor.triage(st, FakeLLM(nothing), T)
        self.assertEqual(st["events"], {})
        editor.triage(st, FakeLLM(nothing), T)
        self.assertEqual(len(st["events"]), 1)

    def test_no_model(self):
        st = fresh(art(1, "Nvidia launches a GPU", "Nvidia said on Monday.", outlet="a.com"))
        m = FakeLLM()
        m.on = False
        editor.write(st, m, editor.triage(st, m, T))
        e = next(iter(st["events"].values()))
        self.assertEqual((e["title"], e["level"]), ("Nvidia launches a GPU", "raw"))
        self.assertFalse(editor.make_digest(st, m, T)["ai"])

    def test_followup_joins_event(self):
        st = fresh(art(1, "Kioxia to acquire Toshiba SSD plant in Philippines", outlet="a.com"))
        m = FakeLLM()
        m.on = False
        editor.triage(st, m, T)
        st["articles"]["a2"] = art(2, "Kioxia to acquire Toshiba SSD plant in Philippines", outlet="b.com", hours=0.5)
        editor.triage(st, m, T)
        self.assertEqual(len(st["events"]), 1)
        self.assertEqual(next(iter(st["events"].values()))["outlets"], 2)

    def test_rewrite_builds_on_previous_version(self):
        """报道变多后重写：旧稿要交给模型，旧稿里核对过的数字仍算有依据；原文摘录此时只剩短句。"""
        st = fresh(art(1, "TSMC to build Texas fab", "Capex is about $22.6 billion.", outlet="a.com"))
        out = lambda s: {"events": [dict(n=1, title="台积电将在得州建厂", summary=s, points=[], companies=["台积电"], why="", gpu="", tags=[], imp=3)]}
        tri = lambda into: {"events": [{"c": [1], "into": into, "track": "foundry", "imp": 3, "rumor": False}], "drop": []}
        m = FakeLLM(tri(""), out("资本支出约 226 亿美元。"))
        editor.write(st, m, editor.triage(st, m, T))
        eid = next(iter(st["events"]))
        st["articles"]["a1"]["excerpt"] = ""
        for i in (2, 3):
            st["articles"][f"a{i}"] = art(i, ["", "", "TSMC picks Brazos County", "Texas welcomes chipmaker"][i], outlet=f"{i}.com", hours=0.5)
        two = {"events": [{"c": [1, 2], "into": eid, "track": "foundry", "imp": 3, "rumor": False}], "drop": []}
        m = FakeLLM(two, out("资本支出约 226 亿美元，选址布拉索斯郡。"))
        editor.write(st, m, editor.triage(st, m, T))
        self.assertIn("上一版稿件：台积电将在得州建厂", m.asked[1][2])
        self.assertEqual(st["events"][eid]["summary"], "资本支出约 226 亿美元，选址布拉索斯郡。")
        self.assertEqual(len(m.asked), 2)          # 旧数字没有被误判为无依据，不需要重写

    def test_store_keeps_only_short_excerpts(self):
        import run
        st = fresh(*(art(i, "Nvidia GPU", "x" * 900, ev=e, **k) for i, e, k in ((1, "w", {}), (2, "r", {}), (3, None, {"drop": 1}))))
        st["events"] = {"w": {"level": "full"}, "r": {"level": "raw"}}
        run._slim(st)
        self.assertEqual([len(st["articles"][f"a{i}"]["excerpt"]) for i in (1, 2, 3)], [200, 700, 0])

    def test_digest_keeps_known_ids(self):
        st = fresh(art(1, "Nvidia launches a GPU", outlet="a.com"))
        m = FakeLLM()
        m.on = False
        editor.write(st, m, editor.triage(st, m, T))
        eid = next(iter(st["events"]))
        d = editor.make_digest(st, FakeLLM({"headline": "英伟达发布 GPU", "lede": "事实。金额 88 亿美元。", "gpu": "", "bullets": [{"label": "a", "text": "b", "ids": [eid, "e9999-x"]}, {"label": "c", "text": "d", "ids": ["zz"]}], "watch": [{"text": "x", "id": "zz"}]}), T)
        self.assertEqual((d["bullets"], d["watch"], d["lede"]), ([{"label": "a", "text": "b", "ids": [eid]}], [], "事实。"))

    def test_digest_survives_a_model_outage(self):
        """模型额度用完时，不能用标题清单盖掉几小时前写好的导读；超过一天才换。"""
        import run
        st = fresh(art(1, "Nvidia launches a GPU", outlet="a.com"))
        m = FakeLLM()
        m.on = False
        editor.write(st, m, editor.triage(st, m, T))
        run.renew_digest(st, m, T)
        self.assertFalse(st["digest"]["ai"])                                     # 从来没有导读：清单也比没有强
        good = {"time": common.iso(T - dt.timedelta(hours=7)), "headline": "写好的导读", "ai": True}
        for hours, kept in ((7, True), (25, False)):
            st["digest"] = good | {"time": common.iso(T - dt.timedelta(hours=hours))}
            run.renew_digest(st, m, T)
            self.assertEqual(st["digest"]["ai"], kept)

    def test_prune(self):
        st = fresh(art(1, "Nvidia launches a GPU", hours=24 * 9), art(2, "AMD launches a GPU"))
        m = FakeLLM()
        m.on = False
        st["events"]["old"] = dict(id="old", arts=["a1"], last=st["articles"]["a1"]["time"])
        st["articles"]["a1"]["ev"] = "old"
        editor.prune(st, T, 7)
        self.assertEqual((list(st["events"]), list(st["articles"])), ([], ["a2"]))


class Meta(unittest.TestCase):
    """正文不能谈论“摘要没写”这类编辑部内部的话。"""

    def test_clause_removed(self):
        f = editor._strip_meta
        self.assertEqual(f("量产后有望增加 AI 芯片的封测供应能力，但报道未提及具体客户。"), "量产后有望增加 AI 芯片的封测供应能力。")
        self.assertEqual(f("据 MoneyDJ 报道，销售额为历史第二高。报道摘要未列出具体统计月份。"), "据 MoneyDJ 报道，销售额为历史第二高。")
        self.assertEqual(f("据《韩国经济》12 月 21 日报道，报道摘要未说明型号。"), "")
        self.assertEqual(f("报道标题称，芯片融资收紧。"), "")

    def test_normal_text_kept(self):
        for s in ("论文摘要称，新结构的能效提高 2 倍。", "英伟达未披露具体客户。", "双方没有透露交易金额，但预计明年完成。"):
            self.assertEqual(editor._strip_meta(s), s)


class Site(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as d:
            old, build.SITE = build.SITE, Path(d)
            try:
                st = fresh(art(1, "Nvidia launches <script>alert(1)</script> GPU", "Text & more", outlet="a.com"))
                m = FakeLLM()
                m.on = False
                editor.write(st, m, editor.triage(st, m, T))
                st["digest"] = editor.make_digest(st, m, T)
                build.build(st, T, {})
                ev = json.loads((Path(d) / "data/news.json").read_text())
                meta = json.loads((Path(d) / "data/meta.json").read_text())
                self.assertEqual((len(ev), meta["days"], len(meta["tracks"])), (1, ["2026-12-21"], 15))
                import xml.etree.ElementTree as ET
                ET.parse(Path(d) / "feed.xml")                  # RSS 必须是合法 XML
                self.assertNotIn("<script>", (Path(d) / "feed.xml").read_text())
            finally:
                build.SITE = old


class Api(unittest.TestCase):
    """官方 SDK 的请求格式：用假的 anthropic 模块检查参数，不真的联网。"""

    def run_with(self, stop, text, model="claude-opus-5-5"):
        import types
        box = {}

        class Stream:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get_final_message(self):
                u = types.SimpleNamespace(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=0)
                return types.SimpleNamespace(usage=u, stop_reason=stop, content=[types.SimpleNamespace(type="thinking"), types.SimpleNamespace(type="text", text=text)])

        def stream(**kw):
            box.update(kw)
            return Stream()
        err = type("APIError", (Exception,), {})
        mod = types.SimpleNamespace(APIError=err, AuthenticationError=type("A", (err,), {}), PermissionDeniedError=type("P", (err,), {}), NotFoundError=type("N", (err,), {}), BadRequestError=type("B", (err,), {}),
                                    Anthropic=lambda **k: types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(stream=stream))))
        old = sys.modules.get("anthropic")
        sys.modules["anthropic"] = mod
        try:
            m = llm.LLM(common.load(common.CONFIG / "settings.json") | {"backend": "api", "model": model})
            m.backend = "api"
            data, err_, fatal = m._ask_api("sys", "user", {"type": "object"}, "low", 1000)
        finally:
            sys.modules.pop("anthropic") if old is None else sys.modules.__setitem__("anthropic", old)
        return box, data, err_, m

    def test_request(self):
        kw, data, _, m = self.run_with("end_turn", '{"a": 1}')
        self.assertEqual(data, {"a": 1})
        self.assertEqual((kw["model"], kw["fallbacks"], kw["output_config"]["format"]["type"], kw["output_config"]["effort"]), ("claude-opus-5-5", "default", "json_schema", "low"))
        for k in ("temperature", "thinking", "tool_choice"):
            self.assertNotIn(k, kw)
        self.assertAlmostEqual(m.cost, (1000 * 4 + 100 * 20) / 1e6)

    def test_haiku_has_no_fallback(self):
        kw, *_ = self.run_with("end_turn", "{}", "claude-haiku-5-5")
        self.assertNotIn("fallbacks", kw)

    def test_refusal_and_cutoff(self):
        for stop in ("refusal", "max_tokens"):
            self.assertIsNone(self.run_with(stop, '{"a": 1}')[1])


if __name__ == "__main__":
    unittest.main()
