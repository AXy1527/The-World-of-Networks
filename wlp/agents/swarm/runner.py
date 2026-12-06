"""runner.py —— 逐期多主体推演：主体观察 → 决策 → 行动 → 改变网络 → 冲击重新传导

对应 MiroFish 的 Step3「开始模拟」（SimulationRunner：逐轮激活 Agent、执行动作、写 actions.jsonl、维护 run_state）。
区别在于 MiroFish 的世界是社交平台，动作是发帖 / 评论，演化靠 OASIS 驱动；这里的世界是产品依赖图，
动作是动用库存、切换供应商、扩产、上报、政府协调 / 政策 / 招商，演化靠影响推演引擎逐期重新传导。

每一期：
  1. 观察：用「截至本期已生效的全部动作」修改后的网络重新传导，读出每个主体所在环节本期承受的冲击
  2. 决策：每个主体从封闭动作集里选一个（规则策略，可选大模型策略——选项不合法时退回规则）
  3. 行动：动作带时滞登记，生效期到了才改网络（与影响推演 IOPE 的见效窗口同一口径）
  4. 记录：动作日志（actions）、每期摘要（rounds）、上帝视角注入（injections）
最后与「不行动基线」（即影响推演结论本身）逐项对比，给出主体行动带来的差异。
数值全部由引擎计算，可复现；大模型（若启用）只参与「选哪个动作」并写一句理由。
"""
from __future__ import annotations

from dataclasses import replace

from wlp.hub.sim import engine as E
from wlp.hub.sim import network as N
from wlp.hub.sim import net_of
from wlp.hub.sim.rules import SCENARIO_TYPES
from wlp.agents.swarm.rules import ACTIONS, P
from wlp.hub import model as HM


class World:
    """推演中的可变世界：基础视图网络 + 已生效动作的累积效果"""

    def __init__(self, W, env: dict):
        cfg = env['config']
        self.W, self.cfg = W, cfg
        self.src, self.engine = cfg['concept'], cfg['engine']
        self.rels = SCENARIO_TYPES[self.engine]['rels']
        self.base_net = N.derive_view(net_of(W), self.src, self.engine)['net']
        # 推演期数：注入把冲击延长时，期数随之延长（不超过影响推演 maxPeriod），否则长期动作永远没有机会出现
        inj_dur = max([int(i['value']) + int(i['period']) for i in cfg.get('injections') or [] if i['kind'] == 'duration'] or [0])
        self.T = min(P('periods.max'), max(cfg['periods'], inj_dur + 4))
        self.sub_events = []         # [(生效期, 'sub_all'|'sub_node', concept, 可替代度增量)] —— 只在生效期之后改变网络
        self.relief = {}             # concept -> [(from_t, to_t, 削减比例)]
        self.cover = []              # [(from_t, 补上的强度)]
        self.events = []             # 上帝视角注入 [(t, kind, value)]
        self._nets = {}
        self._reports = 0

    def bonus_at(self, t: int) -> dict:
        b = {}
        for (at, kind, concept, bonus) in self.sub_events:
            if at > t:
                continue
            for e in self.base_net.edges:
                if N.edge_in_rels(e, self.rels) and (kind == 'sub_all' or e.target == concept):
                    k = (e.source, e.target)
                    b[k] = min(0.9, b.get(k, 0) + bonus)
        return b

    def net_at(self, t: int):
        """t 期生效的网络（时间索引：t 之后才生效的动作不影响 t 及之前）"""
        b = self.bonus_at(t)
        key = tuple(sorted(b.items()))
        if key not in self._nets:
            self._nets[key] = self.base_net if not b else self.base_net.with_edges(
                [replace(e, substitutability=min(1.0, e.substitutability + b[(e.source, e.target)])) if (e.source, e.target) in b else e for e in self.base_net.edges])
        return self._nets[key]

    def duration_at(self, t: int) -> int:
        dur = self.cfg['duration']
        for et, kind, v in sorted(self.events):
            if et <= t and kind == 'duration':
                dur = v
        return dur

    def severity_at(self, t: int) -> float:
        """冲击源在 t 期的强度：冲击持续期内为设定强度（可被注入改写），之后归零；减去已生效的替代产能"""
        dur, mag = self.cfg['duration'], self.cfg['magnitude']
        for et, kind, v in sorted(self.events):
            if et <= t and kind == 'magnitude':
                mag = v
            if et <= t and kind == 'duration':
                dur = v
        if t >= dur:
            return 0.0
        cov = sum(c for ft, c in self.cover if ft <= t)
        return max(0.0, mag - cov)

    def conduct_series(self):
        """按当前动作状态，逐期叠加：t 期以 severity_at(t) 为源强度单独传导一次（线性近似），得到每个产品逐期冲击"""
        total = {}
        for t in range(self.T):
            s = self.severity_at(t)
            if s <= 0:
                continue
            r = E.conduct(self.net_at(t), dict(type=self.engine, target=self.src, severity=s, duration=1))
            for h in r['hits']:
                arr = total.setdefault(h['id'], [0.0] * self.T)
                # 单期冲击的到达时刻 firstAt 相对 t 平移；只取首达强度（单期冲击不叠加持续）
                at = t + h['firstAt']
                if at < self.T:
                    arr[at] = max(arr[at], h['peak'])
        src = [self.severity_at(t) for t in range(self.T)]
        return total, src

    def agent_exposure(self, agent: dict, node_series: dict) -> list:
        """单个主体承受的冲击：所在环节的冲击 × 主体自身缓冲（库存期内削减、切换供应商生效后削减）。
        库存只缓冲主体自己，不改变整个环节（产品级）的冲击——避免多家企业的库存在环节上被连乘放大。"""
        base = node_series.get(agent['concept'], [0.0] * self.T)
        out = []
        for t in range(self.T):
            x = base[t]
            for (a, b, k) in self.relief.get(agent['id'], []):
                if a <= t < b:
                    x *= (1 - k)
            out.append(x)
        return out


# ---------------------------------------------------------------- 决策：规则策略（可解释、确定）
def rule_policy(agent: dict, obs: dict, mem: dict) -> tuple[str, str]:
    t, x = obs['t'], obs['exposure']
    if agent['kind'] == 'government':
        reports = obs['reports']
        done = mem.setdefault('done', set())
        if reports >= P('gov.report_trigger') and 'coordinate_supply' not in done:
            return 'coordinate_supply', f'收到 {reports} 家企业上报，组织保供协调'
        if obs['remaining'] > P('gov.policy.lag') and 'issue_policy' not in done and 'coordinate_supply' in done:
            return 'issue_policy', f"冲击预计还要持续 {obs['remaining']} 期，长于政策滞后期，出台扶持政策"
        if obs['remaining'] > P('gov.recruit.lag') and 'launch_recruit' not in done:
            return 'launch_recruit', '冲击持续超过补链建设周期，启动补链招商'
        return 'wait', '继续观察'
    role = agent['role']
    done = mem.setdefault('done', set())
    if role == 'subject':
        if 'report_gov' not in done and t == 0:
            return 'report_gov', '停产影响下游交付，向主管部门报告'
        return 'wait', '检修中'
    if role == 'alt_supplier':
        if obs['source_severity'] > 0 and 'expand_capacity' not in done and agent['capacity_share'] > 0:
            return 'expand_capacity', f"同环节主要供给方停产，自身份额 {agent['capacity_share'] * 100:.1f}%，扩产承接订单"
        return 'wait', '产能已满或冲击结束'
    # 下游使用方
    if x <= 0:
        return 'wait', '冲击尚未到达'
    if 'draw_inventory' not in done and agent['inventory_months'] > 0:
        return 'draw_inventory', f"本环节冲击 {x:.3f}，先动用约 {agent['inventory_months']} 个月库存"
    if 'switch_supplier' not in done and obs['remaining'] > (agent['switch_lag'] or 0):
        return 'switch_supplier', f"冲击预计还要持续 {obs['remaining']} 期，长于切换时滞 {agent['switch_lag']} 期，切换供应商"
    if 'report_gov' not in done:
        return 'report_gov', '库存将尽、切换来不及，向主管部门上报'
    return 'wait', '已采取可行措施'


# ---------------------------------------------------------------- 行动：带时滞改变世界
def apply(world: World, agent: dict, action: str, t: int) -> dict:
    """登记动作效果，返回 {effective_at, effect}；效果只在 effective_at 之后改变世界"""
    if action == 'draw_inventory':
        k = P('inventory.relief')
        world.relief.setdefault(agent['id'], []).append((t, t + agent['inventory_months'], k))
        return dict(effective_at=t, effect=f"自身承受的冲击在第 {t}—{t + agent['inventory_months'] - 1} 期削减 {int(k * 100)}%（库存只缓冲本企业）")
    if action == 'switch_supplier':
        lag = agent['switch_lag'] or 1
        bonus = P('switch.sub_bonus') * agent['capacity_share']          # 按本企业在该环节的产能份额加权：小企业切换对整个环节影响很小
        world.sub_events.append((t + lag, 'sub_node', agent['concept'], bonus))
        world.relief.setdefault(agent['id'], []).append((t + lag, world.T, P('switch.self_relief')))
        return dict(effective_at=t + lag, effect=f"第 {t + lag} 期起自身冲击削减 {int(P('switch.self_relief') * 100)}%；{agent['concept_name']}环节入边可替代度 +{bonus:.4f}（按份额加权）")
    if action == 'expand_capacity':
        ramp = P('expand.ramp')
        c = min(P('expand.cover_cap'), agent['capacity_share'] * P('expand.cover_ratio'))
        if agent.get('capable'):
            c = min(P('expand.cover_cap'), c * 1.2)
        world.cover.append((t + ramp, c))
        return dict(effective_at=t + ramp, effect=f"补上冲击源缺口 {c:.3f}（第 {t + ramp} 期起）")
    if action == 'report_gov':
        world._reports += 1
        return dict(effective_at=t, effect='主管部门收到上报')
    if action == 'coordinate_supply':
        lag = P('gov.coordinate.lag')
        world.sub_events.append((t + lag, 'sub_all', None, P('gov.coordinate.sub_bonus')))
        return dict(effective_at=t + lag, effect=f"受影响边可替代度 +{P('gov.coordinate.sub_bonus')}（第 {t + lag} 期起）")
    if action == 'issue_policy':
        lag = P('gov.policy.lag')
        world.sub_events.append((t + lag, 'sub_all', None, P('gov.policy.sub_bonus')))
        return dict(effective_at=t + lag, effect=f"受影响边可替代度 +{P('gov.policy.sub_bonus')}（第 {t + lag} 期起）")
    if action == 'launch_recruit':
        lag = P('gov.recruit.lag')
        return dict(effective_at=t + lag, effect=f'补链项目第 {t + lag} 期后才能投产，本次推演窗口内不改变冲击')
    return dict(effective_at=None, effect='无')


# ---------------------------------------------------------------- 主循环
def run(W, env: dict, policy=None, on_round=None) -> dict:
    """policy：None 用规则；或对象，提供 decide_round(t, items) -> {agent_id: (action, reason)}，
    一期只调用一次（MiroFish 也是按轮批量激活 Agent）。on_round(round_dict) 用于进度回报。"""
    world = World(W, env)
    for inj in env['config'].get('injections') or []:
        world.events.append((int(inj['period']), inj['kind'], inj['value']))
    agents = env['agents']
    mem = {a['id']: {} for a in agents}
    actions, rounds, policy_errors = [], [], []
    for t in range(world.T):
        series, src_sev = world.conduct_series()
        dur_eff = world.duration_at(t)
        remaining = max(0, dur_eff - t)
        active = []
        for a in agents:
            x = world.agent_exposure(a, series)[t] if a['kind'] == 'enterprise' and a['role'] == 'downstream' else 0.0
            if a['kind'] == 'enterprise' and a['role'] == 'downstream' and x <= 0 and t < a['first_exposed']:
                continue                                   # 冲击未到的下游企业本期不行动（同 MiroFish 按活跃度激活）
            obs = dict(t=t, exposure=round(x, 4), source_severity=round(src_sev[t], 4), remaining=remaining, reports=world._reports)
            # 已做过的动作不再提供（每个动作每个主体只做一次）
            avail = [k for k in a['actions'] if k == 'wait' or k not in mem[a['id']].get('done', set())]
            active.append((a, obs, avail))
        picks = {}
        if policy is not None and active:
            try:
                picks = policy.decide_round(t, [dict(agent=a, obs=o, actions=av) for a, o, av in active]) or {}
            except Exception as ex:  # noqa: BLE001 —— 大模型失败：本期全部退回规则
                policy_errors.append(dict(round=t, error=str(ex)[:200]))
                picks = {}
        acted = []
        for a, obs, avail in active:
            act, why = picks.get(a['id'], (None, ''))
            src = 'llm'
            if act not in avail:                           # 大模型没给、或给出动作集外 / 已做过的选项 → 退回规则
                act, why = rule_policy(a, obs, mem[a['id']])
                src = 'rule'
                if act not in avail:
                    act, why = 'wait', '可行动作已用完'
            if act == 'wait':
                continue
            mem[a['id']].setdefault('done', set()).add(act)
            eff = apply(world, a, act, t)
            rec = dict(round=t, agent_id=a['id'], agent=a['name'], role=a['role'], action=act, action_label=ACTIONS[a['kind']][act], hub_action=HM.agent_action(act),
                       reason=why, decided_by=src, observed=obs, effective_at=eff['effective_at'], effect=eff['effect'])
            actions.append(rec)
            acted.append(rec)
        peak_now = max([s[t] for s in series.values()] or [0.0])
        rd = dict(round=t, source_severity=round(src_sev[t], 4), max_impact=round(peak_now, 4), affected=sum(1 for s in series.values() if s[t] > 0),
                  actions=len(acted), reports=world._reports,
                  active_effects=sum(1 for x in world.sub_events if x[0] <= t) + sum(1 for c in world.cover if c[0] <= t) + sum(1 for sp in world.relief.values() for a_, b_, _ in sp if a_ <= t < b_))
        rounds.append(rd)
        if on_round:
            on_round(rd)
    final, src_sev = world.conduct_series()
    agent_exp = {a['id']: [round(v, 4) for v in world.agent_exposure(a, final)] for a in agents if a['kind'] == 'enterprise' and a['role'] == 'downstream'}
    return dict(actions=actions, rounds=rounds, series={k: [round(v, 4) for v in s] for k, s in final.items()}, source=[round(v, 4) for v in src_sev], agent_exposure=agent_exp,
                sub_bonus={f'{a}->{b}': round(v, 4) for (a, b), v in world.bonus_at(world.T).items()}, cover=[dict(from_period=a, value=round(v, 4)) for a, v in world.cover],
                policy_errors=policy_errors)


def baseline(W, env: dict) -> dict:
    """不行动基线：同一套逐期叠加口径、无任何主体行动（对比要在同一口径下做）"""
    world = World(W, env)
    for inj in env['config'].get('injections') or []:
        world.events.append((int(inj['period']), inj['kind'], inj['value']))
    s, src = world.conduct_series()
    agent_exp = {a['id']: [round(v, 4) for v in world.agent_exposure(a, s)] for a in env['agents'] if a['kind'] == 'enterprise' and a['role'] == 'downstream'}
    return dict(series={k: [round(v, 4) for v in x] for k, x in s.items()}, source=[round(v, 4) for v in src], agent_exposure=agent_exp)
