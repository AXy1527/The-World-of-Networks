/* =====================================================================
 * app.js —— 网链世界平台前端（只调本平台 /api/*）
 *
 * 两条主线：
 *   事件 → 影响：事件库浏览（本体实时事件 + 原库历史事件，跨源同一列表）→ 事件详情 → 推演影响 → 波及的产业链 → 项目策划
 *   项目 → 方案：项目策划（链图 + 原清单项目）→ 关掉 / 替换 / 新增项目 → 与原清单、不行动对比；可叠加事件冲击
 * ===================================================================== */
(function () {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const f3 = (x) => (x == null ? '—' : Number(x).toFixed(3));
  const f2 = (x) => (x == null ? '—' : Number(x).toFixed(2));
  const pct = (x) => (x == null ? '—' : Math.round(x * 100) + '%');
  const n0 = (x) => Number(x || 0).toLocaleString('zh-CN');
  const day = (s) => String(s || '').slice(0, 10);
  const toast = (t) => { const e = $('#toast'); e.textContent = t; e.classList.add('on'); clearTimeout(e._t); e._t = setTimeout(() => e.classList.remove('on'), 2800); };
  // /world/ 反向代理部署时 API 也要带同样的前缀；直接访问根路径时保持 /api。
  const BASE = location.pathname.startsWith('/world') ? '/world' : '';
  async function api(path, body) {
    const r = await fetch(BASE + '/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.status);
    return j;
  }
  const R5 = ['缺位', '薄弱', '一般', '较强', '领先'];
  const CATS = ['材料构成', '生产设备', '设计软件与工具', '供给配套', '组件构成', '重点产品', '系统集成', '部署应用', '服务交付', '数据供给', '技术赋能'];
  const SEG = (c) => (CATS.indexOf(c) < 4 ? '上游' : CATS.indexOf(c) < 7 ? '中游' : '下游');
  const ENGINES = [['S1', 'supply_cut', '供给中断', -1], ['S3', 'supply_cut', '产能收缩', -1], ['S2', 'capacity_expand', '产能扩张', 1], ['D1', 'demand_shift', '需求扩张', 1],
    ['D2', 'demand_shift', '需求收缩', -1], ['T1', 'tech_substitution', '技术替代', 1], ['P1', 'policy_support', '政策扶持', 1], ['L1', 'firm_migration', '产能迁移', -1]];

  const S = { view: 'events', ev: { tier: 'all', type: '', q: '', sel: null }, node: 'B4.02.04', out: null, what: null, pl: null, cache: {}, replay: null, gov: 'exact',
    mon: { tab: 'overview', q: '', from: '', to: '', board: '', track: '', chain: '', category: '', impact: '', origin: '', node: '', days: 30,
      cursor: null, nextCursor: null, selected: null, chainNo: null, briefId: null, newKey: null,
      ask: null, askScope: {}, askQ: '', subMsg: null, cog: 'coverage',
      evo: 'proposals', evoKind: '', evoStatus: 'candidate', evoSel: null, evoFocusKind: '', evoSelChain: null, evoSvgLabels: false, evoSvgNodeLabels: false } };
  const cache = async (k, f) => (S.cache[k] = S.cache[k] || (await f()));
  const invalidate = (...ks) => { if (!ks.length) S.cache = {}; else ks.forEach((k) => delete S.cache[k]); };

  /* ---------- 大模型 ---------- */
  const llmInfo = () => cache('llm', () => api('/llm'));
  const aiTag = '<span class="pill ai">AI</span>';
  const llmOff = (what) => `<div class="note">${what}需要大模型。在 <span class="mono">config/llm.env</span> 填写 <span class="mono">LLM_API_KEY</span>（DeepSeek）后重启服务即可使用；未配置时平台按规则运行。</div>`;
  function llmBlock(L) {
    if (!L) return '';
    if (L.error) return `<div class="note neg" style="margin-top:10px">大模型抽取失败，已按规则处理：${esc(L.error)}</div>`;
    const F = L.fields || {}, lab = { event_type: '类型', subject: '主体', object: '客体', direction: '方向', concept: '产业环节', magnitude: '强度', duration: '持续（月）' };
    return `<div class="ai-box"><div class="row" style="margin-bottom:6px">${aiTag}<b class="sm">大模型抽取</b><span class="muted xs">${esc(L.model || '')} · 每项附原文引用，知识状态 I</span></div>
      ${L.rationale ? `<div class="sm" style="margin-bottom:6px">${esc(L.rationale)}</div>` : ''}
      <div class="kv">${Object.entries(F).map(([k, v]) => `<span>${lab[k] || k}</span><span><b>${esc(v.value)}</b> <span class="muted xs">「${esc(v.quote)}」</span></span>`).join('')}</div>
      ${(L.dropped || []).length ? `<div class="muted xs" style="margin-top:6px">已丢弃（引用对不上原文）：${L.dropped.map(esc).join('；')}</div>` : ''}</div>`;
  }

  /* ---------- 小部件 ---------- */
  const head = (c, ey, h, p, act) => `<div class="ph"><div><div class="ey" style="--c:${c}">${ey}</div><h1>${h}</h1>${p ? `<p>${p}</p>` : ''}</div>${act ? `<div class="act">${act}</div>` : ''}</div>`;
  const kpi = (c, k, v, d) => `<div class="kpi" style="--c:${c}"><div class="k">${k}</div><div class="v">${v}</div>${d ? `<div class="d">${d}</div>` : ''}</div>`;
  const rt = (r) => `<span class="rt ${esc(r || '无')}">${esc(r || '—')}</span>`;
  const stPill = (s) => ({ exact: '<span class="pill ok">一致</span>', confirmed: '<span class="pill ok">已确认</span>', candidate: '<span class="pill warn">候选</span>', manual: '<span class="pill sim">人工</span>',
    rejected: '<span class="pill neg">已驳回</span>', unmapped: '<span class="pill">未对照</span>' }[s] || `<span class="pill">${esc(s)}</span>`);
  const ksPill = (k) => ({ F: '<span class="pill ok">F 事实</span>', C: '<span class="pill acc">C 计算</span>', I: '<span class="pill warn">I 推断</span>', H: '<span class="pill neg">H 假设</span>', S: '<span class="pill line">S 种子</span>', U: '<span class="pill">U 未分类</span>' }[k] || esc(k));
  const fresh = (st) => (st.fresh ? '<span class="pill ok"><i class="d"></i>当前有效</span>' : `<span class="pill neg" title="${esc(st.reasons.join('；'))}"><i class="d"></i>已过期</span>`);
  const tierPill = (r) => (r.tier === 'ontology' ? `<span class="pill acc"><i class="d"></i>本体</span>` : '<span class="pill line">原库</span>');
  const stopPill = (s) => (!s ? '' : s === '已推演' ? '<span class="pill sim">已推演</span>' : /不可推演/.test(s) ? '<span class="pill">只作监测</span>' : `<span class="pill warn">${esc(s.split('：')[1] || s)}</span>`);
  const REASON = { recent: '新近（时间窗内）', ingest: '平台接入', promoted: '人工纳入', pinned: '结论引用' };
  const seg = (name, items, cur) => `<div class="seg">${items.map(([k, l, c]) => `<button data-seg="${name}" data-val="${esc(k)}" class="${k === cur ? 'on' : ''}">${l}${c != null ? `<span class="c">${c}</span>` : ''}</button>`).join('')}</div>`;

  /* =================================================================== 事件库 */
  async function vEvents() {
    const E = S.ev;
    const qs = new URLSearchParams({ tier: E.tier }); if (E.type) qs.set('type', E.type); if (E.q) qs.set('q', E.q);
    const [d, all, st] = await Promise.all([api('/events?' + qs), cache('evAll', () => api('/events?tier=all')), cache('evStats', () => api('/events/stats'))]);
    const cnt = (t) => all.rows.filter((r) => t === 'all' || r.tier === t).length;
    const sel = E.sel && (d.rows.find((r) => r.id === E.sel) || all.rows.find((r) => r.id === E.sel)) ? E.sel : d.rows[0] && d.rows[0].id;
    E.sel = sel;
    const det = sel ? await api('/events/' + encodeURIComponent(sel)) : null;
    await llmInfo();
    return head('var(--event)', '态势感知 · 产业事件库', '事件库',
      `新近事件进入本体，落到产业节点、企业和产业环节上，可以直接推演；历史事件留在态势感知的原库，平台只读、不搬走。两类事件在这里一起查。当前时点 ${day(st.as_of)}，近 ${st.window_days} 天（${st.window_from} 起）的事件进入本体。`,
      `<button class="btn" data-v="ontology">事件本体与分层</button><button class="btn ev" data-open-ingest="1">＋ 接入事件</button>`) +
      (S.ingestOpen ? ingestCard() : '') +
      `<div class="row" style="margin-bottom:14px">${seg('evTier', [['all', '全部', cnt('all')], ['ontology', '本体 · 实时', cnt('ontology')], ['source', '原库 · 历史', cnt('source')]], E.tier)}
        <select id="evType" style="width:150px"><option value="">全部事件类型</option>${all.types.map(([t, n]) => `<option value="${esc(t)}" ${t === E.type ? 'selected' : ''}>${esc(t)}（${n}）</option>`).join('')}</select>
        <div class="search" style="width:260px"><input type="search" id="evQ" placeholder="搜索标题或主体" value="${esc(E.q)}" /></div>
        <span class="sp"></span><span class="muted sm">${d.total} 条</span></div>
      <div class="split">
        <div class="ev-list">${d.rows.map(evCard).join('') || '<div class="card empty">没有符合条件的事件</div>'}</div>
        <div class="sticky">${det ? (det.tier === 'ontology' ? evDetail(det) : srcDetail(det)) : ''}</div></div>`;
  }
  function evCard(r) {
    const nodes = r.nodes.filter((n) => n.level >= 3).slice(0, 3);
    return `<div class="evc ${r.tier === 'source' ? 'source' : ''} ${r.id === S.ev.sel ? 'cur' : ''}" data-ev="${esc(r.id)}">
      <div class="st">${r.tier === 'ontology' ? stopPill(r.stop) : '<span class="pill line">原库</span>'}</div>
      <div class="t">${esc(r.title)}</div>
      <div class="m"><span class="pill ev">${esc(r.type)}</span><span class="tn">${day(r.reported_at)}</span>${r.source ? `<span>${esc(r.source)}</span>` : ''}${r.record === 'EventCluster' ? '<span class="pill sim">事件簇</span>' : ''}${r.subject ? `<span>主体 ${esc(r.subject)}</span>` : ''}</div>
      ${nodes.length ? `<div class="n">${nodes.map((n) => `<span class="chip">${esc(n.name)}</span>`).join('')}</div>` : r.binding === 'unbound' ? '<div class="m">未落到世界里的对象</div>' : ''}</div>`;
  }
  function ingestCard() {
    return `<div class="card fade" style="margin-bottom:16px"><h3>接入一条事件<small>模拟态势感知推送；平台新接入的事件直接进入本体，并立即走完识别 → 情景 → 推演</small><span class="r"><a data-close-ingest="1">收起</a></span></h3>
      <div class="grid" style="grid-template-columns:2fr 1fr 1fr;gap:10px"><input type="text" id="inTitle" placeholder="标题，如：宁波某伺服电机厂火灾停产两个月" /><input type="text" id="inSource" placeholder="来源（可选）" /><input type="text" id="inTime" placeholder="发布时间（可选）" /></div>
      <textarea id="inBody" rows="3" style="width:100%;margin-top:10px" placeholder="正文：写明发生了什么、影响多大、持续多久"></textarea>
      <div class="row" style="margin-top:10px"><button class="btn ev" data-ingest="1">接入并处理</button><span class="muted sm">示例：宁波一家机器人伺服电机工厂发生火灾，伺服电机产线停产，预计停产两个月。</span></div></div>`;
  }
  function pipe(det) {
    const s = det.signal, sc = det.scenario, b = s.object_binding, m = sc.mapping, a = sc.anchor, P = sc.params;
    const noSim = m.simulable === 'no';
    const step = (i, t, body, state) => `<div class="${state || ''}"><b><i>${state === 'stop' ? '!' : i}</i>${t}</b>${body}</div>`;
    return `<div class="pipe">
      ${step(1, '对象识别', b.platform_nodes.length ? b.platform_nodes.slice(0, 2).map((n) => `<div><a data-node="${esc(n.code)}">${esc(n.name)}</a></div>`).join('') + `<div class="muted xs">${b.platform_nodes.length} 个节点 · ${b.enterprises.length} 家企业</div>` : `<div class="muted">${b.is_digest ? '汇编稿，不挂接' : '没有命中'}</div>`, b.status === 'unbound' ? 'stop' : '')}
      ${step(2, '事件本体', `<div>${esc(m.type)}</div><div class="muted xs">${noSim ? '不沿产业链传导' : m.subtype ? esc(m.subtype + ' ' + (m.subtype_label || '')) + (m.cue ? ' · 「' + esc(m.cue) + '」' : '') : '方向待判定'}</div>`, noSim ? 'stop' : !m.subtype ? 'stop' : '')}
      ${step(3, '锚点', a.concept ? `<div>${esc(a.concept_name)}</div><div>${stPill(a.status)}</div>` : '<div class="muted">落不到依赖图</div>', noSim ? 'skip' : a.concept ? '' : 'stop')}
      ${step(4, '参数', `<div>强度 ${P.magnitude.value == null ? '<span class="pill neg">缺</span>' : esc(P.magnitude.value)}</div><div>持续 ${P.duration.value == null ? '<span class="pill neg">缺</span>' : esc(P.duration.value) + ' 月'}</div>`, noSim ? 'skip' : P.magnitude.value == null || P.duration.value == null ? 'stop' : '')}
      ${step(5, '推演', det.outcome ? '<div>已完成</div><div class="muted xs">结论存在情景空间</div>' : '<div class="muted">未推演</div>', noSim ? 'skip' : det.outcome ? '' : 'skip')}</div>`;
  }
  function evDetail(det) {
    det.llm_on = S.cache.llm && S.cache.llm.configured;
    const s = det.signal, sc = det.scenario, m = det.membership || {}, ev = s.event;
    const noSim = sc.mapping.simulable === 'no', P = sc.params;
    const cta = det.outcome
      ? `<div class="cta"><div class="tx"><b>影响推演已完成</b>波及 ${det.affected_chains.length} 条路线图产业链${det.affected_chains.length ? '：' + det.affected_chains.map((c) => esc(c.name.replace('产业链', ''))).join('、') : ''}。进入推演工作台：看冲击逐期沿网链扩散，随时加入突发事件或项目，让省内主体进场应对，最后出报告。</div><button class="btn" data-open-out="${esc(det.outcome)}">快速结论</button><button class="btn sim" data-run-event="${esc(det.id)}">进入推演工作台 →</button></div>`
      : noSim ? `<div class="note acc">「${esc(ev.type)}」类事件没有沿产业链传导的机制，只进入监测与对象画像，不做影响推演。</div>`
      : `<div class="cta"><div class="tx"><b>推演这个事件的影响</b>${sc.readiness.blocking.map(esc).join('；')}。补齐后即可推演（人工补充的参数记为「假设」）；也可以直接进入推演工作台补参数。</div><button class="btn sim" data-run-event="${esc(det.id)}">在推演工作台补参数 →</button></div>
         <div class="row" style="margin-top:10px">
           <label class="f">产业环节<input type="text" id="ovConcept" value="${esc(sc.anchor.concept || '')}" placeholder="如 B4.02.04.U02" style="width:96px" /></label>
           <label class="f">情景<select id="ovSub" style="width:120px">${ENGINES.map((x) => `<option value="${x[0]}" ${x[0] === (sc.mapping.subtype || 'S1') ? 'selected' : ''}>${x[0]} ${x[2]}</option>`).join('')}</select></label>
           <label class="f">强度<input type="number" id="ovMag" min="0.05" max="1" step="0.05" value="${P.magnitude.value == null ? 0.5 : P.magnitude.value}" style="width:80px" /></label>
           <label class="f">持续（月）<input type="number" id="ovDur" min="1" max="24" value="${P.duration.value == null ? 3 : P.duration.value}" style="width:80px" /></label>
           <button class="btn sim" style="align-self:end" data-replan="${esc(s.id)}">推演影响</button></div>`;
    return `<div class="card fade">
      <div class="dt-h"><div class="row">${tierPill({ tier: 'ontology' })}<span class="pill ev">${esc(ev.type)}</span>${ksPill(s.knowledge_status)}<span class="muted sm">进入本体：${esc(REASON[m.reason] || m.reason || '—')}${m.pinned ? ' · 被结论引用' : ''}</span></div>
        <h2>${esc(ev.title)}</h2>
        <div class="kv"><span>发生 / 报道</span><span class="tn">${day(ev.occurred_at) || '—'} / ${day(ev.reported_at) || '—'}</span>
          <span>主体</span><span>${esc(ev.subject || '—')}${ev.object ? ' · 客体 ' + esc(ev.object) : ''}</span>
          <span>涉及企业</span><span>${s.object_binding.enterprises.slice(0, 6).map((e) => `<span class="chip">${esc(e.name)}${e.role === 'subject' ? ' · 主体' : ''}</span>`).join('') || '—'}</span>
          <span>来源</span><span class="sm">${esc(s.source.record)} · ${esc(m.source_key || '')} · 复核 ${esc(s.source.review_status)}</span></div></div>
      ${pipe(det)}
      <div class="quote">${esc(s.evidence[0].quote)}${s.evidence[0].url ? ` <a href="${esc(s.evidence[0].url)}" target="_blank" rel="noopener">原文</a>` : ''}</div>
      ${s.evidence.length > 1 ? `<div class="muted xs" style="margin-top:6px">另有 ${s.evidence.length - 1} 条报道：${s.evidence.slice(1, 3).map((e) => esc(e.source || e.title)).join('、')}</div>` : ''}
      <div class="hr"></div>${cta}
      ${!noSim && sc.readiness.warnings.length ? `<div class="muted xs" style="margin-top:10px">口径：${sc.readiness.warnings.map(esc).join('；')}</div>` : ''}
      ${llmBlock(sc.llm)}
      ${det.llm_on && !sc.llm ? `<div class="row" style="margin-top:10px"><button class="btn ai sm" data-extract="${esc(s.id)}">${aiTag} 用大模型重新抽取</button></div>` : ''}
      ${m.reason && m.reason !== 'ingest' && !m.pinned ? `<div class="row" style="margin-top:12px"><span class="sp"></span><button class="btn ghost sm" data-demote="${esc(s.id)}">退出本体（原库记录不受影响）</button></div>` : ''}</div>`;
  }
  function srcDetail(d) {
    const r = d.record, b = d.binding;
    return `<div class="card fade">
      <div class="dt-h"><div class="row"><span class="pill line">原库 · ${esc(d.store_label)}</span><span class="pill ev">${esc(d.type)}</span><span class="muted sm">只读</span></div>
        <h2>${esc(r.title)}</h2>
        <div class="kv"><span>报道时间</span><span class="tn">${day(r.publish_time)}</span><span>来源</span><span>${esc(r.source || '—')}${r.url ? ` · <a href="${esc(r.url)}" target="_blank" rel="noopener">原文</a>` : ''}</span>
          <span>可能涉及</span><span>${b.platform_nodes.slice(0, 4).map((n) => `<a class="chip" data-node="${esc(n.code)}">${esc(n.name)}</a>`).join('') || '<span class="muted">未识别到对象</span>'}</span>
          <span>企业</span><span>${b.enterprises.slice(0, 5).map((e) => `<span class="chip">${esc(e.name)}</span>`).join('') || '—'}</span></div></div>
      <div class="quote" style="max-height:220px;overflow:auto">${esc((r.content || '').slice(0, 600))}${(r.content || '').length > 600 ? '…' : ''}</div>
      <div class="hr"></div>
      <div class="cta ev"><div class="tx"><b>这是一条历史事件，留在原库</b>平台只读，上面的对象是即时识别、不落库。要对它做推演或长期跟踪，先纳入本体——原库记录不动，纳入后成为本体里的事件对象。</div>
        ${d.in_ontology ? '<span class="pill acc">已在本体</span>' : `<button class="btn ev" data-promote="${esc(d.store)}|${esc(r.id)}">纳入本体</button>`}</div></div>`;
  }

  /* =================================================================== 对象画像 */
  async function vObject() {
    const d = await api('/nodes/' + S.node), n = d.node, ev = d.events;
    const chains = [...new Map(d.roadmap_nodes.map((x) => [x.chain_no, x])).values()];
    return `<div class="crumb">${d.path.map((p) => `<span><a data-node="${esc(p.code)}">${esc(p.name)}</a></span>`).join('')}</div>` +
      head('var(--accent)', '对象画像 · ' + esc(n.code) + ' · L' + n.level, esc(n.name), n.definition ? esc(n.definition) : '', '') +
      `<div class="grid g4">${kpi('var(--event)', '本体事件 · 实时', ev.counts.ontology, '原库历史事件 ' + ev.counts.source + ' 条')}${kpi('var(--accent)', '挂接企业', n0(d.firms_total), '浙江 ' + n0(d.firms_zj) + ' 家 · 待复核')}
        ${kpi('var(--sim)', '可推演的产业环节', d.concepts.length, d.concepts.length ? '可作为冲击锚点' : '没有对照到依赖图')}${kpi('var(--plan)', '路线图链内节点', d.roadmap_nodes.length, chains.length ? chains.length + ' 条链可做项目策划' : '')}</div>
      <div class="split-r" style="margin-top:16px"><div class="stack">
        <div class="card"><h3>这个对象上的事件<small>跨源查询：本体里的实时事件与原库里的历史事件</small></h3>
          ${ev.ontology.length ? `<div class="sec-h" style="font-size:13px;margin:4px 0 8px">本体 · 实时（${ev.counts.ontology}）</div><div class="ev-list">${ev.ontology.slice(0, 8).map(evCard).join('')}</div>` : ''}
          ${ev.source.length ? `<div class="sec-h" style="font-size:13px;margin:14px 0 8px">原库 · 历史（${ev.counts.source}）</div><div class="ev-list">${ev.source.slice(0, 8).map(evCard).join('')}</div>` : ''}
          ${!ev.ontology.length && !ev.source.length ? '<div class="empty">这个对象上还没有事件</div>' : ''}</div>
        <div class="card"><h3>下级节点<small>${d.children.length}</small></h3><div>${d.children.map((c) => `<a class="chip" data-node="${esc(c.code)}">${esc(c.name)}</a>`).join('') || '<span class="muted">无</span>'}</div></div></div>
      <div class="stack">
        ${d.concepts.length ? `<div class="card"><h3>推演入口<small>以这里的产业环节为锚点</small></h3>${d.concepts.slice(0, 8).map((c) => `<div class="row" style="padding:6px 0;border-bottom:1px solid var(--line-2)"><span>${esc(c.name)}</span>${stPill(c.status)}<span class="sp"></span><button class="btn sm" data-run-concept="${esc(c.concept)}">推演断供</button></div>`).join('')}</div>` : ''}
        ${chains.length ? `<div class="card"><h3>项目策划入口<small>对应的路线图产业链</small></h3>${chains.slice(0, 8).map((x) => `<div class="row" style="padding:6px 0;border-bottom:1px solid var(--line-2)"><span>${esc(x.chain.replace('产业链', ''))}<span class="muted xs"> · ${esc(x.node)}</span></span><span class="sp"></span><button class="btn sm" data-plan-chain="${x.chain_no}">策划</button></div>`).join('')}</div>` : ''}
        <div class="card"><h3>挂接企业<small>前 ${Math.min(30, d.firms.length)} 家 · 挂接待复核</small></h3><div class="scroll" style="max-height:360px"><table>${d.firms.slice(0, 30).map((f) => `<tr><td>${esc(f.name)}</td><td class="muted sm">${esc(f.city || f.province || '')}</td></tr>`).join('') || '<tr><td class="muted">无</td></tr>'}</table></div></div></div></div>`;
  }

  /* =================================================================== 影响推演 */
  async function vImpact() {
    if (!S.out && !S.what) {
      const outs = await cache('outs', () => api('/outcomes'));
      const evOuts = outs.filter((o) => o.origin === 'signal');
      return head('var(--sim)', '推演 · 事件影响', '影响推演', '从事件库里挑一个事件推演影响，或者直接假设一个冲击。影响沿产品依赖图传导，再落到路线图链位势和省内挂接企业；推演结果存在情景空间，不写回本体。', '<button class="btn" data-v="events">去事件库挑事件</button>') +
        `<div class="grid g2"><div class="card"><h3>已推演的事件<small>${evOuts.length}</small></h3>${evOuts.map((o) => `<div class="chain-hit"><div class="nm">${esc(o.event ? o.event.title : o.id)}<div class="muted xs">${esc(o.concept_name)} · ${esc(o.engine_label)} · 波及 ${o.impact_count} 个产品${o.drops.length ? ' · ' + esc(o.drops.join('；')) : ''}</div></div>${fresh(o.staleness)}<button class="btn sim sm" data-open-out="${esc(o.id)}">打开</button></div>`).join('') || '<div class="empty">还没有</div>'}</div>
          <div class="card"><h3>直接假设一个冲击</h3><p class="ink2 sm" style="margin-bottom:12px">不经事件，直接设定锚点与参数。常用：</p>
            ${[['D0605', '精密减速器断供'], ['D0604', '伺服电机断供'], ['X0103', 'AI芯片断供'], ['D0603', '关节模组扩产']].map(([c, l]) => `<button class="btn" style="margin:0 6px 6px 0" data-what-concept="${c}" data-what-label="${esc(l)}">${esc(l)}</button>`).join('')}</div></div>`;
    }
    let o, base = null;
    if (S.out) { o = await cache('out:' + S.out, () => api('/outcomes/' + encodeURIComponent(S.out))); }
    if (S.what) {
      const q = S.what, e = ENGINES.find((x) => x[0] === q.subtype) || ENGINES[0];
      const r = await api('/simulate', { concept: q.concept, engine: e[1], magnitude: q.magnitude, duration: q.duration, polarity: e[3], subject: q.subject });
      base = o; o = { result: r.result, advice: r.advice, options: r.options, request: Object.assign({}, q, { engine: e[1] }), what: true, event: base && base.event, chains: base ? base.chains : null, concept_name: q.concept_name };
    }
    const r = o.result, req = o.request;
    const q = S.what || { concept: req.concept, subtype: (ENGINES.find((x) => x[1] === req.engine && x[3] === req.polarity) || ENGINES[0])[0], magnitude: req.magnitude, duration: req.duration, subject: req.subject };
    const cs = await cache('concepts', () => api('/concepts'));
    await llmInfo();
    await cache('platform', () => api('/platform').catch((e) => ({ ok: false, error: e.message })));
    const drops = r.roadmap_chains.filter((c) => c.rating_drop > 0);
    const chainsHit = [...new Map(r.roadmap_nodes.filter((x) => r.roadmap_chains.some((c) => c.chain_no === x.chain_no)).map((x) => [x.chain_no, x])).values()];
    const title = o.event ? o.event.title : (S.what && S.what.label) || ('假设：' + ((r.nodes[req.concept] || {}).name || req.concept) + ' ' + r.engine_label);
    return `<div class="crumb"><span><a data-v="impact">影响推演</a></span>${o.event ? `<span><a data-goto-ev="${esc(o.event.id)}">事件</a></span>` : ''}<span>${S.what ? '假设分析' : esc(o.id || '')}</span></div>` +
      head('var(--sim)', o.event ? '事件影响' : '假设冲击', esc(title), '', S.what ? `<button class="btn" data-what-reset="1">回到存档结论</button><button class="btn sim" data-what-save="1">存入情景空间</button>` : o.staleness ? fresh(o.staleness) : '') +
      `<div class="card" style="margin-bottom:16px"><div class="row">
        <label class="f">冲击锚点<select id="wConcept" style="width:180px">${[...new Set(cs.map((c) => c.group))].map((g) => `<optgroup label="${esc(g)}">${cs.filter((c) => c.group === g).map((c) => `<option value="${esc(c.id)}" ${c.id === q.concept ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</optgroup>`).join('')}</select></label>
        <label class="f">情景<select id="wSub" style="width:120px">${ENGINES.map((x) => `<option value="${x[0]}" ${x[0] === q.subtype ? 'selected' : ''}>${x[0]} ${x[2]}</option>`).join('')}</select></label>
        <label class="f">强度 <b id="wMagV" class="tn" style="color:var(--sim)">${q.magnitude}</b><input type="range" id="wMag" min="0.05" max="1" step="0.05" value="${q.magnitude}" style="width:160px" /></label>
        <label class="f">持续（月）<input type="number" id="wDur" min="1" max="24" value="${q.duration}" style="width:80px" /></label>
        <button class="btn sim" style="align-self:end" data-what-run="1">假设分析：重新推演</button>
        <span class="sp"></span><span class="muted xs" style="align-self:end">${S.what ? '当前是假设结果，未存档' : '存档结论 · ' + ksPill(o.knowledge_status)}</span></div></div>
      <div class="grid g4">${kpi('var(--sim)', '受影响环节', r.impact_count, esc(r.engine_label) + ' · ' + esc(r.direction))}${kpi('var(--sim)', '最大影响强度', f3(r.max_peak), '0—1 相对量')}
        ${kpi('var(--neg)', '链位势降档', drops.length ? drops.length + '<small>条</small>' : '无', drops.map((c) => esc(c.chain.replace('产业链', '')) + ' ' + c.rating_now + '→' + c.rating_after).join('；') || '波及路线图节点 ' + r.roadmap_nodes.length + ' 个')}
        ${kpi('var(--accent)', '韧性', esc(r.resilience.grade) + '<small>' + r.resilience.score + '</small>', '恢复期约 ' + r.resilience.recovery + ' 期')}</div>
      <div class="split-r" style="margin-top:16px"><div class="stack">
        <div class="card"><h3>传导路径<small>列 = 首次到达的月份；颜色深浅 = 影响强度</small></h3><div class="flow">${flowSvg(r, req)}</div></div>
        ${expandCard(o)}
        <div class="card"><h3>受影响环节</h3><table><thead><tr><th>产业环节</th><th class="num">首达</th><th class="num">峰值</th><th style="width:28%"></th></tr></thead>${r.hits.map((h) =>
          `<tr><td>${esc(h.name)}<div class="muted xs">${h.path.map((p) => esc((r.nodes[p] || {}).name || p)).join(' → ')}</div></td><td class="num tn">T+${h.first_period}</td><td class="num tn">${f3(h.peak)}</td><td><div class="bar"><i style="width:${Math.min(100, (h.peak / Math.max(r.max_peak, 1e-6)) * 100)}%"></i></div></td></tr>`).join('') || '<tr><td class="muted">没有产品超过阈值</td></tr>'}</table></div>
        <div class="card"><h3>省内暴露<small>企业产品挂接待复核，只作摸排线索</small></h3><table><thead><tr><th>平台环节</th><th class="num">强度</th><th class="num">浙江企业</th><th>示例</th></tr></thead>${r.local_exposure.map((e) =>
          `<tr><td><a data-node="${esc(e.platform_l4)}">${esc(e.platform_l4_name)}</a>${e.is_source ? ' <span class="pill neg">冲击源</span>' : ''}</td><td class="num tn">${f3(e.impact)}</td><td class="num tn">${e.firms_zj}</td><td class="sm ink2">${e.zj_firms.slice(0, 3).map((f) => esc(f.name) + (f.is_subject ? '（主体）' : '')).join('、')}${e.zj_firms.length > 3 ? ' 等' : ''}</td></tr>`).join('') || '<tr><td class="muted">受影响环节没有平台对照</td></tr>'}</table></div></div>
      <div class="stack">
        <div class="card"><h3>波及的产业链<small>到项目策划里测试应对方案</small></h3>${chainsHit.length ? chainsHit.map((x) => { const c = r.roadmap_chains.find((y) => y.chain_no === x.chain_no) || {};
          return `<div class="chain-hit"><div class="nm">${esc(x.chain.replace('产业链', ''))}<div class="muted xs">${r.roadmap_nodes.filter((y) => y.chain_no === x.chain_no).map((y) => esc(y.node_name) + ' 降 ' + y.downgrade + ' 档').join('；')}</div></div>${rt(c.rating_now)}<span class="muted">→</span>${rt(c.rating_after)}
            ${S.what ? '' : `<button class="btn plan sm" data-plan-chain="${x.chain_no}" data-plan-shock="${esc(o.id)}">测试方案</button>`}</div>`; }).join('') + (S.what ? '<div class="note" style="margin-top:10px">假设结果要先存入情景空间，才能带进项目策划。</div>' : '') : '<div class="empty">没有路线图节点降档</div>'}</div>
        <div class="card"><h3>${aiTag} 研判解读<small>大模型只解释推演事实，每条标注依据</small></h3>${S.what ? '<div class="muted sm">假设结果存档后可生成解读</div>' : explainHtml(o.id)}</div>
        <div class="card"><h3>建议<small>只从推演结果生成，每条带依据</small></h3>${o.advice.map((a) => `<div class="adv">${esc(a.text)}<small>${a.basis.map(esc).join('；')}${a.action ? ' · 行动 ' + esc(a.action) : ''}</small></div>`).join('')}</div>
        <div class="card"><h3>应对措施能否赶上</h3><table>${o.options.map((x) => `<tr><td>${esc(x.label)}<div class="muted xs">${esc(x.reason)}</div></td><td class="num tn">${f3(x.max_peak)}</td><td>${x.in_time ? '<span class="pill ok">赶得上</span>' : '<span class="pill">赶不上</span>'}</td></tr>`).join('')}</table></div></div></div>
      <div class="note" style="margin-top:16px">口径：依赖边与参数为按类型估计的候选值，传导参数为我方设定，未经历史事件回测；对照多为候选，结论属于「推断」。</div>`;
  }
  function explainHtml(oid) {
    const L = S.cache.llm;
    if (!L || !L.configured) return llmOff('研判解读');
    const x = S.explain && S.explain.id === oid ? S.explain : null;
    if (!x) return `<button class="btn ai" data-explain="${esc(oid)}">生成解读</button>`;
    if (x.loading) return '<div class="muted sm">大模型生成中…</div>';
    if (x.error) return `<div class="note neg">${esc(x.error)}</div>`;
    const fx = Object.fromEntries(x.data.facts.map((f) => [f.id, f.text]));
    return `<div class="ai-head">${esc(x.data.headline)}</div>${x.data.points.map((p) => `<div class="adv">${esc(p.text)}<small>${p.refs.map((r) => `<span title="${esc(fx[r] || '')}">[${r}] ${esc((fx[r] || '').slice(0, 30))}</span>`).join(' · ')}</small></div>`).join('')}
      ${x.data.watch.length ? `<div class="sm" style="margin-top:10px"><b>接下来盯住：</b>${x.data.watch.map(esc).join('；')}</div>` : ''}<div class="muted xs" style="margin-top:6px">${esc(x.data.caveat)} · ${esc(x.data.model)}${x.data.cached ? ' · 缓存' : ''}</div>`;
  }
  // ------------------------------------------------ 逐期扩展推演（不预先生成子图）
  function expandCard(o) {
    const e = S.xp;
    const plat = S.cache.platform;
    const head2 = `<h3>逐期扩展<small>不预先生成子图：每期只向平台取前沿环节的邻居，态势感知的新事件按期注入</small></h3>`;
    if (!e) {
      return `<div class="card">${head2}<p class="sm ink2">从冲击源出发，一期一期往外长：当期冲击超过阈值的环节，才去平台取它的上下游；节点进图时再去取挂在它上面的企业。冲击衰减到阈值以下的分支自然停止，图的大小由冲击本身决定。</p>
        <div class="row"><button class="btn sim" data-xp-run="1" style="align-self:end">运行逐期扩展</button>
        <span class="muted xs" style="align-self:end">数据源：${plat ? (plat.ok ? esc(plat.kind === 'api' ? '平台开放 API' : '平台快照') + ' · ' + esc(plat.version || '') : '<b style="color:var(--neg)">' + esc(plat.error || '不可用') + '</b>') : '读取中'}</span></div></div>`;
    }
    if (e.loading) return `<div class="card">${head2}<div class="muted sm">推演中…（每期都在向平台取数据）</div></div>`;
    if (e.error) return `<div class="card">${head2}<div class="note neg">${esc(e.error)}</div><button class="btn" data-xp-run="1">重试</button></div>`;
    const d = e.data, mx = Math.max(...d.rounds.map((x) => x.max_impact), 1e-6);
    const byRound = {};
    d.nodes.forEach((n) => (byRound[n.entered] = byRound[n.entered] || []).push(n));
    return `<div class="card">${head2}
      <div class="grid g4">${kpi('var(--sim)', '进图环节', d.nodes.length, `取数 ${d.calls} 次 · ${d.platform.kind === 'api' ? '平台 API' : '平台快照'}`)}
        ${kpi('var(--event)', '态势注入', d.extra_shocks.length, d.extra_shocks.length ? d.extra_shocks.map((x) => 'T' + x.at).join('、') : '本期没有新的可推演事件')}
        ${kpi('var(--neg)', '受影响环节', d.impact_count, d.hits.slice(0, 2).map((h) => esc(h.label)).join('、') || '—')}
        ${kpi('var(--accent)', '最大强度', f3(Math.max(...d.rounds.map((x) => x.max_impact), 0)), '逐期峰值')}</div>
      <div class="xp-tl">${d.rounds.map((x) => `<div class="col"><div class="b" style="height:${(x.max_impact / mx) * 80}px" title="第 ${x.round} 期 最大冲击 ${x.max_impact}"></div>
        <div class="add">${(byRound[x.round] || []).filter((n) => n.entered === x.round && n.code !== d.source).map((n) => `<i title="${esc(n.name + '：' + n.why)}"></i>`).join('')}</div>
        <span>${x.round}</span>${x.added ? `<b class="na">+${x.added}</b>` : ''}</div>`).join('')}</div>
      <div class="muted xs">柱 = 该期最大冲击；点 = 该期新进图的环节（悬停看原因）；+n = 本期新增；取数 ${d.calls} 次（每个环节只取一次）</div>
      ${d.extra_shocks.length ? `<div class="note" style="margin-top:8px">态势注入：${d.extra_shocks.map((x) => `第 ${x.at} 期「${esc(x.why)}」→ ${esc((d.nodes.find((n) => n.code === x.node) || {}).name || x.node)} 追加冲击 ${x.value}`).join('；')}</div>` : ''}
      <details style="margin-top:10px" open><summary class="sm">进图记录</summary><table><thead><tr><th class="num">期</th><th>环节</th><th class="num">峰值</th><th>为什么进图</th><th class="num">企业</th></tr></thead>
        ${d.nodes.filter((n) => n.code !== d.source).sort((a, b) => a.entered - b.entered).map((n) => {
          const h = d.hits.find((x) => x.id === n.code);
          return `<tr><td class="num tn">${n.entered}</td><td class="sm"><b>${esc(n.name)}</b><div class="mono xs muted">${esc(n.code)}</div></td><td class="num tn">${h ? f3(h.peak) : '—'}</td>
            <td class="xs ink2">${esc(n.why)}</td><td class="num tn">${(n.companies || []).length || '—'}</td></tr>`; }).join('')}</table></details>
      <div class="row" style="margin-top:10px"><button class="btn" data-xp-run="1">重新推演</button>
        <label class="f">注入一条态势（选填）<select id="xpNode" style="width:200px"><option value="">不注入</option>${d.nodes.filter((n) => n.code !== d.source).map((n) => `<option value="${esc(n.code)}">${esc(n.name)}</option>`).join('')}</select></label>
        <label class="f">第几期<input type="number" id="xpAt" value="1" min="0" max="${d.periods}" style="width:70px"></label>
        <label class="f">强度<input type="number" id="xpVal" value="0.5" step="0.1" min="0.05" max="1" style="width:80px"></label>
        <button class="btn" data-xp-inject="1" style="align-self:end">按期注入并重跑</button></div>
      <div class="muted xs" style="margin-top:6px">注入相当于「推演进行到第 N 期时，态势感知又发现一处停产」：它作为追加冲击进入，并把相关环节拉进图。</div>
      <div class="note" style="margin-top:8px">${d.limitations.map(esc).join('；')}。平台供应关系的依赖度、可替代度、时滞按供应类型给默认值（我方设定，未校准）。</div></div>`;
  }

  function flowSvg(r, q) {
    const all = [{ concept: q.concept, name: (r.nodes[q.concept] || {}).name || q.concept, peak: +q.magnitude, first_period: 0 }].concat(r.hits);
    const cols = {}; all.forEach((h) => (cols[h.first_period] = cols[h.first_period] || []).push(h));
    const ks = Object.keys(cols).map(Number).sort((a, b) => a - b), CW = 190, RH = 40, BW = 150;
    const W0 = Math.max(ks.length * CW + 20, 420), H0 = Math.max(...ks.map((k) => cols[k].length)) * RH + 44, pos = {};
    ks.forEach((k, ci) => cols[k].forEach((h, ri) => { pos[h.concept] = { x: 10 + ci * CW, y: 34 + ri * RH }; }));
    const maxp = Math.max(...all.map((h) => h.peak), 1e-6);
    const links = r.hits.filter((h) => h.path.length >= 2 && pos[h.path[h.path.length - 2]]).map((h) => [h.path[h.path.length - 2], h.concept]);
    return `<svg width="${W0}" height="${H0}" role="img" aria-label="传导路径">${ks.map((k, ci) => `<text x="${10 + ci * CW}" y="18" font-size="11" fill="#8A939D" letter-spacing="1">${k === 0 ? '冲击源' : 'T+' + k + ' 月'}</text>`).join('')}
      ${links.map(([a, b]) => { const A = pos[a], B = pos[b]; const x1 = A.x + BW, y1 = A.y + 14, x2 = B.x, y2 = B.y + 14, mx = (x1 + x2) / 2; return `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="#C9C2E8" stroke-width="1.6"/>`; }).join('')}
      ${all.map((h, i) => { const P = pos[h.concept], s = i === 0, k = h.peak / maxp, dark = s || k > 0.55; return `<g><rect x="${P.x}" y="${P.y}" width="${BW}" height="28" rx="8" fill="${s ? '#B4432E' : `rgba(85,70,166,${0.14 + 0.86 * k})`}"/><text x="${P.x + 10}" y="${P.y + 18}" font-size="12" fill="${dark ? '#fff' : '#18212B'}">${esc(String(h.name).slice(0, 8))}</text><text x="${P.x + BW - 8}" y="${P.y + 18}" font-size="11" text-anchor="end" fill="${dark ? 'rgba(255,255,255,.85)' : '#47525E'}">${f2(h.peak)}</text></g>`; }).join('')}</svg>`;
  }

  /* =================================================================== 项目策划 */
  async function vPlanning() {
    if (!S.pl) return vChainList();
    const P = S.pl, c = await cache('chain:' + P.no, () => api('/chains/' + P.no));
    await llmInfo();
    if (!P.sel) { P.sel = new Set(c.projects.map((p) => p.id)); P.custom = P.custom || []; }
    const body = { chain_no: P.no, shock_outcome: P.shock || null };
    const key = JSON.stringify([P.no, P.shock]);
    if (P.baseKey !== key) { [P.orig, P.none] = await Promise.all([api('/plan/evaluate', body), api('/plan/evaluate', Object.assign({ project_ids: [] }, body))]); P.baseKey = key; }
    const me = await api('/plan/evaluate', Object.assign({ project_ids: [...P.sel], custom: P.custom }, body));
    P.me = me;
    const shock = c.shocks.find((s) => s.outcome === P.shock);
    const changed = P.custom.length || P.sel.size !== c.projects.length;
    const y0 = me.years[0].ratings, y3 = me.years[3].ratings;
    const target = new Set(Object.keys(c.shortfall.nodes).map(Number));
    const shockN = new Map(shock ? shock.nodes.map((x) => [x.node, x.downgrade]) : []);
    const cols = CATS.filter((k) => c.nodes.some((n) => n.category === k));
    return `<div class="crumb"><span><a data-pl-list="1">项目策划</a></span><span>${esc(c.board)} · ${esc(c.track)}</span></div>` +
      head('var(--plan)', '项目策划 · ' + esc(c.tier), esc(c.name), `现评级 ${rt(c.rating)} · 2030 目标 ${rt(c.target)} · 链得分 ${f2(c.score)} · 原清单项目 ${c.projects.length} 个。关掉或替换项目、增加新项目，看 2030 年能否达标；也可以叠加事件冲击，看冲击下原方案还稳不稳。`,
        `<button class="btn" data-pl-reset="1">恢复原清单</button><button class="btn plan" data-pl-save="1">保存方案</button>`) +
      `<div class="card" style="margin-bottom:16px"><div class="row"><b style="font-size:13px">事件冲击</b>
        ${seg('plShock', [['', '不叠加']].concat(c.shocks.map((s) => [s.outcome, esc(s.title.slice(0, 18)) + (s.fresh ? '' : '（已过期）')])), P.shock || '')}
        <span class="sp"></span>${shock ? `<span class="pill neg">${shock.nodes.map((x) => esc(x.name) + ' 降 ' + x.downgrade + ' 档').join('；')}</span><a class="sm" data-open-out="${esc(shock.outcome)}">查看影响推演</a>` : c.shocks.length ? '' : '<span class="muted sm">本链暂无事件冲击；在事件库或影响推演里推演一个事件后，会出现在这里</span>'}</div></div>
      <div class="pcards">${planCard('不行动', P.none, c, '')}${planCard('原清单', P.orig, c, '')}${planCard(changed ? '当前方案（已调整）' : '当前方案 = 原清单', me, c, 'me')}</div>
      <div class="card" style="margin-top:16px"><h3>链图<small>节点高度不代表价值；左侧色条 = 当前评级；绿框 = 达标靶点（最少抬升路径）；红底 = 受事件冲击；↑ = 当前方案到 2030 的抬升</small></h3>
        <div class="cg">${cols.map((k) => `<div class="col"><h5><em>${SEG(k)}</em>${esc(k)}</h5>${c.nodes.filter((n) => n.category === k).map((n) => {
          const i = n.idx, b = y0[i], e = y3[i], col = b == null ? '#B9BEC4' : ['var(--r-gap)', 'var(--r-weak)', 'var(--r-mid)', 'var(--r-strong)', 'var(--r-lead)'][b];
          return `<div class="nd ${target.has(i) ? 'target' : ''} ${shockN.has(i) ? 'shock' : ''} ${P.hlNode === i ? 'hl' : ''}" data-pl-node="${i}" title="${esc(n.name)}"><i class="bd" style="background:${col}"></i>
            <div class="nm">${esc(n.short)}</div><div class="mt">${shockN.has(i) ? `<span class="dn">${esc(n.rating)}↓${R5[b]}</span>` : `<span>${b == null ? '—' : R5[b]}</span>`}${e != null && b != null && e > b ? `<span class="up">↑${R5[e]}</span>` : ''}<span class="sp"></span><span>${n.share == null ? '' : n.share + '%'}</span>${n.projects ? `<span class="pill plan" style="height:17px;padding:0 5px">${n.projects}</span>` : ''}</div></div>`; }).join('')}</div>`).join('')}</div></div>
      <div class="split-r" style="margin-top:16px">
        <div class="card"><h3>项目清单<small>勾选 = 纳入当前方案 · ${P.sel.size + P.custom.length} 个</small><span class="r"><a data-pl-all="1">全选</a> · <a data-pl-none="1">全不选</a></span></h3>
          ${P.custom.map((p, k) => `<div class="proj custom"><input type="checkbox" checked data-pl-rmcustom="${k}" /><div><div class="t">${esc(p.name)} <span class="pill plan">新增</span></div><div class="m"><span>节点 ${esc(c.nodes[p.node] ? c.nodes[p.node].short : '链级')}</span><span>${esc(p.nature)} · ${esc(p.cat)} · ${esc(p.gen)}</span></div></div></div>`).join('')}
          ${c.projects.map((p) => `<div class="proj ${P.sel.has(p.id) ? '' : 'off'} ${P.hlNode != null && p.node === P.hlNode ? 'hl' : ''} ${P.hlProj === p.id ? 'hl' : ''}"><input type="checkbox" ${P.sel.has(p.id) ? 'checked' : ''} data-pl-toggle="${esc(p.id)}" />
            <div><div class="t">${p.flagship ? '★ ' : ''}${esc(p.name)}</div><div class="m"><span class="mono">${esc(p.id)}</span><span>${esc(p.city || '')}</span><span>节点 ${p.node != null && c.nodes[p.node] ? esc(c.nodes[p.node].short) : '链级（不抬升节点）'}</span><span>${esc(p.nature || '')} · ${esc(p.cat || '—')} · ${esc(p.gen || '—')}</span></div>
            ${p.milestones && Object.keys(p.milestones).length ? `<div class="muted xs" style="margin-top:3px">${Object.entries(p.milestones).slice(0, 1).map(([y, t]) => esc(y) + '：' + esc(String(t).slice(0, 46))).join('')}</div>` : ''}
            <div style="margin-top:4px"><a class="xs" data-pl-replace="${esc(p.id)}">换一个方案 →</a></div></div></div>`).join('')}</div>
        <div class="stack sticky">
          ${agentCard(P, c)}
          <div class="card"><h3>${P.replace ? '替换项目' : '新增项目'}<small>${P.replace ? '关掉原项目，改用新的做法' : '效果参数为推演侧我方设定'}</small></h3>
            ${P.replace ? `<div class="note acc" style="margin-bottom:10px">替换：${esc((c.projects.find((x) => x.id === P.replace) || {}).name || '')}</div>` : ''}
            <div class="grid" style="gap:8px"><input type="text" id="cName" placeholder="项目名称" value="${esc(P.replace ? '替代方案：' + ((c.projects.find((x) => x.id === P.replace) || {}).name || '').slice(0, 14) : '')}" />
              <select id="cNode">${c.nodes.map((n) => `<option value="${n.idx}" ${(P.replace ? (c.projects.find((x) => x.id === P.replace) || {}).node : P.hlNode) === n.idx ? 'selected' : ''}>${esc(n.short)}（${n.rating || '—'}${n.share != null ? ' · ' + n.share + '%' : ''}）${target.has(n.idx) ? ' · 靶点' : ''}</option>`).join('')}</select>
              <div class="grid g3" style="gap:8px"><select id="cNat">${['新建', '招引', '续建'].map((x) => `<option>${x}</option>`).join('')}</select><select id="cCat">${['制造', '研发', '应用服务'].map((x) => `<option>${x}</option>`).join('')}</select><select id="cGen">${['当前主流', '下一代', '颠覆性'].map((x) => `<option>${x}</option>`).join('')}</select></div>
              <div class="row"><button class="btn plan" data-pl-add="1">${P.replace ? '替换并推演' : '加入方案并推演'}</button>${P.replace ? '<a class="sm" data-pl-cancel-replace="1">取消</a>' : ''}</div>
              <div class="muted xs">招引：2029 起至少「一般」、2030 至少「较强」；成功率 当前主流 85% · 下一代 70% · 颠覆性 50%。</div></div></div>
          <div class="card"><h3>达标缺口<small>不做项目时，最少要抬升的节点</small></h3>${Object.entries(c.shortfall.nodes).map(([i, k]) => `<a class="chip" data-pl-node="${i}">${esc(c.nodes[i].short)} +${k}</a>`).join('') || '<span class="muted sm">已达标，无需抬升</span>'}</div>
          ${c.plans.length ? `<div class="card"><h3>已保存的方案</h3>${c.plans.map((p) => `<div class="row" style="padding:6px 0;border-bottom:1px solid var(--line-2)"><span>${esc(p.name)}</span><span class="muted xs">${(p.project_ids || []).length + p.custom.length} 个项目${p.shock_outcome ? ' · 含冲击' : ''}</span><span class="sp"></span><b class="tn">${pct(p.result.p_target)}</b><button class="btn sm" data-pl-load="${esc(p.id)}">载入</button></div>`).join('')}</div>` : ''}</div></div>`;
  }
  function agentCard(P, c) {
    const L = S.cache.llm, A = P.agent;
    if (!L || !L.configured) return `<div class="card ai-card"><h3>${aiTag} 策划智能体</h3>${llmOff('策划智能体')}</div>`;
    const body = !A ? `<p class="sm ink2" style="margin-bottom:10px">智能体读链图、达标缺口${P.shock ? '和事件冲击' : ''}与原清单，提出 2—3 套方案，每套都由策划引擎评估；数字全部来自引擎。</p>
        <input type="text" id="agBrief" placeholder="补充要求（可选），如：控制在 6 个项目以内、优先招引" style="width:100%" />
        <div class="row" style="margin-top:8px"><button class="btn ai" data-agent="1">让智能体策划</button></div>`
      : A.loading ? '<div class="muted sm">智能体正在读数据、提方案、调用引擎评估…（约半分钟到一分钟）</div>'
      : A.error ? `<div class="note neg">${esc(A.error)}</div><div class="row" style="margin-top:8px"><button class="btn sm" data-agent-reset="1">重试</button></div>`
      : `<div class="ai-head">${esc(A.result.summary || '')}</div>${(A.result.plans || []).map((pl, k) => `<div class="adv ${pl.name === A.result.recommend ? 'rec' : ''}"><div class="row"><b>${esc(pl.name)}</b>${pl.name === A.result.recommend ? '<span class="pill plan">推荐</span>' : ''}<span class="sp"></span>${pl.engine ? `<b class="tn">${pct(pl.engine.p_target)}</b>` : '<span class="pill neg">未评估</span>'}</div>
          <div class="sm ink2" style="margin-top:4px">${esc(pl.idea || '')}${pl.why ? ' ' + esc(pl.why) : ''}</div>
          ${pl.engine ? `<small>引擎：${esc(pl.engine.years.join(' › '))} · ${pl.engine.projects} 个项目 · ${pl.engine.robust ? '结论稳健' : '对参数敏感'}</small><div style="margin-top:6px"><button class="btn sm" data-agent-apply="${k}">载入此方案</button></div>` : ''}</div>`).join('')}
        ${(A.result.risks || []).length ? `<div class="sm" style="margin-top:8px"><b>风险与前提：</b>${A.result.risks.map(esc).join('；')}</div>` : ''}
        ${A.checks.length ? `<div class="note" style="margin-top:8px">核对：${A.checks.map(esc).join('；')}</div>` : ''}
        <div class="muted xs" style="margin-top:6px">${esc(A.model)} · 调用工具 ${A.steps.length} 次（评估 ${A.evaluated.length} 套）</div><div class="row" style="margin-top:6px"><button class="btn sm" data-agent-reset="1">重新策划</button></div>`;
    return `<div class="card ai-card"><h3>${aiTag} 策划智能体</h3>${body}</div>`;
  }
  function planCard(t, r, c, cls) {
    const s = r.sensitivity;
    return `<div class="pcard ${cls}"><h4>${esc(t)}<span class="sp"></span>${r.reached ? '<span class="pill ok">2030 达标</span>' : '<span class="pill neg">未达标</span>'}</h4>
      <div class="p">${pct(r.p_target)}<small>达标概率 · ${r.projects} 个项目</small></div>
      <div class="traj">${r.years.map((y, k) => `${k ? '<span class="muted">›</span>' : ''}<span class="y">${y.year === 'base' ? '现状' : y.year}</span>${rt(y.rating)}`).join('')}</div>
      <div class="muted xs" style="margin-top:8px">2030 得分 ${f2(r.years[3].score)}${r.years[3].critical ? ' · <b style="color:var(--warn)">临界</b>' : ''} · 本地覆盖 ${pct(r.years[3].cover)} · 缺位 ${r.years[3].gaps}<br>敏感性：保守 ${pct(s['保守'].p_target)} / 基准 ${pct(s['基准'].p_target)} / 乐观 ${pct(s['乐观'].p_target)} ${s.robust ? '· 结论稳健' : '· <b style="color:var(--warn)">对参数敏感</b>'}</div></div>`;
  }
  async function vChainList() {
    const [cs, outs] = await Promise.all([cache('chains', () => api('/chains')), cache('outs', () => api('/outcomes'))]);
    const f = S.plFilter || 'shock', q = S.plQ || '';
    const sets = { shock: cs.filter((c) => c.shocks.length), up: cs.filter((c) => c.up > 0), all: cs };
    const list = sets[f].filter((c) => !q || c.name.includes(q));
    return head('var(--plan)', '推演 · 项目策划', '项目策划', '路线图 104 条产业链、行动方案 1,006 个项目。看到某条链上的项目在推进，想知道换一种做法会怎样，就进入这条链：关掉、替换或新增项目，与原清单和不行动对比 2030 年达标概率；也可以叠加事件冲击。', '') +
      `<div class="row" style="margin-bottom:14px">${seg('plFilter', [['shock', '受事件冲击', sets.shock.length], ['up', '需要升位', sets.up.length], ['all', '全部', cs.length]], f)}<div class="search" style="width:280px"><input type="search" id="plQ" placeholder="搜索产业链" value="${esc(q)}" /></div></div>
      <div class="list-chain">${list.map((c) => `<div class="lc" data-plan-chain="${c.no}"><div class="nm">${esc(c.name.replace('产业链', ''))}</div><div class="m">${rt(c.rating)}<span>→</span>${rt(c.target)}<span>${esc(c.tier)}</span><span>· ${c.projects} 个项目</span>${c.gaps ? `<span>· 缺位 ${c.gaps}</span>` : ''}${c.shocks.length ? `<span class="pill neg">事件冲击 ${c.shocks.length}</span>` : ''}</div></div>`).join('') || '<div class="card empty">没有符合条件的产业链。受事件冲击的链来自影响推演的结论。</div>'}</div>`;
  }

  /* =================================================================== 情景空间 */
  async function vSpace() {
    const [outs, plans] = await Promise.all([cache('outs', () => api('/outcomes')), api('/plans')]);
    return head('var(--sim)', '推演 · 情景空间', '情景空间', '推演结论与项目方案都存在这里，不写回本体。每条结论记下它依赖的事件、情景、引擎、世界数据和身份对照的摘要；任一变化就标为过期，可以用当前数据重推后与存档对比。') +
      (S.replay ? `<div class="note ${S.replay.same ? 'acc' : 'neg'}" style="margin-bottom:14px">重推 ${esc(S.replay.id)}：${S.replay.same ? '与存档结果一致。' : '与存档不一致：' + esc(S.replay.diff.join('；'))}${S.replay.staleness.fresh ? '' : ' 过期原因：' + esc(S.replay.staleness.reasons.join('；'))}</div>` : '') +
      `<div class="card"><h3>影响推演结论<small>${outs.length}</small></h3><table><thead><tr><th>结论</th><th>锚点 · 情景</th><th class="num">受影响</th><th>链降档</th><th>状态</th><th></th></tr></thead>${outs.map((o) =>
        `<tr><td>${o.event ? esc(o.event.title) : '<span class="pill sim">假设</span> ' + esc(o.id)}<div class="muted xs mono">${esc(o.id)} · ${day(o.created_at)}</div></td><td class="sm">${esc(o.concept_name)} · ${esc(o.engine_label)}<div class="muted xs">强度 ${o.request.magnitude} · ${o.request.duration} 月</div></td>
          <td class="num tn">${o.impact_count}</td><td class="sm">${esc(o.drops.join('；') || '—')}</td><td>${fresh(o.staleness)}</td><td style="white-space:nowrap"><button class="btn sm" data-open-out="${esc(o.id)}">打开</button> <button class="btn sm" data-replay="${esc(o.id)}">重推</button></td></tr>`).join('') || '<tr><td class="empty">还没有</td></tr>'}</table></div>
      <div class="card"><h3>项目方案<small>${plans.length}</small></h3><table><thead><tr><th>方案</th><th>产业链</th><th class="num">项目</th><th>2030</th><th class="num">达标概率</th><th></th></tr></thead>${plans.map((p) =>
        `<tr><td>${esc(p.name)}<div class="muted xs mono">${esc(p.id)} · ${day(p.created_at)}${p.shock_outcome ? ' · 叠加冲击 ' + esc(p.shock_outcome) : ''}</div></td><td class="sm">${esc((S.cache.chains || []).find((c) => c.no === p.chain_no)?.name || 'C' + p.chain_no)}</td>
          <td class="num tn">${(p.project_ids || []).length + p.custom.length}</td><td>${rt(p.result.years[3].rating)}</td><td class="num tn"><b>${pct(p.result.p_target)}</b></td><td><button class="btn sm" data-pl-load="${esc(p.id)}" data-pl-load-chain="${p.chain_no}">打开</button></td></tr>`).join('') || '<tr><td class="empty">还没有保存的方案</td></tr>'}</table></div>`;
  }

  /* =================================================================== 多主体推演（参考 MiroFish 五步流水线） */
  const SW_STEPS = [['1', '选择冲击', '影响推演结论'], ['2', '搭建环境', '主体与配置'], ['3', '逐期推演', '主体行动'], ['4', '推演报告', 'ReACT 报告智能体'], ['5', '深度互动', '访谈 · 追问']];
  const ACT_CN = { draw_inventory: '动用库存', switch_supplier: '切换供应商', expand_capacity: '扩产', report_gov: '上报政府', wait: '观望', coordinate_supply: '保供协调', issue_policy: '扶持政策', launch_recruit: '补链招商' };
  const ROLE_CN = { subject: '事件主体', alt_supplier: '替代供给方', downstream: '下游使用方', government: '政府' };
  const ROLE_C = { subject: '#C0573E', alt_supplier: '#4FA57E', downstream: '#8E80D6', government: '#4E9AA6' };
  async function pollTask(tid, label) {
    for (let i = 0; i < 1500; i++) {
      const t = await api('/swarm/tasks/' + tid);
      S.swTask = Object.assign({ label }, t); paintTask();
      if (t.status === 'completed' || t.status === 'failed') { S.swTask = null; paintTask(); if (t.status === 'failed') toast(label + '失败：' + (t.error || '')); return t; }
      await new Promise((r) => setTimeout(r, i < 20 ? 250 : 800));
    }
  }
  function paintTask() {
    const e = $('#swTask'); if (!e) return; const t = S.swTask;
    e.innerHTML = t ? `<div class="sw-task"><b>${esc(t.label)}</b><span class="muted sm">${esc(t.message || '')}</span><div class="bar"><i style="width:${t.progress || 0}%"></i></div><span class="tn sm">${t.progress || 0}%</span></div>` : '';
  }
  async function vSwarm() {
    await llmInfo();
    const L = S.cache.llm || {};
    if (!S.sw) {
      const [sims, outs] = await Promise.all([api('/swarm'), cache('outs', () => api('/outcomes'))]);
      const ok = outs.filter((o) => o.request.engine === 'supply_cut');
      return head('var(--sim)', '推演 · 多主体', '多主体推演', '影响推演回答「冲击怎么传」；多主体推演再往前一步：把冲击波及的省内企业和政府作为主体放进数字世界，让它们逐期观察、决策、行动——动用库存、切换供应商、扩产、上报、保供协调——行动又改变冲击的传导。最后与「不行动」对比，看哪些应对有效、哪些来不及。架构参考 MiroFish 的五步流水线；所有数字由引擎计算，大模型只参与决策与写作。') +
        `<div class="sw-steps">${SW_STEPS.map(([n, t, d]) => `<div class="sw-step"><i>${n}</i><b>${t}</b><span>${d}</span></div>`).join('')}</div>
        <div class="grid g2"><div class="card"><h3>从一个推演结论开始<small>目前支持供给中断 / 产能收缩</small></h3>${ok.map((o) => `<div class="chain-hit"><div class="nm">${esc(o.event ? o.event.title : o.id)}<div class="muted xs">${esc(o.concept_name)} · 强度 ${o.request.magnitude} · ${o.request.duration} 月 · 波及 ${o.impact_count} 个产品</div></div>
            <button class="btn sm" data-sw-new="${esc(o.id)}" data-sw-policy="rule">规则主体</button>${L.configured ? `<button class="btn ai sm" data-sw-new="${esc(o.id)}" data-sw-policy="llm">${aiTag} 大模型主体</button>` : ''}</div>`).join('') || '<div class="empty">还没有可用的推演结论，先去「影响推演」推演一个断供事件。</div>'}
          ${L.configured ? '' : llmOff('大模型主体决策与推演报告')}</div>
          <div class="card"><h3>已有的多主体推演<small>${sims.length}</small></h3>${sims.map((x) => `<div class="chain-hit"><div class="nm">${esc(x.title || x.id)}<div class="muted xs mono">${esc(x.id)} · ${day(x.created_at)} · ${x.agents} 个主体 · ${x.policy === 'llm' ? '大模型决策' : '规则决策'}${x.summary != null ? ' · 省内冲击降低 ' + pct(x.summary) : ''}</div></div>
            <span class="pill ${x.status === 'completed' ? 'ok' : 'line'}">${esc(x.status)}</span>${fresh(x.staleness)}<button class="btn sim sm" data-sw-open="${esc(x.id)}">打开</button></div>`).join('') || '<div class="empty">还没有</div>'}</div></div>`;
    }
    const s = await api('/swarm/' + S.sw);
    S.swData = s;
    const step = S.swStep || (s.report ? 4 : s.run ? 3 : s.env ? 2 : 1);
    const ob = s.outcome_brief || {};
    const tabs = `<div class="sw-steps tabs">${SW_STEPS.map(([n, t, d]) => {
      const k = +n, en = k === 1 || (k === 2 && s.env) || (k >= 3 && s.run);
      return `<button class="sw-step ${k === step ? 'on' : ''} ${en ? '' : 'off'}" ${en ? `data-sw-step="${k}"` : 'disabled'}><i>${n}</i><b>${t}</b><span>${d}</span></button>`;
    }).join('')}</div>`;
    let body = '';
    if (step === 1) {
      body = `<div class="card"><h3>冲击（来自影响推演）</h3><div class="kv"><span>结论</span><span><a data-open-out="${esc(s.outcome_id)}">${esc(s.outcome_id)}</a>${ob.event ? ' · ' + esc(ob.event.title) : ''}</span><span>情景</span><span>${esc(ob.engine_label)} · ${esc(ob.concept)} · 强度 ${ob.magnitude} · 持续 ${ob.duration} 期</span>
        <span>决策方式</span><span>${s.policy === 'llm' ? aiTag + ' 大模型从封闭动作集中选择，选错退回规则' : '规则策略（确定、可复现）'}</span><span>注入变量</span><span>${(s.injections || []).map((i) => `第 ${i.period} 期 ${i.kind === 'magnitude' ? '强度' : '持续期'} → ${i.value}`).join('；') || '无'}</span></div>
        <div class="row" style="margin-top:12px"><button class="btn sim" data-sw-prepare="1">${s.env ? '重新搭建环境' : '搭建环境 →'}</button></div></div>`;
    } else if (step === 2) {
      const ag = s.env.agents, roles = {};
      ag.forEach((a) => { roles[a.role] = (roles[a.role] || 0) + 1; });
      body = `<div class="grid g4">${Object.entries(roles).map(([k, v]) => kpi(ROLE_C[k], ROLE_CN[k], v, '')).join('')}</div>
        <div class="card" style="margin-top:16px"><h3>环境图谱<small>产品依赖网络（按距冲击源的传导层排列）与挂在各环节上的主体</small></h3><div id="swGraph" data-timeline="0"></div></div>
        <div class="grid g2" style="margin-top:16px"><div class="card"><h3>主体<small>来自企业产品表真实挂接 · 待复核</small></h3><table><thead><tr><th>主体</th><th>角色</th><th>环节</th><th class="num">份额</th><th class="num">库存</th><th class="num">切换时滞</th></tr></thead>${ag.map((a) =>
          `<tr><td><b class="mono xs">${a.id}</b> ${esc(a.name)}<div class="muted xs">${esc(a.persona)}</div></td><td><span class="pill" style="background:${ROLE_C[a.role]}22;color:${ROLE_C[a.role]}">${ROLE_CN[a.role]}</span></td><td class="sm">${esc(a.concept_name || '—')}</td>
            <td class="num tn">${a.capacity_share != null ? (a.capacity_share * 100).toFixed(1) + '%' : '—'}</td><td class="num tn">${a.inventory_months ? a.inventory_months + ' 月' : '—'}</td><td class="num tn">${a.switch_lag ? a.switch_lag + ' 期' : '—'}</td></tr>`).join('')}</table></div>
          <div class="stack"><div class="card"><h3>推演配置</h3><div class="kv"><span>推演期数</span><span>${s.env.config.periods} 期（一期≈一月）</span><span>冲击</span><span>强度 ${s.env.config.magnitude} · 持续 ${s.env.config.duration} 期</span><span>决策</span><span>${s.policy === 'llm' ? '大模型' : '规则'}</span></div>
            <table style="margin-top:10px">${Object.entries(s.env.config.params).map(([k, v]) => `<tr><td class="sm">${esc(v.label)}</td><td class="num tn sm">${esc(JSON.stringify(v.value))}</td><td>${v.calibrated ? '<span class="pill ok">已校准</span>' : '<span class="pill neg">H 未校准</span>'}</td></tr>`).join('')}</table></div>
            <div class="card"><h3>上帝视角：注入变量</h3><p class="sm ink2">在某一期改变冲击强度或持续期（如「第 2 期起停产延长到 6 个月」），重新运行看主体如何反应。</p>
              <div class="row"><label class="f">第几期<input type="number" id="injT" min="0" max="${s.env.config.periods - 1}" value="2" style="width:70px"></label><label class="f">变量<select id="injK"><option value="duration">持续期</option><option value="magnitude">强度</option></select></label><label class="f">新值<input type="number" id="injV" step="0.05" value="6" style="width:80px"></label><button class="btn" style="align-self:end" data-sw-inject="1">注入</button></div></div>
            <div class="row"><button class="btn sim" data-sw-start="1">${s.run ? '重新运行' : '开始逐期推演 →'}</button></div></div></div>`;
    } else if (step === 3) {
      const S2 = s.summary, rs = s.run.rounds, mx = Math.max(...rs.map((r) => r.max_impact), 1e-6);
      body = `<div class="grid g4">${kpi('var(--sim)', '主体动作', S2.actions, Object.entries(S2.by_action).map(([k, v]) => ACT_CN[k] + ' ' + v).join(' · '))}${kpi('var(--plan)', '省内主体累计冲击', pct(S2.exposure_cut), `降低：${f3(S2.exposure_base)} → ${f3(S2.exposure_run)}`)}${kpi('var(--event)', '生效太晚的动作', S2.late_actions, `冲击第 ${S2.duration} 期结束`)}${kpi('var(--acc)', '决策来源', s.policy === 'llm' ? `大模型 ${S2.decided_by.llm || 0}` : '规则', `规则 ${S2.decided_by.rule || 0}${s.policy_stats ? ' · 调用 ' + s.policy_stats.calls + ' 次' : ''}`)}</div>
        <div class="card" style="margin-top:16px"><h3>推演图谱<small>产品依赖网络 × 省内主体 · 播放看冲击逐期传导、主体在哪一期出手、哪些依赖被补强</small></h3><div id="swGraph" data-timeline="1"></div></div>
        <div class="card" style="margin-top:16px"><h3>逐期时间线<small>柱 = 产品环节最大冲击；点 = 主体动作</small></h3><div class="sw-tl">${rs.map((r) => `<div class="col"><div class="b" style="height:${(r.max_impact / mx) * 90}px" title="第 ${r.round} 期 环节最大冲击 ${r.max_impact}"></div><div class="dots">${s.run.actions.filter((x) => x.round === r.round).map((x) => `<i style="background:${ROLE_C[x.role]}" title="${esc(x.agent + '：' + ACT_CN[x.action])}"></i>`).join('')}</div><span>${r.round}</span></div>`).join('')}</div>
          <div class="muted xs" style="margin-top:6px">${Object.entries(ROLE_C).map(([k, c]) => `<i class="lg" style="background:${c}"></i>${ROLE_CN[k]}`).join('　')}</div></div>
        <div class="grid g2" style="margin-top:16px"><div class="card"><h3>动作日志<small>${s.run.actions.length}</small></h3><div class="sw-log">${s.run.actions.map((x) => `<div class="it"><span class="t tn">T${x.round}</span><span class="pill" style="background:${ROLE_C[x.role]}22;color:${ROLE_C[x.role]}">${ACT_CN[x.action]}</span><b>${esc(x.agent)}</b>${x.decided_by === 'llm' ? aiTag : ''}<div class="sm ink2">${esc(x.reason)}</div><div class="muted xs">→ ${esc(x.effect)}</div></div>`).join('')}</div></div>
          <div class="stack"><div class="card"><h3>主体：不行动 vs 行动后<small>累计承受冲击</small></h3><table>${S2.agent_rows.slice(0, 12).map((r) => `<tr><td class="sm">${esc(r.name)}<div class="muted xs">${esc(r.node)} · ${r.actions.map((a) => ACT_CN[a]).join('、') || '无动作'}</div></td><td class="num tn">${f3(r.base)}</td><td class="num tn"><b>${f3(r.run)}</b></td><td style="width:22%"><div class="bar"><i style="width:${r.base ? (r.run / r.base) * 100 : 0}%"></i></div></td></tr>`).join('')}</table></div>
            <div class="card"><h3>产品环节</h3><table>${S2.nodes.slice(0, 8).map((n) => `<tr><td class="sm">${esc(n.name)}</td><td class="num tn">峰值 ${f3(n.peak_base)} → <b>${f3(n.peak_run)}</b></td><td class="num tn">累计 ${f3(n.sum_base)} → <b>${f3(n.sum_run)}</b></td></tr>`).join('')}</table>
              <div class="note" style="margin-top:8px">库存只缓冲企业自身，不改变环节冲击；切换供应商按企业产能份额改变环节可替代度——省内小企业的行动很难改变整个环节，这是如实结果。</div></div>
            <div class="row"><button class="btn ai" data-sw-report="1" ${L.configured ? '' : 'disabled'}>${aiTag} 生成推演报告 →</button><button class="btn" data-sw-step="5">访谈主体</button></div></div></div>`;
    } else if (step === 4) {
      const rep = s.report;
      if (!rep) {
        body = `<div class="card">${L.configured ? `<p class="ink2">报告智能体先规划大纲，再逐章用 ReACT 方式调用工具（总览、时间线、主体记录、环节对比、时机检查、访谈）查推演记录后写作；每个结论必须引用事实编号，引用不存在的句子会被删除。</p><button class="btn ai" data-sw-report="1">${aiTag} 生成报告</button>` : llmOff('推演报告')}</div>`;
      } else {
        const fx = Object.fromEntries(rep.facts.map((f) => [f.id, f.text]));
        const cite = (t) => esc(t).replace(/\[(F\d+)\]/g, (m, k) => `<sup class="cite" title="${esc(fx[k] || '')}">${k}</sup>`).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n/g, '<br>');
        body = `<div class="card sw-report"><div class="ey" style="--c:var(--ai)">${aiTag} 推演报告 · ${esc(rep.model)} · ${day(rep.generated_at)}</div><h2>${esc(rep.outline.title)}</h2>${rep.outline.summary ? `<p class="lead">${cite(rep.outline.summary)}</p>` : ''}
          ${rep.sections.map((x, i) => `<h3>${i + 1}. ${esc(x.title)}</h3><div class="body">${cite(x.content)}</div><div class="muted xs">调用工具 ${x.tool_calls} 次：${x.trace.map((tr) => tr.tool).join('、')}${x.dropped.length ? ` · 删去 ${x.dropped.length} 句无效引用` : ''}</div>`).join('')}</div>
          <details class="card"><summary><b>事实清单</b>（${rep.facts.length} 条，报告只能引用这些）</summary>${rep.facts.map((f) => `<div class="sm"><b class="mono">[${f.id}]</b> ${esc(f.text)}</div>`).join('')}</details>`;
      }
    } else if (step === 5) {
      const ag = s.env.agents;
      const hist = s.chat || [];
      body = `<div class="grid g2"><div class="card"><h3>${aiTag} 访谈主体<small>只依据画像与推演记录回答</small></h3>${L.configured ? `<div class="row"><select id="ivA" style="width:280px">${ag.map((a) => `<option value="${a.id}">${a.id} ${esc(a.name)}（${ROLE_CN[a.role]}）</option>`).join('')}</select></div>
          <div class="row" style="margin-top:8px"><input type="text" id="ivQ" style="flex:1" value="你在这次停产冲击里做了什么？为什么？"><button class="btn ai" data-sw-interview="1">提问</button></div>
          <div>${(S.swIv || []).map((x) => `<div class="adv"><b>${esc(x.name)}</b>：${esc(x.answer)}<small>问：${esc(x.question)}${x.retried ? ' · 首次回答声称做过未做的动作，已要求按记录重答' : ''}${(x.unsupported_claims || []).length ? ' · <span style="color:#B3453B">仍含记录外说法：' + esc(x.unsupported_claims.join('、')) + '</span>' : ''}</small></div>`).join('')}</div>` : llmOff('访谈')}</div>
        <div class="card"><h3>${aiTag} 追问报告</h3>${!s.report ? '<div class="muted sm">先生成报告</div>' : `<div class="sw-chat">${hist.map((m) => `<div class="m ${m.role}">${esc(m.content)}</div>`).join('') || '<div class="muted sm">例如：哪些企业的应对最有效？政府介入早一点会怎样？</div>'}</div>
          <div class="row" style="margin-top:8px"><input type="text" id="swMsg" style="flex:1" placeholder="追问报告作者"><button class="btn ai" data-sw-chat="1">发送</button></div>`}</div></div>`;
    }
    return `<div class="crumb"><span><a data-sw-home="1">多主体推演</a></span><span class="mono">${esc(s.id)}</span></div>` +
      head('var(--sim)', '多主体推演', esc((s.report && s.report.outline.title) || (ob.event ? ob.event.title : s.outcome_id)), '', `${fresh(s.staleness)}<span class="pill line">${esc(s.status)}</span>`) + tabs + '<div id="swTask"></div>' + body +
      `<div class="note" style="margin-top:16px">口径：主体来自企业产品表挂接（待复核）；主体动作的效果与时滞为我方设定（H，未校准），与影响推演 IOPE 的见效窗口同一口径；推演结果存情景空间，不写回本体。</div>`;
  }

  /* =================================================================== 监测与预警 */
  async function vAnalyze() {
    const [F, A] = await Promise.all([api('/findings'), api('/alerts')]);
    const by = (k) => F.filter((f) => f.kind === k);
    const lv = (l) => `<span class="pill ${{ red: 'neg', orange: 'ev', yellow: 'warn', blue: 'acc' }[l]}"><i class="d"></i>${{ red: '红', orange: '橙', yellow: '黄', blue: '蓝' }[l] || l}</span>`;
    const row = (f) => `<tr><td style="width:56px">${lv(f.level)}</td><td><b>${esc(f.title)}</b><div class="muted xs">${esc(f.detail)}</div></td><td class="sm" style="width:120px">${f.signals.slice(0, 2).map((s) => `<a data-goto-ev="${esc(s)}">查看事件</a>`).join('<br>')}${f.signals.length > 2 ? `<div class="muted xs">共 ${f.signals.length} 条</div>` : ''}</td></tr>`;
    await llmInfo();
    const L = S.cache.llm, B = S.brief;
    const briefCard = `<div class="card ai-card" style="margin-bottom:16px"><h3>${aiTag} 态势简报<small>大模型归纳本体事件与推演结论，每条标注依据</small><span class="r">${L.configured ? `<button class="btn ai sm" data-brief="1">${B && B.data ? '重新生成' : '生成简报'}</button>` : ''}</span></h3>
      ${!L.configured ? llmOff('态势简报') : !B ? '<div class="muted sm">点「生成简报」，大模型会归纳本体里的事件与推演结论。</div>' : B.loading ? '<div class="muted sm">大模型生成中…</div>' : B.error ? `<div class="note neg">${esc(B.error)}</div>`
        : `<div class="ai-head">${esc(B.data.title)}</div>${B.data.points.map((p) => `<div class="adv">${esc(p.text)}<small>依据：${p.targets.map((t, k) => `<a data-${t.startsWith('OUT') ? 'open-out' : 'goto-ev'}="${esc(t)}">${esc(p.refs[k])}</a>`).join(' · ')}</small></div>`).join('')}
          ${B.data.next.length ? `<div class="sm" style="margin-top:10px"><b>建议下一步：</b>${B.data.next.map(esc).join('；')}</div>` : ''}<div class="muted xs" style="margin-top:6px">${esc(B.data.model)} · 依据 ${B.data.facts} 条事实${B.data.cached ? ' · 缓存' : ''}</div>`}</div>`;
    return head('var(--event)', '态势感知 · 分析', '监测与预警', '结论只来自本体里的事件，每条都能点回原事件；阈值为我方设定，未校准。推演结论会写成态势感知格式的预警规则，送回感知端监测后续资讯，验证推演是否成立。') +
      briefCard + `<div class="grid g3">${kpi('var(--sim)', '冲击监测', by('shock_watch').length, '已推演的本体事件')}${kpi('var(--accent)', '对象动态', by('object_activity').length, '被多条事件提及的产业链')}${kpi('var(--event)', '待人确认', by('needs_human').length, '可推演但缺对象、锚点或参数')}</div>
      <div class="grid g2" style="margin-top:16px"><div class="stack"><div class="card"><h3>冲击监测</h3><table>${by('shock_watch').map(row).join('') || '<tr><td class="muted">无</td></tr>'}</table></div>
        <div class="card"><h3>对象动态</h3><div class="scroll" style="max-height:380px"><table>${by('object_activity').map(row).join('')}</table></div></div></div>
        <div class="stack"><div class="card"><h3>回送态势感知的预警规则<small>${A.rules.length} 条 · 默认停用</small><span class="r"><a href="/api/alerts" download="alerts_feedback.json">下载</a></span></h3><table>${A.rules.map((a) =>
          `<tr><td>${lv(a.level)}</td><td><b>${esc(a.name)}</b><div class="muted xs">${esc(a.description)}</div></td><td><a class="mono" data-node="${esc(a.condition.node_code_prefix)}">${esc(a.condition.node_code_prefix)}</a></td></tr>`).join('') || '<tr><td class="muted">无</td></tr>'}</table></div>
        <div class="card"><h3>待人确认</h3><div class="scroll" style="max-height:380px"><table>${by('needs_human').map(row).join('')}</table></div></div></div></div>`;
  }

  /* =================================================================== 产业事件本体 */
  async function vOntology() {
    const O = await api('/ontology'), st = O.store;
    const fam = O.families || {};
    return head('var(--accent)', '本体 · 产业事件本体', '产业事件本体与事件库分层', '产业事件本体是网链本体里的一个子本体：事件是对象，落在产业节点、企业和产业环节上；本体规定每类事件能否推演、映射到哪种情景、方向和参数从哪里来。事件库按「该留的留，该进的进」分层。') +
      `<div class="tier">
        <div class="box src"><h4>留在原库<span class="pill line">只读 · 不搬走</span></h4><div class="big">${n0(st.sources.reduce((a, s) => a + s.total - s.in_ontology, 0))}</div><div class="muted sm">条历史事件</div>
          <ul>${st.sources.map((s) => `<li>${esc(s.label)}：${n0(s.total)} 条（${s.available ? '已连接' : '<b style="color:var(--neg)">不可用</b>'}）<div class="muted xs mono">${esc(s.path)}</div></li>`).join('')}</ul></div>
        <div class="mid"><div class="q"><b>跨源查询</b><div style="font-family:var(--f-display);font-size:16px;font-weight:700;line-height:1.5">这个对象上发生了什么？<br>历史上类似的事有哪些？</div><div class="muted xs" style="margin-top:6px">事件库与对象画像用同一个查询，同时返回两层</div></div></div>
        <div class="box onto"><h4>进入本体<span class="pill acc">可行动 · 可推演</span></h4><div class="big">${n0(st.ontology)}</div><div class="muted sm">个事件对象 · 被结论引用 ${st.pinned}</div>
          <ul>${Object.entries(st.reasons).map(([k, v]) => `<li>${esc(REASON[k] || k)}：${v}</li>`).join('')}<li>落到节点 / 企业 / 产业环节，生成情景，可推演</li></ul></div></div>
      <div class="card" style="margin-top:16px"><h3>进出规则<small>config/event_store.yaml</small></h3>
        <div class="row"><span class="ink2 sm">当前时点 <b class="tn">${day(st.as_of)}</b>，时间窗 <b>${st.window_days}</b> 天（${st.window_from} 起）。进入：时间窗内 · 平台接入 · 人工纳入；退出：过窗且未被纳入、未被结论引用。</span><span class="sp"></span>
          <input type="text" id="sweepAt" value="${esc(day(st.as_of))}" style="width:120px" /><button class="btn" data-sweep="1">按此时点刷新本体事件</button></div>
        <div class="muted xs" style="margin-top:8px">原库访问审计：${st.audit.map((a) => `${esc(a.source)} ${esc(a.op)} ×${a.n}`).join(' · ')}</div></div>
      <div class="card"><h3>事件类型 → 情景<small>${O.types.length} 类 · ${esc(O.version)}</small></h3><table><thead><tr><th>事件类型</th><th>事件族</th><th>能否推演</th><th>默认情景</th><th>方向词</th><th>说明</th></tr></thead>${O.types.map((t) =>
        `<tr><td><b>${esc(t.type)}</b></td><td class="sm">${esc(fam[t.family] || t.family)}</td><td>${{ yes: '<span class="pill ok">可推演</span>', conditional: '<span class="pill warn">有条件</span>', no: '<span class="pill">只作监测</span>' }[t.simulable]}</td>
          <td class="sm">${t.subtype ? esc(t.subtype + ' ' + ((O.subtypes[t.subtype] || {}).label || '')) : '—'}</td><td class="xs ink2">${Object.entries(t.cues).map(([k, v]) => esc(k) + '：' + esc(v.slice(0, 4).join('、'))).join('<br>') || '—'}</td><td class="xs muted">${esc(t.reason)}</td></tr>`).join('')}</table></div>`;
  }

  /* =================================================================== 本体中枢总览 */
  const ZONE_CN = { fact: ['事实区', 'F / C / I · 世界对象、关系、已准入事件；只经本体构建、事件准入、治理确认写入', '#1E5D69'],
    model: ['模型层', '事件类型、情景小类、参数定义、行动目录 —— 事件与情景在这里建模', '#6A43B0'],
    hypothesis: ['假设区', 'H · 情景、推演结果、方案；只引用事实区，不能修改事实区', '#B4772A'] };
  async function vHub() {
    const [M, A, PL] = await Promise.all([cache('hubModel', () => api('/hub/model')), api('/agents'),
      cache('platAlign', () => api('/platform?align=1').catch(() => null))]);
    const ps = Object.entries(M.params), cal = ps.filter(([, v]) => v.calibrated).length;
    const owners = {}; ps.forEach(([k, v]) => (owners[v.owner] = owners[v.owner] || []).push([k, v]));
    const OWN = { event_to_scenario: '事件 → 情景', impact: '影响推演', swarm: '多主体推演', plan: '项目策划' };
    return head('#6A43B0', '本体中枢', '本体中枢：世界状态与智能体协作的黑板',
      '三层架构的中间层。中枢只放「世界状态」：别的智能体要用、需要治理、结论要追溯、丢了不能重算的信息。事实区与假设区分开：推演、策划写假设区，写事实区会被拒绝；智能体之间不直接传数据，只经中枢读写。') +
      (() => {
        if (!PL) return '';
        const i = PL.info || {}, a = PL.align || {}, sy = a.sync || {};
        return `<div class="card" style="margin-bottom:16px"><h3>数据源：iChainWorld 本体智能平台<small>${i.ok ? (i.kind === 'api' ? '开放 API · 实时' : '离线快照') : '不可用'} · ${esc(i.version || '')}${sy.at ? ' · 同步于 ' + day(sy.at) : ''}</small></h3>
          <div class="grid g4">
            ${kpi('#6A43B0', '产业节点', a.l4_nodes || '—', `${a.platform_nodes || 0} 个含上层（领域 / 板块 / 赛道 / 链）`)}
            ${kpi('#6A43B0', '供应关系', a.edges || '—', '平台 supply_relation（只取 confirmed）')}
            ${kpi('#6A43B0', '企业 / 省内产品', `${a.companies || '—'} / ${a.products || '—'}`, '省内企业的已挂接产品进本地库')}
            ${kpi('#6A43B0', '版本', esc(String(i.version || '').replace('api:', '')), i.space ? '空间 ' + esc(i.space) : '')}
          </div>
          <div class="note" style="margin-top:10px">我方扩展对齐到平台：路线图链内节点 ${a.roadmap_mapped || 0}/${a.roadmap_nodes || 0}（名称匹配，可复核）；产业链 ${a.roadmap_chains_mapped || 0}/${a.roadmap_chains || 0}；项目 ${a.projects_mapped || 0}/${a.projects || 0}。未对齐的节点不参与链降档与项目叠加。<br>平台没有「依赖度 / 可替代度 / 时滞」，按供应类型给默认值（H，未校准）；推演结果引用平台版本，平台发新版后结论自动过期。</div></div>`;
      })() +
      `<div class="hub-zones">${['fact', 'model', 'hypothesis'].map((z) => `<div class="hz" style="--c:${ZONE_CN[z][2]}"><div class="hz-h"><b>${ZONE_CN[z][0]}</b><span>${esc(ZONE_CN[z][1])}</span></div>
        ${M.zones[z].map((o) => `<div class="hz-o"><b>${esc(o.label)}</b> <span class="mono xs muted">${esc(o.type)}</span><div class="xs ink2">${esc(o.meaning)}</div></div>`).join('')}</div>`).join('')}</div>
      <div class="grid g2" style="margin-top:16px">
        <div class="card"><h3>智能体怎样读写中枢<small>编排层 · ${A.agents.length} 个</small></h3><table><thead><tr><th>智能体</th><th>读</th><th>写</th></tr></thead>${A.agents.map((a) =>
          `<tr><td><b>${esc(a.name)}</b><div class="mono xs muted">${esc(a.code)}</div></td><td class="sm ink2">${esc(a.reads)}</td><td class="sm">${esc(a.writes)}</td></tr>`).join('')}</table></div>
        <div class="card"><h3>关系类型<small>${Object.keys(M.relations).length}</small></h3><table>${Object.entries(M.relations).map(([k, r]) =>
          `<tr><td class="mono xs"><b>${esc(k)}</b></td><td class="xs">${esc([].concat(r.frm).join(' / '))} → ${esc([].concat(r.to).join(' / '))}</td><td class="xs muted">${esc(String(r.meaning).slice(0, 40))}</td></tr>`).join('')}</table></div></div>
      <div class="card"><h3>参数登记<small>${ps.length} 个 · 已校准 ${cal} · 推演结果引用参数版本 ${esc(M.rules_digest)}</small></h3>
        <div class="grid g2">${Object.entries(owners).map(([o, xs]) => `<div><h4 class="sm" style="margin:6px 0">${esc(OWN[o] || o)}</h4><table>${xs.map(([k, v]) =>
          `<tr><td class="sm">${esc(v.label)}<div class="mono xs muted">${esc(k)}</div></td><td class="num tn sm">${esc(JSON.stringify(v.value))}</td><td>${v.calibrated ? '<span class="pill ok">已校准</span>' : '<span class="pill neg">' + esc(v.status) + ' 未校准</span>'}</td></tr>`).join('')}</table></div>`).join('')}</div></div>
      <div class="grid g2"><div class="card"><h3>统一行动目录<small>${M.actions.length} 类 · 主体智能体只能从这里选</small></h3><table><thead><tr><th>行动</th><th>执行主体</th><th>多主体推演中的动作</th></tr></thead>${M.actions.map((a) =>
          `<tr><td><b class="sm">${esc(a.label)}</b><div class="mono xs muted">${esc(a.key)}</div></td><td class="sm">${a.actor === 'government' ? '政府' : '企业'}${a.kind === 'firm' ? ' · 经营' : ''}</td><td class="xs">${(a.agent_actions || []).map((x) => esc(ACT_CN[x] || x)).join('、') || '<span class="muted">—</span>'}</td></tr>`).join('')}</table></div>
        <div class="card"><h3>函数登记<small>${Object.keys(M.functions).length} 个 · 实现都在平台代码里${M.function_problems.length ? ' · <b style="color:var(--neg)">' + M.function_problems.length + ' 个找不到实现</b>' : ' · 全部可定位'}</small></h3><table>${Object.entries(M.functions).map(([k, f]) =>
          `<tr><td class="mono xs"><b>${esc(k)}</b></td><td class="xs">${esc(f.out || f.rule || '')}</td><td class="mono xs muted">${esc(f.impl)}</td></tr>`).join('')}</table></div></div>`;
  }

  /* =================================================================== 智能体工作台（编排层） */
  async function vAgents() {
    await llmInfo();
    const [A, WF] = await Promise.all([api('/agents'), api('/workflows')]);
    const rows = (await api('/events?tier=ontology')).rows || [];
    const sim = rows.filter((r) => r.stop === '已推演').concat(rows.filter((r) => r.stop !== '已推演' && r.subtype && !String(r.stop).startsWith('本体')))
      .filter((r, i, a) => a.findIndex((x) => x.id === r.id) === i);
    const tasks = A.tasks.slice(0, 12);
    return head('#B4772A', '群体智能编排层', '智能体工作台',
      '编排层负责让智能体干活：任务、工作流、进度与日志、模型调用都在这里；智能体的产物写进本体中枢。工作流把几个智能体串起来——从一条事件出发，依次得到情景、影响推演、多主体推演、受冲击链的方案对比——每一步的产物都是中枢里的对象，下一步只拿编号去中枢读。') +
      `<div class="card"><h3>工作流：从一条事件跑到底<small>${WF.steps.map((x) => esc(x.agent)).join(' → ')}</small></h3>
        <div class="wf-steps">${WF.steps.map((x, i) => `<div class="wf-s"><i>${i + 1}</i><b>${esc(x.agent)}</b><span>${esc(x.label)}</span></div>`).join('<span class="wf-ar">→</span>')}</div>
        <div class="row" style="margin-top:12px"><label class="f">中枢事件<select id="wfEv" style="width:420px">${sim.map((r) => `<option value="${esc(r.id)}" ${r.id === 'EV-evc-demo-reducer-halt-001' ? 'selected' : ''}>${esc(r.title.slice(0, 40))}（${esc(r.subtype || '—')}）</option>`).join('')}</select></label>
          <label class="ck"><input type="checkbox" id="wfRep" ${(S.cache.llm || {}).configured ? '' : 'disabled'}> 最后生成报告（大模型）</label>
          <button class="btn sim" data-wf-run="1" style="align-self:end">运行工作流</button></div>
        <div id="wfTask"></div></div>
      ${S.wf ? await wfView(S.wf) : ''}
      <div class="grid g2"><div class="card"><h3>智能体<small>读写中枢 · 工作记忆在编排层</small></h3>${A.agents.map((a) =>
        `<div class="ag-row"><b>${esc(a.name)}</b><span class="mono xs muted">${esc(a.code)}</span><div class="xs ink2">读：${esc(a.reads)}<br>写：${esc(a.writes)}</div>
          <div class="xs muted">${Object.entries(a.memory || {}).map(([k, v]) => `${esc(k)} ${v}`).join(' · ')}${a.count != null ? ` · 中枢产物 ${a.count}` : ''}</div>${a.key === 'event_agent' ? '<button class="btn sm" data-scan="1">扫描原库</button>' : ''}</div>`).join('')}
        <div class="muted xs" style="margin-top:8px">模型网关：累计调用 ${A.llm.calls} 次（缓存与审计在编排库 data/orchestration.db）</div></div>
        <div class="card"><h3>最近任务<small>${tasks.length}</small></h3><table>${tasks.map((t) => `<tr><td class="sm"><b>${esc(t.agent)}</b> · ${esc(t.kind)}<div class="mono xs muted">${esc(t.ref)}</div></td><td class="xs ink2">${esc(t.message)}</td><td><span class="pill ${t.status === 'completed' ? 'ok' : t.status === 'failed' ? 'neg' : 'line'}">${esc(t.status)}</span></td></tr>`).join('') || '<tr><td class="muted">还没有</td></tr>'}</table>
          ${WF.items.length ? `<h4 class="sm" style="margin:12px 0 4px">工作流</h4>${WF.items.map((w) => `<div class="chain-hit"><div class="nm sm">${esc(w.id)}<div class="muted xs">${esc(w.message)}</div></div><button class="btn sm" data-wf-open="${esc(w.id)}">查看</button></div>`).join('')}` : ''}</div></div>`;
  }
  async function wfView(wid) {
    const w = await api('/workflows/' + wid), st = w.state || {}, pr = st.products || {};
    const link = (k, v) => k === 'impact' ? `<a data-open-out="${esc(v)}">${esc(v)}</a>` : k === 'swarm' || k === 'report' ? `<a data-sw-open="${esc(v)}" data-v-go="swarm">${esc(v)}</a>` : esc(Array.isArray(v) ? v.join('、') : v);
    return `<div class="card"><h3>工作流 ${esc(wid)}<small>${esc(w.task.status)} · ${esc(st.event_id || '')}</small></h3>
      <table><thead><tr><th>步骤</th><th>产物（中枢对象）</th></tr></thead>${(st.steps || []).map((k) => `<tr><td class="sm"><b>${esc(k)}</b></td><td class="sm mono">${pr[k] ? link(k, pr[k]) : '<span class="muted">—</span>'}</td></tr>`).join('')}</table>
      ${(st.plan_rows || []).map((r) => `<div class="adv"><b>${esc(r.chain)}</b>：冲击后 ${esc(r.rating_now)} → ${esc(r.rating_after)}；2030 达标概率 原清单 <b>${pct(r.p_target.with_projects)}</b> · 不行动 ${pct(r.p_target.no_action)} · 无冲击 ${pct(r.p_target.no_shock)}
        <small>原清单逐年：${r.years.with_projects.map(([y, g]) => esc(y + ' ' + g)).join(' → ')}；不行动：${r.years.no_action.map(([y, g]) => esc(y + ' ' + g)).join(' → ')}</small></div>`).join('')}
      ${(st.notes || []).map((n) => `<div class="note" style="margin-top:6px">${esc(n)}</div>`).join('')}
      <details style="margin-top:8px"><summary class="sm">日志（${w.logs.length}）</summary>${w.logs.map((l) => `<div class="xs"><span class="mono muted">${esc(l.agent)}</span> ${esc(l.action === 'workflow' ? l.stage : l.action)}</div>`).join('')}</details></div>`;
  }
  async function pollAgentTask(tid, box) {
    for (let i = 0; i < 2400; i++) {
      const t = await api('/agents/tasks/' + tid), e = $(box);
      if (e) e.innerHTML = `<div class="sw-task"><b>${esc(t.agent)}</b><span class="muted sm">${esc(t.message || '')}</span><div class="bar"><i style="width:${t.progress || 0}%"></i></div><span class="tn sm">${t.progress || 0}%</span></div>`;
      if (t.status === 'completed' || t.status === 'failed') { if (t.status === 'failed') toast('失败：' + (t.error || '')); return t; }
      await new Promise((r) => setTimeout(r, i < 20 ? 300 : 900));
    }
  }

  /* =================================================================== 治理 */
  async function vGovern() {
    const d = await api('/identity?relation=concept_anchor');
    const F = { candidate: (r) => r.status === 'candidate', decided: (r) => r.options.some((o) => o.decision), exact: (r) => r.status === 'exact' || r.status === 'confirmed', unmapped: (r) => r.status === 'unmapped' || r.status === 'rejected' };
    const rows = d.rows.filter(F[S.gov]);
    return head('var(--accent)', '本体 · 治理', '身份对照治理', '链见产业环节与平台产业节点之间的对照是推演的桥：事件落到平台节点，经对照找到产业环节，才能沿依赖图传导。候选对照需要人确认；确认或驳回立即生效，依赖旧对照的推演结论会标为过期。') +
      `<div class="row" style="margin-bottom:14px">${seg('gov', [['candidate', '待确认', d.rows.filter(F.candidate).length], ['decided', '已有决定', d.rows.filter(F.decided).length], ['exact', '一致 / 已确认', d.rows.filter(F.exact).length], ['unmapped', '未对照', d.rows.filter(F.unmapped).length]], S.gov)}<span class="sp"></span><span class="muted xs mono">对照版本 ${esc(d.version)}</span></div>
      <div class="card"><table><thead><tr><th>产业环节</th><th>对照到的平台节点</th><th>状态</th><th>操作</th></tr></thead>${rows.slice(0, 150).map((g) => {
        const a = g.options.find((o) => o.rank === 0) || g.options[0];
        return `<tr><td><b>${esc(g.name)}</b><div class="muted xs">${esc(g.from_id)} · ${esc(g.group)}</div></td><td>${a ? `<a data-node="${esc(a.to_id.slice(2))}">${esc(a.to_name)}</a> <span class="muted xs">${esc(a.to_id.slice(2))} · ${a.score}</span>${a.note ? `<div class="muted xs">${esc(a.note)}</div>` : ''}` : '<span class="muted">—</span>'}</td><td>${stPill(g.status)}</td>
          <td style="white-space:nowrap">${a ? (a.decision ? `<button class="btn sm" data-decide="${esc(g.from_id)}|${esc(a.to_id)}|">撤销</button>` : `<button class="btn sm" data-decide="${esc(g.from_id)}|${esc(a.to_id)}|confirmed">确认</button> <button class="btn sm" data-decide="${esc(g.from_id)}|${esc(a.to_id)}|rejected">驳回</button>`) : ''}</td></tr>`; }).join('')}</table></div>`;
  }

  /* =================================================================== 世界 */
  async function vWorld() {
    const w = await cache('world', () => api('/world')), c = w.counts;
    const l1 = w.tree.filter((t) => t.level === 1);
    return head('var(--accent)', '本体 · 世界', '世界与数据来源', '网链本体是大世界：产业节点、企业、产业环节、路线图链与项目。产业事件本体建在它上面；本平台不重建完整本体，只导入推演需要的部分，并与之对照。') +
      `<div class="grid g4">${kpi('var(--accent)', '产业节点', n0(c.IndustryNode), 'L3 产业链 ' + w.tree.filter((t) => t.level === 3).length + ' 条')}${kpi('var(--accent)', '企业 · 产品挂接', n0(c.Enterprise), n0(c.Product) + ' 条挂接')}
        ${kpi('var(--sim)', '产业环节 · 依赖边', c.ProductConcept + ' · ' + c.Dependency, '推演沿依赖边传导')}${kpi('var(--plan)', '路线图链 · 项目', c.RoadmapChain + ' · ' + n0(c.Project), n0(c.ChainNode) + ' 个链内节点')}</div>
      <div class="card" style="margin-top:16px"><h3>数据来源<small>导入后平台运行不依赖来源文件；事件不导入，见产业事件本体</small></h3><table><thead><tr><th>来源</th><th class="num">行数</th><th>说明</th><th>摘要</th></tr></thead>${w.sources.map((s) =>
        `<tr><td class="mono">${esc(s.name)}</td><td class="num tn">${n0(s.rows)}</td><td class="sm">${esc(s.note)}<div class="muted xs">${esc(s.path.replace(/^.*Claw-2\//, ''))}</div></td><td class="mono">${esc(s.sha16)}</td></tr>`).join('')}</table></div>
      <div class="card"><h3>世界的结构<small>板块 → 业务方向 → 产业链；数字 = 挂接企业；紫框 = 有可推演的产业环节</small></h3>
        ${l1.map((a) => `<div class="tree-l1">${esc(a.name)}</div>` + w.tree.filter((t) => t.level === 2 && t.parent === a.code).map((b) =>
          `<div class="tree-l2">${esc(b.name)}</div><div>${w.tree.filter((t) => t.level === 3 && t.parent === b.code).map((t) => `<span class="l3 ${t.concepts ? 'has' : ''}" data-node="${esc(t.code)}">${esc(t.name)}<b>${t.firms}</b></span>`).join('')}</div>`).join('')).join('')}</div>`;
  }

  /* =================================================================== AI 态势监测 */
  const MON_TABS = [['overview', '总览'], ['items', '态势清单'], ['chains', '产业链跟踪'], ['causal', '因果链'], ['briefs', '产业简报'], ['assistant', '研究助手'], ['subscriptions', '订阅预警'], ['impact', '平台成效'], ['evolution', '本体演化'], ['cognition', '态势认知'], ['runs', '采集运行']];
  const BC = { '大算力': 'var(--event)', '大数据': 'var(--accent)', '大模型': 'var(--sim)', '智能终端': 'var(--plan)', '宏观专项': 'var(--warn)' };
  const monImp = (n) => n == null ? '<span class="pill">影响力 —</span>' : `<span class="pill ${n >= 8 ? 'neg' : n >= 6 ? 'warn' : 'acc'}">影响力 ${n}</span>`;
  const monTabBar = () => `<div class="mon-tabs">${MON_TABS.map(([k, l]) => `<button class="${S.mon.tab === k ? 'on' : ''}" data-mon-tab="${k}">${l}</button>`).join('')}</div>`;

  async function vMonitor() {
    const M = S.mon;
    const chains = await cache('monChains', () => api('/monitor/chains?days=30'));
    let body = '';
    if (M.tab === 'overview') body = await monOverview();
    else if (M.tab === 'items') body = await monItems(chains);
    else if (M.tab === 'chains') body = await monChains(chains);
    else if (M.tab === 'causal') body = await monCausal();
    else if (M.tab === 'briefs') body = await monBriefs();
    else if (M.tab === 'assistant') body = await monAssistant(chains);
    else if (M.tab === 'subscriptions') body = await monSubscriptions(chains);
    else if (M.tab === 'impact') body = await monImpact();
    else if (M.tab === 'evolution') body = await monEvolution(chains);
    else if (M.tab === 'cognition') body = await monCognition(chains);
    else body = await monRuns(chains);
    return head('var(--event)', '态势感知 · 本体驱动', 'AI 态势监测',
      '以平台本体的 104 条产业链、1,756 个链节点、6,831 家企业为关注点，每天全网检索、去重、归链；动态按产业链组织，再合成因果链和产业简报。研究员可通过 OAG API / MCP 直接查这份动态库。',
      `<button class="btn" data-mon-run="daily">立即采集</button><button class="btn ai" data-mon-synth="brief">生成日报</button>`) + monTabBar() + body;
  }

  async function monOverview() {
    const [ov, top, causal] = await Promise.all([
      api('/monitor/overview'),
      api('/monitor/items?min_impact=8&limit=8'),
      api('/monitor/causal?days=30&limit=3'),
    ]);
    const max = Math.max(1, ...ov.trend.map((x) => x.items || 0));
    const spark = ov.trend.slice(-30).map((x) => `<div class="mon-bar" title="${esc(x.day)}：${x.items} 条动态"><i style="height:${Math.max(3, (x.items / max) * 100)}%"></i></div>`).join('');
    const boards = ov.by_board.map((b) => `<div class="mon-brow"><span>${esc(b.board)}</span><div class="bar"><i style="width:${Math.min(100, (b.items / Math.max(1, ...ov.by_board.map((x) => x.items))) * 100)}%;background:${BC[b.board] || 'var(--accent)'}"></i></div><b class="tn">${n0(b.items)}</b></div>`).join('');
    const latest = top.items.map(monCard).join('') || '<div class="empty">还没有高影响动态</div>';
    const cc = causal.chains.map(monCausalCard).join('') || '<div class="empty">因果链会在积累到足够高影响动态后生成</div>';
    return `${ov.seed && ov.seed.items ? `<div class="note">当前 ${n0(ov.seed.items)} 条是老师报告种子（仅作演示与对照，未逐条核验）；平台检索动态 ${n0(ov.live)} 条。${ov.last_run ? `最近一次采集：${esc(day(ov.last_run.started_at))} · ${esc(ov.last_run.status)}` : ''}</div>` : ''}
      <div class="grid g4" style="margin:14px 0 16px">
        ${kpi('var(--event)', '今日新增', n0(ov.recent), '按 first_seen 计')}
        ${kpi('var(--event)', '近 30 天动态', n0(ov.window), '全部来源合计')}
        ${kpi('var(--neg)', '高影响（≥8）', n0(ov.high_impact), '近 30 天 · 待人工复核')}
        ${kpi('var(--accent)', '覆盖产业链', `${n0(ov.covered_chains)}<small>/${ov.chains}</small>`, `覆盖链节点 ${n0(ov.covered_nodes)}/${n0(ov.nodes)} · 企业 ${n0(ov.covered_enterprises)}/${n0(ov.enterprises)}`)}
      </div>
      <div class="split-r"><div class="stack">
        <div class="card"><h3>30 天动态趋势<small>每日入库（按发布时间）</small></h3><div class="mon-spark">${spark || '<div class="empty">暂无趋势</div>'}</div></div>
        <div class="card"><h3>板块分布<small>近 30 天 · 按链归属去重</small></h3>${boards || '<div class="empty">暂无</div>'}</div>
        <div class="card"><h3>最新高影响动态<small>影响力 ≥8 · 点击看详情</small><span class="r"><a data-mon-tab="items">全部动态 →</a></span></h3>${latest}</div>
      </div><div class="stack">
        <div class="card"><h3>最新因果链<small>假设性质，引用可回查</small><span class="r"><a data-mon-tab="causal">全部 →</a></span></h3>${cc}</div>
        <div class="card"><h3>采集与质量</h3><div class="kv"><span>待分类</span><span class="tn">${n0(ov.pending)}</span><span>最近运行</span><span>${ov.last_run ? esc(ov.last_run.started_at) + ' · ' + esc(ov.last_run.status) : '—'}</span><span>种子 / 实时</span><span class="tn">${n0(ov.seed && ov.seed.items)} / ${n0(ov.live)}</span></div>
          <div class="row" style="margin-top:12px"><button class="btn sm" data-mon-tab="runs">查看采集运行 →</button></div></div>
      </div></div>`;
  }

  function monCard(r) {
    return `<div class="mon-item ${r.id === S.mon.selected ? 'cur' : ''}" data-mon-item="${esc(r.id)}">
      <div class="m"><span class="tn">${esc(day(r.published_date))}</span><span class="pill">${esc(r.category || '未分类')}</span>${monImp(r.impact)}${r.origin === 'seed' ? '<span class="pill line">种子</span>' : ''}<span class="sp"></span><span class="muted xs">${esc(r.source || '')}</span></div>
      <div class="t">${esc(r.title)}</div>
      <div class="s">${esc((r.summary || r.excerpt || '').slice(0, 180))}</div>
      <div class="c">${(r.chains || []).slice(0, 3).map((c) => `<span class="chip">${esc(c.name)}</span>`).join('')}</div></div>`;
  }

  async function monItems(chains) {
    const M = S.mon;
    const qs = new URLSearchParams({ limit: '30' });
    ['q', 'from', 'to', 'board', 'track', 'chain', 'category', 'min_impact', 'origin', 'node'].forEach((k) => { if (M[k]) qs.set(k, M[k]); });
    if (M.cursor) qs.set('cursor', M.cursor);
    const d = await api('/monitor/items?' + qs);
    M.nextCursor = d.next_cursor;
    const selId = M.selected && d.items.find((x) => x.id === M.selected) ? M.selected : (d.items[0] && d.items[0].id);
    M.selected = selId || null;
    const det = selId ? await api('/monitor/items/' + encodeURIComponent(selId)) : null;
    const boards = [...new Set(chains.chains.map((x) => x.board))];
    const tracks = [...new Set(chains.chains.map((x) => x.track))];
    return `<div class="card mon-filter"><div class="row">
      <div class="search" style="width:240px"><input type="search" id="monQ" placeholder="搜索标题 / 摘要 / 正文" value="${esc(M.q)}" /></div>
      <input type="date" id="monFrom" value="${esc(M.from)}" title="开始日期" /><input type="date" id="monTo" value="${esc(M.to)}" title="结束日期" />
      <select id="monBoard" style="width:110px"><option value="">全部板块</option>${boards.map((b) => `<option ${b === M.board ? 'selected' : ''}>${esc(b)}</option>`).join('')}</select>
      <select id="monTrack" style="width:140px"><option value="">全部赛道</option>${tracks.map((t) => `<option ${t === M.track ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>
      <select id="monChain" style="width:190px"><option value="">全部产业链</option>${chains.chains.map((c) => `<option value="${c.no}" ${String(c.no) === String(M.chain) ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>
      <select id="monCategory" style="width:120px"><option value="">全部类别</option>${['企业动态', '产品发布', '技术突破', '政策监管', '资本并购', '出口管制', '数据制度', '行业动态'].map((c) => `<option ${c === M.category ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>
      <select id="monImpact" style="width:120px"><option value="">全部影响力</option>${[[8, '≥8 高影响'], [6, '≥6'], [4, '≥4']].map(([v, l]) => `<option value="${v}" ${String(v) === String(M.impact) ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <select id="monOrigin" style="width:100px"><option value="">全部来源</option><option value="web" ${M.origin === 'web' ? 'selected' : ''}>平台检索</option><option value="seed" ${M.origin === 'seed' ? 'selected' : ''}>老师种子</option></select>
      <button class="btn sm ghost" data-mon-reset="1">清空</button>
    </div>${M.node ? `<div class="note acc" style="margin-top:10px">只显示命中节点 <b>${esc(M.node)}</b> 的动态 <a data-mon-reset="1">清除</a></div>` : ''}</div>
    <div class="split" style="margin-top:14px"><div class="mon-list">${d.items.map(monCard).join('') || '<div class="empty">没有符合条件的动态</div>'}
      <div class="row" style="margin-top:12px"><span class="sp"></span>${M.cursor ? '<button class="btn sm" data-mon-page="latest">回到最新</button>' : ''}<button class="btn sm" data-mon-page="next" ${d.next_cursor ? '' : 'disabled'}>下一页 →</button></div></div>
      <div class="sticky">${det ? monDetail(det) : '<div class="card empty">选择左侧一条动态查看详情</div>'}</div></div>`;
  }

  function monDetail(d) {
    const chains = d.chains || [], nodes = d.nodes || [], ents = d.enterprises || [];
    return `<div class="card fade mon-detail"><div class="row"><span class="pill">${esc(d.category || '未分类')}</span>${monImp(d.impact)}${d.origin === 'seed' ? '<span class="pill line">老师报告种子</span>' : '<span class="pill acc">平台检索</span>'}<span class="sp"></span><span class="muted xs">${esc(d.class_method || '')}</span></div>
      <h2>${esc(d.title)}</h2>
      <div class="kv"><span>发布时间</span><span class="tn">${esc(d.published_date || '—')}${d.date_estimated ? '（估算）' : ''}</span><span>来源</span><span>${esc(d.source || '—')}${d.url ? ` · <a href="${esc(d.url)}" target="_blank" rel="noopener">原文</a>` : ''}</span>
        <span>产业链</span><span>${chains.map((c) => `<a class="chip" data-mon-chain="${c.no}">${esc(c.name)}</a>`).join('') || '未归类'}</span>
        <span>链节点</span><span>${nodes.slice(0, 5).map((n) => `<span class="chip">${esc(n.name)}</span>`).join('') || '—'}</span>
        <span>企业</span><span>${ents.slice(0, 5).map((e) => `<span class="chip">${esc(e.name)}</span>`).join('') || '—'}</span></div>
      ${d.summary ? `<div class="mon-sum">${esc(d.summary)}</div>` : ''}
      ${d.industry_impact ? `<div class="mon-line"><b>产业影响：</b>${esc(d.industry_impact)}</div>` : ''}
      ${d.zhejiang_impact ? `<div class="mon-line"><b>对浙江：</b>${esc(d.zhejiang_impact)}</div>` : ''}
      ${d.content ? `<div class="quote" style="max-height:220px;overflow:auto;margin-top:12px">${esc(d.content.slice(0, 1200))}${d.content.length > 1200 ? '…' : ''}</div>` : ''}
      <div class="muted xs" style="margin-top:10px">${esc(d.provider || '')} · ${esc(d.content_source || '')} · 知识状态 ${esc(d.knowledge_status || '—')}${d.duplicate_count ? ' · 另有 ' + d.duplicate_count + ' 条转载' : ''}</div>
      <div class="row" style="margin-top:12px"><button class="btn sm" data-mon-ask-item="${esc(d.id)}">问此事件</button><button class="btn sm" data-mon-brief-item="${esc(d.id)}">生成本事件简报</button><button class="btn sm" data-mon-sub-item="${esc(d.id)}">订阅相关动态</button></div>
      ${(d.dropped_json && d.dropped_json !== '[]') ? `<div class="note neg" style="margin-top:10px">校验丢弃：${esc(d.dropped_json)}</div>` : ''}</div>`;
  }

  async function monChains(chains) {
    const M = S.mon;
    const list = chains.chains.filter((c) => (!M.board || c.board === M.board) && (!M.track || c.track === M.track));
    const det = M.chainNo ? await api('/monitor/chains/' + M.chainNo + '?days=' + M.days) : null;
    const boards = [...new Set(chains.chains.map((x) => x.board))];
    const tracks = [...new Set(chains.chains.filter((x) => !M.board || x.board === M.board).map((x) => x.track))];
    const covered = det ? det.nodes.filter((n) => n.items > 0).length : 0;
    return `<div class="card mon-filter"><div class="row"><select id="monBoard" style="width:120px"><option value="">全部板块</option>${boards.map((b) => `<option ${b === M.board ? 'selected' : ''}>${esc(b)}</option>`).join('')}</select>
      <select id="monTrack" style="width:150px"><option value="">全部赛道</option>${tracks.map((t) => `<option ${t === M.track ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>
      <select id="monDays" style="width:120px">${[[7, '近 7 天'], [30, '近 30 天'], [90, '近 90 天']].map(([v, l]) => `<option value="${v}" ${v === M.days ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <span class="sp"></span><span class="muted sm">${list.length} 条链 · 点击查看节点覆盖</span></div></div>
      <div class="split" style="margin-top:14px"><div class="mon-chain-list">${list.map((c) => `<div class="mon-chain ${c.no === M.chainNo ? 'cur' : ''}" data-mon-chain="${c.no}">
        <div class="row"><span class="pill" style="background:var(--sunk);color:${BC[c.board] || 'var(--accent)'}">${esc(c.board)}</span><span class="muted xs">${esc(c.track)}</span><span class="sp"></span><span class="tn">${n0(c.items)}</span><span class="muted xs">条</span></div>
        <div class="nm">${esc(c.name)}</div><div class="m">${esc(c.tier || '')}${c.high_impact ? ` · 高影响 ${c.high_impact}` : ''}</div></div>`).join('') || '<div class="empty">没有符合条件的链</div>'}</div>
      <div class="sticky">${det ? `<div class="card fade"><div class="row"><span class="pill">${esc(det.chain.board)}</span><span class="muted sm">${esc(det.chain.track)} · ${esc(det.chain.tier || '')}</span></div><h2>${esc(det.chain.name)}</h2>
        <div class="row" style="margin-bottom:8px"><button class="btn sm" data-mon-ask-chain="${det.chain.no}">问本链</button><button class="btn sm" data-mon-brief-chain="${det.chain.no}">生成本链简报</button><button class="btn sm" data-mon-sub-chain="${det.chain.no}">订阅本链</button></div>
        <div class="kv"><span>节点覆盖</span><span class="tn">${covered}/${det.nodes.length} 个节点在近 ${det.window_days} 天有动态</span><span>链内动态</span><span class="tn">${det.items.length}</span><span>目标</span><span>${esc(det.chain.target || '—')}</span></div>
        <div class="scroll" style="max-height:420px;margin-top:12px"><table><thead><tr><th>链节点</th><th>类别</th><th class="num">动态</th><th>最新</th></tr></thead>${det.nodes.map((n) => `<tr class="${n.items ? 'has' : 'gap'}" data-mon-node="${esc(n.key)}"><td><b>${esc(n.short || n.name)}</b></td><td class="sm">${esc(n.category || '')}</td><td class="num tn">${n.items || 0}</td><td class="muted xs">${esc(n.latest || '—')}</td></tr>`).join('')}</table></div>
        <div class="sec-h" style="margin-top:14px">链内最新动态</div>${det.items.slice(0, 10).map(monCard).join('') || '<div class="empty">暂无</div>'}</div>` : '<div class="card empty">选择左侧一条产业链</div>'}</div></div>`;
  }

  function monCausalCard(c) {
    const steps = (c.steps || []).map((s) => `<div class="mon-step"><span class="role">${esc(s.role || '步骤')}</span><div>${esc(s.text || '')}<div class="refs">${(s.refs || []).map((r) => /^(R4-|D)/.test(r) ? `<a data-mon-item="${esc(r)}">${esc(r)}</a>` : `<span class="ref">${esc(r)}</span>`).join(' ')}</div></div></div>`).join('');
    return `<div class="card mon-causal"><h3>${esc(c.title || c.id)}<small>${esc(c.window_from || '')} ~ ${esc(c.window_to || '')} · ${esc(c.source || '')}</small></h3><p class="ink2">${esc(c.thesis || '')}</p>${steps}<div class="muted xs" style="margin-top:8px">证据类型 ${esc(c.evidence_kind || '—')} · 状态 ${esc(c.status || '—')} · 知识状态 I（推断）</div></div>`;
  }

  async function monCausal() {
    const d = await api('/monitor/causal?days=90&limit=30');
    return `<div class="row" style="margin-bottom:14px"><span class="muted sm">因果链是“触发—传导—兑现”的假设，引用动态可在下方回查；不当作已证实因果。</span><span class="sp"></span><button class="btn ai sm" data-mon-synth="synth">重新合成</button></div>${d.chains.map(monCausalCard).join('') || '<div class="card empty">还没有因果链。先积累高影响动态，再点“重新合成”。</div>'}`;
  }

  async function monBriefs() {
    const M = S.mon;
    const d = await api('/monitor/briefs?limit=30');
    const bid = M.briefId || (d.briefs[0] && d.briefs[0].id);
    const det = bid ? await api('/monitor/briefs/' + encodeURIComponent(bid)) : null;
    M.briefId = bid;
    return `<div class="row" style="margin-bottom:14px"><span class="muted sm">日报由当日动态生成；老师报告种子以“seed”展示，引用标签未映射。</span><span class="sp"></span><button class="btn ai sm" data-mon-synth="brief">生成日报</button></div>
      <div class="split"><div class="mon-list">${d.briefs.map((b) => `<div class="mon-item ${b.id === bid ? 'cur' : ''}" data-mon-brief="${esc(b.id)}"><div class="m"><span class="pill">${esc(b.kind)}</span><span class="tn">${esc(b.window_from || '')} ~ ${esc(b.window_to || '')}</span>${b.source === 'r4_seed' ? '<span class="pill line">老师种子</span>' : ''}</div><div class="t">${esc(b.title)}</div></div>`).join('') || '<div class="empty">还没有简报</div>'}</div>
      <div class="sticky">${det ? monBriefDetail(det) : '<div class="card empty">选择左侧一篇简报</div>'}</div></div>`;
  }

  const MON_COLORS = ['#2F7A86', '#B0602A', '#5546A6', '#4FA57E', '#C9A257', '#B4432E', '#6A7B8C', '#8A5A9E'];
  const monRefLink = (r) => /^(R4-|D)/.test(r) ? `<a class="ref" data-mon-item="${esc(r)}">${esc(r)}</a>` : `<span class="ref">${esc(r)}</span>`;
  const monFmtNum = (v) => Number.isFinite(Number(v)) ? (Math.round(Number(v) * 100) / 100).toLocaleString('zh-CN') : '—';
  function monPie(c) {
    const vals = (c.values || []).map(Number);
    const total = vals.reduce((a, b) => a + Math.abs(b), 0) || 1;
    const R = 46, C = 2 * Math.PI * R;
    let off = 0;
    const segs = vals.map((v, i) => {
      const f = Math.abs(v) / total, dash = f * C;
      const el = `<circle cx="60" cy="60" r="${R}" fill="none" stroke="${MON_COLORS[i % MON_COLORS.length]}" stroke-width="20" stroke-dasharray="${dash} ${C - dash}" stroke-dashoffset="${-off}" />`;
      off += dash;
      return el;
    }).join('');
    const legend = (c.categories || []).map((cat, i) => {
      const pct = Math.round((Math.abs(vals[i] || 0) / total) * 100);
      return `<div class="mon-legend-row"><i style="background:${MON_COLORS[i % MON_COLORS.length]}"></i><span>${esc(cat)}</span><b>${monFmtNum(vals[i])}${esc(c.unit || '')}</b><em>${pct}%</em></div>`;
    }).join('');
    return `<div class="mon-pie-wrap"><svg viewBox="0 0 120 120" class="mon-pie"><circle cx="60" cy="60" r="${R}" fill="none" stroke="var(--sunk)" stroke-width="20"/><g transform="rotate(-90 60 60)">${segs}</g></svg><div class="mon-chart-legend">${legend}</div></div>`;
  }
  function monChart(c) {
    const vals = (c.values || []).map(Number);
    let body;
    if (c.type === 'pie') body = monPie(c);
    else {
      const max = Math.max(1, ...vals.map((v) => Math.abs(Number(v) || 0)));
      body = (c.categories || []).map((cat, i) => {
        const v = Number(vals[i]) || 0;
        return `<div class="mon-chart-row"><span class="lbl" title="${esc(cat)}">${esc(cat)}</span><div class="mon-chart-track"><i style="width:${Math.max(1.5, Math.min(100, (Math.abs(v) / max) * 100))}%;background:${MON_COLORS[i % MON_COLORS.length]}"></i></div><b class="val">${monFmtNum(v)}${esc(c.unit || '')}</b></div>`;
      }).join('');
    }
    return `<div class="mon-chart-card"><h4>${esc(c.title || '数据对比')}${c.unit ? `<small>单位：${esc(c.unit)}</small>` : ''}</h4>${body}${c.note ? `<div class="muted xs" style="margin-top:8px">${esc(c.note)}</div>` : ''}<div class="mon-chart-refs">${(c.refs || []).map(monRefLink).join(' ')}</div></div>`;
  }

  function monBriefDetail(d) {
    const p = Array.isArray(d.points) ? { sections: d.points } : (d.points || {});
    const refLink = monRefLink;
    const sections = (p.sections || []).map((s) => `<div class="mon-line"><b>${esc(s.heading || '')}：</b>${esc(s.text || '')}${(s.refs || []).length ? `<div class="refs">${s.refs.map(refLink).join(' ')}</div>` : ''}</div>`).join('');
    const events = (p.events || []).map((e) => `<div class="mon-step"><span class="role">${esc(e.date || '')}</span><div>${esc(e.text || '')}<div class="refs">${(e.refs || []).map(refLink).join(' ')}</div></div></div>`).join('');
    const charts = (p.charts || []).map(monChart).join('');
    const seedChart = p.chart_svg ? `<div class="mon-charts"><div class="mon-chart-card mon-seed-chart">${p.chart_svg}<div class="muted xs" style="margin-top:6px">老师报告原图</div></div></div>` : '';
    return `<div class="card fade mon-detail"><div class="row"><span class="pill">${esc(d.kind)}</span>${d.source === 'r4_seed' ? '<span class="pill line">老师报告种子</span>' : ''}<span class="sp"></span><span class="muted xs">${esc(d.window_from || '')} ~ ${esc(d.window_to || '')}</span></div><h2>${esc(d.title)}</h2>
      ${p.tag ? `<div class="muted sm">${esc(p.tag)}</div>` : ''}${p.lead ? `<p class="mon-sum">${esc(p.lead)}</p>` : ''}${charts ? `<div class="mon-charts">${charts}</div>` : ''}${seedChart}${events}${sections}
      ${d.caveat ? `<div class="note" style="margin-top:12px">${esc(d.caveat)}</div>` : ''}<div class="muted xs" style="margin-top:8px">${esc(d.model || '')} · ${esc(d.prompt_version || '')}${d.validation_json ? ` · ${esc(typeof d.validation_json === 'string' ? d.validation_json : JSON.stringify(d.validation_json)).slice(0, 200)}` : ''}</div></div>`;
  }

  async function monAssistant(chains) {
    const M = S.mon;
    const history = await api('/monitor/assistant/runs?limit=8');
    const A = M.ask;
    const cites = (A && A.citations || []).map((c) => c.item_id
      ? `<a class="chip" data-mon-item="${esc(c.item_id)}">${esc(c.ref)} ${esc((c.title || '').slice(0, 26))}</a>`
      : `<span class="chip">${esc(c.ref)}</span>`).join('');
    const assets = (A && A.assets || []).slice(0, 8).map((a) => `<div class="mon-line"><b>${esc(a.kind)}</b> ${esc(a.title)} <span class="muted xs">${esc(a.id)}</span></div>`).join('');
    return `<div class="split"><div class="stack"><div class="card"><h3>问态势<small>自然语言提问，回答只引用平台动态</small></h3>
      <div class="row"><select id="monAskChain" style="width:180px"><option value="">全部产业链</option>${chains.chains.map((c) => `<option value="${c.no}" ${String(c.no) === String((M.askScope || {}).chain || '') ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>
      <select id="monAskBoard" style="width:120px"><option value="">全部板块</option>${[...new Set(chains.chains.map((x) => x.board))].map((b) => `<option ${b === (M.askScope || {}).board ? 'selected' : ''}>${esc(b)}</option>`).join('')}</select>
      <span class="muted xs">例：最近昇腾在先进封装上有什么变化？</span></div>
      <textarea id="monAskQ" rows="3" style="width:100%;margin-top:10px" placeholder="问一个 AI 产业态势问题，例如：最近美国出口管制对国产算力链有什么影响？">${esc(M.askQ || '')}</textarea>
      <div class="row" style="margin-top:10px"><button class="btn ai" data-mon-ask="1">提问</button>${A ? `<span class="muted xs">${esc(A.model || '')} · ${A.tokens || 0} tokens · ¥${A.cost || 0} · ${A.elapsed_ms || 0} ms</span>` : ''}</div></div>
      ${A ? `<div class="card fade"><div class="row"><span class="pill acc">${esc(A.status)}</span><span class="muted xs">${esc(A.id)}</span></div><div class="mon-sum">${esc(A.answer)}</div>
        <div class="sec-h" style="margin-top:14px">引用动态</div><div class="row">${cites || '<span class="muted">无有效引用</span>'}</div>
        ${assets ? `<div class="sec-h" style="margin-top:14px">相关资产</div>${assets}` : ''}
        ${(A.tools || []).length ? `<div class="muted xs" style="margin-top:10px">工具轨迹：${A.tools.map((t) => esc(t.tool) + '（' + esc(t.hits ?? (t.terms || []).join('/')) + '）').join(' → ')}</div>` : ''}
        ${A.caveats ? `<div class="note" style="margin-top:10px">${esc(A.caveats)}</div>` : ''}</div>` : '<div class="card empty">提问后，答案、引用、相关资产和工具轨迹会显示在这里。</div>'}
      </div><div class="stack"><div class="card"><h3>最近提问<small>${history.rows.length}</small></h3>${history.rows.map((r) => `<div class="mon-item" data-mon-run="${esc(r.id)}"><div class="m"><span class="pill">${esc(r.status)}</span><span class="tn">${esc(day(r.created_at))}</span></div><div class="t">${esc(r.question)}</div><div class="s">${esc((r.answer || '').slice(0, 120))}</div></div>`).join('') || '<div class="empty">还没有提问</div>'}</div></div></div>`;
  }

  async function monSubscriptions(chains) {
    const [subs, alerts] = await Promise.all([api('/monitor/subscriptions'), api('/monitor/alerts?limit=50')]);
    return `<div class="split"><div class="stack"><div class="card"><h3>新建订阅<small>链 / 企业 / 主题</small></h3><div class="row">
      <select id="subScope" style="width:110px"><option value="chain">产业链</option><option value="enterprise">企业</option><option value="board">板块</option><option value="keyword">主题词</option></select>
      <input id="subValue" placeholder="链号 / 企业编码 / 板块 / 关键词" style="width:220px" />
      <input id="subKeyword" placeholder="附加关键词（可选）" style="width:160px" />
      <select id="subImpact" style="width:100px"><option value="8">≥8</option><option value="7">≥7</option><option value="6">≥6</option></select>
      <button class="btn sm" data-mon-sub-create="1">订阅</button></div><div class="muted xs" style="margin-top:8px">订阅后，每日采集/检查会生成预警，可在右侧查看。</div></div>
      <div class="card"><h3>我的订阅<small>${subs.rows.length}</small></h3><table><thead><tr><th>范围</th><th>关键词</th><th>门槛</th><th>状态</th><th></th></tr></thead>${subs.rows.map((x) => `<tr><td>${esc(x.scope_type)} ${esc(x.scope_id || '')}</td><td>${esc(x.keyword || '—')}</td><td class="tn">≥${x.min_impact}</td><td>${x.active ? '<span class="pill ok">启用</span>' : '<span class="pill">停用</span>'}</td><td><button class="btn sm" data-mon-sub-del="${esc(x.id)}">删除</button></td></tr>`).join('') || '<tr><td class="empty">还没有订阅</td></tr>'}</table></div>
      <div class="card"><h3>订阅预警<small>${alerts.rows.length}</small></h3><div class="scroll" style="max-height:420px">${alerts.rows.map((a) => `<div class="mon-item" data-mon-item="${esc(a.item_id)}"><div class="m"><span class="tn">${esc(day(a.created_at))}</span>${monImp(a.impact)}${a.read_at ? '<span class="pill">已读</span>' : '<span class="pill warn">未读</span>'}</div><div class="t">${esc(a.title)}</div></div>`).join('') || '<div class="empty">还没有预警</div>'}</div></div>
      </div><div class="stack"><div class="card"><h3>订阅说明</h3><div class="muted sm" style="line-height:1.9">订阅只在平台动态库内筛选；影响力门槛由模型判断。链号可在「产业链跟踪」查看，企业编码可在「企业名录」查看。<br>每日 06:10 采集后自动检查一次，也可以在「采集运行」手动触发。</div></div></div></div>`;
  }

  async function monImpact() {
    const d = await api('/monitor/impact');
    const kinds = Object.entries(d.assets.by_kind || {}).map(([k, v]) => `${esc(k)} ${n0(v)}`).join(' · ') || '—';
    const usage = (d.usage || []).slice(0, 10).map((u) => `<tr><td class="tn">${esc(u.day)}</td><td>${esc(u.purpose)}</td><td>${esc(u.tier)}</td><td class="num tn">${u.calls}</td><td class="num tn">${u.prompt_tokens + u.completion_tokens}</td><td class="num tn">¥${u.cost.toFixed(4)}</td></tr>`).join('');
    return `<div class="grid g4">${kpi('var(--accent)', '情境资产', n0(d.assets.total), kinds)}${kpi('var(--event)', '语义术语', n0(d.semantic.terms), '指标口径 ' + n0(d.semantic.metrics) + ' 条 · 向量 ' + n0(d.assets.embeddings))}
      ${kpi('var(--sim)', 'Ask 运行', n0(d.agent.runs), '引用率 ' + pct(d.agent.citation_rate) + ' · ' + n0(d.agent.tokens) + ' tokens')}${kpi('var(--plan)', '简报 / 图表', n0(d.briefs.platform), '总简报 ' + n0(d.briefs.total) + ' · 带图表 ' + n0(d.briefs.charts))}</div>
      <div class="split-r" style="margin-top:16px"><div class="stack"><div class="card"><h3>能力矩阵<small>这次升级带来的变化</small></h3><table><thead><tr><th>能力</th><th>状态</th><th>说明</th></tr></thead>
        <tr><td>每日采集</td><td><span class="pill ok">已有</span></td><td>300 次/天，链/赛道/宏观/L3/节点/企业轮转</td></tr>
        <tr><td>本体归链</td><td><span class="pill ok">已有</span></td><td>104 链 · ${n0(d.coverage.nodes)} 个链节点 · ${n0(d.coverage.enterprises)} 家企业</td></tr>
        <tr><td>语义层</td><td><span class="pill ok">已建</span></td><td>${n0(d.semantic.terms)} 个术语/别名，指标口径 ${n0(d.semantic.metrics)} 条</td></tr>
        <tr><td>情境资产 + 向量</td><td><span class="pill ok">已建</span></td><td>${n0(d.assets.total)} 个资产，${n0(d.assets.embeddings)} 个向量</td></tr>
        <tr><td>Ask 问答</td><td><span class="pill ok">已建</span></td><td>${n0(d.agent.runs)} 次运行，引用率 ${pct(d.agent.citation_rate)}</td></tr>
        <tr><td>链/事件简报</td><td><span class="pill ok">已建</span></td><td>可在链/动态详情直接生成</td></tr>
        <tr><td>订阅预警</td><td><span class="pill ok">已建</span></td><td>${n0(d.subscriptions.total)} 个订阅 · ${n0(d.subscriptions.alerts)} 条未读预警</td></tr></table></div>
        <div class="card"><h3>模型用量<small>Token 与成本（估算）</small></h3><table><thead><tr><th>日期</th><th>用途</th><th>层级</th><th class="num">调用</th><th class="num">Tokens</th><th class="num">成本</th></tr></thead>${usage || '<tr><td class="empty">暂无</td></tr>'}</table></div></div>
        <div class="stack"><div class="card"><h3>覆盖</h3><div class="kv"><span>产业链</span><span class="tn">${n0(d.coverage.chains)}</span><span>链节点</span><span class="tn">${n0(d.coverage.nodes)}</span><span>企业</span><span class="tn">${n0(d.coverage.enterprises)}</span><span>简报</span><span class="tn">${n0(d.briefs.total)}</span></div></div>
        <div class="card"><h3>操作</h3><div class="row"><button class="btn sm" data-mon-impact-rebuild="1">重建语义/资产/向量</button><button class="btn sm" data-mon-subs-check="1">检查订阅预警</button></div><div class="muted xs" style="margin-top:8px">重建会扫描 ${n0(d.assets.total)} 个资产和全部语义术语，约需数十秒。</div></div>
        <div class="card"><h3>说明</h3><div class="muted sm" style="line-height:1.9">情境资产是可被 Agent 调用的统一读模型；向量使用本地哈希词袋，后续可替换为模型 Embedding。Ask/简报的引用都可回查动态。</div></div></div></div>`;
  }

  const EVO_KINDS = [['', '全部'], ['term', '术语'], ['entity', '实体'], ['relation', '关系'], ['node', '链节点'], ['trend', '技术趋势']];
  const EVO_LABEL = { term: '术语', entity: '实体', relation: '关系', node: '链节点', trend: '技术趋势' };

  function evoGraphSVG(d, showLabels, showNodeLabels, width) {
    const cut = (s, n) => { s = String(s || ''); return s.length > n ? s.slice(0, n) + '…' : s; };
    const rng = (seed) => { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); };
    const R = rng(17);
    const nodes = (d.nodes || []).map((n, i) => Object.assign({}, n, {
      idx: i,
      r: n.type === 'chain_node' ? 8 + Math.min(7, (n.share || 0) / 14) : n.type === 'entity' ? 7 : 13,
    }));
    if (!nodes.length) return '';
    const index = new Map(nodes.map((n, i) => [n.id, i]));
    const edges = (d.edges || []).filter((e) => index.has(e.source) && index.has(e.target));
    const chains = d.chains || [];
    const cols = chains.length <= 4 ? Math.min(2, Math.max(1, chains.length)) : 3;
    const rows = Math.max(1, Math.ceil(chains.length / cols));
    const relPresent = nodes.some((n) => n.group === 'relations');
    const W = Math.max(720, Math.min(1400, width || 1200));
    const usableH = rows * 360;
    const H = Math.max(620, 160 + usableH + (relPresent ? 260 : 80));
    const centers = {};
    chains.forEach((c, i) => {
      const col = i % cols, row = Math.floor(i / cols);
      centers[c.group] = { x: (col + 0.5) * W / cols, y: 160 + (row + 0.5) * 360 };
    });
    const slots = {};
    chains.forEach((c) => {
      const cx = centers[c.group].x, cy = centers[c.group].y;
      slots[c.group] = { x1: cx - W / cols / 2 + 34, x2: cx + W / cols / 2 - 34,
                         y1: cy - 130, y2: cy + 130 };
    });
    // 只有企业关系、没有链节点时（例如新关系提案），把关系对放到画布中部，避免大片空白把节点挤到看不见
    const relCenter = { x: W / 2, y: chains.length ? H - 130 : H / 2 };
    nodes.forEach((n) => {
      const c = n.group === 'relations' ? relCenter : (centers[n.group] || { x: W / 2, y: H / 2 });
      n.x = c.x + (R() - 0.5) * 160;
      n.y = c.y + (R() - 0.5) * 110;
    });
    // 新节点尽量落在它连接到的现有节点附近
    nodes.filter((n) => n.type === 'new_node' || n.type === 'new_entity').forEach((n) => {
      const nb = edges.filter((e) => e.source === n.id || e.target === n.id)
        .map((e) => nodes[index.get(e.source === n.id ? e.target : e.source)])
        .filter((x) => x && x.type === 'chain_node');
      if (nb.length) {
        n.x = nb.reduce((s, x) => s + x.x, 0) / nb.length + (R() - 0.5) * 50;
        n.y = nb.reduce((s, x) => s + x.y, 0) / nb.length - 44 - R() * 30;
      }
    });
    const links = edges.map((e) => ({
      s: index.get(e.source), t: index.get(e.target), e,
      ideal: e.kind === 'chain_seq' ? 64 : e.kind === 'relation' ? 130 : 96,
      strength: e.kind === 'chain_seq' ? 0.035 : 0.055,
    }));
    // 轻量力导向：链簇引力 + 斥力 + 碰撞 + 边弹簧（确定性，不依赖第三方库）
    for (let it = 0; it < 320; it++) {
      const alpha = 1 - it / 320;
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        const c = a.group === 'relations' ? relCenter : (centers[a.group] || { x: W / 2, y: H / 2 });
        const pull = a.type === 'chain_node' ? 0.004 : 0.012;
        a.x += (c.x - a.x) * pull * alpha;
        a.y += (c.y - a.y) * pull * alpha;
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          let dx = b.x - a.x, dy = b.y - a.y;
          const d2 = dx * dx + dy * dy || 0.01, dist = Math.sqrt(d2);
          const rep = 14000 / d2 * alpha;
          dx /= dist; dy /= dist;
          a.x -= dx * rep; a.y -= dy * rep; b.x += dx * rep; b.y += dy * rep;
          const min = a.r + b.r + ((a.type === 'chain_node' && b.type === 'chain_node') ? 40
            : (a.type !== 'chain_node' && b.type !== 'chain_node') ? 88 : 62);
          if (dist < min) {
            const push = (min - dist) / 2 * 0.7;
            a.x -= dx * push; a.y -= dy * push; b.x += dx * push; b.y += dy * push;
          }
        }
      }
      links.forEach((l) => {
        const a = nodes[l.s], b = nodes[l.t];
        let dx = b.x - a.x, dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 0.01;
        const force = (dist - l.ideal) / dist * l.strength * alpha;
        a.x += dx * force; a.y += dy * force;
        b.x -= dx * force; b.y -= dy * force;
      });
      nodes.forEach((n) => {
        const s = slots[n.group];
        if (s) {
          n.x = Math.max(s.x1, Math.min(s.x2, n.x));
          n.y = Math.max(s.y1, Math.min(s.y2, n.y));
        } else {
          n.x = Math.max(40, Math.min(W - 40, n.x));
          n.y = Math.max(50, Math.min(H - 30, n.y));
        }
      });
    }
    const catColor = (c) => /材料|组件|供给/.test(c || '') ? '#DCE9F5' : /设备|集成|软件|技术|设计/.test(c || '') ? '#DDF0EA'
      : /重点产品/.test(c || '') ? '#E7E2F5' : /服务|部署|应用/.test(c || '') ? '#E2F0E2' : '#EEF0F3';
    const edgeColor = (k) => k === 'upstream' ? '#C08A3E' : k === 'downstream' ? '#4E7A9A'
      : k === 'belongs' ? '#8B6BB1' : k === 'relation' ? '#9A7B4F' : '#D8DEE8';
    const edgeSvg = edges.map((e, i) => {
      const a = nodes[index.get(e.source)], b = nodes[index.get(e.target)];
      if (!a || !b) return '';
      const seq = e.kind === 'chain_seq';
      const dx = b.x - a.x, dy = b.y - a.y, dist = Math.hypot(dx, dy) || 1;
      const off = seq ? 0 : (i % 2 ? 1 : -1) * Math.min(42, 10 + dist * 0.08);
      const cx = (a.x + b.x) / 2 - dy / dist * off, cy = (a.y + b.y) / 2 + dx / dist * off;
      const path = seq ? `M${a.x},${a.y} L${b.x},${b.y}` : `M${a.x},${a.y} Q${cx},${cy} ${b.x},${b.y}`;
      const marker = seq ? '' : ` marker-end="url(#evoArrow-${e.kind})"`;
      const label = showLabels && !seq ? `<text class="evo-g-elabel" x="${(a.x + 2 * cx + b.x) / 4}" y="${(a.y + 2 * cy + b.y) / 4 - 4}" text-anchor="middle">${esc(cut(e.relation, 8))}</text>` : '';
      return `<path d="${path}" fill="none" stroke="${edgeColor(e.kind)}" stroke-width="${seq ? 1 : 1.5}"${seq ? '' : ' stroke-dasharray="5 4"'} opacity="${seq ? 0.55 : 0.8}"${marker}><title>${esc(e.relation)}${e.confidence != null ? ' · ' + e.confidence : ''}</title></path>${label}`;
    }).join('');
    const nodeSvg = nodes.map((n) => {
      if (n.type === 'chain_node') {
        const side = n.idx % 2 ? -1 : 1;
        const label = showNodeLabels ? `<text class="evo-g-label" x="${side * (n.r + 4)}" y="3.5" text-anchor="${side > 0 ? 'start' : 'end'}">${esc(cut(n.name, 8))}</text>` : '';
        return `<g class="evo-g-node" transform="translate(${n.x},${n.y})"><circle r="${n.r.toFixed(1)}" fill="${catColor(n.category)}" stroke="#FFFFFF" stroke-width="2"/>` +
          `${label}<title>${esc(n.full || n.name)}</title></g>`;
      }
      if (n.type === 'entity') {
        return `<g class="evo-g-node" transform="translate(${n.x},${n.y})"><circle r="${n.r.toFixed(1)}" fill="#F0EBF8" stroke="#C9BEE0" stroke-width="1.5" stroke-dasharray="3 2"/>` +
          `<text class="evo-g-label" x="${n.r + 4}" y="3.5">${esc(cut(n.name, 10))}</text><title>${esc(n.name)}</title></g>`;
      }
      const accepted = n.status === 'accepted';
      const fill = accepted ? '#DDF0E3' : '#FBF3D8';
      const stroke = accepted ? '#6F9E81' : '#C9A85C';
      const side = n.idx % 2 ? -1 : 1;
      return `<g class="evo-g-node evo-g-new" data-mon-evo-node="${esc(n.id)}" transform="translate(${n.x},${n.y})">` +
        `<circle r="${n.r + 7}" fill="${accepted ? '#6F9E81' : '#C9A85C'}" opacity="0.13"/>` +
        `<circle r="${n.r}" fill="${fill}" stroke="${stroke}" stroke-width="2"${accepted ? '' : ' stroke-dasharray="4 3"'}/>` +
        `<text class="evo-g-label" x="${side * (n.r + 6)}" y="3" text-anchor="${side > 0 ? 'start' : 'end'}" font-weight="700">${esc(cut(n.name, 11))}</text>` +
        `<text class="evo-g-cat" x="${side * (n.r + 6)}" y="16" text-anchor="${side > 0 ? 'start' : 'end'}">${n.kind === 'entity' ? '新实体' : '新链节点'} · ${accepted ? '已入图' : '待审'}</text>` +
        `<title>${esc(n.definition || n.name)}</title></g>`;
    }).join('');
    const clusterBg = chains.map((c) => {
      const s = slots[c.group];
      return `<rect x="${s.x1 - 16}" y="${s.y1 - 42}" width="${s.x2 - s.x1 + 32}" height="${s.y2 - s.y1 + 54}" rx="18" fill="rgba(255,255,255,0.55)" stroke="#E4E8EF" stroke-dasharray="5 4"/>`;
    }).join('') + (relPresent ? `<rect x="100" y="${H - 250}" width="${W - 200}" height="220" rx="18" fill="rgba(255,255,255,0.5)" stroke="#E8E2F0" stroke-dasharray="5 4"/>` : '');
    const clusterText = chains.map((c) => {
      const s = slots[c.group];
      return `<text class="evo-g-title" x="${s.x1}" y="${s.y1 - 24}">${esc(c.name)}</text>` +
        `<text class="evo-g-sub" x="${s.x1}" y="${s.y1 - 8}">${esc(c.board || '')} · ${esc(c.track || '')} · 现有 ${c.node_count} · 新增 ${c.new_count}</text>`;
    }).join('') + (relPresent ? `<text class="evo-g-title" x="120" y="${H - 258}">企业关系</text>` : '');
    const markers = ['upstream', 'downstream', 'belongs', 'relation'].map((k) =>
      `<marker id="evoArrow-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${edgeColor(k)}"/></marker>`).join('');
    return `<svg id="evoGraphSvg" class="evo-g-svg" data-w="${W}" data-h="${H}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"><defs>${markers}</defs><g class="evo-zoom">${clusterBg}${edgeSvg}${nodeSvg}${clusterText}</g></svg>`;
  }

  function bindEvoGraph() {
    const svg = document.getElementById('evoGraphSvg');
    if (!svg) return;
    const g = svg.querySelector('.evo-zoom');
    if (!g) return;
    const wrap = svg.closest('.evo-g-wrap') || svg.parentElement;
    const W = +svg.dataset.w || 1200, H = +svg.dataset.h || 800;
    let k = 1, tx = 0, ty = 0;
    const apply = () => g.setAttribute('transform', `translate(${tx},${ty}) scale(${k})`);
    const fit = () => {
      const cw = wrap.clientWidth || 1000, ch = wrap.clientHeight || 600;
      k = Math.max(0.2, Math.min(1, (cw - 16) / W));
      tx = (cw - W * k) / 2;
      ty = H * k <= ch - 16 ? (ch - H * k) / 2 : 0;
      apply();
    };
    const fitAll = () => {
      const cw = wrap.clientWidth || 1000, ch = wrap.clientHeight || 600;
      k = Math.max(0.15, Math.min(1, (cw - 16) / W, (ch - 16) / H));
      tx = (cw - W * k) / 2;
      ty = (ch - H * k) / 2;
      apply();
    };
    fit();
    svg.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      const rect = svg.getBoundingClientRect();
      const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
      const nk = Math.max(0.15, Math.min(4, k * (ev.deltaY < 0 ? 1.12 : 0.9)));
      tx = mx - (mx - tx) * nk / k;
      ty = my - (my - ty) * nk / k;
      k = nk;
      apply();
    }, { passive: false });
    let drag = null;
    svg.addEventListener('pointerdown', (ev) => {
      if (ev.target.closest('[data-mon-evo-node]')) return;
      drag = { x: ev.clientX, y: ev.clientY, tx, ty };
      svg.setPointerCapture(ev.pointerId);
    });
    svg.addEventListener('pointermove', (ev) => {
      if (!drag) return;
      tx = drag.tx + ev.clientX - drag.x;
      ty = drag.ty + ev.clientY - drag.y;
      apply();
    });
    const end = () => { drag = null; };
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
    wrap.querySelectorAll('[data-evo-zoom]').forEach((btn) => btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const dir = btn.dataset.evoZoom;
      if (dir === 'fit') return fit();
      if (dir === 'all') return fitAll();
      const cw = wrap.clientWidth / 2, ch = wrap.clientHeight / 2;
      const nk = Math.max(0.15, Math.min(4, k * (dir === 'in' ? 1.2 : 0.83)));
      tx = cw - (cw - tx) * nk / k;
      ty = ch - (ch - ty) * nk / k;
      k = nk;
      apply();
    }));
  }

  async function monEvolution(chains) {
    const M = S.mon;
    const tabs = [['proposals', '演化提案'], ['graph', '演化图谱'], ['alignment', '路线图对齐']];
    const bar = `<div class="mon-tabs" style="margin-bottom:12px">${tabs.map(([k, l]) => `<button class="${M.evo === k ? 'on' : ''}" data-mon-evo-tab="${k}">${l}</button>`).join('')}</div>`;
    if (M.evo === 'graph') {
      const d = await api('/monitor/ontology/candidates?status=all&limit=300');
      const all = (d.rows || []).filter((x) => ['entity', 'relation', 'node', 'term'].includes(x.proposal_kind));
      const kind = M.evoFocusKind || '';
      const order = { entity: 0, node: 1, relation: 2, term: 3 };
      const list = kind ? all.filter((x) => x.proposal_kind === kind)
        : all.slice().sort((a, b) => (order[a.proposal_kind] - order[b.proposal_kind]) || ((b.score || 0) - (a.score || 0)));
      const selected = M.evoSel ? all.find((x) => x.id === M.evoSel) : null;
      let focus = null;
      if (selected && selected.proposal_kind !== 'term') {
        focus = await api('/monitor/ontology/focus?pid=' + encodeURIComponent(selected.id));
      }
      const total = (d.summary || {}).total || {};
      const counts = { '': all.length, entity: 0, relation: 0, node: 0, term: 0 };
      all.forEach((x) => { counts[x.proposal_kind] = (counts[x.proposal_kind] || 0) + 1; });
      const filters = [['', '全部'], ['entity', '实体'], ['node', '链节点'], ['relation', '关系'], ['term', '术语']]
        .map(([k, l]) => `<button class="${kind === k ? 'on' : ''}" data-mon-evo-fkind="${k}">${l}<b>${n0(counts[k] || 0)}</b></button>`).join('');
      const disp = (x) => {
        const p = x.payload || {};
        if (x.proposal_kind === 'node') return p.name || String(x.term || '').replace(/^新链节点候选：/, '');
        if (x.proposal_kind === 'entity') return p.name || String(x.term || '').replace(/^新企业：/, '');
        return x.term;
      };
      const listHtml = list.map((x) => {
        const agent = (x.payload || {}).agent || {};
        const def = agent.definition || (x.payload && (x.payload.definition || x.payload.quote)) || (x.proposal_kind === 'term' ? '本体外新词，接受后进入监测语义层。' : '尚未补全定义，可点“Agent 补全”。');
        const st = x.status === 'accepted' ? '<span class="pill ok">已入图</span>' : x.status === 'rejected' ? '<span class="pill neg">已驳回</span>' : '<span class="pill warn">待审</span>';
        return `<div class="evo-pick ${x.id === M.evoSel ? 'on' : ''}" data-mon-evo-pick="${esc(x.id)}"><div class="row"><span class="evo-kind ${x.proposal_kind}">${EVO_LABEL[x.proposal_kind] || x.proposal_kind}</span>${st}<span class="sp"></span><span class="muted xs">${x.evidence_count} 证据</span></div><b>${esc(disp(x))}</b><div class="muted xs evo-pick-def">${esc(def).slice(0, 110)}</div></div>`;
      }).join('') || '<div class="empty">没有该类型候选</div>';
      const hero = `<div class="evo-hero"><div><h3>先看文字，再看它加到本体哪里</h3><p class="muted sm">左侧是 Agent 发现并补全的新增本体项；选中一项后，右侧只渲染这一项所在链的局部本体、上下游节点和关系，不再一次加载全部新增项。</p></div><button class="btn sm" data-mon-onto-agent="1">Agent 补全</button></div>`;
      let graph = '';
      const focusW = Math.max(720, Math.min(1200, (($('#main') || {}).clientWidth || 1100) - 400));
      if (!selected) {
        graph = `<div class="card evo-g-empty"><h3>选择一个新增本体项</h3><p class="muted sm">从左侧列表选择实体、链节点或关系；右侧会显示它加到本体中的位置、上下游节点和关系边。术语候选只在文字面板展示，不产生图边。</p><div class="grid g4" style="margin-top:14px">${kpi('var(--warn)', '待审', n0(total.candidate || 0), '五类合计')}${kpi('var(--accent)', '已接受', n0(total.accepted || 0), '进入语义层/演化图')}${kpi('var(--neg)', '已驳回', n0(total.rejected || 0), '保留人工结论')}${kpi('var(--plan)', '本次列表', n0(all.length), '实体/链节点/关系/术语')}</div></div>`;
      } else if (selected.proposal_kind === 'term') {
        graph = `<div class="card"><h3>${esc(selected.term)}<small>术语候选</small></h3><p class="ink2">该候选是本体外新词，接受后只进入监测语义层；术语本身没有上下游图边。</p>${(selected.examples || []).length ? `<div class="muted xs">语料示例：${selected.examples.map((x) => esc(x)).join(' / ')}</div>` : ''}<div class="row" style="margin-top:8px">${selected.status === 'candidate' ? `<button class="btn sm" data-mon-onto-decide="${esc(selected.id)}|accepted">接受</button><button class="btn sm ghost" data-mon-onto-decide="${esc(selected.id)}|rejected">驳回</button>` : `<span class="muted xs">${selected.status === 'accepted' ? '已接受' : '已驳回'}</span>`}</div></div>`;
      } else if (focus && (focus.nodes || []).length) {
        const agent = (selected.payload || {}).agent || {};
        const up = (agent.upstream || []).map((x) => `<span class="pill">${esc(x.name || x.key)}</span>`).join('');
        const down = (agent.downstream || []).map((x) => `<span class="pill">${esc(x.name || x.key)}</span>`).join('');
        const quote = (selected.payload || {}).quote;
        graph = `<div class="card"><h3>${esc(disp(selected))} 在本体中的位置<small>${focus.summary.chain_nodes || 0} 个现有链节点 · ${focus.summary.edges} 条边</small><span class="r"><label class="kg-ck"><input type="checkbox" data-evo-labels="1" ${M.evoSvgLabels ? 'checked' : ''}> 关系标签</label><button class="btn sm" data-evo-zoom="out">−</button><button class="btn sm" data-evo-zoom="in">＋</button><button class="btn sm" data-evo-zoom="fit">宽度</button><button class="btn sm" data-evo-zoom="all">全图</button></span></h3>
          <div class="evo-g-legend"><span><i class="lg-existing"></i>现有链节点</span><span><i class="lg-new"></i>选中新增项</span><span><i class="lg-edge up"></i>上游/下游</span><span><i class="lg-edge rel"></i>企业关系</span></div>
          <div class="evo-g-wrap">${evoGraphSVG(focus, M.evoSvgLabels, true, focusW)}</div><div class="muted xs" style="margin-top:8px">滚轮缩放、拖拽平移；浅色节点是选中的新增项，周围是它挂接的现有链节点。</div></div>
          <div class="card evo-g-detail"><h3>${esc(disp(selected))}<small>${EVO_LABEL[selected.proposal_kind]} · ${selected.status === 'accepted' ? '已入图' : '待审'}${agent.confidence != null ? ' · 置信度 ' + agent.confidence : ''}</small></h3>
          <p class="ink2">${esc(agent.definition || '暂无定义；可点“Agent 补全”。')}</p>
          ${(up || down) ? `<div class="evo-terms"><span class="muted xs">上游</span>${up || '<span class="muted xs">—</span>'}<span class="muted xs">下游</span>${down || '<span class="muted xs">—</span>'}</div>` : ''}
          ${quote ? `<div class="muted sm" style="margin-top:6px">“${esc(quote)}”</div>` : ''}
          ${(selected.examples || []).length ? `<div class="muted xs" style="margin-top:6px">证据：${selected.examples.map((x) => esc(x)).join(' / ')}</div>` : ''}
          ${selected.status === 'candidate' ? `<div class="row" style="margin-top:8px"><button class="btn sm" data-mon-onto-decide="${esc(selected.id)}|accepted">接受入图</button><button class="btn sm ghost" data-mon-onto-decide="${esc(selected.id)}|rejected">驳回</button></div>` : ''}</div>`;
      } else {
        graph = '<div class="card empty">没有取到该候选的图数据。</div>';
      }
      return bar + hero + `<div class="evo-focus"><div class="card evo-pick-list"><h3>新增本体项<small>${list.length}</small></h3><div class="evo-filters">${filters}</div><div class="evo-pick-scroll">${listHtml}</div></div><div class="stack">${graph}</div></div>`;
    }
    if (M.evo === 'alignment') {
      const d = await api('/monitor/alignment?limit=500');
      const sum = d.summary || {};
      const counts = {}; (sum.rows || []).forEach((x) => { counts[x.status] = x.n; });
      const total = sum.total || (d.rows || []).length;
      const pct = (n) => Math.round((n / Math.max(1, total)) * 1000) / 10;
      const dist = `<div class="evo-dist"><i class="active" style="width:${pct(counts.active || 0)}%"></i><i class="quiet" style="width:${pct(counts.quiet || 0)}%"></i><i class="none" style="width:${pct(counts.no_news || 0)}%"></i></div>
        <div class="row muted xs" style="gap:14px;margin-top:6px"><span><i class="dot active"></i>活跃 ${n0(counts.active || 0)}</span><span><i class="dot quiet"></i>安静 ${n0(counts.quiet || 0)}</span><span><i class="dot none"></i>零资讯 ${n0(counts.no_news || 0)}</span></div>`;
      const chains = (sum.by_chain || []).map((x) => `<div class="evo-brow"><span>${esc(x.chain || '')}</span><div class="bar"><i style="width:${Math.min(100, ((x.active || 0) / Math.max(1, x.total || 1)) * 100)}%"></i></div><b class="tn">${x.active || 0}/${x.total || 0}</b></div>`).join('');
      const rows = (d.rows || []).map((x) => `<tr><td><b>${esc(x.name)}</b><div class="muted xs">${esc(x.project_id)}</div></td><td class="sm">${esc(x.chain || '')} · ${esc(x.city || '')}</td><td class="num tn">${x.items}</td><td class="num tn">${x.high_impact}</td><td>${x.status === 'active' ? '<span class="pill ok">活跃</span>' : x.status === 'quiet' ? '<span class="pill warn">安静</span>' : '<span class="pill neg">零资讯</span>'}</td><td class="muted xs">${esc(x.last_seen || '—')}</td></tr>`).join('');
      return bar + `<div class="evo-hero"><div><h3>路线图 × 资讯</h3><p class="muted sm">把 1,006 个项目与近 90 天动态对齐：哪些项目正在被产业验证，哪些完全没有声音。零资讯不是“失败”，而是补盲线索。</p></div><button class="btn sm" data-mon-align-rebuild="1">重建对齐</button></div>
        <div class="grid g4" style="margin:14px 0">${kpi('var(--plan)', '活跃项目', n0(counts.active || 0), '≥3 条动态或 ≥1 条高影响')}${kpi('var(--warn)', '安静项目', n0(counts.quiet || 0), '有动态但不多')}
        ${kpi('var(--neg)', '零资讯项目', n0(counts.no_news || 0), '路线图中有、资讯中没有')}${kpi('var(--accent)', '项目总数', n0(total), '按资讯数排序')}</div>
        <div class="card"><h3>状态分布<small>1,006 个项目</small></h3>${dist}</div>
        <div class="split" style="margin-top:14px"><div class="card"><h3>链上活跃度<small>前 20 条链 · 活跃/项目数</small></h3>${chains || '<div class="empty">暂无</div>'}</div>
        <div class="card"><h3>项目明细<small>前 500 项，按动态数排序</small></h3><div class="scroll" style="max-height:520px"><table><thead><tr><th>项目</th><th>链 / 城市</th><th class="num">动态</th><th class="num">高影响</th><th>状态</th><th>最近</th></tr></thead>${rows || '<tr><td class="empty">还没有对齐数据</td></tr>'}</table></div></div></div>`;
    }
    const status = M.evoStatus || 'candidate';
    const kind = M.evoKind || '';
    const d = await api('/monitor/ontology/candidates?limit=300&status=' + encodeURIComponent(status) + (kind ? '&kind=' + encodeURIComponent(kind) : ''));
    const sum = d.summary || { kinds: {}, total: {} };
    const kinds = sum.kinds || {};
    const statusLabel = { candidate: '待审', accepted: '已接受', rejected: '已驳回' };
    const typeBar = `<div class="evo-filters">${EVO_KINDS.map(([k, l]) => {
      const c = k ? ((kinds[k] || {})[status] || 0) : ((sum.total || {})[status] || 0);
      return `<button class="${kind === k ? 'on' : ''}" data-mon-evo-kind="${k}">${l}<b>${n0(c)}</b></button>`;
    }).join('')}</div>`;
    const statusBar = `<div class="row" style="margin:10px 0 14px"><span class="muted sm">每天从监测语料重新发现；人工接受/驳回后不会被重建覆盖。</span><span class="sp"></span>
      ${[['candidate', '待审'], ['accepted', '已接受'], ['rejected', '已驳回']].map(([k, l]) => `<button class="btn sm ${status === k ? '' : 'ghost'}" data-mon-evo-status="${k}">${l} ${n0((sum.total || {})[k] || 0)}</button>`).join('')}
      <button class="btn sm" data-mon-onto-build="1">发现新候选</button><button class="btn sm ai" data-mon-onto-agent="1">Agent 补全</button></div>`;
    const cards = (d.rows || []).map(evoCard).join('') || `<div class="card empty">没有${statusLabel[status] || ''}候选。点击“发现新候选”重建。</div>`;
    return bar + `<div class="evo-hero"><div><h3>本体不是建一次，而是每天长一点</h3><p class="muted sm">从 9,600+ 条动态里发现：新术语、新企业、新供应/合作关系、新链环节、技术路线迁移。接受后进入监测语义层，不改平台核心本体。</p></div><span class="pill acc">Schema v4 · 五类提案</span></div>
      <div class="evo-pipe">${[['监测语料', '每天全网动态'], ['候选发现', '规则 + 频次 + 共现'], ['证据核验', '来源 / 引句 / 多来源'], ['人工审核', '接受 / 驳回'], ['语义层', '服务检索与 Ask']].map(([t, s], i) => `<div class="evo-step"><b>${t}</b><span>${s}</span></div>${i < 4 ? '<i class="evo-arrow">→</i>' : ''}`).join('')}</div>
      <div class="grid g4">${kpi('var(--event)', '待审提案', n0((sum.total || {}).candidate || 0), '五类合计')}${kpi('var(--accent)', '已接受', n0((sum.total || {}).accepted || 0), '已进入语义层/记录')}
      ${kpi('var(--neg)', '已驳回', n0((sum.total || {}).rejected || 0), '保留人工结论')}${kpi('var(--plan)', '覆盖类型', '5', '术语/实体/关系/节点/趋势')}</div>
      <div class="card" style="margin-top:14px">${typeBar}${statusBar}${cards}</div>`;
  }

  function evoCard(x) {
    const k = x.proposal_kind || x.kind || 'term';
    const p = x.payload || {};
    const a = p.agent || null;
    const chips = (label, arr) => (arr || []).length ? `<div class="evo-terms"><span class="muted xs">${label}</span>${arr.map((t) => `<span class="pill">${esc(t.short || t.text || t.name || t.key || t)}</span>`).join('')}</div>` : '';
    let detail = '';
    if (k === 'trend') {
      const group = (label, arr, cls) => `<div class="evo-terms"><span class="muted xs">${label}</span>${(arr || []).map((t) => `<span class="pill ${cls}">${esc(t)}</span>`).join('') || '<span class="muted xs">—</span>'}</div>`;
      detail = group('主力', p.main, 'acc') + group('新兴', p.emerging, 'warn') + group('退潮', p.watch, '');
    } else if (k === 'relation') {
      detail = `<div class="evo-rel"><b>${esc(a ? a.from_name : p.from_name || '')}</b><span class="evo-arrow">→</span><b>${esc(a ? a.to_name : p.to_name || '')}</b><span class="pill">${esc(a ? a.relation : p.relation || '')}</span>${a ? `<span class="pill acc">Agent 置信度 ${a.confidence}</span>` : ''}</div>${p.quote ? `<div class="muted sm" style="margin-top:4px">“${esc(p.quote)}”</div>` : ''}`;
    } else if (k === 'entity') {
      detail = a
        ? `<div class="muted sm">${esc(a.definition || '')}</div><div class="evo-terms"><span class="muted xs">${esc(a.entity_type || '实体')}</span>${(a.main_products || []).map((t) => `<span class="pill">${esc(t)}</span>`).join('')}</div><div class="muted sm">建议挂接：${esc(a.suggested_node_name || '待人工判断')}</div>`
        : `<div class="muted sm">建议挂接：${esc(p.suggested_node_name || '待人工判断')}</div>`;
    } else if (k === 'node') {
      detail = a
        ? `<div class="muted sm">${esc(a.definition || '')}</div><div class="evo-terms"><span class="muted xs">类别</span><span class="pill">${esc(a.category || '待定')}</span>${(a.aliases || []).map((t) => `<span class="pill">${esc(t)}</span>`).join('')}</div>${chips('上游', a.upstream)}${chips('下游', a.downstream)}`
        : `<div class="muted sm">${esc(p.definition || '从语料发现的候选环节；点击“Agent 补全”生成定义和上下游。')}</div>`;
    } else {
      detail = '<div class="muted sm">本体外新词；接受后进入监测语义层。</div>';
    }
    const examples = (x.examples || []).slice(0, 3).map((e) => `<div class="xs muted">· ${esc(e)}</div>`).join('');
    return `<div class="evo-card"><div class="row"><span class="evo-kind ${k}">${EVO_LABEL[k] || k}</span><b>${esc(x.term)}</b>${a ? '<span class="pill acc">Agent 已补全</span>' : ''}<span class="sp"></span><span class="pill">分 ${x.score}</span><span class="muted xs">${x.evidence_count} 条证据</span></div>
      ${detail}${examples ? `<div style="margin-top:4px">${examples}</div>` : ''}
      ${x.status === 'candidate' ? `<div class="row" style="margin-top:8px"><button class="btn sm" data-mon-onto-decide="${esc(x.id)}|accepted">接受入图</button><button class="btn sm ghost" data-mon-onto-decide="${esc(x.id)}|rejected">驳回</button></div>` : `<div class="muted xs" style="margin-top:6px">${x.status === 'accepted' ? '已入图' : '已驳回'}${x.note ? ' · ' + esc(x.note) : ''}</div>`}</div>`;
  }

  async function monCognition(chains) {
    const M = S.mon;
    const tabs = [['coverage', '覆盖盲区'], ['evidence', '证据争议'], ['hypotheses', '假设账本']];
    const bar = `<div class="mon-tabs" style="margin-bottom:12px">${tabs.map(([k, l]) => `<button class="${M.cog === k ? 'on' : ''}" data-mon-cog="${k}">${l}</button>`).join('')}</div>`;
    let body = '';
    if (M.cog === 'coverage') {
      const d = await api('/monitor/coverage?limit=200');
      const st = (s) => ({ covered: '<span class="pill ok">已覆盖</span>', thin: '<span class="pill warn">弱覆盖</span>', queried_empty: '<span class="pill">已查无动态</span>', unmonitored: '<span class="pill neg">未监测</span>' }[s] || `<span class="pill">${esc(s)}</span>`);
      const rows = (d.rows || []).map((x) => `<tr><td>${st(x.status)}</td><td>${esc(x.target_type)}</td><td><b>${esc(x.name)}</b><div class="muted xs">${esc(x.parent || '')}</div></td><td class="num tn">${x.items || 0}</td><td class="num tn">${x.independent_sources || 0}</td><td class="num tn">${x.score}</td><td class="muted xs">${esc(x.last_seen || '—')}</td></tr>`).join('');
      const srows = (d.summary || {}).rows || [];
      const counts = {}; srows.forEach((x) => { counts[x.target_type] = counts[x.target_type] || {}; counts[x.target_type][x.status] = x.n; });
      body = `<div class="grid g4">${kpi('var(--neg)', '未监测', n0(srows.filter((x) => x.status === 'unmonitored').reduce((a, x) => a + x.n, 0)), '查询计划从未覆盖')}${kpi('var(--warn)', '弱覆盖', n0(srows.filter((x) => x.status === 'thin').reduce((a, x) => a + x.n, 0)), '单一来源/过期')}
        ${kpi('var(--accent)', '已查无动态', n0(srows.filter((x) => x.status === 'queried_empty').reduce((a, x) => a + x.n, 0)), '查过但没有新动态')}${kpi('var(--plan)', '已覆盖', n0(srows.filter((x) => x.status === 'covered').reduce((a, x) => a + x.n, 0)), '多来源且有近期动态')}</div>
        <div class="card" style="margin-top:14px"><h3>覆盖盲区清单<small>按状态和得分排序</small><span class="r"><button class="btn sm" data-mon-cov-rebuild="1">重建覆盖</button></span></h3><div class="scroll" style="max-height:560px"><table><thead><tr><th>状态</th><th>类型</th><th>对象</th><th class="num">动态</th><th class="num">独立来源</th><th class="num">得分</th><th>最近动态</th></tr></thead>${rows || '<tr><td class="empty">还没有覆盖数据</td></tr>'}</table></div></div>`;
    } else if (M.cog === 'evidence') {
      const [c, cl] = await Promise.all([api('/monitor/evidence/conflicts?limit=50'), api('/monitor/evidence/clusters?limit=30')]);
      const sev = (s) => s === 'high' ? '<span class="pill neg">高</span>' : '<span class="pill warn">中</span>';
      const cards = (c.rows || []).map((x) => {
        const claims = x.claims || [];
        const claimRows = claims.map((cl) => {
          const it = cl.item || {};
          const src = [it.source_domain || it.source, it.published_date].filter(Boolean).join(' · ');
          return `<div class="conf-claim">
            <div class="row"><b class="conf-value">${esc(cl.value_text)}</b><span class="pill">${esc(cl.metric || x.metric)} · ${esc(cl.period || x.period)}</span><span class="sp"></span><span class="muted xs">${esc(src)}</span></div>
            <div class="conf-title"><a data-mon-item="${esc(cl.item_id)}">${esc(it.title || cl.item_id)}</a></div>
            ${cl.quote ? `<div class="conf-quote">“${esc(cl.quote)}”</div>` : ''}
            <div class="row muted xs" style="margin-top:3px">${it.cluster_id ? `<span class="mono">${esc(it.cluster_id)}</span>` : ''}${it.impact != null ? `<span>影响力 ${it.impact}</span>` : ''}${it.cluster_summary ? `<span>同源簇：${esc(it.cluster_summary).slice(0, 50)}</span>` : ''}</div>
          </div>`;
        }).join('');
        return `<div class="card conf-card"><h3>${esc(x.subject)} · ${esc(x.metric)}<small>${esc(x.period || '')} · ${sev(x.severity)} · ${x.status === 'open' ? '待核实' : esc(x.status)}</small></h3>
          <div class="muted sm">同一主体 / 指标 / 单位 / 期间出现不同数值，共 ${x.item_count || claims.length} 条资讯；点标题可打开原文详情。</div>
          <div class="conf-list">${claimRows || '<div class="empty">暂无明细</div>'}</div></div>`;
      }).join('');
      const clusterRows = (cl.rows || []).map((x) => `<tr><td><b>${esc(x.summary)}</b><div class="muted xs">${esc(x.id)}</div></td><td class="num tn">${x.item_count}</td><td class="num tn">${x.independent_sources}</td><td>${(x.members || []).slice(0, 3).map((m) => `<div class="xs"><a data-mon-item="${esc(m.id)}">${esc(m.title || m.id)}</a><span class="muted"> · ${esc(m.source_domain || m.source || '')}</span></div>`).join('') || '<span class="muted xs">—</span>'}</td><td class="muted xs">${esc(x.last_seen || '')}</td></tr>`).join('');
      body = `<div class="row" style="margin-bottom:12px"><span class="muted sm">数字冲突来自同一主体/指标/单位/期间的不同说法；不是事实裁定，是待核实线索。</span><span class="sp"></span><button class="btn sm" data-mon-ev-rebuild="1">重建证据簇</button></div>
        <div class="split"><div class="stack"><div class="card"><h3>数字争议<small>${c.rows ? c.rows.length : 0}</small></h3>${cards || '<div class="empty">没有检测到明显数字冲突</div>'}</div></div>
        <div class="stack"><div class="card"><h3>转载/同源簇<small>${cl.rows ? cl.rows.length : 0}</small></h3><table><thead><tr><th>内容簇</th><th class="num">条数</th><th class="num">独立来源</th><th>代表资讯</th><th>最近</th></tr></thead>${clusterRows || '<tr><td class="empty">暂无</td></tr>'}</table></div></div></div>`;
    } else if (M.cog === 'hypotheses') {
      const d = await api('/monitor/hypotheses?limit=50');
      const cards = (d.rows || []).map((h) => `<div class="card mon-causal"><h3>${esc(h.title)}<small>${esc(h.status)} · 置信度 ${h.confidence}</small></h3><p class="ink2">${esc(h.thesis)}</p>
        <div class="muted xs">预测：${(h.predictions || []).map((p) => esc(p.signal) + '（' + p.within_days + '天）').join('；') || '—'}</div>
        ${(h.counter_evidence || []).length ? `<div class="muted xs">反证观察：${h.counter_evidence.map(esc).join('；')}</div>` : ''}
        <div class="row" style="margin-top:8px"><button class="btn sm" data-mon-hyp-check="${esc(h.id)}">检查此假设</button></div></div>`).join('');
      body = `<div class="row" style="margin-bottom:12px"><span class="muted sm">假设来自因果链，带预测与反证；每日检查，置信度会变化，不是一次性结论。</span><span class="sp"></span><button class="btn sm" data-mon-hyp-build="1">从因果链生成假设</button><button class="btn sm" data-mon-hyp-check="1">检查全部</button></div>${cards || '<div class="card empty">还没有假设。先合成因果链，再生成假设。</div>'}`;
    }
    return bar + body;
  }

  async function monRuns(chains) {
    const M = S.mon;
    const [runs, targets, cw] = await Promise.all([api('/monitor/runs?limit=30'), api('/monitor/targets'), api('/monitor/crosswalk?limit=200')]);
    return `<div class="grid g2"><div class="stack"><div class="card"><h3>手动采集<small>每日自动运行；这里可立即触发一次</small></h3><div class="row">
        <label class="f">模式<select id="monMode" style="width:110px"><option value="daily">日更</option><option value="backfill">回补</option></select></label>
        <label class="f">预算<select id="monBudget" style="width:110px"><option value="">默认</option><option value="50">50 次</option><option value="300">300 次</option><option value="900">900 次（回补）</option></select></label>
        <button class="btn" data-mon-run="form">开始采集</button><span class="muted xs">搜索/抓取按成功调用计费</span></div><div class="muted xs" style="margin-top:8px">${targets.kinds.map((k) => `${esc(k.kind)} ${n0(k.queried)}/${n0(k.n)}`).join(' · ')}</div></div>
      <div class="card"><h3>Agent 接入<small>OAG API + MCP，只读</small></h3><div class="sm ink2" style="line-height:1.9">
        <div>OAG：<span class="mono">GET /api/oag/v1/items?q=&amp;chain=&amp;from=</span></div><div>鉴权：<span class="mono">Authorization: Bearer mo_...</span></div><div>MCP：<span class="mono">python -m wlp monitor mcp --transport stdio</span></div>
        <div class="row" style="margin-top:8px"><button class="btn sm" data-mon-key="1">创建研究员 Key</button><a class="btn sm ghost" href="api/oag/v1/openapi.json" target="_blank">OpenAPI</a></div>
        ${M.newKey ? `<div class="note acc" style="margin-top:10px">新 Key（只显示一次）：<span class="mono">${esc(M.newKey)}</span></div>` : ''}</div></div>
      <div class="card"><h3>运行历史<small>${runs.runs.length}</small></h3><div class="scroll" style="max-height:340px"><table><thead><tr><th>开始</th><th>类型</th><th>状态</th><th class="num">搜索</th><th class="num">新增</th><th class="num">分类</th></tr></thead>${runs.runs.map((r) => `<tr><td class="xs mono">${esc(r.started_at || '')}</td><td class="sm">${esc(r.kind)}<div class="muted xs">${esc(r.trigger || '')}</div></td><td>${esc(r.status)}</td><td class="num tn">${r.stats.searches || 0}</td><td class="num tn">${r.stats.new || 0}</td><td class="num tn">${r.stats.classified || 0}</td></tr>`).join('') || '<tr><td class="empty">还没有运行</td></tr>'}</table></div></div></div>
      <div class="stack"><div class="card"><h3>老师 100 链 ↔ 平台 104 链口径对照<small>candidate 需人工确认；只写监测对照，不改平台 identity</small></h3><div class="scroll" style="max-height:420px"><table><thead><tr><th>来源</th><th>老师链名</th><th>平台链号</th><th class="num">分</th><th>状态</th><th></th></tr></thead>${cw.rows.map((x) => `<tr><td class="xs">${esc(x.source)}</td><td class="sm">${esc(x.source_id)}<div class="muted xs">${esc(x.note || '')}</div></td><td class="mono">${esc(x.target_id)}</td><td class="num tn">${x.score}</td><td><span class="pill ${x.status === 'confirmed' ? 'ok' : 'warn'}">${esc(x.status)}</span></td><td>${x.status !== 'confirmed' ? `<button class="btn sm" data-mon-cw="${esc(x.source)}|${esc(x.source_id)}|${esc(x.target_id)}">确认</button>` : ''}</td></tr>`).join('') || '<tr><td class="empty">还没有对照</td></tr>'}</table></div></div></div></div>`;
  }

  /* =================================================================== 框架 */
  // 推演工作台（web/run.js）：影响推演 / 多主体推演 / 项目策划合并为一条流程；旧页面保留为深链（impact / swarm）
  const RCTX = { api, head, kpi, toast, render: () => render() };
  const vRun = () => window.WLPRun.view(RCTX);
  const VIEWS = { hub: vHub, agents: vAgents, events: vEvents, object: vObject, analyze: vAnalyze, run: vRun, impact: vImpact, swarm: vSwarm, planning: vPlanning, space: vSpace, ontology: vOntology, govern: vGovern, world: vWorld, monitor: vMonitor };
  let renderSeq = 0;
  async function render() {
    const my = ++renderSeq;
    document.querySelectorAll('#nav a').forEach((a) => a.classList.toggle('on', a.dataset.v === S.view));
    let html;
    try { html = await VIEWS[S.view](); } catch (e) { html = `<div class="note neg">页面出错：${esc(e.message)}</div>`; console.error(e); }
    if (my !== renderSeq) return;
    $('#main').innerHTML = `<div class="fade">${html}</div>`;
    document.body.classList.toggle('mf-on', S.view === 'run');
    if (S.view === 'run' && window.WLPRun) { try { WLPRun.after(); } catch (e) { console.error(e); } }
    if (typeof bindEvoGraph === 'function') bindEvoGraph();
    const m = $('#wMag'); if (m) m.addEventListener('input', () => { $('#wMagV').textContent = m.value; });
    const gh = $('#swGraph');
    if (gh && S.swData && S.swData.graph && window.WLPGraph) {
      try { const tl = gh.dataset.timeline === '1'; window.__kg = WLPGraph.mount(gh, tl ? S.swData : Object.assign({}, S.swData, { run: null, baseline: null, summary: null }), { timeline: gh.dataset.timeline === '1' && !!S.swData.run, height: gh.dataset.timeline === '1' ? 580 : 500 }); }
      catch (e) { gh.innerHTML = `<div class="note neg">图谱渲染失败：${esc(e.message)}</div>`; console.error(e); }
    }
    sideFoot();
    window.__rendered = (window.__rendered || 0) + 1;
  }
  async function sideFoot() {
    try {
      const st = await cache('evStats', () => api('/events/stats')), outs = await cache('outs', () => api('/outcomes'));
      $('#cntEv').textContent = st.ontology; $('#cntOut').textContent = outs.length;
      try { const rs = await api('/runs'); $('#cntRun').textContent = rs.length || ''; } catch (e) { /* 非关键 */ }
      const w = await cache('world', () => api('/world'));
      $('#sideFoot').innerHTML = `时点 <b>${day(st.as_of)}</b><br>本体事件 <b>${st.ontology}</b> · 原库 <b>${st.sources.reduce((a, s) => a + s.total, 0)}</b><br>世界 <b>${esc(w.version.slice(0, 8))}</b> · 对照 <b>${esc(w.crosswalk.slice(0, 8))}</b>`;
    } catch (e) { /* 侧栏信息非关键 */ }
  }
  function go(v) { if (v !== 'run' && window.WLPRun && WLPRun.state.playing) { WLPRun.state.playing = false; clearTimeout(WLPRun.state.timer); } S.view = v; S.replay = null; history.replaceState(null, '', '#' + v); window.scrollTo(0, 0); return render(); }
  const readWhat = () => {
    const sel = $('#wConcept');
    return { concept: sel.value, concept_name: sel.options[sel.selectedIndex].text, subtype: $('#wSub').value, magnitude: +$('#wMag').value, duration: +$('#wDur').value, subject: S.what ? S.what.subject : null };
  };
  async function openChain(no, shock) { S.pl = { no: +no, sel: null, custom: [], shock: shock || null }; return go('planning'); }

  document.addEventListener('change', (ev) => {
    const t = ev.target;
    if (S.view === 'run' && window.WLPRun && WLPRun.input(ev, RCTX)) return;
    if (t.id === 'evType') { S.ev.type = t.value; S.ev.sel = null; return render(); }
    if (t.id === 'evoChain') { S.mon.evoSelChain = t.value ? +t.value : null; S.mon.evoSel = null; return render(); }
    if (t.dataset.evoLabels) { S.mon.evoSvgLabels = t.checked; return render(); }
    if (t.dataset.evoNodeLabels) { S.mon.evoSvgNodeLabels = t.checked; return render(); }
    if (t.dataset.plToggle) { const P = S.pl; P.sel.has(t.dataset.plToggle) ? P.sel.delete(t.dataset.plToggle) : P.sel.add(t.dataset.plToggle); return render(); }
    if (t.dataset.plRmcustom != null) { S.pl.custom.splice(+t.dataset.plRmcustom, 1); return render(); }
    const MON = { monBoard: 'board', monTrack: 'track', monChain: 'chain', monCategory: 'category', monImpact: 'impact', monOrigin: 'origin', monDays: 'days', monFrom: 'from', monTo: 'to' };
    if (MON[t.id]) {
      S.mon[MON[t.id]] = t.value;
      if (t.id !== 'monDays') S.mon.cursor = null;
      if (t.id === 'monBoard') S.mon.track = '';
      if (t.id === 'monChain') S.mon.chainNo = t.value ? +t.value : null;
      return render();
    }
  });
  let qTimer, monTimer;
  document.addEventListener('input', (ev) => {
    const t = ev.target;
    if (S.view === 'run' && window.WLPRun && WLPRun.input(ev, RCTX)) return;
    if (t.id === 'evQ') { clearTimeout(qTimer); qTimer = setTimeout(() => { S.ev.q = t.value.trim(); S.ev.sel = null; render().then(() => { const e = $('#evQ'); if (e) { e.focus(); e.setSelectionRange(e.value.length, e.value.length); } }); }, 300); }
    if (t.id === 'plQ') { clearTimeout(qTimer); qTimer = setTimeout(() => { S.plQ = t.value.trim(); render().then(() => { const e = $('#plQ'); if (e) { e.focus(); e.setSelectionRange(e.value.length, e.value.length); } }); }, 300); }
    if (t.id === 'monQ') { clearTimeout(monTimer); monTimer = setTimeout(() => { S.mon.q = t.value.trim(); S.mon.cursor = null; render().then(() => { const e = $('#monQ'); if (e) { e.focus(); e.setSelectionRange(e.value.length, e.value.length); } }); }, 300); }
  });
  document.addEventListener('click', async (ev) => {
    if (S.view === 'run' && window.WLPRun && WLPRun.svgClick(ev, RCTX)) return;
    const t = ev.target.closest('button,a,[data-ev],[data-plan-chain],[data-pl-node],[data-mon-item],[data-mon-chain],[data-mon-brief],[data-mon-node],[data-mon-evo-node],[data-mon-evo-pick],.l3,[data-rn-pick],[data-rn-open],[data-rn-step],[data-rn-sec],[data-rn-home],[data-rn-chain],[data-rn-node-pick],[data-v]');
    if (!t || t.type === 'checkbox') return;
    const d = t.dataset;
    try {
      if (S.view === 'run' && window.WLPRun && !d.v && !d.planChain && (await WLPRun.click(ev, t, RCTX))) return;
      // 从事件 / 对象页进入推演：带上起点，到推演首页一键开始（过程在工作室里逐步可见）
      if (d.runEvent) { Object.assign(WLPRun.state.home, { tab: 'event', pick: d.runEvent, q: '' }); WLPRun.state.id = null; return go('run'); }
      if (d.runConcept) { Object.assign(WLPRun.state.home, { tab: 'hypothesis', pick: d.runConcept, q: '' }); WLPRun.state.id = null; return go('run'); }
      if (d.v) { if (d.v === 'swarm') { S.sw = null; S.swStep = null; } if (d.v === 'run' && window.WLPRun && S.view !== 'run') WLPRun.state.id = null; return go(d.v); }
      if (d.swHome) { S.sw = null; S.swStep = null; return render(); }
      if (d.wfRun) {
        t.disabled = true;
        const steps = ['scenario', 'impact', 'swarm', 'plan'].concat($('#wfRep') && $('#wfRep').checked ? ['report'] : []);
        const w = await api('/workflows', { event_id: $('#wfEv').value, steps });
        const r = await pollAgentTask(w.task_id, '#wfTask');
        S.wf = w.id; S.cache = { llm: S.cache.llm }; if (r && r.status === 'completed') toast('工作流完成'); return render();
      }
      if (d.wfOpen) { S.wf = d.wfOpen; return render(); }
      if (d.xpRun || d.xpInject) {
        t.disabled = true;
        const inj = [];
        if (d.xpInject && $('#xpNode') && $('#xpNode').value) {
          inj.push({ at: +$('#xpAt').value || 0, node: $('#xpNode').value, kind: 'shock', value: +$('#xpVal').value || 0.5, why: '人工注入：态势感知又发现一处停产' });
        }
        S.xp = { loading: true }; await render();
        try {
          const body = { injections: inj };
          if (S.out) body.event_id = S.out.replace(/^OUT-/, 'EV-');
          else if (S.what) { body.concept = S.what.concept; body.severity = S.what.magnitude; }
          const data = await api('/sim/expand', body);
          S.xp = { data };
        } catch (e2) { S.xp = { error: e2.message }; }
        return render();
      }
      if (d.scan) { t.disabled = true; const x = await api('/agents/event_agent/scan', {}); await pollAgentTask(x.task_id, '#wfTask'); S.cache = { llm: S.cache.llm }; toast('扫描完成'); return render(); }
      if (d.vGo === 'swarm' && d.swOpen) { S.view = 'swarm'; history.replaceState(null, '', '#swarm'); S.sw = d.swOpen; S.swStep = null; S.swIv = []; return render(); }
      if (d.swOpen) { S.sw = d.swOpen; S.swStep = null; S.swIv = []; return render(); }
      if (d.swStep) { S.swStep = +d.swStep; return render(); }
      if (d.swNew) {
        t.disabled = true;
        const sm = await api('/swarm', { outcome: d.swNew, policy: d.swPolicy });
        S.sw = sm.id; S.swStep = 1; S.swIv = []; await render();
        await pollTask((await api('/swarm/' + sm.id + '/prepare', {})).task_id, '搭建环境');
        S.swStep = 2; return render();
      }
      if (d.swPrepare) { t.disabled = true; await pollTask((await api('/swarm/' + S.sw + '/prepare', {})).task_id, '搭建环境'); S.swStep = 2; return render(); }
      if (d.swStart) { t.disabled = true; await pollTask((await api('/swarm/' + S.sw + '/start', {})).task_id, '逐期推演'); S.swStep = 3; return render(); }
      if (d.swReport) { t.disabled = true; S.swStep = 4; await render(); await pollTask((await api('/swarm/' + S.sw + '/report', {})).task_id, '生成报告'); return render(); }
      if (d.swInject) {
        await api('/swarm/' + S.sw + '/inject', { period: +$('#injT').value, kind: $('#injK').value, value: +$('#injV').value });
        toast('已注入，重新运行后生效'); return render();
      }
      if (d.swInterview) {
        t.disabled = true; toast('访谈中…');
        const r = await api('/swarm/' + S.sw + '/interview', { agent: $('#ivA').value, question: $('#ivQ').value });
        S.swIv = [r].concat(S.swIv || []); return render();
      }
      if (d.swChat) { const m = $('#swMsg').value.trim(); if (!m) return; t.disabled = true; toast('思考中…'); await api('/swarm/' + S.sw + '/chat', { message: m }); return render(); }
      if (d.monTab) { S.mon.tab = d.monTab; S.mon.cursor = null; history.replaceState(null, '', '#monitor/' + d.monTab); return render(); }
      if (d.monItem) { S.mon.selected = d.monItem; S.mon.tab = 'items'; return render(); }
      if (d.monChain) { S.mon.chainNo = +d.monChain; S.mon.tab = 'chains'; return render(); }
      if (d.monNode) { S.mon.node = d.monNode; S.mon.tab = 'items'; S.mon.cursor = null; return render(); }
      if (d.monBrief) { S.mon.briefId = d.monBrief; S.mon.tab = 'briefs'; return render(); }
      if (d.monReset) { Object.assign(S.mon, { q: '', from: '', to: '', board: '', track: '', chain: '', category: '', impact: '', origin: '', node: '', cursor: null, selected: null }); return render(); }
      if (d.monPage) { S.mon.cursor = d.monPage === 'next' ? S.mon.nextCursor : null; return render(); }
      if (d.monRun) {
        let mode = 'daily', budget = null;
        if (d.monRun === 'form') { mode = ($('#monMode') || {}).value || 'daily'; const b = ($('#monBudget') || {}).value; budget = b ? +b : null; }
        const r = await api('/monitor/run', { mode, budget });
        toast(r.started ? '采集已启动，稍后在运行历史查看' : '已有采集在运行'); S.mon.tab = 'runs'; return render();
      }
      if (d.monSynth) { const r = await api('/monitor/synth', { kind: d.monSynth }); toast(r.started ? '生成任务已启动' : '已有任务在运行'); S.mon.tab = d.monSynth === 'brief' ? 'briefs' : 'causal'; return render(); }
      if (d.monCw) {
        const [source, sourceId, targetId] = d.monCw.split('|');
        await api('/monitor/crosswalk/decide', { source, source_id: sourceId, target_id: targetId, target: 'chain', status: 'confirmed' });
        toast('已确认对照'); S.mon.tab = 'runs'; return render();
      }
      if (d.monKey) {
        const name = prompt('研究员 / Key 名称', 'researcher'); if (!name) return;
        const r = await api('/monitor/keys', { name });
        S.mon.newKey = r.raw; S.mon.tab = 'runs'; toast('Key 已创建，只显示一次'); return render();
      }
      if (d.monAsk) {
        const q = (($('#monAskQ') || {}).value || '').trim(); if (!q) return toast('请输入问题');
        const scope = {};
        const ch = ($('#monAskChain') || {}).value, bd = ($('#monAskBoard') || {}).value;
        if (ch) scope.chain = +ch; if (bd) scope.board = bd;
        S.mon.askQ = q; S.mon.askScope = scope; t.disabled = true;
        try { S.mon.ask = await api('/monitor/ask', { question: q, scope }); }
        catch (e) { toast('提问失败：' + e.message); }
        return render();
      }
      if (d.monAskChain) {
        S.mon.askScope = { chain: +d.monAskChain };
        S.mon.askQ = '请分析这条产业链最近的高影响动态、传导逻辑和下一步需要关注的信号。';
        S.mon.tab = 'assistant'; return render();
      }
      if (d.monAskItem) {
        const it = await api('/monitor/items/' + encodeURIComponent(d.monAskItem));
        S.mon.askScope = {};
        if ((it.chains || []).length) S.mon.askScope.chain = it.chains[0].no;
        S.mon.askQ = `围绕“${it.title}”分析事件背景、产业链传导、产业影响和下一步需要关注的信号。`;
        S.mon.tab = 'assistant'; return render();
      }
      if (d.monBriefChain) {
        toast('正在生成本链简报…'); t.disabled = true;
        const r = await api('/monitor/briefs/generate', { scope_type: 'chain', scope_id: d.monBriefChain, days: 14 });
        if (r.ok) { S.mon.briefId = r.id; S.mon.tab = 'briefs'; toast('本链简报已生成'); } else toast('未生成：' + (r.reason || ''));
        return render();
      }
      if (d.monBriefItem) {
        toast('正在生成本事件简报…'); t.disabled = true;
        const r = await api('/monitor/briefs/generate', { scope_type: 'event', scope_id: d.monBriefItem, days: 14 });
        if (r.ok) { S.mon.briefId = r.id; S.mon.tab = 'briefs'; toast('事件简报已生成'); } else toast('未生成：' + (r.reason || ''));
        return render();
      }
      if (d.monSubChain || d.monSubItem) {
        const chain = d.monSubChain ? +d.monSubChain : null;
        let scope = chain ? { scope_type: 'chain', scope_id: chain } : { scope_type: 'event', scope_id: d.monSubItem };
        if (!chain) scope = { scope_type: 'keyword', keyword: (await api('/monitor/items/' + encodeURIComponent(d.monSubItem))).title.slice(0, 40) };
        await api('/monitor/subscriptions', Object.assign({ min_impact: 8 }, scope));
        S.mon.tab = 'subscriptions'; toast('已创建订阅'); return render();
      }
      if (d.monSubCreate) {
        const st = ($('#subScope') || {}).value || 'chain';
        const val = (($('#subValue') || {}).value || '').trim();
        const kw = (($('#subKeyword') || {}).value || '').trim();
        if (!val && !kw) return toast('请填写范围或关键词');
        await api('/monitor/subscriptions', { scope_type: st, scope_id: st === 'keyword' ? '' : val,
          keyword: st === 'keyword' ? val : kw, min_impact: +(($('#subImpact') || {}).value || 8) });
        toast('已创建订阅'); return render();
      }
      if (d.monSubDel) { await api('/monitor/subscriptions/' + encodeURIComponent(d.monSubDel) + '/delete', {}); toast('已删除订阅'); return render(); }
      if (d.monSubsCheck) { const r = await api('/monitor/subscriptions/check', {}); toast(`检查完成：新增 ${r.alerts} 条预警`); return render(); }
      if (d.monImpactRebuild) { toast('正在重建语义/资产/向量…'); t.disabled = true; const r = await api('/monitor/assets/rebuild', {}); toast(`重建完成：${r.assets.total} 个资产`); return render(); }
      if (d.monCog) { S.mon.cog = d.monCog; return render(); }
      if (d.monEvoTab) { S.mon.evo = d.monEvoTab; history.replaceState(null, '', '#monitor/evolution/' + d.monEvoTab); return render(); }
      if (d.monEvoKind !== undefined) { S.mon.evoKind = d.monEvoKind || ''; return render(); }
      if (d.monEvoStatus) { S.mon.evoStatus = d.monEvoStatus; return render(); }
      if (d.monEvoNode) { S.mon.evoSel = (S.mon.evoSel === d.monEvoNode ? null : d.monEvoNode); return render(); }
      if (d.monEvoPick) { S.mon.evoSel = d.monEvoPick; return render(); }
      if (d.monEvoFkind !== undefined) { S.mon.evoFocusKind = d.monEvoFkind || ''; return render(); }
      if (d.monCovRebuild) { toast('正在重建覆盖…'); t.disabled = true; const r = await api('/monitor/coverage/rebuild', {}); toast(`覆盖重建：${r.total} 个对象`); return render(); }
      if (d.monEvRebuild) { toast('正在重建证据簇…'); t.disabled = true; const r = await api('/monitor/evidence/rebuild', {}); toast(`证据重建：${r.clusters} 簇 / ${r.conflicts} 争议`); return render(); }
      if (d.monHypBuild) { toast('正在从因果链生成假设…'); t.disabled = true; const r = await api('/monitor/hypotheses/build', {}); toast(`生成 ${r.hypotheses} 条假设`); return render(); }
      if (d.monHypCheck) { toast('正在检查假设…'); t.disabled = true; const id = d.monHypCheck === '1' ? null : d.monHypCheck; const r = await api('/monitor/hypotheses/check', { id }); toast(`检查 ${r.checked} 条假设`); return render(); }
      if (d.monOntoBuild) { toast('正在发现新候选…'); t.disabled = true; const r = await api('/monitor/ontology/candidates/build', {}); const p = r.proposals || {}; const n = (r.terms && r.terms.candidates || 0) + ['entities', 'relations', 'nodes', 'trends'].reduce((a, k) => a + (p[k] || 0), 0); toast(`发现 ${n} 个候选；可点“Agent 补全”生成定义/上下游`); return render(); }
      if (d.monOntoAgent) { toast('Agent 正在补全定义、上下游和关系…'); t.disabled = true; const r = await api('/monitor/ontology/agent/build', {}); toast(r.skipped ? `Agent 跳过：${r.skipped}` : `Agent 补全：节点 ${r.nodes || 0} · 实体 ${r.entities || 0} · 关系 ${r.relations || 0} · 自动入图 ${r.auto || 0}`); return render(); }
      if (d.monAlignRebuild) { toast('正在对齐路线图…'); t.disabled = true; const r = await api('/monitor/alignment/rebuild', {}); toast(`对齐完成：${r.projects} 个项目`); return render(); }
      if (d.monOntoDecide) {
        const [id, status] = d.monOntoDecide.split('|');
        await api('/monitor/ontology/candidates/' + encodeURIComponent(id) + '/decide', { status });
        toast(status === 'accepted' ? '已接受，进入语义层' : '已驳回'); return render();
      }
      if (d.seg) {
        const v = d.val;
        if (d.seg === 'evTier') { S.ev.tier = v; S.ev.sel = null; }
        if (d.seg === 'plShock') { S.pl.shock = v || null; }
        if (d.seg === 'plFilter') S.plFilter = v;
        if (d.seg === 'gov') S.gov = v;
        return render();
      }
      if (d.node) { ev.preventDefault(); S.node = d.node; return go('object'); }
      if (d.ev) { S.ev.sel = d.ev; if (S.view !== 'events') return go('events'); return render(); }
      if (d.gotoEv) { S.ev = { tier: 'all', type: '', q: '', sel: d.gotoEv }; return go('events'); }
      if (d.openIngest) { S.ingestOpen = true; return render(); }
      if (d.closeIngest) { S.ingestOpen = false; return render(); }
      if (d.ingest) {
        const title = $('#inTitle').value.trim(); if (!title) return toast('请填写标题');
        t.disabled = true;
        const r = await api('/ingest', { title, content: $('#inBody').value, source: $('#inSource').value || '手工接入', publish_time: $('#inTime').value || null });
        invalidate(); S.ingestOpen = false; S.ev = { tier: 'all', type: '', q: '', sel: r.id };
        toast(r.outcome ? '已进入本体并完成影响推演' : '已进入本体，停在「' + r.stop + '」'); return render();
      }
      if (d.promote) {
        const [store, rid] = d.promote.split('|'); t.disabled = true;
        const r = await api('/events/promote', { store, record_id: rid });
        invalidate(); S.ev.sel = r.id; S.ev.tier = 'all'; toast('已纳入本体（原库记录未改动）'); return render();
      }
      if (d.demote) { await api('/events/' + encodeURIComponent(d.demote) + '/demote', {}); invalidate(); S.ev.sel = null; toast('已退出本体，原库记录仍在'); return render(); }
      if (d.replan) {
        t.disabled = true;
        const sc = await api('/events/' + encodeURIComponent(d.replan) + '/plan', { concept: $('#ovConcept').value.trim() || null, subtype: $('#ovSub').value, magnitude: +$('#ovMag').value, duration: +$('#ovDur').value });
        if (!sc.readiness.ready) { t.disabled = false; return toast('仍不能推演：' + sc.readiness.blocking[0]); }
        const o = await api('/scenarios/' + encodeURIComponent(sc.id) + '/simulate', {});
        invalidate(); S.out = o.id; S.what = null; toast('已推演，结论存入情景空间'); return go('impact');
      }
      if (d.openOut) { S.out = d.openOut; S.what = null; return go('impact'); }
      if (d.whatConcept) { S.out = null; S.what = { concept: d.whatConcept, subtype: /扩产/.test(d.whatLabel || '') ? 'S2' : 'S1', magnitude: 0.75, duration: 6, label: d.whatLabel || null }; return go('impact'); }
      if (d.whatRun) { S.what = Object.assign(readWhat(), { label: null }); return render(); }
      if (d.whatReset) { S.what = null; return render(); }
      if (d.whatSave) {
        const q = S.what, e = ENGINES.find((x) => x[0] === q.subtype);
        const o = await api('/simulate', { concept: q.concept, engine: e[1], magnitude: q.magnitude, duration: q.duration, polarity: e[3], subject: q.subject, save: true });
        invalidate(); S.out = o.id; S.what = null; toast('已存入情景空间'); return render();
      }
      if (d.planChain) return openChain(d.planChain, d.planShock);
      if (d.plList) { S.pl = null; return render(); }
      if (d.plNode != null && S.pl) { S.pl.hlNode = S.pl.hlNode === +d.plNode ? null : +d.plNode; S.pl.replace = null; return render(); }
      if (d.plReset) { S.pl.sel = null; S.pl.custom = []; S.pl.replace = null; return render(); }
      if (d.plAll) { const c = S.cache['chain:' + S.pl.no]; S.pl.sel = new Set(c.projects.map((p) => p.id)); return render(); }
      if (d.plNone) { S.pl.sel = new Set(); return render(); }
      if (d.plReplace) { S.pl.replace = d.plReplace; window.scrollTo({ top: 0, behavior: 'smooth' }); return render(); }
      if (d.plCancelReplace) { S.pl.replace = null; return render(); }
      if (d.plAdd) {
        const P = S.pl;
        P.custom.push({ name: $('#cName').value.trim() || '新增项目', node: +$('#cNode').value, nature: $('#cNat').value, cat: $('#cCat').value, gen: $('#cGen').value });
        if (P.replace) { P.sel.delete(P.replace); P.replace = null; }
        toast('已加入当前方案'); return render();
      }
      if (d.plSave) {
        const P = S.pl, name = prompt('方案名称', P.shock ? '冲击下的应对方案' : '调整方案'); if (!name) return;
        await api('/plans', { chain_no: P.no, name, project_ids: [...P.sel], custom: P.custom, shock_outcome: P.shock });
        invalidate('chain:' + P.no); toast('方案已保存到情景空间'); return render();
      }
      if (d.plLoad) {
        const no = d.plLoadChain ? +d.plLoadChain : S.pl.no;
        const plans = await api('/plans?chain=' + no), p = plans.find((x) => x.id === d.plLoad);
        S.pl = { no, sel: new Set(p.project_ids || []), custom: p.custom || [], shock: p.shock_outcome || null };
        return go('planning');
      }
      if (d.extract) {
        t.disabled = true; toast('大模型抽取中…');
        await api('/events/' + encodeURIComponent(d.extract) + '/extract', {}); invalidate(); toast('已用大模型重新抽取并重建情景'); return render();
      }
      if (d.explain) {
        S.explain = { id: d.explain, loading: true }; render();
        try { S.explain = { id: d.explain, data: await api('/outcomes/' + encodeURIComponent(d.explain) + '/explain', {}) }; } catch (e) { S.explain = { id: d.explain, error: e.message }; }
        return render();
      }
      if (d.brief) {
        S.brief = { loading: true }; render();
        try { S.brief = { data: await api('/brief', {}) }; } catch (e) { S.brief = { error: e.message }; }
        return render();
      }
      if (d.agent) {
        const P = S.pl, brief = ($('#agBrief') || {}).value || '';
        P.agent = { loading: true }; render();
        try { P.agent = await api('/plan/agent', { chain_no: P.no, shock_outcome: P.shock, brief }); } catch (e) { P.agent = { error: e.message }; }
        return render();
      }
      if (d.agentReset) { S.pl.agent = null; return render(); }
      if (d.agentApply != null) {
        const P = S.pl, pl = P.agent.result.plans[+d.agentApply];
        P.sel = new Set(pl.engine.keep); P.custom = pl.engine.add.map((x) => Object.assign({ nature: '新建', cat: '制造', gen: '当前主流' }, x)); toast('已载入「' + pl.name + '」'); return render();
      }
      if (d.decide) {
        const [from, to, dec] = d.decide.split('|'); t.disabled = true;
        const r = await api('/identity/decide', { relation: 'concept_anchor', from, to, decision: dec || null });
        invalidate(); toast(`对照版本已更新；过期结论 ${r.stale_outcomes.length} 条`); return render();
      }
      if (d.replay) { S.replay = await api('/outcomes/' + encodeURIComponent(d.replay) + '/replay', {}); return render(); }
      if (d.sweep) { const at = $('#sweepAt').value.trim(); const r = await api('/events/sweep', { as_of: at + 'T10:00:00+08:00' }); invalidate(); toast(`进入 ${r.entered} · 退出 ${r.left} · 本体现有 ${r.members}`); return render(); }
    } catch (e) { toast('出错：' + e.message); console.error(e); if (t.tagName === 'BUTTON') t.disabled = false; }
  });
  window.WLP = { go, state: S, api, openChain, render };
  const [hview, htab, hsub, hchain] = (location.hash || '').slice(1).split('/');
  S.view = VIEWS[hview] ? hview : 'events';
  if (S.view === 'monitor') {
    if (htab && MON_TABS.some(([k]) => k === htab)) S.mon.tab = htab;
    if (S.mon.tab === 'evolution' && (hsub === 'proposals' || hsub === 'graph' || hsub === 'alignment')) S.mon.evo = hsub;
    if (S.mon.tab === 'evolution' && hsub === 'graph' && hchain) {
      if (/^\d+$/.test(hchain)) S.mon.evoSelChain = +hchain;
      else S.mon.evoSel = hchain;
    }
    if (S.mon.tab === 'cognition' && ['coverage', 'evidence', 'hypotheses'].includes(hsub)) S.mon.cog = hsub;
  }
  render();
})();