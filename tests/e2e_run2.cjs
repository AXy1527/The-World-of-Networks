/* e2e_run2.cjs —— 推演 v2：情景规则预设 · 可传导标记 · 项目策划（选链 → 选节点 → 自定义 / 大模型生成 → 推演）
   用法：先 serve，再 node tests/e2e_run2.cjs [base]；WLP_E2E_LLM=0 跳过大模型生成用例 */
const { chromium } = require('playwright-core');
const path = require('path'), os = require('os'), fs = require('fs');
const BASE = process.argv[2] || 'http://127.0.0.1:8780';
const EXE = process.env.CHROME || path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium_headless_shell-1217/chrome-headless-shell-mac-arm64/chrome-headless-shell');
const OUT = path.join(os.tmpdir(), 'wlp_e2e_run2'); fs.mkdirSync(OUT, { recursive: true });
const LLM = process.env.WLP_E2E_LLM !== '0';
const res = []; const ok = (n, c, i) => res.push([n, !!c, i || '']);

(async () => {
  const b = await chromium.launch({ executablePath: EXE });
  const p = await b.newPage({ viewport: { width: 1560, height: 980 } });
  const errs = []; p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
  const settle = async () => { await p.waitForLoadState('networkidle'); await p.waitForTimeout(250); };
  const shot = (n) => p.screenshot({ path: path.join(OUT, n + '.png') });
  const skipToEnd = async () => {
    await p.waitForFunction(() => WLPRun.state.reached >= 3 && WLPRun.state.frames.length > 0 && !WLPRun.state.busy, null, { timeout: 90000 });
    await p.locator('[data-rn-skip]').click(); await settle();
    await p.waitForTimeout(1500);   // 流水线引导日志若仍在走，等它结束，确认不会被自动播放覆盖
    if (await p.evaluate(() => WLPRun.state.playing)) { await p.locator('[data-rn-skip]').click(); await settle(); }
  };

  // ---------------- 事件页：可传导标记
  await p.goto(BASE + '/#run'); await settle();
  ok('E1 事件列表每条都有可推演 / 可传导标记', (await p.locator('.mf-seed .tg').count()) >= (await p.locator('.mf-seed').count()));
  ok('E2 原文缺参的事件不再被拦（标「按预设补」）', (await p.locator('.mf-seed .tg', { hasText: '按预设补' }).count()) >= 1);
  await shot('E_events');

  // ---------------- 自定义冲击：预设 + 规则卡
  await p.locator('[data-rn-htab="hypothesis"]').click(); await settle();
  ok('C1 11 种情景预设', (await p.locator('[data-rn-preset]').count()) === 11);
  await p.locator('[data-rn-preset="embargo"]').click(); await settle();
  ok('C2 选「断供·出口管制」后规则卡写明替代受限、库存缓冲、逐步收紧', /替代受限/.test(await p.locator('.mf-rule').innerText()) && /库存缓冲/.test(await p.locator('.mf-rule').innerText()));
  ok('C3 环节列表标出能否传导（可传导的排前面）', (await p.locator('.mf-seed').first().locator('.tg.ok').count()) === 1);
  await p.fill('#rnQ', '减速器'); await p.waitForTimeout(600); await settle();
  await p.locator('.mf-seed', { hasText: '减速器' }).first().click(); await settle();
  await shot('C_hypo');
  await p.locator('[data-rn-go]').click();
  await skipToEnd();
  const d1 = await p.evaluate(() => ({ s: WLPRun.state.data.spec, r: WLPRun.state.data.result, L: WLPRun.state.data.locate }));
  ok('C4 推演用 v2 规则、预设为出口管制', d1.s.rules === 'v2' && d1.s.preset === 'embargo', JSON.stringify(d1.s));
  ok('C5 受影响环节带到达原因（经谁、什么通道）', d1.r.hits.length > 0 && !!d1.r.hits[0].why && !!d1.r.hits[0].why.channel);
  ok('C6 01 卡显示可传导范围与规则', /可传导/.test(await p.locator('#mfCard1').innerText()));
  ok('C7 时间线写出到达原因', (await p.locator('.mf-frame .ev.arr em').count()) >= 1);
  await shot('C_done');

  // ---------------- 推不动的环节：有诊断、有建议
  await p.locator('.mf-top [data-rn-home]').first().click(); await settle();
  await p.locator('[data-rn-htab="hypothesis"]').click(); await settle();
  await p.locator('[data-rn-preset="halt"]').click(); await settle();
  await p.fill('#rnQ', '先进封装测试'); await p.waitForTimeout(600); await settle();
  const dead = p.locator('.mf-seed', { hasText: '先进封装测试' }).first();
  ok('D1 末端环节在列表里标「冲击传不出去」', (await dead.locator('.tg.warn').count()) === 1);
  await dead.click(); await settle(); await p.locator('[data-rn-go]').click();
  await skipToEnd();
  ok('D2 推演完成后说明为什么没有传导', /没有下游依赖/.test(await p.locator('#mfCards').innerText()));
  ok('D3 给出可改用的上游环节', (await p.locator('[data-rn-reanchor]').count()) >= 1);
  await p.locator('.mf-result [data-rn-reanchor]').first().click();
  await skipToEnd();
  ok('D4 一键换上游做冲击源后可以传导', (await p.evaluate(() => WLPRun.state.data.result.summary.impact_count)) > 0);
  await shot('D_reanchor');

  // ---------------- 项目策划：选链 → 选节点 → 自定义 → 推演
  await p.locator('.mf-top [data-rn-home]').first().click(); await settle();
  await p.locator('[data-rn-htab="project"]').click(); await settle();
  ok('J1 项目策划首页列出产业链', (await p.locator('[data-rn-chain]').count()) > 50);
  await p.fill('#rnQ', 'AI手机'); await p.waitForTimeout(600); await settle();
  await p.locator('[data-rn-chain]', { hasText: 'AI手机' }).first().click(); await settle();
  ok('J2 链上节点按类别分列、带现状评级', (await p.locator('.mf-cmap .nd').count()) >= 10 && (await p.locator('.mf-cmap .col').count()) >= 3);
  ok('J3 链头显示现状 → 目标与 2030 达标基线', /达标概率/.test(await p.locator('.mf-chainhd').innerText()));
  await p.locator('.mf-cmap .nd', { hasText: '存储芯片' }).first().click(); await settle();
  ok('J4 节点卡：省内企业、已有项目、推演环节', /推演环节/.test(await p.locator('.mf-nodecard').innerText()));
  await p.locator('[data-rn-new]').click(); await settle();
  await p.fill('#pjName', '宁波存储芯片先进封测产线');
  await p.locator('[data-rn-save]').click(); await settle();
  ok('J5 保存后进入设计清单，并给出链位势对比', (await p.locator('.mf-dlist .dsg').count()) === 1 && (await p.locator('.mf-pv').count()) === 1);
  await shot('J_design');
  if (LLM) {
    await p.locator('[data-rn-ideas="node"]').click();
    await p.waitForSelector('.mf-ideas .idea', { timeout: 180000 });
    ok('J6 大模型生成项目草案（含牵头、目标、理由）', (await p.locator('.mf-ideas .idea').count()) >= 1 && /牵头/.test(await p.locator('.mf-ideas .idea').first().innerText()));
    await shot('J_ideas');
    await p.locator('[data-rn-adopt="0"]').click(); await settle();
    ok('J7 采用草案后清单变为 2 个项目', (await p.locator('.mf-dlist .dsg').count()) === 2);
  }
  await p.locator('#rnStress').check(); await settle();
  await p.locator('[data-rn-go]').click();
  await skipToEnd();
  const d2 = await p.evaluate(() => ({ s: WLPRun.state.data.spec, r: WLPRun.state.data.result, o: WLPRun.state.data.origin }));
  ok('J8 压力测试：项目建成后才起冲击（start > 0），对照「没有本次项目」', d2.s.start > 0 && d2.r.counterfactual.label === '没有本次项目', JSON.stringify({ start: d2.s.start, cf: d2.r.counterfactual.label }));
  ok('J9 项目落成干预（本地供给 / 可替代度）并生效', d2.r.interventions.some((x) => x.source === 'project' && x.applied > 0));
  ok('J10 结果条显示 2030 达标概率与提升', /2030 达标/.test(await p.locator('.mf-result').innerText()));
  await shot('J_done');
  await p.locator('[data-rn-report]').click();
  await p.waitForFunction(() => WLPRun.state.data && WLPRun.state.data.report, null, { timeout: 60000 }); await settle();
  const secs = await p.evaluate(() => WLPRun.state.data.report.sections.map((s) => s.title));
  ok('J11 报告含「项目设计」「链位势」「传导规则」', secs.includes('项目设计') && secs.some((x) => x.startsWith('链位势')) && secs.some((x) => x.startsWith('传导规则')), secs.join('|'));
  await shot('J_report');

  ok('Z 页面无脚本错误', !errs.length, errs.slice(0, 3).join(' | '));
  await b.close();
  for (const [n, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n + (i && !c ? '  — ' + i : ''));
  const bad = res.filter((x) => !x[1]).length;
  console.log(`\n${res.length} 条，通过 ${res.length - bad}，失败 ${bad}　截图：${OUT}`);
  process.exit(bad ? 1 : 0);
})().catch((e) => { for (const [n, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n + (i && !c ? '  — ' + i : '')); console.error(e.message.split('\n')[0]); process.exit(2); });
