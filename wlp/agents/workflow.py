"""workflow.py —— 群体智能编排层：工作流（把多个智能体串起来跑）

一条工作流 = 有序的步骤；每一步由一个智能体执行，读中枢、写中枢，产物都是中枢里可引用的对象：

  scenario   产业事件智能体 → 中枢函数 event_to_scenario      产物：情景（假设区 scenario）
  impact     推演智能体     → 中枢函数 conduct / downgrade     产物：影响推演结果（sim_run kind=impact）
  swarm      主体智能体群   → 逐期观察 · 决策 · 行动           产物：多主体推演结果（sim_run kind=swarm，含 took_action）
  plan       策划智能体     → 中枢函数 plan_evaluate           产物：受冲击链的方案对比（方案存假设区 plan_record）
  report     报告智能体     → ReACT 报告（只引用事实编号）     产物：报告（编排层，只读中枢）

智能体之间不直接传数据：后一步只拿前一步产物的编号，再从中枢读。工作流本身（步骤、状态、产物编号）是过程，存编排层；
进度与日志用公共的任务 / 日志（orchestrator）。
"""
from __future__ import annotations

import uuid

STEPS = [
    ('scenario', '产业事件智能体', '事件 → 情景'),
    ('impact', '推演智能体', '影响推演：冲击沿依赖图传导，链内节点降档'),
    ('swarm', '主体智能体群', '多主体推演：省内企业与政府逐期应对'),
    ('plan', '策划智能体', '受冲击链：原清单项目 vs 不行动，叠加冲击后的 2030 达标'),
    ('report', '报告智能体', '多主体推演报告（需要大模型）'),
]
STEP_KEYS = [k for k, _, _ in STEPS]
AGENT = 'workflow'


class Workflows:
    def __init__(self, platform, swarm_manager):
        self.p, self.M, self.O = platform, swarm_manager, platform.orch

    def steps(self) -> list:
        return [dict(key=k, agent=a, label=l) for k, a, l in STEPS]

    def start(self, event_id: str, steps: list | None = None, policy: str = 'rule', sync: bool = False) -> dict:
        """从一条中枢事件出发跑工作流。steps 缺省为不需要大模型的前四步；report 需要大模型"""
        if not self.p.events.get(event_id):
            raise KeyError(event_id)
        steps = [k for k in STEP_KEYS if k in (steps or STEP_KEYS[:4])]
        wid = 'WF-' + uuid.uuid4().hex[:10]
        tid = self.O.task_new(AGENT, wid, 'workflow')
        state = dict(id=wid, event_id=event_id, steps=steps, policy=policy, products={}, notes=[], task_id=tid)

        def emit(step, msg, details=None, progress=None):
            self.O.log(wid, step, 'workflow', msg, details)
            if progress is not None:
                self.O.progress(tid, progress, msg)

        def job():
            P, n = self.p, len(steps)
            pr = lambda i: int(100 * i / n)
            sc = out = sw = None
            for i, step in enumerate(steps):
                if step == 'scenario':
                    emit(step, '派生情景', progress=pr(i))
                    sc = P.plan(event_id)
                    state['products']['scenario'] = sc['id']
                    emit(step, f"情景 {sc['id']}：{sc['mapping']['subtype']} · 就绪 {sc['readiness']['ready']}", dict(scenario=sc['id'], blocking=sc['readiness']['blocking']))
                    if not sc['readiness']['ready']:
                        state['notes'].append('情景未就绪，后续步骤停止：' + '；'.join(sc['readiness']['blocking']))
                        break
                elif step == 'impact':
                    sc = sc or P.scenario_of(event_id)
                    if not sc or not sc['readiness']['ready']:
                        state['notes'].append('没有就绪的情景，不能做影响推演')
                        break
                    emit(step, '影响推演', progress=pr(i))
                    out = P.simulate_scenario(sc['id'])
                    r = out['result']
                    state['products']['impact'] = out['id']
                    emit(step, f"波及 {r['impact_count']} 个产品，最大强度 {r['max_peak']}，降档链 {sum(1 for c in r['roadmap_chains'] if c['rating_drop'] > 0)} 条", dict(outcome=out['id']))
                elif step == 'swarm':
                    oid = state['products'].get('impact') or (P.outcome_of_scenario(sc['id']) if sc else None)
                    o = P.outcome(oid) if oid else None
                    if not o:
                        state['notes'].append('没有影响推演结果，不能做多主体推演')
                        break
                    if o['request']['engine'] != 'supply_cut':
                        state['notes'].append(f"多主体推演目前只支持供给中断 / 产能收缩，本情景是 {o['result']['engine_label']}，跳过")
                        continue
                    emit(step, '多主体推演：搭建环境并逐期运行', progress=pr(i))
                    sw = self.M.create(oid, policy)
                    sw = self.M.run_sync(sw['id'])
                    state['products']['swarm'] = sw['id']
                    S = sw['summary']
                    emit(step, f"{S['actions']} 个动作，省内主体累计冲击降低 {round(S['exposure_cut'] * 100, 1)}%", dict(sim=sw['id']))
                elif step == 'plan':
                    oid = state['products'].get('impact')
                    o = P.outcome(oid) if oid else None
                    hit = [c for c in (o['result']['roadmap_chains'] if o else []) if c['rating_drop'] > 0]
                    if not hit:
                        state['notes'].append('冲击没有让路线图链降档，不需要调整方案')
                        continue
                    emit(step, f"受冲击的 {len(hit)} 条链：对比方案", progress=pr(i))
                    rows = []
                    for c in hit:
                        no = c['chain_no']
                        base = P.plan_evaluate(no, None, None, None)
                        shocked = P.plan_evaluate(no, None, None, oid)
                        idle = P.plan_evaluate(no, [], None, oid)
                        saved = P.plan_save(dict(chain_no=no, name=f'原清单 · 叠加 {oid}', project_ids=None, custom=[], shock_outcome=oid,
                                                 result=dict(p_target=shocked['p_target'], reached=shocked['reached'],
                                                             years=[{k: y[k] for k in ('year', 'rating', 'score')} for y in shocked['years']])))
                        rows.append(dict(chain_no=no, chain=c['chain'], rating_now=c['rating_now'], rating_after=c['rating_after'], plan=saved['id'],
                                         p_target=dict(no_shock=base['p_target'], with_projects=shocked['p_target'], no_action=idle['p_target']),
                                         years=dict(with_projects=[(y['year'], y['rating']) for y in shocked['years']], no_action=[(y['year'], y['rating']) for y in idle['years']])))
                    state['products']['plan'] = [r['plan'] for r in rows]
                    state['plan_rows'] = rows
                    emit(step, '；'.join(f"{r['chain']}：原清单达标概率 {round(r['p_target']['with_projects'] * 100)}%（不行动 {round(r['p_target']['no_action'] * 100)}%）" for r in rows), dict(rows=rows))
                elif step == 'report':
                    sid = state['products'].get('swarm')
                    if not sid:
                        state['notes'].append('没有多主体推演，不能写报告')
                        continue
                    if not P.llm.enabled('swarm'):
                        state['notes'].append('未配置大模型，跳过报告')
                        continue
                    emit(step, '报告智能体写作', progress=pr(i))
                    t = self.O.wait(self.M.report(sid), timeout=1800)
                    if t['status'] == 'failed':
                        state['notes'].append('报告失败：' + (t['error'] or ''))
                    else:
                        state['products']['report'] = sid
                        emit(step, '报告完成', dict(sim=sid))
            msg = '完成：' + ' → '.join(f"{k} {v if isinstance(v, str) else len(v)}" for k, v in state['products'].items())
            if state['notes']:
                msg += '（' + '；'.join(state['notes']) + '）'
            self.O.progress(tid, 100, msg, 'completed', result=state)
            return state

        self.O.spawn(tid, job, sync=sync)
        return dict(id=wid, task_id=tid, steps=steps)

    def get(self, wid: str) -> dict | None:
        t = next((x for x in self.O.tasks(AGENT, limit=500) if x['ref'] == wid), None)
        if not t:
            return None
        t = self.O.task(t['id'])
        return dict(id=wid, task=t, state=t['result'], logs=self.O.logs(wid))

    def list(self, limit: int = 30) -> list:
        out = []
        for x in self.O.tasks(AGENT, limit=limit):
            t = self.O.task(x['id'])
            st = t['result'] or {}
            out.append(dict(id=x['ref'], status=t['status'], progress=t['progress'], message=t['message'], created_at=t['created_at'],
                            event_id=st.get('event_id'), products=st.get('products')))
        return out
