// 芯闻速递前端：读取 data/ 下的 JSON 并渲染。新闻文字一律先转义再写入页面。
{
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const safe = u => /^https?:\/\//i.test(u) ? u : "#";
const HOUR = 36e5, STEP = 60, LIMITS = [0, 1, 5, 10, 18, 30, 50];
const TALL = ["memory", "cloud"], ROW = ["policy", "packaging", "capital", "research"];
// 在 Claude 里以预览页打开时，地址是内部地址，也不提供 RSS
const HOSTED = !!window.claude, PAGE = !HOSTED && /^https/.test(location.protocol) ? location.href.split("#")[0] : "";
let M, E, A = [], byId = {}, track = {}, shown = STEP, lastFocus = null, listed = [], archived = false, pending = "";      // A：超过 7 天的 AI for Chips 事件
const F = {k: "", c: "", r: "", h: "999", q: "", big: false, norum: false};

// ---------- 时间一律按北京时间显示
const bj = s => new Date(Date.parse(s) + 8 * HOUR);
const pad = n => String(n).padStart(2, "0");
const hm = s => { const d = bj(s); return pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()); };
const md = s => { const d = bj(s); return `${d.getUTCMonth() + 1} 月 ${d.getUTCDate()} 日`; };
const dkey = s => bj(s).toISOString().slice(0, 10);
const wk = s => "星期" + "日一二三四五六"[bj(s).getUTCDay()];
const near = s => dkey(s) === dkey(M.v) ? hm(s) : `${md(s)} ${hm(s)}`;

const coName = c => M.co[c] ? M.co[c].n : c;
// 赛道图标：GPU 相关的用铜色，其余用青色
const ic = k => `<svg class="ic" aria-hidden="true"><use href="#i-${k}"/></svg>`;
const bd = (k, sm) => `<i class="bd${track[k] && track[k].g ? " g" : ""}${sm ? " sm" : ""}">${ic(track[k] ? k : "dot")}</i>`;
const trust = e => (e.r ? '<span class="rum">传闻</span>' : "") + (e.cf === "official" ? '<span class="off">官方信源</span>' : "") +
  `<span>${e.o > 1 ? e.o + " 家媒体报道" : e.cf === "official" ? "1 个来源" : "单一信源"}</span>`;
const meta = (e, time, co = true) => `<p class="meta">${time ? `<span>${esc(near(e.f))}</span>` : ""}<span>${esc(track[e.k].n)}</span>${co && (e.c || []).length ? `<span>${esc(e.c.slice(0, 3).map(coName).join("、"))}</span>` : ""}${trust(e)}${e.lv === "raw" ? "<span>未经编辑，显示原文</span>" : ""}</p>`;

// ---------- 首屏
function heatStep(n) { let i = 0; while (i < LIMITS.length - 1 && n >= LIMITS[i + 1]) i++; return i; }
function hero() {
  const d = M.digest || {headline: "", lede: "", bullets: []};
  $("#when").textContent = `${md(M.v)} ${wk(M.v)} ${hm(M.v)} 更新，北京时间`;
  $("#hl").textContent = d.headline;
  $("#lede").textContent = d.lede;
  $("#bul").innerHTML = d.bullets.map(b => `<li><a href="#${esc(b.ids[0] || "all")}">${bd(byId[b.ids[0]] ? byId[b.ids[0]].k : "", 1)}<span><b>${esc(b.label)}</b>${esc(b.text)}</span></a></li>`).join("");
  $("#scale").innerHTML = `<span>少</span>${LIMITS.map((n, i) => `<i style="background:var(--h${i})"></i>`).join("")}<span>${LIMITS[6]} 篇以上</span>`;
  $("#pkg").innerHTML = M.tracks.map(t => {
    const s = heatStep(t.a24), top = byId[t.top], cls = TALL.includes(t.id) ? "tall" : t.id === "link" ? "lane" : ROW.includes(t.id) ? "row" : "";
    return `<button type="button" class="blk ${cls}" data-k="${t.id}" style="grid-area:${t.id};--h:var(--h${s});--t:var(--t${s})" aria-label="${esc(t.n)}，近 24 小时 ${t.a24} 篇报道，点击筛选" title="${esc(t.d)}">
      <span class="bn"><span class="bh">${ic(t.id)}${esc(t.n)}</span><b>${t.a24}</b></span>${top ? `<span class="bt">${esc(top.t)}</span>` : ""}</button>`;
  }).join("");
  const others = M.days.filter(x => x !== dkey(M.v));
  $("#days").innerHTML = others.length ? `<select id="dsel" aria-label="往期导读"><option value="">往期导读</option>${others.map(x => `<option>${esc(x)}</option>`).join("")}</select>` : "";
  if (others.length) $("#dsel").onchange = ev => { if (ev.target.value) location.hash = "d-" + ev.target.value; ev.target.value = ""; };
}

function tops() {
  const rank = [...E].sort((a, b) => b.sc - a.sc), pick = [];
  for (const e of rank) {                       // 头条不让同一赛道占满
    if (pick.filter(x => x.k === e.k).length < 2) pick.push(e);
    if (pick.length === 6) break;
  }
  const [a, ...rest] = pick;
  if (!a) return;
  $("#tops").innerHTML = `<article class="lead"><p class="lk">${bd(a.k)}<span>${esc(track[a.k].n)}</span></p><a href="#${a.id}"><h3>${esc(a.t)}</h3></a><p class="s">${esc(a.s)}</p>${(a.p || []).length ? `<ul>${a.p.slice(0, 4).map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}${meta(a, 1)}</article>
    <div class="rest">${rest.map(e => `<a href="#${e.id}">${bd(e.k)}<div><h3>${esc(e.t)}</h3><p class="clamp">${esc(e.s)}</p>${meta(e, 1)}</div></a>`).join("")}</div>`;
}

function band() {
  const w = (M.digest && M.digest.watch || []).filter(x => byId[x.id]);
  $("#watchbox").hidden = !w.length;
  $("#band .two").classList.toggle("one", !w.length);
  $("#watch").innerHTML = w.map(x => `<li><a href="#${esc(x.id)}">${ic("watch")}<span>${esc(x.text)}</span></a></li>`).join("");
  const top = Object.entries(M.co).filter(([, v]) => v.a).slice(0, 14), max = Math.max(1, ...top.map(([, v]) => v.a));
  $("#cobars").innerHTML = top.map(([id, v]) => `<button type="button" class="cb" data-c="${esc(id)}" aria-label="${esc(v.n)}，${v.a} 篇"><span>${esc(v.n)}</span><i style="width:${Math.max(2, v.a / max * 100)}%"></i><b>${v.a}</b></button>`).join("");
  $("#band").hidden = !top.length;
}

function zones() {
  $("#gpuline").textContent = M.digest && M.digest.gpu || "";
  $("#zones").innerHTML = M.tracks.filter(t => t.g).map(t => {
    const all = E.filter(e => e.k === t.id), wide = ["gaming", "cloud"].includes(t.id);
    const best = [...all].sort((a, b) => b.sc - a.sc).slice(0, wide ? 6 : 5);
    return `<div class="z${wide ? " w" : ""}"><h3>${bd(t.id)}<span>${esc(t.n)}</span><button type="button" data-k="${t.id}">全部 ${all.length} 条</button></h3>` +
      (best.map(e => `<a href="#${e.id}">${esc(e.t)}<small>${esc(near(e.f))}　${e.r ? "传闻　" : ""}${e.o > 1 ? e.o + " 家报道" : e.cf === "official" ? "官方信源" : "单一信源"}</small></a>`).join("") || '<p class="none">近几天没有收到这个方向的报道。</p>') + "</div>";
  }).join("");
}

// ---------- AI for Chips：用 AI 设计、验证、制造和测试芯片，按方向分栏
const a4cText = (e) => `${esc(near(e.f))}　${e.r ? "传闻　" : ""}${e.o > 1 ? e.o + " 家报道" : e.cf === "official" ? "官方信源" : "单一信源"}`;
function aichips() {
  const all = E.filter(e => e.a).concat(A);
  if (!all.length || !M.a4c) return;
  $("#a4cz").innerHTML = M.a4c.map(a => {
    const list = all.filter(e => e.a === a.id), best = [...list].sort((x, y) => y.sc - x.sc).slice(0, 6);
    return `<div class="z w"><h3>${bd(a.k)}<span>${esc(a.n)}</span>${list.length ? `<button type="button" data-k="A4C:${a.id}">全部 ${list.length} 条</button>` : ""}</h3>` +
      (best.map(e => `<a href="#${e.id}">${esc(e.t)}<small>${a4cText(e)}</small></a>`).join("") || '<p class="none">最近没有这方面的报道。</p>') + "</div>";
  }).join("");
  $("#a4c").hidden = false;
}

// ---------- GPU 研究报告：网站上只放摘要，完整版下载
function reports(list) {
  if (!Array.isArray(list) || !list.length) return;
  const [a, ...rest] = list;
  const dl = (r, cls) => `<a class="${cls}" href="data/${esc(r.f)}" download="${esc(r.dl)}">${ic("download")}<span>${cls === "dl" ? "下载完整版（Markdown）" : "下载"}</span></a>`;
  $("#reps").innerHTML = `<article class="rp"><p class="lk">${bd(a.k)}<span>GPU 周度研究报告　${esc(md(a.d))}　本周焦点：${esc(a.n)}</span></p>
      <h3>${esc(a.t)}</h3><p class="s">${esc(a.s)}</p>${(a.p || []).length ? `<ul>${a.p.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      <div class="rf">${dl(a, "dl")}</div></article>` +
    (rest.length ? `<div class="past"><h3>往期报告</h3>${rest.slice(0, 8).map(r => `<div class="pr">${bd(r.k, 1)}<p><b>${esc(md(r.d))}　本周焦点：${esc(r.n)}</b>${esc(r.t)}</p>${dl(r, "dls")}</div>`).join("")}</div>` : "");
  $("#reps").classList.toggle("one", !rest.length);      // 还没有往期时，本期卡片占满一行
  $("#rep").hidden = false;
}

// ---------- 全部新闻
const hay = e => e._h || (e._h = [e.t, e.s, ...(e.p || []), ...(e.tg || []), ...(e.c || []).map(coName), ...(e.c || []), track[e.k].n, ...e.src.map(s => s.t + " " + s.n)].join(" ").toLowerCase());
function match(e, skipTrack) {
  if (!skipTrack && F.k && (F.k === "GPU" ? !track[e.k].g : F.k === "A4C" ? !e.a : F.k.startsWith("A4C:") ? e.a !== F.k.slice(4) : e.k !== F.k)) return false;
  if (F.c && !(e.c || []).includes(F.c)) return false;
  if (F.r && !(e.rg || []).includes(F.r)) return false;
  if (F.h !== "999" && Date.parse(M.v) - Date.parse(e.l) > F.h * HOUR) return false;
  if (F.big && e.i < 3) return false;
  if (F.norum && e.r) return false;
  return !F.q || F.q.toLowerCase().split(/\s+/).every(w => hay(e).includes(w));
}
function row(e) {
  return `<article class="item i${e.i}"><a href="#${e.id}"><time datetime="${esc(e.f)}">${hm(e.f)}</time>${bd(e.k, 1)}<div><h3>${esc(e.t)}</h3>${e.s && e.i > 2 ? `<p class="s clamp">${esc(e.s)}</p>` : ""}${meta(e, 0, false)}</div></a></article>`;      // 只有要闻带摘要，列表不至于满屏是字
}
function feed() {
  const pool = E.filter(e => match(e, true)), n = {};
  pool.forEach(e => n[e.k] = (n[e.k] || 0) + 1);
  const gn = M.tracks.filter(t => t.g).reduce((s, t) => s + (n[t.id] || 0), 0);
  const b = (k, name, c) => `<button type="button" data-k="${k}" aria-pressed="${F.k === k}">${ic(k === "" ? "all" : k === "GPU" ? "gpu" : k === "A4C" ? "eda" : k)}<em>${esc(name)}</em><span>${c}</span></button>`;
  const an = pool.filter(e => e.a).length + A.filter(e => match(e, true)).length;      // AI for Chips 保留更久，单独计数
  const keep = $("#tracks").scrollLeft;
  $("#tracks").innerHTML = b("", "全部", pool.length) + b("GPU", "GPU 与算力合集", gn) + (an ? b("A4C", "AI for Chips", an) : "") + "<hr>" + M.tracks.filter(t => t.g).map(t => b(t.id, t.n, n[t.id] || 0)).join("") + "<hr>" + M.tracks.filter(t => !t.g).map(t => b(t.id, t.n, n[t.id] || 0)).join("");
  $("#tracks").scrollLeft = keep;
  listed = F.k.startsWith("A4C") ? E.concat(A).filter(e => match(e)).sort((x, y) => (y.f > x.f) - (y.f < x.f)) : E.filter(e => match(e));
  let html = "", day = "";
  for (const e of listed.slice(0, shown)) {
    if (dkey(e.f) !== day) { day = dkey(e.f); html += `<h3 class="day">${md(e.f)} ${wk(e.f)}</h3>`; }
    html += row(e);
  }
  const on = F.k || F.c || F.r || F.q || F.big || F.norum || F.h !== "999";
  $("#count").innerHTML = `${listed.length} 条${on ? '<button type="button" id="clear">清除筛选</button>' : ""}`;
  $("#list").innerHTML = html || '<p class="none">没有符合条件的新闻。换个关键词，或清除筛选再看。</p>';
  $("#more").hidden = listed.length <= shown;
  $$(".blk").forEach(x => x.setAttribute("aria-pressed", x.dataset.k === F.k));
}
function go(change) {
  Object.assign(F, change); shown = STEP; sync(); feed();
  $("#all").scrollIntoView();
}
function sync() {
  $("#q").value = F.q; $("#co").value = F.c; $("#rg").value = F.r; $("#hr").value = F.h; $("#big").checked = F.big; $("#norum").checked = F.norum;
}
function controls() {
  const cs = {}, rs = {};
  E.forEach(e => { (e.c || []).forEach(c => cs[c] = (cs[c] || 0) + 1); (e.rg || []).forEach(r => rs[r] = (rs[r] || 0) + 1); });
  const opt = (o, name) => Object.entries(o).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<option value="${esc(k)}">${esc(name(k))}（${v}）</option>`).join("");
  $("#co").innerHTML = '<option value="">全部公司</option>' + opt(Object.fromEntries(Object.entries(cs).filter(([k, v]) => M.co[k] || v > 1)), coName);
  $("#rg").innerHTML = '<option value="">全部地区</option>' + opt(rs, k => M.region[k] || k);
}

// ---------- 详情
const txt = e => `【${e.t}】\n${e.s || ""}${(e.p || []).map(p => "\n· " + p).join("")}\n来源：${e.src.slice(0, 3).map(s => s.n).join("、")}${e.src.length > 3 ? ` 等 ${e.o} 家` : ""}\n${e.src[0].u}`;
function open(e) {
  const s = $("#sheet");
  if (s.hidden) lastFocus = document.activeElement;
  s.innerHTML = `<div class="bar2"><div><button type="button" class="act" data-copy="${e.id}">复制文字</button></div><button type="button" class="x" id="close" aria-label="关闭">×</button></div>
    <p class="kick">${bd(e.k, 1)}${esc(track[e.k].n)}　${esc(md(e.f))} ${hm(e.f)} 首次报道${e.l !== e.f ? `，${esc(near(e.l))} 最近更新` : ""}</p>
    <h2 id="st">${esc(e.t)}</h2><p class="meta">${trust(e)}</p>
    ${e.s ? `<p class="s">${esc(e.s)}</p>` : ""}
    ${(e.p || []).length ? `<h3>要点</h3><ul class="pts">${e.p.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    ${e.w || e.g ? `<div class="ai">${e.w ? `<h3>为什么重要</h3><p>${esc(e.w)}</p>` : ""}${e.g ? `<h3>对 GPU 与算力的影响</h3><p>${esc(e.g)}</p>` : ""}<small>这一栏是 AI 根据报道作出的解读，不是新闻事实。</small></div>` : ""}
    ${(e.c || []).length || (e.tg || []).length ? `<div class="tags">${(e.c || []).map(c => `<button type="button" data-c="${esc(c)}">${esc(coName(c))}</button>`).join("")}${(e.tg || []).map(t => `<button type="button" data-q="${esc(t)}">${esc(t)}</button>`).join("")}</div>` : ""}
    <h3>原文（${e.src.length} 篇）</h3><ul class="srcs">${e.src.map(x => `<li><a href="${esc(safe(x.u))}" target="_blank" rel="noopener noreferrer">${esc(x.t)}<small>${esc(x.n)}　${esc(M.lang[x.l] || x.l)}　${x.x ? "时间未注明" : esc(near(x.d))}${x.k === "official" ? "　官方信源" : ""}</small></a></li>`).join("")}</ul>`;
  show(s);
}
async function openDay(d) {
  const s = $("#sheet");
  if (s.hidden) lastFocus = document.activeElement;
  s.innerHTML = '<div class="bar2"><div></div><button type="button" class="x" id="close" aria-label="关闭">×</button></div><p id="st">正在载入…</p>';
  show(s);
  try {
    const j = await get(`data/day/${d}.json`), g = j.digest;
    const link = x => byId[x.id] ? `<a href="#${esc(x.id)}">` : `<a href="${esc(safe(x.src[0].u))}" target="_blank" rel="noopener noreferrer">`;
    s.innerHTML = `<div class="bar2"><div></div><button type="button" class="x" id="close" aria-label="关闭">×</button></div><p class="kick">${esc(j.day)} 导读</p><h2 id="st">${esc(g.headline)}</h2><p class="s">${esc(g.lede)}</p>
      <ul class="pts">${g.bullets.map(b => `<li><b>${esc(b.label)}</b>　${esc(b.text)}</li>`).join("")}</ul><h3>当日要闻</h3><ul class="srcs">${j.top.map(x => `<li>${link(x)}${esc(x.t)}<small>${esc(track[x.k] ? track[x.k].n : "")}　${x.o} 家报道</small></a></li>`).join("")}</ul>`;
    $("#close").focus();
  } catch { $("#st").textContent = "这一天的导读没有载入成功，请稍后再试。"; }
}
function show(s) { s.hidden = false; $("#shade").hidden = false; document.body.classList.add("lock"); s.scrollTop = 0; $("#close").focus(); }
function hide() {
  if ($("#sheet").hidden) return;
  $("#sheet").hidden = $("#shade").hidden = true; document.body.classList.remove("lock");
  if (lastFocus && document.contains(lastFocus)) lastFocus.focus({preventScroll: true});
}
function close() { const y = scrollY; hide(); if (/^#(e\d|d-)/.test(location.hash)) { history.replaceState(null, "", "#all"); scrollTo(0, y); } }
function route() {
  const h = decodeURIComponent(location.hash.slice(1));
  if (/^e\d{4}-/.test(h)) return byId[h] ? open(byId[h]) : archived ? gone() : void (pending = h);      // 可能是较早的 AI for Chips 事件，等它载入
  if (/^d-20\d\d-\d\d-\d\d$/.test(h)) return openDay(h.slice(2));
  hide();
  if (/^t-/.test(h) && track[h.slice(2)]) go({k: h.slice(2)});
}
function gone() {
  const s = $("#sheet");
  s.innerHTML = '<div class="bar2"><div></div><button type="button" class="x" id="close" aria-label="关闭">×</button></div><h2 id="st">这条新闻已经过期</h2><p class="s">网站只保留最近几天的稿件。可以关闭本页，在全部新闻里搜索相关公司的最新消息。</p>';
  show(s);
}

// ---------- 复制
async function copy(text, btn) {
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; } catch {
    const t = Object.assign(document.createElement("textarea"), {value: text, readOnly: true});
    t.style.cssText = "position:fixed;top:0;opacity:0"; document.body.append(t); t.select();
    try { ok = document.execCommand("copy"); } catch {} t.remove();
  }
  const old = btn.dataset.t || (btn.dataset.t = btn.textContent);
  btn.textContent = ok ? "已复制" : "复制失败，请长按选择"; setTimeout(() => btn.textContent = old, 1800);
}
const dayText = () => { const d = M.digest; return `芯闻速递 ${md(M.v)}\n${d.headline}\n\n${d.lede}\n\n${d.bullets.map((b, i) => `${i + 1}. ${b.label}：${b.text}`).join("\n")}${d.gpu ? `\n\nGPU：${d.gpu}` : ""}${PAGE ? "\n\n" + PAGE : ""}`; };

// ---------- 事件
document.addEventListener("click", ev => {
  const t = ev.target.closest("button"); if (!t) return;
  if (t.id === "copyday") return copy(dayText(), t);
  if (t.dataset.copy) return copy(txt(byId[t.dataset.copy]), t);
  if (t.id === "close") return close();
  if (t.id === "clear") return go({k: "", c: "", r: "", h: "999", q: "", big: false, norum: false});
  if (t.id === "more") { shown += STEP; return feed(); }
  if (t.id === "fresh") return location.reload();
  if (t.closest("#tracks")) { F.k = t.dataset.k; shown = STEP; return feed(); }
  if (t.dataset.k !== undefined) return go({k: t.dataset.k, c: "", q: "", h: t.classList.contains("blk") ? "24" : "999"});
  if (t.dataset.c || t.dataset.q) { close(); return go({k: "", c: t.dataset.c || "", q: t.dataset.q || "", h: "999", r: ""}); }
});
$("#shade").onclick = close;
document.addEventListener("keydown", ev => {
  const s = $("#sheet"); if (s.hidden) return;
  if (ev.key === "Escape") return close();
  if (ev.key === "Tab") {
    const f = $$("button,a[href]", s), a = f[0], z = f[f.length - 1];
    if (ev.shiftKey && (document.activeElement === a || document.activeElement === s)) { ev.preventDefault(); z.focus(); }
    else if (!ev.shiftKey && document.activeElement === z) { ev.preventDefault(); a.focus(); }
  }
});
$("#bar").onsubmit = ev => ev.preventDefault();
let wait;
$("#q").oninput = ev => { clearTimeout(wait); wait = setTimeout(() => { F.q = ev.target.value.trim(); shown = STEP; feed(); }, 160); };
for (const [id, key] of [["co", "c"], ["rg", "r"], ["hr", "h"]]) $("#" + id).onchange = ev => { F[key] = ev.target.value; shown = STEP; feed(); };
for (const id of ["big", "norum"]) $("#" + id).onchange = ev => { F[id] = ev.target.checked; shown = STEP; feed(); };
addEventListener("hashchange", route);
addEventListener("claude:export", ev => ev.detail.setRows("#list", E.map(e => ({时间: `${dkey(e.f)} ${hm(e.f)}`, 赛道: track[e.k].n, 标题: e.t, 摘要: e.s || "", 要点: (e.p || []).join(" "), 解读: e.w || "", 公司: (e.c || []).map(coName).join("、"), 来源: e.src.map(s => `${s.n} ${s.u}`).join(" ; ")}))));

// ---------- 启动
const get = async u => { const r = await fetch(u, {cache: "no-cache"}); if (!r.ok) throw Error(r.status); return r.json(); };
async function boot(saved) {
  const arch = get("data/a4c.json").catch(() => []);
  try {
    [M, E] = await Promise.all([get("data/meta.json"), get("data/news.json")]);
  } catch {
    $("#when").textContent = "";
    $("#hl").textContent = location.protocol === "file:" ? "请通过网址打开本页" : "新闻数据没有载入成功";
    $("#lede").textContent = location.protocol === "file:" ? "浏览器不允许直接打开的本地网页读取数据。在项目文件夹里运行 python3 run.py serve 即可预览。" : "请检查网络后刷新页面。";
    $(".chip").hidden = $(".brief").hidden = $("#top").hidden = $("#gpu").hidden = $("#all").hidden = true;
    return;
  }
  E.forEach(e => byId[e.id] = e); M.tracks.forEach(t => track[t.id] = t);
  if (saved && saved.F) Object.assign(F, saved.F);
  if (HOSTED) $("#rss").remove();
  hero(); tops(); band(); zones(); aichips(); controls(); sync(); feed(); route();
  arch.then(list => {                            // 较早的 AI for Chips 事件晚一步载入，不耽误首屏
    A = (Array.isArray(list) ? list : []).filter(e => !byId[e.id]);
    A.forEach(e => byId[e.id] = e);
    archived = true;
    if (A.length) { aichips(); feed(); }
    if (pending) { pending = ""; route(); }
  });
  get("data/reports.json").then(reports).catch(() => {});      // 还没有报告时这一栏不显示
  setInterval(async () => {                      // 页面开着时，每 10 分钟看一眼有没有新一期
    if (document.hidden) return;
    try { if ((await get("data/meta.json")).b !== M.b) $("#fresh").hidden = false; } catch {}
  }, 6e5);
}
const hot = window.claude && window.claude.hot;
if (hot && hot.snapshot) hot.snapshot(() => ({F}));
if (hot && hot.ready) hot.ready(boot); else boot();
}
