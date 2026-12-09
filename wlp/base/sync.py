"""sync.py —— 数据底座：把 iChainWorld 平台的世界数据同步进本地事实区

平台是唯一数据源；本地库只是它的一份可计算副本（推演引擎要按图反复遍历，走一次 API 太慢）。
同步的是「世界状态」：产业节点、产业链、供应关系、企业、产品挂接、产品概念，以及概念 → 节点的对照。

  节点       industry_node      2632 条，编码 B1.01.01.U01（L0—L4）；取 node_name / parent_code / chain_position / assessment
  产业链     industry_chain     149 条（L3），带 compet_avg_score
  供应关系   supply_relation    只取 confirmed；supplier_node → demand_node，supply_type + confidence + basis
  企业       company            14393 条；province / city / key_tags / product_count
  产品       product            只取浙江省企业的已挂接产品（本地暴露只算省内企业；2M 条全量不必进本地库）
  概念       concept            2422 条（AI 产品分类），另把 L4 节点登记为推演单元（concept 表里 id = 节点编码）

对照（identity）：
  concept_anchor  C:<L4 节点> → P:<同一节点>   推演单元与平台节点一一对应（exact）
  node_concept    N<我方链内节点> → C:<L4 节点> 按名称匹配，把我方路线图链节点挂到平台节点上（得分即名称匹配度）
  concept_map     C:<平台产品概念> → P:<L4 节点> 平台 concept_maps_node（按需拉取，见 map_concepts）

写完后 meta 记 platform_sync（版本、条数、时间），世界版本随之变化，旧推演结论自动标为过期。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from wlp.base import ichainworld as IC
from wlp.hub import store
from wlp.util import sha16_bytes

now = lambda: datetime.now(timezone.utc).isoformat(timespec='seconds')


def _name_key(s: str) -> str:
    """名称比对用的键：去掉括号补充说明、空格与通用后缀"""
    import re
    s = re.sub(r'[（(【\[].*?[）)】\]]', '', str(s or ''))
    s = re.sub(r'(产业链|产业|链|行业)$', '', s.strip())
    return re.sub(r'\s+', '', s)


def _match_score(a: str, b: str) -> float:
    """名称匹配度 0—1：完全相同 1；一方包含另一方 0.85；字符重合度高 0.6—0.8"""
    ka, kb = _name_key(a), _name_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    if ka in kb or kb in ka:
        return 0.85
    common = len(set(ka) & set(kb))
    return round(0.6 * common / max(len(set(ka)), 1), 3)


def sync_world(P, src=None, jobs: int = 8, companies: str = 'all', with_concepts: bool = True) -> dict:
    """把平台世界同步进本地事实区。返回同步结果（条数、耗时、对照覆盖率）。"""
    src = src or P.platform_source()
    con = P.con
    t0 = time.time()
    stage = {}

    # ---------------------------------------------------------- 1 取数
    objs = (IC.settings().get('objects') or {})
    sel = lambda k: (objs.get(k) or {}).get('fields') or None
    nodes = src.list_all(IC.T_NODE, select=sel('node'))
    stage['nodes'] = len(nodes)
    chains = src.list_all(IC.T_CHAIN, select=sel('chain'))
    stage['chains'] = len(chains)
    # 上层：产业领域 / 板块 / 赛道（平台的 L0—L2，用来拼出完整的树，推演的监控范围取 L3 产业链）
    upper = []
    for t, lv in (('industry_domain', 0), ('industry_sector', 1), ('industry_group', 2)):
        try:
            rows = src.list_all(t, select=['node_code', 'node_name', 'parent_code'])
        except IC.PlatformError:
            try:                                   # 有的类型没有 parent_code 属性：退回不裁剪字段（行数很少）
                rows = src.list_all(t)
            except IC.PlatformError:
                rows = []
        upper += [dict(r, level=lv) for r in rows]
        stage[t] = len(rows)
    supply = src.list_all(IC.T_SUPPLY, where={'status': 'confirmed'}, select=sel('supply'))
    stage['supply'] = len(supply)
    # 企业超过 1 万条，平台单页 offset 上限 1 万：按省份分段取（各省都不到 1 万）
    comps = []
    for g in src.aggregate(IC.T_COMPANY, ['province']):
        prov = g.get('province')
        if prov:
            comps += src.list_all(IC.T_COMPANY, where={'province': prov}, select=sel('company'), page=500)
    stage['companies'] = len(comps)
    zj = [c for c in comps if (c.get('province') or '') == '浙江省']
    stage['companies_zj'] = len(zj)

    # 产品：只取省内企业的已挂接产品（分批 $in，省掉 200 万条全量）
    prods, batch = [], 40
    ids = [c['company_id'] for c in zj]
    for i in range(0, len(ids), batch):
        prods += src.list_all(IC.T_PRODUCT, where={'company_id': {'in': ids[i:i + batch]}, 'mount_status': '已挂接'}, page=500, select=sel('product'))
    stage['products_zj'] = len(prods)
    stage['calls'] = src.calls

    # ---------------------------------------------------------- 2 写事实区
    all_nodes = upper + [dict(c, level=3) for c in chains] + nodes      # 完整的树：领域 → 板块 → 赛道 → 产业链 → 产业节点
    node_by_code = {n['node_code']: n for n in all_nodes}
    l4 = [n for n in nodes if int(n.get('level') or 0) == 4]
    chain_name = {c['node_code']: c.get('node_name') for c in chains}
    l3_of = lambda code: '.'.join(str(code).split('.')[:3])          # B1.01.01.U01 → B1.01.01（产业链编码是前三段）

    with P.lock:
        con.execute('DELETE FROM industry_node')
        con.execute('DELETE FROM concept')
        con.execute('DELETE FROM dependency')
        con.execute('DELETE FROM enterprise')
        con.execute('DELETE FROM product')
        # 旧管线的自动对照（node_anchor 等）与本次要重写的对照一起清掉
        con.execute("DELETE FROM identity WHERE relation IN ('concept_anchor','node_concept','concept_map','node_anchor')")
        con.executemany('INSERT INTO industry_node(code,level,name,parent,node_type,definition,seq) VALUES(?,?,?,?,?,?,?)',
                        [(n['node_code'], int(n.get('level') or 0), n.get('node_name'), n.get('parent_code'), n.get('chain_position'),
                          n.get('assessment'), i) for i, n in enumerate(all_nodes)])

        # 推演单元 = L4 产业节点（平台没有「产品概念」的上下游边，链条在节点之间）
        con.executemany('INSERT INTO concept(id,name,grp,group_name,lianjian_anchor,seq) VALUES(?,?,?,?,?,?)',
                        [(n['node_code'], n.get('node_name'), n.get('parent_code'), chain_name.get(l3_of(n['node_code'])), None, i)
                         for i, n in enumerate(l4)])

        edges, seen = [], set()
        for r in supply:
            sup, dem = r.get('supplier_node'), r.get('demand_node')
            if not sup or not dem or sup == dem or (sup, dem) in seen or sup not in node_by_code or dem not in node_by_code:
                continue
            seen.add((sup, dem))
            p = IC.edge_params(IC.settings(), r.get('supply_type') or 'PART', r.get('confidence'))
            edges.append((r.get('relation_id') or f"{r.get('supply_type')}:{sup}>{dem}", sup, dem, r.get('supply_type') or 'PART',
                          p['dependency'], p['substitutability'], p['lead_time'], None, 'confirmed', r.get('basis'), len(edges)))
        con.executemany('INSERT INTO dependency(edge_id,upstream,downstream,relation_type,dependency,substitutability,lead_time,criticality,status,label,seq) '
                        'VALUES(?,?,?,?,?,?,?,?,?,?,?)', edges)
        stage['edges'] = len(edges)

        con.executemany('INSERT INTO enterprise(code,name,province,city,features,uscc,seq) VALUES(?,?,?,?,?,?,?)',
                        [(c['company_id'], c.get('company_name'), c.get('province'), c.get('city'),
                          json.dumps(c.get('key_tags') or [], ensure_ascii=False), c.get('uscc'), i) for i, c in enumerate(comps)])
        con.executemany('INSERT INTO product(product_code,enterprise_code,node_code,product_name,category,attach_status,seq) VALUES(?,?,?,?,?,?,?)',
                        [(p.get('product_id'), p.get('company_id'), p.get('node_code'), p.get('product_name'),
                          (p.get('concept_code') or ''), '已挂接', i) for i, p in enumerate(prods)])

        # 对照一：推演单元 = 平台节点（一一对应）
        con.executemany('INSERT OR REPLACE INTO identity(relation,from_id,to_id,score,status,via,rank,note,ord) VALUES(?,?,?,?,?,?,?,?,?)',
                        [('concept_anchor', 'C:' + n['node_code'], 'P:' + n['node_code'], 1.0, 'exact', 'platform', 0, '平台节点即推演单元', i)
                         for i, n in enumerate(l4)])

        # 对照二：我方路线图链节点 → 平台 L4 节点（按名称匹配，供链降档与项目叠加使用）
        l4_names = [(n['node_code'], n.get('node_name') or '') for n in l4]
        pairs, hits = [], 0
        for r in con.execute('SELECT key, chain_no, name FROM chain_node ORDER BY chain_no, idx'):
            best = max(((code, _match_score(r['name'], nm)) for code, nm in l4_names), key=lambda x: x[1], default=(None, 0))
            if best[0] and best[1] >= 0.6:
                hits += 1
                pairs.append(('node_concept', 'N:' + r['key'], 'C:' + best[0], round(best[1], 3),
                              'exact' if best[1] >= 0.99 else 'candidate', 'platform', 0, f"名称匹配：{r['name']}", len(pairs)))
        con.executemany('INSERT OR REPLACE INTO identity(relation,from_id,to_id,score,status,via,rank,note,ord) VALUES(?,?,?,?,?,?,?,?,?)', pairs)
        stage['roadmap_nodes'] = con.execute('SELECT COUNT(*) FROM chain_node').fetchone()[0]
        stage['roadmap_mapped'] = hits

        # 对照三：平台产品概念 → L4 节点（平台 concept_maps_node；条数多，按需要可用 map_concepts 补）
        if with_concepts:
            try:
                cm = src.list_all(IC.T_CONCEPT)
                stage['concepts'] = len(cm)
            except IC.PlatformError:
                cm, stage['concepts'] = [], 0
        con.commit()

    # 同一份数据写一份平台形状的快照：没有密钥的环境（clone、离线演示）读到的就是平台这次的结果
    snap = dict(meta=dict(release_tag=src.version(), exported_at=now(), space=(src.cfg.get('space') or ''), origin='iChainWorld 平台同步导出'),
                chain_nodes=[dict(node_code=n['node_code'], node_name=n.get('node_name'), level=int(n.get('level') or 0), parent_code=n.get('parent_code'),
                                  chain_position=n.get('chain_position'), assessment=n.get('assessment')) for n in all_nodes],
                node_supply_relations=[dict(relation_id=r.get('relation_id'), supply_type=r.get('supply_type'), supplier_node=r.get('supplier_node'),
                                            demand_node=r.get('demand_node'), confidence=r.get('confidence'), status='confirmed', basis=r.get('basis')) for r in supply],
                companies=[dict(company_id=c.get('company_id'), company_name=c.get('company_name'), province=c.get('province'), city=c.get('city'),
                                key_tags=c.get('key_tags') or []) for c in comps],
                company_products=[dict(product_id=p.get('product_id'), company_id=p.get('company_id'), product_name=p.get('product_name'),
                                       node_code=p.get('node_code'), concept_code=p.get('concept_code'), mount_status='已挂接') for p in prods])
    snap_path = IC.ROOT / IC.settings()['snapshot']
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding='utf-8')
    stage['snapshot_mb'] = round(snap_path.stat().st_size / 1e6, 2)

    doc = dict(version=src.version(), at=now(), source=src.kind, seconds=round(time.time() - t0, 1), **stage)
    # 世界版本由 source 表摘要决定：登记平台这一份来源，世界版本随之变化，依赖图的缓存与旧结论都会刷新
    sig = '|'.join([str(doc['version']), str(stage['nodes']), str(stage['edges']), str(stage['companies']), str(stage['products_zj'])])
    con.execute('INSERT OR REPLACE INTO source(name,path,sha16,rows,imported_at,note) VALUES(?,?,?,?,?,?)',
                ('platform.ichainworld', f"api:{src.kind}", sha16_bytes(sig.encode()), stage['nodes'], doc['at'],
                 f"iChainWorld 平台同步 {doc['version']}：节点 {stage['nodes']} · 供应关系 {stage['edges']} · 企业 {stage['companies']} · 省内产品 {stage['products_zj']}"))
    # 世界对象现在只来自平台：旧的导入来源登记（链见 / 平台 xlsx / 企业产品表）已不代表数据来源，清掉；
    # 路线图与项目仍是我方数据，保留它的登记。
    con.execute("DELETE FROM source WHERE name NOT IN ('roadmap', 'platform.ichainworld')")
    # 旧导入管线留下的对照线索（roadmap_bridge / lianjian_version）在换数据源后已失效，清掉免得被再次使用
    for k in ('roadmap_bridge', 'lianjian_version'):
        con.execute('DELETE FROM meta WHERE key=?', (k,))
    store.meta_set(con, 'platform_sync', json.dumps(doc, ensure_ascii=False))
    store.meta_set(con, 'platform_version', str(doc['version']))
    con.commit()
    return doc


def map_concepts(P, src=None, jobs: int = 16, limit: int | None = None) -> dict:
    """平台产品概念 → L4 节点（concept_maps_node）。逐个概念取，并发；结果写 identity(concept_map)。"""
    src = src or P.platform_source()
    con = P.con
    codes = [r['id'] for r in con.execute('SELECT id FROM concept')]
    if limit:
        codes = codes[:limit]

    def one(cid):
        try:
            d = src._call('GET', f'/api/objects/{IC.T_CONCEPT}/related', dict(id=cid, link='concept_maps_node', limit=50))
            return cid, [r.get('node_code') for r in d.get('rows') or [] if r.get('node_code') and int(r.get('level') or 4) == 4]
        except IC.PlatformError:
            return cid, []

    t0, out, n = time.time(), [], 0
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for cid, targets in ex.map(one, codes):
            for code in targets:
                out.append(('concept_map', 'C:' + cid, 'P:' + code, 1.0, 'exact', 'platform', 0, '平台概念映射节点', len(out)))
            n += 1
    with P.lock:
        con.execute("DELETE FROM identity WHERE relation='concept_map'")
        con.executemany('INSERT OR REPLACE INTO identity(relation,from_id,to_id,score,status,via,rank,note,ord) VALUES(?,?,?,?,?,?,?,?,?)', out)
        con.commit()
    return dict(concepts=n, mappings=len(out), seconds=round(time.time() - t0, 1))


def alignment(P) -> dict:
    """数据对齐报告：平台世界与我方扩展（路线图链、项目）的覆盖情况"""
    con = P.con
    l4 = con.execute('SELECT COUNT(*) FROM industry_node WHERE level=4').fetchone()[0]
    mapped = con.execute("SELECT COUNT(DISTINCT from_id) FROM identity WHERE relation='node_concept' AND status!='rejected'").fetchone()[0]
    chains = con.execute('SELECT COUNT(*) FROM roadmap_chain').fetchone()[0]
    chain_hit = con.execute("""SELECT COUNT(DISTINCT cn.chain_no) FROM chain_node cn JOIN identity i ON i.relation='node_concept' AND i.from_id='N:'||cn.key""").fetchone()[0]
    projects = con.execute('SELECT COUNT(*) FROM project').fetchone()[0]
    proj_hit = con.execute("""SELECT COUNT(*) FROM project p WHERE EXISTS (SELECT 1 FROM roadmap_chain rc WHERE rc.name=p.chain
                              AND EXISTS (SELECT 1 FROM chain_node cn JOIN identity i ON i.relation='node_concept' AND i.from_id='N:'||cn.key WHERE cn.chain_no=rc.no))""").fetchone()[0]
    sync = json.loads(store.meta_get(con, 'platform_sync') or '{}')
    return dict(sync=sync, platform_nodes=con.execute('SELECT COUNT(*) FROM industry_node').fetchone()[0], l4_nodes=l4,
                edges=con.execute('SELECT COUNT(*) FROM dependency').fetchone()[0], companies=con.execute('SELECT COUNT(*) FROM enterprise').fetchone()[0],
                products=con.execute('SELECT COUNT(*) FROM product').fetchone()[0],
                roadmap_nodes=con.execute('SELECT COUNT(*) FROM chain_node').fetchone()[0], roadmap_mapped=mapped,
                roadmap_chains=chains, roadmap_chains_mapped=chain_hit, projects=projects, projects_mapped=proj_hit)
