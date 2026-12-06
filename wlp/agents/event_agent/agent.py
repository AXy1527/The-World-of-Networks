"""agent.py —— 产业事件智能体：提案、抽取、原库事件即时识别、监测发现与预警

只读中枢（世界对象、事件模型、已准入事件、推演结果），只写两处：
  向中枢提交事件提案（由 hub.events.EventHub.admit 决定是否写入事实区）
  自己的工作记忆：ag_perception（识别过程，由中枢准入时一并落下）、ag_finding（监测发现）
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from wlp.agents.event_agent import extract as EX
from wlp.agents.event_agent import perceive as PC
from wlp.agents.event_agent.linker import Linker
from wlp.agents.llm import LLMError
from wlp.hub import scenario as SC
from wlp.util import digest

LEVEL = [(0.25, 'red'), (0.15, 'orange'), (0.05, 'yellow')]
level_of = lambda p: next((lv for th, lv in LEVEL if p >= th), 'blue')


class EventAgent:
    name = 'event_agent'

    def __init__(self, platform):
        self.p = platform
        self._linker = None
        self._hist = {}          # 原库事件即时识别结果（内存，不落库）：(source, id, 对照版本) -> {type, binding}

    @property
    def linker(self):
        if self._linker is None or self._linker.W is not self.p.W:
            self._linker = Linker(self.p.W)
        return self._linker

    def reset_cache(self):
        self._linker, self._hist = None, {}

    # ------------------------------------------------------------ 感知 → 事件提案
    def perceive(self, store_key: str, rec: dict, at: str) -> dict:
        """原库记录 → 信号（感知的完整产出：事件属性 + 对象绑定 + 证据）"""
        W = self.p.W
        if rec['record'] == 'EventCluster':
            s = PC.from_cluster(W, self.linker, rec['raw'], at)
        else:
            s = PC.from_article(W, self.linker, dict(rec, corpus=store_key), at)
        s['source']['store'] = store_key
        s['digest'] = digest(s)
        return s

    def propose(self, store_key: str, rec: dict, at: str) -> dict:
        """事件提案：进中枢的部分（event + concerns）与留在智能体的部分（perception）分开"""
        ev, concerns, perception = PC.split_proposal(self.perceive(store_key, rec, at), store_key)
        return dict(event=ev, concerns=concerns, perception=perception)

    # ------------------------------------------------------------ 大模型抽取（结果进模型网关缓存）
    def extract(self, s: dict) -> dict | None:
        L = self.p.llm
        if not L.enabled('extract'):
            return None
        try:
            return EX.extract(L, s['event']['title'], s.get('context') or s['evidence'][0]['quote'], s['event']['type'], SC.candidates(self.p.W, s['object_binding']))
        except (LLMError, ValueError, KeyError) as e:
            return dict(error=str(e)[:200], model=L.cfg['model'])

    def prefetch_extract(self, sids: list, workers: int = 4) -> int:
        if not self.p.llm.enabled('extract') or not sids:
            return 0
        from concurrent.futures import ThreadPoolExecutor
        sigs = [x for x in (self.p.signal(i) for i in sids) if x]
        with ThreadPoolExecutor(workers) as ex:
            return sum(1 for r in ex.map(self.extract, sigs) if r and not r.get('error'))

    # ------------------------------------------------------------ 原库事件：即时识别（不落库）
    def history(self, key: str, rec: dict) -> dict:
        k = (key, rec['id'], self.p.W.crosswalk_version)
        if k not in self._hist:
            title, text = rec['title'], rec.get('content') or ''
            raw = rec.get('raw') or {}
            b = PC.bind(self.p.W, self.linker, title, text, raw.get('subject'), raw.get('object'))
            self._hist[k] = dict(type=PC.normalize_type(raw.get('event_type'), title + '\n' + text, title), binding=b)
        return self._hist[k]

    def history_row(self, key: str, rec: dict) -> dict:
        h = self.history(key, rec)
        b = h['binding']
        return dict(id='SRC:' + key + ':' + rec['id'], tier='source', store=key, store_label=self.p.base.sources[key].label, record_id=rec['id'], title=rec['title'],
                    type=h['type'], reported_at=rec.get('publish_time'), source=rec.get('source'), record=rec['record'], binding=b['status'],
                    nodes=[dict(code=n['code'], name=n['name'], level=n['level']) for n in b['platform_nodes']],
                    subject=next((e['name'] for e in b['enterprises'] if e['role'] == 'subject'), None), stop=None, outcome=None, reason=None)

    # ------------------------------------------------------------ 监测发现（可重算，存智能体记忆 ag_finding）
    def compute_findings(self) -> list:
        """对象动态（同一 L3 被多条事件提及）· 冲击监测（已推演）· 待人确认（可推演但缺东西）。阈值我方设定，未校准"""
        P, out, by = self.p, [], defaultdict(set)
        sigs = P.signals()
        for s in sigs:
            for n in s['object_binding']['platform_nodes']:
                if n['level'] >= 3:
                    by['.'.join(n['code'].split('.')[:3])].add((s['id'], s['event']['type']))
        for l3, xs in sorted(by.items(), key=lambda kv: (-len({x[0] for x in kv[1]}), kv[0])):
            ids = sorted({x[0] for x in xs})
            if len(ids) >= 2:
                types = Counter(t for _, t in xs)
                out.append(dict(kind='object_activity', object=f'P:{l3}', title=f"{l3} {P.W.nodes[l3]['name']}：本批被 {len(ids)} 条事件提及",
                                detail='事件类型：' + '、'.join(f'{t} {n}' for t, n in types.most_common()), signals=ids, level='blue'))
        for o in P.outcomes():
            if o['origin'] != 'signal':
                continue
            r = o['result']
            drop = [c for c in r['roadmap_chains'] if c['rating_drop'] > 0]
            s = P.signal(o['signal_ref']['id'])
            if not s:          # 事件已退出中枢（过窗或撤回），它当时的推演结果仍在假设区，但不再作为当前监测发现
                continue
            out.append(dict(kind='shock_watch', object=f"C:{o['request']['concept']}", outcome=o['id'], title=f"{s['event']['title']}：波及 {r['impact_count']} 个产品，最大影响强度 {r['max_peak']}",
                            detail='；'.join(f"{c['chain']} {c['rating_now']}→{c['rating_after']}" for c in drop) or '没有链降档', signals=[s['id']], level=level_of(r['max_peak'])))
        for s in sigs:
            sc = P.scenario_of(s['id'])
            if not sc or sc['readiness']['ready'] or sc['mapping']['simulable'] == 'no':
                continue
            out.append(dict(kind='needs_human', object=None, title=s['event']['title'], detail='；'.join(sc['readiness']['blocking']), signals=[s['id']], level='blue'))
        with P.lock:
            P.con.execute('DELETE FROM ag_finding')
            for f in out:
                f['id'] = 'FND-' + digest(f)[:10]
                P.con.execute('INSERT OR REPLACE INTO ag_finding VALUES(?,?,?)', (f['id'], f['kind'], json.dumps(f, ensure_ascii=False)))
            P.con.commit()
        return out

    def findings(self) -> list:
        return [json.loads(r['doc']) for r in self.p.con.execute('SELECT doc FROM ag_finding ORDER BY kind, id')]

    def alert_rules(self) -> dict:
        """推演结果 → 态势感知预警规则（configs/alerts/rules.yaml 结构）。默认停用，人工确认后合入；节点对照为候选时预警同样只是候选"""
        rules = []
        for o in self.p.outcomes():
            if o['origin'] != 'signal':
                continue
            for h in o['result']['hits']:
                a = self.p.W.concept_anchor.get(h['concept'])
                if a:
                    rules.append(dict(id=f"wlp_{o['id'].lower().replace('-', '_')}_{a['l4'].replace('.', '_')}", name=f"推演关注：{a['l4_name']}（{h['name']}）",
                                      level=level_of(h['peak']), type='event', enabled=False, calibration='uncalibrated',
                                      description=f"来自推演 {o['id']}：{h['name']} 预计第 {h['first_period']} 期受冲击，影响强度 {h['peak']}。监测该节点后续资讯以验证推演。",
                                      condition=dict(node_code_prefix=a['l4'], event_types=['产能变化', '交付', '价格调整', '安全事故']),
                                      source=dict(outcome=o['id'], outcome_digest=o['digest'], concept=h['concept'], mapping_status=a['status'])))
        return dict(version='alerts_wlp_v0.1', note='由网链世界平台推演生成，默认 enabled: false；人工确认后再合入态势感知 configs/alerts/rules.yaml。', rules=rules)


# ---------------------------------------------------------------- 作为编排层任务运行
def scan_task(platform, as_of: str | None = None, sync: bool = False) -> str:
    """一次完整的事件扫描：按时间窗扫描底座原库 → 提案 → 中枢准入 / 退出 → 派生情景并推演 → 更新监测发现。
    异步执行，进度与日志在编排层（ag_task / ag_log，ref = 'event_agent'）"""
    O, ref = platform.orch, 'event_agent'
    tid = O.task_new(EventAgent.name, ref, 'scan')

    def job():
        P = platform
        O.progress(tid, 5, '扫描底座原库')
        O.log(ref, EventAgent.name, 'scan', '开始扫描', dict(as_of=as_of or P.events.as_of))
        sw = P.events.sweep(as_of, process=False)
        O.progress(tid, 40, f"准入 {sw['entered']} · 退出 {sw['left']} · 保留 {sw['kept']}")
        O.log(ref, EventAgent.name, 'admit', '中枢准入 / 退出', sw)
        todo = [e['id'] for e in P.events.all() if not P.scenario_of(e['id'])]
        P.prefetch_extract(todo)
        n_out = 0
        for i, eid in enumerate(todo):
            n_out += bool(P.process(eid)['outcome'])
            O.progress(tid, 40 + int(50 * (i + 1) / max(len(todo), 1)), f'派生情景 {i + 1}/{len(todo)}')
        fs = P.event_agent.compute_findings()
        res = dict(sweep=sw, new_scenarios=len(todo), new_outcomes=n_out, findings=dict(Counter(f['kind'] for f in fs)))
        O.log(ref, EventAgent.name, 'findings', '更新监测发现', res['findings'])
        O.progress(tid, 100, f"完成：中枢事件 {sw['members']} 条，新派生情景 {len(todo)}，新推演 {n_out}", 'completed', result=res)
        return res
    O.spawn(tid, job, sync=sync)
    return tid
