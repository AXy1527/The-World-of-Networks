"""governance.py —— 治理：对身份对照的确认 / 驳回 / 撤销（1127：设计和构建的改变经提案、审批才合入）

决定写进 decision 表并留痕，随即**增量**合入 identity 表：只改这一组对照的状态与顺位（毫秒级），
不重算相似度（全量重算约 30 秒，只在 `python -m wlp import` 时做，且同样会合入全部决定）。
对照版本（内容摘要）随之变化，引用旧对照的推演结论被标为过期。
"""
from __future__ import annotations

from datetime import datetime, timezone

from wlp.hub.ontology import identity

RELATIONS = {'concept_anchor', 'node_concept', 'node_anchor', 'firm_identity'}
DECISIONS = {'confirmed', 'rejected'}


def decide(con, relation: str, from_id: str, to_id: str, decision: str | None, by: str = 'platform-user', note: str = '') -> None:
    if relation not in RELATIONS:
        raise ValueError(f'未知关系：{relation}')
    if not con.execute('SELECT 1 FROM identity WHERE relation=? AND from_id=? AND to_id=?', (relation, from_id, to_id)).fetchone():
        raise ValueError(f'对照不存在：{relation} {from_id} → {to_id}')
    if decision is None:
        con.execute('DELETE FROM decision WHERE relation=? AND from_id=? AND to_id=?', (relation, from_id, to_id))
    elif decision in DECISIONS:
        con.execute('INSERT OR REPLACE INTO decision VALUES(?,?,?,?,?,?,?)',
                    (relation, from_id, to_id, decision, by, datetime.now(timezone.utc).isoformat(timespec='seconds'), note))
    else:
        raise ValueError(f'决定只能是 confirmed / rejected / null：{decision}')
    apply_group(con, relation, from_id)
    con.commit()


def apply_group(con, relation: str, from_id: str) -> None:
    """重排一组对照：状态 = 决定 或 按分数的原始状态；顺位 = 未驳回者按分数降序 0、1、2…，驳回者 -1（与 identity.build 同一规则）"""
    rows = [dict(r) for r in con.execute('SELECT * FROM identity WHERE relation=? AND from_id=?', (relation, from_id))]
    dec = {r['to_id']: r['decision'] for r in con.execute('SELECT to_id, decision FROM decision WHERE relation=? AND from_id=?', (relation, from_id))}
    base = lambda r: ('exact' if (r['score'] or 0) >= 1.0 else 'candidate')
    rows.sort(key=lambda r: r['ord'])   # 构建顺序（已含相似度排序与上下文消歧），与全量重建一致
    rank = 0
    for r in rows:
        st = dec.get(r['to_id']) or base(r)
        rk = -1 if st == 'rejected' else rank
        if st != 'rejected':
            rank += 1
        con.execute('UPDATE identity SET status=?, rank=? WHERE relation=? AND from_id=? AND to_id=?', (st, rk if relation == 'concept_anchor' else 0, relation, from_id, r['to_id']))


def rebuild(con):
    """全量重建（导入时用）：重算相似度并合入全部决定。

    平台直接给出的对照（via='platform'）不由本地算法重算 —— 平台是唯一数据源，
    本地名称相似度只在没有平台对照时兜底；否则平台换了节点体系（4.x → B 编码）后会被旧结果覆盖。
    平台的对照随 `python -m wlp platform sync` 一起写入。"""
    from wlp.hub.store import meta_get
    n = con.execute("SELECT COUNT(*) FROM identity WHERE via='platform'").fetchone()[0]
    if n:
        con.execute("DELETE FROM identity WHERE via != 'platform' AND relation IN ('node_anchor','node_concept','concept_map')")
        con.commit()
        return dict(mode='platform', platform_rows=n, rebuilt=0)
    from wlp.hub.store import World
    W = World(con)
    return identity.build(con, W, meta_get(con, 'roadmap_bridge', {}))


def history(con) -> list:
    return [dict(r) for r in con.execute('SELECT * FROM decision ORDER BY at DESC')]
