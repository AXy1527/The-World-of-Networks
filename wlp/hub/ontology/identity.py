"""identity.py —— 身份对照（本体构建的一部分）：同一产业对象在三套编码之间的对应，及治理决定的合入

三套编码互不修改，用对照关系相连；每条对照带 score、status（exact / candidate / confirmed / rejected）、rank（0 = 生效）：
  concept_anchor  产品概念 C:xxx → 平台节点 P:xxx   全部 L4/L5 名称相似度；依赖邻居上下文消歧
  node_concept    链内节点 N:xxx → 产品概念 C:xxx   推演侧桥接表 ∪ 名称相似度（只接产品类节点）
  node_anchor     链内节点 N:xxx → 平台节点 P:xxx   同板块 L4/L5 名称相似度
  firm_identity   链内节点 N:xxx → 企业 E:xxx       链图简称包含于省内企业全称且唯一
只有规范化同名算 exact；其余为 candidate，只能当推断；人工 confirmed / rejected 经 decision 表合入。

名称相似度参考 industrial_agentic_rag_web/tools/build_lianjian_data.py 的 similarity 重写（口径一致：bigram Jaccard 与
0.85 折重合系数取大、包含关系保底 0.6、修饰部分须有重合、同中心词 +0.1、上限 0.99）。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

TH_CAND = 0.6
MAP_THRESHOLD = 0.55
CTX_MARGIN = 0.2
NOT_PRODUCT = {'生产设备', '设计软件与工具', '服务交付', '供给配套', '部署应用', '数据供给', '技术赋能'}
GENERIC_TAILS = ('行业大模型', '大模型', '模型', '机器人', '芯片', '传感器', '操作系统', '系统', '平台',
                 '设备', '服务', '模组', '部件', '器件', '产品', '应用', '工具')


def norm(s: str) -> str:
    return re.sub(r'[（(].*?[)）]|与|和|及|、|/|\s', '', s).lower()


def bigrams(s: str) -> set:
    n = norm(s)
    return {n[i:i + 2] for i in range(len(n) - 1)} or {n}


def head(s: str) -> str:
    n = norm(s)
    for t in GENERIC_TAILS:
        if n.endswith(t) and len(n) > len(t):
            return n[:-len(t)]
    return n


def similarity(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if na == nb:
        return 1.0
    x, y = bigrams(a), bigrams(b)
    score = max(len(x & y) / len(x | y), 0.85 * len(x & y) / min(len(x), len(y)))
    if len(na) >= 3 and len(nb) >= 3 and (na in nb or nb in na):
        score = max(score, 0.6)
    h = head(a)
    hb = {h[i:i + 2] for i in range(len(h) - 1)} or {h}
    if not any(g in nb for g in hb):
        return min(score, MAP_THRESHOLD - 0.05)
    if na[-2:] == nb[-2:]:
        score += 0.1
    return min(score, 0.99)


def build(con, W, bridge: dict) -> dict:
    """计算全部对照，写 identity 表（合入 decision 表中的治理决定）。W 为 store.World（读取对象）"""
    D = {(r['relation'], r['from_id'], r['to_id']): r['decision'] for r in con.execute('SELECT * FROM decision')}
    P, concepts = W.nodes, W.concepts
    deep = [n for n in P.values() if n['level'] in (4, 5)]
    l3c = lambda code: '.'.join(code.split('.')[:3])
    rows = []

    def put(rel, a, b, score, status, via, rank, note=''):
        dec = D.get((rel, a, b))
        rows.append((rel, a, b, score, dec or status, via, rank, note, len(rows)))   # ord = 构建顺序，治理增量重排按它
        return dec or status

    # ---- 概念 → 平台节点
    cands = {cid: sorted(((similarity(c['name'], n['name']), n['code']) for n in deep), key=lambda x: (-x[0], x[1]))[:6] for cid, c in concepts.items()}
    nbr = defaultdict(set)
    for e in W.dependencies:
        nbr[e['upstream']].add(e['downstream'])
        nbr[e['downstream']].add(e['upstream'])
    first = {cid: l3c(v[0][1]) for cid, v in cands.items() if v[0][0] >= TH_CAND}
    for cid in concepts:
        best = cands[cid]
        why = ''
        ctx = Counter(first[x] for x in nbr[cid] if x in first)
        top = sorted(ctx.items(), key=lambda kv: (-kv[1], kv[0]))
        # 平票（两个 L3 邻居数相同）不消歧：否则结果取决于集合遍历顺序，跨进程不确定（world_bridge v0.2 的缺陷）
        if top and best[0][0] >= TH_CAND and (len(top) == 1 or top[0][1] > top[1][1]):
            home, k = top[0]
            if k >= 2 and l3c(best[0][1]) != home:
                alt = next((x for x in best if l3c(x[1]) == home and x[0] >= max(TH_CAND, best[0][0] - CTX_MARGIN)), None)
                if alt:
                    why = f'上下文消歧：依赖邻居 {k} 个落在 {home}，改选 {alt[1]}（{alt[0]:.2f}），原最高 {best[0][1]}（{best[0][0]:.2f}）'
                    best = [alt] + [x for x in best if x != alt]
        # 顺位：被驳回的记 rank -1（不生效）；其余按分数依次 0、1、2…，rank 0 为生效对照
        rank = 0
        for k, (sc, code) in enumerate(x for x in best[:4] if x[0] >= TH_CAND):
            a, b = 'C:' + cid, 'P:' + code
            rejected = D.get(('concept_anchor', a, b)) == 'rejected'
            # 消歧原因记在被改选的那一条上（无论是否被驳回），governance.apply_group 据此保持同一顺序
            put('concept_anchor', a, b, round(sc, 2), 'exact' if sc >= 1.0 else 'candidate', 'name', -1 if rejected else rank, why if k == 0 else '')
            if not rejected:
                rank += 1

    # ---- 链内节点 → 概念 / 平台节点 / 企业
    board = {n['name']: n['code'] for n in P.values() if n['level'] == 1}
    board_deep = defaultdict(list)
    for n in deep:
        board_deep[n['code'].split('.')[0]].append(n)
    bridge_by_node = defaultdict(set)
    for cid, lst in bridge.items():
        for k, _, _ in lst:
            bridge_by_node[k].add(cid)
    zj = [f for f in W.enterprises.values() if f['province'] == '浙江省']
    for ch in W.chains.values():
        for n in ch['nodes']:
            key = n['key']
            cons = {cid: ('bridge', None) for cid in sorted(bridge_by_node.get(key, ()))}
            if n['category'] not in NOT_PRODUCT:
                for cid, c in concepts.items():
                    sc = similarity(c['name'], n['short'])
                    if sc >= TH_CAND and cid not in cons:
                        cons[cid] = ('name', round(sc, 2))
            for cid, (via, sc) in cons.items():
                put('node_concept', 'N:' + key, 'C:' + cid, sc, 'candidate', via, 0)
            bp = board_deep.get(board.get(ch['board'], ''), [])
            if bp:
                sc, code = max(((similarity(n['short'], p['name']), p['code']) for p in bp), key=lambda x: (x[0], x[1]))
                if sc >= TH_CAND:
                    put('node_anchor', 'N:' + key, 'P:' + code, round(sc, 2), 'exact' if sc >= 1.0 else 'candidate', 'name', 0)
            for short in n['firm_list']:
                m = [f for f in zj if len(short) >= 2 and short in f['name']]
                if len(m) == 1:
                    put('firm_identity', 'N:' + key, 'E:' + m[0]['code'], None, 'candidate', 'name', 0, short)

    con.execute('DELETE FROM identity')
    con.executemany('INSERT OR REPLACE INTO identity VALUES(?,?,?,?,?,?,?,?,?)', rows)
    con.commit()
    c = Counter((r[0], r[4]) for r in rows if r[6] == 0)
    return {f'{a}:{b}': v for (a, b), v in sorted(c.items())}
