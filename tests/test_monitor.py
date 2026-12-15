#!/usr/bin/env python3
"""监测功能测试（临时库 + stub 搜索 / stub LLM；不发网络请求）。

运行：.venv/bin/python tests/test_monitor.py
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wlp.hub import store
from wlp.api import App
from wlp.agents.monitor import auth, collect, crosswalk, enrich, scheduler, schema, seed, synth, taxonomy
from wlp.agents.monitor.query import MonitorReader
from wlp.agents.monitor.search import (canonical_url, hamming, is_low_value, is_relevant, is_safe_url,
                                simhash, title_norm)
from wlp.platform import Platform

RESULTS = []


def case(name):
    def deco(fn):
        RESULTS.append((name, fn))
        return fn
    return deco


TMP = Path(tempfile.mkdtemp()) / 'monitor_test.db'
CON = store.connect(TMP)
SEED = seed.import_all(CON)
taxonomy.build_targets(CON)


class StubLLM:
    available = True
    def __init__(self, chain_no=None):
        self.chain_no = chain_no
    def chat(self, purpose, messages, json_mode=False, max_tokens=None):
        import re
        user = messages[-1]['content']
        if purpose == 'monitor_classify.v1':
            iid = re.search(r'"id": "([^"]+)"', user).group(1)
            cand = re.search(r'"candidates": (\[.*?\])\]', user)
            no = self.chain_no
            if no is None:
                m = re.search(r'"no": (\d+)', user)
                no = int(m.group(1)) if m else None
            return dict(data={'items': [dict(id=iid, chain_no=no, category='企业动态', impact=8,
                                              summary='测试摘要', industry_impact='测试影响',
                                              zhejiang_impact='无直接浙江关联', quote='测试',
                                              entities={})]}, model='stub', cached=False)
        if purpose == 'monitor_ask.v1':
            return {'data': {'answer': '测试回答 [D1]', 'citations': ['D1'], 'followups': ['继续观察'], 'caveats': ''},
                    'model': 'stub', 'cached': False, 'tokens': 100, 'cost': 0.001}
        if purpose == 'monitor_hypothesis_build.v1':
            return {'data': {'predictions': [{'signal': '半导体材料相关高影响动态继续出现', 'keywords': ['半导体材料'], 'within_days': 30}],
                             'counter_evidence': ['产业需求突然消失'], 'confidence': 0.6},
                    'model': 'stub', 'cached': False, 'tokens': 100, 'cost': 0.001}
        if purpose == 'monitor_hypothesis_check.v1':
            return {'data': {'verdict': 'support', 'supporting': ['D1'], 'refuting': [], 'note': '测试支持'},
                    'model': 'stub', 'cached': False, 'tokens': 100, 'cost': 0.001}
        if purpose == 'monitor_causal.v1':
            return dict(data={'chains': [dict(title='测试链', thesis='测试论点', steps=[
                dict(role='触发', text='a', refs=['I1', 'I999']), dict(role='传导', text='b', refs=['I2']),
                dict(role='兑现', text='c', refs=['I3'])], confidence=0.5, evidence_kind='narrative')]},
                model='stub', cached=False)
        return dict(data={'title': '测试简报', 'lead': '导语', 'points': [
            dict(text='要点一', refs=['I1', 'I999']), dict(text='要点二', refs=['I2'])],
            'trend': '趋势', 'risks': ['风险'], 'zhejiang': '无直接浙江关联', 'next': ['下一步']},
            model='stub', cached=False)


class CuratorStub:
    available = True
    def chat(self, purpose, messages, json_mode=False, max_tokens=None, tier=None):
        user = messages[-1]['content']
        if '规范化一条企业关系' in user:
            return dict(data=dict(from_name='新芯智造科技有限公司', to_name='云岭电子', relation='合作',
                                  direction='from_to', confidence=0.95, rationale='stub'),
                        model='stub', cached=False)
        if '为新实体候选' in user:
            return dict(data=dict(definition='某光芯片科技有限公司，聚焦光子集成芯片。', entity_type='企业',
                                  main_products=['光子芯片'], suggested_node='C001-N00',
                                  confidence=0.9, rationale='stub'), model='stub', cached=False)
        return dict(data=dict(definition='光子芯片是面向光互连的集成芯片环节，处于产业链中游。', category='中游',
                              aliases=['光子集成芯片'],
                              upstream=[dict(key='C001-N00', reason='封装基板是其承载环节')],
                              downstream=[dict(key='C001-N09', reason='封测服务承接其封装需求')],
                              confidence=0.95, rationale='stub'), model='stub', cached=False)


class FakeClient:
    provider = 'deepseek'
    def search(self, query, limit=6, since=None, default_date=None):
        from datetime import date
        d = date.today().isoformat()
        return [{'title': f'半导体材料与HBM最新进展 {query[:20]}', 'url': 'https://example.com/a?utm_source=x',
                 'snippet': '半导体材料 HBM', 'summary': '摘要',
                 'text': '半导体材料靶材与HBM供应链最新进展，出口管制升级。' * 20,
                 'source': 'example', 'provider': 'deepseek_search', 'date': d,
                 'published_at': d + 'T00:00:00', 'published_date': d,
                 'date_estimated': 0, 'score': 0.9},
                {'title': '重复 URL 的同一篇', 'url': 'https://example.com/a?utm_campaign=y',
                 'snippet': '半导体材料', 'summary': '摘要', 'text': '半导体材料靶材与HBM供应链最新进展。' * 20,
                 'source': 'example', 'provider': 'deepseek_search', 'date': d,
                 'published_at': d + 'T00:00:00', 'published_date': d,
                 'date_estimated': 0, 'score': 0.8}]
    def fetch(self, url):
        return '', ''


@case('seed 335/8/10')
def test_seed():
    assert SEED['items'] == 335, SEED
    assert SEED['causal'] == 8 and SEED['briefs'] == 10
    assert CON.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='seed'").fetchone()['c'] == 335


@case('seed 分类覆盖 335')
def test_seed_class():
    n = CON.execute("SELECT COUNT(*) c FROM monitor_classification WHERE method='seed'").fetchone()['c']
    assert n == 335, n


@case('schema WAL + FTS trigram')
def test_schema():
    assert CON.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert schema.fts_mode(CON) in ('trigram', 'unicode61', 'like')


@case('URL 规范化 / 低价值 / 安全')
def test_urls():
    assert canonical_url('https://a.com/x?utm_source=q&b=2') == 'https://a.com/x?b=2'
    assert canonical_url('https://a.com/x/') == 'https://a.com/x'
    assert is_low_value('https://baike.baidu.com/item/x')
    assert not is_safe_url('http://127.0.0.1/x')
    assert is_safe_url('https://example.com/x')


@case('SimHash 近似')
def test_simhash():
    a = '英伟达发布H200芯片，出口管制升级，供应链受到影响。' * 10
    b = '英伟达发布H200芯片，出口管制升级，供应链受到影响！' * 10
    ha, *ba = simhash(a); hb, *bb = simhash(b)
    assert hamming(ha, hb) <= 3


@case('查询计划 300 上限 + 结构')
def test_plan():
    plan = collect.plan_queries(CON, mode='daily', budget=300)
    assert len(plan) == 300, len(plan)
    kinds = {}
    for p in plan:
        kinds[p['kind']] = kinds.get(p['kind'], 0) + 1
    assert kinds.get('chain') == 104, kinds
    assert kinds.get('track') == 23, kinds
    assert kinds.get('macro') == 20, kinds
    assert len({p['query'] for p in plan}) == 300


@case('采集去重 + 规则链接')
def test_collect():
    plan = [p for p in collect.plan_queries(CON, mode='daily', budget=300) if p['kind'] == 'chain' and p['ref'] == '18'][:1]
    r = collect.run_plan(CON, plan, mode='daily', client=FakeClient(), linker=taxonomy.MonitorLinker(CON))
    assert r['new'] in (0, 1), r
    iid = CON.execute("SELECT id FROM monitor_item WHERE origin='web' ORDER BY created_at DESC LIMIT 1").fetchone()['id']
    # 第二次同一 URL（不同 tracking 参数）应判重；换查询串避免命中 query_hash 断点跳过
    plan2 = [dict(plan[0], query=plan[0]['query'] + ' 二次')]
    r2 = collect.run_plan(CON, plan2, mode='daily', client=FakeClient(), linker=taxonomy.MonitorLinker(CON))
    assert r2['new'] == 0 and r2['duplicate'] >= 1, r2
    links = CON.execute("SELECT target_type,target_id FROM monitor_link WHERE item_id=?", (iid,)).fetchall()
    assert any(x['target_type'] == 'chain' and x['target_id'] == '18' for x in links), [dict(x) for x in links]
    return iid


@case('分类：候选闭集 / quote / 数字校验')
def test_classify():
    iid = CON.execute("SELECT id FROM monitor_item WHERE origin='web' ORDER BY created_at DESC LIMIT 1").fetchone()['id']
    cand = enrich._candidates(CON, iid)
    assert cand, 'no candidates'
    r = enrich.classify_pending(CON, StubLLM(chain_no=cand[0]['no']), ids=[iid])
    assert r['classified'] == 1, r
    row = CON.execute('SELECT * FROM monitor_classification WHERE item_id=?', (iid,)).fetchone()
    assert row and row['method'] == 'llm' and row['impact'] == 8
    # 非法链号 -> 丢弃并回退规则（先清掉当前分类，强制重跑）
    CON.execute('DELETE FROM monitor_classification WHERE item_id=?', (iid,))
    enrich.classify_pending(CON, StubLLM(chain_no=9999), ids=[iid])
    row2 = CON.execute('SELECT * FROM monitor_classification WHERE item_id=?', (iid,)).fetchone()
    assert 'chain_not_candidate' in (row2['dropped_json'] or '')


@case('读者分页 / 搜索 2 字回退')
def test_reader():
    r = MonitorReader(TMP)
    try:
        d1 = r.items(limit=5)
        assert len(d1['items']) == 5 and d1['next_cursor']
        d2 = r.items(limit=5, cursor=d1['next_cursor'])
        assert d1['items'][0]['id'] != d2['items'][0]['id']
        dq = r.items(q='芯片', limit=5)
        assert dq['count'] > 0, '2 字中文查询应回退 LIKE'
        assert r.item(d1['items'][0]['id'])['title']
        assert r.chains()['chains'][0]['name']
        assert r.briefs()['count'] == 10
    finally:
        r.close()


@case('OAG Key / 鉴权 / 限流基础')
def test_auth():
    con = auth.connect(TMP)
    try:
        k, raw = auth.create_key(con, 'tester')
        assert raw.startswith('mo_')
        row = auth.verify(con, 'Bearer ' + raw)
        assert row and row['id'] == k['id']
        try:
            auth.verify(con, 'Bearer bad')
            assert False
        except auth.AuthError:
            pass
        assert auth.revoke(con, k['id'])
        try:
            auth.verify(con, 'Bearer ' + raw)
            assert False
        except auth.AuthError:
            pass
    finally:
        con.close()


@case('OAG API 信封 + 非法 Key')
def test_api():
    con = auth.connect(TMP)
    k, raw = auth.create_key(con, 'api-test')
    con.close()
    app = App(Platform(TMP))
    env = app.route('GET', '/api/oag/v1/items', {'limit': ['2']}, {}, headers={'Authorization': 'Bearer ' + raw}, basic_ok=False)
    assert env['data']['count'] == 2 and env['error'] is None
    try:
        app.route('GET', '/api/oag/v1/items', {}, {}, headers={}, basic_ok=False)
        assert False
    except auth.AuthError:
        pass
    ov = app.route('GET', '/api/monitor/overview', {}, {}, basic_ok=True)
    assert ov['total'] >= 335


@case('调度租约')
def test_lease():
    con = store.connect(TMP)
    assert scheduler.acquire(con, 'test', 'a', 60)
    assert not scheduler.acquire(con, 'test', 'b', 60)
    scheduler.release(con, 'test', 'a')
    assert scheduler.acquire(con, 'test', 'b', 60)
    scheduler.release(con, 'test', 'b')
    con.close()


@case('因果链引用校验')
def test_causal():
    from datetime import date
    today = date.today().isoformat()
    CON.execute("""UPDATE monitor_item SET origin='web', published_date=?, published_at=?
                   WHERE id IN (SELECT id FROM monitor_item WHERE origin='seed' ORDER BY id DESC LIMIT 6)""", (today, today + 'T00:00:00'))
    CON.commit()
    r = synth.synthesize_causal(CON, StubLLM(), days=90)
    assert r['chains'] == 1, r
    row = CON.execute("SELECT steps_json FROM monitor_causal WHERE source='platform' ORDER BY created_at DESC LIMIT 1").fetchone()
    steps = json.loads(row['steps_json'])
    assert all(not r.startswith('I') for s in steps for r in s['refs']), steps
    assert 'I999' not in row['steps_json']


@case('简报引用校验')
def test_brief():
    r = synth.daily_briefs(CON, StubLLM())
    assert r['briefs'] >= 1, r
    row = CON.execute("SELECT points_json FROM monitor_brief WHERE source='platform' ORDER BY created_at DESC LIMIT 1").fetchone()
    assert 'I999' not in row['points_json']
    p = json.loads(row['points_json'])
    refs = [r for e in p.get('events') or [] for r in e.get('refs') or []]
    assert refs and all(r.startswith(('D', 'R4-')) for r in refs), refs


@case('简报图表：数值必须在引用原文中')
def test_charts():
    mapping = {'I1': 'D1'}
    src = {'I1': 'Qwen4-Max 价格下降 60%，阶跃 Step5 下降 36%，GPT-6.2 下降 20%。'}
    raw = [dict(title='主流模型价格降幅', type='bar', unit='%',
                categories=['Qwen4-Max', 'Step5', 'GPT-6.2'], values=[60, 36, 20], refs=['I1'], note='同比降幅')]
    charts, dropped = synth._validate_charts(raw, mapping, src)
    assert len(charts) == 1 and charts[0]['values'] == [60.0, 36.0, 20.0], (charts, dropped)
    assert charts[0]['refs'] == ['D1']
    bad, dropped2 = synth._validate_charts([dict(title='错误图', type='pie', unit='%', categories=['A', 'B'],
                                                 values=[30, 70], refs=['I1'])], mapping, src)
    assert bad == [] and dropped2, (bad, dropped2)


@case('语义层 + 资产 + 向量')
def test_semantic_assets():
    sem = synth  # no-op to keep import used
    from wlp.agents.monitor import semantic, assets
    s = semantic.build(CON)
    assert s['terms'] > 1000 and s['metrics'] >= 4, s
    ctx = semantic.context(CON, chain=18, q='半导体材料')
    assert ctx['chain']['no'] == 18 and ctx['counts']['terms'] > 0
    a = assets.build(CON)
    assert a['total'] > 300 and a['embedded'] == a['total'], a
    assert assets.list_assets(CON, kind='chain', limit=5)['total'] > 0
    assert assets.asset(CON, 'CA-18')['kind'] == 'chain'
    hits = assets.search_assets(CON, '半导体材料', limit=5)
    assert hits, hits


@case('Ask：回答带引用并记录运行')
def test_ask():
    from wlp.agents.monitor import ask
    iid = CON.execute("SELECT id FROM monitor_item WHERE origin='web' ORDER BY created_at DESC LIMIT 1").fetchone()['id']
    r = ask.ask(CON, StubLLM(), '半导体材料最近有什么变化？', {'chain': 18})
    assert r['status'] in ('done', 'fallback'), r
    assert r['citations_refs'] == ['D1'], r
    assert CON.execute('SELECT COUNT(*) c FROM monitor_agent_run').fetchone()['c'] >= 1
    assert ask.history(CON, 5)


@case('订阅预警')
def test_subscriptions():
    from wlp.agents.monitor import subscriptions
    s = subscriptions.create(CON, scope_type='chain', scope_id=18, min_impact=1)
    assert s['id'].startswith('SUB-')
    r = subscriptions.check(CON)
    assert r['subscriptions'] >= 1
    assert subscriptions.list_all(CON)
    assert subscriptions.remove(CON, s['id'])


@case('链/事件简报')
def test_scoped_brief():
    from wlp.agents.monitor import synth as S2
    iid = CON.execute("SELECT id FROM monitor_item WHERE origin='web' ORDER BY created_at DESC LIMIT 1").fetchone()['id']
    r = S2.brief_for_scope(CON, StubLLM(), 'chain', 18, days=30)
    assert r.get('ok') or r.get('reason') == 'no_items', r
    r2 = S2.brief_for_scope(CON, StubLLM(), 'event', iid, days=30)
    assert r2.get('ok') or r2.get('reason') == 'no_items', r2


@case('覆盖盲区')
def test_coverage():
    from wlp.agents.monitor import coverage
    r = coverage.build(CON)
    assert r['total'] > 100, r
    assert coverage.list_coverage(CON, target_type='chain', limit=5)
    assert coverage.summary(CON)['rows']


@case('证据独立性 / 争议')
def test_evidence():
    from wlp.agents.monitor import evidence
    r = evidence.build(CON)
    assert r['clusters'] > 0, r
    cls = evidence.clusters(CON, limit=5)
    assert isinstance(cls, list) and (not cls or isinstance(cls[0].get('members'), list))
    cs = evidence.conflicts(CON)
    assert isinstance(cs, list)
    if cs:
        cl = cs[0]['claims'][0]
        assert cl.get('item') and cl['item'].get('title'), cl


@case('因果假设账本')
def test_hypotheses():
    from wlp.agents.monitor import hypothesis
    b = hypothesis.build(CON, StubLLM())
    assert b['hypotheses'] >= 1, b
    rows = hypothesis.list_all(CON)
    assert rows and rows[0]['predictions']
    c = hypothesis.check(CON, StubLLM())
    assert c['checked'] >= 1, c
    assert hypothesis.detail(CON, rows[0]['id'])['checks']


@case('本体演化候选')
def test_evolution():
    from wlp.agents.monitor import evolution
    r = evolution.build(CON)
    assert r['scanned'] > 0
    rows = evolution.list_all(CON)
    if rows:
        d = evolution.decide(CON, rows[0]['id'], 'accepted')
        assert d['status'] == 'accepted'
        assert CON.execute('SELECT 1 FROM monitor_semantic_term WHERE term=?', (rows[0]['term'],)).fetchone()


def _put_test_item(iid, title, summary, domain, day):
    CON.execute("""INSERT OR REPLACE INTO monitor_item(id,title,url,source,source_domain,published_at,
                     published_date,excerpt,content,origin,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,'web',?)""",
                (iid, title, 'https://t.example/' + iid, domain, domain, day + 'T00:00:00', day,
                 summary, summary, day))
    return dict(id=iid, title=title, summary=summary, excerpt=summary, content=summary,
                published_date=day, source_domain=domain, impact=5)


@case('本体演化全谱：实体 / 关系 / 节点 / 趋势')
def test_ontology_proposals():
    from datetime import date
    from wlp.agents.monitor import ontology_evolution as oe
    day = date.today().isoformat()
    node = CON.execute("SELECT key,short,name FROM chain_node WHERE key='C001-N00'").fetchone()
    node_name = node['short'] or node['name']
    items = []
    for i in range(5):
        extra = '。新芯智造科技有限公司与云岭电子达成合作' if i < 2 else ''
        items.append(_put_test_item(f'T-OE{i}', f'{node_name} 光子芯片产业化加速 第{i}期{extra}',
                                    f'光子芯片进入新阶段{extra}', f'oe{i}.example.com', day))
        CON.execute("""INSERT OR REPLACE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,
                         evidence_json,model,version) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (items[-1]['id'], 'chain_node', node['key'], 1.0, 'test', 0, '[]', 'test', 'test'))
    CON.commit()
    assert oe.build_entities(CON, items) >= 1
    ent = CON.execute("SELECT * FROM monitor_ontology_proposal WHERE kind='entity' AND subject LIKE '新芯智造%'").fetchone()
    assert ent, 'entity proposal missing'
    assert oe.build_relations(CON, items) >= 1
    rel = CON.execute("SELECT * FROM monitor_ontology_proposal WHERE kind='relation' AND subject LIKE '新芯智造%'").fetchone()
    assert rel, 'relation proposal missing'
    assert oe.build_nodes(CON, items) >= 1
    nod = CON.execute("SELECT * FROM monitor_ontology_proposal WHERE kind='node' AND subject='光子芯片'").fetchone()
    assert nod, 'node proposal missing'
    assert oe.build_trends(CON, items) >= 1
    tr = CON.execute("SELECT * FROM monitor_ontology_proposal WHERE kind='trend' AND subject=?", (node['key'],)).fetchone()
    assert tr, 'trend proposal missing'
    payload = json.loads(tr['payload_json'])
    assert payload['node_key'] == node['key'] and payload['main'], payload
    d = oe.decide(CON, ent['id'], 'accepted')
    assert d['status'] == 'accepted'
    assert CON.execute('SELECT 1 FROM monitor_semantic_term WHERE term=?', (ent['subject'],)).fetchone()
    assert oe.list_all(CON, kind='entity', status='accepted')
    r = oe.build(CON)
    assert {'items', 'entities', 'relations', 'nodes', 'trends'} <= set(r), r


@case('本体演化 Agent：定义 / 上下游 / 入图')
def test_ontology_agent():
    from wlp.agents.monitor import ontology_evolution as oe, ontology_agent as oa
    items = [dict(r) for r in CON.execute("SELECT id,title,excerpt,source_domain FROM monitor_item WHERE id LIKE 'T-OE%'")]
    for x in items:
        x['summary'] = x['excerpt']
    assert len(items) == 5, items
    oe.build_nodes(CON, items)
    oe.build_entities(CON, items)
    oe.build_relations(CON, items)
    CON.commit()
    node = CON.execute("SELECT * FROM monitor_ontology_proposal WHERE kind='node' AND subject='光子芯片' AND status='candidate'").fetchone()
    assert node, 'node candidate missing'
    payload = json.loads(node['payload_json'])
    payload['suggested_node'] = 'C001-N00'
    CON.execute('UPDATE monitor_ontology_proposal SET payload_json=? WHERE id=?', (json.dumps(payload), node['id']))
    CON.commit()
    r = oa.run(CON, CuratorStub(), max_nodes=5, max_entities=5, max_relations=5, auto_accept=0.99)
    assert r['nodes'] >= 1 and r['relations'] >= 1, r
    row = dict(CON.execute('SELECT * FROM monitor_ontology_proposal WHERE id=?', (node['id'],)).fetchone())
    agent = json.loads(row['payload_json'])['agent']
    assert agent['definition'].startswith('光子芯片') and agent['upstream'], agent
    assert agent['upstream'][0]['key'] == 'C001-N00', agent
    edges = CON.execute("SELECT * FROM monitor_ontology_edge WHERE proposal_id=? AND status='proposed'", (node['id'],)).fetchall()
    assert len(edges) >= 2, [dict(e) for e in edges]
    g = oa.graph(CON, status='proposed')
    assert any(e['proposal_id'] == node['id'] for e in g['edges']), g['summary']
    v = oa.visual_graph(CON, status='all')
    assert v['chains'] and any(n['existing'] for n in v['nodes']), v['summary']
    assert any(not n['existing'] for n in v['nodes']), v['summary']
    assert any(e['kind'] in ('upstream', 'downstream') for e in v['edges']), v['summary']
    v2 = oa.visual_graph(CON, chain=1)
    assert v2['chains'][0]['no'] == 1 and any(n['type'] == 'chain_node' for n in v2['nodes']), v2['summary']
    f = oa.focus_graph(CON, node['id'])
    assert f['summary']['chain_nodes'] >= 5, f['summary']
    assert any(n['id'] == f'proposal:{node["id"]}' for n in f['nodes']), f['summary']
    assert any(e['kind'] in ('upstream', 'downstream') for e in f['edges']), f['summary']
    oe.decide(CON, node['id'], 'accepted')
    assert CON.execute("SELECT 1 FROM monitor_ontology_edge WHERE proposal_id=? AND status='accepted'", (node['id'],)).fetchone()
    # 高置信度自动入图
    r2 = oa.run(CON, CuratorStub(), max_nodes=0, max_entities=0, max_relations=5,
                auto_accept=0.9, force=True)
    assert r2['relations'] >= 1 and r2['auto'] >= 1, r2
    rel = CON.execute("SELECT status FROM monitor_ontology_proposal WHERE kind='relation' AND score>0 ORDER BY score DESC LIMIT 1").fetchone()
    assert rel and rel['status'] == 'accepted', rel


@case('路线图-资讯对齐')
def test_alignment():
    from datetime import date
    from wlp.agents.monitor import alignment
    day = date.today().isoformat()
    CON.execute("""INSERT OR REPLACE INTO project(id,name,chain,city)
                   VALUES('P-TEST-1','量子光互连芯片研发及产业化项目','晶圆制造产业链','杭州')""")
    CON.execute("""INSERT OR REPLACE INTO project(id,name,chain,city)
                   VALUES('P-TEST-2','深海光通信模块测试验证项目','晶圆制造产业链','宁波')""")
    for i in range(3):
        iid = f'T-AL{i}'
        _put_test_item(iid, '量子光互连芯片研发及产业化项目取得进展', '项目进入新阶段', 'al.example.com', day)
        CON.execute("""INSERT OR REPLACE INTO monitor_classification(item_id,version,impact,method)
                       VALUES(?,?,?,?)""", (iid, 'test', 9 if i == 0 else 4, 'test'))
    CON.commit()
    r = alignment.build(CON)
    assert r['projects'] >= 1000, r
    p1 = CON.execute("SELECT * FROM monitor_project_alignment WHERE project_id='P-TEST-1'").fetchone()
    assert p1 and p1['status'] == 'active', dict(p1) if p1 else None
    assert p1['items'] == 3 and p1['high_impact'] == 1 and p1['last_seen'] == day, dict(p1)
    p2 = CON.execute("SELECT * FROM monitor_project_alignment WHERE project_id='P-TEST-2'").fetchone()
    assert p2 and p2['status'] == 'no_news', dict(p2) if p2 else None
    assert alignment.summary(CON)['total'] >= 1000
    assert any(x['project_id'] == 'P-TEST-1' for x in alignment.list_all(CON, limit=5000))


@case('本体演化 / 对齐 API')
def test_cognition_api():
    app = App(Platform(TMP))
    o = app.route('GET', '/api/monitor/ontology/candidates',
                  {'status': ['accepted'], 'limit': ['200']}, {}, basic_ok=True)
    assert any(x.get('proposal_kind') == 'entity' for x in o['rows']), o
    assert o['summary']['kinds']['entity']['accepted'] >= 1, o['summary']
    assert o['summary']['total']['all'] >= 1, o['summary']
    a = app.route('GET', '/api/monitor/alignment', {'limit': ['5']}, {}, basic_ok=True)
    assert a['count'] >= 1 and a['summary']['total'] >= 1000, a.get('summary')
    g = app.route('GET', '/api/monitor/ontology/graph', {'status': ['accepted'], 'limit': ['50']}, {}, basic_ok=True)
    assert g['summary']['edges'] >= 1 and any(e['status'] == 'accepted' for e in g['edges']), g['summary']
    v = app.route('GET', '/api/monitor/ontology/visual', {'status': ['all']}, {}, basic_ok=True)
    assert v['summary']['existing_nodes'] >= 1 and v['summary']['new_nodes'] >= 1, v['summary']
    pid = CON.execute("SELECT id FROM monitor_ontology_proposal WHERE kind='node' ORDER BY score DESC LIMIT 1").fetchone()['id']
    f = app.route('GET', '/api/monitor/ontology/focus', {'pid': [pid]}, {}, basic_ok=True)
    assert f['summary']['chain_nodes'] >= 1 and f['nodes'], f['summary']
    oa = app.route('GET', '/api/monitor/ontology/candidates', {'status': ['all'], 'limit': ['50']}, {}, basic_ok=True)
    assert oa['summary']['total']['all'] >= 1 and len(oa['rows']) >= 1, oa['summary']


@case('不改平台 identity / world_version')
def test_no_platform_mutation():
    w1 = store.World(CON).version
    cw1 = store.World(CON).crosswalk_version
    before = CON.execute('SELECT COUNT(*) c FROM identity').fetchone()['c']
    crosswalk.build(CON)
    taxonomy.build_targets(CON)
    assert store.World(CON).version == w1
    assert store.World(CON).crosswalk_version == cw1
    assert CON.execute('SELECT COUNT(*) c FROM identity').fetchone()['c'] == before


@case('保留清理')
def test_maintain():
    from wlp.agents.monitor import maintain
    r = maintain.run(CON)
    assert 'content_cleared' in r


@case('MCP 工具注册')
def test_mcp():
    try:
        from wlp.agents.monitor import mcp_server
    except Exception:
        return
    import asyncio
    mcp = mcp_server.create_server()
    tools = asyncio.run(mcp.list_tools())
    assert len(tools) == 20, [t.name for t in tools]


def main():
    failed = 0
    for name, fn in RESULTS:
        try:
            fn()
            print(f'  ok   {name}')
        except Exception as exc:
            failed += 1
            import traceback
            print(f'  FAIL {name}: {type(exc).__name__}: {exc}')
            traceback.print_exc()
    print(f'\n{len(RESULTS) - failed}/{len(RESULTS)} passed')
    shutil.rmtree(TMP.parent, ignore_errors=True)
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
