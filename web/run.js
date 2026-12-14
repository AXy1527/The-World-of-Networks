/* =====================================================================
 * run.js —— 推演工作室（学 MiroFish 的产品形态：一条流水线、过程可见、随时干预）
 *
 * 布局（与 MiroFish 同构）：
 *   顶栏      品牌 · 视图切换（图谱 / 双栏 / 工作台）· Step x/4 步骤名 · 状态灯
 *   左栏      网链图谱：节点颜色 = 当前期冲击强度；点节点弹出详情卡，可在此期加干扰
 *   右栏      四张步骤卡纵向排列：01 情景定位 → 02 世界搭建 → 03 逐期推演（实时时间线）→ 04 推演报告
 *   底部      系统控制台：每一步、每一期的日志逐行出现
 * 推演过程：后端一次算完并把每一期写成日志帧（/api/runs/<id>/play），界面按节奏逐期播放；
 *          暂停在任意一期 → 点图上环节 → 加冲击 / 补链 → 后端重算 → 从当前期继续播放。
 * 所有数字来自引擎；纯原生 JS + SVG。
 * ===================================================================== */
(function () {
  'use strict';
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const f2 = (x) => (x == null ? '—' : Number(x).toFixed(2));
  const f3 = (x) => (x == null ? '—' : Number(x).toFixed(3));
  const pct = (x) => (x == null ? '—' : (Math.round(x * 1000) / 10) + '%');
  const day = (s) => String(s || '').slice(0, 10);
  const clock = (s) => (s ? new Date(s).toTimeString().slice(0, 8) : new Date().toTimeString().slice(0, 8));
  const short = (n) => String(n || '').replace(/(股份)?有限(责任)?公司$/, '');
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (t, a, p) => { const e = document.createElementNS(NS, t); for (const k in a || {}) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };
  const STEPS = ['情景定位', '世界搭建', '逐期推演', '推演报告'];
  const ROLE = { subject: '事件主体', alt_supplier: '替代供给方', downstream: '下游使用方', government: '政府' };
  const ROLE_C = { subject: '#C0573E', alt_supplier: '#2C7756', downstream: '#5546A6', government: '#1E5D69' };
  function heat(v, max) {
    if (!(v > 0)) return '#EEF0F3';
    const k = Math.min(1, v / (max || 1)), a = [236, 233, 247], b = [61, 45, 140];
    return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * Math.pow(k, 0.7))).join(',')})`;
  }

  /* ================================================================ 状态 */
  const R = {
    id: null, data: null, cat: null,
    home: { tab: 'event', q: '', pick: null, agents: true, mag: null, dur: null, preset: 'halt',
            chain: null, cview: null, node: null, designs: [], ideas: null, ideaBusy: false, stress: false, stressPreset: 'embargo', edit: null, preview: null },
    mode: 'split', step: 1, reached: 1,
    pre: [], frames: [], done: null, t: -1, timer: null, speed: 1, playing: false, busy: false,
    sel: null, logs: [], ivAt: null,
  };
  let CTX = null;

  /* ================================================================ 首页：选种子 */
  async function home(ctx) {
    const [cat, list] = await Promise.all([R.cat || ctx.api('/runs/catalog').then((c) => (R.cat = c)), ctx.api('/runs')]);
    const H = R.home, q = H.q;
    let seeds = '';
    if (H.tab === 'event') {
      const evs = cat.events.filter((e) => !q || e.title.includes(q) || (e.anchor || '').includes(q));
      seeds = evs.slice(0, 60).map((e) => {
        const tags = [];
        if (!e.ready) tags.push(`<span class="tg bad">不能推演：${esc(e.blocking.join('；') || '没有锚点')}</span>`);
        else if (!e.reach) tags.push(`<span class="tg warn">锚点没有可传导的依赖，冲击只停在本环节</span>`);
        else tags.push(`<span class="tg ok">可传导 ${e.reach} 个环节</span>`);
        if (e.ready && e.defaults && e.defaults.length) tags.push(`<span class="tg">原文缺${esc(e.defaults.join('、'))}，按预设补</span>`);
        return `<div class="mf-seed ${H.pick === e.id ? 'on' : ''} ${e.ready ? '' : 'dim'}" data-rn-pick="${esc(e.id)}">
        <div class="t">${esc(e.title)}</div><div class="m">${esc(e.type)} · ${day(e.reported_at)}${e.anchor ? ' · 锚点 ' + esc(e.anchor) : ''}${e.subtype ? ' · ' + esc(e.subtype) : ''}${e.magnitude != null ? ' · 强度 ' + e.magnitude : ''}${e.duration != null ? ' · ' + e.duration + ' 期' : ''}</div>
        <div class="tgs">${tags.join('')}</div></div>`;
      }).join('') || '<div class="mf-empty">没有匹配的事件</div>';
    } else if (H.tab === 'hypothesis') {
      const P = cat.presets.find((x) => x.id === H.preset) || cat.presets[0];
      const up = P.engine === 'demand_shift';
      const cs = cat.concepts.filter((c) => !q || c.name.includes(q) || (c.group || '').includes(q))
        .sort((a, b) => ((up ? b.up : b.down) > 0) - ((up ? a.up : a.down) > 0));
      seeds = cs.slice(0, 80).map((c) => { const k = up ? c.up : c.down; return `<div class="mf-seed ${H.pick === c.id ? 'on' : ''} ${k ? '' : 'dim'}" data-rn-pick="${esc(c.id)}"><div class="t">${esc(c.name)}</div><div class="m">${esc(c.group || '')}${c.node ? ' · ' + esc(c.node) : ''}${c.chains ? ' · 路线图链 ' + c.chains : ''}</div><div class="tgs">${k ? `<span class="tg ok">${up ? '上游' : '下游'} ${k} 条依赖</span>` : `<span class="tg warn">没有${up ? '上游' : '下游'}依赖，冲击传不出去</span>`}</div></div>`; }).join('') || '<div class="mf-empty">没有匹配的环节</div>';
    } else {
      return projectHome(ctx, cat, list);
    }
    const pickName = H.pick ? (H.tab === 'event' ? (cat.events.find((e) => e.id === H.pick) || {}).title : (cat.concepts.find((c) => c.id === H.pick) || {}).name) : null;
    const pickEv = H.tab === 'event' && H.pick ? cat.events.find((e) => e.id === H.pick) : null;
    const P = cat.presets.find((x) => x.id === H.preset) || cat.presets[0];
    const settings = H.tab === 'hypothesis' ? `
      <div class="mf-presets">${cat.presets.map((x) => `<button data-rn-preset="${x.id}" class="${H.preset === x.id ? 'on' : ''} ${x.polarity > 0 ? 'pos' : ''}">${esc(x.label)}</button>`).join('')}</div>
      <div class="mf-rule"><div class="d">${esc(P.desc)}</div><ul>${P.rules.map((r) => `<li>${esc(r)}</li>`).join('')}</ul></div>
      <div class="mf-set">
        <label>强度 <b id="rnMagV">${H.mag != null ? H.mag : P.severity}</b><input type="range" id="rnMag" min="0.1" max="1" step="0.05" value="${H.mag != null ? H.mag : P.severity}"></label>
        <label>持续（月）<input type="number" id="rnDur" min="1" max="36" value="${H.dur != null ? H.dur : P.duration}"></label>
        <label>形态<input disabled value="${esc({ step: '骤停', ramp: '逐步收紧', pulse: '脉冲', decay: '衰减' }[P.shape])}"></label>
        <label class="ck"><input type="checkbox" id="rnAgents" ${H.agents ? 'checked' : ''}> 省内主体进场（企业与政府逐期自主应对，供给类冲击可用）</label>
      </div>` : `
      ${pickEv && pickEv.reach_note ? `<div class="mf-warn">${esc(pickEv.reach_note)}</div>` : ''}
      <div class="mf-set"><label class="ck"><input type="checkbox" id="rnAgents" ${H.agents ? 'checked' : ''}> 省内主体进场（企业与政府逐期自主应对）</label>
      <div class="hint">事件会按原文动作词自动匹配情景规则（停产检修 / 断供·出口管制 / 产能收缩 / 物流中断 / 涨价 …），进入后可在 01 卡里调整。</div></div>`;
    return `<div class="mf mf-home">
      <header class="mf-top"><div class="mf-brand" data-v="events">网链推演<span>WANGLIAN · SIM</span></div><div></div><div class="mf-right"><a data-v="events">← 返回平台</a></div></header>
      <div class="mf-home-body">
        <section class="mf-hero"><div class="tag">基于网链世界的推演引擎 <span>/ 产业事件 · 项目策划 · 省内主体</span></div>
          <h1>选一个起点<br>推演网链世界</h1>
          <p>从一条产业事件、一个假设的冲击，或在一条产业链上策划的项目出发。系统先定位情景与核心实体，再让冲击沿网链逐期扩散；省内企业与政府可作为主体进场自主应对。过程中你可以随时暂停，在任意环节加入突发事件或项目，最后得到一份推演报告。</p>
          <div class="mf-flow">${STEPS.map((s, i) => `<div><b>0${i + 1}</b><span>${s}</span><small>${['事件 → 情景 → 锚点环节 → 平台节点 → 相关链与企业', '取冲击源可达的网链子图；主体进场；排入干预', '冲击沿依赖边逐期扩散，可暂停、可干预、可回看', '结论、传导、链位势、省内暴露、干预对照'][i]}</small></div>`).join('')}</div>
          <div class="mf-hist"><div class="h">最近的推演 <span>${list.length}</span></div>${list.slice(0, 8).map((x) => `<div class="r" data-rn-open="${esc(x.id)}"><span class="mono">${esc(x.id)}</span><b>${esc(x.title)}</b><i>${x.summary ? `波及 ${x.summary.impact_count} · 累计 ${f2(x.summary.exposure)}` : '未推演'}</i><a class="x" data-rn-del="${esc(x.id)}">删除</a></div>`).join('') || '<div class="mf-empty">还没有</div>'}</div>
        </section>
        <section class="mf-console-box">
          <div class="lbl"><span>01 / 选择起点</span><span>${H.tab === 'event' ? cat.events.filter((e) => e.ready).length + ' 条可直接推演' : ''}</span></div>
          <div class="mf-tabs">${[['event', '产业事件'], ['hypothesis', '自定义冲击'], ['project', '项目策划']].map(([k, l]) => `<button data-rn-htab="${k}" class="${H.tab === k ? 'on' : ''}">${l}</button>`).join('')}</div>
          <input class="mf-search" id="rnQ" placeholder="${H.tab === 'event' ? '搜索事件或产业环节' : '搜索产品环节，如 减速器 / 光刻胶 / 存储芯片'}" value="${esc(q)}">
          <div class="mf-seeds">${seeds}</div>
          <div class="lbl" style="margin-top:16px"><span>02 / ${H.tab === 'hypothesis' ? '情景规则' : '推演设定'}</span></div>
          ${settings}
          <button class="mf-go" data-rn-go="1" ${H.pick ? '' : 'disabled'}>${H.pick ? '开始推演：' + esc(String(pickName || '').slice(0, 22)) : '先在上面选一个起点'} <span>→</span></button>
        </section>
      </div></div>`;
  }

  /* ================================================================ 首页 · 项目策划：选链 → 选节点 → 设计项目（自定义 / 大模型生成）→ 推演 */
  const NAT = ['新建', '续建', '招引', '攻关'], CATS = ['制造', '研发', '应用服务'], GENS = ['当前主流', '下一代', '颠覆性'];
  const RCLS = { 缺位: 'r0', 薄弱: 'r1', 一般: 'r2', 较强: 'r3', 领先: 'r4' };
  async function projectHome(ctx, cat, list) {
    const H = R.home, q = H.q;
    if (H.chain && (!H.cview || H.cview.no !== H.chain)) H.cview = await ctx.api('/runs/chain/' + H.chain);
    const left = !H.chain ? `<div class="mf-seeds tall">${cat.chains.filter((c) => !q || c.name.includes(q)).slice(0, 120).map((c) => `<div class="mf-seed" data-rn-chain="${c.no}"><div class="t">${esc(c.name)}</div><div class="m">现状 ${esc(c.rating)} → 2030 目标 ${esc(c.target)} · ${esc(c.tier || '')} · ${c.nodes.length} 个节点 · 已有项目 ${c.projects}</div></div>`).join('')}</div>`
      : chainMap(H.cview);
    const C = H.cview;
    const designer = !H.chain ? '<div class="mf-empty">先在左侧选一条产业链</div>' : designerPanel(C);
    return `<div class="mf mf-home">
      <header class="mf-top"><div class="mf-brand" data-v="events">网链推演<span>WANGLIAN · SIM</span></div><div class="mf-tabs top">${[['event', '产业事件'], ['hypothesis', '自定义冲击'], ['project', '项目策划']].map(([k, l]) => `<button data-rn-htab="${k}" class="${H.tab === k ? 'on' : ''}">${l}</button>`).join('')}</div><div class="mf-right"><a data-v="events">← 返回平台</a></div></header>
      <div class="mf-proj">
        <section class="mf-pl">
          <div class="lbl"><span>01 / ${H.chain ? '链上节点（点一个节点设计项目）' : '选择产业链'}</span>${H.chain ? `<a data-rn-chain="">换一条链</a>` : `<input class="mf-search sm" id="rnQ" placeholder="搜索产业链" value="${esc(q)}">`}</div>
          ${C ? `<div class="mf-chainhd"><b>${esc(C.name)}</b><span>现状 <i class="${RCLS[C.rating]}">${esc(C.rating)}</i> → 2030 目标 <i class="${RCLS[C.target]}">${esc(C.target)}</i></span><span>已有项目 ${C.projects} 个 · 按已有项目 2030 达标概率 <b>${Math.round(C.p_target * 100)}%</b></span></div>` : ''}
          ${left}
        </section>
        <section class="mf-pr">${designer}</section>
      </div></div>`;
  }
  function chainMap(C) {
    if (!C) return '<div class="mf-empty">加载中…</div>';
    const groups = {}; C.nodes.forEach((n) => (groups[n.category] = groups[n.category] || []).push(n));
    const H = R.home, mine = new Set(H.designs.map((d) => d.node_idx));
    return `<div class="mf-cmap">${Object.entries(groups).map(([g, ns]) => `<div class="col"><div class="g">${esc(g)}</div>${ns.map((n) => `<div class="nd ${H.node === n.idx ? 'on' : ''} ${RCLS[n.rating] || ''}" data-rn-node-pick="${n.idx}" title="${esc(n.name)}">
        <div class="nm">${esc(n.short)}</div><div class="mt"><i class="${RCLS[n.rating] || ''}">${esc(n.rating)}</i><span>份额 ${n.share}</span>${n.projects.length ? `<span>项目 ${n.projects.length}</span>` : ''}${mine.has(n.idx) ? '<span class="me">已设计</span>' : ''}${n.concepts.length ? '' : '<span class="x">未对应推演环节</span>'}</div></div>`).join('')}</div>`).join('')}</div>
      <div class="mf-legend2"><span><i class="r0"></i>缺位</span><span><i class="r1"></i>薄弱</span><span><i class="r2"></i>一般</span><span><i class="r3"></i>较强</span><span><i class="r4"></i>领先</span><em>份额 = 节点在链评分中的权重</em></div>`;
  }
  function designerPanel(C) {
    const H = R.home, n = H.node != null ? C.nodes[H.node] : null;
    const nodeCard = n ? `<div class="mf-nodecard"><div class="h"><b>${esc(n.short)}</b><i class="${RCLS[n.rating] || ''}">${esc(n.rating)}</i><span>${esc(n.category)} · 份额 ${n.share}</span></div>
        <div class="d">${esc(n.name)}</div>
        <div class="kv"><span>省内企业</span><b>${esc(n.firms.join('、') || '无')}</b><span>已有项目</span><b>${n.projects.length ? n.projects.slice(0, 3).map((p) => esc(p.name)).join('；') + (n.projects.length > 3 ? ' 等' : '') : '无'}</b>
        <span>推演环节</span><b>${n.concepts.length ? n.concepts.map((c) => `${esc(c.name)}<em>${esc(c.via)}${c.edges ? ' · ' + c.edges + ' 条依赖' : ' · 无依赖'}</em>`).join('；') : '<em>没有对应的产品环节，项目只计入链位势</em>'}</b></div>
        <div class="row"><button class="mf-btn" data-rn-new="1">＋ 自定义项目</button><button class="mf-btn ai" data-rn-ideas="node" ${H.ideaBusy ? 'disabled' : ''}>${H.ideaBusy ? '大模型生成中…' : '✦ 让大模型生成 3 个项目'}</button></div></div>`
      : `<div class="mf-note sim">在左侧链上点一个节点（建议从「缺位 / 薄弱」且份额大的节点开始），再自定义项目或让大模型生成例子。也可以 <a data-rn-ideas="chain">✦ 让大模型挑节点生成</a>。</div>`;
    const ideas = H.ideas ? `<div class="mf-ideas"><div class="lbl"><span>大模型草案 · ${H.ideas.source === 'llm' ? esc(H.ideas.model || '') : '规则示例'}</span><a data-rn-ideas-x="1">收起</a></div>${H.ideas.projects.map((d, i) => `<div class="idea">
        <div class="t">${esc(d.name)}</div><div class="m">${esc(d.node_name)} · ${esc(d.nature)}·${esc(d.cat)}·${esc(d.gen)} · ${esc(d.city)}${d.invest ? ' · ' + d.invest + ' 亿' : ''} · 牵头 ${esc(d.lead)}</div>
        <div class="r">${esc(d.rationale)}</div>${Object.keys(d.goals || {}).length ? `<div class="g">${Object.entries(d.goals).map(([k, v]) => `<span><b>${k}</b>${esc(v)}</span>`).join('')}</div>` : ''}
        <div class="row"><button class="mf-btn sm" data-rn-adopt="${i}">采用</button><button class="mf-btn sm" data-rn-adopt-edit="${i}">采用并修改</button></div></div>`).join('')}</div>` : '';
    const ed = H.edit ? editor(C, H.edit) : '';
    const list = H.designs.length ? `<div class="mf-dlist"><div class="lbl"><span>本次设计 ${H.designs.length} 个项目</span></div>${H.designs.map((d, i) => `<div class="dsg">
        <div class="t">${esc(d.name)}<a data-rn-dedit="${i}">改</a><a data-rn-ddel="${i}">×</a></div>
        <div class="m">${esc(d.node_name)} → ${esc(d.concept_name || '未对应环节')} · ${esc(d.nature)}·${esc(d.cat)} · 份额 ${d.share} · 第 ${d.start} 期开工，第 ${d.start + d.build} 期建成，${d.ramp} 期达产</div></div>`).join('')}
        ${H.preview ? `<div class="mf-pv">${H.preview.variants.map((v) => `<div><span>${esc(v.variant)}</span><b>${Math.round(v.p_target * 100)}%</b><em>${v.years.map((y) => esc(y.rating)).join(' → ')}</em></div>`).join('')}<div class="lift ${H.preview.lift >= 0 ? 'up' : ''}">2030 达标概率 ${H.preview.lift >= 0 ? '+' : ''}${Math.round(H.preview.lift * 100)} 个百分点</div></div>` : ''}
      </div>` : '';
    const go = H.designs.length ? `<div class="mf-stress"><label class="ck"><input type="checkbox" id="rnStress" ${H.stress ? 'checked' : ''}> 压力测试：项目建成后叠加一次冲击，看项目能扛住多少</label>
        ${H.stress ? `<select id="rnStressP">${R.cat.presets.filter((x) => x.polarity < 0).map((x) => `<option value="${x.id}" ${H.stressPreset === x.id ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select><div class="hint">冲击源默认取项目环节上游里最容易被卡的来源（依赖度高、可替代度低）。</div>` : '<div class="hint">不勾选：看项目建成后新增供给怎样沿网链带动下游、链位势能否达标。</div>'}
        <label class="ck"><input type="checkbox" id="rnAgents" ${H.agents ? 'checked' : ''}> 省内主体进场（压力测试时可用）</label></div>
        <button class="mf-go" data-rn-go="1">开始推演：${esc(H.designs[0].name.slice(0, 18))}${H.designs.length > 1 ? ' 等 ' + H.designs.length + ' 个' : ''} <span>→</span></button>` : '';
    return `<div class="lbl"><span>02 / 设计项目</span></div>${nodeCard}${ed}${ideas}${list}${go}`;
  }
  function editor(C, d) {
    const n = C.nodes[d.node_idx] || {};
    const opt = (arr, v) => arr.map((x) => `<option ${x === v ? 'selected' : ''}>${x}</option>`).join('');
    return `<div class="mf-edit"><div class="lbl"><span>${d._i != null ? '修改项目' : '新项目'} · ${esc(n.short || '')}</span><a data-rn-edit-x="1">取消</a></div>
      <label class="w">项目名称<input id="pjName" value="${esc(d.name || '')}" placeholder="如：宁波高带宽存储芯片先进封装产线"></label>
      <div class="g3"><label>性质<select id="pjNat">${opt(NAT, d.nature || '新建')}</select></label><label>类型<select id="pjCat">${opt(CATS, d.cat || '制造')}</select></label><label>技术代际<select id="pjGen">${opt(GENS, d.gen || '下一代')}</select></label></div>
      <div class="g3"><label>牵头单位<input id="pjLead" value="${esc(d.lead || (n.firms || [])[0] || '')}" list="pjFirms"><datalist id="pjFirms">${(n.firms || []).map((f) => `<option>${esc(f)}</option>`).join('')}</datalist></label><label>城市<input id="pjCity" value="${esc(d.city || '宁波')}"></label><label>投资（亿元）<input id="pjInv" type="number" value="${d.invest || ''}"></label></div>
      <div class="g3"><label>产能份额 <b id="pjShareV">${d.share || 0.3}</b><input id="pjShare" type="range" min="0.05" max="0.8" step="0.05" value="${d.share || 0.3}"></label><label>开工（第几期）<input id="pjStart" type="number" min="0" value="${d.start || 0}"></label><label>建设期（月，空=按性质）<input id="pjBuild" type="number" min="1" value="${d.build || ''}"></label></div>
      <label class="w">推演环节<select id="pjConcept">${(n.concepts || []).map((c) => `<option value="${c.id}" ${c.id === d.concept ? 'selected' : ''}>${esc(c.name)}（${esc(c.via)}${c.edges ? '，' + c.edges + ' 条依赖' : '，无依赖'}）</option>`).join('') || '<option value="">（无对应环节，只计链位势）</option>'}</select></label>
      <label class="w">阶段目标（可空）<input id="pjGoals" value="${esc(Object.entries(d.goals || {}).map(([k, v]) => k + '：' + v).join('；'))}" placeholder="2027：…；2029：…；2030：…"></label>
      <div class="hint">产能份额 = 项目在该环节新增的本省供给占需求的比例；制造类建成后抵掉本环节缺口并让下游多一个本地来源，研发类主要降低对上游卡点的依赖。</div>
      <button class="mf-btn dark full" data-rn-save="1">保存项目</button></div>`;
  }
  function readEditor() {
    const H = R.home, d = H.edit, v = (id) => ($('#' + id) || {}).value;
    const goals = {}; String(v('pjGoals') || '').split(/[；;]/).forEach((x) => { const m = x.match(/(20\d\d)\s*[：:]\s*(.+)/); if (m) goals[m[1]] = m[2].trim(); });
    return Object.assign({}, d, { name: v('pjName'), nature: v('pjNat'), cat: v('pjCat'), gen: v('pjGen'), lead: v('pjLead'), city: v('pjCity'), invest: +v('pjInv') || null,
      share: +v('pjShare'), start: +v('pjStart') || 0, build: +v('pjBuild') || null, concept: v('pjConcept') || null, goals, source: d.source || 'user' });
  }
  async function refreshPreview(ctx) {
    const H = R.home;
    if (!H.designs.length) { H.preview = null; return; }
    const x = await ctx.api('/runs/chain/' + H.chain + '/preview', { designs: H.designs });
    H.designs = x.designs; H.preview = x.chain;
  }

  /* ================================================================ 工作室 */
  function studio() {
    const r = R.data, res = r.result;
    const st = status();
    return `<div class="mf mf-studio mode-${R.mode}">
      <header class="mf-top">
        <div class="mf-brand" data-rn-home="1">网链推演<span>${esc(r.id)}</span></div>
        <div class="mf-switch">${[['graph', '图谱'], ['split', '双栏'], ['work', '工作台']].map(([k, l]) => `<button data-rn-mode="${k}" class="${R.mode === k ? 'on' : ''}">${l}</button>`).join('')}</div>
        <div class="mf-right"><span class="mf-stepname" id="mfStep">Step ${R.step}/4 <b>${STEPS[R.step - 1]}</b></span><span class="mf-dot ${st.cls}" id="mfStatus"><i></i>${st.text}</span><a data-rn-home="1">新的推演</a></div>
      </header>
      <div class="mf-main">
        <section class="mf-left">${R.step === 4 && r.report && R.leftReport !== false ? reportDoc(r) : graphShell()}</section>
        <section class="mf-rightcol">
          <div class="mf-cards" id="mfCards">${card1(r)}${card2(r)}${card3(r)}${card4(r)}</div>
          <div class="mf-console"><div class="h"><span>SYSTEM DASHBOARD</span><span class="mono">${esc(r.id)}</span></div><div class="b" id="mfLog">${R.logs.map(logLine).join('')}</div></div>
        </section>
      </div></div>`;
  }
  function status() {
    if (R.busy) return { cls: 'run', text: '计算中' };
    if (R.playing) return { cls: 'run', text: `Running T${R.t}` };
    if (R.step === 3 && R.t >= 0 && R.t < lastT()) return { cls: 'pause', text: `已暂停 T${R.t}` };
    if (R.data && R.data.report) return { cls: 'ok', text: 'Completed' };
    if (R.done) return { cls: 'ok', text: '推演完成' };
    return { cls: '', text: 'Ready' };
  }
  const lastT = () => (R.frames.length ? R.frames[R.frames.length - 1].t : 0);
  const logLine = (l) => `<div><span>${clock(l.at)}</span>${esc(l.msg)}</div>`;

  /* ---------------------------------------------------------------- 01 情景定位 */
  function card1(r) {
    const L = r.locate || {}, sc = r.scenario, spec = r.spec || {};
    const blocked = L.ready === false || !spec.target && r.origin.kind !== 'project';
    const state = blocked ? ['需补参数', 'warn'] : ['已完成', 'ok'];
    const body = `<div class="mf-kv">
        <span>起点</span><b>${esc({ event: '产业事件', hypothesis: '自定义冲击', project: '产业链项目' }[r.origin.kind])} · ${esc(r.title)}</b>
        ${sc ? `<span>事件 → 情景</span><b>${esc(sc.mapping.subtype_label || '—')}${sc.mapping.cue ? `<em>原文动作词「${esc(sc.mapping.cue)}」</em>` : ''}</b>` : ''}
        <span>锚点环节</span><b>${esc(L.anchor_name || '—')} <em class="mono">${esc(L.anchor || '')}</em></b>
        <span>平台节点</span><b>${esc(L.platform_node_name || '—')} <em class="mono">${esc(L.platform_node || '')}</em></b>
        <span>情景规则</span><b>${spec.target ? `${esc(L.preset_label || L.engine_label)} · 强度 ${f2(spec.severity)} · 持续 ${spec.duration} 期${spec.start ? ` · 第 ${spec.start} 期起` : ''}` : '—'}</b>
        ${L.reach ? `<span>可传导</span><b>${L.reach.neighbors ? `${L.reach.direction} ${L.reach.neighbors} 条直接依赖，8 跳内 ${L.reach.reachable} 个环节${L.reach.inferred ? `<em>含 ${L.reach.inferred} 条推断关系</em>` : ''}` : '<em style="color:#B4432E">无</em>'}</b>` : ''}
        ${r.origin.kind === 'project' ? `<span>项目</span><b>${(L.designs || []).map((d) => `${esc(d.name)}<em>${esc(d.concept_name || '未对应')} · 第 ${d.at} 期建成</em>`).join('<br>')}</b>` : ''}
        <span>相关链</span><b>${(L.chains || []).map((c) => esc(c.chain.replace('产业链', ''))).join('、') || esc(L.chain || '—')}</b>
        <span>省内企业</span><b>${L.firms_zj || 0} 家挂接在冲击源环节</b></div>
      ${(L.blocking || []).length ? `<div class="mf-warn">${esc(L.blocking.join('；'))}</div>` : ''}
      ${L.reach && !L.reach.neighbors && (L.reach.suggest || []).length ? `<div class="mf-note">可改用它的上游环节做冲击源：${L.reach.suggest.map((x) => `<a data-rn-reanchor="${esc(x.id)}">${esc(x.name)}</a>`).join('、')}</div>` : ''}
      ${(L.rules || []).length ? `<details class="mf-rules"><summary>本次传导规则（${esc(L.preset_label || '')}）</summary><ul>${L.rules.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}
      ${(L.warnings || []).length ? `<div class="mf-note">${esc(L.warnings.join('；'))}</div>` : ''}
      ${(blocked || R.tune) && r.origin.kind !== 'project' ? `<div class="mf-form">${R.cat ? `<label>情景规则<select id="rnLPre">${R.cat.presets.filter((x) => !r.scenario || x.engine === (L.engine || x.engine)).map((x) => `<option value="${x.id}" ${x.id === L.preset ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select></label>` : ''}<label>强度<input type="number" id="rnLMag" step="0.05" min="0.05" max="1" value="${L.magnitude != null ? L.magnitude : 0.7}"></label><label>持续（月）<input type="number" id="rnLDur" min="1" max="24" value="${L.duration != null ? L.duration : 6}"></label>${r.origin.kind === 'event' ? `<label>锚点编码（可空）<input id="rnLCon" placeholder="${esc(L.anchor || '')}"></label>` : ''}<button class="mf-btn" data-rn-relocate="1">重新定位并推演</button></div>` : r.origin.kind === 'project' ? '' : `<a class="mf-link" data-rn-tune="1">调整情景参数</a>`}`;
    return stepCard(1, '情景定位', 'POST /api/runs → event_to_scenario', state, body, R.step !== 1 && !blocked ? `${esc(L.anchor_name || '—')} · ${esc(L.preset_label || L.engine_label || '项目')}${spec.target ? ' · 强度 ' + f2(spec.severity) + ' · ' + spec.duration + ' 期' : ''}${L.reach ? ' · 可传导 ' + L.reach.reachable : ''}` : null);
  }

  /* ---------------------------------------------------------------- 02 世界搭建 */
  function card2(r) {
    const res = r.result, sw = res && res.swarm, spec = r.spec || {};
    if (R.reached < 2) return stepCard(2, '世界搭建', '取网链子图 · 主体进场 · 排入干预', ['等待', ''], '', '');
    const ivs = r.interventions || [], proj = res ? res.interventions.filter((x) => x.source === 'project') : [];
    const body = `<div class="mf-stats">
        <div><b>${res ? res.view.nodes : '—'}</b><span>网链环节</span></div><div><b>${res ? res.view.edges : '—'}</b><span>依赖关系</span></div>
        <div><b>${sw ? sw.agents : 0}</b><span>省内主体</span></div><div><b>${ivs.length + proj.length}</b><span>已排干预</span></div></div>
      ${sw ? `<div class="mf-chips">${Object.entries(sw.roles).map(([k, v]) => `<span style="--c:${ROLE_C[k]}">${ROLE[k] || k} ${v}</span>`).join('')}</div>` : ''}
      <div class="mf-form">
        <label class="ck"><input type="checkbox" id="rnAgents2" ${r.agents_on ? 'checked' : ''} ${spec.target && ['supply_cut', 'cost_push'].includes(spec.engine) && !spec.uplift ? '' : 'disabled'}> 省内主体进场</label>
        <label>推演期数<input type="number" id="rnPeriods" min="6" max="36" value="${spec.periods || 14}"></label>
      </div>
      ${ivs.length || proj.length ? `<div class="mf-ivs"><div class="h">干预清单</div>${ivs.map((x) => `<div class="iv"><span class="b ${x.kind}">T${x.at}</span><b>${esc(x.node_name)}</b><i>${x.kind === 'shock' ? `加冲击 ${x.value}${x.duration > 1 ? ' × ' + x.duration + ' 期' : ''}` : '可替代度 +' + x.value}</i><em>${esc(x.why)}</em><a data-rn-ivdel="${esc(x.id)}">×</a></div>`).join('')}
        ${proj.length ? `<div class="iv"><span class="b sub">项目</span><b>${proj.length} 项折算</b><i>建设周期后提升可替代度</i></div>` : ''}</div>` : '<div class="mf-note sim">推演中可随时暂停，在左侧图谱点任一环节加入突发事件或补链项目。</div>'}
      <button class="mf-btn dark" data-rn-replay="1">${R.frames.length ? '按新设定重新推演' : '开始推演'} →</button>`;
    return stepCard(2, '世界搭建', 'GET 网链子图 · swarm.env 选主体', [R.reached > 2 ? '已完成' : '就绪', R.reached > 2 ? 'ok' : 'run'], body,
      R.step !== 2 && res ? `${res.view.nodes} 个环节 · ${res.view.edges} 条依赖 · 主体 ${sw ? sw.agents : 0} · 干预 ${ivs.length + proj.length}` : null);
  }

  /* ---------------------------------------------------------------- 03 逐期推演 */
  function card3(r) {
    if (R.reached < 3) return stepCard(3, '逐期推演', '冲击沿依赖边逐期扩散', ['等待', ''], '', '');
    const T = lastT(), t = Math.max(0, R.t), f = R.frames.find((x) => x.t === t) || {};
    const acts = R.frames.filter((x) => x.t <= t).reduce((a, x) => a + (x.actions || []).length, 0);
    const reach = new Set(); R.frames.filter((x) => x.t <= t).forEach((x) => (x.arrived || []).forEach((n) => reach.add(n)));
    const body = `<div class="mf-ctrl">
        <button class="mf-play" data-rn-play="1">${R.playing ? '❚❚' : '▶'}</button>
        <div class="mf-prog"><div class="bar"><i style="width:${T ? Math.round(100 * (t + (R.t >= 0 ? 1 : 0)) / (T + 1)) : 0}%"></i></div>
          <div class="nums"><span>PERIOD <b>${R.t < 0 ? 0 : t}</b>/${T}</span><span>REACHED <b>${reach.size}</b></span><span>PEAK <b>${f3(R.done && !R.playing && R.t >= T ? Math.max(...R.frames.map((x) => x.peak)) : f.peak)}</b></span><span>ACTS <b>${acts}</b></span></div></div>
        <select id="rnSpeed"><option value="1" ${R.speed === 1 ? 'selected' : ''}>1×</option><option value="2" ${R.speed === 2 ? 'selected' : ''}>2×</option><option value="4" ${R.speed === 4 ? 'selected' : ''}>4×</option></select>
        <button class="mf-btn sm" data-rn-skip="1">跳到结尾</button></div>
      ${!R.playing && R.t >= 0 ? `<div class="mf-note sim">${R.t < T ? `已暂停在第 ${t} 期：点左侧图谱任一环节，在这一期加入突发事件或补链项目，重算后从这里继续。` : '已播完：左侧显示各环节全程峰值。点 ▶ 回放；或点任一环节，选一个时点加入干扰再推演。'}</div>` : ''}
      <div class="mf-feed" id="mfFeed">${feed()}</div>
      ${R.done && R.t >= T ? resultStrip(r) : ''}`;
    const S = r.result.summary;
    return stepCard(3, '逐期推演', 'POST /api/runs/<id>/play → 逐期帧', [R.done && R.t >= T ? '已完成' : R.playing ? '进行中' : R.t >= 0 ? '已暂停' : '就绪', R.done && R.t >= T ? 'ok' : 'run'], body,
      R.step > 3 ? `${T + 1} 期 · 波及 ${S.impact_count} 个环节 · 累计冲击 ${f2(S.exposure)}${r.result.swarm ? ' · 主体动作 ' + r.result.swarm.actions.length : ''}` : null);
  }
  function quiet(f) { if (!R.data || !R.data.result) return false; const sp = R.data.spec || {}; return f.t > 0 && f.t !== (sp.start || 0) && f.t !== (sp.start || 0) + (sp.duration || 0) && !(f.arrived || []).length && !(f.injected || []).length && !(f.actions || []).length && !(R.data.result.interventions || []).some((x) => x.at === f.t && ['sub', 'cover'].includes(x.kind)); }
  function feed() {
    const fs = R.frames.filter((x) => x.t <= R.t), out = [];
    for (let i = 0; i < fs.length; i++) {
      if (quiet(fs[i])) {
        let j = i; while (j + 1 < fs.length && quiet(fs[j + 1])) j++;
        const pk = Math.max(...fs.slice(i, j + 1).map((x) => x.peak));
        const sp = R.data.spec, pre = sp.start && fs[j].t < sp.start;
        out.push(`<div class="mf-frame q"><div class="tt">T${String(fs[i].t).padStart(2, '0')}${j > i ? '–' + String(fs[j].t).padStart(2, '0') : ''}</div><div class="cx"><div class="ev quiet">${pre ? (R.data.origin.kind === 'project' ? '项目建设中' : '等待冲击') : pk > 0.05 ? `影响在网链中持续，下游最大 ${f3(pk)}，无新到达` : '影响已消退到阈值以下'}</div></div></div>`);
        i = j;
      } else out.push(frameCard(fs[i]));
    }
    return out.reverse().join('');
  }
  function frameCard(f) {
    const res = R.data.result, ivs = (res.interventions || []).filter((x) => x.at === f.t && x.kind === 'sub');
    const items = [];
    const sp = R.data.spec, t0 = sp.start || 0;
    if (sp.target && f.t === t0) items.push(`<div class="ev src">${sp.uplift ? '项目建成，新增供给' : '冲击源'} <b>${esc(R.data.locate.anchor_name)}</b> ${esc(R.data.locate.preset_label || R.data.locate.engine_label)}，强度 ${f2(f.sustain || sp.severity)}</div>`);
    if (sp.target && f.t === t0 + (sp.duration || 0) && !sp.uplift) items.push(`<div class="ev src">冲击源结束，进入复产爬坡（余波仍在下游传导）</div>`);
    (res.interventions || []).filter((x) => x.at === f.t && x.kind === 'cover').forEach((x) => items.push(`<div class="ev sub">项目开始投产 <b>${esc(x.node_name)}</b> 本地供给 ${x.value}（${x.ramp || 1} 期达产）<em>${esc(x.why || '')}</em></div>`));
    if ((f.arrived || []).length) {
      const why = Object.fromEntries((res.hits || []).filter((h) => h.why).map((h) => [h.id, h.why]));
      const pos = (R.data.spec.polarity || -1) > 0;
      f.arrived.slice(0, 6).forEach((id) => { const w = why[id]; items.push(`<div class="ev arr">${pos ? '影响到达' : '冲击到达'} <b>${esc(nameOf(id))}</b>${w ? `<em>经「${esc(w.via_name)}」${esc(w.channel)}通道${w.held ? `，库存先顶了 ${w.held} 期` : ''}${w.ramp < 1 ? `，替代来源到位 ${Math.round(w.ramp * 100)}%` : ''}，时滞 ${w.lead} 期${w.inferred ? '，推断关系' : ''}</em>` : ''}</div>`); });
      if (f.arrived.length > 6) items.push(`<div class="ev arr">另有 ${f.arrived.length - 6} 个环节</div>`);
    }
    (f.injected || []).forEach((x) => items.push(`<div class="ev inj">注入冲击 <b>${esc(nameOf(x.node))}</b> ${f2(x.value)}<em>${esc(x.why || '')}</em></div>`));
    ivs.forEach((x) => items.push(`<div class="ev sub">生效 <b>${esc(x.node_name)}</b> ${x.scope === 'out' ? '下游' : '上游'}可替代度 +${x.value}${x.ramp > 1 ? `（${x.ramp} 期内到位）` : ''}<em>${esc(x.why || '')}</em></div>`));
    const minor = (a) => /上报|库存/.test(a.label);
    (f.actions || []).filter((a) => !minor(a)).forEach((a) => items.push(`<div class="ev act"><i style="background:${ROLE_C[a.role]}"></i><b>${esc(short(a.name))}</b>${esc(a.label.replace(/[，,].*$/, ''))}${a.late ? '<em class="late">生效时冲击已结束</em>' : ''}<em>${esc(a.effect)}</em></div>`));
    const inv = (f.actions || []).filter((a) => /库存/.test(a.label)), rep = (f.actions || []).filter((a) => /上报/.test(a.label));
    if (inv.length) items.push(`<div class="ev act"><i style="background:${ROLE_C.downstream}"></i>${inv.length} 家下游企业动用库存<em>${esc(inv.slice(0, 3).map((a) => short(a.name)).join('、'))}${inv.length > 3 ? ' 等' : ''}；只缓冲自身，不改变环节冲击</em></div>`);
    if (rep.length) items.push(`<div class="ev act"><i style="background:${ROLE_C.downstream}"></i>${rep.length} 家企业向主管部门上报</div>`);
    if (!items.length) items.push(`<div class="ev quiet">冲击在网链中继续传导，无新到达</div>`);
    return `<div class="mf-frame"><div class="tt">T${String(f.t).padStart(2, '0')}</div><div class="cx"><div class="meta">受影响 ${f.affected} 个环节 · 下游最大 ${f3(f.peak)}</div>${items.join('')}</div></div>`;
  }
  function resultStrip(r) {
    const res = r.result, S = res.summary, cf = res.counterfactual, hasIv = res.interventions.length || res.swarm;
    return `<div class="mf-result"><div class="g">
        <div><span>受影响环节</span><b>${S.impact_count}</b></div>
        <div><span>累计冲击</span><b>${f2(S.exposure)}</b>${hasIv ? `<em>${esc(cf.label)} ${f2(cf.exposure)} · ${cf.cut >= 0 ? '降' : '升'} ${pct(Math.abs(cf.cut))}</em>` : ''}${cf.exposure_noproj != null ? `<em>没有本次项目 ${f2(cf.exposure_noproj)}</em>` : ''}</div>
        ${res.project ? `<div><span>2030 达标</span><b>${Math.round(res.project.variants[1].p_target * 100)}%</b><em>已有项目 ${Math.round(res.project.variants[0].p_target * 100)}% · ${res.project.lift >= 0 ? '+' : ''}${Math.round(res.project.lift * 100)} 个百分点</em></div>`
          : `<div><span>链降档</span><b>${S.chains_down.length}</b>${S.chains_down.length ? `<em>${esc(S.chains_down.map((c) => c.replace('产业链', '')).join('、'))}</em>` : ''}</div>`}</div>
      ${(res.notes || []).map((n) => `<div class="mf-note">${esc(n)}</div>`).join('')}
      ${!S.impact_count && res.reach && !res.reach.neighbors ? `<div class="mf-warn">${esc(res.reach.note)}</div>${(res.reach.suggest || []).length ? `<div class="mf-note">换一个冲击源：${res.reach.suggest.map((x) => `<a data-rn-reanchor="${esc(x.id)}">${esc(x.name)}</a>`).join('、')}</div>` : ''}` : ''}
      <button class="mf-btn dark full" data-rn-report="1">生成推演报告 →</button></div>`;
  }

  /* ---------------------------------------------------------------- 04 推演报告 */
  function card4(r) {
    if (R.reached < 4) return stepCard(4, '推演报告', '结论 · 传导 · 链位势 · 暴露 · 干预对照', ['等待', ''], '', '');
    const rep = r.report;
    const body = rep ? `<div class="mf-outline">${rep.sections.map((s, i) => `<div class="o" data-rn-sec="${i}"><i>✓</i><span class="n">${String(i + 1).padStart(2, '0')}</span>${esc(s.title)}</div>`).join('')}</div>
      <div class="mf-row"><button class="mf-btn" data-rn-left="${R.leftReport === false ? 'report' : 'graph'}">${R.leftReport === false ? '左侧看报告' : '左侧看图谱'}</button><button class="mf-btn" data-rn-md="1">复制 Markdown</button><button class="mf-btn" data-rn-print="1">打印 / PDF</button></div>`
      : '<div class="mf-note">生成中…</div>';
    return stepCard(4, '推演报告', 'POST /api/runs/<id>/report', [rep ? '已完成' : '进行中', rep ? 'ok' : 'run'], body, null);
  }
  function stepCard(n, title, api, [st, cls], body, collapsed) {
    const open = R.step === n || (collapsed == null && n <= R.reached && body);
    return `<div class="mf-card ${R.step === n ? 'cur' : ''} ${n > R.reached ? 'todo' : ''}" id="mfCard${n}">
      <div class="hd" ${n <= R.reached ? `data-rn-step="${n}"` : ''}><span class="no">0${n}</span><b>${title}</b><span class="api">${esc(api)}</span><span class="st ${cls}">${st}</span></div>
      ${open ? `<div class="bd">${body}</div>` : collapsed ? `<div class="sum">${collapsed}</div>` : ''}</div>`;
  }

  /* ---------------------------------------------------------------- 报告正文（左栏） */
  function reportDoc(r) {
    const rep = r.report;
    return `<div class="mf-doc"><div class="badge">推演报告</div><span class="mono id">ID: ${esc(rep.id)}</span>
      <h1>${esc(rep.title)}</h1><p class="lead">${esc((rep.sections[0] || {}).body ? rep.sections[0].body[0] : '')}</p>
      ${rep.sections.map((s, i) => `<section id="mfSec${i}"><h2><span>${String(i + 1).padStart(2, '0')}</span>${esc(s.title)}</h2>${s.kind === 'advice' ? s.body.map((b) => `<blockquote>${esc(b)}</blockquote>`).join('') : `<ul>${s.body.map((b) => `<li>${esc(b)}</li>`).join('')}</ul>`}</section>`).join('')}
      <details><summary>事实清单（${rep.facts.length} 条，可供解读引用）</summary><ol>${rep.facts.map((f) => `<li><span class="mono">${f.id}</span> ${esc(f.text)}</li>`).join('')}</ol></details></div>`;
  }

  /* ---------------------------------------------------------------- 图谱 */
  function graphShell() {
    return `<div class="mf-gp"><div class="mf-gh"><b>网链扩散图谱</b><span id="mfGT"></span><span class="sp"></span><label class="ck"><input type="checkbox" data-rn-near="1" ${R.near ? 'checked' : ''}> 显示邻近未受影响环节</label></div>
      <div class="mf-gbody" id="mfGraph"></div><div class="mf-pop" id="mfPop"></div>
      <div class="mf-legend"><b>图例</b><span><i style="background:#B4432E"></i>冲击源</span><span><i class="grad"></i>本期冲击 弱→强</span><span><i class="ring"></i>注入 / 干预</span><span><i class="ln"></i>正在传导</span><span><i class="ln g"></i>可替代度已提升</span><span><i class="ln d"></i>推断关系</span><span><i class="pulse"></i>主体本期出手</span></div></div>`;
  }
  const G = {};
  function nameOf(id) { const n = (R.data.result.nodes || []).find((x) => x.id === id); return n ? n.name : id; }
  function mountGraph() {
    const host = $('#mfGraph');
    if (!host || !R.data || !R.data.result) return;
    const r = R.data, res = r.result, src = r.spec.target;
    const nodes = res.nodes.map((n) => ({ id: n.id, name: n.name }));
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const edges = res.edges.filter((e) => byId[e.source] && byId[e.target]);
    const out = {}; edges.forEach((e) => (out[e.source] = out[e.source] || []).push(e.target));
    const roots = src ? [src] : []; (res.seeds || []).forEach((s) => { if (!roots.includes(s.node)) roots.push(s.node); });
    (r.interventions || []).forEach((x) => { if (x.node && byId[x.node] && !roots.includes(x.node) && x.kind === 'shock') roots.push(x.node); });
    const depth = {}, q = [];
    roots.forEach((x) => { depth[x] = 0; q.push(x); });
    while (q.length) { const u = q.shift(); for (const v of out[u] || []) if (depth[v] == null) { depth[v] = depth[u] + 1; q.push(v); } }
    const maxD = Math.max(0, ...Object.values(depth));
    nodes.forEach((n) => { n.d = depth[n.id] != null ? depth[n.id] : maxD + 1; });
    const hitIds = new Set(res.hits.map((h) => h.id).concat(roots));
    (r.interventions || []).forEach((x) => x.node && hitIds.add(x.node));
    let show = nodes.filter((n) => hitIds.has(n.id));
    if (R.near) edges.forEach((e) => { if (hitIds.has(e.source) && !show.includes(byId[e.target]) && show.length < 90) show.push(byId[e.target]); });
    if (!show.length) show = nodes.slice(0, 40);
    const ids = new Set(show.map((n) => n.id)), E = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
    const lastD = Math.max(1, ...show.map((n) => n.d));
    const W = Math.max(640, host.clientWidth || 800), H = Math.max(420, host.clientHeight || 600);
    const cols = {}; show.forEach((n) => (cols[n.d] = cols[n.d] || []).push(n));
    const colX = (d) => 70 + (d / lastD) * (W - 160);
    const peakOf = (id) => { const h = res.hits.find((x) => x.id === id); return h ? h.peak : 0; };
    Object.values(cols).forEach((c) => { c.sort((a, b) => peakOf(b.id) - peakOf(a.id)); c.forEach((n, i) => { n.x = colX(n.d) + (c.length > 8 ? (i % 2 ? 30 : -30) : 0); n.y = 50 + (H - 100) * (i + 0.5) / c.length; }); });
    const maxI = Math.max(1e-6, ...R.frames.flatMap((f) => Object.entries(f.impact || {}).filter(([k]) => k !== src).map(([, v]) => v)));
    show.forEach((n) => { n.r = n.id === src ? 20 : 9 + 11 * Math.sqrt(peakOf(n.id) / maxI); });
    host.innerHTML = '';
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, class: 'mf-svg' }, host);
    svgEl('defs', {}, svg).innerHTML = '<marker id="mfA" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#C9C4DE"/></marker><marker id="mfAP" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#8E80D6"/></marker><marker id="mfAG" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#2C7756"/></marker>';
    for (let d = 0; d <= lastD; d++) {
      svgEl('line', { x1: colX(d), y1: 28, x2: colX(d), y2: H - 8, stroke: '#EFEDE7', 'stroke-dasharray': '2 5' }, svg);
      svgEl('text', { x: colX(d), y: 18, 'text-anchor': 'middle', 'font-size': 10.5, fill: '#9AA2AB', 'font-family': 'SF Mono,Menlo,monospace' }, svg).textContent = d === 0 ? 'SOURCE' : d > maxD ? '—' : `HOP ${d}`;
    }
    const gE = svgEl('g', {}, svg), gN = svgEl('g', {}, svg);
    E.forEach((e) => {
      const s = byId[e.source], t = byId[e.target], dx = t.x - s.x, dy = t.y - s.y, d = Math.hypot(dx, dy) || 1;
      const x1 = s.x + dx / d * s.r, y1 = s.y + dy / d * s.r, x2 = t.x - dx / d * (t.r + 4), y2 = t.y - dy / d * (t.r + 4);
      e.el = svgEl('path', { d: `M${x1},${y1} Q${(x1 + x2) / 2 - dy * 0.1},${(y1 + y2) / 2 + dx * 0.1} ${x2},${y2}`, fill: 'none', 'stroke-width': 1 + e.dependency * 2, class: 'kg-edge', 'stroke-dasharray': e.status === 'inferred' ? '4 3' : '' }, gE);
    });
    const ivNodes = new Set((r.interventions || []).map((x) => x.node));
    show.forEach((n) => {
      n.g = svgEl('g', { class: 'mf-node', 'data-rn-node': n.id, transform: `translate(${n.x},${n.y})` }, gN);
      n.pulse = svgEl('circle', { r: n.r + 7, fill: 'none', stroke: '#2C7756', 'stroke-width': 2, opacity: 0 }, n.g);
      n.ring = svgEl('circle', { r: n.r + 4, fill: 'none', stroke: '#B0602A', 'stroke-width': 1.8, 'stroke-dasharray': '3 2', opacity: ivNodes.has(n.id) ? 1 : 0 }, n.g);
      n.selc = svgEl('circle', { r: n.r + 9, fill: 'none', stroke: '#18212B', 'stroke-width': 1.4, opacity: R.sel === n.id ? 0.8 : 0 }, n.g);
      n.c = svgEl('circle', { r: n.r, stroke: '#fff', 'stroke-width': 2 }, n.g);
      n.v = svgEl('text', { 'text-anchor': 'middle', dy: 4, 'font-size': 9.5, 'font-weight': 600 }, n.g);
      svgEl('text', { 'text-anchor': 'middle', y: n.r + 13, 'font-size': 11, fill: '#18212B' }, n.g).textContent = String(n.name).slice(0, 10);
    });
    Object.assign(G, { show, E, byId, src, maxI, hitIds });
    paintGraph();
  }
  function paintGraph() {
    if (!G.show || !$('#mfGraph svg')) return;
    const t = Math.max(0, R.t), f = R.frames.find((x) => x.t === t) || { impact: {}, relief: [], actions: [] };
    const ended = R.done && !R.playing && R.t >= lastT() && R.peakView !== false;
    const peakMap = {}; if (ended) R.frames.forEach((x) => Object.entries(x.impact || {}).forEach(([k, v]) => { peakMap[k] = Math.max(peakMap[k] || 0, v); }));
    const imp = R.t < 0 ? {} : ended ? peakMap : f.impact || {}, th = 0.08, relief = new Set(R.t < 0 ? [] : f.relief || []);
    const actNodes = new Set((f.actions || []).map((a) => a.concept).filter(Boolean));
    G.show.forEach((n) => {
      const v = imp[n.id] || 0;
      n.c.setAttribute('fill', n.id === G.src ? (v > 0 ? '#B4432E' : '#E8C9C1') : heat(v, G.maxI));
      n.v.setAttribute('fill', n.id === G.src ? '#fff' : v / G.maxI > 0.45 ? '#fff' : '#47525E');
      n.v.textContent = v > 0.005 ? v.toFixed(2) : '';
      n.g.setAttribute('opacity', G.hitIds.has(n.id) ? 1 : 0.45);
      n.pulse.setAttribute('opacity', actNodes.has(n.id) && R.t >= 0 ? 1 : 0);
      n.pulse.classList.toggle('kg-pulse', actNodes.has(n.id));
      n.selc.setAttribute('opacity', R.sel === n.id ? 0.8 : 0);
    });
    G.E.forEach((e) => {
      const on = (imp[e.source] || 0) > th, sub = relief.has(e.key);
      e.el.setAttribute('stroke', sub ? '#2C7756' : on ? '#8E80D6' : '#DCD8EA');
      e.el.setAttribute('marker-end', sub ? 'url(#mfAG)' : on ? 'url(#mfAP)' : 'url(#mfA)');
      e.el.classList.toggle('flow', on);
    });
    const gt = $('#mfGT'); if (gt) gt.textContent = R.t < 0 ? '等待推演' : ended ? `全程峰值（共 ${lastT() + 1} 期）· 拖动 03 的进度或点 ▶ 回放` : `第 ${t} 期 · 冲击源 ${f2(f.sustain || (t === 0 ? R.data.spec.severity : 0))}`;
  }
  function popover(id) {
    const pop = $('#mfPop'); if (!pop) return;
    if (!id) { pop.innerHTML = ''; pop.classList.remove('on'); return; }
    const r = R.data, res = r.result, h = res.hits.find((x) => x.id === id), ex = (res.exposure || []).find((x) => x.concept === id);
    const chains = (res.roadmap_nodes || []).filter((x) => x.concept === id);
    const t = Math.max(0, R.t), f = R.frames.find((x) => x.t === t) || {}, now = (f.impact || {})[id] || 0;
    const at = R.ivAt != null ? R.ivAt : t;
    pop.innerHTML = `<div class="h"><b>环节详情</b><span class="tag">${id === r.spec.target ? '冲击源' : h ? '受影响' : '未受影响'}</span><a data-rn-pop="0">×</a></div>
      <div class="kv"><span>名称</span><b>${esc(nameOf(id))}</b><span>编码</span><b class="mono">${esc(id)}</b>
        <span>第 ${t} 期</span><b>${f3(now)}</b>${h ? `<span>峰值</span><b>${f3(h.peak)}（T${h.peak_at}）</b><span>首达</span><b>T${h.first} · 累计 ${f2(h.area)}</b>` : ''}
        ${ex ? `<span>省内企业</span><b>${ex.firms_zj} 家</b>` : ''}</div>
      ${ex && ex.zj_firms.length ? `<div class="firms">${ex.zj_firms.slice(0, 6).map((x) => esc(short(x.name))).join('、')}${ex.zj_firms.length > 6 ? ' 等' : ''}</div>` : ''}
      ${chains.length ? `<div class="firms">路线图：${chains.slice(0, 3).map((c) => esc(c.chain.replace('产业链', '')) + '·' + esc(c.node_name)).join('；')}</div>` : ''}
      <div class="iv"><div class="lb">在第 <input type="number" id="pAt" min="0" max="${r.spec.periods}" value="${at}"> 期加入干扰</div>
        <div class="row"><button class="mf-btn shock" data-rn-iv="shock">突发事件：加冲击</button><input type="number" id="pShock" step="0.05" min="0.05" max="1" value="0.5" title="强度"><input type="number" id="pDur" min="1" max="24" value="3" title="持续期"><span>强度 · 期</span></div>
        <div class="row"><button class="mf-btn sub" data-rn-iv="sub">项目 / 补链：提升可替代度</button><input type="number" id="pSub" step="0.05" min="0.05" max="0.9" value="0.4"><span>增量</span></div>
        <input id="pWhy" placeholder="说明（可空），如 又一家供应商停产 / 新建项目投产"></div>`;
    pop.classList.add('on');
  }

  /* ================================================================ 播放 */
  function pushLog(msg, at) { R.logs.push({ msg, at }); const b = $('#mfLog'); if (b) { b.insertAdjacentHTML('beforeend', logLine({ msg, at })); b.scrollTop = b.scrollHeight; } }
  async function loadPlay(seq0) {
    const logs = await CTX.api('/agents/logs/' + R.id + '?from=' + (seq0 || 0));
    R.pre = logs.filter((l) => ['locate', 'build', 'run'].includes(l.stage));
    R.frames = logs.filter((l) => l.stage === 'frame').map((l) => Object.assign(l.details, { msg: l.action, at: l.at }));
    const d = logs.find((l) => l.stage === 'done'); R.done = d ? d.action : null;
  }
  function tick() {
    if (!R.playing || !R.data || !R.data.result) return;
    if (R.t >= lastT()) { stopPlay(); pushLog(R.done || '推演完成'); return rerender(); }
    R.t += 1;
    const f = R.frames.find((x) => x.t === R.t);
    if (f && (!quiet(f) || R.t === lastT())) pushLog(f.msg);
    paintGraph(); updateCard3();
    R.timer = setTimeout(tick, 760 / R.speed);
  }
  function startPlay() { if (R.t >= lastT()) R.t = -1; R.playing = true; R.sel = null; popover(null); rerenderHeader(); updateCard3(); clearTimeout(R.timer); R.timer = setTimeout(tick, 200); }
  function stopPlay() { R.playing = false; clearTimeout(R.timer); rerenderHeader(); }
  function updateCard3() { const c = $('#mfCard3'); if (c) { c.outerHTML = card3(R.data); } rerenderHeader(); }
  function rerenderHeader() { const s = status(), d = $('#mfStatus'); if (d) { d.className = 'mf-dot ' + s.cls; d.innerHTML = `<i></i>${s.text}`; } const n = $('#mfStep'); if (n) n.innerHTML = `Step ${R.step}/4 <b>${STEPS[R.step - 1]}</b>`; }
  function rerender() { CTX.render(); }

  // 从起点一路跑：定位 → 搭建 → 播放（像 MiroFish 的流水线，每一步有停顿、有日志）
  async function runPipeline(rid, keepT) {
    R.busy = true; rerenderHeader();
    const x = await CTX.api('/runs/' + rid + '/play', {});
    R.data = await CTX.api('/runs/' + rid);
    await loadPlay(x.seq0);
    R.busy = false;
    if (keepT != null) {           // 干预后重算：从当前期继续
      R.step = 3; R.reached = Math.max(R.reached, 3);
      pushLog(`已加入干扰，重新推演完成，从第 ${keepT} 期继续`);
      R.t = keepT; await CTX.render(); startPlay(); return;
    }
    R.logs = []; R.t = -1; R.step = 1; R.reached = 1; R.done = R.done || null; R.skipped = false;
    await CTX.render();
    for (const l of R.pre) {
      if (l.stage === 'build' && R.reached < 2) { R.reached = 2; R.step = 2; await CTX.render(); }
      if (l.stage === 'run') { R.reached = 3; R.step = 3; await CTX.render(); }
      pushLog(l.action, l.at);
      await new Promise((res) => setTimeout(res, 380));
    }
    if (R.reached < 3) { R.reached = 3; R.step = 3; await CTX.render(); }
    if (R.skipped) { R.skipped = false; return; }
    startPlay();
  }

  /* ================================================================ 入口 */
  async function view(ctx) { CTX = ctx; if (!R.id) return home(ctx); if (!R.data || R.data.id !== R.id) { R.data = await ctx.api('/runs/' + R.id); await openExisting(); } return studio(); }
  async function openExisting() {
    const r = R.data;
    R.logs = []; R.frames = []; R.t = -1; R.done = null;
    if (r.result) {
      const logs = await CTX.api('/agents/logs/' + R.id + '?from=0');
      const playStart = logs.map((l) => l.stage).lastIndexOf('locate');
      const seq0 = playStart >= 0 ? Math.max(0, logs.findIndex((l, i) => i >= playStart - 3 && l.stage === 'locate') ) : 0;
      const tail = logs.slice(seq0);
      R.pre = tail.filter((l) => ['locate', 'build', 'run'].includes(l.stage));
      R.frames = tail.filter((l) => l.stage === 'frame').map((l) => Object.assign(l.details, { msg: l.action, at: l.at }));
      const d = tail.find((l) => l.stage === 'done'); R.done = d ? d.action : null;
      R.logs = tail.filter((l) => l.stage !== 'frame').map((l) => ({ msg: l.action, at: l.at }));
      if (R.frames.length) { R.t = lastT(); R.reached = r.report ? 4 : 3; R.step = r.report ? 4 : 3; }
      else { R.reached = 2; R.step = 2; }
    } else { R.reached = 1; R.step = 1; }
  }
  function after() {
    if (!R.id) { const m = $('#rnMag'); if (m) m.addEventListener('input', () => { $('#rnMagV').textContent = m.value; R.home.mag = +m.value; }); return; }
    if ($('#mfGraph')) { mountGraph(); if (R.sel) popover(R.sel); }
    const b = $('#mfLog'); if (b) b.scrollTop = b.scrollHeight;
  }

  async function click(ev, t, ctx) {
    CTX = ctx;
    const d = t.dataset;
    if (d.rnHtab) { R.home.tab = d.rnHtab; R.home.pick = null; R.home.q = ''; R.home.agents = d.rnHtab !== 'project'; return ctx.render(), true; }
    if (d.rnPreset) { const P = R.cat.presets.find((x) => x.id === d.rnPreset); R.home.preset = d.rnPreset; R.home.mag = P.severity; R.home.dur = P.duration; return ctx.render(), true; }
    if (d.rnChain != null) { const H = R.home; H.chain = d.rnChain ? +d.rnChain : null; H.cview = null; H.node = null; H.designs = []; H.ideas = null; H.edit = null; H.preview = null; H.q = ''; return ctx.render(), true; }
    if (d.rnNodePick != null) { const H = R.home; H.node = +d.rnNodePick; H.edit = null; return ctx.render(), true; }
    if (d.rnNew) { const H = R.home, n = H.cview.nodes[H.node]; H.edit = { node_idx: H.node, concept: (n.concepts[0] || {}).id, nature: n.rating === '缺位' ? '招引' : '新建', cat: '制造', share: 0.3 }; return ctx.render(), true; }
    if (d.rnEditX) { R.home.edit = null; return ctx.render(), true; }
    if (d.rnIdeas) {
      const H = R.home; H.ideaBusy = true; await ctx.render();
      try { H.ideas = await ctx.api('/runs/chain/' + H.chain + '/ideas', { node_idx: d.rnIdeas === 'node' ? H.node : null, n: 3 }); }
      catch (e) { ctx.toast('生成失败：' + e.message); }
      H.ideaBusy = false; return ctx.render(), true;
    }
    if (d.rnIdeasX) { R.home.ideas = null; return ctx.render(), true; }
    if (d.rnAdopt != null || d.rnAdoptEdit != null) {
      const H = R.home, x = H.ideas.projects[+(d.rnAdopt != null ? d.rnAdopt : d.rnAdoptEdit)];
      if (d.rnAdoptEdit != null) { H.node = x.node_idx; H.edit = Object.assign({}, x); return ctx.render(), true; }
      H.designs.push(x); H.node = x.node_idx; await refreshPreview(ctx); ctx.toast('已加入：' + x.name); return ctx.render(), true;
    }
    if (d.rnSave) {
      const H = R.home, x = readEditor();
      if (!x.name) { ctx.toast('给项目起个名字'); return true; }
      if (x._i != null) H.designs[x._i] = x; else H.designs.push(x);
      delete x._i; H.edit = null; await refreshPreview(ctx); return ctx.render(), true;
    }
    if (d.rnDedit != null) { const H = R.home, x = Object.assign({}, H.designs[+d.rnDedit], { _i: +d.rnDedit }); H.node = x.node_idx; H.edit = x; return ctx.render(), true; }
    if (d.rnDdel != null) { const H = R.home; H.designs.splice(+d.rnDdel, 1); await refreshPreview(ctx); return ctx.render(), true; }
    if (d.rnReanchor) { stopPlay(); t.disabled = true; await ctx.api('/runs/' + R.id + '/locate', { concept: d.rnReanchor }); await runPipeline(R.id); return true; }
    if (d.rnPick) { R.home.pick = d.rnPick; readHome(); return ctx.render(), true; }
    if (d.rnOpen && !ev.target.closest('[data-rn-del]')) { stopPlay(); R.id = d.rnOpen; R.data = null; R.sel = null; R.leftReport = undefined; return ctx.render(), true; }
    if (d.rnDel) { if (confirm('删除这次推演？')) { await ctx.api('/runs/' + d.rnDel + '/delete', {}); ctx.render(); } return true; }
    if (d.rnHome) { stopPlay(); R.id = null; R.data = null; R.sel = null; return ctx.render(), true; }
    if (d.rnGo) {
      readHome(); const H = R.home; t.disabled = true;
      const P = (R.cat.presets || []).find((x) => x.id === H.preset) || {};
      const origin = H.tab === 'event' ? { kind: 'event', event_id: H.pick }
        : H.tab === 'hypothesis' ? { kind: 'hypothesis', concept: H.pick, preset: H.preset, magnitude: H.mag != null ? H.mag : P.severity, duration: H.dur != null ? H.dur : P.duration }
        : { kind: 'project', chain_no: H.chain, designs: H.designs, stress: H.stress ? { on: true, preset: H.stressPreset } : null };
      const r = await ctx.api('/runs', { origin, play: false, agents: H.agents });
      R.id = r.id; R.data = r; R.leftReport = undefined; R.sel = null; if (H.tab === 'project') { H.designs = []; H.preview = null; H.ideas = null; }
      if (r.spec && (r.locate || {}).ready !== false) { R.logs = []; R.frames = []; R.step = 1; R.reached = 1; await ctx.render(); await runPipeline(r.id); }
      else { R.step = 1; R.reached = 1; R.logs = [{ msg: '情景未就绪：' + ((r.locate || {}).blocking || []).join('；') }]; await ctx.render(); }
      return true;
    }
    if (d.rnMode) { R.mode = d.rnMode; return ctx.render(), true; }
    if (d.rnStep) { R.step = +d.rnStep; if (R.step !== 3) stopPlay(); return ctx.render(), true; }
    if (d.rnTune) { R.tune = true; return ctx.render(), true; }
    if (d.rnRelocate) {
      const body = { magnitude: +$('#rnLMag').value, duration: +$('#rnLDur').value };
      const pre = $('#rnLPre'); if (pre) body.preset = pre.value;
      const c = $('#rnLCon'); if (c && c.value.trim()) body.concept = c.value.trim();
      t.disabled = true; R.tune = false;
      await ctx.api('/runs/' + R.id + '/locate', body); await runPipeline(R.id); return true;
    }
    if (d.rnReplay) {
      t.disabled = true; stopPlay();
      await ctx.api('/runs/' + R.id + '/config', { agents: !!($('#rnAgents2') || {}).checked, periods: +(($('#rnPeriods') || {}).value || 0) || null });
      await runPipeline(R.id); return true;
    }
    if (d.rnPlay) { R.playing ? stopPlay() : startPlay(); updateCard3(); return true; }
    if (d.rnSkip) { R.skipped = R.busy || R.t < 0; stopPlay(); R.frames.filter((f) => f.t > R.t && !quiet(f)).forEach((f) => pushLog(f.msg)); R.t = lastT(); if (R.done) pushLog(R.done); return ctx.render(), true; }
    if (d.rnPop === '0') { R.sel = null; popover(null); paintGraph(); return true; }
    if (d.rnIv) {
      const kind = d.rnIv, at = +$('#pAt').value;
      const body = { at, kind, node: R.sel, why: $('#pWhy').value.trim() || null, value: kind === 'shock' ? +$('#pShock').value : +$('#pSub').value };
      if (kind === 'shock') body.duration = +$('#pDur').value;
      t.disabled = true; stopPlay();
      pushLog(`第 ${at} 期在「${nameOf(R.sel)}」${kind === 'shock' ? '加入冲击 ' + body.value : '提升可替代度 +' + body.value}，重新推演…`);
      await ctx.api('/runs/' + R.id + '/iv', body);
      R.sel = null; R.ivAt = null;
      await runPipeline(R.id, Math.max(-1, Math.min(at, R.t) - 1));
      return true;
    }
    if (d.rnIvdel) { stopPlay(); await ctx.api('/runs/' + R.id + '/ivdel/' + d.rnIvdel, {}); pushLog('已删除一次干预，重新推演'); await runPipeline(R.id); return true; }
    if (d.rnReport) {
      t.disabled = true; R.reached = 4; R.step = 4; R.leftReport = undefined; await ctx.render();
      pushLog('报告智能体：汇总推演事实，规划大纲');
      const x = await ctx.api('/runs/' + R.id + '/report', {});
      R.data = x.run;
      for (const s of x.report.sections) { pushLog('撰写章节：' + s.title); await new Promise((res) => setTimeout(res, 120)); }
      pushLog('报告完成：' + x.report.id);
      return ctx.render(), true;
    }
    if (d.rnLeft) { R.leftReport = d.rnLeft === 'report'; return ctx.render(), true; }
    if (d.rnSec != null) { R.leftReport = true; if (R.mode === 'graph') R.mode = 'split'; await ctx.render(); const el = $('#mfSec' + d.rnSec); if (el) el.scrollIntoView({ behavior: 'smooth' }); return true; }
    if (d.rnMd) { await navigator.clipboard.writeText(toMd(R.data.report)); ctx.toast('已复制 Markdown'); return true; }
    if (d.rnPrint) { R.leftReport = true; R.mode = 'graph'; await ctx.render(); setTimeout(() => window.print(), 200); return true; }
    return false;
  }
  function readHome() {
    const H = R.home, m = $('#rnMag'), du = $('#rnDur'), a = $('#rnAgents');
    if (m) H.mag = +m.value; if (du) H.dur = +du.value; if (a) H.agents = a.checked;
  }
  function toMd(rep) { return `# ${rep.title}\n\n` + rep.sections.map((s, i) => `## ${i + 1}. ${s.title}\n\n` + s.body.map((b) => '- ' + b).join('\n')).join('\n\n') + '\n\n## 事实清单\n\n' + rep.facts.map((f) => `- [${f.id}] ${f.text}`).join('\n'); }

  function input(ev, ctx) {
    CTX = ctx;
    const t = ev.target;
    if (t.dataset && t.dataset.rnNear) { R.near = t.checked; mountGraph(); return true; }
    if (t.id === 'rnSpeed') { R.speed = +t.value; return true; }
    if (t.id === 'pAt') { R.ivAt = +t.value; return true; }
    if (['rnEngine', 'rnDur', 'rnAgents'].includes(t.id)) { readHome(); return true; }
    if (t.id === 'rnStress') { R.home.stress = t.checked; ctx.render(); return true; }
    if (t.id === 'rnStressP') { R.home.stressPreset = t.value; return true; }
    if (t.id === 'pjShare') { const v = $('#pjShareV'); if (v) v.textContent = t.value; return true; }
    if (t.id && t.id.startsWith('pj')) return true;
    if (t.id === 'rnQ') {
      clearTimeout(R._qt);
      R._qt = setTimeout(() => { R.home.q = t.value.trim(); readHome(); ctx.render().then(() => { const e = $('#rnQ'); if (e) { e.focus(); e.setSelectionRange(e.value.length, e.value.length); } }); }, 260);
      return true;
    }
    return false;
  }
  function svgClick(ev, ctx) {
    CTX = ctx;
    const g = ev.target.closest && ev.target.closest('[data-rn-node]');
    if (!g) return false;
    if (R.playing) stopPlay(), updateCard3();
    R.sel = g.getAttribute('data-rn-node');
    paintGraph(); popover(R.sel);
    return true;
  }

  window.WLPRun = { view, after, click, input, svgClick, state: R, open: (id) => { R.id = id; R.data = null; R.sel = null; } };
})();
