"""auth.py —— OAG Key、限流与审计（只读 API 使用 Bearer）。"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import date, datetime, timezone

from . import config, env


class AuthError(Exception):
    pass


class RateLimited(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _hash(key: str) -> str:
    return hashlib.sha256((key or '').encode()).hexdigest()


def connect(db_path):
    con = sqlite3.connect(str(db_path), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA busy_timeout=15000')
    return con


def create_key(con, name: str, scopes: str = 'read:oag') -> tuple[dict, str]:
    raw = 'mo_' + secrets.token_urlsafe(32)
    kid = 'KEY-' + secrets.token_hex(6)
    con.execute('INSERT INTO monitor_api_key(id,name,key_hash,prefix,scopes,created_at) VALUES(?,?,?,?,?,?)',
                (kid, name[:80], _hash(raw), raw[:10], scopes, _now()))
    con.commit()
    return dict(id=kid, name=name, prefix=raw[:10], scopes=scopes, created_at=_now()), raw


def list_keys(con) -> list[dict]:
    return [dict(r) for r in con.execute(
        'SELECT id,name,prefix,scopes,created_at,last_used_at,revoked_at FROM monitor_api_key ORDER BY created_at DESC')]


def revoke(con, kid: str) -> bool:
    cur = con.execute('UPDATE monitor_api_key SET revoked_at=? WHERE id=? AND revoked_at IS NULL', (_now(), kid))
    con.commit()
    return cur.rowcount > 0


def _limits() -> tuple[int, int]:
    api = config().get('api') or {}
    return int(api.get('rate_limit_per_minute') or 60), int(api.get('rate_limit_per_day') or 5000)


def verify(con, header: str | None, scope: str = 'read:oag') -> dict | None:
    """返回 key 行；匿名模式返回 None。"""
    if str(env('WLP_OAG_ALLOW_ANONYMOUS') or '').lower() in {'1', 'true', 'yes'}:
        return None
    h = str(header or '')
    if not h.startswith('Bearer '):
        raise AuthError('缺少 Bearer Key')
    raw = h[7:].strip()
    row = con.execute('SELECT * FROM monitor_api_key WHERE key_hash=? AND revoked_at IS NULL', (_hash(raw),)).fetchone()
    if not row:
        raise AuthError('Key 无效或已撤销')
    scopes = set(str(row['scopes'] or '').split(','))
    if scope not in scopes and 'admin' not in scopes:
        raise AuthError('Key 没有该 scope')
    minute, day = _limits()
    a = con.execute('SELECT COUNT(*) c FROM monitor_api_audit WHERE key_id=? AND at>=?',
                    (row['id'], (datetime.now(timezone.utc).replace(second=0, microsecond=0)).isoformat(timespec='seconds'))).fetchone()['c']
    b = con.execute('SELECT calls FROM monitor_api_usage WHERE key_id=? AND day=?', (row['id'], date.today().isoformat())).fetchone()
    if a >= minute:
        raise RateLimited('每分钟请求过多')
    if b and b['calls'] >= day:
        raise RateLimited('当日请求额度已用完')
    try:
        con.execute('UPDATE monitor_api_key SET last_used_at=? WHERE id=?', (_now(), row['id']))
        con.commit()
    except sqlite3.OperationalError:
        pass      # 采集高峰时只读请求不被审计写拖垮
    return dict(row)


def audit(con, key_id: str | None, path: str, query: str, status: int, ms: int) -> None:
    try:
        con.execute('INSERT INTO monitor_api_audit(key_id,at,path,query,status,ms) VALUES(?,?,?,?,?,?)',
                    (key_id, _now(), path[:300], str(query or '')[:500], int(status), int(ms)))
        if key_id:
            day = date.today().isoformat()
            con.execute("""INSERT INTO monitor_api_usage(key_id,day,calls,errors,last_at) VALUES(?,?,1,?,?)
                           ON CONFLICT(key_id,day) DO UPDATE SET calls=calls+1,
                             errors=errors+excluded.errors, last_at=excluded.last_at""",
                        (key_id, day, 1 if status >= 400 else 0, _now()))
        con.commit()
    except sqlite3.OperationalError:
        pass      # 审计是尽力而为，不能阻断研究员读请求
