"""manager.py —— 多主体推演的生命周期：创建 → 搭建环境 → 运行 → 报告 → 互动

对应 MiroFish 的 SimulationManager（状态机）+ TaskManager（异步任务与进度）+ ReportManager（报告与日志持久化），
存储改为本平台的 SQLite（swarm_sim / swarm_task / swarm_log 三张表），不落散文件。

状态机（同 MiroFish SimulationStatus 的子集）：
  created → preparing → ready → running → completed（或 failed）
  报告状态单独记录：none → planning → generating → completed / failed
任务（同 MiroFish TaskStatus）：pending → processing → completed / failed，带 progress 0—100 与 message，前端轮询。
日志（同 MiroFish agent_log.jsonl 的思路）：每条 {seq, at, stage, action, details}，前端按 from_seq 增量拉取。

与情景空间的关系：推演只读影响推演结论（outcome），结果存 swarm_sim，同样不写回本体；
前提（结论摘要、世界版本、引擎摘要）变了，推演标为过期。
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone

from wlp.util import digest
from wlp.agents.swarm import agents as AG
from wlp.agents.swarm import analysis as AN
from wlp.agents.swarm import env as EN
from wlp.agents.swarm import runner as RN

DDL = '''
CREATE TABLE IF NOT EXISTS swarm_sim (id TEXT PRIMARY KEY, outcome_id TEXT, status TEXT, report_status TEXT, policy TEXT, doc TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS swarm_task (id TEXT PRIMARY KEY, sim_id TEXT, kind TEXT, status TEXT, progress INTEGER, message TEXT, error TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS swarm_log (sim_id TEXT, seq INTEGER, at TEXT, stage TEXT, action TEXT, details TEXT);
CREATE INDEX IF NOT EXISTS ix_swarm_log ON swarm_log(sim_id, seq);
'''

now = lambda: datetime.now(timezone.utc).isoformat(timespec='seconds')


class SwarmManager:
    def __init__(self, platform):
        self.p = platform
        self.con = platform.con
        self.con.executescript(DDL)
        self.lock = threading.RLock()

    # ------------------------------------------------------------ 存取
    def _save(self, sim: dict):
        sim['updated_at'] = now()
        with self.lock:
            self.con.execute('INSERT OR REPLACE INTO swarm_sim VALUES(?,?,?,?,?,?,?,?)',
                             (sim['id'], sim['outcome_id'], sim['status'], sim['report_status'], sim['policy'], json.dumps(sim, ensure_ascii=False), sim['created_at'], sim['updated_at']))
            self.con.commit()

    def get(self, sid: str) -> dict | None:
        r = self.con.execute('SELECT doc FROM swarm_sim WHERE id=?', (sid,)).fetchone()
        return json.loads(r['doc']) if r else None

    def list(self, outcome_id: str | None = None) -> list:
        q = 'SELECT doc FROM swarm_sim' + (' WHERE outcome_id=?' if outcome_id else '') + ' ORDER BY created_at DESC'
        out = []
        for r in self.con.execute(q, (outcome_id,) if outcome_id else ()):
            d = json.loads(r['doc'])
            out.append({k: d.get(k) for k in ('id', 'outcome_id', 'status', 'report_status', 'policy', 'created_at', 'updated_at', 'error')} |
                       dict(agents=len((d.get('env') or {}).get('agents') or []), summary=(d.get('summary') or {}).get('exposure_cut'),
                            title=((d.get('report') or {}).get('outline') or {}).get('title'), staleness=self.staleness(d)))
        return out

    def log(self, sid: str, stage: str, action: str, details=None):
        with self.lock:
            seq = (self.con.execute('SELECT MAX(seq) m FROM swarm_log WHERE sim_id=?', (sid,)).fetchone()['m'] or 0) + 1
            self.con.execute('INSERT INTO swarm_log VALUES(?,?,?,?,?,?)', (sid, seq, now(), stage, action, json.dumps(details or {}, ensure_ascii=False)))
            self.con.commit()

    def logs(self, sid: str, from_seq: int = 0) -> list:
        return [dict(seq=r['seq'], at=r['at'], stage=r['stage'], action=r['action'], details=json.loads(r['details']))
                for r in self.con.execute('SELECT * FROM swarm_log WHERE sim_id=? AND seq>? ORDER BY seq', (sid, from_seq))]

    # ------------------------------------------------------------ 任务（异步 + 进度）
    def _task(self, sid: str, kind: str) -> str:
        tid = 'TSK-' + uuid.uuid4().hex[:10]
        with self.lock:
            self.con.execute('INSERT INTO swarm_task VALUES(?,?,?,?,?,?,?,?,?)', (tid, sid, kind, 'pending', 0, '排队中', None, now(), now()))
            self.con.commit()
        return tid

    def _progress(self, tid: str, progress: int, message: str, status: str = 'processing', error: str | None = None):
        with self.lock:
            self.con.execute('UPDATE swarm_task SET status=?, progress=?, message=?, error=?, updated_at=? WHERE id=?', (status, int(progress), message, error, now(), tid))
            self.con.commit()

    def task(self, tid: str) -> dict | None:
        r = self.con.execute('SELECT * FROM swarm_task WHERE id=?', (tid,)).fetchone()
        return dict(r) if r else None

    def _spawn(self, tid: str, fn):
        def wrap():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self._progress(tid, 100, '失败', 'failed', str(e)[:400])
        threading.Thread(target=wrap, daemon=True).start()

    # ------------------------------------------------------------ Step 1：创建
    def create(self, outcome_id: str, policy: str = 'rule', injections: list | None = None) -> dict:
        o = self.p.outcome(outcome_id)
        if not o:
            raise KeyError(outcome_id)
        if o['request']['engine'] not in ('supply_cut',):
            raise ValueError('多主体推演目前只支持供给中断 / 产能收缩类情景（主体动作集按断供设计）')
        if policy == 'llm' and not self.p.llm.enabled('swarm'):
            raise ValueError('未配置大模型，只能用规则策略')
        sid = 'SWM-' + uuid.uuid4().hex[:10]
        sim = dict(kind='wlp.swarm', id=sid, outcome_id=outcome_id, status='created', report_status='none', policy=policy, injections=injections or [],
                   created_at=now(), updated_at=now(), premises=dict(outcome_digest=o['digest'], world=self.p.W.version, engine=self._engine_digest()))
        self._save(sim)
        self.log(sid, 'create', '创建推演', dict(outcome=outcome_id, policy=policy))
        return sim

    def _engine_digest(self) -> str:
        import hashlib
        from pathlib import Path
        here = Path(__file__).parent
        from wlp.hub.sim import engine_digest
        return hashlib.sha256((engine_digest() + ''.join((here / f).read_text(encoding='utf-8') for f in ('rules.py', 'env.py', 'runner.py'))).encode()).hexdigest()[:16]

    def staleness(self, sim: dict) -> dict:
        why = []
        o = self.p.outcome(sim['outcome_id'])
        if not o or o['digest'] != sim['premises']['outcome_digest']:
            why.append('影响推演结论已变化')
        if sim['premises']['world'] != self.p.W.version:
            why.append('世界数据已变化')
        if sim['premises']['engine'] != self._engine_digest():
            why.append('推演引擎或主体规则已变化')
        return dict(fresh=not why, reasons=why)

    # ------------------------------------------------------------ Step 2：搭建环境（主体 + 配置）
    def prepare(self, sid: str, use_llm_persona: bool | None = None) -> str:
        sim = self.get(sid)
        if not sim:
            raise KeyError(sid)
        tid = self._task(sid, 'prepare')

        def job():
            sim['status'] = 'preparing'
            self._save(sim)
            self._progress(tid, 10, '读取影响推演结论')
            o = self.p.outcome(sim['outcome_id'])
            persona_fn = None
            want = (sim['policy'] == 'llm') if use_llm_persona is None else use_llm_persona
            if want and self.p.llm.enabled('swarm'):
                persona_fn = lambda ags, oc: AG.personas(self.p.llm, ags, oc)
                self._progress(tid, 30, '选取主体，大模型生成画像')
            else:
                self._progress(tid, 30, '选取主体')
            env = EN.build(self.p.W, o, o['request'].get('subject'), persona_fn)
            env['config']['injections'] = sim.get('injections') or []
            env['config']['policy'] = sim['policy']
            sim.update(env=env, status='ready')
            self._save(sim)
            from collections import Counter
            self.log(sid, 'prepare', '环境就绪', dict(agents=len(env['agents']), roles=dict(Counter(a['role'] for a in env['agents'])), periods=env['config']['periods'],
                                                    persona_error=env['config'].get('persona_error')))
            self._progress(tid, 100, f"环境就绪：{len(env['agents'])} 个主体，{env['config']['periods']} 期", 'completed')
        self._spawn(tid, job)
        return tid

    # ------------------------------------------------------------ Step 3：运行
    def start(self, sid: str) -> str:
        sim = self.get(sid)
        if not sim:
            raise KeyError(sid)
        if sim['status'] not in ('ready', 'completed', 'failed'):
            raise ValueError(f"当前状态 {sim['status']} 不能开始运行，请先搭建环境")
        tid = self._task(sid, 'run')

        def job():
            sim['status'] = 'running'
            sim['run'], sim['summary'], sim['report'], sim['report_status'] = None, None, None, 'none'
            self._save(sim)
            env = sim['env']
            T = env['config']['periods']
            policy = AG.LLMPolicy(self.p.llm) if sim['policy'] == 'llm' else None
            self._progress(tid, 5, '计算不行动基线')
            base = RN.baseline(self.p.W, env)

            def on_round(rd):
                self._progress(tid, 10 + int(85 * (rd['round'] + 1) / T), f"第 {rd['round'] + 1}/{T} 期：动作 {rd['actions']}，环节最大冲击 {rd['max_impact']}")
                self.log(sid, 'run', f"第 {rd['round']} 期", rd)
            t0 = time.time()
            run = RN.run(self.p.W, env, policy, on_round)
            S = AN.summarize(self.p.W, env, run, base)
            sim.update(run=run, baseline=base, summary=S, status='completed', run_seconds=round(time.time() - t0, 2),
                       policy_stats=dict(calls=policy.calls, invalid=policy.invalid, missing=policy.missing) if policy else None)
            sim['digest'] = digest({k: sim[k] for k in ('outcome_id', 'policy', 'env', 'run')})
            self._save(sim)
            self.log(sid, 'run', '运行完成', dict(actions=S['actions'], exposure_cut=S['exposure_cut'], decided_by=S['decided_by'], policy_errors=len(S['policy_errors'])))
            self._progress(tid, 100, f"完成：{S['actions']} 个动作，省内主体累计冲击降低 {round(S['exposure_cut'] * 100, 1)}%", 'completed')
        self._spawn(tid, job)
        return tid

    def run_sync(self, sid: str) -> dict:
        """测试与命令行用：同步执行 prepare + start"""
        for step in (self.prepare, self.start):
            tid = step(sid)
            for _ in range(600):
                t = self.task(tid)
                if t['status'] in ('completed', 'failed'):
                    break
                time.sleep(0.05)
            if t['status'] == 'failed':
                raise RuntimeError(t['error'])
        return self.get(sid)

    # ------------------------------------------------------------ Step 4：报告
    def _ctx(self, sim: dict) -> dict:
        o = self.p.outcome(sim['outcome_id'])
        F = AN.facts(sim['summary'], o)
        ctx = dict(W=self.p.W, env=sim['env'], run=sim['run'], base=sim['baseline'], S=sim['summary'], outcome=o, facts=F)
        ctx['interview'] = lambda aid, q: self.interview(sim['id'], aid, q, ctx=ctx, log=False)
        return ctx

    def report(self, sid: str) -> str:
        sim = self.get(sid)
        if not sim or sim['status'] != 'completed':
            raise ValueError('推演尚未完成，不能生成报告')
        if not self.p.llm.enabled('swarm'):
            raise ValueError('未配置大模型，不能生成报告（可直接查看推演摘要与事实清单）')
        tid = self._task(sid, 'report')

        def job():
            sim['report_status'] = 'planning'
            self._save(sim)
            ctx = self._ctx(sim)
            n = [0]

            def emit(action, details):
                self.log(sid, 'report', action, details)
                if action == 'outline':
                    sim['report_status'] = 'generating'
                    self._save(sim)
                    n[0] = len(details['sections'])
                    self._progress(tid, 15, f"大纲：{len(details['sections'])} 章")
                elif action == 'section_start':
                    self._progress(tid, 15 + int(80 * details['index'] / max(n[0], 1)), f"撰写第 {details['index'] + 1}/{n[0]} 章：{details['title']}")
                elif action == 'tool':
                    self._progress(tid, self.task(tid)['progress'], f"「{details['section']}」调用工具 {details['tool']}")
            self._progress(tid, 5, '规划大纲')
            rep = AG.report(self.p.llm, ctx, emit)
            rep['facts'] = ctx['facts']
            rep['model'] = self.p.llm.cfg['model']
            rep['generated_at'] = now()
            sim.update(report=rep, report_status='completed', chat=[])
            self._save(sim)
            self._progress(tid, 100, '报告完成', 'completed')

        def guarded():
            try:
                job()
            except Exception:
                s2 = self.get(sid)
                s2['report_status'] = 'failed'
                self._save(s2)
                raise
        self._spawn(tid, guarded)
        return tid

    # ------------------------------------------------------------ Step 5：互动（访谈主体 · 追问报告）
    def interview(self, sid: str, agent_id: str, question: str, ctx=None, log=True) -> dict:
        sim = self.get(sid)
        if not sim or not sim.get('run'):
            raise ValueError('推演尚未运行')
        if not self.p.llm.enabled('swarm'):
            raise ValueError('未配置大模型，不能访谈主体')
        ctx = ctx or self._ctx(sim)
        a = next((x for x in sim['env']['agents'] if x['id'] == agent_id), None)
        if not a:
            raise KeyError(agent_id)
        rec = AN.run_tool('agent_record', dict(agent=agent_id), ctx)
        done = {x['action'] for x in sim['run']['actions'] if x['agent_id'] == agent_id}
        r = AG.interview(self.p.llm, a, rec, question, done)
        r.update(agent=agent_id, name=a['name'], question=question, record=rec)
        if log:
            self.log(sid, 'interact', '访谈', dict(agent=agent_id, question=question, answer=r['answer'][:300]))
        return r

    def chat(self, sid: str, message: str) -> dict:
        sim = self.get(sid)
        if not sim or not sim.get('report'):
            raise ValueError('请先生成报告')
        ctx = self._ctx(sim)
        hist = sim.get('chat') or []
        r = AG.chat(self.p.llm, ctx, sim['report'], hist, message)
        hist += [dict(role='user', content=message), dict(role='assistant', content=r['answer'])]
        sim['chat'] = hist[-20:]
        self._save(sim)
        self.log(sid, 'interact', '追问报告', dict(question=message, tools=[c['tool'] for c in r['tool_calls']]))
        return r

    def inject(self, sid: str, period: int, kind: str, value: float) -> dict:
        """上帝视角注入：在某期改变冲击强度或持续期（MiroFish 的「动态注入变量」），重新搭建后运行"""
        if kind not in ('magnitude', 'duration'):
            raise ValueError('只能注入 magnitude（强度）或 duration（持续期）')
        sim = self.get(sid)
        if not sim:
            raise KeyError(sid)
        inj = dict(period=int(period), kind=kind, value=float(value) if kind == 'magnitude' else int(value))
        sim.setdefault('injections', []).append(inj)
        if sim.get('env'):
            sim['env']['config']['injections'] = sim['injections']
            sim['status'] = 'ready'
        self._save(sim)
        self.log(sid, 'inject', '注入变量', inj)
        return sim
