"""project.py —— 项目策划：在一条链的某个节点上设计一个项目，推演它怎么改变网链

项目是什么
----------
类似「宁波市重点前沿科技项目」：落在一条产业链的某个链内节点上，有牵头单位、投资、建设周期、阶段目标。
不局限于政府项目——企业新建产线、并购招引、联合攻关都是项目。

项目怎么进入推演（第一性原理：项目 = 在某个时点、某个环节，改变网链的供给结构）
---------------------------------------------------------------------------------
  建成前（start + build 期之前）什么都不变；建成后分 ramp 期逐步到位，按项目类型产生三种作用之一或组合：
    ① 本地供给（cover）     该环节新增本地产能，抵掉该环节自身缺口的一部分（= 产能份额）          制造类
    ② 下游可替代（sub/out）  下游对该环节的依赖更可替代（有了本地第二来源）                        制造 / 应用服务类
    ③ 上游可替代（sub/in）   攻关国产替代，该环节对上游卡点的依赖更可替代                            研发类
  同时沿网链产生「带动」：新增供给按产能扩张规则向下游扩散（谁受益、第几期受益）。
  链位势：项目以策划引擎同一口径（nature / cat / gen → 逐年增益与成功率）计入，与链上已有项目一起算 2030 达标。
  压力测试（可选）：在推演中叠加一次冲击，对照「有项目 / 没项目」的累计冲击——项目值不值，看它能扛住多少。

参数（建设周期、作用系数）为我方设定，未校准（H）；大模型只生成项目「草案」（名称、节点、类型、牵头单位候选、目标），
数值由默认口径给出，用户可改。
"""
from __future__ import annotations

import re
import uuid

NATURE = {   # 建设周期（期≈月）与爬坡期
    '新建': dict(build=18, ramp=6, label='新建产线 / 新设主体'),
    '续建': dict(build=8, ramp=4, label='已开工项目续建'),
    '招引': dict(build=12, ramp=6, label='招引外地企业落地'),
    '攻关': dict(build=24, ramp=6, label='技术攻关 / 国产替代'),
}
CAT = {   # 作用：cover 本地供给（× 产能份额）/ out 下游可替代 / in 上游可替代
    '制造': dict(cover=1.0, out=0.5, inn=0.0, label='制造：新增本地产能'),
    '研发': dict(cover=0.3, out=0.2, inn=0.5, label='研发：攻关替代上游卡点'),
    '应用服务': dict(cover=0.2, out=0.4, inn=0.0, label='应用服务：打开下游应用'),
}
GEN = {'当前主流': '成熟技术', '下一代': '下一代技术', '颠覆性': '颠覆性技术'}
SCALE = {'小': 0.15, '中': 0.3, '大': 0.5}     # 规模 → 产能份额（该环节本省新增供给占需求的比例）


def _bigrams(s: str) -> set:
    s = re.sub(r'[（）()、，,/\s与及和含]', '', s or '')
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


class Projects:
    def __init__(self, platform):
        self.p = platform

    # ------------------------------------------------------------ 链与节点
    def chain_view(self, no: int) -> dict:
        W = self.p.W
        c = W.chains[no]
        projs = self.p.projects_of(no)
        by_node = {}
        for x in projs:
            by_node.setdefault(x.get('node'), []).append(dict(id=x['id'], name=x['name'], nature=x['nature'], cat=x['cat'], gen=x['gen'], city=x['city']))
        nodes = []
        for i, n in enumerate(c['nodes']):
            cs = self.concepts_of(no, i)
            nodes.append(dict(idx=i, short=n['short'], name=n['name'], category=n['category'], share=n['share'], rating=n['rating'] or '—',
                              firms=n.get('firm_list') or [], firms_text=n.get('firms') or '', projects=by_node.get(i, []),
                              concepts=cs, gap=(n['rating'] in ('缺位', '薄弱'))))
        from wlp.hub import plan as PL
        base = PL.evaluate(self.p.chain_doc(no), projs)
        return dict(no=no, name=c['name'], rating=c['rating'], target=c['target'], tier=c.get('tier'), nodes=nodes, projects=len(projs),
                    p_target=base['p_target'], years=[dict(year=y['year'], rating=y['rating']) for y in base['years']])

    def concepts_of(self, no: int, idx: int, k: int = 4) -> list:
        """链内节点 → 推演图上的产品环节：先用身份对照（路线图 ↔ 平台），没有则按名称相似度给候选（标 name）"""
        W = self.p.W
        key = f'C{no:03d}-N{idx:02d}'
        exact = [cid for cid, xs in W.concept_roadmap.items() if any(x[0] == key for x in xs)]
        if exact:
            return [dict(id=c, name=W.concepts[c]['name'], via='对照', score=1.0, edges=self._deg(c)) for c in exact]
        n = W.chains[no]['nodes'][idx]
        q = _bigrams(n['short']) | _bigrams(n['name'][:30])
        from wlp.hub import sim
        net = sim.net_of(W)
        scored = []
        for cid, c in W.concepts.items():
            b = _bigrams(c['name'])
            j = len(q & b) / (len(b) or 1)
            if j > 0.25:
                deg = len(net.down.get(cid, [])) + len(net.up.get(cid, []))
                scored.append((j + (0.05 if deg else 0), cid, deg))
        scored.sort(reverse=True)
        return [dict(id=cid, name=W.concepts[cid]['name'], via='名称相近', score=round(s, 2), edges=d) for s, cid, d in scored[:k]]

    def _deg(self, cid):
        from wlp.hub import sim
        net = sim.net_of(self.p.W)
        return len(net.down.get(cid, [])) + len(net.up.get(cid, []))

    # ------------------------------------------------------------ 项目草案
    def normalize(self, no: int, d: dict) -> dict:
        """补齐默认值、校验字段；返回项目设计（存在推演对象里，不入事实区项目库）"""
        W = self.p.W
        c = W.chains[no]
        idx = int(d.get('node_idx') if d.get('node_idx') is not None else d.get('node'))
        if not 0 <= idx < len(c['nodes']):
            raise ValueError(f'链内节点序号越界：{idx}')
        nat = d.get('nature') if d.get('nature') in NATURE else '新建'
        cat = d.get('cat') if d.get('cat') in CAT else '制造'
        gen = d.get('gen') if d.get('gen') in GEN else '下一代'
        cands = self.concepts_of(no, idx)
        concept = d.get('concept') if d.get('concept') in W.concepts else (cands[0]['id'] if cands else None)
        share = d.get('share')
        if share in (None, ''):
            share = SCALE.get(d.get('scale') or '中', 0.3)
        nd = NATURE[nat]
        return dict(id=d.get('id') or 'PX' + uuid.uuid4().hex[:6], name=(d.get('name') or f"{c['nodes'][idx]['short']}{nat}项目").strip()[:60],
                    chain_no=no, chain=c['name'], node_idx=idx, node_name=c['nodes'][idx]['short'], node_rating=c['nodes'][idx]['rating'],
                    concept=concept, concept_name=(W.concepts.get(concept) or {}).get('name'), concept_via=next((x['via'] for x in cands if x['id'] == concept), '手选'),
                    nature=nat, cat=cat, gen=gen, city=d.get('city') or '宁波', lead=(d.get('lead') or '待定').strip()[:40],
                    invest=float(d.get('invest') or 0) or None, share=round(max(0.05, min(0.8, float(share))), 2),
                    start=max(0, int(d.get('start') or 0)), build=max(1, int(d.get('build') or nd['build'])), ramp=max(1, int(d.get('ramp') or nd['ramp'])),
                    goals=d.get('goals') or {}, rationale=(d.get('rationale') or '')[:300], source=d.get('source') or 'user')

    def effects(self, pj: dict) -> list:
        """项目 → 内核干预（带生效期与爬坡）"""
        if not pj.get('concept'):
            return []
        at = pj['start'] + pj['build']
        k = CAT[pj['cat']]
        why = f"{pj['name']}（{pj['nature']}·{pj['cat']}）建成"
        out = []
        if k['cover']:
            out.append(dict(at=at, kind='cover', node=pj['concept'], value=round(pj['share'] * k['cover'], 3), ramp=pj['ramp'], source='project', ref=pj['id'],
                            why=why + '：本地新增供给抵掉本环节缺口'))
        if k['out']:
            out.append(dict(at=at, kind='sub', scope='out', node=pj['concept'], value=round(pj['share'] * k['out'], 3), ramp=pj['ramp'], source='project', ref=pj['id'],
                            why=why + '：下游多了本地第二来源'))
        if k['inn']:
            out.append(dict(at=at, kind='sub', node=pj['concept'], value=round(pj['share'] * k['inn'] + 0.15, 3), ramp=pj['ramp'], source='project', ref=pj['id'],
                            why=why + '：攻关替代上游卡点'))
        return out

    def as_plan_project(self, pj: dict) -> dict:
        """项目 → 策划引擎口径（链位势逐年增益与成功率）。攻关按「新建」排期"""
        return dict(id=pj['id'], name=pj['name'], chain=pj['chain'], node=pj['node_idx'], nature=pj['nature'] if pj['nature'] != '攻关' else '新建',
                    cat=pj['cat'], gen=pj['gen'])

    def chain_effect(self, no: int, designs: list, shock: dict | None = None) -> dict:
        """链位势：已有项目 / 已有 + 设计项目，各算 2030 达标与逐年评级；shock = {节点序号: 降档数}"""
        from wlp.hub import plan as PL
        ch = self.p.chain_doc(no)
        base = self.p.projects_of(no)
        mine = [self.as_plan_project(d) for d in designs]
        out = []
        for label, ps in (('已有项目', base), ('已有 + 本次设计', base + mine), ('只看本次设计', mine)):
            ev = PL.evaluate(ch, ps, shock) if (ps or shock) else PL.evaluate(ch, ps)
            out.append(dict(variant=label, p_target=round(ev['p_target'], 3), reached=ev['reached'], projects=len(ps),
                            years=[dict(year=y['year'], rating=y['rating']) for y in ev['years']]))
        return dict(chain=ch['name'], rating=ch['rating'], target=ch['target'], variants=out,
                    lift=round(out[1]['p_target'] - out[0]['p_target'], 3))

    # ------------------------------------------------------------ 大模型生成草案
    PROMPT = """你是浙江省（重点是宁波市）产业链招商与科技项目策划专家。给定一条产业链的节点清单（序号、名称、类别、现状评级、份额权重、省内企业、已有项目数）
和链的现状评级 / 2030 目标，请为指定节点（若未指定则自选最值得做的节点）策划 {n} 个「宁波市重点前沿科技项目」式的项目草案。
要求：
1. node_idx 只能用给出的序号；优先补「缺位 / 薄弱」且份额权重大的节点，或强化能带动下游的节点
2. nature 只能是 新建 / 续建 / 招引 / 攻关；cat 只能是 制造 / 研发 / 应用服务；gen 只能是 当前主流 / 下一代 / 颠覆性；scale 只能是 小 / 中 / 大
3. lead 牵头单位：只能从该节点给出的省内企业里选，没有就写「待招引（方向：…）」，不要编造企业名
4. city 写浙江省内城市（默认宁波）；invest 写估算投资（亿元，数字）
5. goals 写 2027 / 2029 / 2030 三个阶段的可考核目标（各 30 字内）
6. rationale 说明为什么做（60 字内），只能引用给出的评级、份额、企业事实
只输出 JSON：{{"projects":[{{"name":"…","node_idx":0,"nature":"新建","cat":"制造","gen":"下一代","scale":"中","lead":"…","city":"宁波","invest":10,"goals":{{"2027":"…","2029":"…","2030":"…"}},"rationale":"…"}}]}}"""

    def ideas(self, no: int, node_idx: int | None = None, n: int = 3, hint: str = '') -> dict:
        W = self.p.W
        c = W.chains[no]
        view = self.chain_view(no)
        lines = '\n'.join(f"{x['idx']}. {x['short']}｜{x['category']}｜{x['rating']}｜份额 {x['share']}｜省内企业：{('、'.join(x['firms'][:4]) or '无')}｜已有项目 {len(x['projects'])}"
                          for x in view['nodes'])
        focus = f"指定节点：{node_idx}. {c['nodes'][node_idx]['short']}" if node_idx is not None else '未指定节点'
        user = f"产业链：{c['name']}（现状 {c['rating']}，2030 目标 {c['target']}）\n{focus}\n{('补充要求：' + hint) if hint else ''}\n节点：\n{lines}"
        if not self.p.llm.enabled('planner'):
            return dict(projects=self._fallback(no, node_idx, n), source='rule', note='未配置大模型，按缺口规则给出示例')
        r = self.p.llm.chat('project_ideas', [dict(role='system', content=self.PROMPT.format(n=n)), dict(role='user', content=user)], json_mode=True, max_tokens=12000)
        out = []
        for d in (r['data'] or {}).get('projects', [])[:n]:
            try:
                idx = int(d.get('node_idx'))
            except (TypeError, ValueError):
                continue
            if not 0 <= idx < len(c['nodes']):
                continue
            firms = c['nodes'][idx].get('firm_list') or []
            lead = str(d.get('lead') or '')
            if lead and not lead.startswith('待招引') and not any(f and (f in lead or lead in f) for f in firms):
                lead = '待招引（模型给出的「' + lead[:12] + '」不在省内企业清单，已改写）'
            d = dict(d, node_idx=idx, lead=lead, source='llm')
            out.append(self.normalize(no, d))
        return dict(projects=out, source='llm', model=r.get('model'), cached=r.get('cached'))

    def _fallback(self, no, node_idx, n):
        c = self.p.W.chains[no]
        idxs = [node_idx] if node_idx is not None else sorted(range(len(c['nodes'])), key=lambda i: (c['nodes'][i]['rating'] not in ('缺位', '薄弱'), -c['nodes'][i]['share']))[:n]
        out = []
        for k, i in enumerate((idxs * n)[:n]):
            nd = c['nodes'][i]
            nat = ['新建', '招引', '攻关'][k % 3]
            out.append(self.normalize(no, dict(node_idx=i, nature=nat, cat='研发' if nat == '攻关' else '制造', name=f"{nd['short']}{NATURE[nat]['label'][:4]}项目",
                                               lead=(nd.get('firm_list') or ['待招引'])[0], rationale=f"节点现状「{nd['rating']}」，份额 {nd['share']}", source='rule')))
        return out
