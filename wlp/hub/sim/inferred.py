"""inferred.py —— 推断供应关系（模型层，假设区口径）

为什么要有
----------
平台 iChainWorld 目前只对 100 个 L3 板块确认了供应关系（4111 条）；另有 49 个板块（集成电路、光伏、储能、生物医药、纺织……）
的 1281 个 L4 环节一条边都没有。锚点落在这些环节上，冲击无处可传——推演「推不动」。

怎么补
------
对「整块空白」的 L3 板块，由大模型读板块内环节的名称与位置（U 上游 / M 中游 / D 下游 / S 服务），只判断两件事：
  · 谁供给谁（只能用板块内编码，方向以 U→M→D 为主）
  · 供应类型 RAW 原材料 / PART 零部件 / EQUIP 装备 / SERV 服务，强弱 强 / 中 / 弱
数值不由模型给：依赖度、可替代度、时滞按平台已确认边的同类型口径换算（见 TYPE_DEFAULT / STRENGTH）。

边界
----
  · 只在「原本孤立」的环节之间连边：已确认子图的可达范围一条都不变，既有推演结论逐数不变（tests 等价性保持）
  · 每条边 status='inferred'，界面虚线显示、报告列出条数；平台确认供应关系后自动让位（该板块出现确认边即不再加载）
  · 结果存 data/ichainworld/inferred_edges.json 随仓库走；无密钥时直接用文件，文件缺失则不补（不影响其他功能）
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FILE = ROOT / 'data' / 'ichainworld' / 'inferred_edges.json'

# 与平台已确认边同类型的口径（统计自 4111 条 confirmed：PART 依赖 0.42—0.54 / 可替代 0.2 / 时滞 2 …）
TYPE_DEFAULT = {
    'PART': dict(substitutability=0.2, lead_time=2, base=0.48),
    'RAW': dict(substitutability=0.3, lead_time=2, base=0.42),
    'EQUIP': dict(substitutability=0.4, lead_time=3, base=0.34),
    'SERV': dict(substitutability=0.5, lead_time=1, base=0.22),
}
STRENGTH = {'强': 1.1, '中': 1.0, '弱': 0.7}


def _pos(code: str) -> str:
    return re.sub(r'\d', '', code.rsplit('.', 1)[1])


def isolated_groups(W) -> dict:
    """整块空白的 L3 板块：{grp: [concept, …]}（板块内没有任何一条确认边）"""
    used = {d['upstream'] for d in W.dependencies} | {d['downstream'] for d in W.dependencies}
    grp = defaultdict(list)
    for c in W.concepts:
        grp[c.rsplit('.', 1)[0]].append(c)
    return {g: sorted(v) for g, v in grp.items() if not any(x in used for x in v)}


def load(W) -> list:
    """读推断边并换算成依赖关系行（与 W.dependencies 同形状）；只保留两端都在「仍然整块空白」板块里的边"""
    if not FILE.exists():
        return []
    doc = json.loads(FILE.read_text(encoding='utf-8'))
    iso = isolated_groups(W)
    ok = {c for v in iso.values() for c in v}
    rows = []
    for e in doc.get('edges', []):
        u, d = e['u'], e['d']
        if u not in ok or d not in ok or u == d or u.rsplit('.', 1)[0] != d.rsplit('.', 1)[0]:
            continue
        t = TYPE_DEFAULT.get(e.get('type'), TYPE_DEFAULT['PART'])
        rows.append(dict(edge_id=f"INFER:{u}>{d}", upstream=u, downstream=d, relation_type=e.get('type') or 'PART',
                         dependency=round(min(0.6, t['base'] * STRENGTH.get(e.get('strength'), 1.0)), 3),
                         substitutability=t['substitutability'], lead_time=t['lead_time'], criticality=None,
                         status='inferred', label=f"推断：{e.get('why') or ''}"[:80], seq=0))
    return rows


def digest() -> str:
    return hashlib.sha256(FILE.read_bytes()).hexdigest()[:12] if FILE.exists() else 'none'


PROMPT = """你是产业链分析师。下面是一个产业板块内的全部环节（编码 + 名称 + 位置：U 上游原料/零部件，M 中游制造，D 下游产品/应用，S 配套服务）。
请判断板块内「谁供给谁」，输出供应关系。规则：
1. 只能使用给出的编码，u 为供给方、d 为使用方；方向以 U→M、M→D、U→D 为主，M→M 可以（如晶圆制造→封装测试），S 可供给 M/D
2. 每个 M、D 环节至少要有 1 个供给方，最多 4 个；只写行业里真实存在、直接的供应关系，宁缺毋滥
3. type 只能是 RAW（原材料）/ PART（零部件、器件、模组）/ EQUIP（生产装备）/ SERV（服务、软件、数据）
4. strength 只能是 强 / 中 / 弱（d 对 u 的依赖程度：缺了 u 就基本停产 = 强）
5. why 用 12 字以内说明
只输出 JSON：{"edges":[{"u":"编码","d":"编码","type":"PART","strength":"强","why":"…"}]}"""


def generate(W, llm, groups: list | None = None, log=print) -> dict:
    """对整块空白的板块逐个让模型判断供应关系；结果校验后写文件（已有板块的结果保留，只补缺的）"""
    iso = isolated_groups(W)
    doc = json.loads(FILE.read_text(encoding='utf-8')) if FILE.exists() else dict(kind='wlp.inferred_edges', model=None, groups={}, edges=[])
    done = set(doc.get('groups', {}))
    todo = [g for g in (groups or sorted(iso)) if g in iso and (groups or g not in done or not doc['groups'][g]['edges'])]
    import concurrent.futures as cf

    def one(g):
        cs = iso[g]
        lines = '\n'.join(f"{c} {W.concepts[c]['name']}（{_pos(c)}）" for c in cs)
        name = (W.nodes.get(g) or {}).get('name') or g
        r = llm.chat('infer_edges', [dict(role='system', content=PROMPT), dict(role='user', content=f"板块：{g} {name}\n{lines}")], json_mode=True, max_tokens=16000)
        ok = set(cs)
        es, seen = [], set()
        for e in (r['data'] or {}).get('edges', []):
            u, d = str(e.get('u', '')).strip(), str(e.get('d', '')).strip()
            if u not in ok or d not in ok or u == d or (u, d) in seen:
                continue
            if e.get('type') not in TYPE_DEFAULT or e.get('strength') not in STRENGTH:
                continue
            seen.add((u, d))
            es.append(dict(u=u, d=d, type=e['type'], strength=e['strength'], why=str(e.get('why') or '')[:24], grp=g))
        return g, name, es, r.get('model')

    with cf.ThreadPoolExecutor(6) as ex:
        for fut in cf.as_completed([ex.submit(one, g) for g in todo]):
            try:
                g, name, es, model = fut.result()
            except Exception as e:  # noqa: BLE001
                log(f'  ✗ 板块失败：{e}')
                continue
            doc['edges'] = [x for x in doc['edges'] if x.get('grp') != g] + es
            doc['groups'][g] = dict(name=name, edges=len(es), nodes=len(iso[g]))
            doc['model'] = model
            log(f'  {g} {name}：{len(es)} 条')
            FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=0), encoding='utf-8')
    return dict(groups=len(doc['groups']), edges=len(doc['edges']))
