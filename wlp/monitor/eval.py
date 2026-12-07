"""eval.py —— 老师 335 条标签的基线统计与口径覆盖评估。

注意：seed 条目的分类字段是老师原标签，直接拿来算准确率没有意义。这里先报告数据完整度、
口径对照覆盖与标签分布；LLM 分类的离线评测在 prompt 稳定后接入（不覆盖 seed 分类）。
"""
from __future__ import annotations

import json
from collections import Counter


def run(con, llm=None) -> dict:
    labels = {}
    for r in con.execute('SELECT seed_ref,field,value FROM monitor_eval_label'):
        labels.setdefault(r['seed_ref'], {})[r['field']] = r['value']
    seeds = con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='seed'").fetchone()['c']
    mapped = con.execute("""SELECT COUNT(DISTINCT i.id) c FROM monitor_item i
                            JOIN monitor_link l ON l.item_id=i.id AND l.target_type='chain'
                            WHERE i.origin='seed'""").fetchone()['c']
    cats = Counter((labels.get(k) or {}).get('category') for k in labels)
    boards = Counter((labels.get(k) or {}).get('board') for k in labels)
    cw = {r['source']: dict(total=r['n'], mapped=r['m'], confirmed=r['c']) for r in con.execute(
        """SELECT source,COUNT(*) n,SUM(CASE WHEN target_id<>'' THEN 1 ELSE 0 END) m,
                  SUM(CASE WHEN status='confirmed' THEN 1 ELSE 0 END) c
           FROM monitor_crosswalk GROUP BY source""")}
    out = dict(seed_items=seeds, label_sets=len(labels), seed_items_with_chain=mapped,
               seed_chain_coverage=round(mapped / seeds, 3) if seeds else 0,
               categories=dict(cats), boards=dict(boards), crosswalk=cw,
               note='LLM 分类评测需在 prompt_version 固定后运行；当前为数据完整度基线。')
    con.execute("""INSERT OR REPLACE INTO monitor_eval(id,prompt_version,model,kind,metrics_json,created_at)
                   VALUES(?,?,?,?,?,datetime('now'))""",
                ('EVAL-' + str(len(labels)), 'baseline', 'none', 'seed_coverage',
                 json.dumps(out, ensure_ascii=False)))
    con.commit()
    return out
