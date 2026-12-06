"""platform.py —— 平台服务：把内核与三类外围应用串起来

  events (EventLibrary)             产业事件库：原库只读连接（历史事件留原库）+ 新近事件进入本体（见 wlp/hub/events.py）
  ingest_article / ingest_cluster   感知：平台新接入资讯或事件簇 → 进入本体的事件（信号）
  process                           本体事件 → 情景 → （就绪则）推演
  plan_chain / plan_evaluate        项目策划：链 + 项目组合（可叠加事件冲击）→ 逐年链位势与达标概率
  plan                              推演前：信号 → 情景（可带人工补充参数）
  simulate_scenario / simulate_free 推演：情景 → 情景空间记录（outcome），不写回内核
  staleness                         过期判定：信号、情景、引擎、世界、对照任一变化
  findings / alert_rules            分析：结论（可追溯信号）与回送态势感知的预警规则
  run_corpus                        批处理：演示事件簇 + 全部真实资讯
"""
from __future__ import annotations

import json
import threading
from collections import Counter, defaultdict
from datetime import datetime, timezone

from wlp.hub import plan as PL
from wlp.hub import scenario as SC
from wlp.hub import sim
from wlp.hub.events import EventLibrary
from wlp.agents.llm import Client, LLMError
from wlp.agents.event_agent import extract as EX
from wlp.agents.event_agent import perceive as SG
from wlp.agents.event_agent.linker import Linker
from wlp.hub.store import World, connect, meta_get
from wlp.util import digest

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
LEVEL = [(0.25, 'red'), (0.15, 'orange'), (0.05, 'yellow')]
level_of = lambda p: next((lv for th, lv in LEVEL if p >= th), 'blue')


class Platform:
    def __init__(self, db=None):
        self.con = connect(db)
        self.lock = threading.RLock()
        self.reload()
        self.events = EventLibrary(self)
        self.llm = Client(self.con)

    def reload(self):
        with self.lock:
            self.W = World(self.con)
            self._linker = None

    @property
    def linker(self):
        if self._linker is None:
            self._linker = Linker(self.W)
        return self._linker

    # ---------------------------------------------------------- 感知
    def _save(self, table, doc, extra=()):
        cols = {'signal': '(id,doc,digest,created_at)', 'scenario': '(id,signal_id,doc,digest,created_at)', 'outcome': '(id,scenario_id,origin,doc,digest,created_at)'}[table]
        vals = (doc['id'],) + tuple(extra) + (json.dumps(doc, ensure_ascii=False), doc['digest'], doc['created_at'])
        self.con.execute(f'INSERT OR REPLACE INTO {table}{cols} VALUES({",".join("?" * len(vals))})', vals)

    def ingest_article(self, a: dict, at: str | None = None) -> dict:
        """平台新接入的资讯：直接进入本体（平台即其生产侧，原文存 inbox）"""
        return self.events.ingest(a, at)

    def ingest_cluster(self, c: dict, at: str | None = None) -> dict:
        return self.events.ingest(dict(c, id=c['cluster_id']), at)

    def process(self, sid: str, at: str | None = None) -> dict:
        """本体事件 → 情景 →（就绪则）推演。返回 {scenario, outcome}"""
        sc = self.plan(sid, at=at)
        o = self.simulate_scenario(sc['id'], at) if sc['readiness']['ready'] else None
        return dict(scenario=sc, outcome=o)

    def signal(self, sid: str) -> dict | None:
        r = self.con.execute('SELECT doc FROM signal WHERE id=?', (sid,)).fetchone()
        return json.loads(r['doc']) if r else None

    # ---------------------------------------------------------- 推演
    def plan(self, sid: str, override: dict | None = None, at: str | None = None) -> dict:
        with self.lock:
            s = self.signal(sid)
            if not s:
                raise KeyError(sid)
            sc = SC.build(self.W, s, at, override, self.extract(s))
            self._save('scenario', sc, (sid,))
            self.con.commit()
            return sc

    def extract(self, s: dict) -> dict | None:
        """大模型事件抽取（有缓存）。未配置、未启用或失败时返回 None，情景按规则构造"""
        if not self.llm.enabled('extract'):
            return None
        try:
            return EX.extract(self.llm, s['event']['title'], s.get('context') or s['evidence'][0]['quote'], s['event']['type'], SC.candidates(self.W, s['object_binding']))
        except (LLMError, ValueError, KeyError) as e:
            return dict(error=str(e)[:200], model=self.llm.cfg['model'])

    def prefetch_extract(self, sids: list, workers: int = 4) -> int:
        """批量预取大模型抽取（并发，结果进 llm_call 缓存），之后 plan 直接命中缓存"""
        if not self.llm.enabled('extract') or not sids:
            return 0
        from concurrent.futures import ThreadPoolExecutor
        sigs = [x for x in (self.signal(i) for i in sids) if x]
        with ThreadPoolExecutor(workers) as ex:
            return sum(1 for r in ex.map(self.extract, sigs) if r and not r.get('error'))

    def _outcome(self, sc_doc: dict | None, req: dict, subject: str | None, origin: str, at: str | None, sig: dict | None) -> dict:
        r = sim.run(self.W, req, subject)
        ks = max([(sc_doc or {}).get('knowledge_status', 'H'), 'I', 'H'], key='FCIH'.index)
        oid = (sc_doc['id'].replace('SCN-', 'OUT-') if sc_doc else 'OUT-free-' + digest(dict(req=req, subject=subject, w=self.W.crosswalk_version))[:10])
        o = dict(kind='wlp.outcome', id=oid, origin=origin, created_at=at or datetime.now(timezone.utc).isoformat(timespec='seconds'),
                 scenario_ref=dict(id=sc_doc['id'], digest=sc_doc['digest']) if sc_doc else None,
                 signal_ref=dict(id=sig['id'], digest=sig['digest']) if sig else None,
                 request=dict(req, subject=subject),
                 premises=dict(engine=sim.ENGINE_ID, engine_digest=sim.engine_digest(), world=self.W.version, crosswalk=self.W.crosswalk_version, lianjian=meta_get(self.con, 'lianjian_version')),
                 result={k: r[k] for k in ('engine_type', 'engine_label', 'direction', 'view', 'params', 'impact_count', 'max_peak', 'hits', 'edges', 'nodes', 'resilience',
                                           'strategies', 'roadmap_nodes', 'roadmap_chains', 'local_exposure')},
                 options=r['options'], advice=r['advice'], knowledge_status=ks,
                 limitations=['依赖边与参数为链见按类型估计的候选值（I / H），未校准', '传导强度为 0—1 相对量，不换算产值', '链内节点降档阈值 κ↓ 为我方设定',
                              '企业产品挂接 99.9% 待复核，本地暴露只作摸排线索', '推演在外围运行，结果存情景空间，不写回内核'])
        o['digest'] = digest(o)
        self._save('outcome', o, (sc_doc['id'] if sc_doc else None, origin))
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
        """推演工作台：直接设定情景（不经信号）。save=False 时只计算不入库"""
        with self.lock:
            if save:
                return self._outcome(None, req, subject, 'workbench', at, None)
            r = sim.run(self.W, req, subject)
            return dict(result=r, options=r['options'], advice=r['advice'])

    def outcome(self, oid: str) -> dict | None:
        r = self.con.execute('SELECT doc FROM outcome WHERE id=?', (oid,)).fetchone()
        return json.loads(r['doc']) if r else None

    def staleness(self, o: dict) -> dict:
        """结论的五个前提：信号、情景、推演引擎、世界数据、身份对照。任一变化，结论只能当「当时的判断」"""
        why, p = [], o['premises']
        if o.get('signal_ref'):
            s = self.signal(o['signal_ref']['id'])
            if not s or s['digest'] != o['signal_ref']['digest']:
                why.append('信号已变化（事件被复核、合并或撤回）')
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

    # ---------------------------------------------------------- 批处理与分析
    # 运行时状态（与静态世界数据分开）：reset 只清这些表，世界数据、对照与治理基线保持
    RUNTIME_TABLES = ('signal', 'scenario', 'finding', 'onto_event', 'inbox', 'decision', 'plan_record', 'source_access', 'outcome', 'swarm_sim', 'swarm_task', 'swarm_log')

    def reset(self, at: str = AT) -> dict:
        """恢复演示初始状态：清掉接入的事件、方案、治理决定与结论，再从原库按时间窗重建本体事件。
        供演示前复位和端到端测试使用；服务运行中调用也安全（只动运行时表）。"""
        with self.lock:
            for t in self.RUNTIME_TABLES:
                self.con.execute(f'DELETE FROM {t}')
            self.con.commit()
        return self.run_corpus(at)

    def run_corpus(self, at: str = AT) -> dict:
        """重建本体事件：清空信号 / 情景 / 事件推演结论，按时间窗从原库纳入新近事件并处理（平台接入的事件保留并重处理）"""
        with self.lock:
            inbox = [r['id'] for r in self.con.execute("SELECT id FROM onto_event WHERE source_key='platform.inbox'")]
            for t in ('signal', 'scenario', 'finding'):
                self.con.execute(f'DELETE FROM {t}')
            self.con.execute("DELETE FROM outcome WHERE origin='signal'")
            self.con.execute("DELETE FROM onto_event WHERE source_key != 'platform.inbox'")
            for rid in inbox:
                r = self.con.execute('SELECT doc, at FROM inbox WHERE id=?', (rid.replace('SIG-', '', 1),)).fetchone()
                if r:
                    self.events.ingest(json.loads(r['doc']), r['at'])
            self.con.commit()
            sw = self.events.sweep(at=at, process=False)
            self.prefetch_extract([s['id'] for s in self.signals()])
            stage = Counter()
            ent = {r['id']: r['entered_at'] for r in self.con.execute('SELECT id, entered_at FROM onto_event')}
            for s in self.signals():   # 平台接入的事件按其接入时刻重处理，重跑结果逐字一致
                stage['outcome' if self.process(s['id'], at if ent.get(s['id']) in (None, at) else ent[s['id']])['outcome'] else 'scenario'] += 1
            fs = self.compute_findings()
            return dict(sweep=sw, signals=sum(stage.values()), stage=dict(stage), findings=dict(Counter(f['kind'] for f in fs)))

    def ontology_rows(self) -> list:
        """本体事件列表行（与原库行同一结构，供跨源查询）"""
        out = []
        mem = {r['id']: dict(r) for r in self.con.execute('SELECT * FROM onto_event')}
        for s in self.signals():
            sc = self.scenario_of(s['id'])
            o = self.con.execute('SELECT id FROM outcome WHERE scenario_id=? ORDER BY created_at DESC LIMIT 1', (sc['id'],)).fetchone() if sc else None
            m = mem.get(s['id'], {})
            b = s['object_binding']
            out.append(dict(id=s['id'], tier='ontology', store=m.get('source_key'), record_id=s['source']['record_id'], title=s['event']['title'], type=s['event']['type'],
                            reported_at=s['event']['reported_at'], source=s['evidence'][0].get('source'), record=s['source']['record'], binding=b['status'],
                            nodes=[dict(code=n['code'], name=n['name'], level=n['level']) for n in b['platform_nodes']], subject=s['event']['subject'],
                            reason=m.get('reason'), stop=stop_of(sc, s, bool(o)) if sc else '未建情景', outcome=o['id'] if o else None,
                            subtype=sc['mapping']['subtype'] if sc else None, anchor=sc['anchor']['concept_name'] if sc else None))
        return out

    def signals(self) -> list:
        return [json.loads(r['doc']) for r in self.con.execute('SELECT doc FROM signal ORDER BY created_at, id')]

    def scenario_of(self, sid: str) -> dict | None:
        r = self.con.execute('SELECT doc FROM scenario WHERE signal_id=? ORDER BY created_at DESC, id LIMIT 1', (sid,)).fetchone()
        return json.loads(r['doc']) if r else None

    def outcomes(self) -> list:
        return [json.loads(r['doc']) for r in self.con.execute('SELECT doc FROM outcome ORDER BY created_at DESC, id')]

    def compute_findings(self) -> list:
        """结论：对象动态（同一 L3 被多条信号提及）· 冲击监测（已推演）· 待人确认（可推演但缺东西）。阈值我方设定，未校准"""
        out, by = [], defaultdict(set)
        sigs = self.signals()
        for s in sigs:
            for n in s['object_binding']['platform_nodes']:
                if n['level'] >= 3:
                    by['.'.join(n['code'].split('.')[:3])].add((s['id'], s['event']['type']))
        for l3, xs in sorted(by.items(), key=lambda kv: (-len({x[0] for x in kv[1]}), kv[0])):
            ids = sorted({x[0] for x in xs})
            if len(ids) >= 2:
                types = Counter(t for _, t in xs)
                out.append(dict(kind='object_activity', object=f'P:{l3}', title=f"{l3} {self.W.nodes[l3]['name']}：本批被 {len(ids)} 条信号提及",
                                detail='事件类型：' + '、'.join(f'{t} {n}' for t, n in types.most_common()), signals=ids, level='blue'))
        for o in self.outcomes():
            if o['origin'] != 'signal':
                continue
            r = o['result']
            drop = [c for c in r['roadmap_chains'] if c['rating_drop'] > 0]
            s = self.signal(o['signal_ref']['id'])
            out.append(dict(kind='shock_watch', object=f"C:{o['request']['concept']}", outcome=o['id'], title=f"{s['event']['title']}：波及 {r['impact_count']} 个产品，最大影响强度 {r['max_peak']}",
                            detail='；'.join(f"{c['chain']} {c['rating_now']}→{c['rating_after']}" for c in drop) or '没有链降档', signals=[s['id']], level=level_of(r['max_peak'])))
        for s in sigs:
            sc = self.scenario_of(s['id'])
            if not sc or sc['readiness']['ready'] or sc['mapping']['simulable'] == 'no':
                continue
            out.append(dict(kind='needs_human', object=None, title=s['event']['title'], detail='；'.join(sc['readiness']['blocking']), signals=[s['id']], level='blue'))
        self.con.execute('DELETE FROM finding')
        for f in out:
            f['id'] = 'FND-' + digest(f)[:10]
            self.con.execute('INSERT OR REPLACE INTO finding VALUES(?,?,?)', (f['id'], f['kind'], json.dumps(f, ensure_ascii=False)))
        self.con.commit()
        return out

    def findings(self) -> list:
        return [json.loads(r['doc']) for r in self.con.execute('SELECT doc FROM finding ORDER BY kind, id')]

    def alert_rules(self) -> dict:
        """推演结论 → 态势感知预警规则（configs/alerts/rules.yaml 结构）。默认停用，人工确认后合入；节点对照为候选时预警同样只是候选"""
        rules = []
        for o in self.outcomes():
            if o['origin'] != 'signal':
                continue
            for h in o['result']['hits']:
                a = self.W.concept_anchor.get(h['concept'])
                if a:
                    rules.append(dict(id=f"wlp_{o['id'].lower().replace('-', '_')}_{a['l4'].replace('.', '_')}", name=f"推演关注：{a['l4_name']}（{h['name']}）",
                                      level=level_of(h['peak']), type='event', enabled=False, calibration='uncalibrated',
                                      description=f"来自推演 {o['id']}：{h['name']} 预计第 {h['first_period']} 期受冲击，影响强度 {h['peak']}。监测该节点后续资讯以验证推演。",
                                      condition=dict(node_code_prefix=a['l4'], event_types=['产能变化', '交付', '价格调整', '安全事故']),
                                      source=dict(outcome=o['id'], outcome_digest=o['digest'], concept=h['concept'], mapping_status=a['status'])))
        return dict(version='alerts_wlp_v0.1', note='由网链世界平台推演生成，默认 enabled: false；人工确认后再合入态势感知 configs/alerts/rules.yaml。', rules=rules)


    # ---------------------------------------------------------- 项目策划（外围）
    def chain_doc(self, no: int) -> dict:
        c = self.W.chains[no]
        return dict(name=c['name'], rating=c['rating'], target=c['target'], nodes=[dict(share=n['share'], rating=n['rating'] or None) for n in c['nodes']])

    def projects_of(self, no: int) -> list:
        name = self.W.chains[no]['name']
        return [dict(r, milestones=json.loads(r['milestones'] or '{}')) for r in self.con.execute('SELECT * FROM project WHERE chain=? ORDER BY id', (name,))]

    def shock_of(self, oid: str | None, no: int) -> dict | None:
        """事件冲击 → 本链链内节点降档 {节点序号: 降档数}（取自推演结论的 roadmap_nodes）"""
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
        """一个方案：原清单中选定的项目 + 自定义项目（{name, node, nature, cat, gen}）；可叠加事件冲击"""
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
                   premises=dict(world=self.W.version, engine='wlp.plan/0.1'))
        doc['id'] = 'PLN-' + digest({k: doc[k] for k in ('chain_no', 'name', 'project_ids', 'custom', 'shock_outcome')})[:10]
        doc['digest'] = digest(doc)
        self.con.execute('INSERT OR REPLACE INTO plan_record VALUES(?,?,?,?,?)', (doc['id'], doc['chain_no'], json.dumps(doc, ensure_ascii=False), doc['digest'], doc['created_at']))
        self.con.commit()
        return doc

    def plans(self, no: int | None = None) -> list:
        q = 'SELECT doc FROM plan_record' + (' WHERE chain_no=?' if no is not None else '') + ' ORDER BY created_at DESC'
        return [json.loads(r['doc']) for r in self.con.execute(q, (no,) if no is not None else ())]
