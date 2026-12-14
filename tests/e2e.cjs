/* e2e.cjs —— 平台端到端（无头 Chromium，经 HTTP API；需先 `python -m wlp serve --port 8780`）
 *   NODE_PATH=<含 playwright-core 的 node_modules> node tests/e2e.cjs [http://127.0.0.1:8780]
 * 两条主线 + 事件库分层 + 治理：
 *   A 事件 → 影响：事件库浏览（本体 / 原库筛选）→ 选事件 → 看影响 → 假设分析改参数 → 波及链「测试方案」→ 带冲击进入策划
 *   B 项目 → 方案：策划页关掉项目、替换项目，三方案对比变化，保存方案，情景空间可见
 *   C 原库事件纳入本体并补参数推演；接入一条新事件自动推演
 *   D 治理确认 → 旧结论过期 → 撤销恢复
 * 测试结束撤销治理决定；保存的测试方案与接入的事件保留（可在情景空间、事件库看到）。
 */
const { chromium } = require('playwright-core');
const path = require('path'), os = require('os'), fs = require('fs');
const { execFileSync } = require('child_process');
const BASE = process.argv[2] || 'http://127.0.0.1:8780';
const EXE = process.env.CHROME || path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium_headless_shell-1217/chrome-headless-shell-mac-arm64/chrome-headless-shell');
const OUT = path.join(os.tmpdir(), 'wlp_e2e'); fs.mkdirSync(OUT, { recursive: true });
const res = []; const ok = (n, c, i) => res.push([n, !!c, i || '']);

(async () => {
  const b = await chromium.launch({ executablePath: EXE });
  const p = await b.newPage({ viewport: { width: 1440, height: 1000 } });
  const errs = []; p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
  const settle = async () => { await p.waitForLoadState('networkidle'); await p.waitForTimeout(200); };
  const api = (pth, body) => p.evaluate(([a, bd]) => WLP.api(a, bd), [pth, body]);
  const shot = (n) => p.screenshot({ path: path.join(OUT, n + '.png') });
  const text = () => p.evaluate(() => document.querySelector('#main').textContent);
  // 复位演示状态：清掉上次运行接入的事件 / 方案 / 治理决定 / 结论，重建 34 条本体事件。
  // 与服务共用同一个 data/world.db；若服务用 --db 指向别的库，设 WLP_TEST_DB 并用 --db 运行本测试。
  const PY = process.env.WLP_PYTHON || 'python3';
  try {
    execFileSync(PY, ['-m', 'wlp', 'reset'], { cwd: path.join(__dirname, '..'), stdio: 'ignore', timeout: 180000 });
  } catch (e) { console.log('  (未能复位演示状态，测试可能受上次运行影响：' + e.message.slice(0, 80) + ')'); }

  await p.goto(BASE + '/'); await settle();

  for (const v of ['events', 'object', 'monitor', 'analyze', 'run', 'planning', 'space', 'ontology', 'govern', 'world']) {
    await p.evaluate((x) => WLP.go(x), v); await settle();   // 推演页为全屏（侧栏隐藏），统一用路由切换
    ok(`页面 ${v}`, !/页面出错/.test(await text())); await shot('page_' + v);
  }

  // ---------------- AI 态势监测（种子态）
  await p.evaluate(() => WLP.go('monitor')); await settle();
  ok('监测：总览可见老师种子提示', /老师报告种子/.test(await text()));
  for (const tab of ['items', 'chains', 'causal', 'briefs', 'runs']) {
    await p.click(`.mon-tabs button[data-mon-tab="${tab}"]`); await settle();
    ok(`监测·${tab}`, !/页面出错/.test(await text()) && (await p.locator('#main .mon-tabs').count()) === 1);
    await shot('monitor_' + tab);
  }
  await p.click('.mon-tabs button[data-mon-tab="items"]'); await settle();
  const monItems = await p.locator('.mon-item').count();
  ok('监测·清单有种子动态', monItems > 0, monItems + ' 条');
  if (monItems) { await p.click('.mon-item'); await settle(); ok('监测·动态详情可打开', /产业影响|对浙江/.test(await text())); }

  // ---------------- 事件库分层
  const st = await api('/events/stats');
  ok('事件库分层：时间窗内进入本体 34 条、原库总计 101 条、原库已连接', st.reasons.recent === 34 && st.sources.reduce((a, s) => a + s.total, 0) === 101 && st.sources.every((s) => s.available), JSON.stringify(st.reasons));
  await p.evaluate(() => WLP.go('events')); await settle();
  await p.click('[data-seg="evTier"][data-val="source"]'); await settle();
  const srcCards = await p.locator('.evc.source').count();
  ok('事件库：切到「原库 · 历史」只显示原库事件', srcCards > 0 && (await p.locator('.evc:not(.source)').count()) === 0, srcCards + ' 条');
  await shot('events_source');

  // ---------------- A 事件 → 影响 → 策划
  await p.click('[data-seg="evTier"][data-val="ontology"]'); await settle();
  await p.click('[data-ev="EV-evc-demo-reducer-halt-001"]'); await settle();
  ok('A1 事件详情：五步管线与「查看影响」', (await p.locator('.pipe > div').count()) === 5 && (await p.locator('button[data-open-out]').count()) === 1);
  await shot('A1_event');
  await p.click('button[data-open-out]');
  await p.waitForFunction(() => document.querySelector('#main').innerText.includes('受影响环节'), null, { timeout: 60000 }).catch(() => {});
  await settle();
  const t1 = await text();
  ok('A2 影响推演：受影响环节逐个列出、关节模组链降档', t1.includes('受影响环节') && /受影响环节\s*\d+/.test(t1.replace(/\s+/g, ' ')) && t1.includes('机器人一体化关节模组'), '');
  await shot('A2_impact');
  await p.selectOption('#wSub', 'S1'); await p.fill('#wDur', '9');
  await p.evaluate(() => { const m = document.querySelector('#wMag'); m.value = '1'; m.dispatchEvent(new Event('input')); });
  await p.click('[data-what-run]'); await settle();
  const what = await p.evaluate(() => WLP.state.what);
  ok('A3 假设分析：改强度 1.0、持续 9 月后重新推演（不存档）', what && what.magnitude === 1 && what.duration === 9 && (await p.locator('[data-what-save]').count()) === 1, JSON.stringify(what));
  await shot('A3_whatif');
  await p.click('[data-what-reset]'); await settle();
  await p.click('[data-plan-chain="95"]'); await settle();
  await p.click('[data-seg="plShock"][data-val="OUT-evc-demo-reducer-halt-001"]');
  await p.waitForFunction(() => WLP.state.pl && WLP.state.pl.shock && WLP.state.pl.me, null, { timeout: 60000 }).catch(() => {});
  await settle();
  const pl = await p.evaluate(() => ({ no: WLP.state.pl.no, shock: WLP.state.pl.shock, me: WLP.state.pl.me.years.map((y) => y.rating) }));
  ok('A4 带冲击进入策划：关节模组链起点由领先降为较强，原清单也拉不回领先', pl.no === 95 && pl.shock === 'OUT-evc-demo-reducer-halt-001' && pl.me[0] === '较强' && pl.me[2] !== '领先', JSON.stringify(pl));
  ok('A5 链图标出受冲击节点', (await p.locator('.nd.shock').count()) >= 1);
  await shot('A4_plan_shock');

  // ---------------- B 项目 → 方案
  await p.click('[data-seg="plShock"][data-val=""]'); await settle();
  const before = await p.evaluate(() => WLP.state.pl.me.p_target);
  await p.click('[data-pl-none]'); await settle();
  const none = await p.evaluate(() => WLP.state.pl.me);
  ok('B1 全不选 = 不行动：项目 0 个', none.projects === 0, `原清单 ${before} → 全不选 ${none.p_target}`);
  await p.click('[data-pl-all]'); await settle();
  const pid = await p.evaluate(() => WLP.state.pl.sel.values().next().value);
  await p.click(`[data-pl-replace="${pid}"]`); await settle();
  await p.fill('#cName', '端到端测试：替代方案'); await p.selectOption('#cNat', '招引');
  await p.click('[data-pl-add]'); await settle();
  const rep = await p.evaluate(() => ({ sel: WLP.state.pl.sel.size, custom: WLP.state.pl.custom.length, n: WLP.state.pl.me.projects }));
  ok('B2 替换项目：原项目移出、新增 1 个，方案项目数不变', rep.custom === 1 && rep.n === rep.sel + 1, JSON.stringify(rep));
  ok('B3 三方案对比卡片：不行动 / 原清单 / 当前方案（已调整）', (await p.locator('.pcard').count()) === 3 && (await text()).includes('已调整'));
  await shot('B_plan_replace');
  p.once('dialog', (d) => d.accept('端到端测试方案'));
  await p.click('[data-pl-save]'); await settle();
  const plans = await api('/plans?chain=95');
  ok('B4 保存方案：情景空间可见', plans.some((x) => x.name === '端到端测试方案'), plans.length + ' 个');

  // ---------------- C 原库事件纳入本体 → 补参数推演；接入新事件
  const src = (await api('/events?tier=source')).rows.find((r) => r.type === '产能变化' || r.type === '量产' || r.type === '投产') || (await api('/events?tier=source')).rows[0];
  await p.evaluate((id) => { WLP.state.ev = { tier: 'source', type: '', q: '', sel: id }; WLP.go('events'); }, src.id); await settle();
  await p.click('[data-promote]'); await settle();
  const sid = await p.evaluate(() => WLP.state.ev.sel);
  const det = await api('/events/' + encodeURIComponent(sid));
  ok('C1 原库事件纳入本体（原因 promoted），原库记录不动', det.tier === 'ontology' && det.membership.reason === 'promoted', `${src.title.slice(0, 20)} → ${sid}`);
  await shot('C1_promoted');
  await p.evaluate(() => { WLP.state.ev = { tier: 'all', type: '', q: '', sel: null }; WLP.go('events'); }); await settle();
  await p.click('[data-open-ingest]'); await settle();
  await p.fill('#inTitle', '宁波某伺服电机厂火灾停产两个月');
  await p.fill('#inBody', '宁波一家机器人伺服电机工厂发生火灾，伺服电机产线停产，预计停产两个月，下游关节模组厂商交付受影响。');
  await p.click('[data-ingest]'); await settle();
  const nid = await p.evaluate(() => WLP.state.ev.sel), nd = await api('/events/' + encodeURIComponent(nid));
  // 持续期规则从「两个月」抽 2；启用大模型后模型也可能补这个字段，所以它只要在合理范围且来源可追溯即可
  const dur = nd.scenario.params.duration;
  ok('C2 接入新事件：进入本体（ingest），判为供给中断、持续时间可追溯并完成推演',
    nd.membership.reason === 'ingest' && nd.scenario.mapping.subtype === 'S1' && dur.value >= 1 && dur.value <= 12 && ['evidence', 'llm', 'manual'].includes(dur.source) && !!nd.outcome,
    `${nd.scenario.anchor.concept_name} ${dur.value}/${dur.source} ${nd.outcome}`);
  await shot('C2_ingest');
  const need = (await api('/events?tier=ontology')).rows.find((r) => r.stop === '情景：缺参数或方向');
  if (need) {
    await p.evaluate((id) => { WLP.state.ev.sel = id; WLP.render(); }, need.id); await settle();
    if (await p.locator('[data-replan]').count()) {
      await p.fill('#ovMag', '0.5'); await p.fill('#ovDur', '4');
      await p.click('[data-replan]');
      await p.waitForFunction(() => WLP.state.view === 'impact' && !!WLP.state.out, null, { timeout: 90000 }).catch(() => {});
      ok('C3 缺参数的事件补参数后推演', await p.evaluate(() => WLP.state.view === 'impact' && !!WLP.state.out), need.title.slice(0, 24));
    } else ok('C3 缺参数的事件补参数后推演', true, '该事件锚点缺失，跳过');
  }

  // ---------------- D 治理 → 过期 → 撤销
  const anc = (await api('/identity?relation=concept_anchor')).rows.find((r) => r.from_id === 'C:B4.02.04.U02');
  const g = anc || (await api('/identity?relation=concept_anchor')).rows[0];
  const to = g.options.find((o) => o.rank === 0).to_id;
  await p.evaluate(() => WLP.go('govern')); await settle();
  ok('D0 治理页：平台对照逐个列出（概念 → 节点、得分、状态）', await p.evaluate(() => document.querySelectorAll('#main table tbody tr').length > 3), `${g.from_id} → ${to}`);
  await api('/identity/decide', { relation: 'concept_anchor', from: g.from_id, to, decision: 'confirmed' }); await settle();
  const o1 = await api('/outcomes/OUT-evc-demo-reducer-halt-001');
  ok('D1 治理确认后主线结论标为过期（对照已变化）', !o1.staleness.fresh && o1.staleness.reasons.some((r) => r.includes('身份对照')), o1.staleness.reasons.join('；'));
  await api('/identity/decide', { relation: 'concept_anchor', from: g.from_id, to, decision: null });
  const o2 = await api('/outcomes/OUT-evc-demo-reducer-halt-001');
  ok('D2 撤销后恢复有效', o2.staleness.fresh);

  // ---------------- E 多主体推演 · 推演图谱
  {
    const sw = await api('/swarm', { outcome: 'OUT-evc-demo-reducer-halt-001', policy: 'rule' });
    const wait = async (tid) => { for (let i = 0; i < 300; i++) { const t = await api('/swarm/tasks/' + tid); if (t.status === 'completed' || t.status === 'failed') return t; await new Promise((r) => setTimeout(r, 300)); } };
    await wait((await api('/swarm/' + sw.id + '/prepare', {})).task_id);
    await wait((await api('/swarm/' + sw.id + '/start', {})).task_id);
    await p.evaluate(() => WLP.go('swarm')); await settle();   // 旧多主体页保留为深链（导航已并入推演工作台）
    await p.click(`[data-sw-open="${sw.id}"]`); await settle();
    await p.waitForSelector('#swGraph svg', { timeout: 15000 }).catch(() => {});
    const kg = await p.evaluate(() => { const k = window.__kg; if (!k) return null;
      k.setT(3); const lit = k.graph.nodes.filter((n) => !n.source && n.run[3] > 0).length;
      const t0 = k.graph.agents.filter((a) => a.acts.some((x) => x.round === 0 && x.action !== 'wait')).length;
      return { nodes: k.graph.nodes.length, links: k.graph.links.length, agents: k.graph.agents.length, lit, t0, svgNodes: document.querySelectorAll('#swGraph .kg-node').length }; });
    ok('E1 推演图谱：产品依赖网络 + 主体同图，第 3 期冲击点亮下游环节',
      !!kg && kg.nodes >= 10 && kg.links >= 10 && kg.agents >= 5 && kg.lit >= 1 && kg.svgNodes === kg.nodes + kg.agents, JSON.stringify(kg));
  }

  // ---------------- F 三层架构：本体中枢总览 · 智能体工作台工作流
  {
    await p.evaluate(() => WLP.go('hub'));
    await p.waitForSelector('.hz', { timeout: 30000 }).catch(() => {});
    await settle();
    const hz = await p.evaluate(() => ({ zones: document.querySelectorAll('.hz').length, objs: document.querySelectorAll('.hz-o').length, text: document.querySelector('#main').innerText }));
    ok('F1 中枢总览：事实区 / 模型层 / 假设区三栏，参数登记、行动目录、函数登记可见', hz.zones === 3 && hz.objs >= 12 && hz.text.includes('参数登记') && hz.text.includes('统一行动目录') && hz.text.includes('全部可定位'), `${hz.zones} 区 ${hz.objs} 类对象`);
    await p.evaluate(() => WLP.go('agents')); await settle();
    await p.selectOption('#wfEv', 'EV-evc-demo-reducer-halt-001');
    await p.click('[data-wf-run]');
    await p.waitForFunction(() => document.querySelector('#main').innerText.includes('工作流 WF-') && !!document.querySelector('.adv'), null, { timeout: 300000 }).catch(() => {});
    const wf = await p.evaluate(() => { const t = document.querySelector('#main').innerText; return { scn: /SCN-evc-demo-reducer-halt-001/.test(t), out: /OUT-evc-demo-reducer-halt-001/.test(t), swm: /SWM-[0-9a-f]+/.test(t), pln: /PLN-[0-9a-f]+/.test(t), plan: (document.querySelector('.adv') || {}).innerText || '' }; });
    ok('F2 工作流：一条事件跑出 情景 → 影响推演 → 多主体推演 → 方案，方案对比显示原清单 vs 不行动', wf.scn && wf.out && wf.swm && wf.pln && wf.plan.includes('不行动'), wf.plan.slice(0, 60));
  }

  // ---------------- G 平台数据源 · 逐期扩展推演
  {
    const plat = await api('/platform');
    ok('G1 平台数据源：接口可用（离线快照或平台开放 API）', plat.ok && ['snapshot', 'api'].includes(plat.kind) && !!plat.version, `${plat.kind} ${plat.version}`);
    const xp = await api('/sim/expand', { event_id: 'EV-evc-demo-reducer-halt-001' });
    ok('G2 逐期扩展：从冲击源逐期长图，节点都写明为什么进图', xp.nodes.length >= 2 && xp.nodes.some((n) => n.code === xp.source) && xp.nodes.filter((n) => n.code !== xp.source).every((n) => n.why && n.entered >= 0), `${xp.nodes.length} 个环节 · 取数 ${xp.calls} 次`);
    // 用状态直接打开一条推演结论（列表里可能有多个，按编号找不稳）
    await p.evaluate(() => { WLP.state.out = 'OUT-evc-demo-reducer-halt-001'; return WLP.go('impact'); });
    await settle();
    await p.waitForSelector('[data-xp-run]', { timeout: 20000 }).catch(() => {});
    await p.click('[data-xp-run]');
    await p.waitForFunction(() => /进图记录/.test(document.querySelector('#main').innerText), null, { timeout: 60000 }).catch(() => {});
    ok('G3 影响推演页可运行逐期扩展并显示进图记录', /进图记录/.test(await text()) && /取数/.test(await text()));
  }

  ok('全程无脚本错误', errs.length === 0, errs.slice(0, 3).join(' | '));
  await b.close();
  for (const [n, c, i] of res) console.log((c ? '✓ ' : '✗ ') + n + (i ? '  [' + i + ']' : ''));
  const k = res.filter((r) => r[1]).length;
  console.log(`\n${k}/${res.length} 通过 · 截图 ${OUT}`);
  process.exit(k === res.length ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(1); });
