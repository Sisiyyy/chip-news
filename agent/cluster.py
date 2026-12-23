"""第 2 步 初步归并：把明显是同一件事的报道先并到一起，减少后面交给模型的条数。

这里只求“并得准”，不求“并得全”：跨语言、换了说法的同一事件，留给编辑步骤里的模型去并。
做法是 TF-IDF 余弦相似度，标题权重高，公司、产品型号、数字单独成词。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from .common import from_iso, norm

THRESHOLD = 0.41
WINDOW_H = 60

_STOP = set("""the a an of to in on for and or with by at from as is are be has have will its it this that new up out after over amid says said say more than into about how why what who when
your you we our their his her he she they not no but may can could would should now first just get gets all one two via per vs off under also been was were do does did if so than then
der die das und mit für von im den dem ein eine auf ist nicht sich des zu auch bei aus als an wie noch nur neue neuen
el la los las de del en y con para por un una que se su al lo más es como sus sobre ya o a e
le les des du et est dans pour sur une au aux avec son ses plus par qui ce cette pas
il di che per non dei della nel con una gli sono più
и в на с по для из от что как не за это его к у до при уже будет
w z na do i się nie jest od dla po o ze jak to
ve bir bu için ile da de çok olarak yeni
os as dos das em no na um uma ao pelo pela mais""".split())

_JOSA = re.compile(r"(?:에서는|에서|으로|에게|까지|부터|이라|라고|이다|한다|했다|하는|하고|에는|은|는|이|가|을|를|의|에|로|와|과|도|만)$")
_PROD = re.compile(r"\b(rtx|gtx|rx|arc|mi|ddr|lpddr|gddr|hbm|zen|core|ryzen|ultra|snapdragon|dimensity|exynos|ascend|kirin|tpu|dlss|fsr|xess|z|b|x|n|a)[ -]?(\d{1,4}\w{0,3})\b")
_WORD = re.compile(r"[a-z0-9à-öø-ÿа-яёğışçąćęłńóśźż][\w.+-]*[a-z0-9à-öø-ÿа-яёğışçąćęłńóśźż+]|\d", re.I)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]+")
_HAN = re.compile(r"[\uac00-\ud7af]+")


def tokens(text: str) -> list[str]:
    t = norm(text)
    out = []
    for a, b in _PROD.findall(t):
        out.append("#" + a + b)
    for w in _WORD.findall(t):
        w = w.strip(".-+") if not w.isdigit() else w
        if w and w not in _STOP and not (len(w) == 1 and not w.isdigit()):
            out.append(w[:-2] if w.endswith("'s") else w)
    for run in _CJK.findall(t):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    for run in _HAN.findall(t):
        w = _JOSA.sub("", run)
        out.append(w if len(w) > 1 else run)
    return out


def _vec(a: dict) -> Counter:
    c = Counter()
    for tok in tokens(a["title"]):
        c[tok] += 3
    for tok in tokens(a["excerpt"][:260]):
        c[tok] += 1
    for co in a["co"][:4]:
        c["@" + co] += 2
    return c


def cluster(arts: list[dict], threshold: float = THRESHOLD) -> list[list[dict]]:
    """按时间顺序逐篇归入最相似的簇（与簇中心比较，避免连环误并）。返回簇列表，簇内按时间排序。"""
    arts = sorted(arts, key=lambda a: a["time"])
    raw = [_vec(a) for a in arts]
    df = Counter(k for v in raw for k in v)
    n = len(arts) or 1
    vecs = []
    for v in raw:
        w = {k: (1 + math.log(c)) * math.log(1 + n / df[k]) for k, c in v.items()}
        z = math.sqrt(sum(x * x for x in w.values())) or 1.0
        vecs.append({k: x / z for k, x in w.items()})

    groups: list[dict] = []
    index: dict[str, set[int]] = defaultdict(set)
    for i, (a, v) in enumerate(zip(arts, vecs)):
        t = from_iso(a["time"]).timestamp()
        top = sorted(v, key=v.get, reverse=True)[:14]
        cand = Counter(g for k in top for g in index.get(k, ()))
        best, score = None, threshold
        for g, _ in cand.most_common(40):
            G = groups[g]
            if t - G["t"] > WINDOW_H * 3600:
                continue
            c, z = G["c"], G["z"]
            s = sum(x * c.get(k, 0.0) for k, x in v.items()) / z
            if s >= score:
                best, score = g, s
        if best is None:
            best = len(groups)
            groups.append({"m": [], "c": {}, "z": 1.0, "t": t})
        G = groups[best]
        G["m"].append(i)
        G["t"] = max(G["t"], t)
        for k, x in v.items():
            G["c"][k] = G["c"].get(k, 0.0) + x
        G["z"] = math.sqrt(sum(x * x for x in G["c"].values())) or 1.0
        for k in top:
            index[k].add(best)
    return [[arts[i] for i in G["m"]] for G in groups]
