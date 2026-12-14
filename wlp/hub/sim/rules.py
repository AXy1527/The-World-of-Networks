"""rules.py —— 推演规则库（参数、分级、情景类型、应对措施）

取值参考 industrial_agentic_rag_web/js/sim_rules.js v1.0.0 与 simulation.js（SIM_SCENARIO_TYPES、SIM_STRATEGY_DEFS），
在本平台独立维护。每条带 source（design 设计约定 / default 默认假设）与 calibrated（是否经回测校准）——目前全部未校准。
"""
from __future__ import annotations

PARAMS = {
    'conduct.attenuation': dict(value=0.78, source='default', calibrated=False, label='每跳衰减系数'),
    'conduct.threshold': dict(value=0.08, source='design', calibrated=False, label='影响阈值'),
    'conduct.maxPeriod': dict(value=24, source='design', calibrated=True, label='推演最长期数（期≈月）'),
    'edge.blocked': dict(value=0.2, source='design', calibrated=False, label='卡点判定：可替代度低于'),
    'edge.altPath': dict(value=0.45, source='design', calibrated=False, label='替代路径判定：可替代度不低于'),
    'recovery.switchFactor': dict(value=12, source='default', calibrated=False, label='替代切换期系数'),
    'resilience.penalty': dict(value=dict(blocked=12, peak=40, recoveryCap=20, impactPerNode=1.5, impactCap=15), source='design', calibrated=False, label='韧性扣分权重'),
    'keyNode.fanoutWeight': dict(value=0.15, source='design', calibrated=False, label='关键节点：下游覆盖权重'),
    'kappa.down': dict(value=[[0.6, 2], [0.3, 1]], source='design', calibrated=False, label='产品影响强度 → 链内节点降档（κ↓）'),
}


def P(key):
    return PARAMS[key]['value']


def impact_level(x: float) -> str:
    return '高' if x >= 0.6 else '中' if x >= 0.3 else '低'


def resilience_grade(score: float) -> str:
    return 'A' if score >= 70 else 'B' if score >= 50 else 'C' if score >= 30 else 'D'


SCENARIO_TYPES = {
    'supply_cut': dict(label='断供', direction='downstream', sign=-1, rels=['supplies', 'dependsOn', 'bottleneck'], desc='上游供给中断，沿供应链向下游逐级传导'),
    'demand_shift': dict(label='需求变化', direction='upstream', sign=1, rels=['supplies', 'dependsOn'], desc='下游需求变化，向上游逆向传导'),
    'capacity_expand': dict(label='产能扩张', direction='downstream', sign=1, rels=['supplies'], desc='本节点产能增加，向下游传导竞争与价格压力'),
    'tech_substitution': dict(label='技术替代', direction='both', sign=1, rels=['substitutes', 'supplies'], desc='技术路线替代，沿替代关系双向传导'),
    'firm_migration': dict(label='企业迁移', direction='downstream', sign=-1, rels=['supplies', 'dependsOn'], desc='龙头企业迁出，本节点及上下游受影响'),
    'policy_support': dict(label='政策扶持', direction='downstream', sign=1, rels=['supplies'], desc='产业政策落地，本节点及下游受益'),
    'cost_push': dict(label='成本上升', direction='downstream', sign=-1, rels=['supplies'], desc='上游涨价沿供应链向下游部分转嫁（v2 规则）'),
}

# 应对措施：前提（pre）与见效窗口（window）决定能否赶上本次冲击（IOPE）
STRATEGIES = [
    dict(id='backup', label='备份供应', desc='为受冲击环节引入替代来源（+0.30 可替代度）', sub=0.30, dep=0.0,
         pre=[('hasAlt', '存在可替代来源', lambda c: c['altEdges'] > 0, '全部受影响边都是不可替代卡点，备份供应无从谈起')],
         window=lambda c: c['switchPeriod'], window_label='切换周期', horizon='短期（1–2 个季度）'),
    dict(id='reshore', label='补链招商', desc='本地培育替代供给，显著降低单点依赖（+0.50 可替代度）', sub=0.50, dep=0.0,
         pre=[('hasBlocked', '存在不可替代卡点', lambda c: c['blockedCount'] > 0, '本情景没有卡点，补链缺乏靶点')],
         window=lambda c: 24, window_label='建设周期', horizon='中长期（18–36 个月）'),
    dict(id='policy', label='扶持政策', desc='降低下游对该供给的硬依赖（+0.20 可替代度 / −0.15 依赖度）', sub=0.20, dep=-0.15,
         pre=[('hasTargets', '存在受影响环节', lambda c: c['affectedEdges'] > 0, '没有受影响环节，政策无作用对象')],
         window=lambda c: 9, window_label='政策滞后期', horizon='中期（3–12 个月）'),
]

# 链位势（路线图口径）
R5 = ['缺位', '薄弱', '一般', '较强', '领先']
R4 = ['薄弱', '一般', '较强', '领先']
NODE_SCORE = {'缺位': 0, '薄弱': 1, '一般': 2, '较强': 3, '领先': 4}
CHAIN_TH = [1.85, 2.65, 3.45]
