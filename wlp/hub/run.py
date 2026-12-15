"""run.py —— 推演：一个模块，一条流程

一次推演是一个有编号的对象（假设区 sim_run，kind='run'），五个阶段都在同一个对象上推进：

  1 起点 origin     从一个事件出发 / 用户自定义一个冲击 / 从一条链上的项目出发
  2 定位 locate     定情景（事件走 event_to_scenario，自定义走参数）→ 锚点产品环节 → 平台节点 → 相关链与省内企业
  3 推演 simulate   内核 loop.run：冲击沿网链逐期扩散；每期的「谁受影响、多强、第几期到」都留痕
  4 干预 intervene  任意时点、任意环节：加一份冲击（突发事件）/ 提升某些边的可替代度（项目策划、主体行动）
                    每次干预后一键重推，并与「没有这次干预」的对照结果并排比较
  5 报告 report     概览 · 逐期传导 · 关键环节 · 链位势 · 省内暴露 · 干预台账（含反事实差值）· 建议 · 口径

原来三个入口（影响推演 / 多主体推演 / 项目策划）在这个对象上分别是：
  影响推演   = 只做 1—3
  多主体推演 = 在 4 里由主体智能体按规则逐期产生干预（wlp/agents/swarm 提供 decide）
  项目策划   = 在 4 里用项目产生带建设周期的干预，并改写链位势

所有数字由引擎算；大模型只写作（可选）。结论存假设区，不写回事实区；前提变化即标为过期。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from wlp.hub import plan as PL
from wlp.hub import scenario as SC
from wlp.hub.sim import advise as AD
from wlp.hub.sim import loop
from wlp.hub.sim import rules_v2 as R2
from wlp.hub.sim.rules import SCENARIO_TYPES
from wlp.util import digest, round_tree

now = lambda: datetime.now(timezone.utc).isoformat(timespec='seconds')

ORIGINS = {
    'event': '从一个产业事件出发',
    'hypothesis': '自定义一个冲击 / 情景',
    'project': '在一条产业链上策划项目',
}
PHASES = [
    dict(key='origin', label='起点', hint='事件、自定义冲击，或一条链上的项目'),
    dict(key='locate', label='定位', hint='定情景、锚点环节、平台节点、相关链'),
    dict(key='simulate', label='推演', hint='冲击沿网链逐期扩散，逐期留痕'),
    dict(key='intervene', label='干预', hint='任意时点任意环节加冲击，或提升可替代度'),
    dict(key='report', label='报告', hint='传导 · 关键环节 · 链位势 · 暴露 · 干预台账'),
]

# 项目 → 干预：建设周期（期）与对上游依赖的替代作用（可替代度增量）
# 与影响推演 IOPE 的口径一致（补链招商 24 期 / 扶持政策 9 期），未校准
PROJECT_EFFECT = {
    '新建': dict(lag=18, sub=0.45, why='新建项目投产'),
    '续建': dict(lag=8, sub=0.30, why='续建项目投产'),
    '招引': dict(lag=12, sub=0.40, why='招引项目落地投产'),
}


class Runs:
    def __init__(self, platform):
        self.p = platform
        self.hyp = platform.hyp

    # ------------------------------------------------------------ 存取
    def save(self, r: dict) -> dict:
        r['updated_at'] = now()
        r['digest'] = digest({k: v for k, v in r.items() if k not in ('digest', 'updated_at')})
        self.hyp('INSERT OR REPLACE INTO sim_run(id, kind, scenario_id, parent_id, origin, doc, digest, created_at) VALUES(?,?,?,?,?,?,?,?)',
                 (r['id'], 'run', (r.get('scenario') or {}).get('id'), r.get('parent_id'), r['origin']['kind'], self._json(r), r['digest'], r['created_at']))
        self.p.con.commit()
        return r

    @staticmethod
    def _json(d):
        import json
        return json.dumps(d, ensure_ascii=False)

    def get(self, rid: str) -> dict | None:
        import json
        row = self.p.con.execute("SELECT doc FROM sim_run WHERE id=? AND kind='run'", (rid,)).fetchone()
        return json.loads(row['doc']) if row else None

    def list(self, limit: int = 40) -> list:
        import json
        out = []
        for row in self.p.con.execute("SELECT doc FROM sim_run WHERE kind='run' ORDER BY created_at DESC LIMIT ?", (limit,)):
            d = json.loads(row['doc'])
            out.append(dict(id=d['id'], created_at=d['created_at'], title=d['title'], origin=d['origin']['kind'], phase=d.get('phase'),
                            anchor=(d.get('locate') or {}).get('anchor_name'), params=d.get('spec'), interventions=len(d.get('interventions') or []),
                            simulated=bool(d.get('result')), summary=(d.get('result') or {}).get('summary'), staleness=self.staleness(d)))
        return out

    def staleness(self, r: dict) -> dict:
        why, pre = [], r.get('premises') or {}
        if pre.get('world') and pre['world'] != self.p.W.version:
            why.append('世界数据已变化')
        if pre.get('crosswalk') and pre['crosswalk'] != self.p.W.crosswalk_version:
            why.append('身份对照已变化')
        if pre.get('kernel') and pre['kernel'] != self.kernel_digest():
            why.append('推演内核已变化')
        for x in (r.get('interventions') or []):
            if x.get('event_ref'):
                ev = self.p.events.get(x['event_ref'])
                if not ev:
                    why.append(f"干预引用的态势事件已退出本体：{x['event_ref']}")
        return dict(fresh=not why, reasons=why)

    @staticmethod
    def kernel_digest() -> str:
        import hashlib
        from pathlib import Path
        here = Path(__file__).resolve().parent.parent / 'hub' / 'sim'
        files = ('loop.py', 'engine.py', 'network.py', 'rules.py', 'rules_v2.py', 'inferred.py')
        return hashlib.sha256(b''.join((here / f).read_bytes() for f in files)).hexdigest()[:16]

    # ------------------------------------------------------------ 1 起点
    def start(self, origin: dict, title: str | None = None) -> dict:
        """origin = {kind:'event', event_id} | {kind:'hypothesis', concept, engine, magnitude, duration, subject?}
                   | {kind:'project', chain_no, projects?, concept?, engine?, magnitude?, duration?}"""
        kind = origin.get('kind')
        if kind not in ORIGINS:
            raise ValueError(f'未知的起点类型：{kind}')
        rid = 'RUN-' + uuid.uuid4().hex[:8]
        r = dict(kind='wlp.run', id=rid, created_at=now(), phase='origin', origin=dict(origin),
                 title=title or self._default_title(origin), scenario=None, locate=None, spec=None,
                 interventions=[], result=None, report=None, notes=[],
                 premises=dict(world=self.p.W.version, crosswalk=self.p.W.crosswalk_version, kernel=self.kernel_digest()))
        r = self.save(r)
        self.p.orch.log(rid, 'run', 'start', f'创建推演：{ORIGINS[kind]}', dict(origin=origin))
        return r

    def _default_title(self, origin: dict) -> str:
        if origin['kind'] == 'event':
            ev = self.p.events.get(origin['event_id'])
            return (ev or {}).get('title') or origin['event_id']
        if origin['kind'] == 'hypothesis':
            name = (self.p.W.concepts.get(origin.get('concept')) or {}).get('name') or origin.get('concept') or '自定义'
            eng = (R2.PRESETS.get(origin.get('preset')) or {}).get('label') or SCENARIO_TYPES.get(origin.get('engine'), {}).get('label', origin.get('engine') or '停产检修')
            return f'假设：{name} · {eng}'
        ch = self.p.W.chains.get(int(origin['chain_no']))
        ds = origin.get('designs') or []
        if ds:
            return f"{ds[0].get('name') or '项目'}{' 等 ' + str(len(ds)) + ' 个项目' if len(ds) > 1 else ''} · {ch['name'] if ch else ''}"
        return f"{ch['name'] if ch else origin['chain_no']} · 项目策划"

    # ------------------------------------------------------------ 2 定位
    def locate(self, rid: str, override: dict | None = None) -> dict:
        """定情景与核心实体。事件走中枢函数 event_to_scenario；自定义直接成情景；项目由链与项目反推环节"""
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        o = r['origin']
        W = self.p.W
        loc = dict(anchor=None, anchor_name=None, platform_node=None, platform_node_name=None, engine=None, engine_label=None,
                   magnitude=None, duration=None, polarity=None, scenario_id=None, chains=[], firms_zj=0, ready=True, blocking=[], warnings=[])
        spec = None
        if o['kind'] == 'event':
            sc = self.p.plan(o['event_id'], override)
            r['scenario'] = dict(id=sc['id'], digest=sc['digest'], mapping=sc['mapping'], anchor=sc['anchor'], params=sc['params'], readiness=sc['readiness'],
                                 llm=sc.get('llm'), event=dict(id=o['event_id'], title=(self.p.events.get(o['event_id']) or {}).get('title')))
            loc.update(anchor=sc['anchor']['concept'], anchor_name=sc['anchor']['concept_name'], platform_node=sc['anchor']['platform_node'],
                       platform_node_name=sc['anchor']['platform_name'], engine=sc['mapping']['engine'],
                       engine_label=(SCENARIO_TYPES.get(sc['mapping']['engine']) or {}).get('label'),
                       magnitude=(sc['params']['magnitude'] or {}).get('value'), duration=(sc['params']['duration'] or {}).get('value'),
                       polarity=sc['mapping']['polarity'], scenario_id=sc['id'], ready=sc['readiness']['ready'],
                       blocking=sc['readiness']['blocking'], warnings=sc['readiness']['warnings'])
            ev = self.p.events.get(o['event_id']) or {}
            preset = (override or {}).get('preset') or R2.preset_for_subtype(sc['mapping'].get('subtype'), ' '.join(str(ev.get(k) or '') for k in ('title', 'summary', 'object')))
            if preset and R2.PRESETS[preset]['engine'] != loc['engine']:
                preset = R2.ENGINE_PRESET.get(loc['engine'])
            loc['preset'] = preset or R2.ENGINE_PRESET.get(loc['engine'])
            # 原文没给强度 / 持续期：按情景预设的典型值补齐（标为「预设默认」，知识状态 H），不再卡住推演；用户可在 01 卡里改
            if loc['anchor'] and loc['engine'] and loc['preset']:
                P0, filled = R2.PRESETS[loc['preset']], []
                if loc['magnitude'] is None:
                    loc['magnitude'] = P0['severity']; filled.append(f"强度 {P0['severity']}")
                if loc['duration'] is None:
                    loc['duration'] = P0['duration']; filled.append(f"持续 {P0['duration']} 期")
                if filled:
                    loc['blocking'] = [b for b in loc['blocking'] if not b.startswith(('缺少冲击强度', '缺少持续期'))]
                    loc['ready'] = not loc['blocking']
                    loc['defaults'] = filled
                    loc['warnings'] = list(loc.get('warnings') or []) + [f"原文没有给出{'、'.join(x.split(' ')[0] for x in filled)}，按「{P0['label']}」预设取 {'、'.join(filled)}（我方设定，可在下方调整）"]
            loc['subject'] = ev.get('subject')
            if loc['anchor'] and loc['engine']:
                spec = dict(target=loc['anchor'], engine=loc['engine'], severity=loc['magnitude'], duration=loc['duration'], polarity=loc['polarity'],
                            periods=max(int(loc['duration'] or 6) + 10, 14), sustain=True, rules='v2', preset=loc['preset'], subject=ev.get('subject'))
        elif o['kind'] == 'hypothesis':
            if override:
                o = dict(o, **{k: v for k, v in override.items() if k in ('concept', 'preset', 'magnitude', 'duration')})
                r['origin'] = o
                r['title'] = self._default_title(o)
            cid = o.get('concept')
            if cid not in W.concepts:
                loc.update(ready=False, blocking=[f'产品环节不在依赖图上：{cid}'])
            a = W.concept_anchor.get(cid) or {}
            preset = o.get('preset') if o.get('preset') in R2.PRESETS else R2.ENGINE_PRESET.get(o.get('engine') or 'supply_cut', 'halt')
            P0 = R2.PRESETS[preset]
            engine = P0['engine']
            loc['preset'] = preset
            o = dict(o, magnitude=o.get('magnitude') or P0['severity'], duration=o.get('duration') or P0['duration'])
            loc.update(anchor=cid, anchor_name=(W.concepts.get(cid) or {}).get('name'), platform_node=a.get('node'), platform_node_name=a.get('node_name'),
                       engine=engine, engine_label=(SCENARIO_TYPES.get(engine) or {}).get('label'),
                       magnitude=float(o.get('magnitude') or 0.7), duration=int(o.get('duration') or 6),
                       polarity=-1 if (SCENARIO_TYPES.get(engine) or {}).get('sign', -1) < 0 else 1,
                       ready=cid in W.concepts)
            if loc['ready']:
                spec = dict(target=cid, engine=engine, severity=loc['magnitude'], duration=loc['duration'], polarity=P0['polarity'],
                            periods=int(o.get('periods') or min(36, max(int(loc['duration']) + 10, 14))), subject=o.get('subject'), sustain=True,
                            rules='v2', preset=preset, shape=o.get('shape') or P0['shape'])
                loc['polarity'] = P0['polarity']
        else:  # project：在链上设计项目（designs），可叠加一次压力测试冲击（stress）
            no = int(o['chain_no'])
            ch = W.chains[no]
            PJ = self.p.project_designer
            designs = [PJ.normalize(no, d) for d in (o.get('designs') or [])]
            o['designs'] = designs
            r['origin'] = o
            if not designs:
                loc.update(ready=False, blocking=['还没有设计项目：先在链上选一个节点，自定义或让大模型生成项目'])
            mapped = [d for d in designs if d['concept']]
            if designs and not mapped:
                loc.update(ready=False, blocking=['项目所在节点没有对应到推演图上的产品环节，请在项目里手选一个环节'])
            stress = o.get('stress') or {}
            first = mapped[0] if mapped else None
            loc.update(chain_no=no, chain=ch['name'], projects=len(designs), designs=[dict(id=d['id'], name=d['name'], node=d['node_name'], concept=d['concept'],
                                                                                         concept_name=d['concept_name'], at=d['start'] + d['build']) for d in designs])
            if stress.get('concept') or stress.get('on'):
                preset = stress.get('preset') if stress.get('preset') in R2.PRESETS else 'embargo'
                P0 = R2.PRESETS[preset]
                tgt = stress.get('concept') or self._stress_target(first['concept'] if first else None)
                loc['preset'] = preset
                if tgt:
                    at = min([d['start'] + d['build'] for d in designs] or [0])
                    start = int(stress['start']) if stress.get('start') not in (None, '') else at + max(1, max([d['ramp'] for d in designs] or [1]))
                    spec = dict(target=tgt, engine=P0['engine'], severity=float(stress.get('magnitude') or P0['severity']), duration=int(stress.get('duration') or P0['duration']),
                                polarity=P0['polarity'], periods=min(48, start + int(stress.get('duration') or P0['duration']) + 10), sustain=True, rules='v2', preset=preset,
                                shape=P0['shape'], start=start)
                    loc.update(anchor=tgt, anchor_name=(W.concepts.get(tgt) or {}).get('name'), engine=P0['engine'], engine_label=P0['label'],
                               magnitude=spec['severity'], duration=spec['duration'], polarity=P0['polarity'], stress_start=start,
                               platform_node=(W.concept_anchor.get(tgt) or {}).get('node'), platform_node_name=(W.concept_anchor.get(tgt) or {}).get('l4_name'))
            if not spec and first:
                # 不做压力测试：看项目建成后的「带动」—— 新增供给按产能扩张规则从项目环节向下游扩散
                P0 = R2.PRESETS['expand']
                at = min(d['start'] + d['build'] for d in mapped)
                share = max(d['share'] for d in mapped)
                loc['preset'] = 'expand'
                spec = dict(target=first['concept'], engine='capacity_expand', severity=round(min(0.8, share * 1.2), 3), duration=max(d['ramp'] for d in mapped) + 12,
                            polarity=1, periods=min(48, at + max(d['ramp'] for d in mapped) + 14), sustain=True, rules='v2', preset='expand', shape='ramp', start=at,
                            uplift=True)
                loc.update(anchor=first['concept'], anchor_name=first['concept_name'], engine='capacity_expand', engine_label='项目带动（新增供给向下游扩散）',
                           magnitude=spec['severity'], duration=spec['duration'], polarity=1,
                           platform_node=(W.concept_anchor.get(first['concept']) or {}).get('node'), platform_node_name=(W.concept_anchor.get(first['concept']) or {}).get('l4_name'))
        # 相关链与省内实体（核心实体）：从锚点经身份对照落到链内节点、企业
        if loc['anchor']:
            loc['chains'] = self._chains_of(loc['anchor'])
            loc['firms_zj'] = self._firms_zj(loc['platform_node'])
            loc['reach'] = self.reach(loc['anchor'], loc.get('engine'))
            if loc['reach']['neighbors'] == 0 and loc.get('engine'):
                loc['warnings'] = (loc.get('warnings') or []) + [loc['reach']['note']]
            if loc.get('preset'):
                loc['preset_label'] = R2.PRESETS[loc['preset']]['label']
                loc['rules'] = R2.rule_card(loc['preset'])
        r['locate'], r['spec'], r['phase'] = round_tree(loc), spec, 'locate'
        if not loc['ready']:
            r['notes'] = loc['blocking']
        r = self.save(r)
        self.p.orch.log(rid, 'run', 'locate', f"锚点 {loc['anchor_name'] or '—'} · {loc['engine_label'] or '—'}", dict(locate=loc))
        return r

    def reach(self, cid: str, engine: str | None) -> dict:
        """锚点在推演图上能不能传：沿情景方向的直接邻居数、其中推断边数、可达环节数（≤8 跳）"""
        from wlp.hub import sim
        from wlp.hub.sim.network import derive_view
        net = sim.net_of(self.p.W)
        eng = engine if engine in SCENARIO_TYPES else 'supply_cut'
        d = SCENARIO_TYPES[eng]['direction']
        nb = net.up.get(cid, []) if d == 'upstream' else (net.down.get(cid, []) + net.up.get(cid, [])) if d == 'both' else net.down.get(cid, [])
        v = derive_view(net, cid, eng) if cid in net.nodes else dict(nodes=[cid], edges=[])
        inf = sum(1 for e in v['edges'] if e.status == 'inferred')
        dirw = {'downstream': '下游', 'upstream': '上游', 'both': '上下游'}[d]
        note = ''
        if not nb:
            other = len(net.up.get(cid, [])) if d == 'downstream' else len(net.down.get(cid, []))
            note = (f"该环节在推演图上没有{dirw}依赖（平台尚未给出它的{dirw}供应关系）"
                    + (f"；它有 {other} 条{'上游' if d == 'downstream' else '下游'}依赖——它可能是链的末端产品，冲击只停在本环节。可换成它的上游环节做冲击源，或改用需求类情景" if other else '；平台和推断都没有它的供应关系，冲击只停在本环节'))
        return dict(direction=dirw, neighbors=len(nb), reachable=len(v['nodes']) - 1, edges=len(v['edges']), inferred=inf, note=note,
                    suggest=[dict(id=u, name=self.p.W.concepts[u]['name']) for u, _ in net.up.get(cid, [])[:4]] if not nb and d == 'downstream' else [])

    def _stress_target(self, concept: str | None) -> str | None:
        """压力测试默认冲击源：项目环节的上游里依赖度 ×（1 − 可替代度）最大的一个（最可能被卡的来源）；没有上游就是它自己"""
        if not concept:
            return None
        from wlp.hub import sim
        ups = sim.net_of(self.p.W).up.get(concept, [])
        if not ups:
            return concept
        return max(ups, key=lambda x: x[1].dependency * (1 - x[1].substitutability))[0]

    def _concepts_of_chain_node(self, no: int, idx: int) -> list:
        key = f'C{no:03d}-N{idx:02d}'
        return [cid for cid, xs in self.p.W.concept_roadmap.items() if any(x[0] == key for x in xs)]

    def _chains_of(self, concept: str) -> list:
        W = self.p.W
        return [dict(chain_no=int(k[1:4]), chain=cname, node_name=short) for k, cname, short in W.concept_roadmap.get(concept, [])]

    def _firms_zj(self, node: str | None) -> int:
        if not node:
            return 0
        W = self.p.W
        l4 = node if len(node.split('.')) == 4 else '.'.join(node.split('.')[:4])
        return sum(1 for f in W.firms_by_l4.get(l4, {}) if (W.enterprises.get(f) or {}).get('province') == '浙江省')

    # ------------------------------------------------------------ 3 推演
    def simulate(self, rid: str, spec_patch: dict | None = None, agents: bool | None = None, on_step=None) -> dict:
        """推演（或重推）。agents=True 让主体进场并保持开启，False 关闭，None 沿用上次设置"""
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        if not r.get('spec'):
            r = self.locate(rid)
        if not r.get('spec'):
            raise ValueError('情景未就绪：' + '；'.join((r.get('locate') or {}).get('blocking') or ['缺少锚点']))
        if spec_patch:
            r['spec'] = dict(r['spec'], **{k: v for k, v in spec_patch.items() if v is not None})
            self.save(r)
        on = bool(r.get('agents_on')) if agents is None else bool(agents)
        if on != bool(r.get('agents_on')):
            r['agents_on'] = on
            self.save(r)
        sp = r['spec']
        if on and sp.get('target') and sp['engine'] in ('supply_cut', 'cost_push') and not sp.get('uplift'):
            return self.attach_swarm(rid, on_step=on_step)
        r = self._plain(r, on_step)
        if on:
            r['result']['notes'] = (r['result'].get('notes') or []) + ['主体动作集按供给类冲击设计，本情景主体不进场（已按无主体推演）']
            r = self.save(r)
        res = r['result']
        self.p.orch.log(rid, 'run', 'simulate', f"波及 {res['summary']['impact_count']} 个环节，累计冲击 {res['summary']['exposure']}", dict(summary=res['summary']))
        return r

    def _plain(self, r: dict, on_step=None) -> dict:
        """不带主体的一次推演（用户干预 + 项目折算），对照「什么都不做」；存档后返回"""
        spec = r['spec']
        ivs = [dict(x) for x in (r.get('interventions') or [])] + self.project_interventions(r)
        out = loop.run(self.p.W, spec, interventions=ivs, on_step=on_step)
        if r['origin']['kind'] == 'project':
            # 反事实：没有本次设计的项目（用户在推演中加的干预保留）。带动模式下没项目就没有新增供给
            base = loop.run(self.p.W, dict(spec, severity=0) if spec.get('uplift') else spec, interventions=[dict(x) for x in (r.get('interventions') or [])])
        else:
            base = loop.run(self.p.W, spec, interventions=[])          # 反事实：同一情景，什么都不做
        res = self._shape(r, out, base)
        res['counterfactual']['label'] = '没有本次项目' if r['origin']['kind'] == 'project' else '不做任何干预'
        r.update(result=res, phase='simulate' if not ivs else 'intervene', swarm=None)
        return self.save(r)

    def project_interventions(self, r: dict) -> list:
        """本次设计的项目 → 带建设周期与爬坡的干预（本地供给 cover / 下游可替代 sub-out / 上游可替代 sub-in），见 hub/project.py"""
        o = r['origin']
        if o['kind'] != 'project':
            return []
        PJ = self.p.project_designer
        out = []
        for d in o.get('designs') or []:
            out += PJ.effects(d)
        if (r.get('spec') or {}).get('uplift'):
            # 带动模式：项目本身就是冲击源（新增供给），不再在本环节抵缺口
            out = [x for x in out if x['kind'] != 'cover']
        return out

    def _shape(self, r: dict, out: dict, base: dict) -> dict:
        """把内核输出落成产品需要的形状：摘要、传导序列、链位势、省内暴露、反事实对比、建议"""
        W, spec = self.p.W, dict(out['spec'])
        mag = float(spec.get('severity') or 0)
        exposure = self._exposure(W, out, spec, mag) if spec.get('target') else []
        neg = int(spec.get('polarity') or -1) < 0
        chains = loop.chains_under_impact(W, ({h['id']: h['peak'] for h in out['hits']} | ({spec['target']: mag} if spec.get('target') else {})), int(spec.get('polarity') or -1))
        # 链位势叠加项目：用同一批项目、同一个冲击窗口，交给策划引擎算 2030 达标
        plans = []
        project = None
        if r['origin']['kind'] == 'project':
            no = int(r['origin']['chain_no'])
            shock = None if spec.get('uplift') else ({x['node']: x['downgrade'] for x in chains['roadmap_nodes'] if x['chain_no'] == no and x['downgrade'] > 0} or None)
            project = self.p.project_designer.chain_effect(no, r['origin'].get('designs') or [], shock)
            project['designs'] = r['origin'].get('designs') or []
            project['shocked'] = bool(shock)
            if spec.get('uplift'):
                chains = dict(roadmap_nodes=[x for x in chains['roadmap_nodes']], roadmap_chains=[])
        for c in chains['roadmap_chains']:
            if c['rating_drop'] <= 0:
                continue
            shock = {x['node']: x['downgrade'] for x in chains['roadmap_nodes'] if x['chain_no'] == c['chain_no'] and x['downgrade'] > 0}
            for label, ids in (('原清单', None), ('不行动', [])):
                ev = self._plan_eval(c['chain_no'], ids, shock)
                plans.append(dict(chain_no=c['chain_no'], chain=c['chain'], variant=label, plan_id=None, p_target=ev['p_target'], reached=ev['reached'],
                                  years=[dict(year=y['year'], rating=y['rating']) for y in ev['years']]))
        # 反事实：同一情景不做干预
        bh = {h['id']: h for h in base['hits']}
        cf = dict(max_peak=round(max([h['peak'] for h in base['hits']] or [0]), 4),
                  impact_count=len(base['hits']),
                  by_node=[dict(id=h['id'], name=h.get('label') or h['id'], peak=round(h['peak'], 4),
                                with_iv=round((next((x for x in out['hits'] if x['id'] == h['id']), {}) or {}).get('peak', 0), 4)) for h in base['hits'][:12]])
        cur_max = max([h['peak'] for h in out['hits']] or [0])
        cf['delta_peak'] = round(cur_max - cf['max_peak'], 4)
        cf['exposure'], cf['exposure_now'] = base['exposure'], out['exposure']
        # 主指标：累计冲击（强度 × 期数）。峰值只看最坏一期，持续冲击下干预往往压的是「持续多久」
        cf['cut'] = round(1 - out['exposure'] / base['exposure'], 4) if base['exposure'] else 0
        cf['peak_cut'] = round(1 - cur_max / cf['max_peak'], 4) if cf['max_peak'] else 0
        for x in cf['by_node']:
            x['area'] = (bh.get(x['id']) or {}).get('area', 0)
            x['area_now'] = (next((h for h in out['hits'] if h['id'] == x['id']), {}) or {}).get('area', 0)
        # 建议：只从推演事实生成；无冲击源时跳过应急类建议
        strategies = self._strategies(spec, out) if spec.get('target') and neg and spec['engine'] != 'cost_push' else []
        options, advice = ([], []) if not spec.get('target') or not neg else AD.advise(
            dict(spec, duration=int(spec.get('duration') or 6)),
            dict(max_peak=cur_max, strategies=strategies, roadmap_chains=chains['roadmap_chains'],
                 resilience=dict(key_nodes=[dict(label=k['name'], peak=k['peak'], fanout=k['fanout']) for k in self._keys(out)])), exposure)
        # 关键环节：峰值 × 下游扇出
        keys = self._keys(out)
        timeline = [dict(t=x['t'], peak=x['peak'], affected=x['affected'], source=x['source'], injected=x['injected'],
                         relief_edges=x['relief_edges'], decisions=x['decisions']) for x in out['timeline']]
        summary = dict(impact_count=len(out['hits']), max_peak=round(cur_max, 4), periods=spec['periods'], exposure=out['exposure'],
                       first_arrival=min([h['firstAt'] for h in out['hits']] or [0]),
                       chains_down=[c['chain'] for c in chains['roadmap_chains'] if c['rating_drop'] > 0],
                       nodes=out['view']['nodes'], edges=out['view']['edges'], grown=len(out['grown']),
                       interventions=len(out['interventions']), kept=len(out['seeds']))
        return dict(summary=summary, timeline=timeline, hits=[dict(id=h['id'], name=h['label'], peak=round(h['peak'], 4), first=h['firstAt'], peak_at=h['peakAt'],
                                                                  duration=h['duration'], level=h['level'], area=h['area'], series=[round(x, 4) for x in h['series']],
                                                                  why=h.get('why')) for h in out['hits']],
                    impacts=out['impacts'], source_series=out['source_series'], nodes=out['nodes'],
                    edges=[dict(e, dependency=round(e['dependency'], 3), substitutability=round(e['substitutability'], 3)) for e in out['edges']],
                    relief=out['relief'], interventions=out['interventions'], seeds=out['seeds'], grown=out['grown'],
                    chains=chains['roadmap_chains'], roadmap_nodes=chains['roadmap_nodes'], exposure=exposure,
                    plans=plans, counterfactual=cf, key_nodes=keys, options=options, advice=advice, params=out['params'],
                    rho=out['rho'], view=out['view'], limitations=self._limits(r, spec), project=project,
                    rules=R2.rule_card(spec['preset']) if spec.get('rules') == 'v2' and spec.get('preset') else [],
                    preset=spec.get('preset'), inferred_edges=out.get('inferred_edges', 0), held=len(out.get('held') or {}),
                    reach=(r.get('locate') or {}).get('reach'), notes=[])

    @staticmethod
    def _keys(out: dict) -> list:
        """关键环节：峰值 × (1 + 0.15 × 下游扇出)，与影响推演韧性评估同一口径"""
        fan = {}
        for e in out['edges']:
            fan[e['source']] = fan.get(e['source'], 0) + 1
        ks = [dict(id=h['id'], name=h.get('label') or h['id'], peak=round(h['peak'], 4), fanout=fan.get(h['id'], 0),
                   score=round(h['peak'] * (1 + 0.15 * fan.get(h['id'], 0)), 4)) for h in out['hits'][:5]]
        return sorted(ks, key=lambda x: -x['score'])

    def _strategies(self, spec: dict, out: dict) -> list:
        """三类应对措施的 IOPE 判断（前提 · 见效窗口能否赶上本次冲击），复用一次性引擎同一函数"""
        from wlp.hub.sim import engine as E
        from wlp.hub.sim import net_of
        from wlp.hub.sim.network import derive_view
        v = derive_view(net_of(self.p.W), spec['target'], spec['engine'])
        s = dict(type=spec['engine'], target=spec['target'], severity=float(spec.get('severity') or 0), duration=int(spec.get('duration') or 6))
        base = E.conduct(v['net'], s)
        return E.evaluate_strategies(v['net'], s, base)['strategies']

    def _exposure(self, W, out: dict, spec: dict, mag: float) -> list:
        """内核 hits → 旧接口（advise.local_exposure）需要的形状，复用「省内谁受影响」的既有口径"""
        hits = [dict(concept=h['id'], peak=h['peak'], first_period=h['firstAt']) for h in out['hits']]
        return AD.local_exposure(W, hits, spec.get('target'), mag, spec.get('subject'))

    def _plan_eval(self, no: int, project_ids: list | None, shock: dict) -> dict:
        """链位势：链 + 选定项目 + 冲击降档（同一策划引擎口径），返回 2030 达标与逐年轨迹"""
        ch = self.p.chain_doc(no)
        pool = {x['id']: x for x in self.p.projects_of(no)}
        ps = [pool[i] for i in (project_ids if project_ids is not None else pool) if i in pool]
        return PL.evaluate(ch, ps, shock) if ps or shock else PL.evaluate(ch, ps)

    def _resilience(self, out: dict) -> dict:
        hits = out['hits']
        blocked = [e for e in out['edges'] if e['substitutability'] < 0.2]
        peak = max([h['peak'] for h in hits] or [0])
        score = max(0.0, min(100.0, 100 - len(blocked) * 12 - round(peak * 40) - min(15, len(hits) * 1.5)))
        return dict(score=round(score, 1), grade='A' if score >= 70 else 'B' if score >= 50 else 'C' if score >= 30 else 'D', blocked=len(blocked), key_nodes=[])

    def _limits(self, r: dict, spec: dict) -> list:
        L = ['依赖度 / 可替代度 / 时滞由供应类型默认，未校准（H）',
             '传导强度是 0—1 相对量，不折算产值',
             '链内节点降档阈值 κ↓ 为推演侧设定',
             '企业产品挂接待复核，省内暴露只作摸排线索',
             '结论存本体中枢假设区，只引用事实区，不修改世界']
        if spec.get('rules') == 'v2':
            L.append('传导规则 v2（库存缓冲、替代爬坡、通道权重、余波、牛鞭放大、冲击形态）系数为推演侧设定，未校准')
        if r['origin']['kind'] == 'project':
            L.append('项目对链位势的作用沿用策划引擎的逐年增益与成功率；项目对网链的作用（建设周期、爬坡、本地供给份额、可替代度增量）为本模块折算，未校准')
            if any(d.get('source') == 'llm' for d in r['origin'].get('designs') or []):
                L.append('部分项目草案由大模型生成（名称、节点、类型、目标），数值按默认口径给出；牵头单位只取路线图列出的省内企业')
        if spec.get('periods') and spec['periods'] < 12:
            L.append(f"推演仅 {spec['periods']} 期，长期措施（补链招商 24 期）来不及体现")
        return L

    # ------------------------------------------------------------ 4 干预
    def intervene(self, rid: str, it: dict) -> dict:
        """追加一次干预。it = {at, kind:'shock'|'sub', node(产品环节)|chain_no+node_idx, value, why}
        kind='shock'：在该环节加一份冲击（突发事件）；kind='sub'：提升进入该环节的依赖边的可替代度（补链 / 切换供应商）"""
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        kind = it.get('kind') or 'shock'
        if kind not in ('shock', 'sub'):
            raise ValueError('干预只有两种：shock（加冲击）或 sub（提升可替代度）')
        at = max(0, int(it.get('at') or 0))
        node = it.get('node')
        if not node and it.get('chain_no') is not None and it.get('node_idx') is not None:
            cs = self._concepts_of_chain_node(int(it['chain_no']), int(it['node_idx']))
            if not cs:
                raise ValueError('该链内节点没有对照到产品环节，无法落到推演图上')
            node = cs[0]
        if kind == 'shock':
            if node not in self.p.W.concepts:
                raise ValueError(f'产品环节不在依赖图上：{node}')
            if it.get('event_id'):        # 用一条态势事件做干预：强度取它的情景参数
                sc = self.p.plan(it['event_id'])
                if not sc['readiness']['ready']:
                    raise ValueError('该事件的情景未就绪：' + '；'.join(sc['readiness']['blocking']))
                node = sc['anchor']['concept'] or node
                it = dict(it, value=float(sc['params']['magnitude']['value']), why=it.get('why') or sc['event']['title'])
        rec = dict(id='IV' + uuid.uuid4().hex[:6], at=at, kind=kind, node=node,
                   node_name=(self.p.W.concepts.get(node) or {}).get('name', node),
                   value=float(it.get('value') or (0.5 if kind == 'shock' else 0.3)),
                   why=it.get('why') or ('突发事件' if kind == 'shock' else '提升可替代度'), source=it.get('source') or 'user', event_ref=it.get('event_id'),
                   duration=max(1, int(it.get('duration') or 1)) if kind == 'shock' else None, created_at=now())
        r['interventions'] = (r.get('interventions') or []) + [rec]
        r['phase'] = 'intervene'
        r = self.save(r)
        self.p.orch.log(rid, 'run', 'intervene', f"第 {at} 期{'加冲击' if kind == 'shock' else '提升可替代度'}：{rec['node_name']} {rec['value']}", rec)
        return r

    def remove_intervention(self, rid: str, iv_id: str) -> dict:
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        r['interventions'] = [x for x in (r.get('interventions') or []) if x['id'] != iv_id]
        r = self.save(r)
        self.p.orch.log(rid, 'run', 'intervene', f'删除干预 {iv_id}')
        return r

    # ------------------------------------------------------------ 5 报告
    def report(self, rid: str) -> dict:
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        if not r.get('result'):
            r = self.simulate(rid)
        R, loc, res = r['result'], r['locate'] or {}, r['result']
        S = res['summary']
        sec = []

        def add(title, body, facts=None, kind='text'):
            sec.append(dict(title=title, body=body, facts=facts or [], kind=kind))

        add('结论先行', self._verdict(r), res['advice'][0]['basis'] if res['advice'] else [])
        add('起点与情景', [
            f"起点：{ORIGINS[r['origin']['kind']]}——{r['title']}",
            f"情景：{loc.get('engine_label') or '—'}，锚点「{loc.get('anchor_name') or '—'}」"
            + (f"，平台节点 {loc.get('platform_node')}（{loc.get('platform_node_name')}）" if loc.get('platform_node') else ''),
            f"参数：强度 {loc.get('magnitude') if loc.get('magnitude') is not None else '—'}，持续 {loc.get('duration') if loc.get('duration') is not None else '—'} 期（一期≈一月），推演 {S['periods']} 期",
            f"图：{S['nodes']} 个环节、{S['edges']} 条依赖" + (f"，推演中按需扩展 {S['grown']} 个环节" if S['grown'] else ''),
        ])
        if res.get('rules'):
            add(f"传导规则（{R2.PRESETS[res['preset']]['label']}）", res['rules'] + ([f"本次图上有 {res['inferred_edges']} 条推断供应关系（平台尚未确认，大模型按板块内位置判断，虚线显示）"] if res.get('inferred_edges') else []))
        pj = res.get('project')
        if pj:
            add('项目设计', [f"{d['name']}：{d['chain'].replace('产业链', '')}·{d['node_name']}（现状 {d['node_rating'] or '—'}）→ 推演环节「{d['concept_name'] or '未对应'}」；"
                           f"{d['nature']}·{d['cat']}·{d['gen']}，牵头 {d['lead']}，{d['city']}，产能份额 {d['share']}，第 {d['start']} 期开工、{d['build']} 期建成、{d['ramp']} 期达产"
                           + (f"；目标 " + '；'.join(f"{k} {v}" for k, v in (d.get('goals') or {}).items()) if d.get('goals') else '') for d in pj['designs']])
            add('链位势（策划引擎同口径）', [f"{pj['chain']}：现状 {pj['rating']}，2030 目标 {pj['target']}" + ('（已叠加本次冲击造成的节点降档）' if pj['shocked'] else '')]
                + [f"{v['variant']}（{v['projects']} 个项目）：2030 达标概率 {round(v['p_target'] * 100)}%，" + ' → '.join(f"{y['year']} {y['rating']}" for y in v['years']) for v in pj['variants']]
                + [f"本次设计使 2030 达标概率 {'提高' if pj['lift'] >= 0 else '降低'} {abs(round(pj['lift'] * 100))} 个百分点"])
        top = res['hits'][:8]
        add('冲击怎么传' if int((r.get('spec') or {}).get('polarity') or -1) < 0 else '影响怎么传', [f"波及 {S['impact_count']} 个环节，最大强度 {S['max_peak']}，最快第 {S['first_arrival']} 期到达。"] +
            [f"第 {h['first']} 期到「{h['name']}」，峰值 {h['peak']}（第 {h['peak_at']} 期，{h['level']}），持续约 {h['duration']} 期"
             + (f"——经「{h['why']['via_name']}」{h['why']['channel']}通道" + (f"，库存挡了 {h['why']['held']} 期" if h['why'].get('held') else '') + ('，推断关系' if h['why'].get('inferred') else '') if h.get('why') else '')
             for h in top],
            kind='timeline')
        if res['key_nodes']:
            add('关键环节', [f"{k['name']}：峰值 {k['peak']}，向下游扇出 {k['fanout']} 个环节，枢纽得分 {k['score']}" for k in res['key_nodes']])
        if res['chains']:
            add('链位势影响', [f"{c['chain']}：{c['rating_now']} → {c['rating_after']}"
                              + (f"（降 {c['rating_drop']} 档，{c['downgraded_nodes']} 个链内节点受影响）" if c['rating_drop'] else '（未降档）')
                              for c in res['chains']])
        if res['exposure']:
            zj = [e for e in res['exposure'] if e['firms_zj']]
            add('省内谁受影响', [f"{e['platform_l4_name'] or e['concept_name']}：省内挂接 {e['firms_zj']} 家"
                                + ('（冲击源）' if e['is_source'] else f"，第 {e['first_period']} 期到达，强度 {e['impact']:.3f}") for e in zj[:8]])
        ivs = res['interventions']
        cf = res['counterfactual']
        add(f"干预台账（对照「{cf.get('label') or '什么都不做'}」）", ([
            f"共 {len(ivs)} 次干预落到图上" + (f"，其中项目折算 {sum(1 for x in ivs if x.get('source') == 'project')} 次" if any(x.get('source') == 'project' for x in ivs) else ''),
            f"累计冲击（强度 × 期数）：不干预 {cf['exposure']} → 干预后 {cf['exposure_now']}（{'降低' if cf['cut'] >= 0 else '升高'} {abs(cf['cut']) * 100:.1f}%）",
            f"最坏一期：不干预 {cf['max_peak']} → 干预后 {S['max_peak']}",
        ] + [f"第 {x['at']} 期 {x['node_name']}：{'加一份冲击 ' if x.get('kind') == 'shock' else '提升可替代度 '}{x.get('value')}（{x.get('why')}）"
             + (f"，作用到 {x['applied']} 条依赖边" if x.get('applied') else f"，未生效：{x.get('note') or '—'}") for x in ivs[:10]]),
            [f"反事实：同情景不做干预的最大强度 {cf['max_peak']}"], kind='table')
        sw = res.get('swarm')
        if sw:
            add('主体如何应对（多主体推演）', [
                f"{sw['agents']} 个主体进场（" + '、'.join(f"{k} {v}" for k, v in sw['roles'].items()) + f"），共 {len(sw['actions'])} 个动作，其中 {sw['effective']} 个会改变网链",
                f"累计冲击：主体不行动 {sw['exposure_base']} → 主体行动后 {sw['exposure_run']}（降低 {sw['cut'] * 100:.1f}%）",
                (f"{sw['late']} 个动作生效时冲击已结束，对本次无效" if sw['late'] else '所有改变网链的动作都在冲击结束前生效'),
            ] + [f"第 {x['t']} 期 {x['name']}：{x['label']}——{x['effect']}" for x in sw['actions'] if x['action'] not in ('report_gov', 'draw_inventory')][:8],
                kind='table')
        if res['advice']:
            add('建议', [a['text'] for a in res['advice']], kind='advice')
        if res['plans']:
            add('方案对比（叠加本次冲击）', [f"{p['chain']} · {p['variant']}：2030 达标概率 {round(p['p_target'] * 100)}%"
                                           + (f"，2030 评级 {p['years'][-1]['rating']}" if p['years'] else '') for p in res['plans']])
        add('口径与局限', res['limitations'])
        rep = dict(id='RPT-' + r['id'][4:], run_id=r['id'], created_at=now(), title=r['title'], sections=sec,
                   facts=self.facts(r), knowledge_status='H')
        rep['digest'] = digest(rep)
        r.update(report=rep, phase='report')
        self.save(r)
        for x in sec:
            self.p.orch.log(rid, 'run', 'report', f"撰写章节：{x['title']}（{len(x['body'])} 条）")
        self.p.orch.log(rid, 'run', 'report', '报告生成', dict(sections=len(sec)))
        return rep

    def _verdict(self, r: dict) -> list:
        S, res, loc = r['result']['summary'], r['result'], r['locate'] or {}
        out = [f"「{loc.get('anchor_name') or '—'}」{loc.get('engine_label') or ''}（强度 {loc.get('magnitude')}，持续 {loc.get('duration')} 期）"
               f"沿网链波及 {S['impact_count']} 个环节，最大强度 {S['max_peak']}，最早第 {S['first_arrival']} 期到达。"]
        if S['chains_down']:
            out.append(f"路线图上 {len(S['chains_down'])} 条链降档：{'、'.join(S['chains_down'][:4])}。")
        cf = res['counterfactual']
        if res['interventions']:
            out.append(f"{len(res['interventions'])} 次干预使累计冲击 {cf['exposure']} → {cf['exposure_now']}（{'降低' if cf['cut'] >= 0 else '升高'} {abs(cf['cut']) * 100:.1f}%），最坏一期 {cf['max_peak']} → {S['max_peak']}。")
        if res['advice']:
            out.append(res['advice'][0]['text'])
        return out

    def facts(self, r: dict) -> list:
        """编号事实：报告与解读只引用这里（沿用中枢既有的 F 编号口径）"""
        res, loc = r['result'], r['locate'] or {}
        F = []
        add = lambda text, ref=None: F.append(dict(id=f'F{len(F) + 1}', text=text, ref=ref))
        add(f"情景 {loc.get('engine_label')}，锚点 {loc.get('anchor_name')}，强度 {loc.get('magnitude')}，持续 {loc.get('duration')} 期，推演 {res['summary']['periods']} 期", 'config')
        add(f"波及 {res['summary']['impact_count']} 个环节，最大强度 {res['summary']['max_peak']}，最早第 {res['summary']['first_arrival']} 期到达", 'summary')
        for h in res['hits'][:8]:
            add(f"{h['name']}：第 {h['first']} 期到达，峰值 {h['peak']}（第 {h['peak_at']} 期，{h['level']}）", 'hit:' + h['id'])
        for c in res['chains']:
            add(f"{c['chain']}：{c['rating_now']} → {c['rating_after']}（降 {c['rating_drop']} 档）", 'chain:' + str(c['chain_no']))
        cf = res['counterfactual']
        add(f"干预 {len(res['interventions'])} 次；累计冲击 不干预 {cf['exposure']}、干预后 {cf['exposure_now']}；最坏一期 {cf['max_peak']} → {res['summary']['max_peak']}", 'counterfactual')
        for x in res['interventions'][:8]:
            add(f"第 {x['at']} 期 {x['kind']} {x['node_name']} {x['value']}：{x.get('why')}", 'iv:' + x.get('id', ''))
        for k in res['key_nodes'][:5]:
            add(f"关键环节 {k['name']}：峰值 {k['peak']}，扇出 {k['fanout']}", 'key:' + k['id'])
        return F

    # ------------------------------------------------------------ 主体：在推演中逐期决策，决策即干预
    def attach_swarm(self, rid: str, policy: str = 'rule', on_step=None) -> dict:
        """让主体进场：省内企业与政府逐期观察所在环节承受的冲击，从封闭动作集里选动作；
        动作带时滞变成干预（sub），交给同一个内核重推。与 MiroFish「逐轮激活 Agent」同构，世界是网链。
        主体来自企业产品表真实挂接（wlp/agents/swarm/env.py），动作效果与时滞参数与影响推演 IOPE 同口径。"""
        from wlp.agents.swarm import env as EN
        from wlp.agents.swarm import rules as SR
        from wlp.agents.swarm.runner import rule_policy
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        if not r.get('spec'):
            raise ValueError('情景未就绪')
        spec = r['spec']
        if not spec.get('target'):
            raise ValueError('没有冲击源，主体没有可应对的对象')
        if not r.get('result') or r['result'].get('swarm'):
            r = self._plain(r)                 # 主体选取依据「主体不行动」时的冲击分布
        if spec['engine'] != 'supply_cut':
            raise ValueError('主体动作集按供给中断 / 产能收缩设计，本情景暂不支持主体进场')
        res0 = r['result']
        outcome = dict(id=r['id'], digest=r.get('digest'),
                       request=dict(concept=spec['target'], engine=spec['engine'], magnitude=float(spec.get('severity') or 0),
                                    duration=int(spec.get('duration') or 0), polarity=int(spec.get('polarity') or -1), subject=spec.get('subject') or r['origin'].get('subject')),
                       result=dict(hits=[dict(concept=h['id'], peak=h['peak'], first_period=h['first']) for h in res0['hits']], local_exposure=res0['exposure']))
        env = EN.build(self.p.W, outcome, spec.get('subject') or r['origin'].get('subject'))
        agents = env['agents']
        mem = {a['id']: {} for a in agents}
        dur = int(spec.get('duration') or 0)
        log, state, covers = [], dict(reports=0), []          # covers: [(生效期, 补上的强度)] —— 替代方扩产补冲击源缺口
        LAG = {'switch_supplier': None, 'coordinate_supply': SR.P('gov.coordinate.lag'), 'issue_policy': SR.P('gov.policy.lag'),
               'launch_recruit': SR.P('gov.recruit.lag'), 'expand_capacity': SR.P('expand.ramp')}
        VAL = {'switch_supplier': lambda a: SR.P('switch.sub_bonus') * max(a.get('capacity_share') or 0, 0.05),
               'coordinate_supply': lambda a: SR.P('gov.coordinate.sub_bonus'), 'issue_policy': lambda a: SR.P('gov.policy.sub_bonus'),
               'launch_recruit': lambda a: 0.35}

        def decide(t, obs):
            out = []
            for a in agents:
                x = (obs['impact'].get(a['concept']) or 0.0) if a.get('concept') else 0.0
                if a['role'] == 'downstream' and x <= 0 and t < a['first_exposed']:
                    continue
                o = dict(t=t, exposure=round(x, 4), source_severity=obs['source_severity'], remaining=max(0, dur - t), reports=state['reports'])
                act, why = rule_policy(a, o, mem[a['id']])
                if act == 'wait':
                    continue
                mem[a['id']].setdefault('done', set()).add(act)
                lag = a.get('switch_lag') or 1 if act == 'switch_supplier' else LAG.get(act, 0)
                rec = dict(t=t, agent=a['id'], name=a['name'], role=a['role'], action=act, label=SR.ACTIONS[a['kind']][act], why=why,
                           effective_at=t + (lag or 0), late=(t + (lag or 0)) >= dur and act in VAL)
                if act == 'report_gov':
                    state['reports'] += 1
                if act in VAL:
                    # 政府动作作用于全部受影响环节（node=None）；企业切换供应商只作用于本环节的入边
                    out.append(dict(at=t + lag, kind='sub', node=a['concept'] if a['kind'] == 'enterprise' else None,
                                    value=round(VAL[act](a), 4), source='swarm', ref=a['id'],
                                    why=f"{a['name']}·{rec['label']}（第 {t} 期决定，第 {t + lag} 期生效）"))
                    rec['effect'] = f"第 {t + lag} 期起{'本环节入边' if a['kind'] == 'enterprise' else '受影响依赖'}可替代度 +{round(VAL[act](a), 3)}"
                elif act == 'draw_inventory':
                    rec['effect'] = f"动用约 {a['inventory_months']} 个月库存，只缓冲本企业，不改变环节冲击"
                elif act == 'expand_capacity':
                    c = min(SR.P('expand.cover_cap'), (a.get('capacity_share') or 0) * SR.P('expand.cover_ratio') * (1.2 if a.get('capable') else 1))
                    covers.append((t + LAG['expand_capacity'], c))
                    rec['effect'] = f"第 {t + LAG['expand_capacity']} 期起补上冲击源缺口 {c:.3f}"
                    rec['late'] = t + LAG['expand_capacity'] >= dur
                else:
                    rec['effect'] = '主管部门收到上报'
                log.append(rec)
            return out

        ivs = [dict(x) for x in (r.get('interventions') or [])] + self.project_interventions(r)
        cover = lambda t: sum(c for at, c in covers if at <= t)
        out = loop.run(self.p.W, dict(spec, cover=cover), interventions=ivs, decide=decide, on_step=on_step)
        out['spec'].pop('cover', None)
        base = loop.run(self.p.W, spec, interventions=ivs)          # 对照：同样的人工干预与项目，但主体不行动
        none = loop.run(self.p.W, spec, interventions=[])           # 再一层对照：什么都不做
        res = self._shape(r, out, base)
        res['counterfactual']['label'] = '主体不行动'
        res['counterfactual']['exposure_none'] = none['exposure']
        if r['origin']['kind'] == 'project':
            # 项目值不值：同样有主体应对，但没有本次项目（只保留用户干预）——主体决策依赖冲击轨迹，故重新跑一遍主体
            res['counterfactual']['exposure_noproj'] = self._swarm_exposure(r, [dict(x) for x in (r.get('interventions') or [])])
        from collections import Counter
        res['swarm'] = dict(policy=policy, agents=len(agents), roles=dict(Counter(a['role'] for a in agents)), actions=log,
                            by_action=dict(Counter(x['label'] for x in log)), late=sum(1 for x in log if x['late']),
                            effective=sum(1 for x in log if x['action'] in VAL or x['action'] == 'expand_capacity'), covers=[dict(at=a, value=round(c, 4)) for a, c in covers],
                            exposure_base=base['exposure'], exposure_run=out['exposure'],
                            cut=res['counterfactual']['cut'],
                            agent_list=[dict(id=a['id'], name=a['name'], role=a['role'], role_label=a['role_label'], concept=a.get('concept'),
                                             node_name=a.get('node_name'), city=a.get('city'), share=a.get('capacity_share')) for a in agents])
        r.update(result=res, phase='intervene', agents_on=True, swarm=dict(policy=policy, agents=len(agents), actions=len(log)))
        r = self.save(r)
        self.p.orch.log(rid, 'run', 'swarm', f"主体 {len(agents)} 个，{len(log)} 个动作，累计冲击降低 {res['counterfactual']['cut'] * 100:.1f}%", res['swarm']['by_action'])
        return r

    def _swarm_exposure(self, r: dict, ivs: list) -> float:
        """给定干预、主体照常应对时的累计冲击（不存档，只算数）"""
        tmp = dict(r, interventions=ivs, origin=dict(r['origin'], kind='hypothesis'), id=r['id'])
        saved = self.get(r['id'])
        try:
            self.save(tmp)
            x = self.attach_swarm(r['id'])
            return x['result']['swarm']['exposure_run']
        finally:
            self.save(saved)

    # ------------------------------------------------------------ 播放：把推演过程逐期推给界面（参考 MiroFish 的任务 + 增量日志）
    def configure(self, rid: str, cfg: dict) -> dict:
        """推演设定：主体是否进场、推演期数、强度、持续期（只保存，不推演）"""
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        if 'agents' in cfg and cfg['agents'] is not None:
            r['agents_on'] = bool(cfg['agents'])
        if r.get('spec'):
            for k in ('periods', 'severity', 'duration'):
                if cfg.get(k) not in (None, ''):
                    r['spec'][k] = int(cfg[k]) if k != 'severity' else float(cfg[k])
        return self.save(r)

    def play(self, rid: str, fast: bool = False) -> dict:
        """开始（或重新）推演：先算完并存档（秒级），再按期把过程写进日志，界面轮询日志逐期播放。
        返回 {task_id, seq0}：前端从 seq0 之后增量拉日志。fast=True 不放慢（测试与「跳过动画」）"""
        import time
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        if not r.get('spec'):
            r = self.locate(rid)
        if not r.get('spec'):
            raise ValueError('情景未就绪：' + '；'.join((r.get('locate') or {}).get('blocking') or ['缺少锚点']))
        O = self.p.orch
        seq0 = (self.p.con.execute('SELECT MAX(seq) m FROM ag_log WHERE ref=?', (rid,)).fetchone()['m'] or 0)
        frames = []
        r = self.simulate(rid, on_step=lambda t, f: frames.append(f))
        r['status'] = 'playing'
        r = self.save(r)
        res, loc, spec = r['result'], r['locate'] or {}, r['spec']
        acts = {}
        for a in ((res.get('swarm') or {}).get('actions') or []):
            acts.setdefault(a['t'], []).append(dict(name=a['name'], role=a['role'], label=a['label'].split('，')[0].split('：')[0], effect=a['effect'], late=a.get('late'),
                                                    concept=next((g['concept'] for g in res['swarm']['agent_list'] if g['name'] == a['name']), None)))
        names = {n['id']: n['name'] for n in res['nodes']}
        tid = O.task_new('run', rid, 'play')
        gap = 0 if fast else 0.32

        def say(stage, msg, details=None, pause=0.12):
            O.log(rid, 'run', stage, msg, details)
            if not fast and pause:
                time.sleep(pause)

        def job():
            T = spec['periods']
            O.progress(tid, 2, '准备推演')
            o = r['origin']
            if o['kind'] == 'event' and r.get('scenario'):
                m = r['scenario']['mapping']
                say('locate', f"事件 → 情景：{m.get('subtype_label') or m.get('subtype')}" + (f"（原文动作词「{m['cue']}」）" if m.get('cue') else ''))
            say('locate', f"锚点：{loc.get('anchor_name')} → 平台节点 {loc.get('platform_node') or '—'}")
            if spec.get('target'):
                say('locate', f"情景：{loc.get('engine_label')}，强度 {spec.get('severity')}，持续 {spec.get('duration')} 期" + ('（停产期内持续施加）' if spec.get('sustain') else ''))
            say('build', f"取冲击源可达子图：{res['view']['nodes']} 个环节、{res['view']['edges']} 条依赖")
            if res.get('swarm'):
                sw = res['swarm']
                say('build', f"主体进场：{sw['agents']} 个（" + '、'.join(f"{ {'subject': '事件主体', 'alt_supplier': '替代供给方', 'downstream': '下游使用方', 'government': '政府'}.get(k, k)} {v}" for k, v in sw['roles'].items()) + '）')
            ivs = r.get('interventions') or []
            proj = [x for x in res['interventions'] if x.get('source') == 'project']
            if ivs or proj:
                say('build', f"已排入干预：用户 {len(ivs)} 次" + (f"，项目折算 {len(proj)} 次" if proj else ''))
            say('run', f"开始逐期推演，共 {T + 1} 期（一期≈一月）", dict(periods=T))
            for f in frames:
                t = f['t']
                f['arrived_names'] = [names.get(x, x) for x in f['arrived']]
                f['actions'] = acts.get(t, [])
                bits = [f"冲击源 {f['sustain'] or (spec.get('severity') if t == 0 else 0):.2f}", f"受影响 {f['affected']} 个环节", f"下游最大 {f['peak']:.3f}"]
                if f['arrived']:
                    bits.append('冲击到达：' + '、'.join(f['arrived_names'][:4]) + (f" 等 {len(f['arrived'])} 个" if len(f['arrived']) > 4 else ''))
                if f['injected']:
                    bits.append('注入：' + '、'.join(names.get(x['node'], x['node']) for x in f['injected']))
                if f['actions']:
                    bits.append(f"主体动作 {len(f['actions'])} 个")
                O.log(rid, 'run', 'frame', f"T{t:02d} · " + ' · '.join(bits), f)
                O.progress(tid, 5 + int(90 * (t + 1) / (T + 1)), f'第 {t}/{T} 期')
                if gap:
                    time.sleep(gap)
            S, cf = res['summary'], res['counterfactual']
            msg = f"推演完成：波及 {S['impact_count']} 个环节，累计冲击 {S['exposure']}"
            if res['interventions'] or res.get('swarm'):
                msg += f"（{cf['label']} {cf['exposure']}，{'降低' if cf['cut'] >= 0 else '升高'} {abs(cf['cut']) * 100:.1f}%）"
            if S['chains_down']:
                msg += f"；{len(S['chains_down'])} 条链降档"
            r2 = self.get(rid)
            r2['status'] = 'done'
            self.save(r2)
            O.log(rid, 'run', 'done', msg, dict(summary=S))
            O.progress(tid, 100, msg, 'completed')
        O.spawn(tid, job, sync=fast)
        return dict(task_id=tid, seq0=seq0)

    # ------------------------------------------------------------ 删除
    def delete(self, rid: str) -> dict:
        r = self.get(rid)
        if not r:
            raise KeyError(rid)
        self.p.con.execute("DELETE FROM sim_run WHERE id=? AND kind='run'", (rid,))
        self.p.con.commit()
        return dict(id=rid, deleted=True)
