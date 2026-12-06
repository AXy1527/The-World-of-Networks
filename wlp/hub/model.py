"""model.py —— 本体中枢的模型层：事件与情景的建模、参数登记、行动目录、函数登记

全部来自 config/world_schema.yaml（v0.2 起事件模型并入这里，不再有单独的 industry_event_ontology.yaml）。
智能体理解事件、构造情景、选择行动，都按这里的定义；规则改了，依赖它的推演结果会标为过期（rules_digest）。

  schema()          整份世界 Schema
  event_model()     事件模型：families / subtypes（情景小类）/ params / types（事件类型）
  event_type(t)     一个事件类型的定义
  params()          参数登记：事件模型参数 + 影响推演参数 + 多主体推演参数 + 项目策划参数，统一结构
  actions(W)        统一行动目录：链见 12 类产业行动（世界数据）+ 企业经营行动（Schema 定义）
  agent_action(k)   多主体推演动作 → 中枢行动类型
  functions()       函数登记（impl 为平台实现路径）
  rules_digest()    模型层摘要：事件模型 + 全部参数
"""
from __future__ import annotations

from functools import lru_cache

from wlp.util import ROOT, digest, load_yaml

ZONES = ('fact', 'model', 'hypothesis')


@lru_cache
def schema() -> dict:
    s = load_yaml('world_schema.yaml')
    bad = [t['awareness_type'] for t in s['event_model']['types'] if t.get('simulable') not in ('yes', 'conditional', 'no')]
    if bad:   # YAML 1.1 会把裸 yes/no 解析成布尔值
        raise ValueError(f'事件模型 simulable 必须是带引号的 "yes"/"conditional"/"no"：{bad}')
    return s


def event_model() -> dict:
    return schema()['event_model']


def event_type(t: str) -> dict | None:
    return next((x for x in event_model()['types'] if x['awareness_type'] == t), None)


def zone_of(object_type: str) -> str | None:
    return (schema()['object_types'].get(object_type) or {}).get('zone')


# ---------------------------------------------------------------- 参数登记
def params() -> dict:
    """所有推演相关参数，统一为 {key: {value, label, source, calibrated, owner, status}}。
    status：已校准为 C，否则 H。owner 指出参数由哪一部分使用。"""
    from wlp.agents.swarm import rules as SR
    from wlp.hub import plan as PL
    from wlp.hub.sim import rules as RR
    out = {}

    def put(key, value, label, source, calibrated, owner):
        out[key] = dict(value=value, label=label, source=source, calibrated=bool(calibrated), owner=owner, status='C' if calibrated else 'H')

    em = event_model()['params']
    put('event.magnitude.default_when_total_stop', em['magnitude']['default_when_total_stop'], '停产但未说明占比时的冲击强度', 'design', False, 'event_to_scenario')
    for k, v in RR.PARAMS.items():
        put('impact.' + k, v['value'], v['label'], v['source'], v['calibrated'], 'impact')
    for s in RR.STRATEGIES:
        put(f'impact.strategy.{s["id"]}', dict(sub=s['sub'], dep=s['dep']), f'应对措施「{s["label"]}」对可替代度 / 依赖度的作用', 'design', False, 'impact')
    for k, v in SR.PARAMS.items():
        put('swarm.' + k, v['value'], v['label'], v['source'], v['calibrated'], 'swarm')
    for k, v in PL.PARAMS.items():
        put('plan.scenario.' + k, dict(k=v['k'], floor=v['floor']), f'项目策划情景「{v["label"]}」', 'design', False, 'plan')
    put('plan.success', PL.SUCCESS, '项目成功概率（按技术代际）', 'design', False, 'plan')
    return out


# ---------------------------------------------------------------- 行动目录
def actions(W=None) -> list:
    """统一行动目录。产业行动来自世界数据（链见 12 类，actor=government）；企业经营行动来自 Schema"""
    A = schema()['actions']
    rev = {}
    for agent_key, k in A['agent_map'].items():
        if k:
            rev.setdefault(k, []).append(agent_key)
    out = []
    for a in (W.actions.values() if W is not None else []):
        out.append(dict(key=a['key'], label=a['label'], actor='government', kind='industry', scope=a.get('scope'), meaning=a.get('command') or a.get('deliverable') or '',
                        agent_actions=rev.get(a['key'], [])))
    for k, a in A['enterprise'].items():
        out.append(dict(key=k, label=a['label'], actor=a['actor'], kind='enterprise', scope=a['scope'], meaning=a['meaning'], agent_actions=rev.get(k, [])))
    return out


def agent_action(agent_key: str) -> str | None:
    return schema()['actions']['agent_map'].get(agent_key)


# ---------------------------------------------------------------- 函数登记
def functions() -> dict:
    return schema()['functions']


def check_functions() -> list:
    """函数登记的 impl 必须指向平台里真实存在的函数；返回问题清单"""
    import ast
    bad = []
    for name, f in functions().items():
        path, _, fn = f['impl'].partition('#')
        p = ROOT / path
        if not p.is_file():
            bad.append(f'{name}: 文件不存在 {path}')
            continue
        defs = {n.name for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'))) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        if fn and fn.split('.')[-1] not in defs:
            bad.append(f'{name}: {path} 中没有 {fn}')
    return bad


def rules_digest() -> str:
    return digest(dict(event_model=event_model(), params=params(), actions=schema()['actions']))[:16]
