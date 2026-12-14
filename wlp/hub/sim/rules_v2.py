"""rules_v2.py —— 传导规则 v2：情景预设 · 传导通道 · 缓冲与替代 · 余波

v1（rules.py + engine.conduct）只有一条公式：强度 × 依赖度 × (1 − 可替代度) × 0.78，每跳一次、立即到达、加总封顶。
它回答「会传到哪」，但回答不了「什么时候开始疼、疼多久、为什么这里先疼」。

v2 借 MiroFish 的思路：MiroFish 里一条帖子能不能传开，取决于主体的活跃度与响应延迟（response_delay）、
影响力权重（influence_weight）、平台的时间新鲜度衰减（recency）与病毒阈值（viral_threshold）、定时事件（scheduled_events）。
换到网链上，一份冲击沿一条供应关系传过去，同样取决于几件「各边不同、随时间变化」的事：

  ① 通道（relation_type）    原材料 / 零部件 / 装备 / 服务，传导强度、时滞、库存、替代难度各不相同      ← influence_weight
  ② 库存缓冲（buffer）        下游手里的库存先顶上，耗尽后冲击才传入；冲击停了库存慢慢补回            ← response_delay
  ③ 替代爬坡（switch ramp）   可替代度不是第一天就有：找到并认证替代来源要几期，期间冲击最尖锐          ← response_delay
  ④ 多源合成（noisy-OR）      多个上游同时出问题时按「至少一处卡住」合成，不再简单相加封顶
  ⑤ 余波（persistence）       冲击退去后订单积压 / 价格黏性让环节慢慢恢复，而不是下一期归零          ← recency 衰减
  ⑥ 牛鞭放大（bullwhip）      需求冲击逆流向上游时逐级放大（订单波动放大），供给冲击则逐级衰减          ← viral 放大
  ⑦ 冲击形态（shape）         骤停 / 逐步收紧 / 脉冲 / 衰减，停产结束后复产爬坡                          ← scheduled_events

每个情景预设 = 引擎方向 + 形态 + 上述机制的开关与系数。所有系数为推演侧我方设定（source=design/default），未校准（H）。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 通道（按平台供应关系类型 relation_type）
CHANNELS = {
    'RAW':   dict(label='原材料', w=1.00, inv=1.0, switch=4, note='库存约 1 个月，替代来源 4 期内到位'),
    'PART':  dict(label='零部件', w=1.00, inv=0.6, switch=6, note='库存约 0.6 个月，认证替代件约 6 期'),
    'EQUIP': dict(label='装备',   w=0.40, inv=0.0, switch=9, note='装备缺口先影响扩产与维护，对当期产出传导弱（×0.4），替代最慢'),
    'SERV':  dict(label='服务',   w=0.70, inv=0.0, switch=2, note='没有库存，但替代快（2 期）'),
}
DEFAULT_CHANNEL = 'PART'

GLOBAL = dict(
    attenuation=dict(value=0.78, label='每跳衰减（同 v1）'),
    threshold=dict(value=0.05, label='影响阈值（v1 为 0.08；v2 有缓冲与爬坡，冲击更「实」，阈值放低以看到弱传导）'),
    refill=dict(value=0.25, label='库存回补：没有缺口的一期补回 0.25 个月'),
    tail=dict(value=[0.5, 0.25], label='复产爬坡：停产结束后两期冲击源仍为原强度的 50% / 25%'),
    amp_cap=dict(value=1.0, label='牛鞭放大后强度上限'),
)
G = lambda k: GLOBAL[k]['value']

# ---------------------------------------------------------------- 冲击形态
SHAPES = {
    'step': '骤停：持续期内保持原强度，结束后复产爬坡',
    'ramp': '逐步收紧：前 3 期从 1/3 爬到满强度（如出口管制分批生效）',
    'pulse': '脉冲：只在第 0 期打一次（如一次性事故）',
    'decay': '衰减：每期衰减 25%（如突发停电后逐步恢复）',
}


def shape_at(shape: str, t: int, dur: int, sev: float, tail: bool = True) -> float:
    if shape == 'pulse':
        return sev if t == 0 else 0.0
    if t < dur:
        if shape == 'ramp':
            return sev * min(1.0, (t + 1) / 3)
        if shape == 'decay':
            return sev * 0.75 ** t
        return sev
    k = t - dur
    if tail and shape in ('step', 'ramp') and k < len(G('tail')):
        return sev * G('tail')[k]
    return 0.0


# ---------------------------------------------------------------- 情景预设
# engine 沿用 v1 的六类方向（+ 成本上升）；mods 为 v2 机制的开关与系数
#   buffer 库存是否起作用 · inv 库存倍数 · sub 可替代度折扣（替代来源同样受限时 < 1）· ramp 替代是否爬坡
#   persist 余波（上一期强度的保留比例）· amp 每跳牛鞭放大 · w 情景整体传导折扣
PRESETS = {
    'halt':        dict(label='停产检修', engine='supply_cut', polarity=-1, shape='step', severity=0.8, duration=3,
                        mods=dict(buffer=True, inv=1.0, sub=1.0, ramp=True, persist=0.45, amp=1.0, w=1.0),
                        desc='工厂停产 / 检修 / 事故，计划内或突发，结束后复产爬坡', subtypes=['S1'], cues=['停产', '检修', '停工', '事故', '火灾', '爆炸']),
    'embargo':     dict(label='断供 · 出口管制', engine='supply_cut', polarity=-1, shape='ramp', severity=0.9, duration=12,
                        mods=dict(buffer=True, inv=1.0, sub=0.5, ramp=True, persist=0.6, amp=1.0, w=1.0),
                        desc='管制 / 制裁 / 禁运分批生效；替代来源同样受限（可替代度打五折），持续长', subtypes=['T3'], cues=['管制', '制裁', '禁令', '禁运', '实体清单', '断供', '停供']),
    'cut_back':    dict(label='产能收缩', engine='supply_cut', polarity=-1, shape='step', severity=0.4, duration=6,
                        mods=dict(buffer=True, inv=1.0, sub=1.0, ramp=True, persist=0.4, amp=1.0, w=1.0),
                        desc='减产 / 限产 / 降负荷，部分供给缺口', subtypes=['S3'], cues=['减产', '限产', '降负荷', '收缩']),
    'logistics':   dict(label='物流中断', engine='supply_cut', polarity=-1, shape='decay', severity=0.6, duration=3,
                        mods=dict(buffer=True, inv=1.0, sub=0.8, ramp=False, persist=0.3, amp=1.0, w=1.0),
                        desc='港口 / 运输 / 通关受阻，冲击来得快去得快，库存是主要缓冲', subtypes=[], cues=['港口', '物流', '航运', '运输', '封港', '通关']),
    'cost_up':     dict(label='原材料涨价', engine='cost_push', polarity=-1, shape='step', severity=0.5, duration=6,
                        mods=dict(buffer=True, inv=1.0, sub=0.3, ramp=False, persist=0.7, amp=1.0, w=0.6),
                        desc='成本沿供应链向下游转嫁（转嫁率 60%）；库存是旧价，延后传导；价格黏性，回落慢', subtypes=['C1'], cues=['涨价', '上涨', '提价', '成本']),
    'demand_up':   dict(label='需求扩张', engine='demand_shift', polarity=1, shape='ramp', severity=0.5, duration=9,
                        mods=dict(buffer=False, inv=0.0, sub=0.5, ramp=False, persist=0.6, amp=1.15, w=1.0),
                        desc='下游订单增长，逆流向上游拉动；逐级放大（牛鞭效应 ×1.15/跳）', subtypes=['D1'], cues=['订单', '需求增长', '爆单', '热销']),
    'demand_down': dict(label='需求萎缩', engine='demand_shift', polarity=-1, shape='step', severity=0.5, duration=6,
                        mods=dict(buffer=False, inv=0.0, sub=0.5, ramp=False, persist=0.6, amp=1.15, w=1.0),
                        desc='下游砍单，逆流向上游传导并逐级放大（去库存）', subtypes=['D2'], cues=['砍单', '需求下滑', '销量下滑', '去库存']),
    'expand':      dict(label='产能扩张', engine='capacity_expand', polarity=1, shape='ramp', severity=0.5, duration=12,
                        mods=dict(buffer=False, inv=0.0, sub=0.5, ramp=False, persist=0.8, amp=1.0, w=1.0),
                        desc='新产线投产，向下游释放供给与价格压力，收益持续', subtypes=['S2'], cues=['扩产', '投产', '新产线', '扩建']),
    'tech_shift':  dict(label='技术替代', engine='tech_substitution', polarity=1, shape='ramp', severity=0.5, duration=12,
                        mods=dict(buffer=False, inv=0.0, sub=0.5, ramp=False, persist=0.8, amp=1.0, w=0.8),
                        desc='新技术路线替代旧路线，沿供应与替代关系双向传导', subtypes=['T1'], cues=['替代', '迭代', '新一代']),
    'relocate':    dict(label='龙头企业迁出', engine='firm_migration', polarity=-1, shape='ramp', severity=0.6, duration=12,
                        mods=dict(buffer=True, inv=1.0, sub=1.0, ramp=True, persist=0.6, amp=1.0, w=1.0),
                        desc='龙头外迁，本地供给逐步流失', subtypes=['L1'], cues=['迁出', '外迁', '搬迁', '转移']),
    'policy':      dict(label='政策扶持', engine='policy_support', polarity=1, shape='ramp', severity=0.4, duration=12,
                        mods=dict(buffer=False, inv=0.0, sub=0.5, ramp=False, persist=0.8, amp=1.0, w=1.0),
                        desc='补贴 / 专项落地，本节点及下游受益', subtypes=['P1'], cues=['补贴', '专项', '扶持', '政策']),
}

# 引擎 → 默认预设（v1 情景类型 / 事件情景小类没有预设时用）
ENGINE_PRESET = {'supply_cut': 'halt', 'demand_shift': 'demand_up', 'capacity_expand': 'expand', 'tech_substitution': 'tech_shift',
                 'firm_migration': 'relocate', 'policy_support': 'policy', 'cost_push': 'cost_up'}


def preset_for_subtype(subtype: str | None, text: str = '') -> str | None:
    """事件情景小类 + 原文 → 预设。原文出现管制 / 制裁等词时，供给中断升级为「断供 · 出口管制」"""
    if subtype in ('S1', 'S3') and any(c in text for c in PRESETS['embargo']['cues']):
        return 'embargo'
    if subtype == 'S1' and any(c in text for c in PRESETS['logistics']['cues']):
        return 'logistics'
    for k, p in PRESETS.items():
        if subtype in p['subtypes']:
            return k
    return None


def rule_card(preset: str) -> list:
    """给界面和报告看的「这次按什么规则传」：一行一条"""
    p = PRESETS[preset]
    m = p['mods']
    from wlp.hub.sim.rules import SCENARIO_TYPES
    st = SCENARIO_TYPES[p['engine']]
    out = [f"方向：{st['desc']}",
           f"形态：{SHAPES[p['shape']]}"]
    if m['buffer']:
        out.append('库存缓冲：下游先用库存顶上（原材料约 1 个月、零部件约 0.6 个月），耗尽后冲击才传入；冲击停后库存每期回补 0.25 个月'
                   + (f"（本情景库存 ×{m['inv']}）" if m['inv'] != 1 else ''))
    if m['ramp']:
        out.append('替代爬坡：替代来源要逐期到位（服务 2 期、原材料 4 期、零部件 6 期、装备 9 期），刚断供时最疼')
    if m['sub'] < 1:
        out.append(f"替代受限：可替代度打 {int(m['sub'] * 10)} 折" + ('（替代来源同样受管制）' if preset == 'embargo' else ''))
    if m['amp'] > 1:
        out.append(f"牛鞭放大：每向上游一级放大 ×{m['amp']}")
    if m['w'] < 1:
        out.append(f"传导折扣：×{m['w']}" + ('（成本只部分转嫁）' if preset == 'cost_up' else ''))
    out.append(f"余波：冲击退去后每期保留上一期的 {int(m['persist'] * 100)}%" + ('（价格黏性）' if preset == 'cost_up' else '（订单积压 / 复产爬坡）'))
    out.append('通道：装备缺口对当期产出只传 40%，服务传 70%；多个上游同时出问题按「至少一处卡住」合成')
    return out


def catalog() -> list:
    from wlp.hub.sim.rules import SCENARIO_TYPES
    return [dict(id=k, label=p['label'], engine=p['engine'], engine_label=SCENARIO_TYPES[p['engine']]['label'], polarity=p['polarity'],
                 shape=p['shape'], severity=p['severity'], duration=p['duration'], desc=p['desc'], rules=rule_card(k)) for k, p in PRESETS.items()]
