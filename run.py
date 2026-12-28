#!/usr/bin/env python3
"""芯闻速递：一条命令完成 采集 → 归并 → 编辑 → 建站。

  python3 run.py                 更新一次
  python3 run.py --no-llm        不用模型，只按规则归并（原标题、无中文稿）
  python3 run.py --loop 120      每 120 分钟更新一次，直到按 Ctrl+C
  python3 run.py --build         不采集，只用现有数据重新生成网站
  python3 run.py --digest        只重写当日导读，再重新生成网站
  python3 run.py --report        只写一份 GPU 研究报告，再重新生成网站
  python3 run.py --a4c-backfill 90   补回 AI for Chips 最近 90 天的内容（只需运行一次）
  python3 run.py serve           在本机打开网站预览
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import http.server
import os
import sys
import time
import webbrowser

from agent import build, collect, editor, reports, themes, wechat, xposts
from agent import taxonomy as tx
from agent.common import CONFIG, SITE, STATE, from_iso, iso, load, log, now, save
from agent.llm import LLM


def load_state() -> dict:
    st = load(STATE / "state.json") or {}
    for k, v in (("http", {}), ("articles", {}), ("events", {}), ("runs", []), ("health", []), ("digest", None)):
        st.setdefault(k, v)
    xposts.forget(st)
    return st


def save_state(st: dict) -> None:
    """X 的规则不允许公开存放帖子原文，而新闻库会随仓库公开：存盘时只留“某账号在 X 的帖子”和链接。"""
    arts = {k: {**a, "title": a["label"], "excerpt": ""} if a.get("x") else a for k, a in st["articles"].items()}
    save(STATE / "state.json", {**st, "articles": arts})


def _slim(st: dict) -> None:
    """库里只留必要的字段：正文从不保存；稿子写好后，媒体摘要只留 200 字，够归并和改稿用。"""
    for a in st["articles"].values():
        done = st["events"].get(a.get("ev"), {}).get("level") in ("full", "brief")
        a["excerpt"] = a["excerpt"][: 0 if a.get("drop") else 200 if done else 700]


def renew_digest(st: dict, llm, t: dt.datetime) -> None:
    """重写导读。模型中途用不了（额度、余额用完）时，一天以内的旧导读比一份标题清单有用，先留着。"""
    old, new = st.get("digest"), editor.make_digest(st, llm, t)
    if new and (new["ai"] or not (old and old["ai"]) or t - from_iso(old["time"]) > dt.timedelta(hours=24)):
        st["digest"] = new


def update(args) -> int:
    t0, t = time.time(), now()
    cfg = load(CONFIG / "settings.json")
    if args.no_llm:
        cfg["backend"] = "none"
        os.environ.pop("CHIP_LLM_BACKEND", None)
    st = load_state()
    llm = LLM(cfg)
    log(f"开始更新；模型后端：{llm.backend}" + (f"（{llm.model}）" if llm.on else ""))
    n_new, rep, back = 0, getattr(args, "report", False), getattr(args, "a4c_backfill", None)
    keep = (tx.WATCH["keep_days"], tx.WATCH.get("a4c_keep_days", 0))
    if (args.build or args.digest or rep or back) and st.get("updated"):
        t = from_iso(st["updated"])           # 只重建页面时，“更新时间”仍是上次采集的时间
    if args.digest:
        renew_digest(st, llm, t)
    if rep:
        reports.make(st, llm, t)
    if back:
        llm.budget *= 2.5                     # 一次性补回几个月的内容，花费上限放宽
        themes.backfill(st, llm, t, min(back, max(keep)), load(CONFIG / "sources.json"))
        editor.prune(st, t, *keep)            # 补回时顺带收进来、不属于这一栏的旧闻马上删掉，不出现在全部新闻里
    if not (args.build or args.digest or rep or back):
        since = t - dt.timedelta(hours=args.hours or tx.WATCH["lookback_hours"])
        sources = load(CONFIG / "sources.json") + wechat.sources() + (xposts.sources() if llm.on and xposts.enabled() else [])
        arts, st["health"] = collect.collect(sources, st, since)
        ok = sum(h["ok"] for h in st["health"])
        if ok < len(st["health"]) * 0.3:      # 多半是本机断网：保留上一版，不发布残缺内容
            log(f"只有 {ok}/{len(st['health'])} 个信源可用，本轮放弃，网站保持上一版")
            return 2
        n_new, st["updated"] = len(arts), iso(t)
        for a in arts:
            st["articles"][a["id"]] = a
        editor.prune(st, t, *keep)
        before = set(st["events"])
        touched = editor.triage(st, llm, t)
        save_state(st)         # 分步保存：中途退出，下次接着做，不重复花费
        editor.write(st, llm, touched)
        save_state(st)
        added = [e for e in st["events"] if e not in before]
        if llm.on and (len(added) >= 40 or not st.get("deduped")):
            again = editor.dedupe(st, llm, t)
            st["deduped"] = iso(t)
            if again:
                editor.write(st, llm, again)
        themes.tag(st, llm)                    # AI for Chips：给新事件打标签
        old = st.get("digest")
        top = max((st["events"][e]["imp"] for e in added if e in st["events"]), default=0)
        age = (t - from_iso(old["time"])).total_seconds() / 3600 if old and old.get("ai") else 999
        if top == 5 or age > (1.8 if top == 4 else cfg.get("digest_every_hours", 4)):   # 大事立刻重写导读，平时隔几小时一次
            renew_digest(st, llm, t)
        if llm.on and reports.due(st, t):     # 每天一份 GPU 研究报告
            reports.make(st, llm, t)
    for e in st["events"].values():
        editor._refresh(e, st)
    if st.get("digest"):                       # 导读里引用的事件若已被合并或过期，去掉引用
        for b in st["digest"]["bullets"]:
            b["ids"] = [i for i in b["ids"] if i in st["events"]]
        st["digest"]["watch"] = [w for w in st["digest"]["watch"] if w["id"] in st["events"]]
    model = llm.model if llm.backend != "none" else ""
    info = dict(model=model or st.get("model", ""), new=n_new, sec=round(time.time() - t0), cost=round(llm.cost, 3), calls=llm.calls, failed=llm.failed)
    if llm.calls or n_new:
        st["runs"] = (st["runs"] + [dict(time=iso(t), backend=llm.backend, tin=llm.tokens_in, tout=llm.tokens_out, **info)])[-400:]
    if model and llm.calls:
        st["model"] = model
    _slim(st)
    save_state(st)
    build.build(st, t, info)
    log(f"完成：新增 {n_new} 篇报道，用时 {time.time() - t0:.0f} 秒，模型调用 {llm.calls} 次（失败 {llm.failed}），折合 ${llm.cost:.2f}")
    return 0


def serve(port: int) -> None:
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), h) as s:
        url = f"http://127.0.0.1:{port}/"
        log("预览地址", url, "（按 Ctrl+C 结束）")
        webbrowser.open(url)
        try:
            s.serve_forever()
        except KeyboardInterrupt:
            pass


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", nargs="?", default="update", choices=["update", "serve"])
    p.add_argument("--no-llm", action="store_true", help="不用模型")
    p.add_argument("--build", action="store_true", help="只重新生成网站")
    p.add_argument("--digest", action="store_true", help="只重写导读")
    p.add_argument("--report", action="store_true", help="只写一份 GPU 研究报告")
    p.add_argument("--a4c-backfill", type=int, metavar="天数", help="补回 AI for Chips 最近多少天的内容")
    p.add_argument("--hours", type=int, help="回看多少小时，默认取 config/watch.json")
    p.add_argument("--loop", type=int, metavar="分钟", help="每隔多少分钟更新一次")
    p.add_argument("--port", type=int, default=8787)
    a = p.parse_args()
    if a.cmd == "serve":
        serve(a.port)
        return 0
    while True:
        try:
            code = update(a)
        except Exception as e:                 # 循环模式下一次失败不退出；单次模式如实报错
            if not a.loop:
                raise
            log(f"本轮失败：{type(e).__name__}: {e}")
            code = 1
        if not a.loop:
            return code
        time.sleep(max(5, a.loop) * 60)


if __name__ == "__main__":
    sys.exit(main())
