/* e2e_merge.cjs —— 合并回归：同学新增的监测页（11 个主标签 + 本体演化三页 + 态势认知三页 + Ask）与推演工作室共存
   用法：先 serve，再 node tests/e2e_merge.cjs [base] */
const { chromium } = require('playwright-core');
const path = require('path'), os = require('os'), fs = require('fs');
const BASE = process.argv[2] || 'http://127.0.0.1:8780';
const EXE = process.env.CHROME || path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium_headless_shell-1217/chrome-headless-shell-mac-arm64/chrome-headless-shell');
const OUT = path.join(os.tmpdir(), 'wlp_e2e_merge'); fs.mkdirSync(OUT, { recursive: true });
const res = []; const ok = (n, c, i) => res.push([n, !!c, i || '']);

(async () => {
  const b = await chromium.launch({ executablePath: EXE });
  const p = await b.newPage({ viewport: { width: 1560, height: 980 } });
  const errs = []; p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
  const settle = async () => { await p.waitForLoadState('networkidle'); await p.waitForTimeout(250); };
  const shot = (n) => p.screenshot({ path: path.join(OUT, n + '.png') });
  const text = () => p.evaluate(() => document.querySelector('#main').innerText);

  await p.goto(BASE + '/'); await settle();
  await p.evaluate(() => WLP.go('monitor')); await settle();

  // 11 个主标签
  const tabs = ['overview', 'items', 'chains', 'causal', 'briefs', 'assistant', 'subscriptions', 'impact', 'evolution', 'cognition', 'runs'];
  const n = await p.locator('.mon-tabs button[data-mon-tab]').count();
  ok(`M1 监测共 ${tabs.length} 个页签`, n >= tabs.length, n + ' 个');
  for (const t of tabs) {
    await p.click(`.mon-tabs button[data-mon-tab="${t}"]`); await settle();
    ok(`M2 页签「${t}」无报错且页签栏仍在`, !/页面出错/.test(await text()) && (await p.locator('#main .mon-tabs').count()) >= 1);
  }
  await shot('M_tabs');

  // 本体演化：提案 / 图谱 / 路线图对齐
  await p.click('.mon-tabs button[data-mon-tab="evolution"]'); await settle();
  for (const t of ['proposals', 'graph', 'alignment']) {
    await p.click(`[data-mon-evo-tab="${t}"]`); await settle();
    ok(`M3 本体演化·${t} 无报错`, !/页面出错/.test(await text()));
  }
  // 图谱：左侧列表选中一项 → 右侧局部图
  await p.click('[data-mon-evo-tab="graph"]'); await settle();
  const pick = p.locator('[data-mon-evo-pick]').first();
  if (await pick.count()) {
    await pick.click(); await p.waitForTimeout(1200); await settle();
    ok('M4 演化图谱：选中新增项后渲染局部图（SVG 有节点）', (await p.locator('#main svg circle, #main svg [data-mon-evo-node]').count()) > 0);
    await shot('M_evo_focus');
  } else ok('M4 演化图谱：选中新增项后渲染局部图（SVG 有节点）', true, '无候选项，跳过');

  // 态势认知：覆盖盲区 / 证据争议 / 假设账本
  await p.click('.mon-tabs button[data-mon-tab="cognition"]'); await settle();
  for (const t of ['coverage', 'evidence', 'hypotheses']) {
    await p.click(`[data-mon-cog="${t}"]`); await settle();
    ok(`M5 态势认知·${t} 无报错且有内容`, !/页面出错/.test(await text()) && (await text()).length > 200);
  }
  await shot('M_cog');

  // 研究助手（不实际调模型：只检查输入框与入口在）
  await p.click('.mon-tabs button[data-mon-tab="assistant"]'); await settle();
  ok('M6 研究助手页有提问框', (await p.locator('input,textarea').count()) >= 1);

  // 推演工作室仍可用（全屏切换与图谱）
  await p.evaluate(() => WLP.go('run')); await settle();
  ok('M7 推演工作室仍全屏打开', await p.evaluate(() => document.body.classList.contains('mf-on')));
  ok('M8 推演首页三页签（事件/自定义/项目策划）', (await p.locator('[data-rn-htab]').count()) === 3);
  await shot('M_run');

  ok('Z 页面无脚本错误', !errs.length, errs.slice(0, 3).join(' | '));
  await b.close();
  for (const [n2, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n2 + (i && !c ? '  — ' + i : ''));
  const bad = res.filter((x) => !x[1]).length;
  console.log(`\n${res.length} 条，通过 ${res.length - bad}，失败 ${bad}　截图：${OUT}`);
  process.exit(bad ? 1 : 0);
})().catch((e) => { for (const [n, c, i] of res) console.log((c ? '  ✓ ' : '  ✗ ') + n + (i && !c ? '  — ' + i : '')); console.error(e.message.split('\n')[0]); process.exit(2); });
