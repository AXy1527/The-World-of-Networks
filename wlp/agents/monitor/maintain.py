"""maintain.py —— 留存、审计清理与 WAL checkpoint。"""
from __future__ import annotations

from datetime import date, timedelta

from . import config


LOW_VALUE_SQL = """origin='web' AND (
 title GLOB '[0-9][0-9][0-9][0-9][0-9][0-9] *' OR title LIKE '%免费注册%' OR title LIKE '%展览会%'
 OR title LIKE '%招聘%' OR title LIKE 'I. %' OR title LIKE '%宣讲会%' OR title LIKE '%报名入口%')"""


def clean_low_value(con) -> int:
    ids = [r['id'] for r in con.execute(f'SELECT id FROM monitor_item WHERE {LOW_VALUE_SQL}')]
    for i in ids:
        con.execute('DELETE FROM monitor_link WHERE item_id=?', (i,))
        con.execute('DELETE FROM monitor_classification WHERE item_id=?', (i,))
        con.execute('DELETE FROM monitor_item_alias WHERE item_id=?', (i,))
        con.execute('DELETE FROM monitor_item WHERE id=?', (i,))
    con.commit()
    return len(ids)


def run(con) -> dict:
    days = int((config().get('windows') or {}).get('content_retention_days') or 90)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    n = con.execute("""UPDATE monitor_item SET content='', excerpt=substr(excerpt,1,200)
                       WHERE origin='web' AND published_date < ? AND content <> ''""", (cutoff,)).rowcount
    llm_days = int((config().get('windows') or {}).get('llm_log_retention_days') or 30)
    llm_cutoff = (date.today() - timedelta(days=llm_days)).isoformat()
    try:
        m = con.execute('DELETE FROM llm_call WHERE substr(at,1,10) < ?', (llm_cutoff,)).rowcount
    except Exception:
        m = 0
    con.execute('DELETE FROM monitor_api_audit WHERE substr(at,1,10) < ?', (llm_cutoff,))
    con.commit()
    low = clean_low_value(con)
    try:
        con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    except Exception:
        pass
    return dict(content_cleared=n, llm_calls_deleted=m, low_value_deleted=low, content_retention_days=days)
