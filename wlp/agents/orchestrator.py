"""orchestrator.py —— 群体智能编排层的公共机制：任务、日志、工作流

从多主体推演（参考 MiroFish 的 TaskManager / agent_log）抽出来，所有智能体共用：
  任务  ag_task   pending → processing → completed / failed，progress 0—100、message、result；异步执行，前端轮询
  日志  ag_log    按 ref（推演、工作流、事件等对象编号）分组，seq 递增，前端按 from_seq 增量拉取
  工作流 workflow 把多个智能体串起来跑（事件 → 情景 → 影响推演 → 多主体推演 → 策划叠加），每一步的产物都是中枢里可引用的对象

编排层只存过程（任务、日志、智能体记忆）；智能体的产物写进本体中枢（事件、情景、推演结果、方案）。
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone

now = lambda: datetime.now(timezone.utc).isoformat(timespec='seconds')


class Orchestrator:
    def __init__(self, con, lock=None):
        self.con = con
        self.lock = lock or threading.RLock()

    # ------------------------------------------------------------ 日志
    def log(self, ref: str, agent: str, stage: str, action: str, details=None):
        with self.lock:
            seq = (self.con.execute('SELECT MAX(seq) m FROM ag_log WHERE ref=?', (ref,)).fetchone()['m'] or 0) + 1
            self.con.execute('INSERT INTO ag_log VALUES(?,?,?,?,?,?,?)', (ref, seq, now(), agent, stage, action, json.dumps(details or {}, ensure_ascii=False)))
            self.con.commit()

    def logs(self, ref: str, from_seq: int = 0) -> list:
        return [dict(seq=r['seq'], at=r['at'], agent=r['agent'], stage=r['stage'], action=r['action'], details=json.loads(r['details']))
                for r in self.con.execute('SELECT * FROM ag_log WHERE ref=? AND seq>? ORDER BY seq', (ref, from_seq))]

    # ------------------------------------------------------------ 任务
    def task_new(self, agent: str, ref: str, kind: str) -> str:
        tid = 'TSK-' + uuid.uuid4().hex[:10]
        with self.lock:
            self.con.execute('INSERT INTO ag_task VALUES(?,?,?,?,?,?,?,?,?,?,?)', (tid, agent, ref, kind, 'pending', 0, '排队中', None, None, now(), now()))
            self.con.commit()
        return tid

    def progress(self, tid: str, progress: int, message: str, status: str = 'processing', error: str | None = None, result=None):
        with self.lock:
            self.con.execute('UPDATE ag_task SET status=?, progress=?, message=?, error=?, result=COALESCE(?, result), updated_at=? WHERE id=?',
                             (status, int(progress), message, error, json.dumps(result, ensure_ascii=False) if result is not None else None, now(), tid))
            self.con.commit()

    def task(self, tid: str) -> dict | None:
        r = self.con.execute('SELECT * FROM ag_task WHERE id=?', (tid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d['result'] = json.loads(d['result']) if d['result'] else None
        d['sim_id'] = d['ref']          # 兼容多主体推演前端
        return d

    def tasks(self, agent: str | None = None, limit: int = 50) -> list:
        q = 'SELECT * FROM ag_task' + (' WHERE agent=?' if agent else '') + ' ORDER BY created_at DESC LIMIT ?'
        return [dict(r) for r in self.con.execute(q, ((agent, limit) if agent else (limit,)))]

    def spawn(self, tid: str, fn, sync: bool = False):
        """fn() 返回值作为任务 result；异常记为失败"""
        def wrap():
            try:
                r = fn()
                t = self.task(tid)
                if t and t['status'] != 'completed':
                    self.progress(tid, 100, t['message'] if t['message'] != '排队中' else '完成', 'completed', result=r)
                elif r is not None:
                    self.progress(tid, 100, t['message'], 'completed', result=r)
            except Exception as e:  # noqa: BLE001
                self.progress(tid, 100, '失败', 'failed', str(e)[:400])
        if sync:
            wrap()
        else:
            threading.Thread(target=wrap, daemon=True).start()

    def wait(self, tid: str, timeout: float = 300) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            t = self.task(tid)
            if t['status'] in ('completed', 'failed'):
                return t
            time.sleep(0.05)
        raise TimeoutError(tid)
