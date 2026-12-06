/* =====================================================================
 * graph.js —— 推演图谱（多主体推演的图谱化展示）
 *
 * 借鉴 MiroFish GraphPanel 的力导向图谱（点 = 实体，线 = 关系，可拖拽缩放、点选看详情），
 * 针对产业链推演做了三处改造：
 *   1. 分层力导向：产品节点按「距冲击源的传导层数」排成列，因果方向从左到右一眼可读；
 *      企业 / 政府主体作为卫星挂在所在环节旁边（政府挂在冲击源上方）。
 *   2. 时间回放：节点颜色 = 该期冲击强度；有冲击的依赖边流动；主体在出手那一期闪烁并标出动作；
 *      切换供应商 / 保供协调 / 扶持政策生效后，被提升可替代度的边变成绿色。
 *   3. 行动后 vs 不行动：同一张图切换两套序列，直接看主体行动的作用。
 * 纯原生 JS + SVG，无第三方依赖（与平台「标准库 + 原生前端」一致）。所有数字来自引擎结果，图谱只做展示。
 * ===================================================================== */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const el = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs || {}) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const ROLE_C = { subject: '#C0573E', alt_supplier: '#2C7756', downstream: '#5546A6', government: '#1E5D69' };
  const ROLE_CN = { subject: '事件主体', alt_supplier: '替代供给方', downstream: '下游使用方', government: '政府' };
  const ACT_CN = { draw_inventory: '动用库存', switch_supplier: '切换供应商', expand_capacity: '扩产', report_gov: '上报政府', wait: '观望', coordinate_supply: '保供协调', issue_policy: '扶持政策', launch_recruit: '补链招商' };
  const SUB_ACTS = new Set(['switch_supplier', 'coordinate_supply', 'issue_policy']);

  // 冲击强度 → 颜色：0 为浅灰，越强越深的紫（与影响推演页同一色系）
  function heat(v, max) {
    if (!(v > 0)) return '#EEF0F3';
    const k = Math.min(1, v / (max || 1)), a = [236, 233, 247], b = [61, 45, 140];
    return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * Math.pow(k, 0.7))).join(',')})`;
  }
  function rng(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); }
  function spark(a, b, w, h) {
    const m = Math.max(...a, ...b, 1e-6), X = (i) => (i / Math.max(1, a.length - 1)) * w, Y = (v) => h - (v / m) * (h - 4) - 2;
    const line = (s) => s.map((v, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join('');
    return `<svg width="${w}" height="${h}"><path d="${line(b)}" fill="none" stroke="#C9C2E8" stroke-width="1.5" stroke-dasharray="3 2"/><path d="${line(a)}" fill="none" stroke="#5546A6" stroke-width="1.8"/></svg>`;
  }

  /* ------------------------------------------------------------ 数据 → 图 */
  function build(sim) {
    const G = sim.graph, src = G.source;
    // 还没运行（第 2 步）：用全零序列，只展示结构
    const P0 = (sim.env && sim.env.config.periods) || 12, Z = () => ({ rounds: Array(P0).fill({}), source: Array(P0).fill(0), series: {}, agent_exposure: {}, actions: [] });
    const run = sim.run || Z(), base = sim.baseline || Z();
    const ids = new Set(Object.keys(G.nodes)); ids.add(src);
    G.edges.forEach((e) => { ids.add(e.source); ids.add(e.target); });
    // 传导层数：从冲击源沿依赖边 BFS
    const out = {}; G.edges.forEach((e) => (out[e.source] = out[e.source] || []).push(e.target));
    const depth = { [src]: 0 }, q = [src];
    while (q.length) { const u = q.shift(); for (const v of out[u] || []) if (depth[v] == null) { depth[v] = depth[u] + 1; q.push(v); } }
    const maxD = Math.max(1, ...Object.values(depth));
    const T = run.rounds.length;
    const zero = Array(T).fill(0);
    const hit = Object.fromEntries((G.hits || []).map((h) => [h.concept, h]));
    const nodes = [...ids].map((id) => ({
      id, kind: 'product', name: (G.nodes[id] || {}).name || id, depth: depth[id] != null ? depth[id] : maxD + 1, source: id === src,
      run: id === src ? run.source : (run.series[id] || zero), base: id === src ? base.source : (base.series[id] || zero), hit: hit[id],
    }));
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const acts = {}; run.actions.forEach((a) => (acts[a.agent_id] = acts[a.agent_id] || []).push(a));
    const agents = sim.env.agents.map((a) => ({
      id: a.id, kind: 'agent', agent: a, name: a.name, role: a.role, anchor: a.concept && byId[a.concept] ? a.concept : src, gov: a.kind === 'government',
      run: run.agent_exposure[a.id] || null, base: base.agent_exposure[a.id] || null, acts: acts[a.id] || [],
    }));
    const links = G.edges.filter((e) => byId[e.source] && byId[e.target]).map((e) => ({ ...e, s: byId[e.source], t: byId[e.target], sub_from: Infinity }));
    // 可替代度提升的生效期：切换供应商只影响所在环节的入边；保供协调 / 扶持政策影响全部边
    run.actions.filter((a) => SUB_ACTS.has(a.action) && a.effective_at != null).forEach((a) => {
      const ag = sim.env.agents.find((x) => x.id === a.agent_id);
      links.forEach((l) => { if (a.action !== 'switch_supplier' || (ag && l.target === ag.concept)) l.sub_from = Math.min(l.sub_from, a.effective_at); });
    });
    const maxImpact = Math.max(1e-6, ...nodes.filter((n) => !n.source).flatMap((n) => n.base.concat(n.run)));
    return { nodes, agents, links, byId, maxD, T, src, maxImpact, duration: sim.env.config.duration };
  }

  /* ------------------------------------------------------------ 分层力导向布局（确定性：固定随机种子） */
  function layout(g, W, H) {
    const r = rng(7), lastD = Math.max(...g.nodes.map((n) => n.depth)), colX = (d) => 80 + (d / Math.max(1, lastD)) * (W - 200);
    const cols = {}; g.nodes.forEach((n) => (cols[n.depth] = cols[n.depth] || []).push(n));
    // 密集列交错排成两条竖线，避免标签互相压住
    Object.values(cols).forEach((c) => c.forEach((n, i) => { n.ox = c.length > 6 ? (i % 2 ? 46 : -46) : 0; n.x = colX(n.depth) + n.ox; n.y = n.y0 = 44 + (H - 150) * (i + 0.5) / c.length; }));
    g.nodes.forEach((n) => {
      const pk = Math.max(...n.base, 0);
      n.r = n.source ? 24 : 13 + 11 * Math.sqrt(pk / g.maxImpact);
    });
    g.agents.forEach((a) => { const n = g.byId[a.anchor]; a.r = a.gov ? 11 : 7; a.x = n.x + (r() - 0.5) * 60; a.y = n.y + (a.gov ? -70 : (r() - 0.5) * 60); });
    const all = g.nodes.concat(g.agents);
    for (let it = 0; it < 360; it++) {
      const alpha = 1 - it / 360;
      for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
        const a = all[i], b = all[j]; let dx = b.x - a.x, dy = b.y - a.y, d2 = dx * dx + dy * dy || 0.01, d = Math.sqrt(d2);
        const k = (a.kind === 'product' && b.kind === 'product' ? 2600 : 520) / d2 * alpha;
        dx /= d; dy /= d; a.x -= dx * k; a.y -= dy * k; b.x += dx * k; b.y += dy * k;
        const min = a.r + b.r + (a.kind === 'agent' && b.kind === 'agent' ? 4 : a.kind === 'product' && b.kind === 'product' ? 30 : 10);
        if (d < min) { const p = (min - d) / 2; a.x -= dx * p; a.y -= dy * p; b.x += dx * p; b.y += dy * p; }
      }
      g.links.forEach((l) => { const dy = l.t.y - l.s.y; l.s.y += dy * 0.003 * alpha; l.t.y -= dy * 0.003 * alpha; });
      g.nodes.forEach((n) => { n.x += (colX(n.depth) + n.ox - n.x) * 0.25; n.y += (n.y0 - n.y) * 0.02; });   // 轻微回到初始均匀位置，保持铺满
      g.agents.forEach((a) => {
        const n = g.byId[a.anchor], ty = a.gov ? n.y - n.r - 46 : n.y, dx = n.x - a.x, dy = ty - a.y, d = Math.hypot(dx, dy) || 1, rest = a.gov ? 0 : n.r + 26;
        const f = (d - rest) / d * 0.2; a.x += dx * f; a.y += dy * f;
      });
      all.forEach((n) => { n.x = Math.max(30, Math.min(W - 30, n.x)); n.y = Math.max(44, Math.min(H - 96, n.y)); });
    }
  }

  /* ------------------------------------------------------------ 挂载 */
  function mount(host, sim, opts) {
    opts = Object.assign({ height: 560, timeline: true }, opts || {});
    const g = build(sim), W = Math.max(760, Math.min(1400, (host.clientWidth || 1000) - (host.clientWidth > 1100 ? 300 : 10)));
    const colN = {}; g.nodes.forEach((n) => (colN[n.depth] = (colN[n.depth] || 0) + 1 + g.agents.filter((a) => a.anchor === n.id && !a.gov).length / 4));
    const H = Math.max(opts.height, Math.round(Math.max(...Object.values(colN)) * 50 + 140));
    layout(g, W, H);
    const st = { t: opts.t != null ? opts.t : 0, mode: 'run', labels: false, sel: null, play: null, k: 1, tx: 0, ty: 0 };
    host.innerHTML = `<div class="kg">
      <div class="kg-bar">
        ${opts.timeline ? `<button class="btn sm" data-kg="play">▶ 播放</button>
        <input type="range" class="kg-t" min="0" max="${g.T - 1}" value="${st.t}">
        <span class="kg-tl tn"></span>
        <span class="kg-seg"><button data-kg-mode="run" class="on">行动后</button><button data-kg-mode="base">不行动</button></span>` : '<span class="muted sm">主体挂在所在环节旁；运行推演后可回放冲击与行动</span>'}
        <label class="kg-ck"><input type="checkbox" data-kg="labels"> 主体名称</label>
        <button class="btn sm" data-kg="fit">复位</button>
      </div>
      <div class="kg-wrap"><div class="kg-body"><svg class="kg-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet"></svg>
        <div class="kg-legend">
          <span><i style="background:#B4432E"></i>冲击源</span><span><i class="grad"></i>环节冲击 弱 → 强</span>
          ${Object.entries(ROLE_C).map(([k, c]) => `<span><i class="ring" style="border-color:${c}"></i>${ROLE_CN[k]}</span>`).join('')}
          <span><i class="ln flow"></i>冲击传导中</span><span><i class="ln sub"></i>可替代度已提升</span>
        </div>
        <div class="kg-hint muted xs">拖拽节点 · 滚轮缩放 · 拖空白平移 · 点击看详情</div>
      </div><div class="kg-side"></div></div></div>`;
    const svg = host.querySelector('svg'), side = host.querySelector('.kg-side');
    const defs = el('defs', {}, svg);
    defs.innerHTML = `<marker id="kgArrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#B9B3D6"/></marker>
      <marker id="kgArrowG" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#2C7756"/></marker>
      <filter id="kgGlow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>`;
    const vp = el('g', {}, svg);
    // 列标题：传导层
    const cols = el('g', {}, vp);
    const lastD = Math.max(...g.nodes.map((n) => n.depth));
    for (let d = 0; d <= lastD; d++) {
      const x = 80 + (d / Math.max(1, lastD)) * (W - 200);
      el('line', { x1: x, y1: 26, x2: x, y2: H - 10, stroke: '#EFEDE7', 'stroke-dasharray': '2 5' }, cols);
      el('text', { x, y: 18, 'text-anchor': 'middle', 'font-size': 11, fill: '#8A939D', 'letter-spacing': 1 }, cols).textContent = d === 0 ? '冲击源' : d > g.maxD ? '未连通' : `第 ${d} 层传导`;
    }
    const gL = el('g', {}, vp), gA = el('g', {}, vp), gN = el('g', {}, vp), gT = el('g', {}, vp);
    // 依赖边
    g.links.forEach((l) => {
      l.el = el('path', { fill: 'none', stroke: '#D7D2EA', 'stroke-width': 1 + l.dependency * 2.2, 'marker-end': 'url(#kgArrow)', class: 'kg-edge' }, gL);
      l.el.appendChild(el('title')).textContent = `${l.s.name} → ${l.t.name}\n依赖度 ${l.dependency} · 可替代度 ${l.substitutability} · 时滞 ${l.lead_time} 期${l.status === 'candidate' ? ' · 候选' : ''}`;
    });
    // 主体 → 环节的挂接线
    g.agents.forEach((a) => { a.lk = el('line', { stroke: ROLE_C[a.role], 'stroke-opacity': 0.28, 'stroke-width': 1, 'stroke-dasharray': a.gov ? '3 3' : '' }, gA); });
    // 产品节点
    g.nodes.forEach((n) => {
      n.g = el('g', { class: 'kg-node', 'data-id': n.id }, gN);
      n.halo = el('circle', { r: n.r + 5, fill: 'none', stroke: '#B4432E', 'stroke-opacity': 0, 'stroke-width': 2 }, n.g);
      n.c = el('circle', { r: n.r, stroke: '#fff', 'stroke-width': 2 }, n.g);
      n.v = el('text', { 'text-anchor': 'middle', dy: 4, 'font-size': 10.5, 'font-weight': 600 }, n.g);
      n.lb = el('text', { 'text-anchor': 'middle', y: n.r + 14, 'font-size': 12, fill: '#18212B', class: 'kg-lb' }, n.g);
      n.lb.textContent = String(n.name).slice(0, 9);
    });
    // 主体节点
    g.agents.forEach((a) => {
      a.g = el('g', { class: 'kg-node kg-agent', 'data-id': a.id }, gN);
      a.pulse = el('circle', { r: a.r + 2, fill: 'none', stroke: ROLE_C[a.role], 'stroke-width': 2, opacity: 0 }, a.g);
      a.c = a.gov ? el('rect', { x: -a.r, y: -a.r, width: a.r * 2, height: a.r * 2, rx: 4, fill: '#fff', stroke: ROLE_C[a.role], 'stroke-width': 2.5 }, a.g)
                  : el('circle', { r: a.r, fill: '#fff', stroke: ROLE_C[a.role], 'stroke-width': 2.2 }, a.g);
      a.lb = el('text', { x: a.r + 4, dy: 4, 'font-size': 10.5, fill: '#47525E', class: 'kg-alb' }, a.g);
      a.lb.textContent = a.gov ? a.name : String(a.name).replace(/(股份)?有限(责任)?公司$/, '').slice(0, 8);
      a.tag = el('g', { opacity: 0 }, gT);
      a.tagR = el('rect', { rx: 9, height: 18, fill: ROLE_C[a.role] }, a.tag);
      a.tagT = el('text', { 'font-size': 10.5, fill: '#fff', dy: 13, x: 7 }, a.tag);
    });

    function geom() {
      g.links.forEach((l) => {
        const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y, d = Math.hypot(dx, dy) || 1;
        const x1 = l.s.x + dx / d * l.s.r, y1 = l.s.y + dy / d * l.s.r, x2 = l.t.x - dx / d * (l.t.r + 4), y2 = l.t.y - dy / d * (l.t.r + 4);
        const cx = (x1 + x2) / 2 - dy * 0.12, cy = (y1 + y2) / 2 + dx * 0.12;
        l.el.setAttribute('d', `M${x1},${y1} Q${cx},${cy} ${x2},${y2}`);
      });
      g.agents.forEach((a) => { const n = g.byId[a.anchor]; a.lk.setAttribute('x1', a.x); a.lk.setAttribute('y1', a.y); a.lk.setAttribute('x2', n.x); a.lk.setAttribute('y2', n.y); a.g.setAttribute('transform', `translate(${a.x},${a.y})`); });
      g.nodes.forEach((n) => n.g.setAttribute('transform', `translate(${n.x},${n.y})`));
    }

    function paint() {
      const t = st.t, key = st.mode;
      g.nodes.forEach((n) => {
        const v = n[key][t] || 0;
        n.c.setAttribute('fill', n.source ? (v > 0 ? '#B4432E' : '#E8C9C1') : heat(v, g.maxImpact));
        const dark = n.source ? v > 0 : v / g.maxImpact > 0.45;
        n.v.setAttribute('fill', dark ? '#fff' : '#47525E');
        n.v.textContent = v > 0 ? v.toFixed(2) : '';
        n.halo.setAttribute('stroke-opacity', n.source && v > 0 ? 0.5 : 0);
      });
      g.links.forEach((l) => {
        const flowing = (l.s[key][t] || 0) > 0 && (l.s.source || (l.t[key][Math.min(t + l.lead_time, g.T - 1)] || 0) > 0 || l.s.source);
        const sub = key === 'run' && t >= l.sub_from;
        l.el.setAttribute('stroke', sub ? '#2C7756' : flowing ? '#8E80D6' : '#D7D2EA');
        l.el.setAttribute('marker-end', sub ? 'url(#kgArrowG)' : 'url(#kgArrow)');
        l.el.classList.toggle('flow', !!flowing);
        l.el.setAttribute('stroke-opacity', sub || flowing ? 0.95 : 0.7);
      });
      g.agents.forEach((a) => {
        const now = key === 'run' ? a.acts.filter((x) => x.round === t && x.action !== 'wait') : [];
        const exp = a[key] ? a[key][t] || 0 : 0;
        a.c.setAttribute('fill', exp > 0 ? heat(exp, g.maxImpact) : '#fff');
        a.pulse.classList.toggle('kg-pulse', now.length > 0);
        a.pulse.setAttribute('opacity', now.length ? 1 : 0);
        if (now.length) {
          a.tagT.textContent = now.map((x) => ACT_CN[x.action]).join(' · ');
          const w = a.tagT.getComputedTextLength() + 14;
          a.tagR.setAttribute('width', w); a.tag.setAttribute('transform', `translate(${a.x - w / 2},${a.y - a.r - 24})`); a.tag.setAttribute('opacity', 1);
        } else a.tag.setAttribute('opacity', 0);
        a.lb.style.display = st.labels || a.gov || now.length || st.sel === a.id ? '' : 'none';
      });
      if (opts.timeline) {
        const nAct = key === 'run' ? sim.run.actions.filter((x) => x.round === t && x.action !== 'wait').length : 0;
        host.querySelector('.kg-tl').innerHTML = `第 <b>${t}</b> / ${g.T - 1} 期 · 冲击源强度 <b>${(g.byId[g.src][key][t] || 0).toFixed(2)}</b>${t < g.duration ? '' : '（已解除）'} · ${key === 'run' ? `本期动作 <b>${nAct}</b>` : '主体不行动'}`;
        host.querySelector('.kg-t').value = t;
      }
      side.innerHTML = st.sel ? detail(st.sel) : overview();
    }

    function overview() {
      const S2 = sim.summary;
      if (!S2) return `<h4>推演图谱</h4><p class="sm ink2">${g.nodes.length} 个产品环节、${g.links.length} 条依赖边、${g.agents.length} 个主体。点击节点看详情。</p>`;
      const t = st.t, top = g.nodes.filter((n) => !n.source).map((n) => [n, n[st.mode][t] || 0]).filter((x) => x[1] > 0).sort((a, b) => b[1] - a[1]).slice(0, 5);
      return `<h4>第 ${t} 期</h4><div class="sm ink2">${top.length ? '受冲击最重的环节：' : '本期没有环节受到冲击。'}</div>
        ${top.map(([n, v]) => `<div class="kg-row" data-kg-sel="${esc(n.id)}"><span>${esc(n.name)}</span><b class="tn">${v.toFixed(3)}</b></div>`).join('')}
        <div class="kg-sep"></div><div class="sm"><b>全程</b>：省内主体累计冲击 ${S2.exposure_base.toFixed(2)} → <b>${S2.exposure_run.toFixed(2)}</b>（降低 ${Math.round(S2.exposure_cut * 100)}%）</div>
        <div class="muted xs" style="margin-top:6px">${sim.run.actions.filter((x) => x.action !== 'wait').length} 个动作；绿色边 = 切换供应商、保供协调或扶持政策生效后可替代度被提升的依赖。</div>`;
    }

    function detail(id) {
      const n = g.byId[id];
      if (n) {
        const ag = g.agents.filter((a) => a.anchor === id && !a.gov);
        const ins = g.links.filter((l) => l.t === n), outs = g.links.filter((l) => l.s === n);
        return `<div class="kg-x" data-kg-sel="">×</div><div class="muted xs">${n.source ? '冲击源' : '产品环节'} · 第 ${n.depth} 层</div><h4>${esc(n.name)}</h4>
          <div class="sm">第 ${st.t} 期冲击：行动后 <b>${(n.run[st.t] || 0).toFixed(3)}</b> · 不行动 ${(n.base[st.t] || 0).toFixed(3)}</div>
          <div class="kg-spark">${spark(n.run, n.base, 220, 46)}<div class="muted xs">实线 行动后 · 虚线 不行动（逐期）</div></div>
          ${n.hit ? `<div class="sm">影响推演：峰值 ${n.hit.peak}（第 ${n.hit.peak_period} 期）· ${esc(n.hit.level)}<div class="muted xs">路径 ${n.hit.path.map((p) => esc((g.byId[p] || {}).name || p)).join(' → ')}</div></div>` : ''}
          <div class="kg-sep"></div><div class="xs muted">上游 ${ins.length} · 下游 ${outs.length}</div>
          ${outs.slice(0, 6).map((l) => `<div class="kg-row" data-kg-sel="${esc(l.t.id)}"><span>→ ${esc(l.t.name)}</span><span class="muted xs">依赖 ${l.dependency} · 替代 ${l.substitutability}</span></div>`).join('')}
          ${ag.length ? `<div class="kg-sep"></div><div class="xs muted">本环节的省内主体 ${ag.length}</div>${ag.map((a) => `<div class="kg-row" data-kg-sel="${a.id}"><span><i class="kg-dot" style="border-color:${ROLE_C[a.role]}"></i>${esc(a.name.slice(0, 14))}</span><span class="muted xs">${a.acts.filter((x) => x.action !== 'wait').map((x) => ACT_CN[x.action]).join('、') || '无动作'}</span></div>`).join('')}` : ''}`;
      }
      const a = g.agents.find((x) => x.id === id); if (!a) return overview();
      const A = a.agent;
      return `<div class="kg-x" data-kg-sel="">×</div><div class="muted xs"><i class="kg-dot" style="border-color:${ROLE_C[a.role]}"></i>${ROLE_CN[a.role]} · ${esc(A.id)}</div><h4>${esc(a.name)}</h4>
        <div class="xs muted">${esc(A.city || '')} ${A.concept_name ? '· ' + esc(A.concept_name) : ''}${A.capacity_share != null ? ' · 份额 ' + (A.capacity_share * 100).toFixed(1) + '%' : ''}${A.inventory_months ? ' · 库存 ' + A.inventory_months + ' 月' : ''}</div>
        <p class="sm ink2" style="margin:6px 0">${esc(A.persona)}</p>
        ${a.run ? `<div class="kg-spark">${spark(a.run, a.base, 220, 42)}<div class="muted xs">自身承受冲击：实线 行动后 · 虚线 不行动</div></div>` : ''}
        <div class="kg-sep"></div><div class="xs muted">动作（${a.acts.filter((x) => x.action !== 'wait').length}）</div>
        ${a.acts.filter((x) => x.action !== 'wait').map((x) => `<div class="kg-act ${x.round === st.t ? 'now' : ''}" data-kg-t="${x.round}"><b>T${x.round}</b> ${ACT_CN[x.action]}${x.decided_by === 'llm' ? ' <span class="pill ai">AI</span>' : ''}<div class="xs ink2">${esc(x.reason)}</div><div class="xs muted">→ ${esc(x.effect)}</div></div>`).join('') || '<div class="muted sm">全程观望</div>'}`;
    }

    // ------------- 交互：拖拽节点 / 平移 / 缩放 / 点选
    const apply = () => vp.setAttribute('transform', `translate(${st.tx},${st.ty}) scale(${st.k})`);
    const pt = (ev) => { const r = svg.getBoundingClientRect(), s = W / r.width; return { x: (ev.clientX - r.left) * s, y: (ev.clientY - r.top) * (H / r.height) }; };
    let drag = null;
    svg.addEventListener('pointerdown', (ev) => {
      const ge = ev.target.closest('.kg-node'), p = pt(ev);
      const obj = ge && (g.byId[ge.dataset.id] || g.agents.find((a) => a.id === ge.dataset.id));
      drag = obj ? { obj, p, ox: obj.x, oy: obj.y, moved: false } : { pan: true, p, tx: st.tx, ty: st.ty, moved: false };
      svg.setPointerCapture(ev.pointerId);
    });
    svg.addEventListener('pointermove', (ev) => {
      if (!drag) return; const p = pt(ev), dx = p.x - drag.p.x, dy = p.y - drag.p.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      if (drag.obj) { drag.obj.x = drag.ox + dx / st.k; drag.obj.y = drag.oy + dy / st.k; geom(); paint(); }
      else { st.tx = drag.tx + dx; st.ty = drag.ty + dy; apply(); }
    });
    svg.addEventListener('pointerup', () => {
      if (drag && drag.obj && !drag.moved) { st.sel = st.sel === drag.obj.id ? null : drag.obj.id; highlight(); paint(); }
      else if (drag && drag.pan && !drag.moved) { st.sel = null; highlight(); paint(); }
      drag = null;
    });
    svg.addEventListener('wheel', (ev) => {
      ev.preventDefault(); const p = pt(ev), k = Math.max(0.4, Math.min(3, st.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
      st.tx = p.x - (p.x - st.tx) * (k / st.k); st.ty = p.y - (p.y - st.ty) * (k / st.k); st.k = k; apply();
    }, { passive: false });
    function highlight() {
      const id = st.sel, keep = new Set();
      if (id) {
        keep.add(id);
        const a = g.agents.find((x) => x.id === id); if (a) keep.add(a.anchor);
        g.links.forEach((l) => { if (l.s.id === id || l.t.id === id) { keep.add(l.s.id); keep.add(l.t.id); } });
        g.agents.forEach((x) => { if (x.anchor === id) keep.add(x.id); });
      }
      const dim = (o) => id && !keep.has(o.id);
      g.nodes.forEach((n) => n.g.style.opacity = dim(n) ? 0.18 : 1);
      g.agents.forEach((x) => { x.g.style.opacity = dim(x) ? 0.12 : 1; x.lk.style.opacity = dim(x) ? 0.1 : 1; });
      g.links.forEach((l) => l.el.style.opacity = id && !(keep.has(l.s.id) && keep.has(l.t.id) && (l.s.id === id || l.t.id === id || (g.agents.find((x) => x.id === id) || {}).anchor === l.t.id || (g.agents.find((x) => x.id === id) || {}).anchor === l.s.id)) ? 0.1 : 1);
    }

    host.addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-kg],[data-kg-mode],[data-kg-sel],[data-kg-t]'); if (!b || !host.contains(b)) return;
      if (b.dataset.kgMode) { st.mode = b.dataset.kgMode; host.querySelectorAll('[data-kg-mode]').forEach((x) => x.classList.toggle('on', x === b)); return paint(); }
      if (b.dataset.kgSel != null) { st.sel = b.dataset.kgSel || null; highlight(); return paint(); }
      if (b.dataset.kgT != null) { st.t = +b.dataset.kgT; return paint(); }
      if (b.dataset.kg === 'fit') { st.k = 1; st.tx = 0; st.ty = 0; apply(); st.sel = null; highlight(); return paint(); }
      if (b.dataset.kg === 'play') {
        if (st.play) { clearInterval(st.play); st.play = null; b.textContent = '▶ 播放'; return; }
        if (st.t >= g.T - 1) st.t = 0;
        b.textContent = '❚❚ 暂停'; paint();
        st.play = setInterval(() => {
          if (!document.body.contains(host)) return clearInterval(st.play);
          if (st.t >= g.T - 1) { clearInterval(st.play); st.play = null; b.textContent = '▶ 播放'; return; }
          st.t++; paint();
        }, 1100);
      }
    });
    host.addEventListener('input', (ev) => { if (ev.target.classList.contains('kg-t')) { st.t = +ev.target.value; paint(); } });
    host.addEventListener('change', (ev) => { if (ev.target.dataset.kg === 'labels') { st.labels = ev.target.checked; paint(); } });

    geom(); paint();
    return { state: st, graph: g, setT: (t) => { st.t = t; paint(); }, setMode: (m) => { st.mode = m; host.querySelectorAll('[data-kg-mode]').forEach((x) => x.classList.toggle('on', x.dataset.kgMode === m)); paint(); }, select: (id) => { st.sel = id; highlight(); paint(); } };
  }

  window.WLPGraph = { mount, build };
})();
