"""公共工具：路径、JSON 读写、时间、文本归一化、网址归一化。只用标准库。"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
STATE = Path(os.environ.get("CHIP_STATE_DIR") or ROOT / "state")
SITE = Path(os.environ.get("CHIP_SITE_DIR") or ROOT / "site")

UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (compatible; ChipNewsAgent/1.0; RSS reader)"


def log(*a) -> None:
    print(dt.datetime.now(BJT).strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save(path, data, *, lines: bool = False) -> None:
    """先写临时文件再替换，中途失败不会留下半截数据。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1 if lines else None, separators=None if lines else (",", ":"))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- 时间

def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def iso(d: dt.datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


_ISO = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?")
_US = re.compile(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4}) (\d{1,2}):(\d{2})\s*([ap]m)", re.I)
_MON = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def _tz(s: str) -> dt.timezone:
    sign = -1 if s[0] == "-" else 1
    return dt.timezone(sign * dt.timedelta(hours=int(s[1:3]), minutes=int(s[-2:])))


def parse_date(s: str, tz: str | None = None) -> dt.datetime | None:
    """解析各家 RSS 五花八门的日期。tz 给定时，忽略原文时区（用于把本地时间错标成 GMT 的源）。"""
    s = re.sub(r"\s+", " ", (s or "").strip())
    if not s:
        return None
    out = None
    m = _ISO.match(s)
    if m:
        y, mo, d, h, mi, se, z = m.groups()
        try:
            out = dt.datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(se or 0),
                              tzinfo=_tz(z) if z and z != "Z" else UTC)
        except ValueError:
            return None
    if out is None and (m := _US.match(s)):
        mon, d, y, h, mi, ap = m.groups()
        hour = int(h) % 12 + (12 if ap.lower() == "pm" else 0)
        out = dt.datetime(int(y), _MON[mon.lower()], int(d), hour, int(mi), tzinfo=UTC)
    if out is None:
        fixed = re.sub(r"([+-]\d{2}):(\d{2})$", r"\1\2", re.sub(r"^([A-Z][a-z]{2}),(?=\d)", r"\1, ", s))
        try:
            out = email.utils.parsedate_to_datetime(fixed)
        except (TypeError, ValueError, IndexError):
            return None
        if out.tzinfo is None:
            out = out.replace(tzinfo=UTC)
    if tz:
        out = out.replace(tzinfo=_tz(tz))
    return out.astimezone(UTC)


# ---------------------------------------------------------------- 文本

_T2S = {ord(k): v for k, v in (load(CONFIG / "t2s.json") or {}).items()}


def norm(s: str) -> str:
    """比对用：全角转半角、繁转简、小写、压缩空白。"""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "").translate(_T2S)).strip().lower()


def norm_keep_case(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "").translate(_T2S)).strip()


_BOILER = re.compile(
    r"(The post .{3,200}? (?:first )?appeared first on .{2,60}$|Read (?:the )?(?:full|more|entire).{0,40}$|Continue reading.{0,60}$"
    r"|\[…\]|\[\.\.\.\]|\[&#8230;\]|阅读全文.{0,10}$|查看全文.{0,10}$|点击查看.{0,20}$|文章来源.{0,30}$)", re.S)


def strip_html(s: str, limit: int = 0) -> str:
    s = re.sub(r"(?is)<(script|style|figure|figcaption)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<(?:br|/p|/div|/li|/h\d|/tr)[^>]*>", " ", s)
    s = html.unescape(html.unescape(re.sub(r"<[^>]+>", "", s)))
    s = re.sub(r"[\u200b\u200e\u200f\ufeff\u00ad]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = _BOILER.sub("", s).strip()
    if limit and len(s) > limit:
        cut = s[:limit]
        stop = max(cut.rfind(p) for p in ("。", ". ", "！", "？", "다. ", "! ", "? "))
        s = cut[: stop + 1].strip() if stop > limit * 0.6 else cut.rstrip() + "…"
    return s


# ---------------------------------------------------------------- 网址

_TRACK = re.compile(r"^(utm_\w+|fbclid|gclid|cmpid|cmp|ref|ref_src|refsrc|partner|emc|mod|syn-\w+|at_\w+|smid|taid|srnd|source|feed\w*|rss\w*|xtor|mc_\w+|__twitter\w*|spm|share\w*|from)$", re.I)


def canonical(url: str) -> str:
    """去掉跟踪参数，仅用于去重；展示时仍用原链接。"""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACK.match(k)]
    return urlunsplit(("https", host, p.path.rstrip("/") or "/", urlencode(sorted(q)), ""))


_SLD = {"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne", "go"}


def outlet(url: str) -> str:
    """同一家媒体的不同子域算一家，用来数“几家在报道”。"""
    parts = (urlsplit(url).hostname or "").lower().split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    return ".".join(parts[-3:] if parts[-2] in _SLD and len(parts[-1]) == 2 else parts[-2:])


def digest(s: str, n: int = 12) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:n]
