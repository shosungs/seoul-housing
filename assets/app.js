(() => {
  const $ = (s) => document.querySelector(s);
  const state = { tab: "region", pick: {}, sort: null, asc: false };
  let D, S = null, sLoad = null;

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
  };

  const won = (v) => {
    if (v == null) return "–";
    const eok = Math.floor(v / 10000), man = v % 10000;
    if (!eok) return `${man.toLocaleString()}만`;
    return man ? `${eok}억 ${man.toLocaleString()}` : `${eok}억`;
  };
  const ppp = (v) => (v == null ? "–" : `${Math.round(v).toLocaleString()}만`);
  const pct = (v, dp = 1) => (v == null ? "–" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(dp)}%`);
  const ratio = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);
  const cls = (v) => (v == null ? "flat" : v > 0.002 ? "up" : v < -0.002 ? "down" : "flat");
  const arrow = { up: "▲", down: "▼", flat: "—" };
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const grp = (it) => it.type || it.group;
  const rate = (v) => (v == null ? "–" : `${v >= 100 ? Math.round(v) : v.toFixed(1)}:1`);
  const ymLabel = (ym) => `${ym.slice(2, 4)}.${ym.slice(4, 6)}`;
  const lastVal = (a) => { for (let i = a.length - 1; i >= 0; i--) if (a[i] != null) return a[i]; return null; };

  // ───── 차트 ─────
  function spark(vals, trend) {
    const pts = vals.map((v, i) => [i, v]).filter((p) => p[1] != null);
    if (pts.length < 2) return "";
    const ys = pts.map((p) => p[1]);
    const lo = Math.min(...ys), hi = Math.max(...ys), w = 100, h = 28;
    const x = (i) => (i / (vals.length - 1)) * w;
    const y = (v) => h - 2 - ((v - lo) / (hi - lo || 1)) * (h - 4);
    const d = pts.map((p, k) => `${k ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" style="width:100%;height:28px"><path d="${d}" fill="none" stroke="var(--${trend})" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
  }

  // 주간: "2026-01-05" / 월간: "202601"
  function ticks(labels) {
    const ym = (l) => { const s = String(l); return s.includes("-") ? [s.slice(2, 4), s.slice(5, 7)] : [s.slice(2, 4), s.slice(4, 6)]; };
    const every = new Set(labels.map((l) => ym(l).join(""))).size <= 15; // 1년 안쪽이면 매달
    const out = [];
    let prev = "";
    labels.forEach((l, i) => {
      const [y, m] = ym(l);
      if (m !== prev && i > 0 && (every || (+m - 1) % 3 === 0)) out.push([i, every ? (m === "01" ? `${y}.1` : `${+m}`) : `${y}.${m}`]);
      prev = m;
    });
    return out;
  }

  // series: [{vals, color}], opts: {fmt, inc, events, base, H}
  function lineChart(series, labels, o = {}) {
    const W = 700, H = o.H || 190, L = 66, R = 8, T = 12, B = 22;
    const n = labels.length, inc = o.inc || 0, fmt = o.fmt || ((v) => v.toFixed(1));
    const ys = series.flatMap((s) => s.vals).filter((v) => v != null);
    if (o.base != null) ys.push(o.base);
    if (ys.length < 2) return "";
    let lo = Math.min(...ys), hi = Math.max(...ys);
    const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.05 || 1;
    lo -= pad; hi += pad;
    const x = (i) => L + (i / Math.max(n - 1, 1)) * (W - L - R);
    const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const seg = (vals, a, b) => {
      let d = "", pen = false;
      for (let i = a; i <= b; i++) {
        if (vals[i] == null) { pen = false; continue; }
        d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(vals[i]).toFixed(1)}`;
        pen = true;
      }
      return d;
    };
    let g = "";
    for (let k = 0; k <= 3; k++) {
      const v = lo + ((hi - lo) * k) / 3;
      g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 3}" text-anchor="end">${fmt(v)}</text>`;
    }
    if (o.base != null) g += `<line x1="${L}" x2="${W - R}" y1="${y(o.base)}" y2="${y(o.base)}" stroke="var(--muted)" stroke-width="1"/>`;
    (o.events || []).forEach((e, k) => {
      g += `<line class="ev" x1="${x(e.i)}" x2="${x(e.i)}" y1="${T}" y2="${H - B}"/><text x="${x(e.i) + 3}" y="${T + 8 + (k % 2) * 16}">${e.label}</text>`;
    });
    ticks(labels).forEach(([i, t]) => { g += `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${t}</text>`; });
    const cut = n - 1 - inc;
    series.forEach((s) => {
      g += `<path d="${seg(s.vals, 0, cut)}" fill="none" stroke="${s.color}" stroke-width="2.2"/>`;
      if (inc) g += `<path d="${seg(s.vals, cut, n - 1)}" fill="none" stroke="${s.color}" stroke-width="2.2" stroke-dasharray="4 4" opacity=".6"/>`;
    });
    return `<svg viewBox="0 0 ${W} ${H}">${g}</svg>`;
  }

  // 막대: 음수 허용
  function barChart(vals, labels, o = {}) {
    const W = 700, H = o.H || 120, L = 66, R = 8, T = 8, B = 22;
    const n = vals.length, inc = o.inc || 0, fmt = o.fmt || ((v) => v.toLocaleString());
    const v0 = vals.map((v) => v ?? 0);
    const hi = Math.max(...v0, 0), lo = Math.min(...v0, 0), span = hi - lo || 1;
    const y = (v) => T + ((hi - v) / span) * (H - T - B);
    const bw = (W - L - R) / n;
    let g = `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/><text x="${L - 6}" y="${T + 8}" text-anchor="end">${fmt(hi)}</text>`;
    if (lo < 0) g += `<text x="${L - 6}" y="${H - B}" text-anchor="end">${fmt(lo)}</text>`;
    v0.forEach((v, i) => {
      const top = Math.min(y(v), y(0)), h = Math.abs(y(v) - y(0));
      const c = o.signed ? (v >= 0 ? "var(--up)" : "var(--down)") : "var(--accent)";
      g += `<rect x="${L + i * bw + 1}" y="${top}" width="${Math.max(bw - 2, 1)}" height="${h}" rx="1.5" fill="${c}" opacity="${i >= n - inc ? 0.35 : 0.85}"/>`;
    });
    ticks(labels).forEach(([i, t]) => { g += `<text x="${L + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${t}</text>`; });
    return `<svg viewBox="0 0 ${W} ${H}">${g}</svg>`;
  }

  const chart = (title, svg, legend = "") => (svg ? `<div class="chart"><h3>${title}</h3>${legend}${svg}</div>` : "");
  const legend = (items) => `<div class="legend">${items.map(([c, t]) => `<span><i style="background:${c}"></i>${t}</span>`).join("")}</div>`;
  const kpi = (label, val, c = "") => `<div class="kpi"><b class="${c}">${val}</b><span>${label}</span></div>`;

  // ───── 시장 요약 ─────
  function renderStrip() {
    const s = D.tabs.region[0], m = D.market || {}, r = m.rates;
    const tiles = [
      `<b class="${cls(s.now.chg12)}">${pct(s.now.chg12)}</b><span>서울 12주</span>`,
      s.now.jeonse != null ? `<b>${ratio(s.now.jeonse)}</b><span>전세가율</span>` : "",
      r ? `<b>${lastVal(r.mortgage)?.toFixed(2) ?? "–"}%</b><span>주담대 금리</span>` : "",
      m.supply ? `<b>${lastVal(m.supply).toFixed(1)}</b><span>매수심리</span>` : "",
      subRate(m.subs) != null ? `<b>${rate(subRate(m.subs))}</b><span>청약 경쟁률</span>` : "",
    ].filter(Boolean);
    $("#strip").innerHTML = tiles.map((t) => `<button data-market>${t}</button>`).join("");
    $("#strip").style.setProperty("--n", tiles.length);
  }

  // 최근 6개월 공고 1순위 경쟁률 중앙값
  function subRate(subs) {
    if (!subs?.length) return null;
    const cut = new Date(D.updated); cut.setMonth(cut.getMonth() - 6);
    const v = subs.filter((x) => x.rate != null && new Date(x.date) >= cut).map((x) => x.rate).sort((a, b) => a - b);
    return v.length ? v[Math.floor(v.length / 2)] : null;
  }
  const subTable = (subs) => subs.length ? `<h3 class="m-sec">분양</h3><table class="trades">
      <thead><tr><th>공고</th><th>단지</th><th class="hide-s">구</th><th class="num">세대</th><th class="num">경쟁률</th><th class="num">입주</th></tr></thead>
      <tbody>${subs.map((x) => `<tr>
        <td>${x.date.slice(2, 7).replace("-", ".")}</td><td>${esc(x.name)}</td><td class="hide-s">${esc(x.gu)}</td>
        <td class="num">${x.units.toLocaleString()}</td><td class="num">${rate(x.rate)}</td>
        <td class="num">${x.move ? ymLabel(x.move) : "–"}</td></tr>`).join("")}</tbody></table>` : "";
  const moveIn12 = (mi) => mi ? mi.units.slice(0, 12).reduce((a, b) => a + b, 0) : null;

  function openMarket() {
    const m = D.market || {}, r = m.rates, s = D.tabs.region[0];
    $("#m-title").textContent = "서울 시장";
    $("#m-sub").textContent = "";
    const k = `<div class="kpis">
      ${kpi("실거래 12주", pct(s.now.chg12), cls(s.now.chg12))}
      ${s.now.rone12 != null ? kpi("부동산원 12주", pct(s.now.rone12, 2), cls(s.now.rone12)) : ""}
      ${s.now.jeonse != null ? kpi("전세가율", ratio(s.now.jeonse)) : ""}
      ${r ? kpi("기준금리", `${lastVal(r.base).toFixed(2)}%`) : ""}
      ${r ? kpi("주담대 금리", `${lastVal(r.mortgage).toFixed(2)}%`) : ""}
      ${m.supply ? kpi("매수심리", lastVal(m.supply).toFixed(1), lastVal(m.supply) >= 100 ? "up" : "down") : ""}
      ${subRate(m.subs) != null ? kpi("청약 경쟁률", rate(subRate(m.subs))) : ""}
      ${m.moveIn ? kpi("분양 입주 1년", `${moveIn12(m.moveIn).toLocaleString()}세대`) : ""}
      ${s.now.wolse != null ? kpi("월세 비중", ratio(s.now.wolse)) : ""}
      ${s.now.cancel != null ? kpi("해제율", ratio(s.now.cancel)) : ""}
    </div>`;
    const rone = m.rone?.["서울"];
    const roneVals = rone ? rone.slice(-D.weeks.length) : null;
    const lab = (arr) => D.weeks.slice(-arr.length);
    const body = k
      + chart("실거래 가격지수", lineChart([{ vals: s.series.idx, color: "var(--accent)" }], D.weeks, { inc: D.incomplete, events: m.events, fmt: (v) => v.toFixed(1) }))
      + (roneVals ? chart("부동산원 주간 변동률", barChart(roneVals, lab(roneVals), { signed: true, fmt: (v) => `${v.toFixed(2)}%` })) : "")
      + (m.supply ? chart("매수심리", lineChart([{ vals: m.supply.slice(-D.weeks.length), color: "var(--accent)" }], lab(m.supply.slice(-D.weeks.length)), { base: 100 })) : "")
      + (r ? chart("금리", lineChart([{ vals: r.mortgage, color: "var(--up)" }, { vals: r.base, color: "var(--accent)" }], r.months, { fmt: (v) => `${v.toFixed(1)}%` }),
          legend([["var(--up)", "주담대"], ["var(--accent)", "기준금리"]])) : "")
      + chart("전세가율", lineChart([{ vals: s.series.jeonse, color: "var(--accent)" }], D.weeks, { inc: D.incomplete, fmt: ratio }))
      + (m.moveIn ? chart("분양 입주 예정", barChart(m.moveIn.units, m.moveIn.months, { fmt: (v) => Math.round(v).toLocaleString() })) : "")
      + subTable((m.subs || []).slice(0, 15));
    $("#m-body").innerHTML = body;
    $("#modal").showModal();
    $("#modal").scrollTop = 0;
  }

  // ───── 목록 ─────
  function items() {
    let list = D.tabs[state.tab];
    const p = chipPick();
    if (p && p !== "전체") list = list.filter((z) => grp(z) === p);
    if (!state.sort) list = [...list].sort((a, b) => a.now.thin - b.now.thin);
    if (state.sort) {
      const k = state.sort, s = state.asc ? 1 : -1;
      list = [...list].sort((a, b) => {
        const va = k === "name" ? a.name : a.now[k], vb = k === "name" ? b.name : b.now[k];
        if (va == null) return 1;
        if (vb == null) return -1;
        return (va > vb ? 1 : va < vb ? -1 : 0) * s;
      });
    }
    return list;
  }

  function chipTypes() {
    return [...new Set(D.tabs[state.tab].map(grp).filter(Boolean))];
  }
  function chipPick() {
    const t = chipTypes();
    if (t.length < 2) return null;
    const all = state.tab === "zone" ? ["전체", ...t] : t;
    return all.includes(state.pick[state.tab]) ? state.pick[state.tab] : all[0];
  }

  // ───── 검색 ─────
  const flat = (x) => String(x).replace(/\s/g, "").toLowerCase();
  function renderSearch(q) {
    const k = flat(q);
    const agg = Object.values(D.tabs).flat().filter((it) => flat(it.name + (it.sub || "") + (it.gu || "")).includes(k)).slice(0, 15);
    const cx = (S || []).map((c, i) => [c, i]).filter(([c]) => flat(c.n + c.d + c.g).includes(k))
      .sort((a, b) => (a[0].k || 0) - (b[0].k || 0)).slice(0, 60);
    $("#chips").innerHTML = "";
    $("#list tbody").innerHTML = agg.map(row).join("") + cx.map(([c, i]) => `<tr data-cx="${i}">
        <td class="name">${esc(c.n)}<small>${esc(c.g)} · ${esc(c.d)}</small></td>
        <td class="num">${ppp(c.p)}</td>
        <td class="num ${cls(c.c)}" colspan="2">${pct(c.c)}</td>
        <td class="num hide-s"></td>
        <td class="num hide-s">${c.v.toLocaleString()}</td>
        <td class="spark hide-s"></td>
      </tr>`).join("");
  }
  function openComplex(i) {
    const c = S[i];
    $("#m-title").textContent = c.n;
    $("#m-sub").textContent = [c.g, c.d + (c.j ? ` ${c.j}` : ""), c.y ? `${c.y}년` : ""].filter(Boolean).join(" · ");
    $("#m-body").innerHTML = `<div class="kpis">
      ${kpi(c.k ? "대지지분 평당가" : "평당가", ppp(c.p))}${kpi("동일평형 직전 대비", pct(c.c), cls(c.c))}${kpi("거래 1년", c.v.toLocaleString())}
    </div><h3 class="m-sec">최근 거래</h3><table class="trades">
      <thead><tr><th>계약일</th><th class="num">${c.k ? "대지" : "면적"}</th><th class="num">층</th><th class="num">가격</th><th class="num">직전 대비</th></tr></thead>
      <tbody>${c.t.map((t) => `<tr><td>${t[0].slice(2).replaceAll("-", ".")}</td><td class="num">${t[1]}㎡</td><td class="num">${t[2]}</td>
        <td class="num">${won(t[3])}${t[5] ? '<span class="hi">신고가</span>' : ""}</td><td class="num ${cls(t[4])}">${pct(t[4])}</td></tr>`).join("")}</tbody></table>`;
    $("#modal").showModal();
    $("#modal").scrollTop = 0;
  }

  function row(it) {
    const n = it.now;
    const sub = it.type ? [it.gu, D.stages[it.stage], it.sub].filter(Boolean).join(" · ") : it.sub || "";
    const tag = it.type ? `<span class="tag">${esc(it.type)}</span>` : "";
    return `<tr data-id="${it.id}" class="${n.thin ? "thin" : ""}">
        <td class="name">${esc(it.name)}${tag}${sub ? `<small>${esc(sub)}</small>` : ""}</td>
        <td class="num">${ppp(n.ppp)}</td>
        <td class="num ${cls(n.chg4)}">${pct(n.chg4)}</td>
        <td class="num ${cls(n.chg12)}"><span class="arrow ${n.trend}">${arrow[n.trend]}</span>${pct(n.chg12)}</td>
        <td class="num hide-s">${ratio(n.jeonse)}</td>
        <td class="num hide-s">${n.vol4.toLocaleString()}</td>
        <td class="spark hide-s">${spark(it.series.idx, n.trend)}</td>
      </tr>`;
  }

  function renderList() {
    const q = $("#q").value.trim();
    if (q) return renderSearch(q);
    document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === state.tab));
    document.querySelectorAll("th[data-sort]").forEach((th) => {
      th.classList.toggle("sorted", th.dataset.sort === state.sort);
      th.classList.toggle("asc", th.dataset.sort === state.sort && state.asc);
    });
    const types = chipTypes(), cur = chipPick();
    $("#chips").innerHTML = cur
      ? (state.tab === "zone" ? ["전체", ...types] : types).map((t) => `<button class="${t === cur ? "on" : ""}" data-type="${t}">${t}</button>`).join("")
      : "";
    $("#list tbody").innerHTML = items().map(row).join("");
  }

  // ───── 모달 ─────
  function open(id) {
    const it = Object.values(D.tabs).flat().find((x) => x.id === id);
    if (!it) return;
    const n = it.now, land = it.basis === "land", m = D.market || {};
    $("#m-title").textContent = it.name;
    $("#m-sub").textContent = [it.type, it.gu, it.sub].filter(Boolean).join(" · ");

    const steps = it.type && D.stages ? `<div class="steps">${D.stages.map((s, i) =>
      `<div class="${i <= it.stage ? "done" : ""} ${i === it.stage ? "cur" : ""}">${s}</div>`).join("")}</div>` : "";

    const kpis = `<div class="kpis">
      ${kpi(land ? "대지지분 평당가" : "평당가", ppp(n.ppp))}
      ${kpi("4주", pct(n.chg4), cls(n.chg4))}
      ${kpi("12주", pct(n.chg12), cls(n.chg12))}
      ${kpi("1년", pct(n.chg52), cls(n.chg52))}
      ${kpi("동일평형 직전 대비", pct(n.pair), cls(n.pair))}
      ${kpi("신고가 비율", ratio(n.high4))}
      ${kpi("전세가율", ratio(n.jeonse))}
      ${n.rone12 != null ? kpi("부동산원 12주", pct(n.rone12, 2), cls(n.rone12)) : kpi("거래 4주", n.vol4.toLocaleString())}
    </div>`;
    const extra = [
      ["월세 비중", ratio(n.wolse), n.wolse], ["갱신 비율", ratio(n.renew), n.renew],
      ["갱신 보증금", pct(n.renewUp), n.renewUp, cls(n.renewUp)], ["해제율", ratio(n.cancel), n.cancel],
      ["미등기", ratio(n.unreg), n.unreg], ["법인 매수", ratio(n.corp), n.corp],
    ].filter((x) => x[2] != null);
    const kpis2 = extra.length ? `<div class="kpis">${extra.map((x) => kpi(x[0], x[1], x[3])).join("")}</div>` : "";
    const gsubs = it.id.startsWith("g-") ? (m.subs || []).filter((x) => x.gu === it.name).slice(0, 10) : [];

    const color = `var(--${n.trend === "flat" ? "accent" : n.trend})`;
    const inc = D.incomplete;
    const charts =
      chart("가격지수", lineChart([{ vals: it.series.idx, color }], D.weeks, { inc, events: m.events, fmt: (v) => v.toFixed(1) }))
      + chart(land ? "대지지분 평당가" : "평당가", lineChart([{ vals: it.series.ppp, color: "var(--muted)" }], D.weeks, { inc, H: 150, fmt: (v) => Math.round(v).toLocaleString() }))
      + chart("거래량", barChart(it.series.vol, D.weeks, { inc }))
      + chart("전세가율", lineChart([{ vals: it.series.jeonse, color: "var(--accent)" }], D.weeks, { inc, H: 150, fmt: ratio }))
      + chart("신고가 비율", lineChart([{ vals: it.series.high, color: "var(--up)" }], D.weeks, { inc, H: 150, fmt: ratio }))
      + chart("월세 비중", lineChart([{ vals: it.series.wolse || [], color: "var(--muted)" }], D.weeks, { inc, H: 150, fmt: ratio }));

    const trades = it.recent.length ? `<h3 class="m-sec">최근 거래</h3><table class="trades">
      <thead><tr><th>계약일</th><th>단지</th><th class="num">${land ? "대지" : "면적"}</th><th class="num hide-s">층</th><th class="num">가격</th><th class="num">직전 대비</th></tr></thead>
      <tbody>${it.recent.map((t, i) => `<tr data-rt="${i}">
        <td>${t.d.slice(5).replace("-", ".")}</td>
        <td>${esc(t.name)}</td>
        <td class="num">${(land ? t.land : t.area) ?? "–"}㎡</td>
        <td class="num hide-s">${t.floor}</td>
        <td class="num">${won(t.price)}${t.high ? '<span class="hi">신고가</span>' : ""}</td>
        <td class="num ${cls(t.pair)}">${pct(t.pair)}</td>
      </tr>`).join("")}</tbody></table>` : "";

    $("#m-body").innerHTML = steps + kpis + kpis2 + charts + trades + subTable(gsubs);
    const find = (t) => S.findIndex((c) => c.n === t.name && c.g === t.gu && c.d === t.dong && (t.k === "rh" ? c.k && c.j === t.jibun : !c.k));
    loadSearch().then(() => {
      if (!S) return;
      document.querySelectorAll("#m-body tr[data-rt]").forEach((tr) => {
        const i = find(it.recent[+tr.dataset.rt]);
        if (i >= 0) tr.dataset.cx = i; else tr.classList.add("still");
      });
    });
    $("#modal").showModal();
    $("#modal").scrollTop = 0;
  }

  // ───── 이벤트 ─────
  $("#strip").addEventListener("click", (e) => { if (e.target.closest("[data-market]")) openMarket(); });
  $("#tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $("#q").value = "";
    state.tab = b.dataset.tab;
    store.set("tab", state.tab);
    renderList();
  });
  $("#chips").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    state.pick[state.tab] = b.dataset.type;
    renderList();
  });
  $("#list thead").addEventListener("click", (e) => {
    const th = e.target.closest("th[data-sort]");
    if (!th) return;
    const k = th.dataset.sort;
    if (state.sort === k) state.asc = !state.asc;
    else { state.sort = k; state.asc = k === "name"; }
    renderList();
  });
  $("#list tbody").addEventListener("click", (e) => {
    const cx = e.target.closest("tr[data-cx]");
    if (cx) return openComplex(+cx.dataset.cx);
    const tr = e.target.closest("tr[data-id]");
    if (tr) open(tr.dataset.id);
  });
  function loadSearch() {
    if (!sLoad) sLoad = fetch("data/search.json", { cache: "no-cache" }).then((r) => r.json()).then((d) => { S = d; }).catch(() => {});
    return sLoad;
  }
  $("#q").addEventListener("input", () => {
    if (!D) return;
    if (!S) loadSearch().then(renderList);
    renderList();
  });
  $("#m-body").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-cx]");
    if (tr) openComplex(+tr.dataset.cx);
  });
  $("#m-close").addEventListener("click", () => $("#modal").close());
  $("#modal").addEventListener("click", (e) => { if (e.target === $("#modal")) $("#modal").close(); });

  fetch("data/summary.json", { cache: "no-cache" })
    .then((r) => r.json())
    .then((data) => {
      D = data;
      const empty = Object.keys(D.tabs).filter((k) => !D.tabs[k].length);
      empty.forEach((k) => { const b = document.querySelector(`[data-tab="${k}"]`); if (b) b.hidden = true; });
      const saved = store.get("tab");
      if (saved && D.tabs[saved]?.length) state.tab = saved;
      $("#meta").innerHTML = `${D.updated.replaceAll("-", ".")}${D.sample ? '<span class="badge">샘플</span>' : ""}`;
      renderStrip();
      renderList();
    });
})();
