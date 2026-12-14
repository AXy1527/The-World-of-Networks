"""api.py —— HTTP 服务（标准库 http.server，无第三方依赖）：JSON API + 静态前端 web/

产业事件（该留的留，该进的进）
  GET  /api/events?tier=all|ontology|source&node=&type=&q=   跨源查询：本体事件 + 原库事件，同一结构
  GET  /api/events/stats                                     事件库分层：本体事件数、进入原因、原库连接、访问审计
  GET  /api/events/<id>                                      本体事件：信号、情景、推演结论；或原库事件 SRC:<库>:<编号>（只读、即时识别）
  POST /api/events/promote {store, record_id}                原库事件纳入本体（原库不动）
  POST /api/events/<id>/demote                               退出本体（被结论引用的不能退）
  POST /api/events/sweep {as_of?}                            按时间窗刷新本体事件
  POST /api/ingest                                           平台接入：{title, content, …} 或 {cluster:{…}} → 进入本体并处理
  POST /api/events/<id>/plan {magnitude?, duration?, subtype?, concept?}   补参数重建情景
  POST /api/scenarios/<id>/simulate                          情景推演 → 情景空间
对象
  GET  /api/world · /api/nodes/<code>（含跨源事件）· /api/concepts · /api/ontology
  GET  /api/hub/model                 本体中枢模型层：分区、事件类型 → 情景小类、参数登记、统一行动目录、函数登记
编排层（智能体、任务、日志）
  GET  /api/agents                    智能体概览：读写中枢的什么、工作记忆规模、最近任务
  GET  /api/agents/tasks/<tid> · /api/agents/logs/<ref>?from=N
  GET  /api/agents/event_agent/perception/<事件编号>   事件智能体的识别过程（候选得分、命中词）—— 不在中枢
  POST /api/agents/event_agent/scan {as_of?}          事件扫描（异步任务）：扫描原库 → 提案 → 中枢准入 → 派生情景 → 监测发现
  GET  /api/workflows · /api/workflows/<id>           工作流列表 / 详情（步骤、产物编号、日志）
  POST /api/workflows {event_id, steps?, policy?}     从一条中枢事件跑工作流：情景 → 影响推演 → 多主体推演 → 策划叠加 →（报告）
平台数据源（iChainWorld 本体智能平台）
  GET  /api/platform                  数据源状态：api（平台开放 API）/ snapshot（离线快照）、版本、规模
  POST /api/sim/expand {event_id?|node, severity?, periods?, budget?, inject?, injections?}
                                      逐期扩展推演：从冲击源开始，每期只向平台取前沿节点的邻居；可按期注入态势事件
推演（统一：一个对象走完 起点 → 定位 → 推演 → 干预 → 报告）
  GET  /api/runs                      推演列表            GET /api/runs/<id>   推演详情（情景、锚点、逐期结果、干预、报告）
  GET  /api/runs/catalog              起点目录：可推演事件、产品环节、产业链（含项目数）、情景类型
  POST /api/runs {origin:{kind:event|hypothesis|project, …}, title?}   1 起点（自动完成 2 定位与 3 推演）
  POST /api/runs/<id>/locate {magnitude?, duration?, subtype?, concept?}   2 重新定位（事件起点可补参数）
  POST /api/runs/<id>/simulate {severity?, duration?, periods?, agents?}  3 推演 / 重推；agents=true 让主体进场
  POST /api/runs/<id>/interventions {at, kind:shock|sub, node|chain_no+node_idx|event_id, value, duration?, why}   4 干预后自动重推
  POST /api/runs/<id>/interventions/<iv>/delete                            删除一次干预后重推
  POST /api/runs/<id>/report          5 报告                POST /api/runs/<id>/delete
  POST /api/runs/<id>/config {agents?, periods?, severity?, duration?}   推演设定（只保存）
  POST /api/runs/<id>/iv {…} · /ivdel/<iv>    只登记 / 删除干预（不推演）
  GET  /api/runs/chain/<no>            项目策划：链的节点（现状、份额、省内企业、已有项目、推演环节候选）与 2030 达标基线
  POST /api/runs/chain/<no>/ideas {node_idx?, n?, hint?}   大模型生成项目草案（无密钥时按缺口规则示例）
  POST /api/runs/chain/<no>/preview {designs:[…]}           项目草案标准化 + 链位势对比（不推演）
  GET  /api/runs/reach/<concept>?engine=  锚点在推演图上能否传导（邻居数、可达环节、原因）
  POST /api/runs/<id>/play {fast?}    播放：先算完存档，再逐期写日志（stage=frame），返回 {task_id, seq0}；前端轮询 /api/agents/logs/<id>?from=seq0
旧推演接口（兼容保留，新界面不再使用）
  POST /api/simulate {concept, engine, magnitude, duration, polarity, subject?, save?}
  GET  /api/outcomes · /api/outcomes/<id> · POST /api/outcomes/<id>/replay
项目策划
  GET  /api/chains                    链列表（现评级、目标、项目数、相关事件）
  GET  /api/chains/<no>               链图、项目清单、关联事件冲击
  POST /api/plan/evaluate {chain_no, project_ids?, custom?, shock_outcome?}
  POST /api/plans（保存方案）· GET /api/plans?chain=
分析与治理
  GET  /api/findings · /api/alerts · /api/identity · POST /api/identity/decide
大模型（未配置密钥时返回 503，平台其余功能照常）
  GET  /api/llm                          配置状态、调用次数
  POST /api/events/<id>/extract          对本体事件重新做大模型抽取并重建情景（命中缓存不重复计费）
  POST /api/outcomes/<id>/explain        推演结果解读（每个要点引用事实编号）
  POST /api/brief {node?}                态势简报（本体事件 + 推演结论）
  POST /api/plan/agent {chain_no, shock_outcome?, brief?}   策划智能体：提出并评估 2—3 套方案
多主体推演（参考 MiroFish 五步流水线：创建 → 搭建环境 → 运行 → 报告 → 互动；异步任务 + 进度轮询）
  GET  /api/swarm[?outcome=]             推演列表          GET /api/swarm/<id>        推演详情（环境、逐期记录、摘要、报告）
  GET  /api/swarm/<id>/logs?from=N       增量日志          GET /api/swarm/tasks/<tid> 任务进度
  POST /api/swarm {outcome, policy}      创建（policy=rule|llm）
  POST /api/swarm/<id>/prepare · /start · /report          异步，返回 task_id
  POST /api/swarm/<id>/interview {agent, question} · /chat {message} · /inject {period, kind, value}
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import traceback
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from wlp.hub import plan as PL
from wlp.hub import scenario as SC
from wlp.agents.llm import LLMError
from wlp.hub.ontology import governance
from wlp.agents import brief as BR
from wlp.agents import planner as PA
from wlp.agents.swarm.manager import SwarmManager
from wlp.platform import Platform, stop_of
from wlp.hub import model as HM
from wlp.hub.store import meta_get
from wlp.util import ROOT, load_yaml
from wlp.agents.monitor.auth import AuthError, RateLimited

WEB = ROOT / 'web'


def _warm():
    """启动预热：全新克隆的库只有世界数据，监测认知层（语义/资产/覆盖/证据/假设/本体候选/对齐）是批处理产物。
    空就直接补齐，否则「本体演化 / 态势认知」两级页面是空的。失败不影响启动。"""
    try:
        from wlp.platform import Platform
        P = Platform()
        st = P.ensure_cognition()
        if isinstance(st, dict) and st.get('items') is not None:
            print(f"[warm] 监测认知层：动态 {st.get('items')} · 语义 {st.get('semantic')} · 资产 {st.get('assets')} · 覆盖 {st.get('coverage')} · "
                  f"争议 {st.get('claims')} · 假设 {st.get('hypotheses')} · 提案 {st.get('proposals')} · 对齐 {st.get('alignment')}")
    except Exception as e:  # noqa: BLE001
        print(f"[warm] 跳过认知层预热：{str(e)[:160]}")


class LLMUnavailable(Exception):
    pass


class App:
    def __init__(self, platform: Platform):
        self.p = platform

    # ------------------------------------------------ 世界与对象
    def world(self, q):
        W, con = self.p.W, self.p.con
        cnt = lambda t: con.execute(f'SELECT COUNT(*) c FROM {t}').fetchone()['c']
        tree = []
        l3f = {}
        for code, n in W.nodes.items():
            if n['level'] == 3:
                fs = W.enterprises_under(code)
                l3f[code] = (len(fs), sum(1 for f in fs if f['province'] == '浙江省'))
        for code, n in W.nodes.items():
            if 1 <= n['level'] <= 3:
                x = dict(code=code, name=n['name'], level=n['level'], parent=n['parent'])
                if n['level'] == 3:
                    x.update(firms=l3f[code][0], firms_zj=l3f[code][1], concepts=sum(len(v) for k, v in W.l4_concepts.items() if k.startswith(code + '.')))
                tree.append(x)
        ids = {}
        for r in con.execute('SELECT relation, status, COUNT(*) c FROM identity WHERE rank=0 GROUP BY relation, status'):
            ids.setdefault(r['relation'], {})[r['status']] = r['c']
        schema = HM.schema()
        return dict(version=W.version, crosswalk=W.crosswalk_version, lianjian=meta_get(con, 'lianjian_version'),
                    counts=dict(IndustryNode=len(W.nodes), Enterprise=len(W.enterprises), Product=cnt('product'), ProductConcept=len(W.concepts), Dependency=len(W.dependencies),
                                RoadmapChain=len(W.chains), ChainNode=cnt('chain_node'), Project=cnt('project'), ActionType=len(W.actions),
                                OntologyEvent=cnt('event'), Outcome=cnt('sim_run'), Plan=cnt('plan_record'), Decision=cnt('decision')),
                    attach_status={r['attach_status']: r['c'] for r in con.execute('SELECT attach_status, COUNT(*) c FROM product GROUP BY attach_status')},
                    identity=ids, sources=[dict(r) for r in con.execute('SELECT * FROM source ORDER BY name')], tree=tree,
                    object_types={k: dict(label=v['label'], meaning=v['meaning'], zone=v.get('zone')) for k, v in schema['object_types'].items()},
                    relation_types={k: dict(frm=v['from'], to=v['to'], governed=bool(v.get('governed'))) for k, v in schema['relation_types'].items()},
                    functions={k: v['impl'] for k, v in schema['functions'].items()}, actions=list(W.actions.values()))

    def hub_model(self, q):
        """本体中枢模型层：分区、事件类型 → 情景小类、参数登记、统一行动目录、函数登记"""
        s, em = HM.schema(), HM.event_model()
        zones = {z: [dict(type=k, label=v['label'], meaning=v['meaning']) for k, v in s['object_types'].items() if v.get('zone') == z] for z in HM.ZONES}
        return dict(version=s['version'], rules_digest=HM.rules_digest(), zones=zones,
                    relations={k: dict(frm=v['from'], to=v['to'], meaning=v.get('meaning') or v.get('rule') or v.get('source') or '') for k, v in s['relation_types'].items()},
                    event_model=dict(version=em['version'], families=em['families'], subtypes=em['subtypes'],
                                     types=[dict(type=t['awareness_type'], family=t['family'], simulable=t['simulable'], subtype=(t.get('scenario') or {}).get('subtype'),
                                                 cues=t.get('direction_cues') or {}, anchor_role=t.get('anchor_role'), needs=t.get('needs') or [], reason=t.get('reason') or t.get('note') or '')
                                            for t in em['types']]),
                    params=HM.params(), actions=HM.actions(self.p.W), functions=HM.functions(), function_problems=HM.check_functions())

    def node(self, code):
        W = self.p.W
        n = W.nodes.get(code)
        if not n:
            raise KeyError(code)
        path, cur = [], n
        while cur:
            path.insert(0, dict(code=cur['code'], name=cur['name'], level=cur['level']))
            cur = W.nodes.get(cur['parent'])
        firms = sorted(((W.enterprises[f], k) for f, k in (W.firms_by_l4.get(code) if n['level'] == 4 else W.firms_by_node.get(code, {})).items()), key=lambda x: -x[1]) if n['level'] >= 4 else \
            [(f, None) for f in W.enterprises_under(code)]
        cons = [dict(concept=c, name=W.concepts[c]['name'], **W.concept_anchor[c]) for c in W.l4_concepts.get(code, [])] if n['level'] == 4 else \
               [dict(concept=c, name=W.concepts[c]['name'], **a) for c, a in W.concept_anchor.items() if a['node'].startswith(code + '.') or a['node'] == code]
        rmap = []
        for r in self.p.con.execute("SELECT * FROM identity WHERE relation='node_anchor' AND (to_id=? OR to_id LIKE ?) AND rank=0", ('P:' + code, 'P:' + code + '.%')):
            key = r['from_id'][2:]
            ch = W.chains[int(key[1:4])]
            rmap.append(dict(key=key, chain_no=ch['no'], chain=ch['name'], node=ch['nodes'][int(key[6:])]['short'], score=r['score'], status=r['status']))
        evs = self.p.events.query('all', node=code)
        return dict(node=dict(n), path=path, children=[dict(code=c, name=W.nodes[c]['name'], level=W.nodes[c]['level']) for c in W.children.get(code, [])],
                    firms=[dict(code=f['code'], name=f['name'], province=f['province'], city=f['city'], products=k) for f, k in firms[:300]], firms_total=len(firms),
                    firms_zj=sum(1 for f, _ in firms if f['province'] == '浙江省'), concepts=cons, roadmap_nodes=rmap[:60],
                    events=dict(ontology=[e for e in evs if e['tier'] == 'ontology'][:50], source=[e for e in evs if e['tier'] == 'source'][:50],
                                counts=dict(ontology=sum(1 for e in evs if e['tier'] == 'ontology'), source=sum(1 for e in evs if e['tier'] == 'source'))))

    # ------------------------------------------------ 产业事件
    def events(self, q):
        g = lambda k: (q.get(k) or [None])[0]
        rows = self.p.events.query(g('tier') or 'all', node=g('node'), q=g('q'), etype=g('type'))
        types = Counter(r['type'] for r in rows)
        return dict(rows=rows[:400], total=len(rows), types=types.most_common(), as_of=self.p.events.as_of, window_from=self.p.events.window_start())

    def event(self, eid):
        if eid.startswith('SRC:'):
            _, key, rid = eid.split(':', 2)
            d = self.p.events.detail_source(key, rid)
            return dict(d, id=eid, in_ontology='EV-' + rid in self.p.events.members())
        s = self.p.signal(eid)
        if not s:
            raise KeyError(eid)
        sc = self.p.scenario_of(eid)
        oid = self.p.outcome_of_scenario(sc['id']) if sc else None
        m = self.p.events.members().get(eid) or {}
        out = self.p.outcome(oid) if oid else None
        chains = sorted({x['chain_no'] for x in (out['result']['roadmap_nodes'] if out else [])})
        return dict(tier='ontology', id=eid, signal=s, scenario=sc, outcome=oid, stop=stop_of(sc, s, bool(oid)) if sc else None, concerns=self.p.events.concerns(eid),
                    membership=dict(m, pinned=self.p.events.pinned(eid)), affected_chains=[dict(no=no, name=self.p.W.chains[no]['name']) for no in chains])

    def ingest(self, body):
        if body.get('cluster'):
            s = self.p.ingest_cluster(body['cluster'])
        else:
            if not (body.get('title') or '').strip():
                raise ValueError('资讯标题不能为空')
            a = dict(body, id=body.get('id') or 'manual-' + hashlib.sha1((body['title'] + (body.get('content') or '')).encode()).hexdigest()[:10])
            s = self.p.ingest_article(a)
        self.p.process(s['id'])
        self.p.compute_findings()
        return self.event(s['id'])

    def replan(self, sid, body):
        ov = {k: body[k] for k in ('magnitude', 'duration', 'subtype', 'concept') if body.get(k) not in (None, '')}
        if 'magnitude' in ov:
            ov['magnitude'] = float(ov['magnitude'])
        if 'duration' in ov:
            ov['duration'] = int(ov['duration'])
        return self.p.plan(sid, ov)

    # ------------------------------------------------ 推演结论
    def outcomes(self, q):
        out = []
        for o in self.p.outcomes():
            r = o['result']
            s = self.p.signal(o['signal_ref']['id']) if o.get('signal_ref') else None
            out.append(dict(id=o['id'], origin=o['origin'], created_at=o['created_at'], request=o['request'], impact_count=r['impact_count'], max_peak=r['max_peak'],
                            engine_label=r['engine_label'], drops=[f"{c['chain']} {c['rating_now']}→{c['rating_after']}" for c in r['roadmap_chains'] if c['rating_drop'] > 0],
                            knowledge_status=o['knowledge_status'], staleness=self.p.staleness(o), concept_name=self.p.W.concepts.get(o['request']['concept'], {}).get('name'),
                            event=dict(id=s['id'], title=s['event']['title']) if s else None,
                            chains=sorted({x['chain_no'] for x in r['roadmap_nodes']})))
        return out

    def outcome(self, oid):
        o = self.p.outcome(oid)
        if not o:
            raise KeyError(oid)
        s = self.p.signal(o['signal_ref']['id']) if o.get('signal_ref') else None
        chains = sorted({x['chain_no'] for x in o['result']['roadmap_nodes']})
        return dict(o, staleness=self.p.staleness(o), event=dict(id=s['id'], title=s['event']['title'], type=s['event']['type']) if s else None,
                    chains=[dict(no=no, name=self.p.W.chains[no]['name'], rating=self.p.W.chains[no]['rating'], target=self.p.W.chains[no]['target']) for no in chains],
                    concept_name=self.p.W.concepts.get(o['request']['concept'], {}).get('name'))

    # ------------------------------------------------ 项目策划
    def chains(self, q):
        W = self.p.W
        cnt = Counter(r['chain'] for r in self.p.con.execute('SELECT chain FROM project'))
        hit = {}
        for o in self.p.outcomes():
            for x in o['result']['roadmap_nodes']:
                if x['downgrade'] > 0:
                    hit.setdefault(x['chain_no'], set()).add(o['id'])
        out = []
        for no, c in W.chains.items():
            ch = self.p.chain_doc(no)
            out.append(dict(no=no, name=c['name'], board=c['board'], track=c['track'], tier=c['tier'], rating=c['rating'], target=c['target'],
                            up=PL.R4.index(c['target']) - PL.R4.index(c['rating']) if c['rating'] in PL.R4 and c['target'] in PL.R4 else 0,
                            score=round(PL.chain_score(ch), 3), gaps=sum(1 for n in c['nodes'] if n['rating'] == '缺位'), nodes=len(c['nodes']),
                            projects=cnt.get(c['name'], 0), shocks=sorted(hit.get(no, ()))))
        return out

    def chain(self, no):
        W = self.p.W
        c = W.chains.get(no)
        if not c:
            raise KeyError(no)
        ch = self.p.chain_doc(no)
        sf = PL.shortfall(ch)
        ps = self.p.projects_of(no)
        anchors = {}
        for r in self.p.con.execute("SELECT * FROM identity WHERE relation IN ('node_anchor','node_concept') AND from_id LIKE ? AND rank=0 AND status != 'rejected'", (f'N:C{no:03d}-%',)):
            k = int(r['from_id'][-2:])
            a = anchors.setdefault(k, {})
            if r['relation'] == 'node_anchor':
                a['platform'] = dict(code=r['to_id'][2:], name=W.nodes[r['to_id'][2:]]['name'], status=r['status'])
            else:
                a.setdefault('concepts', []).append(dict(id=r['to_id'][2:], name=W.concepts.get(r['to_id'][2:], {}).get('name')))
        shocks = []
        for o in self.p.outcomes():
            d = [x for x in o['result']['roadmap_nodes'] if x['chain_no'] == no and x['downgrade'] > 0]
            if d:
                s = self.p.signal(o['signal_ref']['id']) if o.get('signal_ref') else None
                shocks.append(dict(outcome=o['id'], title=s['event']['title'] if s else f"工作台：{W.concepts.get(o['request']['concept'], {}).get('name')}",
                                   nodes=[dict(node=x['node'], name=x['node_name'], downgrade=x['downgrade']) for x in d], fresh=self.p.staleness(o)['fresh']))
        return dict(no=no, name=c['name'], board=c['board'], track=c['track'], tier=c['tier'], rating=c['rating'], target=c['target'], direction=c['direction'],
                    score=round(PL.chain_score(ch), 3), shortfall=dict(sf, nodes={str(k): v for k, v in sf['nodes'].items()}),
                    nodes=[dict(idx=i, name=n['name'], short=n['short'], category=n['category'], share=n['share'], rating=n['rating'] or None, firms=n['firm_list'][:6],
                                anchor=anchors.get(i), projects=sum(1 for p in ps if p['node'] == i)) for i, n in enumerate(c['nodes'])],
                    projects=ps, shocks=shocks, plans=self.p.plans(no))

    def plan_evaluate(self, body):
        no = int(body['chain_no'])
        return self.p.plan_evaluate(no, body.get('project_ids'), body.get('custom'), body.get('shock_outcome'))

    def plan_save(self, body):
        no = int(body['chain_no'])
        ev = self.p.plan_evaluate(no, body.get('project_ids'), body.get('custom'), body.get('shock_outcome'))
        return self.p.plan_save(dict(chain_no=no, name=body.get('name') or '方案', project_ids=body.get('project_ids'), custom=body.get('custom') or [],
                                     shock_outcome=body.get('shock_outcome'), result=dict(p_target=ev['p_target'], reached=ev['reached'], years=[{k: y[k] for k in ('year', 'rating', 'score')} for y in ev['years']])))

    # ------------------------------------------------ 大模型
    def _need(self, use):
        if not self.p.llm.available:
            raise LLMUnavailable('未配置大模型：在 config/llm.env 填写 LLM_API_KEY 后重启服务')
        if not self.p.llm.enabled(use):
            raise LLMUnavailable(f'大模型功能「{use}」在 config/llm.yaml 中未启用')

    def llm_extract(self, sid):
        self._need('extract')
        s = self.p.signal(sid)
        if not s:
            raise KeyError(sid)
        self.p.process(sid)
        self.p.compute_findings()
        return self.event(sid)

    def llm_explain(self, oid):
        self._need('explain')
        o = self.p.outcome(oid)
        if not o:
            raise KeyError(oid)
        s = self.p.signal(o['signal_ref']['id']) if o.get('signal_ref') else None
        return BR.explain(self.p.llm, o, s['event']['title'] if s else None)

    def llm_brief(self, body):
        self._need('brief')
        node = body.get('node')
        rows = [r for r in self.p.events.query('ontology', node=node)]
        outs = self.outcomes({})
        if node:
            ids = {r['id'] for r in rows}
            outs = [o for o in outs if o.get('event') and o['event']['id'] in ids]
        return BR.brief(self.p.llm, rows, outs, scope=(self.p.W.nodes[node]['name'] if node else '全部本体事件'))

    def llm_planner(self, body):
        self._need('planner')
        return PA.run(self.p, self.p.llm, int(body['chain_no']), body.get('shock_outcome'), body.get('brief') or '')

    # ------------------------------------------------ 多主体推演
    @property
    def swarm(self):
        if not hasattr(self, '_swarm'):
            self._swarm = SwarmManager(self.p)
        return self._swarm

    @property
    def workflows(self):
        if not hasattr(self, '_wf'):
            from wlp.agents.workflow import Workflows
            self._wf = Workflows(self.p, self.swarm)
        return self._wf

    def platform(self, q):
        if q.get('align'):
            from wlp.base import sync as SY
            return dict(info=self.p.platform_info(), align=SY.alignment(self.p))
        return self.p.platform_info()

    def expand(self, body):
        """逐期扩展推演（不预先生成子图）"""
        injections = body.get('injections') or []
        P = self.p
        r = P.expand(body.get('event_id'), body.get('node'), body.get('severity'), body.get('periods'), body.get('budget'),
                     inject=bool(body.get('inject', True)), concept=body.get('concept'))
        if injections:     # 调用方指定的事件：{at, node, kind: shock|duration|magnitude, value, why}
            from wlp.hub.sim import expanding as X
            src = P.platform_source()
            ev = [dict(at=int(i['at']), node=i.get('node'), kind=i.get('kind') or 'shock', value=i.get('value'),
                       why=i.get('why') or '人工注入', event_id=i.get('event_id')) for i in injections]
            r = X.run(body.get('node') or (P.scenario_of(body['event_id'])['anchor']['platform_node']), float(body.get('severity') or 0.7),
                      src, engine=body.get('engine') or 'supply_cut', periods=int(body.get('periods') or 12),
                      budget=body.get('budget'), events=ev)
            for n in r['nodes']:
                n['companies'] = [dict(id=f['company_id'], name=f['company_name'], products=f.get('products'), province=f.get('province'),
                                       city=f.get('city'), names=(f.get('product_names') or [])[:3]) for f in src.companies_at(n['code'])[:8]]
            r['platform'] = dict(kind=src.kind, version=src.version(), calls=src.calls)
        return r

    def swarm_detail(self, sid):
        s = self.swarm.get(sid)
        if not s:
            raise KeyError(sid)
        s['staleness'] = self.swarm.staleness(s)
        o = self.p.outcome(s['outcome_id'])
        s['outcome_brief'] = dict(id=o['id'], engine_label=o['result']['engine_label'], concept=o['request']['concept'], magnitude=o['request']['magnitude'],
                                  duration=o['request']['duration'], event=self.outcome(o['id']).get('event')) if o else None
        s['llm'] = self.p.llm.enabled('swarm')
        # 图谱化展示：冲击结论里的产品依赖子图，前端与主体、逐期行动合成一张推演图谱
        if o:
            r = o['result']
            s['graph'] = dict(nodes=r.get('nodes') or {}, edges=r.get('edges') or [], hits=r.get('hits') or [], source=o['request']['concept'])
        return s

    # ------------------------------------------------ 统一推演
    def run_start(self, body):
        o = body.get('origin') or {}
        P = self.p
        r = P.runs.start(o, body.get('title'))
        r = P.runs.locate(r['id'])
        if body.get('agents') is not None:
            P.runs.configure(r['id'], dict(agents=body.get('agents')))
        if body.get('play', True) is not False and r['spec'] and (r['locate'] or {}).get('ready', True):
            r = P.runs.simulate(r['id'], None, body.get('agents'))
        return self.run_detail(r['id'])

    def run_detail(self, rid):
        P = self.p
        r = P.runs.get(rid)
        if not r:
            raise KeyError(rid)
        r['staleness'] = P.runs.staleness(r)
        r['phases'] = __import__('wlp.hub.run', fromlist=['PHASES']).PHASES
        return r

    def run_catalog(self, q):
        """起点目录：可直接推演的本体事件、可选的产品环节（依赖图上）、产业链（含项目数）、情景类型"""
        from wlp.hub.sim.rules import SCENARIO_TYPES
        P, W = self.p, self.p.W
        evs = []
        for e in P.events.all():
            sc = P.scenario_of(e['id'])
            if not sc or sc['mapping']['simulable'] == 'no':
                continue
            bl = [x for x in sc['readiness']['blocking'] if not x.startswith(('缺少冲击强度', '缺少持续期'))]
            miss = [x[:4].replace('缺少', '') for x in sc['readiness']['blocking'] if x.startswith(('缺少冲击强度', '缺少持续期'))]
            a = sc['anchor']['concept']
            rc = P.runs.reach(a, sc['mapping']['engine']) if a and sc['mapping']['engine'] else None
            evs.append(dict(id=e['id'], title=e['title'], type=e['type'], reported_at=e['reported_at'], ready=not bl and bool(a), defaults=miss,
                            reach=rc and rc['reachable'], reach_note=rc and rc['note'],
                            anchor=sc['anchor']['concept_name'], subtype=sc['mapping']['subtype_label'],
                            magnitude=(sc['params']['magnitude'] or {}).get('value'), duration=(sc['params']['duration'] or {}).get('value'),
                            blocking=bl[:2]))
        evs.sort(key=lambda x: (not x['ready'], str(x['reported_at'] or '')), reverse=False)
        _n = __import__('wlp.hub.sim', fromlist=['net_of']).net_of(W)
        used = {e.source for e in _n.edges} | {e.target for e in _n.edges}
        concepts = [dict(id=c, name=x['name'], group=x['group_name'], node=(W.concept_anchor.get(c) or {}).get('l4_name'),
                         chains=len(W.concept_roadmap.get(c, []))) for c, x in W.concepts.items() if c in used]
        cnt = Counter(r['chain'] for r in P.con.execute('SELECT chain FROM project'))
        chains = [dict(no=no, name=c['name'], rating=c['rating'], target=c['target'], tier=c['tier'], projects=cnt.get(c['name'], 0),
                       nodes=[dict(idx=i, short=n['short'], rating=n['rating']) for i, n in enumerate(c['nodes'])]) for no, c in W.chains.items()]
        engines = [dict(id=k, label=v['label'], direction=v['direction'], sign=v['sign'], desc=v['desc']) for k, v in SCENARIO_TYPES.items()]
        from wlp.hub.sim import rules_v2 as R2
        from wlp.hub import sim as SIM
        net = SIM.net_of(W)
        for c in concepts:
            c['down'], c['up'] = len(net.down.get(c['id'], [])), len(net.up.get(c['id'], []))
        return dict(events=evs, concepts=concepts, chains=chains, engines=engines, presets=R2.catalog())

    # ------------------------------------------------ 编排层：智能体与任务
    def agents(self, q):
        """编排层概览：各智能体读写中枢的什么、工作记忆规模、最近任务"""
        con = self.p.con
        cnt = lambda sql: con.execute(sql).fetchone()[0]
        A = [
            dict(key='event_agent', name='产业事件智能体', reads='底座原库 · 事件模型 · 世界对象', writes='事件提案 → 中枢准入（event / event_concern）· 情景草稿',
                 memory=dict(perception=cnt('SELECT COUNT(*) FROM ag_perception'), findings=cnt('SELECT COUNT(*) FROM ag_finding')), code='wlp/agents/event_agent/'),
            dict(key='impact', name='推演智能体', reads='情景 · 依赖图 · 链与项目', writes='影响推演结果（sim_run kind=impact）',
                 memory=dict(), count=cnt("SELECT COUNT(*) FROM sim_run WHERE kind='impact'"), code='wlp/hub/sim/ · wlp/platform.py'),
            dict(key='swarm', name='主体智能体群', reads='影响推演结果 · 企业挂接 · 行动目录', writes='多主体推演结果与采取的行动（sim_run kind=swarm）',
                 memory=dict(sims=cnt('SELECT COUNT(*) FROM ag_swarm')), count=cnt("SELECT COUNT(*) FROM sim_run WHERE kind='swarm'"), code='wlp/agents/swarm/'),
            dict(key='planner', name='策划智能体', reads='链图 · 项目 · 推演结果', writes='方案（plan_record）', memory=dict(), count=cnt('SELECT COUNT(*) FROM plan_record'), code='wlp/agents/planner.py · wlp/hub/plan.py'),
            dict(key='monitor', name='AI 态势监测智能体', reads='平台本体（链、链节点、产业节点、企业）作为关注点 · 全网检索', writes='监测动态库（数据底座 monitor_*：动态、归链、分类、因果链、简报）；不写中枢事件',
                 memory=dict(items=cnt('SELECT COUNT(*) FROM monitor_item'), causal=cnt('SELECT COUNT(*) FROM monitor_causal'), briefs=cnt('SELECT COUNT(*) FROM monitor_brief')),
                 code='wlp/agents/monitor/'),
            dict(key='ontology_agent', name='本体演化 Agent', reads='监测动态库 · 链节点清单 · 企业库',
                 writes='本体演化提案（monitor_ontology_proposal）与演化图边（monitor_ontology_edge）；不改核心本体',
                 memory=dict(proposals=cnt("SELECT COUNT(*) FROM monitor_ontology_proposal WHERE payload_json LIKE '%\"agent\"%'"),
                             edges=cnt('SELECT COUNT(*) FROM monitor_ontology_edge'),
                             accepted=cnt("SELECT COUNT(*) FROM monitor_ontology_edge WHERE status='accepted'")),
                 code='wlp/agents/monitor/ontology_agent.py'),
            dict(key='workflow', name='工作流', reads='各智能体产物的编号', writes='不写中枢（只编排）', memory=dict(), count=cnt("SELECT COUNT(*) FROM ag_task WHERE agent='workflow'"), code='wlp/agents/workflow.py'),
            dict(key='brief', name='报告 / 解读智能体', reads='推演结果 · 事件 · 方案', writes='不写中枢（只读）', memory=dict(), code='wlp/agents/brief.py · wlp/agents/swarm/agents.py'),
        ]
        return dict(agents=A, llm=dict(calls=cnt('SELECT COUNT(*) FROM llm_call')),
                    tasks=self.p.orch.tasks(limit=20))

    def perception(self, eid):
        r = self.p.con.execute('SELECT doc, at FROM ag_perception WHERE event_id=?', (eid,)).fetchone()
        if not r:
            raise KeyError(eid)
        return dict(event_id=eid, at=r['at'], perception=json.loads(r['doc']), concerns=self.p.events.concerns(eid))

    # ------------------------------------------------ 治理
    def identity(self, q):
        rel = (q.get('relation') or ['concept_anchor'])[0]
        st = (q.get('status') or [''])[0]
        W = self.p.W
        rows = [dict(r) for r in self.p.con.execute('SELECT * FROM identity WHERE relation=? ORDER BY from_id, rank', (rel,))]
        dec = {(r['from_id'], r['to_id']): dict(r) for r in self.p.con.execute('SELECT * FROM decision WHERE relation=?', (rel,))}
        groups = {}
        for r in rows:
            g = groups.setdefault(r['from_id'], dict(from_id=r['from_id'], options=[]))
            r['decision'] = dec.get((r['from_id'], r['to_id']))
            code = r['to_id'][2:]
            r['to_name'] = W.nodes[code]['name'] if r['to_id'].startswith('P:') else W.concepts.get(code, {}).get('name') if r['to_id'].startswith('C:') else W.enterprises.get(code, {}).get('name')
            g['options'].append(r)

        def name_of(fid):
            k = fid[2:]
            if fid.startswith('C:'):
                return W.concepts[k]['name'], W.concepts[k]['group_name']
            ch = W.chains[int(k[1:4])]
            return ch['nodes'][int(k[6:])]['short'], ch['name']
        out = []
        for g in groups.values():
            act = next((o for o in g['options'] if o['rank'] == 0), None)
            g['status'] = act['status'] if act else 'rejected'
            g['name'], g['group'] = name_of(g['from_id'])
            g['roadmap'] = len(W.concept_roadmap.get(g['from_id'][2:], [])) if rel == 'concept_anchor' else None
            if not st or g['status'] == st or (st == 'decided' and any(o['decision'] for o in g['options'])):
                out.append(g)
        if rel == 'concept_anchor':
            for cid, c in W.concepts.items():
                if 'C:' + cid not in groups and st in ('', 'unmapped'):
                    out.append(dict(from_id='C:' + cid, name=c['name'], group=c['group_name'], status='unmapped', options=[], roadmap=len(W.concept_roadmap.get(cid, []))))
        return dict(relation=rel, version=W.crosswalk_version, rows=out)

    def decide(self, body):
        before = self.p.W.crosswalk_version
        with self.p.lock:
            governance.decide(self.p.con, body['relation'], body['from'], body['to'], body.get('decision'), body.get('by') or 'platform-user', body.get('note') or '')
            self.p.reload()
        stale = [o['id'] for o in self.p.outcomes() if not self.p.staleness(o)['fresh']]
        return dict(crosswalk_before=before, crosswalk_after=self.p.W.crosswalk_version, stale_outcomes=stale)

    def concepts(self, q):
        W = self.p.W
        used = {e['upstream'] for e in W.dependencies} | {e['downstream'] for e in W.dependencies}
        return [dict(id=c, name=x['name'], group=x['group_name'], anchored=c in W.concept_anchor) for c, x in W.concepts.items() if c in used]

    def ontology(self, q):
        o = SC.ontology()
        return dict(version=o['version'], subtypes=o['subtypes'], families=o.get('families'),
                    types=[dict(type=t['awareness_type'], family=t['family'], simulable=t['simulable'], subtype=(t.get('scenario') or {}).get('subtype'),
                                cues=t.get('direction_cues') or {}, reason=t.get('reason') or t.get('note') or '') for t in o['types']],
                    store=self.p.events.stats())

    # ------------------------------------------------ 路由
    def route(self, method, path, q, body, headers=None, basic_ok=False):
        m = lambda pat: re.fullmatch(pat, path)
        P = self.p
        if path.startswith('/api/monitor/') or path.startswith('/api/oag/v1/'):
            from wlp.agents.monitor import api as MA
            if path.startswith('/api/oag/v1/') and method != 'GET' and not (method == 'POST' and path == '/api/oag/v1/ask'):
                raise KeyError(path)
            return MA.handle(self, method, path, q, body, headers=headers, basic_ok=basic_ok)
        if method == 'GET':
            if path == '/api/world': return self.world(q)
            if (x := m(r'/api/nodes/([^/]+)')): return self.node(unquote(x.group(1)))
            if path == '/api/events': return self.events(q)
            if path == '/api/events/stats': return P.events.stats()
            if (x := m(r'/api/events/(.+)')): return self.event(unquote(x.group(1)))
            if path == '/api/outcomes': return self.outcomes(q)
            if (x := m(r'/api/outcomes/([^/]+)')): return self.outcome(unquote(x.group(1)))
            if path == '/api/chains': return self.chains(q)
            if (x := m(r'/api/chains/(\d+)')): return self.chain(int(x.group(1)))
            if path == '/api/plans': return P.plans(int(q['chain'][0]) if q.get('chain') else None)
            if path == '/api/findings': return P.findings()
            if path == '/api/alerts': return P.alert_rules()
            if path == '/api/identity': return self.identity(q)
            if path == '/api/concepts': return self.concepts(q)
            if path == '/api/ontology': return self.ontology(q)
            if path == '/api/hub/model': return self.hub_model(q)
            if path == '/api/agents': return self.agents(q)
            if path == '/api/workflows': return dict(steps=self.workflows.steps(), items=self.workflows.list())
            if (x := m(r'/api/workflows/([\w-]+)')):
                w = self.workflows.get(x.group(1))
                if not w:
                    raise KeyError(x.group(1))
                return w
            if (x := m(r'/api/agents/tasks/([\w-]+)')):
                t = P.orch.task(x.group(1))
                if not t:
                    raise KeyError(x.group(1))
                return t
            if (x := m(r'/api/agents/logs/([\w.-]+)')): return P.orch.logs(x.group(1), int(q['from'][0]) if q.get('from') else 0)
            if (x := m(r'/api/agents/event_agent/perception/([^/]+)')): return self.perception(unquote(x.group(1)))
            if path == '/api/health': return dict(ok=True, world=P.W.version)
            if path == '/api/llm': return P.llm.info()
            if path == '/api/platform': return self.platform(q)
            if path == '/api/runs': return P.runs.list()
            if path == '/api/runs/catalog': return self.run_catalog(q)
            if (x := m(r'/api/runs/chain/(\d+)')): return P.project_designer.chain_view(int(x.group(1)))
            if (x := m(r'/api/runs/reach/([\w.]+)')): return P.runs.reach(x.group(1), (q.get('engine') or ['supply_cut'])[0])
            if (x := m(r'/api/runs/([\w-]+)')): return self.run_detail(x.group(1))
            if path == '/api/swarm': return self.swarm.list(q['outcome'][0] if q.get('outcome') else None)
            if (x := m(r'/api/swarm/tasks/([\w-]+)')):
                t = self.swarm.task(x.group(1))
                if not t:
                    raise KeyError(x.group(1))
                return t
            if (x := m(r'/api/swarm/([\w-]+)/logs')): return self.swarm.logs(x.group(1), int(q['from'][0]) if q.get('from') else 0)
            if (x := m(r'/api/swarm/([\w-]+)')): return self.swarm_detail(x.group(1))
        if method == 'POST':
            if path == '/api/ingest': return self.ingest(body)
            if path == '/api/runs': return self.run_start(body)
            if (x := m(r'/api/runs/chain/(\d+)/ideas')):
                return P.project_designer.ideas(int(x.group(1)), None if body.get('node_idx') in (None, '') else int(body['node_idx']), int(body.get('n') or 3), body.get('hint') or '')
            if (x := m(r'/api/runs/chain/(\d+)/preview')):
                no = int(x.group(1)); ds = [P.project_designer.normalize(no, d) for d in body.get('designs') or []]
                return dict(designs=ds, chain=P.project_designer.chain_effect(no, ds))
            if (x := m(r'/api/runs/([\w-]+)/locate')):
                P.runs.locate(x.group(1), {k: body[k] for k in ('magnitude', 'duration', 'subtype', 'concept', 'preset') if body.get(k) not in (None, '')} or None)
                return self.run_detail(P.runs.simulate(x.group(1))['id'])
            if (x := m(r'/api/runs/([\w-]+)/simulate')):
                patch = {k: body.get(k) for k in ('severity', 'duration', 'periods') if body.get(k) not in (None, '')}
                return self.run_detail(P.runs.simulate(x.group(1), patch or None, body.get('agents'))['id'])
            if (x := m(r'/api/runs/([\w-]+)/interventions/([\w-]+)/delete')):
                P.runs.remove_intervention(x.group(1), x.group(2))
                return self.run_detail(P.runs.simulate(x.group(1))['id'])
            if (x := m(r'/api/runs/([\w-]+)/interventions')):
                P.runs.intervene(x.group(1), body)
                return self.run_detail(P.runs.simulate(x.group(1))['id'])
            if (x := m(r'/api/runs/([\w-]+)/report')): return dict(report=P.runs.report(x.group(1)), run=self.run_detail(x.group(1)))
            if (x := m(r'/api/runs/([\w-]+)/delete')): return P.runs.delete(x.group(1))
            if (x := m(r'/api/runs/([\w-]+)/play')): return P.runs.play(x.group(1), not body.get('slow'))   # 默认一次算完写日志，由界面控制播放节奏
            if (x := m(r'/api/runs/([\w-]+)/config')): P.runs.configure(x.group(1), body); return self.run_detail(x.group(1))
            if (x := m(r'/api/runs/([\w-]+)/iv')):          # 只登记干预，不推演（界面随后调 play 播放）
                P.runs.intervene(x.group(1), body); return self.run_detail(x.group(1))
            if (x := m(r'/api/runs/([\w-]+)/ivdel/([\w-]+)')):
                P.runs.remove_intervention(x.group(1), x.group(2)); return self.run_detail(x.group(1))
            if path == '/api/swarm': return self.swarm.create(body['outcome'], body.get('policy') or 'rule', body.get('injections'))
            if (x := m(r'/api/swarm/([\w-]+)/(prepare|start|report)')):
                sid, op = x.group(1), x.group(2)
                if op == 'report':
                    self._need('swarm')
                return dict(task_id=getattr(self.swarm, op)(sid))
            if (x := m(r'/api/swarm/([\w-]+)/interview')):
                self._need('swarm')
                return self.swarm.interview(x.group(1), body['agent'], body.get('question') or '你如何应对这次冲击？')
            if (x := m(r'/api/swarm/([\w-]+)/chat')):
                self._need('swarm')
                return self.swarm.chat(x.group(1), body['message'])
            if (x := m(r'/api/swarm/([\w-]+)/inject')): return self.swarm.inject(x.group(1), body['period'], body['kind'], body['value'])
            if (x := m(r'/api/events/([^/]+)/extract')): return self.llm_extract(unquote(x.group(1)))
            if (x := m(r'/api/outcomes/([^/]+)/explain')): return self.llm_explain(unquote(x.group(1)))
            if path == '/api/brief': return self.llm_brief(body)
            if path == '/api/plan/agent': return self.llm_planner(body)
            if path == '/api/events/promote':
                r = P.events.promote(body['store'], body['record_id'])
                P.compute_findings()
                return self.event(r['id'])
            if path == '/api/events/sweep':
                r = P.events.sweep(body.get('as_of'))
                P.compute_findings()
                return r
            if (x := m(r'/api/events/([^/]+)/demote')):
                r = P.events.demote(unquote(x.group(1)))
                P.compute_findings()
                return r
            if (x := m(r'/api/events/([^/]+)/plan')): return self.replan(unquote(x.group(1)), body)
            if (x := m(r'/api/scenarios/([^/]+)/simulate')):
                o = P.simulate_scenario(unquote(x.group(1)))
                P.compute_findings()
                return self.outcome(o['id'])
            if path == '/api/simulate':
                req = dict(concept=body['concept'], engine=body['engine'], magnitude=float(body['magnitude']), duration=int(body['duration']), polarity=int(body.get('polarity') or -1))
                if body.get('save'):
                    o = P.simulate_free(req, body.get('subject'), save=True)
                    return self.outcome(o['id'])
                return P.simulate_free(req, body.get('subject'))
            if (x := m(r'/api/outcomes/([^/]+)/replay')): return P.replay(unquote(x.group(1)))
            if path == '/api/plan/evaluate': return self.plan_evaluate(body)
            if path == '/api/plans': return self.plan_save(body)
            if path == '/api/identity/decide': return self.decide(body)
            if path == '/api/sim/expand': return self.expand(body)
            if path == '/api/platform/snapshot':     # 用本地世界数据生成平台形状的快照（拿到平台密钥前的过渡）
                from wlp.base import ichainworld as ICP
                return ICP.build_snapshot_from_world(P.W, ICP.ROOT / ICP.settings()['snapshot'])
            if path == '/api/run': return P.run_corpus()
            if path == '/api/workflows':
                if 'report' in (body.get('steps') or []):
                    self._need('swarm')
                return self.workflows.start(body['event_id'], body.get('steps'), body.get('policy') or 'rule')
            if path == '/api/agents/event_agent/scan':
                from wlp.agents.event_agent.agent import scan_task
                return dict(task_id=scan_task(P, body.get('as_of')))
        raise KeyError(path)


def serve(host='127.0.0.1', port=8780, db=None):
    _warm()
    app = App(Platform(db))
    auth_user = (os.getenv('WLP_AUTH_USER') or '').strip()
    auth_password = os.getenv('WLP_AUTH_PASSWORD') or ''
    auth_header = (
        'Basic ' + base64.b64encode(f'{auth_user}:{auth_password}'.encode()).decode()
        if auth_user and auth_password
        else None
    )

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype='application/json; charset=utf-8'):
            # OAG 只读接口走 Bearer（在 monitor.api 内校验），不在这里要求 Basic。
            oag_path = urlparse(self.path).path
            oag = oag_path.startswith('/api/oag/v1/') and (self.command == 'GET' or (self.command == 'POST' and oag_path == '/api/oag/v1/ask'))
            if auth_header and not oag and not secrets.compare_digest(self.headers.get('Authorization', ''), auth_header):
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="OntoFlow"')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _api(self, method):
            u = urlparse(self.path)
            try:
                n = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(n) or b'{}') if n else {}
                basic_ok = bool(auth_header and secrets.compare_digest(
                    self.headers.get('Authorization', ''), auth_header))
                # 平台共用同一个 SQLite 连接（check_same_thread=False）；多个浏览器
                # 请求并发时（例如事件页同时拉列表/统计/详情）会互相踩游标。
                # 路由层统一用 Platform.lock 串行化，写路径本身也依赖这把可重入锁。
                with app.p.lock:
                    out = app.route(method, u.path, parse_qs(u.query), body,
                                    headers=dict(self.headers), basic_ok=basic_ok)
                self._send(200, json.dumps(out, ensure_ascii=False).encode())
            except AuthError as e:
                self._send(401, json.dumps(dict(error=str(e)), ensure_ascii=False).encode())
            except RateLimited as e:
                self._send(429, json.dumps(dict(error=str(e)), ensure_ascii=False).encode())
            except LLMUnavailable as e:
                self._send(503, json.dumps(dict(error=str(e), llm=False), ensure_ascii=False).encode())
            except LLMError as e:
                self._send(502, json.dumps(dict(error=f'大模型调用失败：{e}'), ensure_ascii=False).encode())
            except KeyError as e:
                self._send(404, json.dumps(dict(error=f'未找到：{e}'), ensure_ascii=False).encode())
            except ValueError as e:
                self._send(400, json.dumps(dict(error=str(e)), ensure_ascii=False).encode())
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._send(500, json.dumps(dict(error=f'{type(e).__name__}: {e}'), ensure_ascii=False).encode())

        def do_GET(self):
            u = urlparse(self.path)
            if u.path.startswith('/api/'):
                return self._api('GET')
            f = (WEB / (u.path.lstrip('/') or 'index.html')).resolve()
            if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
                return self._send(404, b'not found', 'text/plain')
            self._send(200, f.read_bytes(), (mimetypes.guess_type(f.name)[0] or 'application/octet-stream') + ('; charset=utf-8' if f.suffix in ('.html', '.js', '.css') else ''))

        def do_POST(self):
            self._api('POST')

    srv = ThreadingHTTPServer((host, port), H)
    print(f'网链世界平台：http://{host}:{port}/  （世界 {app.p.W.version}）', flush=True)
    srv.serve_forever()
