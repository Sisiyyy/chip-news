"""联网的公共部分：请求、解码、robots.txt。"""
from __future__ import annotations

import gzip
import re
import urllib.error
import urllib.request
import urllib.robotparser
import zlib
from urllib.parse import urlsplit

from .common import UA

MAX_BYTES = 8_000_000


def http_get(url: str, headers: dict | None = None, timeout: int = 15, bearer: str = "") -> tuple[int, dict, bytes]:
    h = {"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5",
         "Accept-Language": "en,zh-CN;q=0.8,zh;q=0.7,ja;q=0.6,ko;q=0.5", "Accept-Encoding": "gzip, deflate", **(headers or {})}
    req = urllib.request.Request(url, headers=h)
    if bearer:
        req.add_unredirected_header("Authorization", "Bearer " + bearer)      # 万一被跳转到别处，密钥不会跟过去
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(MAX_BYTES)
        enc = (r.headers.get("Content-Encoding") or "").lower()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        elif enc == "deflate":
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -15)
        return r.status, dict(r.headers), raw


def get_html(url: str, timeout: int = 10) -> str:
    """取网页并按页面声明的编码解码；不是网页时返回空串。"""
    _, hd, raw = http_get(url, {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.8"}, timeout)
    ct = next((v for k, v in hd.items() if k.lower() == "content-type"), "")
    if ct and not re.search(r"html|xml", ct):
        return ""
    m = re.search(r"charset=([\w-]+)", ct) or re.search(r'charset=["\']?([\w-]+)', raw[:3000].decode("latin-1"))
    enc = (m.group(1) if m else "utf-8").lower()
    try:
        return raw.decode("gb18030" if enc in ("gb2312", "gbk") else enc, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


_ROBOTS: dict[str, urllib.robotparser.RobotFileParser] = {}


def allowed(url: str) -> bool:
    """网站的 robots.txt 是否允许本程序读这个网址。"""
    p = urlsplit(url)
    host = f"{p.scheme}://{p.netloc}"
    if host not in _ROBOTS:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(http_get(host + "/robots.txt", {"Accept": "text/plain,*/*"}, 8)[2].decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            rp.disallow_all = e.code in (401, 403)
            rp.allow_all = not rp.disallow_all
            e.close()
        except Exception:
            return False             # 读不到规则就当作不允许，下次再问
        _ROBOTS[host] = rp
    return _ROBOTS[host].can_fetch(UA, url)
