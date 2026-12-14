"""platform.py —— 三层装配：数据底座 · 本体中枢 · 群体智能编排层

  base         数据底座（wlp/base/sources.py）：原库只读连接、收件箱、访问审计
  events       本体中枢 · 产业事件（wlp/hub/events.py）：准入 / 退出 / 引用保护 / 跨源查询
  event_agent  产业事件智能体（wlp/agents/event_agent/）：提案、抽取、即时识别、监测发现与预警
  orch         编排层公共机制（wlp/agents/orchestrator.py）：任务、日志
  llm          编排层模型网关（wlp/agents/llm.py）

中枢写入规则：
  事实区（世界对象、事件、对照）  只经本体构建（import）、事件准入（events.admit）、治理确认（governance.decide）
  假设区（情景、推演结果、方案）  经 store.guard_hypothesis 写入；写事实区会被拒绝（ZoneViolation）

对外接口（api.py、测试、命令行用）：
  process(eid)                      事件 → 情景 →（就绪则）影响推演
  plan / simulate_scenario / simulate_free / outcome / staleness / replay
  plan_evaluate / plan_save         项目策划（可叠加推演结果）
  findings / alert_rules            委托产业事件智能体
  reset / run_corpus                复位与批处理
"""
from __future__ import annotations

import json
import threading
from collections import Counter
from datetime import datetime, timezone

from wlp.agents.event_agent import perceive as PC
from wlp.agents.event_agent.agent import EventAgent, level_of  # noqa: F401  (level_of 供外部沿用)
from wlp.agents.llm import Client
from wlp.agents.orchestrator import Orchestrator
from wlp.base import ichainworld as ICP
from wlp.base.sources import INBOX, Base
from wlp.hub import model as HM
from wlp.hub import plan as PL
from wlp.hub import scenario as SC
from wlp.hub import sim
from wlp.hub.events import EventHub
from wlp.hub.store import RUNTIME_TABLES, World, connect, guard_hypothesis, meta_get, meta_set
from wlp.util import DB_PATH, digest

AT = '2026-12-01T10:00:00+08:00'
STOPS = [('本体：不可推演', lambda sc, s: sc['mapping']['simulable'] == 'no'),
         ('推演：算子缺失', lambda sc, s: any('暂不可计算' in b for b in sc['readiness']['blocking'])),
         ('感知：对不上对象', lambda sc, s: not sc['anchor']['concept'] and s['object_binding']['status'] == 'unbound'),
         ('对照：落不到依赖图', lambda sc, s: not sc['anchor']['concept']),
         ('情景：缺参数或方向', lambda sc, s: not sc['readiness']['ready'])]


def stop_of(sc, s, has_out):
    if has_out:
        return '已推演'
    return next((k for k, f in STOPS if f(sc, s)), '待推演')


def _months_between(a: str, b: str) -> int | None:
    """两个日期相差几个月（一期 = 一月），用于把后续事件排到推演的某一期"""
    try:
        from datetime import date
        da, db = date.fromisoformat(a), date.fromisoformat(b)
    except (ValueError, TypeError):
        return None
    return (db.year - da.year) * 12 + (db.month - da.month) + (1 if db.day >= da.day else 0)


class Platform:
    RUNTIME_TABLES = RUNTIME_TABLES

    def __init__(self, db=None):
        self.db_path = db or DB_PATH
        self.con = connect(db)
        self.lock = threading.RLock()
        self.reload()
        self.base = Base(self.con, self.lock)
        self.llm = Client(self.con)
        self.orch = Orchestrator(self.con, self.lock)
        self.event_agent = EventAgent(self)
        self.events = EventHub(self)
        self.hyp = guard_hypothesis(self.con, writer='推演 / 策划')

    def reload(self):
        with self.lock:
            self.W = World(self.con)
            if hasattr(self, 'event_agent'):
                self.event_agent.reset_cache()

    @property
    def project_designer(self):
        """项目策划（wlp/hub/project.py）：链 → 节点 → 项目草案（自定义 / 大模型生成）→ 推演干预与链位势"""
        if not hasattr(self, '_pj'):
            from wlp.hub.project import Projects
            self._pj = Projects(self)
        return self._pj

    @property
    def runs(self):
        """统一推演（wlp/hub/run.py）：起点 → 定位 → 推演 → 干预 → 报告，一个对象走完"""
        if not hasattr(self, '_runs'):
            from wlp.hub.run import Runs
            self._runs = Runs(self)
        return self._runs

    @property
    def linker(self):
        return self.event_agent.linker

    # ---------------------------------------------------------- 中枢：事件（事实区）
    def ingest_article(self, a: dict, at: str | None = None) -> dict:
        """平台新接入的资讯：原文存底座收件箱，事件智能体提案，中枢准入"""
        return self.events.ingest(a, at)

    def ingest_cluster(self, c: dict, at: str | None = None) -> dict:
        return self.events.ingest(dict(c, id=c['cluster_id']), at)

    def signal(self, eid: str) -> dict | None:
        """事件的信号视图：中枢事件 + concerns + 事件智能体的识别记录"""
        ev = self.events.get(eid)
        if not ev:
            return None
        r = self.con.execute('SELECT doc FROM ag_perception WHERE event_id=?', (eid,)).fetchone()
        return PC.assemble(ev, self.events.concerns(eid), json.loads(r['doc']) if r else None)

    def signals(self) -> list:
        return [self.signal(e['id']) for e in self.events.all()]

    # ---------------------------------------------------------- 平台数据源（iChainWorld）与逐期扩展推演
    def platform_source(self):
        """平台数据源（有密钥走开放 API，否则读快照）；按配置缓存，配置变了重建"""
        cfg = ICP.settings()
        key = (cfg.get('mode'), cfg.get('api_key') and 'key' or '', cfg.get('snapshot'), cfg.get('space'))
        if getattr(self, '_psrc_key', None) != key:
            try:
                self._psrc = ICP.open_source(cfg)
            except ICP.PlatformError:
                if cfg.get('api_key') or (cfg.get('mode') or 'auto') == 'api':
                    raise
                # 没有平台密钥、也没有快照：用本地世界数据现场生成一份平台形状的快照（与 `python -m wlp platform snapshot` 相同）
                ICP.build_snapshot_from_world(self.W, ICP.ROOT / cfg['snapshot'])
                self._psrc = ICP.open_source(cfg)
            self._psrc_key = key
        return self._psrc

    def platform_info(self) -> dict:
        try:
            return dict(ok=True, **self.platform_source().stats())
        except ICP.PlatformError as e:
            return dict(ok=False, error=str(e), snapshot_hint='python -m wlp platform snapshot')

    def events_after(self, eid: str, horizons: int) -> list:
        """态势注入：源事件之后（按发生时间，月为期、上限 horizons）的其他可推演事件，涉及某个节点 → 一次追加冲击。
        只取有节点锚点、情景可计算的事件；值取情景强度。同一节点多次出现只取最强的一次。"""
        src = self.events.get(eid)
        if not src:
            return []
        t0 = str(src.get('occurred_at') or src.get('admitted_at') or '')[:10]
        out, best = [], {}
        for e in self.events.all():
            if e['id'] == eid or not e.get('occurred_at'):
                continue
            sc = self.scenario_of(e['id'])
            if not sc or not sc['readiness']['ready'] or sc['mapping']['simulable'] == 'no':
                continue
            node = (sc['anchor'] or {}).get('platform_node')
            if not node:
                continue
            at = _months_between(t0, str(e['occurred_at'])[:10])
            if at is None or at < 0 or at > horizons:
                continue
            v = float(sc['params']['magnitude']['value'])
            if node in best and best[node]['value'] >= v:
                continue
            best[node] = dict(at=at, node=node, kind='shock', value=v, event_id=e['id'], why=f"态势感知：{e['title'][:40]}（{sc['mapping']['subtype_label']}）")
        out = sorted(best.values(), key=lambda x: (x['at'], x['node']))
        return out

    def expand(self, eid: str | None = None, node: str | None = None, severity: float | None = None, periods: int | None = None,
               budget: int | None = None, inject: bool = True, concept: str | None = None) -> dict:
        """逐期扩展推演：从冲击源开始，每期只向平台取前沿节点的邻居；可把态势感知的后续事件在对应期注入。
        结果只算不存（要存为推演结果时由调用方 save）。"""
        from wlp.hub.sim import expanding as X
        sc = self.scenario_of(eid) if eid else None
        if eid and not sc:
            raise KeyError(eid)
        if sc:
            node = node or (sc['anchor'] or {}).get('platform_node')
            sev = severity if severity is not None else float(sc['params']['magnitude']['value'])
            periods = periods or max(int(sc['params']['duration']['value']) + 6, 12)
        if not node and concept:          # 假设分析：由产品概念经身份对照找到平台节点
            node = (self.W.concept_anchor.get(concept) or {}).get('node')
        if not node:
            raise ValueError('需要一个平台产业节点编码（4.x.y.z）、一条有节点锚点的事件，或一个能对照到平台节点的产品概念')
        sev = float(sev if sev is not None else 0.7)
        src = self.platform_source()
        events = self.events_after(eid, periods) if (eid and inject) else []
        r = X.run(node, sev, src, engine=(sc or {}).get('mapping', {}).get('engine') or 'supply_cut',
                  periods=periods, budget=budget, events=events)
        # 企业：节点进图时再去平台取挂在它上面的企业（主体随节点进场）
        for n in r['nodes']:
            n['companies'] = [dict(id=f['company_id'], name=f['company_name'], products=f.get('products'), province=f.get('province'),
                                   city=f.get('city'), names=(f.get('product_names') or [])[:3]) for f in src.companies_at(n['code'])[:8]]
        r['scenario_id'] = sc['id'] if sc else None
        r['event_id'] = eid
        r['platform'] = dict(kind=src.kind, version=src.version(), calls=src.calls)
        r['knowledge_status'] = 'I'
        return r

    # ---------------------------------------------------------- 中枢：情景与推演结果（假设区）
    def process(self, eid: str, at: str | None = None) -> dict:
        """事件 → 情景 →（就绪则）推演。返回 {scenario, outcome}"""
        sc = self.plan(eid, at=at)
        o = self.simulate_scenario(sc['id'], at) if sc['readiness']['ready'] else None
        return dict(scenario=sc, outcome=o)

    def plan(self, eid: str, override: dict | None = None, at: str | None = None) -> dict:
        """中枢函数 event_to_scenario：事件（+ 人工补充 / 事件智能体的模型抽取）→ 情景"""
        with self.lock:
            s = self.signal(eid)
            if not s:
                raise KeyError(eid)
            sc = SC.build(self.W, s, at, override, self.event_agent.extract(s))
            sc['ontology']['rules'] = HM.rules_digest()
            sc['digest'] = digest(sc)
            self.hyp('INSERT OR REPLACE INTO scenario(id, event_id, doc, digest, created_at) VALUES(?,?,?,?,?)',
                     (sc['id'], eid, json.dumps(sc, ensure_ascii=False), sc['digest'], sc['created_at']))
            self.con.commit()
            return sc

    def extract(self, s: dict) -> dict | None:
        return self.event_agent.extract(s)

    def prefetch_extract(self, sids: list, workers: int = 4) -> int:
        return self.event_agent.prefetch_extract(sids, workers)

    def save_sim_run(self, doc: dict, kind: str, scenario_id: str | None = None, parent_id: str | None = None, origin: str | None = None):
        self.hyp('INSERT OR REPLACE INTO sim_run(id, kind, scenario_id, parent_id, origin, doc, digest, created_at) VALUES(?,?,?,?,?,?,?,?)',
                 (doc['id'], kind, scenario_id, parent_id, origin, json.dumps(doc, ensure_ascii=False), doc.get('digest'), doc['created_at']))

    def _outcome(self, sc_doc: dict | None, req: dict, subject: str | None, origin: str, at: str | None, sig: dict | None) -> dict:
        r = sim.run(self.W, req, subject)
        ks = max([(sc_doc or {}).get('knowledge_status', 'H'), 'I', 'H'], key='FCIH'.index)
        oid = (sc_doc['id'].replace('SCN-', 'OUT-') if sc_doc else 'OUT-free-' + digest(dict(req=req, subject=subject, w=self.W.crosswalk_version))[:10])
        o = dict(kind='wlp.outcome', id=oid, origin=origin, created_at=at or datetime.now(timezone.utc).isoformat(timespec='seconds'),
                 scenario_ref=dict(id=sc_doc['id'], digest=sc_doc['digest']) if sc_doc else None,
                 signal_ref=dict(id=sig['id'], digest=sig['digest']) if sig else None,
                 request=dict(req, subject=subject),
                 premises=dict(engine=sim.ENGINE_ID, engine_digest=sim.engine_digest(), world=self.W.version, crosswalk=self.W.crosswalk_version,
                               lianjian=meta_get(self.con, 'lianjian_version'), rules=HM.rules_digest()),
                 result={k: r[k] for k in ('engine_type', 'engine_label', 'direction', 'view', 'params', 'impact_count', 'max_peak', 'hits', 'edges', 'nodes', 'resilience',
                                           'strategies', 'roadmap_nodes', 'roadmap_chains', 'local_exposure')},
                 options=r['options'], advice=r['advice'], knowledge_status=ks,
                 limitations=['依赖边与参数为链见按类型估计的候选值（I / H），未校准', '传导强度为 0—1 相对量，不换算产值', '链内节点降档阈值 κ↓ 为我方设定',
                              '企业产品挂接 99.9% 待复核，本地暴露只作摸排线索', '推演结果存本体中枢假设区，只引用事实区，不修改世界'])
        o['digest'] = digest(o)
        self.save_sim_run(o, 'impact', sc_doc['id'] if sc_doc else None, None, origin)
        self.con.commit()
        return o

    def simulate_scenario(self, scid: str, at: str | None = None) -> dict:
        with self.lock:
            r = self.con.execute('SELECT doc FROM scenario WHERE id=?', (scid,)).fetchone()
            sc = json.loads(r['doc'])
            if not sc['readiness']['ready']:
                raise ValueError('情景未就绪：' + '；'.join(sc['readiness']['blocking']))
            sig = self.signal(sc['signal_ref']['id'])
            req = dict(concept=sc['anchor']['concept'], engine=sc['mapping']['engine'], magnitude=sc['params']['magnitude']['value'],
                       duration=sc['params']['duration']['value'], polarity=sc['mapping']['polarity'])
            return self._outcome(sc, req, sig['event']['subject'], 'signal', at, sig)

    def simulate_free(self, req: dict, subject: str | None = None, save: bool = False, at: str | None = None) -> dict:
        """推演工作台：直接设定情景（不经事件）。save=False 时只计算不入库"""
        with self.lock:
            if save:
                return self._outcome(None, req, subject, 'workbench', at, None)
            r = sim.run(self.W, req, subject)
            return dict(result=r, options=r['options'], advice=r['advice'])

    def outcome(self, oid: str) -> dict | None:
        r = self.con.execute("SELECT doc FROM sim_run WHERE id=? AND kind='impact'", (oid,)).fetchone()
        return json.loads(r['doc']) if r else None

    def outcomes(self) -> list:
        return [json.loads(r['doc']) for r in self.con.execute("SELECT doc FROM sim_run WHERE kind='impact' ORDER BY created_at DESC, id")]

    def staleness(self, o: dict) -> dict:
        """推演结果的前提：事件、情景、推演引擎、世界数据、身份对照、中枢模型规则。任一变化，结论只能当「当时的判断」"""
        why, p = [], o['premises']
        if o.get('signal_ref'):
            s = self.signal(o['signal_ref']['id'])
            if not s or s['digest'] != o['signal_ref']['digest']:
                why.append('事件已变化（被复核、合并或撤回）——信号已变化')
        if o.get('scenario_ref'):
            r = self.con.execute('SELECT digest FROM scenario WHERE id=?', (o['scenario_ref']['id'],)).fetchone()
            if not r or r['digest'] != o['scenario_ref']['digest']:
                why.append('情景已变化（参数或映射被修改）')
        if p['engine_digest'] != sim.engine_digest():
            why.append('推演引擎已变化')
        if p['world'] != self.W.version:
            why.append('世界数据已变化（重新导入）')
        if p['crosswalk'] != self.W.crosswalk_version:
            why.append('身份对照已变化（治理决定合入）')
        if p.get('rules') and p['rules'] != HM.rules_digest():
            why.append('中枢模型规则已变化（事件模型或参数）')
        return dict(fresh=not why, reasons=why)

    def replay(self, oid: str) -> dict:
        o = self.outcome(oid)
        req = {k: o['request'][k] for k in ('concept', 'engine', 'magnitude', 'duration', 'polarity')}
        r = sim.run(self.W, req, o['request'].get('subject'))
        diff = []
        if r['impact_count'] != o['result']['impact_count']:
            diff.append(f"受影响产品 {o['result']['impact_count']} → {r['impact_count']}")
        if r['max_peak'] != o['result']['max_peak']:
            diff.append(f"最大强度 {o['result']['max_peak']} → {r['max_peak']}")
        drop = lambda rc: sorted(c['chain'] + c['rating_after'] for c in rc if c['rating_drop'] > 0)
        if drop(r['roadmap_chains']) != drop(o['result']['roadmap_chains']):
            diff.append('链降档结果变化')
        if [a['text'] for a in r['advice']] != [a['text'] for a in o['advice']]:
            diff.append('建议变化')
        return dict(id=oid, same=not diff, diff=diff, staleness=self.staleness(o))

    def scenario_of(self, eid: str) -> dict | None:
        r = self.con.execute('SELECT doc FROM scenario WHERE event_id=? ORDER BY created_at DESC, id LIMIT 1', (eid,)).fetchone()
        return json.loads(r['doc']) if r else None

    def outcome_of_scenario(self, scid: str) -> str | None:
        r = self.con.execute("SELECT id FROM sim_run WHERE kind='impact' AND scenario_id=? ORDER BY created_at DESC LIMIT 1", (scid,)).fetchone()
        return r['id'] if r else None

    # ---------------------------------------------------------- 复位与批处理
    def reset(self, at: str = AT) -> dict:
        """恢复演示初始状态：清掉事件、假设区、编排层与治理决定，再从原库按时间窗重建中枢事件。世界数据与对照基线不变"""
        with self.lock:
            for t in self.RUNTIME_TABLES:
                self.con.execute(f'DELETE FROM {t}')
            meta_set(self.con, 'needs_reset', False)
            self.con.commit()
        out = self.run_corpus(at)
        out['cognition'] = self.ensure_cognition()      # 监测认知层是批处理产物，复位后补齐（已有则跳过）
        return out

    def ensure_cognition(self) -> dict:
        """语义层 / 情境资产 / 覆盖 / 证据 / 假设 / 本体候选 / 路线图对齐：缺什么补什么（不调模型）"""
        from wlp.agents.monitor import cognition
        try:
            return cognition.ensure(self.con)['status']
        except Exception as e:  # noqa: BLE001  监测库不可用时不影响平台其余功能
            return dict(error=str(e)[:200])

    def run_corpus(self, at: str = AT) -> dict:
        """重建中枢事件：清空事件 / 情景 / 事件推演结果 / 发现，按时间窗经事件智能体提案、中枢准入并处理（平台接入的事件保留并按接入时刻重处理）"""
        with self.lock:
            for t in ('scenario', 'event_concern', 'ag_perception', 'ag_finding', 'event'):
                self.con.execute(f'DELETE FROM {t}')
            self.con.execute("DELETE FROM sim_run WHERE kind='impact' AND origin='signal'")
            for a, a_at in self.base.inbox_all():
                self.events.admit(self.event_agent.propose(INBOX, self.base.inbox_record(a, a_at), a_at), 'ingest')
            self.con.commit()
            sw = self.events.sweep(at=at, process=False)
            self.prefetch_extract([e['id'] for e in self.events.all()])
            stage = Counter()
            for e in self.events.all():   # 平台接入的事件按其接入时刻重处理，重跑结果逐字一致
                stage['outcome' if self.process(e['id'], at if e['admission'] != 'ingest' else e['admitted_at'])['outcome'] else 'scenario'] += 1
            fs = self.event_agent.compute_findings()
            return dict(sweep=sw, signals=sum(stage.values()), stage=dict(stage), findings=dict(Counter(f['kind'] for f in fs)))

    def ontology_rows(self) -> list:
        """中枢事件列表行（与原库行同一结构，供跨源查询）"""
        out = []
        for e in self.events.all():
            sc = self.scenario_of(e['id'])
            oid = self.outcome_of_scenario(sc['id']) if sc else None
            nodes = [c for c in self.events.concerns(e['id']) if c['target_type'] == 'IndustryNode']
            subj_sig = dict(object_binding=dict(status=e['binding_status']))
            out.append(dict(id=e['id'], tier='ontology', store=e['source_key'], record_id=e['record_id'], title=e['title'], type=e['type'],
                            reported_at=e['reported_at'], source=(e['evidence'][0] if e['evidence'] else {}).get('source'), record=e['record_kind'], binding=e['binding_status'],
                            nodes=[dict(code=c['target'][2:], name=c['name'], level=c['level']) for c in nodes], subject=e['subject'],
                            reason=e['admission'], stop=stop_of(sc, subj_sig, bool(oid)) if sc else '未建情景', outcome=oid,
                            subtype=sc['mapping']['subtype'] if sc else None, anchor=sc['anchor']['concept_name'] if sc else None))
        return out

    # ---------------------------------------------------------- 产业事件智能体（委托）
    def compute_findings(self) -> list:
        return self.event_agent.compute_findings()

    def findings(self) -> list:
        return self.event_agent.findings()

    def alert_rules(self) -> dict:
        return self.event_agent.alert_rules()

    # ---------------------------------------------------------- 项目策划（中枢函数 plan_evaluate；方案存假设区）
    def chain_doc(self, no: int) -> dict:
        c = self.W.chains[no]
        return dict(name=c['name'], rating=c['rating'], target=c['target'], nodes=[dict(share=n['share'], rating=n['rating'] or None) for n in c['nodes']])

    def projects_of(self, no: int) -> list:
        name = self.W.chains[no]['name']
        return [dict(r, milestones=json.loads(r['milestones'] or '{}')) for r in self.con.execute('SELECT * FROM project WHERE chain=? ORDER BY id', (name,))]

    def shock_of(self, oid: str | None, no: int) -> dict | None:
        """推演结果 → 本链链内节点降档 {节点序号: 降档数}（取自影响推演结果的 roadmap_nodes）"""
        if not oid:
            return None
        o = self.outcome(oid)
        if not o:
            raise KeyError(oid)
        d = {}
        for x in o['result']['roadmap_nodes']:
            if x['chain_no'] == no and x['downgrade'] > 0:
                d[x['node']] = max(d.get(x['node'], 0), x['downgrade'])
        return d

    def plan_evaluate(self, no: int, project_ids: list | None = None, custom: list | None = None, shock_outcome: str | None = None) -> dict:
        """一个方案：原清单中选定的项目 + 自定义项目（{name, node, nature, cat, gen}）；可叠加推演结果"""
        ch = self.chain_doc(no)
        pool = {p['id']: p for p in self.projects_of(no)}
        ps = [pool[i] for i in (project_ids if project_ids is not None else pool) if i in pool]
        for k, c in enumerate(custom or []):
            ps.append(dict(id=c.get('id') or f'X{k + 1:02d}', name=c.get('name') or '自定义项目', chain=ch['name'], node=None if c.get('node') in (None, '') else int(c['node']),
                           nature=c.get('nature') or '新建', cat=c.get('cat') or '制造', gen=c.get('gen') or '当前主流', custom=True))
        sh = self.shock_of(shock_outcome, no)
        ev = PL.evaluate(ch, ps, sh)
        return dict(ev, chain_no=no, projects=len(ps), shock=dict(outcome=shock_outcome, nodes=sh) if shock_outcome else None)

    def plan_save(self, doc: dict) -> dict:
        doc = dict(doc, kind='wlp.plan', created_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                   premises=dict(world=self.W.version, engine='wlp.plan/0.1', rules=HM.rules_digest()))
        doc['id'] = 'PLN-' + digest({k: doc[k] for k in ('chain_no', 'name', 'project_ids', 'custom', 'shock_outcome')})[:10]
        doc['digest'] = digest(doc)
        self.hyp('INSERT OR REPLACE INTO plan_record VALUES(?,?,?,?,?)', (doc['id'], doc['chain_no'], json.dumps(doc, ensure_ascii=False), doc['digest'], doc['created_at']))
        self.con.commit()
        return doc

    def plans(self, no: int | None = None) -> list:
        q = 'SELECT doc FROM plan_record' + (' WHERE chain_no=?' if no is not None else '') + ' ORDER BY created_at DESC'
        return [json.loads(r['doc']) for r in self.con.execute(q, (no,) if no is not None else ())]
