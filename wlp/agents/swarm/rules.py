"""rules.py —— 多主体推演的规则参数（主体动作的效果、时滞、触发条件）

设计参考 MiroFish（AGPL-3.0）的「主体配置 + 逐轮行动」架构，代码与参数为本平台独立实现。
每条参数带 source（design 设计约定 / default 默认假设）与 calibrated（是否经回测校准）——目前全部未校准，知识状态 H。

与影响推演引擎（wlp/hub/sim/rules.py）保持同一口径：
  - 切换供应商的见效时滞 = 影响推演 IOPE 中「备份供应」的切换周期 (1 − 平均可替代度) × switchFactor
  - 政府扶持政策的滞后期 = IOPE 中「扶持政策」窗口（9 期）
  - 补链招商的建设周期 = IOPE 中「补链招商」窗口（24 期）
这样单个主体的行动和影响推演页给出的应对措施判断一致：措施赶不赶得上，两边答案相同。
"""
from __future__ import annotations

PARAMS = {
    # ---- 企业：动用库存（立即生效，在库存月数内缓冲本节点承受的冲击）
    'inventory.relief': dict(value=0.6, source='default', calibrated=False, label='库存缓冲：动用期间本企业自身承受冲击削减比例（不改变环节冲击）'),
    'inventory.months.range': dict(value=(1, 3), source='default', calibrated=False, label='企业库存可支撑月数（按企业确定性取值）'),
    # ---- 企业：切换 / 新增供应商（时滞同 IOPE 备份供应切换周期）
    'switch.sub_bonus': dict(value=0.30, source='design', calibrated=False, label='切换供应商：所在环节入边可替代度提升（乘以本企业产能份额）'),
    'switch.self_relief': dict(value=0.5, source='default', calibrated=False, label='切换供应商生效后：本企业自身承受冲击削减比例'),
    # ---- 替代供给方：扩产（爬坡后补上冲击源的部分缺口）
    'expand.ramp': dict(value=3, source='default', calibrated=False, label='扩产爬坡期（期）'),
    'expand.cover_ratio': dict(value=0.5, source='default', calibrated=False, label='扩产可补缺口：自身产能份额 × 该比例'),
    'expand.cover_cap': dict(value=0.15, source='default', calibrated=False, label='单个替代方最多补上的冲击强度'),
    # ---- 政府
    'gov.report_trigger': dict(value=2, source='design', calibrated=False, label='政府介入：收到企业上报不少于该数'),
    'gov.coordinate.sub_bonus': dict(value=0.15, source='default', calibrated=False, label='保供协调：受影响边可替代度提升'),
    'gov.coordinate.lag': dict(value=1, source='default', calibrated=False, label='保供协调生效时滞（期）'),
    'gov.policy.sub_bonus': dict(value=0.20, source='design', calibrated=False, label='扶持政策：受影响边可替代度提升（同 IOPE 扶持政策）'),
    'gov.policy.lag': dict(value=9, source='design', calibrated=False, label='扶持政策滞后期（同 IOPE 政策窗口）'),
    'gov.recruit.lag': dict(value=24, source='design', calibrated=False, label='补链招商建设周期（同 IOPE 补链窗口）'),
    # ---- 主体规模控制（与 MiroFish 一样限制规模，避免一次推演生成过多主体）
    'agents.per_node': dict(value=5, source='design', calibrated=False, label='每个受影响环节最多选取的省内企业数'),
    'agents.max': dict(value=30, source='design', calibrated=False, label='单次推演主体上限'),
    'periods.min': dict(value=12, source='design', calibrated=False, label='推演最少期数'),
    'periods.max': dict(value=24, source='design', calibrated=True, label='推演最长期数（同影响推演 maxPeriod）'),
}


def P(key):
    return PARAMS[key]['value']


# 主体的封闭动作集（大模型决策也只能从这里选，选错退回规则）。
# 每个动作都映射到本体中枢的行动类型（config/world_schema.yaml#actions.agent_map；测试校验无遗漏）
ACTIONS = {
    'enterprise': {
        'draw_inventory': '动用库存，缓冲本环节冲击',
        'switch_supplier': '切换 / 新增供应商，降低对受冲击来源的依赖',
        'expand_capacity': '扩产，补上冲击源的供给缺口（仅替代供给方）',
        'report_gov': '向政府上报受影响情况',
        'wait': '观望，不采取行动',
    },
    'government': {
        'coordinate_supply': '保供协调：组织替代供给对接',
        'issue_policy': '出台扶持政策，降低对单一来源的硬依赖',
        'launch_recruit': '启动补链招商（建设周期长）',
        'wait': '继续观察',
    },
}

# 主体在本情景中的角色
ROLES = {
    'subject': '事件主体（冲击源）',
    'alt_supplier': '替代供给方（与冲击源同环节）',
    'downstream': '下游使用方（受冲击传导）',
    'government': '政府部门',
}
