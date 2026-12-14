/* e2e_run.cjs —— 推演工作室（MiroFish 式）端到端：选起点 → 流水线逐步出现 → 逐期播放 → 暂停在某期点环节加干扰 → 续播 → 报告 */
const { chromium } = require('playwright-core');
const path = require('path'), os = require('os'), fs = require('fs');
const BASE = process.argv[2] || 'http://127.0.0.1:8780';
const EXE = process.env.CHROME || path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium_headless_shell-1217/chrome-headless-shell-mac-arm64/chrome-headless-shell');
const OUT = path.join(os.tmpdir(), 'wlp_e2e_run'); fs.mkdirSync(OUT, { recursive: true });
const res = []; const ok = (n, c, i) => res.push([n, !!c, i || '']);

(async () => {
  const b = await chromium.launch({ executablePath: EXE });
  const p = await b.newPage({ viewport: { width: 1560, height: 980 } });
  const errs = []; p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
  const settle = async () => { await p.waitForLoadState('networkidle'); await p.waitForTimeout(250); };
  const shot = (n) => p.screenshot({ path: path.join(OUT, n + '.png') });
  const st = () => p.evaluate(() => ({ step: WLPRun.state.step, reached: WLPRun.state.reached, t: WLPRun.state.t, playing: WLPRun.state.playing, frames: WLPRun.state.frames.length, logs: WLPRun.state.logs.length }));

  await p.goto(BASE + '/#run'); await settle();
  ok('H1 首页：全屏（侧栏隐藏）、四步流程、三类起点', await p.evaluate(() => document.body.classList.contains('mf-on')) && (await p.locator('.mf-flow > div').count()) === 4 && (await p.locator('[data-rn-htab]').count()) === 3);
  ok('H2 未选起点时「开始推演」不可点', await p.locator('[data-rn-go]').isDisabled());
  await p.locator('[data-rn-pick="EV-evc-demo-reducer-halt-001"]').click(); await settle();
  ok('H3 选中事件后按钮带上事件名', /开始推演：/.test(await p.locator('[data-rn-go]').innerText()));
  await shot('H_home');

  await p.locator('[data-rn-go]').click();
  // 流水线：01 → 02 → 03 逐步点亮
  await p.waitForFunction(() => WLPRun.state.reached >= 2, null, { timeout: 30000 });
  ok('P1 流水线：先到 02 世界搭建，控制台有日志', (await st()).logs >= 2);
  await shot('P1_build');
  await p.waitForFunction(() => WLPRun.state.reached >= 3 && WLPRun.state.t >= 2, null, { timeout: 30000 });
  const s1 = await st();
  ok('P2 进入 03 逐期推演并自动播放：期数推进、时间线逐期出现', s1.step === 3 && s1.t >= 2 && (await p.locator('.mf-frame').count()) >= 2, JSON.stringify(s1));
  ok('P3 图谱节点随期着色（左栏图谱有环节）', (await p.locator('#mfGraph [data-rn-node]').count()) >= 5);
  await shot('P3_playing');

  // 暂停 → 点环节 → 弹出详情 → 在当前期加冲击
  await p.locator('[data-rn-play]').click(); await p.waitForTimeout(300);
  const tPause = (await st()).t;
  ok('P4 暂停：状态变为已暂停', !(await st()).playing && /已暂停|推演完成/.test(await p.locator('#mfStatus').innerText()), 'T' + tPause);
  const node = await p.evaluate(() => WLPRun.state.data.result.hits[0].id);
  await p.locator(`#mfGraph [data-rn-node="${node}"]`).dispatchEvent('click');
  await p.waitForSelector('#mfPop.on', { timeout: 5000 });
  ok('P5 点环节弹出详情卡与干扰面板', /环节详情/.test(await p.locator('#mfPop').innerText()) && (await p.locator('[data-rn-iv="shock"]').count()) === 1);
  await shot('P5_popover');
  const before = await p.evaluate(() => WLPRun.state.data.result.summary.exposure);
  await p.fill('#pShock', '0.5'); await p.fill('#pDur', '3'); await p.fill('#pWhy', '又一家供应商停产');
  await p.locator('[data-rn-iv="shock"]').click();
  await p.waitForFunction((b0) => WLPRun.state.data.interventions.length === 1 && WLPRun.state.playing, before, { timeout: 30000 });
  const after = await p.evaluate(() => WLPRun.state.data.result.summary.exposure);
  ok('P6 加冲击后重算并从当前期续播，累计冲击上升', after > before && (await st()).t >= tPause - 1, `${before} → ${after}`);
  ok('P7 世界搭建卡的干预清单出现这次干扰', /又一家供应商停产/.test(await p.locator('#mfCard2').innerText()) || (await p.locator('#mfCard2 .sum').count()) === 1);

  // 跳到结尾 → 结果条 → 报告
  await p.locator('[data-rn-skip]').click(); await settle();
  ok('P8 跳到结尾：出现结果条（受影响环节 / 累计冲击 / 链降档）', (await p.locator('.mf-result').count()) === 1);
  await shot('P8_done');
  await p.locator('[data-rn-report]').click();
  await p.waitForSelector('.mf-doc h1', { timeout: 30000 }); await settle();
  ok('R1 报告：步骤到 4/4，左栏显示报告正文，右栏大纲', (await st()).step === 4 && (await p.locator('.mf-doc h1').count()) === 1 && (await p.locator('.mf-outline .o').count()) >= 8);
  await shot('R1_report');

  // 视图切换
  for (const m of ['graph', 'work', 'split']) { await p.locator(`[data-rn-mode="${m}"]`).click(); await settle(); }
  ok('V1 视图切换 图谱 / 工作台 / 双栏', await p.evaluate(() => document.querySelector('.mf-studio').classList.contains('mode-split')));

  // 回首页 → 历史可打开（回看）
  await p.locator('.mf-top [data-rn-home]').first().click(); await settle(); await shot('V2_home');
  ok('V2 历史列表有本次推演', (await p.locator('[data-rn-open]').count()) >= 1);
  await p.locator('[data-rn-open]').first().click(); await settle();
  ok('V3 打开历史推演：直接到结果，可回看', (await st()).frames > 3 && (await st()).t === (await p.evaluate(() => WLPRun.state.frames[WLPRun.state.frames.length - 1].t)));

  // 自定义冲击 + 主体
  await p.locator('.mf-top [data-rn-home]').first().click(); await settle();
  await p.locator('[data-rn-htab="hypothesis"]').click(); await settle();
  await p.fill('#rnQ', '减速器'); await p.waitForTimeout(500); await settle();
  await p.locator('[data-rn-pick]').first().click(); await settle();
  await p.locator('[data-rn-go]').click();
  await p.waitForFunction(() => WLPRun.state.reached >= 3, null, { timeout: 30000 });
  await p.locator('[data-rn-skip]').click(); await settle();
  const sw = await p.evaluate(() => WLPRun.state.data.result.swarm);
  ok('C1 自定义冲击起点 + 主体进场：有主体动作', !!sw && sw.actions.length > 0, sw ? `${sw.agents} 主体 ${sw.actions.length} 动作` : '');

  // 从事件详情进入
  await p.evaluate(() => { WLP.state.ev = { tier: 'all', type: '', q: '', sel: 'EV-evc-demo-reducer-halt-001' }; return WLP.go('events'); }); await settle();
  ok('E1 事件详情有「进入推演」', (await p.locator('[data-run-event]').count()) >= 1);
  await p.locator('[data-run-event]').first().click(); await settle();
  ok('E2 进入推演首页且已选中该事件', await p.evaluate(() => WLP.state.view === 'run' && WLPRun.state.home.pick === 'EV-evc-demo-reducer-halt-001'));

  ok('无页面错误', errs.length === 0, errs.slice(0, 3).join(' | '));
  await b.close();
  for (const [n, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n + (i ? '  — ' + i : ''));
  const bad = res.filter((r) => !r[1]).length;
  console.log(`\n${res.length} 条通过 ${res.length - bad}，失败 ${bad}　截图 ${OUT}`);
  process.exit(bad ? 1 : 0);
})().catch((e) => { for (const [n, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n + (i ? '  — ' + i : '')); console.error(e.message.split('\n')[0]); process.exit(2); });
