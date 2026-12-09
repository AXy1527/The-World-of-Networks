"""test_platform.py —— 平台单元与等价性测试

  <python> tests/test_platform.py            （需先 `python -m wlp import`；等价性部分需要两个参考项目在同级目录）

三组：
  一、等价性（重写是否忠实）：推演引擎 vs 推演侧 JS 参考实现（经 world_bridge/bridge/simulate.cjs 调用，仅测试时用）；
      对象识别 vs 态势感知 NodeLinker；身份对照 vs world_bridge 构建结果
  二、独立性：平台源码不 import / require 任何参考项目
  三、行为：契约与摘要、拒绝用例、确定性、治理增量 = 全量、过期判定
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAW = ROOT.parent
sys.path.insert(0, str(ROOT))
from wlp.hub import scenario as SC  # noqa: E402
from wlp.hub import sim, store  # noqa: E402
from wlp.hub.ontology import governance  # noqa: E402
from wlp.platform import AT, Platform  # noqa: E402
from wlp.util import digest  # noqa: E402

NODE = '/Users/xuedaiba/.workbuddy/binaries/node/versions/22.22.2/bin/node'
RESULTS = []
INTENDED_DIFF = {'X0106'}   # 与 world_bridge 对照的有意差异（平票不消歧），见「等价性 · 身份对照」


def case(name):
    def deco(fn):
        try:
            r = fn()
            RESULTS.append((name, True, r or ''))
        except Exception as e:  # noqa: BLE001
            RESULTS.append((name, False, f'{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}'))
        return fn
    return deco


P = Platform()
W = P.W
# 测试从干净的事件库开始：清掉此前手工 / 测试接入的事件（平台接入的原文存 inbox）与保存的方案
if store.meta_get(P.con, 'needs_reset'):        # 三层架构前的旧库：运行时表已迁移，先复位
    P.reset()
P.con.execute('DELETE FROM inbox'); P.con.execute("DELETE FROM event WHERE source_key='platform.inbox'"); P.con.execute('DELETE FROM plan_record'); P.con.commit()
J = lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True)
REF_SIM = CLAW / 'world_bridge/bridge/simulate.cjs'
CASES = [('D0605', 'supply_cut', 0.75, 3, -1), ('D0604', 'supply_cut', 0.5, 6, -1), ('X0103', 'supply_cut', 0.9, 12, -1), ('D0603', 'capacity_expand', 0.6, 6, 1),
         ('X0303', 'demand_shift', 0.6, 6, 1), ('M0205', 'tech_substitution', 0.6, 8, 1), ('A0101', 'policy_support', 0.4, 9, 1), ('D0101', 'firm_migration', 0.7, 6, -1),
         ('X0201', 'supply_cut', 0.3, 2, -1), ('Q0101', 'supply_cut', 1.0, 24, -1)]


# ======================================================== 一、等价性
def _copy_db():
    """测试用临时库：中枢库 + 编排库一起复制（编排库与中枢库分开存放）"""
    from wlp.util import orch_path
    import sqlite3
    tmp = Path(tempfile.mkdtemp()) / 'w.db'
    # 库是 WAL 模式：最新写入可能还在 -wal 文件里，直接复制主文件会丢数据 → 用 SQLite backup 接口复制
    for src, dst in ((store.DB_PATH, tmp), (orch_path(store.DB_PATH), orch_path(tmp))):
        if Path(src).exists():
            a, b = sqlite3.connect(src), sqlite3.connect(dst)
            a.backup(b)
            a.close(); b.close()
    return tmp


@case('等价性 · 推演引擎：10 个情景（6 类引擎）与推演侧参考实现逐字段一致')
def _():
    if not REF_SIM.exists():
        return '跳过：参考实现不在'
    sys.path.insert(0, str(CLAW / 'world_bridge/bridge'))
    import outcome as OC
    subj = '杭州良质关节科技有限公司'
    X = OC.sim_inputs(subj)
    skipped = []
    for c in CASES:
        sc = dict(concept=c[0], engine=c[1], magnitude=c[2], duration=c[3], polarity=c[4])
        out = subprocess.run([NODE, str(REF_SIM)], input=json.dumps(dict(sc=sc, x=X)), capture_output=True, text=True)
        ref = json.loads(out.stdout)['result']
        mine = sim.run(W, sc, subj)
        for k in ('impact_count', 'max_peak', 'hits', 'roadmap_chains', 'roadmap_nodes', 'options'):
            assert J(ref[k]) == J(mine[k]), f'{c} 字段 {k} 不一致'
        # 本地暴露与建议依赖身份对照：对照有意差异的概念（X0106，见下一条）参与时只比不受其影响的行
        touched = {e['concept'] for e in ref['local_exposure']} & INTENDED_DIFF
        if not touched:
            for k in ('advice', 'local_exposure'):
                assert J(ref[k]) == J(mine[k]), f'{c} 字段 {k} 不一致'
        else:
            same = lambda xs: [J(e) for e in xs if e['concept'] not in INTENDED_DIFF]
            assert same(ref['local_exposure']) == same(mine['local_exposure']), f'{c} 本地暴露（不含 {touched}）不一致'
            skipped.append(c[0])
        for k in ('score', 'grade', 'recovery'):
            assert ref['resilience'][k] == mine['resilience'][k], f'{c} 韧性 {k}'
        assert [k['id'] for k in ref['resilience']['key_nodes']] == [k['id'] for k in mine['resilience']['key_nodes']]
        assert (ref['view']['nodes'], ref['view']['edges'], ref['view']['depth']) == (mine['view']['nodes'], mine['view']['edges'], mine['view']['depth'])
        assert abs(ref['view']['rho'] - mine['view']['rho']) < 1e-3, f"{c} 谱半径 {ref['view']['rho']} vs {mine['view']['rho']}"
    return f'{len(CASES)} 个情景；建议文字因对照有意差异未逐字比的：{skipped or "无"}'


@case('等价性 · 对象识别：100 条真实资讯与态势感知 NodeLinker 节点、得分、命中词、企业、主体判定全部一致')
def _():
    be = CLAW / 'zhilian-news-graph/backend'
    if not be.exists():
        return '跳过：参考实现不在'
    sys.path.insert(0, str(be))
    from app.news_graph_domain.node_linker import NodeLinker
    R, L = NodeLinker(), P.linker
    assert set(R._term_index) == set(L.term_index) and set(R._enterprise_index) == set(L.firm_index), '订阅词或企业索引不同'
    n = 0
    for a in P.events.sources['awareness.corpus'].records('test'):
        r, m = R.link(a['content'], title=a['title']), L.link(a['content'], a['title'])
        assert [(x.node_code, round(x.score, 6), x.terms) for x in r.nodes] == [(x['code'], round(x['score'], 6), x['terms']) for x in m['nodes']], a['title']
        assert [(x.enterprise_code, x.matched_text, x.mention) for x in r.enterprises] == [(x['code'], x['matched'], x['mention']) for x in m['enterprises']], a['title']
        n += 1
    return f'{n} 条资讯 · 订阅词 {len(L.term_index)} · 企业名 {len(L.firm_index)}'


@case('等价性 · 身份对照：概念 → 平台节点、概念 → 路线图节点与 world_bridge 构建结果一致')
def _():
    f = CLAW / 'world_bridge/data/crosswalk.json'
    if not f.exists():
        return '跳过'
    cw = json.loads(f.read_text(encoding='utf-8'))
    # 有意的差异：world_bridge 上下文消歧遇到两个 L3 邻居数相同时，按集合遍历顺序取一个（Python 字符串哈希随进程随机，结果不确定）；
    # 本平台规定平票不消歧。受影响的只有 X0106「AI加速卡」（邻居在 1.1.3 与 1.1.5 各 2 个）
    INTENDED = INTENDED_DIFF
    diff = [r['concept'] for r in cw['concepts'] if r['platform_node'] != W.concept_anchor.get(r['concept'], {}).get('node')]
    assert set(diff) <= INTENDED, diff
    assert W.concept_anchor['X0106']['note'] == '', '平票不应消歧'
    assert {k: sorted(v) for k, v in cw['concept_to_roadmap'].items()} == W.concept_roadmap
    return f"{cw['counts']['mapped']} 条概念对照；有意差异 {sorted(set(diff))}"


# ======================================================== 二、独立性
@case('独立性：平台源码不 import / require / 加载任何参考项目代码')
def _():
    bad = []
    py_bad = re.compile(r'^\s*(from|import)\s+(app|bridge|outcome|sense|scenario|build_lianjian_data|wse_baseline)\b|sys\.path\.(insert|append)|subprocess|runpy|exec\(')
    web_bad = re.compile(r'<script[^>]+src="\.\./|require\(|industrial_agentic_rag_web/js|zhilian-news-graph')
    for p in (ROOT / 'wlp').rglob('*.py'):
        for k, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            if py_bad.search(line):
                bad.append(f'{p.relative_to(ROOT)}:{k}: {line.strip()[:80]}')
    for p in list((ROOT / 'web').rglob('*.js')) + list((ROOT / 'web').rglob('*.html')):
        for k, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            if web_bad.search(line):
                bad.append(f'{p.relative_to(ROOT)}:{k}: {line.strip()[:80]}')
    assert not bad, bad
    return '参考项目只在 importer.py 中作为数据文件读取'


# ======================================================== 三、行为
@case('事件库：时间窗内 34 条进入本体（33 条资讯 + 1 个事件簇），其余 67 条留在原库；跨源查询 101 条；每条本体事件写明停在哪一步')
def _():
    r = P.run_corpus(AT)
    assert r['sweep']['members'] == 34 and r['signals'] == 34 and r['stage'].get('outcome', 0) >= 1, r
    rows = P.events.query('all')
    assert len(rows) == 101 and sum(1 for x in rows if x['tier'] == 'source') == 67
    assert all(x['tier'] == 'source' and P.events.window_start() > str(x['reported_at'])[:10] for x in rows if x['tier'] == 'source')
    for s in P.signals():
        sc = P.scenario_of(s['id'])
        assert sc and sc['signal_ref']['digest'] == s['digest']
        assert sc['readiness']['ready'] or sc['readiness']['blocking'], s['id']
        assert s['digest'] == digest(s) and sc['digest'] == digest(sc)
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    assert o['result']['impact_count'] == 9 and o['digest'] == digest(o)
    assert [c['chain'] + c['rating_after'] for c in o['result']['roadmap_chains'] if c['rating_drop']] == ['机器人一体化关节模组产业链较强']
    return r['sweep']


@case('事件库：原库只读——平台库里没有资讯 / 事件簇副本；读取有审计；原库文件摘要不因查询、纳入、退出而变')
def _():
    tabs = {r['name'] for r in P.con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not {'article', 'event_cluster'} & tabs, tabs
    src = P.events.sources['awareness.corpus']
    d0 = src.digest()
    old = next(x for x in P.events.query('source'))
    P.events.promote(old['store'], old['record_id'], AT)
    assert 'EV-' + old['record_id'] in P.events.members()
    P.events.demote('EV-' + old['record_id'])
    assert 'EV-' + old['record_id'] not in P.events.members() and src.digest() == d0
    assert P.con.execute('SELECT COUNT(*) c FROM source_access').fetchone()['c'] > 0


@case('事件库：时点前移，新近事件过窗退出本体；被推演结论引用的事件不退出；退回原时点恢复')
def _():
    r = P.events.sweep('2027-06-01T10:00:00+08:00', AT)
    mem = P.events.members()
    assert 'EV-evc-demo-reducer-halt-001' in mem, '被结论引用的事件不应退出'
    assert r['left'] >= 33 and r['members'] == 1, r
    try:
        P.events.demote('EV-evc-demo-reducer-halt-001')
        raise AssertionError('被引用的事件不应能退出')
    except ValueError:
        pass
    P.run_corpus(AT)
    assert len(P.events.members()) == 34


@case('跨源查询：对象画像同时给出本体事件与原库事件（4.22.106 智能机器人）')
def _():
    on, so = P.events.query('ontology', node='4.22.106'), P.events.query('source', node='4.22.106')
    assert on and so and all(x['tier'] == 'ontology' for x in on) and all(x['tier'] == 'source' for x in so)
    return f'本体 {len(on)} · 原库 {len(so)}'


@case('等价性 · 项目策划：104 条链 × 原清单，逐年评级、达标概率、2030 分布、敏感性、达标缺口与 plan_engine.js 一致')
def _():
    ref_js = CLAW / 'industrial_agentic_rag_web/js/plan_engine.js'
    if not ref_js.exists():
        return '跳过'
    from wlp.hub import plan as PL
    script = '''const vm=require('vm'),fs=require('fs');const ctx={console};ctx.globalThis=ctx;ctx.window=ctx;vm.createContext(ctx);
const R=process.argv[1];['data_plan','plan_engine'].forEach(f=>vm.runInContext(fs.readFileSync(R+f+'.js','utf8').replace(/window\\./g,'globalThis.'),ctx));
vm.runInContext(`const E=PlanEngine,D=PLAN_DATA;const out={};D.chains.forEach(c=>{const ps=D.projects.filter(p=>p.chain===c.name);const s=E.simulate({chains:[c]},ps);
const mc=E.monteCarlo({chains:[c]},ps,300);const se=E.sensitivity(c,ps,120);const sf=E.shortfall(c);
out[c.no]={y:['base',2027,2029,2030].map(y=>{const x=s.years[y].chains[c.name];return [x.rating,+x.score.toFixed(9),x.ratings,x.gaps]}),p:mc.pTarget[c.name],dist:mc.dist[c.name],
se:['基准','保守','乐观'].map(k=>[se[k].rating,se[k].hit,se[k].pTarget]),rob:se.robust,sf:[sf.reached,sf.steps,sf.nodes]}});console.log(JSON.stringify(out))`,ctx);'''
    ref = json.loads(subprocess.run([NODE, '-e', script, str(ref_js.parent) + '/'], capture_output=True, text=True).stdout)
    norm = lambda o: int(o) if isinstance(o, float) and o.is_integer() else [norm(x) for x in o] if isinstance(o, list) else {k: norm(v) for k, v in o.items()} if isinstance(o, dict) else o
    for no in W.chains:
        ch, ps = P.chain_doc(no), P.projects_of(no)
        sm, mc, se, sf = PL.simulate([ch], ps), PL.monte_carlo([ch], ps, 300), PL.sensitivity(ch, ps, 120), PL.shortfall(ch)
        Y = lambda y: sm['years'][y]['chains'][ch['name']]
        mine = dict(y=[[Y(y)['rating'], round(Y(y)['score'], 9), Y(y)['ratings'], Y(y)['gaps']] for y in ['base', 2027, 2029, 2030]], p=mc['p_target'][ch['name']], dist=mc['dist'][ch['name']],
                    se=[[se[k]['rating'], se[k]['hit'], se[k]['p_target']] for k in ('基准', '保守', '乐观')], rob=se['robust'], sf=[sf['reached'], sf['steps'], {str(k): v for k, v in sf['nodes'].items()}])
        assert J(norm(ref[str(no)])) == J(norm(mine)), f'链 {no} 不一致'
    return f'{len(W.chains)} 条链'


@case('项目策划：事件冲击叠加——减速器停产使关节模组链起点由领先降为较强，原清单 2029 年恢复领先；替换项目后评估变化')
def _():
    r0 = P.plan_evaluate(95)
    r1 = P.plan_evaluate(95, shock_outcome='OUT-evc-demo-reducer-halt-001')
    assert r0['years'][0]['rating'] == '领先' and r1['years'][0]['rating'] == '较强' and r1['years'][2]['rating'] == '领先', [y['rating'] for y in r1['years']]
    assert r1['shock']['nodes'] == {3: 2}
    none = P.plan_evaluate(95, project_ids=[], shock_outcome='OUT-evc-demo-reducer-halt-001')
    assert none['years'][-1]['rating'] == '较强' and none['p_target'] == 0
    fix = P.plan_evaluate(95, project_ids=[], custom=[dict(name='减速器招引', node=3, nature='招引', cat='制造', gen='当前主流')], shock_outcome='OUT-evc-demo-reducer-halt-001')
    assert fix['p_target'] > none['p_target'], fix['p_target']
    doc = P.plan_save(dict(chain_no=95, name='测试方案', project_ids=[], custom=[dict(name='减速器招引', node=3)], shock_outcome='OUT-evc-demo-reducer-halt-001', result=dict(p_target=fix['p_target'])))
    assert doc['digest'] == digest(doc)
    P.con.execute('DELETE FROM plan_record WHERE id=?', (doc['id'],)); P.con.commit()
    return f"冲击下：不行动 {none['p_target']} · 原清单 {r1['p_target']} · 只做一个招引项目 {fix['p_target']}"


@case('管线：同样输入两次运行，信号、情景、结论摘要逐字一致')
def _():
    d1 = {s['id']: s['digest'] for s in P.signals()}
    o1 = P.outcome('OUT-evc-demo-reducer-halt-001')['digest']
    P.run_corpus(AT)
    assert d1 == {s['id']: s['digest'] for s in P.signals()} and o1 == P.outcome('OUT-evc-demo-reducer-halt-001')['digest']


@case('感知：平台接入的事件直接进入本体（reason=ingest）；停产 + 明确时长落到对象、判为供给中断、参数从原文抽取')
def _():
    s = P.ingest_article(dict(id='t-servo', title='宁波某伺服电机厂火灾停产两个月', content='宁波一家机器人伺服电机工厂发生火灾，伺服电机产线停产，预计停产两个月。'), AT)
    sc = P.plan(s['id'], at=AT)
    assert P.events.members()[s['id']]['reason'] == 'ingest'
    assert s['object_binding']['status'] != 'unbound' and sc['mapping']['subtype'] == 'S1' and sc['params']['duration']['value'] == 2
    assert sc['readiness']['ready'], sc['readiness']['blocking']
    return f"{sc['anchor']['concept']} {sc['anchor']['concept_name']}"


@case('拒绝：不可推演类型、方向不明、算子缺失、缺参数各自给出原因且不进推演')
def _():
    for title, body, want in [('某公司完成B轮融资', '完成2亿元B轮融资。', '不可推演'), ('伺服电机产能变化', '伺服电机产能出现变化。', '方向需由动作词'),
                              ('精密减速器涨价', '精密减速器价格上涨。', '暂不可计算'), ('精密减速器停产', '精密减速器工厂停产。', '缺少持续期')]:
        s = P.ingest_article(dict(id='t-' + digest(dict(t=title))[:8], title=title, content=body), AT)
        sc = P.plan(s['id'], at=AT)
        assert not sc['readiness']['ready'] and any(want in b for b in sc['readiness']['blocking']), (title, sc['readiness']['blocking'])
        try:
            P.simulate_scenario(sc['id'], AT)
            raise AssertionError('未就绪的情景不应能推演：' + title)
        except ValueError:
            pass


@case('人工补参数：记为 manual / 假设，补齐后可推演')
def _():
    s = P.ingest_article(dict(id='t-reducer-nodur', title='精密减速器停产', content='精密减速器工厂停产。'), AT)
    sc = P.plan(s['id'], dict(duration=4), AT)
    assert sc['readiness']['ready'] and sc['params']['duration']['source'] == 'manual' and sc['knowledge_status'] == 'H'
    o = P.simulate_scenario(sc['id'], AT)
    assert o['result']['impact_count'] > 0


@case('治理：增量合入与全量重建得到同一对照（版本一致）；确认 / 驳回 / 撤销都改变或恢复版本')
def _():
    tmp = _copy_db()
    con = store.connect(tmp)
    v0 = store.crosswalk_version(con)
    tgt = lambda cid: con.execute("SELECT to_id FROM identity WHERE relation='concept_anchor' AND from_id=? AND rank=0", ('C:' + cid,)).fetchone()['to_id']
    a5, a3 = tgt('D0605'), tgt('D0603')
    governance.decide(con, 'concept_anchor', 'C:D0605', a5, 'confirmed')
    governance.decide(con, 'concept_anchor', 'C:D0603', a3, 'rejected')
    v1 = store.crosswalk_version(con)
    assert v1 != v0 and tgt('D0603') != a3
    governance.rebuild(con)
    assert store.crosswalk_version(con) == v1, '增量结果与全量重建不一致'
    governance.decide(con, 'concept_anchor', 'C:D0605', a5, None)
    governance.decide(con, 'concept_anchor', 'C:D0603', a3, None)
    assert store.crosswalk_version(con) == v0, '撤销后未恢复'
    con.close()
    return f'驳回 D0603 后生效对照 {a3} → 次优'


@case('过期：信号被复核、对照变化、引擎变化都会让结论过期；前提不变时有效')
def _():
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    assert P.staleness(o)['fresh']
    for k, v, why in (('premises', dict(o['premises'], crosswalk='x'), '身份对照'), ('premises', dict(o['premises'], engine_digest='x'), '引擎'),
                      ('signal_ref', dict(o['signal_ref'], digest='x'), '信号'), ('premises', dict(o['premises'], world='x'), '世界数据')):
        r = P.staleness(dict(o, **{k: v}))
        assert not r['fresh'] and any(why in x for x in r['reasons']), (why, r)


@case('中枢模型层：Schema 分区完整（事实 / 模型 / 假设）；函数登记全部指向平台真实函数；多主体动作全部映射到中枢行动目录；参数统一登记')
def _():
    from wlp.hub import model as HM
    from wlp.agents.swarm import rules as SR
    zones = {k: v.get('zone') for k, v in HM.schema()['object_types'].items()}
    assert set(zones.values()) == set(HM.ZONES) and None not in zones.values(), zones
    assert zones['Event'] == 'fact' and zones['Scenario'] == zones['SimRun'] == zones['Plan'] == 'hypothesis' and zones['EventType'] == 'model'
    assert HM.check_functions() == [], HM.check_functions()
    keys = {a['key'] for a in HM.actions(W)}
    for kind, acts in SR.ACTIONS.items():
        for a in acts:
            assert a in HM.schema()['actions']['agent_map'], f'动作 {a} 没有映射到中枢行动'
            m = HM.agent_action(a)
            assert m is None and a == 'wait' or m in keys, (a, m)
    ps = HM.params()
    assert all(set(v) >= {'value', 'label', 'source', 'calibrated', 'owner', 'status'} for v in ps.values())
    assert {'event_to_scenario', 'impact', 'swarm', 'plan'} <= {v['owner'] for v in ps.values()}
    assert not (ROOT / 'config/industry_event_ontology.yaml').exists(), '事件模型应已并入 world_schema'
    return f"{len(zones)} 类对象 · {len(HM.functions())} 个函数 · {len(keys)} 类行动 · {len(ps)} 个参数（已校准 {sum(v['calibrated'] for v in ps.values())}）"


@case('中枢分区：库里每张表都登记了所属层；假设区写入事实区被拒绝；事件属性与 concerns 在事实区，识别过程在事件智能体记忆；信号可由两者逐字重组')
def _():
    main = {r['name'] for r in P.con.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    orch = {r['name'] for r in P.con.execute("SELECT name FROM orch.sqlite_master WHERE type='table'")}
    tabs = main | orch
    tabs -= {'sqlite_sequence'}                      # SQLite 系统表
    assert all(store.zone_of(t) for t in tabs), f'未登记分区的表：{[t for t in tabs if not store.zone_of(t)]}'
    assert orch == set(store.ZONES['agents']) and not main & orch, f'编排层应在独立的 orchestration 库：main∩orch={main & orch}'
    assert not {'signal', 'outcome', 'finding', 'onto_event', 'swarm_sim'} & tabs, '旧运行时表应已迁移'
    for sql in ("UPDATE identity SET status='x' WHERE 0", 'DELETE FROM event WHERE 0', "INSERT INTO concept(id) VALUES('x')"):
        try:
            P.hyp(sql)
            raise AssertionError('假设区写事实区应被拒绝：' + sql)
        except store.ZoneViolation:
            pass
    P.hyp('DELETE FROM plan_record WHERE 0')          # 假设区自己的表可以写
    from wlp.agents.event_agent import perceive as PC
    e = P.events.get('EV-evc-demo-reducer-halt-001')
    assert e['type'] and e['evidence'] and e['admission'] == 'recent'
    cs = P.events.concerns(e['id'])
    assert any(c['target_type'] == 'IndustryNode' for c in cs) and any(c['target_type'] == 'Enterprise' for c in cs)
    cols = {r[1] for r in P.con.execute('PRAGMA table_info(event)')} | {r[1] for r in P.con.execute('PRAGMA table_info(event_concern)')}
    assert not {'score', 'terms', 'node_codes'} & cols, '识别过程不应进中枢'
    rec = P.base.get('awareness.clusters', 'evc-demo-reducer-halt-001')
    direct = P.event_agent.perceive('awareness.clusters', rec, e['admitted_at'])
    assert direct == P.signal(e['id']), '中枢事件 + 智能体记忆重组的信号应与感知直接产出逐字一致'
    return f"{len(tabs)} 张表（中枢库 {len(main)} · 编排库 {len(orch)}）：" + ' · '.join(f"{z} {sum(1 for t in tabs if store.zone_of(t) == z)}" for z in store.ZONES)


@case('本体：事件词表 24 类在产业事件本体中全部有定义；simulable 取值是字符串')
def _():
    from wlp.util import load_yaml
    vocab = {t['canonical'] for t in load_yaml('event_types.yaml')['types']}
    onto = {t['awareness_type'] for t in SC.ontology()['types']}
    assert vocab == onto and len(vocab) == 24, (vocab ^ onto)


# ======================================================== 四、大模型（用假模型，不发网络请求）
def _stub_factory():
    """按 purpose 返回预设应答；记录收到的请求"""
    seen = []

    def stub(body):
        seen.append(body)
        msgs = body['messages']
        sysm, u = msgs[0]['content'], msgs[-1]['content']
        if '产业事件分析员' in sysm:
            if '减速器' in u and '停产' in u:
                d = {"event_type": {"value": "产能变化", "quote": "精密减速器工厂停产"}, "direction": {"value": "supply_cut", "quote": "工厂停产"},
                     "concept": {"value": "D0605", "quote": "精密减速器"}, "magnitude": {"value": 0.9, "quote": "全面停产"},     # 引用编造：应被丢弃
                     "duration": {"value": 4, "quote": "预计四个月恢复"}, "rationale": "停产使减速器供给中断"}
            else:
                d = {"event_type": {"value": "其他", "quote": "某"}, "direction": {"value": "none", "quote": "某"}, "rationale": "无关"}
            return {"choices": [{"message": {"content": json.dumps(d, ensure_ascii=False)}}]}
        if '风险研判员' in sysm:
            return {"choices": [{"message": {"content": json.dumps({"headline": "减速器停产会传到关节模组和整机", "points": [{"text": "关节模组最先受影响", "refs": ["F4"]}, {"text": "编造的要点", "refs": ["F99"]}],
                                                                    "watch": ["减速器交期"], "caveat": "推断"}, ensure_ascii=False)}}]}
        if '态势分析员' in sysm:
            return {"choices": [{"message": {"content": json.dumps({"title": "本周机器人链态势", "points": [{"text": "减速器停产值得关注 [E1]", "refs": []}, {"text": "无依据", "refs": []}], "next": ["补参数"]}, ensure_ascii=False)}}]}
        if '项目策划智能体' in sysm:
            n_tool = sum(1 for m in msgs if m['role'] == 'tool')
            if n_tool == 0:
                return {"choices": [{"message": {"content": "", "tool_calls": [{"id": "a", "type": "function", "function": {"name": "get_chain", "arguments": "{}"}},
                                                                                 {"id": "b", "type": "function", "function": {"name": "get_shock", "arguments": "{}"}}]}}]}
            if n_tool == 2:
                return {"choices": [{"message": {"content": "", "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "evaluate_plan", "arguments": json.dumps({"name": "不做项目", "keep": []}, ensure_ascii=False)}},
                    {"id": "d", "type": "function", "function": {"name": "evaluate_plan", "arguments": json.dumps({"name": "减速器招引", "keep": [], "add": [{"name": "减速器招引", "node": 3, "nature": "招引", "cat": "制造", "gen": "当前主流"}]}, ensure_ascii=False)}}]}}]}
            return {"choices": [{"message": {"content": json.dumps({"summary": "只做减速器招引即可大概率达标（90%）", "plans": [{"name": "减速器招引", "p_target": 0.99, "keep": [], "add": []}, {"name": "没评估的方案", "p_target": 0.5}],
                                                                    "recommend": "减速器招引", "risks": ["招引落地时间"]}, ensure_ascii=False)}}]}
        raise AssertionError('未预期的调用')
    return stub, seen


@case('大模型 · 未配置：平台照常按规则运行，接口 503 且说明如何配置；情景里没有 llm 字段')
def _():
    from wlp.agents.llm import Client
    assert not P.llm.available or True
    c = Client(None)
    c.cfg['api_key'] = ''
    assert not c.available and not c.enabled('extract')
    sc = P.scenario_of('EV-evc-demo-reducer-halt-001')
    if not P.llm.available:
        assert sc['llm'] is None
    from wlp.api import App, LLMUnavailable
    if not P.llm.available:
        try:
            App(P).llm_brief({})
            raise AssertionError('应返回未配置')
        except LLMUnavailable as e:
            assert 'LLM_API_KEY' in str(e)


@case('大模型 · 事件抽取：引用对不上原文的字段被丢弃；规则抽不到的方向、强度、持续期由模型补上；规则已有的动作词方向不被覆盖；结果缓存')
def _():
    from wlp.agents.llm import Client
    tmp = _copy_db()
    Q = Platform(tmp)
    stub, seen = _stub_factory()
    Q.llm = Client(Q.con, stub)
    s = Q.ingest_article(dict(id='t-llm-ex', title='精密减速器停产', content='某精密减速器工厂停产，预计四个月恢复。'), AT)
    sc = Q.plan(s['id'], at=AT)
    L = sc['llm']
    assert 'magnitude' not in L['fields'] and any('magnitude' in x for x in L['dropped']), L
    assert sc['params']['magnitude']['source'] == 'default'          # 模型强度被丢弃，仍用本体默认
    assert sc['mapping']['subtype'] == 'S1' and sc['mapping']['subtype_source'] == 'direction_cue'
    assert sc['anchor']['concept'] == 'D0605' and sc['readiness']['ready']
    n = len(seen)
    Q.plan(s['id'], at=AT)
    assert len(seen) == n, '第二次应命中缓存'
    # 规则抽不到强度时（原文无「停产」等词）由模型补：用有效引用的应答直接喂给情景构造
    from wlp.hub import scenario as SC2
    sig = Q.ingest_article(dict(id='t-llm-ex3', title='精密减速器供应紧张', content='精密减速器供应紧张，交期拉长至半年，预计供货减少三成。'), AT)
    L3 = dict(model='stub', event_type=dict(value='产能变化', quote='供应紧张'), direction=dict(value='capacity_cut', quote='供货减少三成'), subtype='S3', magnitude=dict(value=0.3, quote='供货减少三成'),
              duration=dict(value=6, quote='交期拉长至半年'), concept=dict(value='D0605', quote='精密减速器'))
    sc3 = SC2.build(Q.W, sig, AT, None, L3)
    assert sc3['params']['magnitude'] == dict(value=0.3, source='llm', status='I', basis='大模型据原文「供货减少三成」') and sc3['params']['duration']['source'] == 'llm'
    assert sc3['mapping']['type'] == '产能变化' and sc3['mapping']['type_source'] == 'llm', sc3['mapping']   # 规则归为「其他」，模型给出可推演类型
    assert sc3['mapping']['subtype_source'] == 'llm' and sc3['readiness']['ready'], sc3['readiness']
    return f"丢弃 {L['dropped']}"


@case('大模型 · 研判解读与态势简报：只保留引用了有效事实编号的要点')
def _():
    from wlp.agents.llm import Client
    from wlp.agents import brief as BR
    stub, _ = _stub_factory()
    c = Client(None, stub)
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    x = BR.explain(c, o, '减速器停产')
    assert [p['refs'] for p in x['points']] == [['F4']] and x['facts'][3]['id'] == 'F4'
    rows = P.events.query('ontology')
    b = BR.brief(c, rows, [], '全部')
    assert len(b['points']) == 1 and b['points'][0]['refs'] == ['E1'] and b['points'][0]['targets'] == [rows[0]['id']]


@case('大模型 · 策划智能体：工具调用读链与冲击、引擎评估两套方案；模型写错的概率以引擎为准，未评估方案和对不上的百分数被标出')
def _():
    from wlp.agents.llm import Client
    from wlp.agents import planner as PA
    stub, _ = _stub_factory()
    r = PA.run(P, Client(None, stub), 95, 'OUT-evc-demo-reducer-halt-001')
    assert [s['tool'] for s in r['steps']] == ['get_chain', 'get_shock', 'evaluate_plan', 'evaluate_plan']
    ev = {e['name']: e for e in r['evaluated']}
    assert ev['不做项目']['p_target'] == 0 and ev['减速器招引']['p_target'] > 0.5
    pl = {p['name']: p for p in r['result']['plans']}
    assert pl['减速器招引']['p_target'] == ev['减速器招引']['p_target'] and pl['没评估的方案']['engine'] is None
    assert any('不一致' in c for c in r['checks']) and any('没有经过引擎评估' in c for c in r['checks']) and any('90%' in c for c in r['checks'])
    return f"引擎：减速器招引 {ev['减速器招引']['p_target']}；核对 {len(r['checks'])} 条"


# ======================================================== 五、多主体推演（参考 MiroFish 五步流水线）
def _swarm_tmp():
    from wlp.agents.swarm.manager import SwarmManager
    tmp = _copy_db()
    Q = Platform(tmp)
    return Q, SwarmManager(Q)


@case('多主体 · 环境：主体来自企业产品表真实挂接（事件主体 / 替代供给方 / 下游 / 政府），数值属性由数据算出，可复现')
def _():
    from wlp.agents.swarm import env as EN
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    e1, e2 = EN.build(W, o), EN.build(W, o)
    assert e1['digest'] == e2['digest'], '同一结论两次搭建应一致'
    roles = {a['role'] for a in e1['agents']}
    assert roles == {'subject', 'alt_supplier', 'downstream', 'government'}, roles
    subj = next(a for a in e1['agents'] if a['role'] == 'subject')
    assert '良质' in subj['name'] and subj['code'] in W.enterprises
    for a in e1['agents']:
        if a['kind'] == 'enterprise':
            assert a['code'] in W.enterprises and W.enterprises[a['code']]['province'] == '浙江省'
            assert 0 <= a['capacity_share'] <= 1
    return f"{len(e1['agents'])} 个主体"


@case('多主体 · 时机口径：下游切换供应商时滞 = 影响推演 IOPE 切换周期；政府政策滞后 = IOPE 政策窗口')
def _():
    from wlp.agents.swarm import env as EN, rules as SR
    from wlp.hub.sim import engine as E, network as N, net_of
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    env = EN.build(W, o)
    a = next(x for x in env['agents'] if x['role'] == 'downstream')
    vn = N.derive_view(net_of(W), o['request']['concept'], 'supply_cut')['net']
    ins = [e for _, e in vn.up.get(a['concept'], []) if N.edge_in_rels(e, ['supplies', 'dependsOn', 'bottleneck'])]
    assert a['switch_lag'] == max(1, E.switch_period(sum(e.substitutability for e in ins) / len(ins)))
    pol = next(x for x in o['options'] if x['id'] == 'policy')
    assert str(SR.P('gov.policy.lag')) in pol['reason'], pol['reason']


@case('多主体 · 规则推演：确定可复现；动作改变主体承受的冲击（低于不行动基线）；库存只缓冲企业自身、不放大到环节')
def _():
    from wlp.agents.swarm import env as EN, runner as RN, analysis as AN
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    env = EN.build(W, o)
    r1, r2, b = RN.run(W, env), RN.run(W, env), RN.baseline(W, env)
    assert J(r1) == J(r2)
    S = AN.summarize(W, env, r1, b)
    assert 0 < S['exposure_run'] < S['exposure_base'], S
    assert S['node_peak_run'] <= S['node_peak_base'] + 1e-9
    assert all(x['decided_by'] == 'rule' for x in r1['actions'])
    inv = next(x for x in r1['actions'] if x['action'] == 'draw_inventory')
    assert '只缓冲本企业' in inv['effect']
    return f"动作 {S['actions']}，省内主体累计冲击降低 {round(S['exposure_cut'] * 100, 1)}%"


@case('多主体 · 上帝视角注入：第 1 期起停产延长到 16 期 → 推演期数随之延长，不行动基线冲击变大，出现切换供应商与扶持政策等中长期动作')
def _():
    from wlp.agents.swarm import env as EN, runner as RN, analysis as AN
    o = P.outcome('OUT-evc-demo-reducer-halt-001')
    e0 = EN.build(W, o)
    e1 = json.loads(json.dumps(e0))
    e1['config']['injections'] = [dict(period=1, kind='duration', value=16)]
    S0 = AN.summarize(W, e0, RN.run(W, e0), RN.baseline(W, e0))
    S1 = AN.summarize(W, e1, RN.run(W, e1), RN.baseline(W, e1))
    assert S1['exposure_base'] > S0['exposure_base']
    assert S1['by_action'].get('switch_supplier', 0) + S1['by_action'].get('issue_policy', 0) > S0['by_action'].get('switch_supplier', 0) + S0['by_action'].get('issue_policy', 0), (S0['by_action'], S1['by_action'])
    return f"切换+政策：{S0['by_action'].get('switch_supplier', 0) + S0['by_action'].get('issue_policy', 0)} → {S1['by_action'].get('switch_supplier', 0) + S1['by_action'].get('issue_policy', 0)}"


@case('多主体 · 大模型决策：动作集外 / 已做过的选项退回规则并标 decided_by=rule；模型失败时整期退回规则')
def _():
    from wlp.agents.llm import Client
    from wlp.agents.swarm import env as EN, runner as RN, agents as AG

    def stub(body):
        rows = json.loads(body['messages'][-1]['content'].split('活跃主体：', 1)[1])
        out = [dict(agent=r['agent'], action=('switch_supplier' if 'switch_supplier' in r['actions'] else 'fly_to_moon'), reason='模型') for r in rows]
        return {"choices": [{"message": {"content": json.dumps({"decisions": out}, ensure_ascii=False)}}]}
    env = EN.build(W, P.outcome('OUT-evc-demo-reducer-halt-001'))
    pol = AG.LLMPolicy(Client(None, stub))
    r = RN.run(W, env, pol)
    by = {x['decided_by'] for x in r['actions']}
    assert by == {'llm', 'rule'}, by
    assert all(x['action'] in ('switch_supplier',) for x in r['actions'] if x['decided_by'] == 'llm')
    assert pol.invalid > 0

    def boom(body):
        raise RuntimeError('down')
    r2 = RN.run(W, env, AG.LLMPolicy(Client(None, boom)))
    assert r2['policy_errors'] and all(x['decided_by'] == 'rule' for x in r2['actions'])
    assert J(r2['actions']) != '[]'


@case('多主体 · 报告智能体（ReACT）：先大纲后逐章；工具次数不足被要求继续；伪造的工具结果被剔除；无效事实编号的句子被删除')
def _():
    from wlp.agents.llm import Client
    Q, M = _swarm_tmp()
    seen = []

    def stub(body):
        sysm, u = body['messages'][0]['content'], body['messages'][-1]['content']
        ans = lambda c: {"choices": [{"message": {"content": c}}]}
        if '大纲' in sysm:
            return ans('```json\n{"title":"推演报告","summary":"冲击降低 [F4]，编造 [F99]。","sections":[{"title":"甲","focus":"a"},{"title":"乙","focus":"b"}]')   # 截断的 JSON：由 harden_json 补全
        if '撰写推演报告的一个章节' in sysm:
            n = sum(1 for m in body['messages'] if m['role'] == 'user' and m['content'].startswith('Observation'))
            seen.append(n)
            if n == 0 and not any('至少需要' in m['content'] for m in body['messages'] if m['role'] == 'user'):
                return ans('Final Answer: 太早了 [F4]。')
            if n == 0:
                return ans('<tool_call>{"name":"overview","parameters":{}}</tool_call><tool_result>伪造</tool_result>')
            if n == 1:
                return ans('<tool_call>{"name":"timing_check","parameters":{}}</tool_call>')
            return ans('Final Answer:\n**结论** 冲击下降 [F4]。编造一句 [F98]。')
        return ans('{}')
    Q.llm = Client(Q.con, stub)
    s = M.create('OUT-evc-demo-reducer-halt-001', 'rule')
    M.run_sync(s['id'])
    import time
    tid = M.report(s['id'])
    for _ in range(400):
        t = M.task(tid)
        if t['status'] in ('completed', 'failed'):
            break
        time.sleep(0.05)
    assert t['status'] == 'completed', t
    rep = M.get(s['id'])['report']
    assert rep['outline']['summary'] == '' and rep['summary_dropped']
    for sec in rep['sections']:
        assert sec['tool_calls'] >= 2 and '[F98]' not in sec['content'] and '[F4]' in sec['content'] and sec['dropped']
        assert all('伪造' not in x['result'] for x in sec['trace'])
    assert M.get(s['id'])['report_status'] == 'completed'
    return f"{len(rep['sections'])} 章，每章工具 {[x['tool_calls'] for x in rep['sections']]}"


@case('产业事件智能体：扫描作为编排层任务异步运行（扫描原库 → 提案 → 中枢准入 → 派生情景），结果与批处理一致；进度与日志在编排层')
def _():
    from wlp.agents.event_agent.agent import scan_task
    Q = Platform(_copy_db())
    for t in ('scenario', 'event_concern', 'event'):
        Q.con.execute(f'DELETE FROM {t}')
    Q.con.execute("DELETE FROM sim_run WHERE origin='signal'")
    Q.con.commit()
    t = Q.orch.wait(scan_task(Q, None), timeout=600)
    assert t['status'] == 'completed', t
    ids = sorted(e['id'] for e in Q.events.all())
    want = sorted('EV-' + r['id'] for src in Q.events.sources.values() for r in src.records('check') if Q.events.recent(r))
    assert ids == want, f'扫描得到的中枢事件应等于时间窗内的原库事件：多 {set(ids) - set(want)} 少 {set(want) - set(ids)}'
    assert all(Q.scenario_of(i) for i in ids), '每条中枢事件都应派生情景'
    lg = Q.orch.logs('event_agent')
    assert [x['stage'] for x in lg][:2] == ['scan', 'admit'] and lg[-1]['stage'] == 'findings'
    r = t['result']
    return f"中枢事件 {r['sweep']['members']} · 新派生情景 {r['new_scenarios']} · 新推演 {r['new_outcomes']} · 日志 {len(lg)} 条"


@case('编排层 · 工作流：从一条事件跑「情景 → 影响推演 → 多主体推演 → 策划叠加」，每一步产物都是中枢对象且相互引用；日志按步骤记录')
def _():
    from wlp.agents.workflow import Workflows
    from wlp.agents.swarm.manager import SwarmManager
    Q = Platform(_copy_db())
    W = Workflows(Q, SwarmManager(Q))
    w = W.start('EV-evc-demo-reducer-halt-001', sync=True)
    st = W.get(w['id'])['state']
    pr = st['products']
    assert set(pr) == {'scenario', 'impact', 'swarm', 'plan'}, st
    o = Q.outcome(pr['impact'])
    assert o['scenario_ref']['id'] == pr['scenario']
    sr = json.loads(Q.con.execute('SELECT doc FROM sim_run WHERE id=?', (pr['swarm'],)).fetchone()['doc'])
    assert sr['evaluates'] == pr['impact'] and sr['took_action']
    plans = {p['id']: p for p in Q.plans()}
    assert pr['plan'] and all(plans[i]['shock_outcome'] == pr['impact'] for i in pr['plan'])
    row = st['plan_rows'][0]
    assert row['p_target']['with_projects'] >= row['p_target']['no_action']
    steps = [x['agent'] for x in W.get(w['id'])['logs']]
    assert steps.index('scenario') < steps.index('impact') < steps.index('swarm') < steps.index('plan')
    return f"{pr['scenario']} → {pr['impact']} → {pr['swarm']} → {len(pr['plan'])} 个方案；{row['chain']} 达标概率 原清单 {round(row['p_target']['with_projects'] * 100)}% / 不行动 {round(row['p_target']['no_action'] * 100)}%"


@case('平台数据适配：快照按平台字段读节点/供应关系/企业；企业按 L4 上朔；无平台密钥时 auto 走快照')
def _():
    from wlp.base import ichainworld as IC
    src = IC.SnapshotSource(IC.settings())
    n = src.node('4.22.106.5')
    assert n and n['node_name'] and int(n['level']) <= 4, n
    assert src.l4_of('4.22.106.5.1') == '4.22.106.5', 'L5 编码应上朔到 L4'
    down = src.demands_of('4.22.106.5')
    assert down and all(r['supplier_node'] == '4.22.106.5' for r in down)
    assert down[0]['relation_id'].startswith(('RAW:', 'PART:', 'EQUIP:', 'SERV:'))
    firms = src.companies_at('4.22.106.5')
    assert firms and all(f.get('company_name') and f.get('products') for f in firms), '企业应挂在 L4 节点上'
    e = src.neighbors('4.22.106.5', 'downstream')[0]
    assert e[1]['dependency'] > 0 and e[1]['lead_time'] >= 1 and e[1]['knowledge'] == 'H'
    auto = IC.open_source(dict(IC.settings(), api_key=''))
    assert auto.kind == 'snapshot'
    return f"{src.stats()['nodes']} 节点 · {src.stats()['supply_relations']} 条供应关系 · {len(firms)} 家企业挂在 4.22.106.5"


@case('平台数据适配：API 模式按平台接口取数（对象检索 / 关系遍历），字段与快照一致')
def _():
    from wlp.base import ichainworld as IC
    seen = []
    def transport(method, path, params, body):
        seen.append((method, path, (body or {}).get('where') or params.get('link')))
        if path.endswith('/chain_node/search'):
            return dict(rows=[dict(node_code='4.22.106.5', node_name='机器人精密减速部件', level=4)])
        if path.endswith('/chain_node/related'):
            return dict(rows=[dict(node_code='4.22.106.6')])
        if path.endswith('/product/search'):
            return dict(rows=[dict(company_id='C1'), dict(company_id='C1'), dict(company_id='C2')])
        if path.endswith('/company/search'):
            return dict(rows=[dict(company_id='C1', company_name='甲公司', province='浙江省'), dict(company_id='C2', company_name='乙公司')])
        if path.endswith('/api/me/scope'):
            return dict(release_tag='r2026.12')
        return dict(rows=[])
    src = IC.ApiSource(dict(IC.settings(), api_key='cn_test', mode='api'), transport)
    assert src.node('4.22.106.5')['node_name'] == '机器人精密减速部件'
    d = src.demands_of('4.22.106.5')
    assert d and d[0]['demand_node'] == '4.22.106.6' and d[0]['supply_type'] in ('RAW', 'PART', 'EQUIP', 'SERV')
    firms = src.companies_at('4.22.106.5')
    assert firms[0]['company_id'] == 'C1' and firms[0]['products'] == 2
    assert src.version() == 'api:r2026.12'
    assert any(x[1].endswith('/chain_node/related') and x[2] == 'part_supply' for x in seen)
    return f"{len(seen)} 次平台调用 · version {src.version()}"


@case('逐期扩展推演：不注入、不设预算时与「先取全子图再一次性算」逐数一致；邻居按需取、每节点只取一次')
def _():
    from wlp.base import ichainworld as IC
    from wlp.hub.sim import expanding as X
    for src_code in ('4.22.106.5', '4.22.106.4'):
        a = X.run(src_code, 0.75, IC.SnapshotSource(IC.settings()), periods=24, budget=10 ** 6, max_nodes=10 ** 6)
        b = X.reference_full(src_code, 0.75, IC.SnapshotSource(IC.settings()))
        ka = {h['id']: h['peak'] for h in a['hits']}
        kb = {h['id']: h['peak'] for h in b['hits']}
        assert ka == kb, (src_code, {k: (ka.get(k), kb.get(k)) for k in set(ka) | set(kb) if ka.get(k) != kb.get(k)})
        src_one = IC.SnapshotSource(IC.settings())
        first = X.run(src_code, 0.75, src_one, periods=24, budget=10 ** 6, max_nodes=10 ** 6)
        c1 = src_one.calls
        X.run(src_code, 0.75, src_one, periods=24, budget=10 ** 6, max_nodes=10 ** 6)
        assert src_one.calls == c1, '同一节点在一次会话内只取一次（缓存）'
        assert c1 <= len(first['expanded']) + len(first['nodes']), (c1, len(first['expanded']), len(first['nodes']))
    # 预算：每期最多展开 1 个前沿 → 图更小，且未展开的记在 rounds.skipped
    small = X.run('4.22.106.4', 0.75, IC.SnapshotSource(IC.settings()), periods=24, budget=1)
    full = X.run('4.22.106.4', 0.75, IC.SnapshotSource(IC.settings()), periods=24, budget=10 ** 6)
    assert len(small['nodes']) <= len(full['nodes'])
    assert small['premises']['budget'] == 1
    return f"节点 {len(full['nodes'])}（全量）/ {len(small['nodes'])}（每期 1 个）；取数 {full['calls']} 次"


@case('逐期扩展推演：态势事件按期注入 → 相关环节进图并追加冲击；节点进图时才取该节点的企业')
def _():
    from wlp.base import ichainworld as IC
    from wlp.hub.sim import expanding as X
    base = X.run('4.22.106.5', 0.6, IC.SnapshotSource(IC.settings()), periods=12)
    inj = X.run('4.22.106.5', 0.6, IC.SnapshotSource(IC.settings()), periods=12,
                events=[dict(at=0, node='4.22.106.8', kind='shock', value=0.7, why='态势感知：又一处停产', event_id='EV-x')])
    assert len(inj['nodes']) > len(base['nodes']), '注入的环节应进图'
    assert any(n['code'] == '4.22.106.8' and n['why'].startswith('态势注入') for n in inj['nodes'])
    assert inj['extra_shocks'] and inj['extra_shocks'][0]['value'] == 0.7
    assert max(h['peak'] for h in inj['hits']) >= max(h['peak'] for h in base['hits'])
    Q = Platform(_copy_db())
    exp = Q.expand('EV-evc-demo-reducer-halt-001')
    assert exp['nodes'] and exp['nodes'][0]['companies'] is not None, '企业随节点进场'
    assert exp['platform']['kind'] in ('snapshot', 'api') and exp['platform']['version']
    return f"注入后 {len(inj['nodes'])} 个环节（原 {len(base['nodes'])}）；{len(Q.expand('EV-evc-demo-reducer-halt-001')['nodes'])} 个环节带企业"


@case('中枢假设区：多主体推演完成后结果摘要写入 sim_run（kind=swarm），评估的影响推演、采取的行动（映射到中枢行动类型）可追溯；逐期日志留在编排层')
def _():
    Q, M = _swarm_tmp()
    s = M.run_sync(M.create('OUT-evc-demo-reducer-halt-001', 'rule')['id'])
    r = Q.con.execute("SELECT * FROM sim_run WHERE id=?", (s['id'],)).fetchone()
    assert r and r['kind'] == 'swarm' and r['parent_id'] == 'OUT-evc-demo-reducer-halt-001'
    d = json.loads(r['doc'])
    from wlp.hub import model as HM
    keys = {a['key'] for a in HM.actions(Q.W)}
    assert d['took_action'] and all(t['action'] in keys for t in d['took_action'])
    assert d['summary']['exposure_cut'] == s['summary']['exposure_cut'] and 'run' not in d and 'env' not in d
    assert Q.con.execute('SELECT COUNT(*) c FROM ag_log WHERE ref=?', (s['id'],)).fetchone()['c'] > 0
    return f"{len(d['took_action'])} 个行动 → " + '、'.join(sorted({t['action'] for t in d['took_action']}))


@case('多主体 · 生命周期：状态机 created→ready→completed；任务进度可轮询；日志增量；结论变化后推演标为过期；reset 清掉推演')
def _():
    Q, M = _swarm_tmp()
    s = M.create('OUT-evc-demo-reducer-halt-001', 'rule')
    assert s['status'] == 'created'
    s = M.run_sync(s['id'])
    assert s['status'] == 'completed' and s['summary']['actions'] > 0
    lg = M.logs(s['id'])
    assert lg and M.logs(s['id'], lg[-1]['seq']) == []
    assert M.staleness(s)['fresh']
    o = Q.outcome('OUT-evc-demo-reducer-halt-001')
    o['digest'] = 'changed'
    Q.con.execute('UPDATE sim_run SET doc=? WHERE id=?', (json.dumps(o, ensure_ascii=False), o['id'])); Q.con.commit()
    assert '影响推演结论已变化' in M.staleness(M.get(s['id']))['reasons']
    try:
        M.create('OUT-evc-demo-reducer-halt-001', 'llm') if not Q.llm.enabled('swarm') else None
    except ValueError:
        pass
    Q.reset()
    assert Q.con.execute('SELECT COUNT(*) c FROM ag_swarm').fetchone()['c'] == 0 and Q.con.execute("SELECT COUNT(*) c FROM sim_run WHERE kind='swarm'").fetchone()['c'] == 0


@case('多主体 · 访谈防编造：记录写明「没有采取任何动作」；回答声称做过未做的动作会被指出并重答，否定说法不误判')
def _():
    from wlp.agents.llm import Client
    from wlp.agents.swarm import agents as AG, analysis as AN, env as EN, runner as RN
    env = EN.build(W, P.outcome('OUT-evc-demo-reducer-halt-001'))
    run, base = RN.run(W, env), RN.baseline(W, env)
    idle = next(a for a in env['agents'] if a['role'] == 'downstream' and not any(x['agent_id'] == a['id'] for x in run['actions'])) if any(
        a['role'] == 'downstream' and not any(x['agent_id'] == a['id'] for x in run['actions']) for a in env['agents']) else None
    a = next(x for x in env['agents'] if x['role'] == 'downstream')
    ctx = dict(env=env, run=dict(run, actions=[x for x in run['actions'] if x['agent_id'] != a['id']]), base=base, S=None, facts=[])
    rec = AN.run_tool('agent_record', dict(agent=a['id']), ctx)
    assert '没有采取任何动作' in rec and '没有做过的动作' in rec, rec
    assert AG.claim_check('我在推演中没有采取任何动作，也没有动用库存。', a, set()) == []
    assert AG.claim_check('我先消化现有库存，再向替代方询价。', a, set()) == ['消化现有库存', '询价']
    answers = iter(['我先动用库存撑了两期。', '我在推演中没有采取任何动作，冲击下降来自其他主体。'])
    cli = Client(None, lambda body: {"choices": [{"message": {"content": next(answers)}}]})
    r = AG.interview(cli, a, rec, '你做了什么？', set())
    assert r['retried'] and r['unsupported_claims'] == [] and '没有采取任何动作' in r['answer'], r
    return f"重答后：{r['answer'][:24]}…"


if __name__ == '__main__':
    for n, ok, info in RESULTS:
        print(('✓ ' if ok else '✗ ') + n + (f'  [{info}]' if ok and info else ''))
        if not ok:
            print('   ' + info.replace('\n', '\n   '))
    k = sum(1 for r in RESULTS if r[1])
    print(f'\n{k}/{len(RESULTS)} 通过')
    sys.exit(0 if k == len(RESULTS) else 1)
