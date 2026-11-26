"""Checkout-owned background commands and persistent PTY sessions.

No job outlives its owning trajectory. All observations are durable, not
untrusted model state. Trusted mode is deliberately not a sandbox.
"""
from __future__ import annotations
import asyncio
import errno
import os
import signal
import struct
import sys
import termios
import fcntl
import time
import uuid
from pathlib import Path
from .store import dumps
from .toolchain import find_executable, runtime_path


def _timeout(runner, requested=None):
    if requested is not None and (type(requested) not in (int, float) or not 0 < requested <= runner.cfg.timeout):
        raise ValueError('timeout must be positive and within tools.timeout')
    limit = min(runner.cfg.timeout, runner.budget.remaining(), requested or runner.cfg.timeout)
    if limit <= 0:
        raise TimeoutError('session time exhausted')
    return limit


def _group_signal(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass


def _session_signal(sid, sig):
    """PTY job control creates multiple process groups within one session.
    Snapshot matching Linux session IDs as well as the leader's group. This
    cannot contain an explicitly detached setsid() child in trusted mode.
    """
    _group_signal(sid, sig)
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            if int(fields[3]) == sid:
                os.kill(int(path.parent.name), sig)
        except (OSError, ValueError, IndexError):
            continue


class PTYSession:
    def __init__(self, runner, ident, limit):
        self.runner, self.id, self.limit = runner, ident, limit
        self.proc = None
        self.master = None
        self.buffer = bytearray()
        self.total = 0
        self.truncated = False
        self.task = None
        self.changed = asyncio.Event()
        self.reason = 'running'
        self.closed = False
        self.closing = False
        self.started = time.time()
        self.before = runner.workspace.state_hash(runner.root)

    async def start(self, cwd, rows, cols):
        r = self.runner
        if r.read_only or r.cfg.execution != 'trusted' or 'bash' not in r.cfg.allowed_commands:
            raise PermissionError('persistent PTY requires explicitly authorized trusted Bash')
        exe = find_executable(r.cfg, 'bash')
        directory = r.path(cwd)
        if not exe or not directory.is_dir():
            raise ValueError('Bash or directory unavailable')
        if type(rows) is not int or type(cols) is not int or not 1 <= rows <= 300 or not 1 <= cols <= 500:
            raise ValueError('invalid terminal dimensions')
        master, slave = os.openpty()
        self.master = master
        os.set_blocking(master, False)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
        env = {'PATH':runtime_path(r.cfg),'HOME':str(r.root),'LANG':'C.UTF-8','LC_ALL':'C.UTF-8','TERM':'xterm-256color','PS1':'aarsa$ ','HISTFILE':'/dev/null'}
        # A fresh session with a controlling terminal, without unsafe preexec_fn.
        shim = 'import os,sys,fcntl,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execv(sys.argv[1],sys.argv[1:])'
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(sys.executable, '-c', shim, exe, '--noprofile','--norc','-i', cwd=directory, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True))
        try:
            self.proc = await asyncio.shield(spawn)
        except BaseException:
            try:
                proc = await spawn
                _session_signal(proc.pid, signal.SIGKILL)
                await proc.wait()
            finally:
                os.close(master); self.master = None
            raise
        finally:
            os.close(slave)
        asyncio.get_running_loop().add_reader(master, self._drain)
        self.task = asyncio.create_task(self._monitor())
        return self.status()

    def _drain(self):
        if self.master is None:
            return
        try:
            chunk = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError as exc:
            if exc.errno != errno.EIO:
                self.reason = 'read_error'
            chunk = b''
        if not chunk:
            asyncio.get_running_loop().remove_reader(self.master)
            self.changed.set()
            return
        self.total += len(chunk)
        limit = self.runner.cfg.max_output_bytes
        self.buffer.extend(chunk[:max(0, limit-len(self.buffer))])
        self.truncated = self.total > len(self.buffer)
        self.changed.set()

    async def _monitor(self):
        try:
            await asyncio.wait_for(self.proc.wait(), self.limit)
            if self.reason == 'running': self.reason = 'exited'
        except TimeoutError:
            self.reason = 'timeout'
        finally:
            await self._finalize()

    async def _finalize(self):
        if self.closed or self.closing: return
        self.closing = True
        if self.proc:
            _session_signal(self.proc.pid, signal.SIGTERM)
            await asyncio.sleep(.1)
            _session_signal(self.proc.pid, signal.SIGKILL)
            try: await asyncio.wait_for(self.proc.wait(), 2)
            except TimeoutError: self.reason = 'termination_unconfirmed'
        self._drain()
        if self.master is not None:
            asyncio.get_running_loop().remove_reader(self.master)
            os.close(self.master); self.master = None
        r = self.runner
        meta = {'exit_code':self.proc.returncode if self.proc else None,'truncated':self.truncated,'status':self.reason,'state_before':self.before}
        try: meta['state_after'] = r.workspace.state_hash(r.root)
        except Exception as e: meta['state_error'] = type(e).__name__
        rec = r.observe('terminal_transcript',self.id,bytes(self.buffer),**meta)
        r.runtime.update(self.id,status=self.reason,evidence=rec['id'],bytes=self.total,truncated=self.truncated,exit_code=meta['exit_code'])
        self.closed = True
        self.changed.set()

    def status(self, offset=0, length=16000):
        if type(offset) is not int or offset < 0 or offset>len(self.buffer) or type(length) is not int or not 1 <= length <= 64000:
            raise ValueError('invalid output page')
        return {'id':self.id,'status':self.reason,'offset':offset,'next_offset':min(len(self.buffer),offset+length),'captured_bytes':len(self.buffer),'total_bytes':self.total,'truncated':self.truncated,'output':bytes(self.buffer[offset:offset+length]).decode(errors='replace')}

    async def send(self, data):
        if self.closed or self.closing or self.reason != 'running' or self.master is None: raise RuntimeError('terminal not running')
        if not isinstance(data,str) or len(data.encode()) > 16384:raise ValueError('terminal input too large')
        view = memoryview(data.encode())
        async with asyncio.timeout(min(3,self.runner.budget.remaining())):
            while view:
                try: n = os.write(self.master, view); view = view[n:]
                except BlockingIOError: await asyncio.sleep(.01)
        return self.status(max(0,len(self.buffer)-4000))

    async def close(self):
        if self.task and not self.task.done():
            if self.closing:
                await self.task;return
            if self.reason == 'running': self.reason = 'closed'
            _session_signal(self.proc.pid, signal.SIGTERM)
            try: await asyncio.wait_for(asyncio.shield(self.task), 2)
            except TimeoutError:
                _session_signal(self.proc.pid, signal.SIGKILL)
                await self.task
        elif self.task:
            await self.task


class ManagedRuntime:
    def __init__(self, runner):
        self.runner = runner
        self.key = 'v61/jobs/'+runner.worker
        self.tasks = {}
        self.terminals = {}
        self.owner_task = None

    def records(self):return self.runner.store.meta(self.key,[])
    def update(self, ident, **fields):
        rows=self.records()
        for row in rows:
            if row['id']==ident: row.update(fields); break
        else: rows.append({'id':ident,**fields})
        self.runner.store.set_meta(self.key,rows)
        self.runner.store.event('runtime.job',worker=self.runner.worker,id=ident,**{k:v for k,v in fields.items() if k in ('status','kind','evidence')})
    def busy(self):
        return any(not x.done() for x in self.tasks.values()) or any(not x.closed for x in self.terminals.values())
    def guard(self):
        if self.busy() and asyncio.current_task() is not self.owner_task:
            raise RuntimeError('checkout has an active managed job/terminal; wait or close before another mutation or command')

    async def run_job(self, ident, args):
        self.owner_task = asyncio.current_task()
        r=self.runner
        try:
            if args.get('kind','command')=='experiment':
                from .experiments import campaign
                result=await campaign(r,args['experiment'])
                self.update(ident,status='finished',campaign=result['id'],result=result['status'],evidence=result.get('command'))
            else:
                record=await r.run(args['argv'],args.get('cwd','.'),timeout=args.get('timeout'))
                self.update(ident,status='finished',evidence=record['id'],exit_code=record['meta']['exit_code'],timed_out=record['meta']['timed_out'])
        except asyncio.CancelledError:
            self.update(ident,status='cancelled');raise
        except Exception as e:
            self.update(ident,status='error',error=f'{type(e).__name__}: {str(e)[:300]}')
        finally:
            self.owner_task=None

    async def action(self,args):
        r=self.runner;op=args.get('op','list');ident=args.get('id')
        if r.read_only or r.cfg.execution=='disabled':raise PermissionError('managed execution disabled')
        if op=='list':return {'jobs':self.records()[-100:]}
        if op in ('start','pty_open'):
            self.guard();limit=_timeout(r,args.get('timeout'));ident=uuid.uuid4().hex
            if len(self.records())>=256:raise ValueError('managed job record limit reached')
            if op=='pty_open':
                self.update(ident,status='running',kind='pty',started=time.time())
                p=PTYSession(r,ident,limit);self.terminals[ident]=p
                try:return await p.start(args.get('cwd','.'),args.get('rows',24),args.get('cols',100))
                except BaseException:
                    p.closed=True;p.reason='error';self.update(ident,status='error');raise
            kind=args.get('kind','command')
            if kind not in ('command','experiment'):raise ValueError('unsupported job kind')
            if kind=='command' and not isinstance(args.get('argv'),list):raise ValueError('argv required')
            if kind=='experiment' and (not isinstance(args.get('experiment'),dict) or args['experiment'].get('op','run') not in ('run','replay','run_plan')):raise ValueError('experiment run/replay/run_plan required')
            args=dict(args);args['timeout']=limit
            if kind=='experiment':
                args['experiment']=dict(args['experiment']);args['experiment'].setdefault('timeout',limit)
            self.update(ident,status='running',kind=kind,started=time.time(),argv=args.get('argv'),tool=(args.get('experiment') or {}).get('tool'))
            self.tasks[ident]=asyncio.create_task(self.run_job(ident,args));return {'id':ident,'status':'running'}
        if op.startswith('pty_'):
            p=self.terminals.get(ident)
            if not p:raise ValueError('unknown terminal in this trajectory')
            if op=='pty_send':return await p.send(args['text'])
            if op=='pty_poll':return p.status(args.get('offset',0),args.get('length',16000))
            if op=='pty_resize':
                rows,cols=args['rows'],args['cols']
                if p.closed or type(rows) is not int or type(cols) is not int or not 1<=rows<=300 or not 1<=cols<=500:raise ValueError('invalid resize')
                fcntl.ioctl(p.master,termios.TIOCSWINSZ,struct.pack('HHHH',rows,cols,0,0));return p.status()
            if op=='pty_close':await p.close();return p.status()
            raise ValueError('invalid PTY operation')
        row=next((x for x in self.records() if x['id']==ident),None)
        if row is None:raise ValueError('unknown job in this trajectory')
        task=self.tasks.get(ident)
        if op=='cancel' and task and not task.done():
            task.cancel();await asyncio.gather(task,return_exceptions=True)
            if next(x for x in self.records() if x['id']==ident)['status']=='running':self.update(ident,status='cancelled')
        elif op=='wait' and task and not task.done():
            wait=args.get('seconds',1)
            if type(wait) not in (float,int) or not 0<wait<=30:raise ValueError('wait seconds must be in (0,30]')
            await asyncio.wait([task],timeout=min(wait,r.budget.remaining()))
        elif op=='cancel' and ident in self.terminals:
            await self.terminals[ident].close()
        elif op not in ('poll','wait','cancel'):raise ValueError('invalid job operation')
        return next(x for x in self.records() if x['id']==ident)

    async def close(self):
        for task in self.tasks.values():
            if not task.done():task.cancel()
        if self.tasks:await asyncio.gather(*self.tasks.values(),return_exceptions=True)
        for ident,task in self.tasks.items():
            if task.cancelled() and any(x['id']==ident and x['status']=='running' for x in self.records()):self.update(ident,status='cancelled')
        for p in self.terminals.values():await p.close()


async def runtime_tool(runner,args):return await runner.runtime.action(args)
