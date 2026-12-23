"""词表：判断一条新闻是不是芯片新闻、涉及哪些公司、属于哪个赛道。覆盖十余种语言。"""
from __future__ import annotations

import re

from .common import CONFIG, load, norm, norm_keep_case

WATCH = load(CONFIG / "watch.json")
TRACKS = {t["id"]: t for t in WATCH["tracks"]}
COMPANIES = WATCH["companies"]

_CJK = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"


def _wrap(alt: str) -> str:
    return rf"(?<![A-Za-z0-9])(?:{alt})(?![A-Za-z0-9])"


# ---------------------------------------------------------------- 芯片相关性

# 拉丁字母语言（大小写不敏感）
_LATIN = _wrap(
    r"gpus?|gpgpu|jensen huang\w*|lisa su|nvidi\w{1,4}|hua hong|litograf\w*|fc-?bga|abf substrates?|chip-?hersteller|graphics cards?|graphics processors?|geforce|radeon|rtx|gtx ?\d{3,4}|rx ?[5-9]\d{3}(?: ?xtx?| ?gre)?|arc (?:pro )?b\d{2,3}|nvidia|nvda"
    r"|tsmc|asml|semiconductors?|semis|chipmakers?|chipmaking|chip-?making|chiplets?|microchips?|chipsets?|ai chips?|chips?"
    r"|hbm\d?e?|hbm4e|d-?ram|nand|ssds?|ddr[4-6]|gddr\d\w?|lpddr\d\w?|wafers?|foundry|foundries|euv|high-na|cowos(?:-\w)?|lithography|photoresists?|photomasks?"
    r"|risc-v|tpus?|trainium ?\d?|inferentia|mtia|maia ?\d{3}|asics?|ai accelerators?|accelerators?|npus?|sk ?-?hynix|micron|broadcom|qualcomm|marvell|mediatek"
    r"|cambricon|moore threads|metax|biren|enflame|iluvatar|hygon|kunlunxin|ascend ?\d{3}\w?|coreweave|nebius|cerebras|groq|tenstorrent|sambanova|megaspeed|supermicro"
    r"|export controls?|export curbs?|entity list|chips act|chip security act|silicon photonics|co-packaged optics|synopsys|ryzen|epyc|xeon|threadripper|core ultra|snapdragon|exynos|dimensity"
    r"|instinct|mi[345]\d{2}\w?|cuda|rocm|blackwell|vera rubin|rubin|feynman|gaudi ?\d?|jaguar shores|crescent island|nova lake|panther lake|diamond rapids|clearwater forest|zen ?[5-7]|18a(?:-p)?|14a|gate-all-around|backside power"
    r"|silicon carbide|gallium nitride|amkor|kioxia|sandisk|ymtc|cxmt|smic|rapidus|applied materials|lam research|tokyo electron|advantest|teradyne|infineon|renesas|stmicro\w*|onsemi|wolfspeed|globalfoundries"
    r"|processors?|memory (?:chips?|prices?|makers?|shortage|market|supercycle)|compute (?:capacity|shortage|crunch)|ai (?:infrastructure|servers?|data ?cent(?:er|re)s?|factory|factories|compute)|data ?cent(?:er|re)s?|custom silicon|ai silicon|system-on-chips?"
    r"|mosfets?|igbts?|fpgas?|tape-?outs?|transistors?|\d{1,2} ?nm|nvlink|infiniband|dlss|fsr ?\d|xess"
    # 德 法 西 意 葡 俄 波 土 荷 北欧
    r"|halbleiter\w*|grafikkarten?|grafikchips?|grafikspeicher|chip\w*|speicherchips?|prozessor\w*|semi-?conducteurs?|puces?|cartes? graphiques?|processeurs?|semiconductores|tarjetas? gr[áa]ficas?|procesador\w*"
    r"|semiconduttor[ei]|sched[ae] (?:video|grafic\w+)|semicondutor(?:es)?|placas? de v[ií]deo|полупроводник\w*|видеокарт\w*|чип\w*|микросхем\w*|кремниев\w* пластин\w*|литограф\w*|процессор\w*|памят\w* (?:dram|hbm|ddr\d)"
    r"|półprzewodnik\w*|kart[ayę]? graficzn\w*|procesor\w*|yar[ıi] iletken\w*|ekran kart\w*|çip\w*|halfgeleider\w*|videokaart\w*|halvledar\w*|grafikkort\w*|puolijohde\w*|näytönohja\w*")

# 必须区分大小写的缩写
_CASED = _wrap(r"AMD|Intel|INTC|SiC|GaN|GAA|CPO|EDA|UMC|NXP|KLA|ASE|TSM|Arm|ARM|SoC|CPU|HPC")

# 中日韩（先繁转简、转小写）
_ASIA = (
    r"芯片|晶片|半导体|黄仁勋|苏姿丰|魏哲家|芯粒|英特尔|超微|智邦|晶圆|光刻|英伟达|辉达|显卡|显示卡|绘图卡|显存|存储芯片|存储器|记忆体|内存条|内存价格|内存涨价|内存芯片|闪存|快闪记忆|台积电|台积|中芯国际|寒武纪|昇腾|升腾|海思|摩尔线程|沐曦|壁仞|燧原|天数智芯|海光信息|昆仑芯|平头哥"
    r"|阿斯麦|艾司摩尔|先进封装|封测|封装测试|智算|算力|出口管制|联发科|高通|骁龙|天玑|锐龙|酷睿|至强|霄龙|流片|制程|碳化硅|氮化镓|功率器件|ic设计|ic载板|载板|光模块|光模组|硅光|矽光|美光|海力士|铠侠|长鑫|长江存储|华虹|联电|世界先进|力积电|日月光"
    r"|力成|京元电|欣兴|信骅|世芯|创意电子|应用材料|应材|东京电子|东京威力|泛林|科磊|北方华创|中微公司|盛美|拓荆|长电科技|通富微电|兆易创新|豪威|紫光展锐|瑞芯微|龙芯|兆芯|处理器|集成电路|积体电路|光刻胶|光阻|硅片|硅晶圆|矽晶圆|靶材|掩膜|光罩|车规|台达电|散热|ai服务器|ai伺服器|光引擎|光互连|光互联|光芯片|超节点|磷化铟|硅环|电子特气"
    r"|チップ|ウエハ|ウェハ|露光|グラボ|グラフィックス|ビデオカード|エヌビディア|キオクシア|ルネサス|ラピダス|ソシオネクスト|メモリー?(?:価格|不足|半导体|高騰|市場)|ファウンドリ|アドバンテスト|レゾナック|イビデン|インテル|クアルコム|マイクロン|プロセッサ|トランジスタ|パワー半导体"
    r"|반도체|칩셋|칩렛|칩스|ai ?칩|파운드리|웨이퍼|엔비디아|하이닉스|d램|낸드|그래픽카드|노광|패키징|수출 ?통제|팹리스|마이크론|인텔|퀄컴|브로드컴|리벨리온|퓨리오사|딥엑스|유리기판|프로세서|hbm")

# 弱词：单独出现时多半只是“某设备用了某颗芯片”或泛泛的数据中心话题
RE_WEAK = re.compile(r"^(?:ssds?|processors?|prozessor\w*|procesador\w*|procesor\w*|processeurs?|процессор\w*|chipsets?|snapdragon|exynos|dimensity|core ultra|ryzen|threadripper|xeon|epyc|soc|cpu|hpc|data ?cent(?:er|re)s?|accelerators?|ddr[4-6]"
                     r"|qualcomm|mediatek|处理器|骁龙|天玑|酷睿|锐龙|联发科|高通|散热|车规|プロセッサ|프로세서|칩셋|闪存|内存条)$", re.I)
# 整机、手机、外设等消费电子稿件的标志
RE_GADGET = re.compile(r"\b(?:smartphones?|phones?|tablets?|laptops?|notebooks?|mini ?pcs?|chromebooks?|handhelds?|keyboards?|mouse|earbuds|headphones?|headsets?|monitors?|tvs?|chargers?|power ?banks?|cases?|routers?|cameras?|watch(?:es)?|smartwatch\w*|drones?|celular\w*|port[áa]til\w*|ordinateurs? portables?|gehäuse|netzteil|tastatur|laptop\w*|смартфон\w*|ноутбук\w*|планшет\w*|telefon\w*)\b"
                       r"|手机|平板|笔记本|游戏本|轻薄本|迷你主机|掌机|键盘|鼠标|耳机|显示器|电视|充电宝|充电器|机箱|电源|路由器|手表|开售|预售|预热|スマホ|スマートフォン|ノートpc|タブレット|ケース|スマートウォッチ|스마트폰|노트북|태블릿", re.I)

RE_LATIN = re.compile(_LATIN, re.I)
RE_CASED = re.compile(_CASED)
RE_ASIA = re.compile(_ASIA)

# 促销、导购、纯游戏等噪音
RE_DEAL = re.compile(
    r"\bdeals?\b|\d+ ?% off|\boff at\b|save (?:over |up to )?[\$£€]|discount|\bcoupon|black friday|cyber monday|prime day|gift guide|giveaway|sweepstakes|lowest price|best (?:cheap|budget) .* deals|advent calendar"
    r"|到手价|券后|立减|满减|包邮|秒杀|百亿补贴|国补后|元起$|限时特惠|买\d件|怡浓|お買い得|特価|割引|セール|schnäppchen|gutschein|im angebot|bon plan|soldes|en promo|\brebaja|chollo|\boferta|offerta|sconto|desconto|promoção|скидк|indirim|promocj|특가|할인|핫딜", re.I)
# 个股推荐、标题党式荐股稿：不是新闻
RE_TIP = re.compile(r"\b(?:stocks?|shares?|etfs?|nvda|nvidia|amd|micron|intel|broadcom)\b.{0,60}\b(?:to buy|buy (?:now|hand)|should you|better buy|worth (?:over )?\$|history says|prediction|millionaire|no-brainer|once-in-a|opportunity of a lifetime|will determine|things (?:that|to know)|here'?s (?:why|what))\b"
                    r"|^(?:history says|prediction|should you|better|\d+ (?:things|reasons|top|best|ai stocks|stocks|growth stocks|magnificent))\b.{0,80}\b(?:stocks?|buy|2027|2030)\b|\((?:rating (?:up|down)grade|technical analysis)\)|(?:rating (?:up|down)grade)", re.I)
RE_FALSE_CHIP = re.compile(r"blue[- ]chips?|chocolate chips?|potato chips?|chips? (?:in|away) |bargaining chips?|chip shot|fish and chips|poker chips?|tortilla|chip and pin|chipotle|wood chips?|cow chips?|chip gaines|薯片|ポテトチップ|カジノチップ", re.I)


def _hits(raw: str) -> set[str]:
    low = RE_FALSE_CHIP.sub(" ", raw.lower())
    return ({m.group(0) for m in RE_LATIN.finditer(low)} | {m.group(0) for m in RE_ASIA.finditer(low)}
            | {m.group(0).lower() for m in RE_CASED.finditer(raw)})


def relevance(title: str, excerpt: str, core: bool, wide: bool = False) -> int:
    """≥3 视为芯片新闻。标题命中权重高；正文要命中多个不同的词才算。wide=True 的源本身只写芯片，默认放行。"""
    t, e = norm_keep_case(title), norm_keep_case(excerpt[:700])
    th, eh = _hits(t), _hits(e)
    strong = {h for h in th if not RE_WEAK.match(h)}
    score = min(3 * len(strong), 9) + min(len(th - strong), 2) * 1.5 + min(len(eh - th), 3)
    if core and (th or eh):
        score += 2
    if wide:
        score += 3
    if RE_GADGET.search(t):
        score -= 1 if strong else 3
    if RE_DEAL.search(title) or RE_TIP.search(title):
        score -= 8
    return int(score)


# ---------------------------------------------------------------- 公司识别

def _compile():
    cased, plain = [], []
    for cid, c in COMPANIES.items():
        for a in c["alias"] + [c["zh"], c["en"]]:
            if a.startswith("="):
                cased.append((a[1:], cid))
            elif not (a in (c["en"], c["zh"]) and ("=" + a) in c["alias"]):
                # 中英文名本身若是常见英文词（如 Meta、Arm、Cadence），只按区分大小写的别名匹配
                if a == c["en"] and any(x.startswith("=") for x in c["alias"]) and a.isascii() and len(a) <= 8:
                    cased.append((a, cid))
                else:
                    plain.append((norm(a), cid))
    def build(pairs, flags=0):
        table = {}
        for a, cid in pairs:
            table.setdefault(a, cid)
        alts = sorted(table, key=len, reverse=True)
        body = "|".join((_wrap(re.escape(a)) if re.match(r"^[\x00-\x7f]+$", a) else re.escape(a)) for a in alts)
        return re.compile(body, flags), table
    return build(cased), build(plain)


(_RC, _TC), (_RP, _TP) = _compile()


def companies(text: str, limit: int = 8) -> list[str]:
    """按首次出现的顺序返回公司 id。"""
    raw = norm_keep_case(text)
    hits: dict[str, int] = {}
    for rx, table, src in ((_RC, _TC, raw), (_RP, _TP, raw.lower())):
        for m in rx.finditer(src):
            cid = table.get(m.group(0))
            if cid:
                hits[cid] = min(hits.get(cid, 1 << 30), m.start())
    return sorted(hits, key=hits.get)[:limit]


_BY_NAME = {norm(n): cid for cid, c in COMPANIES.items() for n in (c["zh"], c["en"], cid)}


def company_id(name: str) -> str | None:
    """把模型写出的公司名映射回清单 id。"""
    k = norm(name)
    if k in _BY_NAME:
        return _BY_NAME[k]
    got = companies(name, 1)
    return got[0] if got else None


# ---------------------------------------------------------------- 赛道（无模型时的规则分类，也用于兜底）

_TRACK_RULES = [
    ("policy", r"export controls?|export curbs?|sanction|entity list|tariff|senate|congress|lawmaker|subsid|chips act|antitrust|出口管制|管制法|制裁|关税|实体清单|参议院|众议院|国会|商务部|反垄断|输出规制|関税|수출 ?통제|관세|상원|제재"),
    ("capital", r"earnings|revenue|quarter(?:ly)? results|guidance|\bipo\b|acqui(?:re|sition)|merger|raises? \$|funding|valuation|shares? (?:fall|rise|jump|drop|plunge|surge)|stock|财报|营收|净利|市值|融资|收购|并购|上市|股价|募资|涨停|跌停|焦点股|決算|買収|실적|매출|인수|상장|주가"),
    ("cngpu", r"moore threads|metax|biren|enflame|iluvatar|hygon|cambricon|kunlunxin|ascend|摩尔线程|沐曦|壁仞|燧原|天数智芯|海光|寒武纪|昇腾|升腾|昆仑芯|平头哥|国产gpu|国产ai芯片|国产算力"),
    ("asic", r"\btpus?\b|trainium|inferentia|mtia|\bmaia\b|custom (?:ai )?(?:chip|silicon)|\basics?\b|自研芯片|自研ai芯片|定制芯片|特用晶片"),
    ("gaming", r"geforce|radeon|rtx ?[2-6]0\d0|rx ?[6-9]\d{3}|arc b\d|dlss|fsr|graphics cards?|gaming gpu|显卡|显示卡|grafikkart|carte graphique|tarjeta gráfica|scheda video|placa de vídeo|видеокарт|ekran kart|グラボ|ビデオカード|그래픽카드"),
    ("memory", r"\bhbm|dram|\bnand|\bssds?\b|ddr\d|memory (?:chip|price|maker)|存储|内存|记忆体|闪存|海力士|美光|铠侠|长鑫|长江存储|メモリ|キオクシア|메모리|d램|낸드|하이닉스"),
    ("packaging", r"cowos|soic|emib|foveros|advanced packaging|interposer|glass substrate|osat|先进封装|封测|载板|玻璃基板|パッケージ|패키징|유리기판"),
    ("link", r"nvlink|ualink|optical|photonic|transceiver|infiniband|ethernet|switch chip|co-packaged|光模块|光模组|硅光|矽光|\bcpo\b|光通信|交换机|交换芯片|光半導体"),
    ("equipment", r"asml|\beuv\b|lithograph|applied materials|lam research|tokyo electron|\bkla\b|etch|deposition|photoresist|wafer fab equipment|光刻|刻蚀|薄膜沉积|设备|材料|光阻|靶材|硅片|露光|製造装置|장비|소재|노광"),
    ("foundry", r"tsmc|foundry|foundries|smic|globalfoundries|\b\d{1,2} ?nm\b|18a|14a|\bfabs?\b|wafer|台积|晶圆|中芯|代工|制程|ラピダス|ファウンドリ|파운드리|웨이퍼"),
    ("eda", r"\beda\b|synopsys|cadence|risc-v|\barm\b|chiplet|\bip\b core|eda工具|芯粒|ic设计|设计服务"),
    ("cloud", r"data cent(?:er|re)|coreweave|nebius|hyperscal|neocloud|supercomputer|megawatt|gigawatt|\bgw\b|servers?|数据中心|算力|智算|服务器|伺服器|データセンター|데이터센터"),
    ("gpu", r"\bgpus?\b|nvidia|blackwell|rubin|feynman|instinct|mi[345]\d\d|gaudi|cuda|rocm|ai accelerator|ai chips?|英伟达|辉达|gpu|ai芯片|エヌビディア|엔비디아|ai ?칩"),
    ("research", r"arxiv|researchers|university|paper|论文|研究人员|大学|研究团队"),
]
_TRACK_RX = [(k, re.compile(v, re.I)) for k, v in _TRACK_RULES]


def guess_track(title: str, excerpt: str = "", kind: str = "") -> str:
    if kind == "research":
        return "research"
    t, e = norm(title), norm(excerpt[:400])
    best, score = "cpu", 0.0
    for i, (k, rx) in enumerate(_TRACK_RX):
        s = 3 * len({m.group(0) for m in rx.finditer(t)}) + len({m.group(0) for m in rx.finditer(e)})
        s -= i * 0.01
        if s > score and s >= 1:
            best, score = k, s
    return best
