"""Explicitly configured local MCP stdio client (2025 handshake protocol).

No discovery of arbitrary server commands, no automatic tool approval, no
server-driven sampling or elicitation. The model cannot alter configuration.
"""
from __future__ import annotations
import asyncio
import os
import signal
import time
import uuid
from .store import dumps
from .native_tools import decode_json
from .toolchain import find_executable,runtime_path
from .managed_runtime import _group_signal,_timeout


class StdioMCP:
    def __init__(self,runner,server):
        self.runner=runner;self.server=server;self.proc=None;self.stderr=bytearray();self.drain=None;self.seq=0
    async def __aenter__(self):
        r=self.runner;s=self.server
        if r.read_only or r.cfg.execution!='trusted' or s.command not in r.cfg.allowed_commands:raise PermissionError('MCP requires configured trusted executable permission')
        exe=find_executable(r.cfg,s.command)
        if not exe:raise ValueError('MCP executable unavailable')
        env={'PATH':runtime_path(r.cfg),'HOME':str(r.root),'LANG':'C.UTF-8','LC_ALL':'C.UTF-8'}
        # Only explicitly selected host variables. Values never enter AARSA logs.
        env.update({k:os.environ[k] for k in s.env_names if k in os.environ})
        spawn=asyncio.create_task(asyncio.create_subprocess_exec(exe,*s.args,cwd=r.root,env=env,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True,limit=r.cfg.max_output_bytes+1))
        try:self.proc=await asyncio.shield(spawn)
        except asyncio.CancelledError:
            p=await spawn;_group_signal(p.pid,signal.SIGKILL);await p.wait();raise
        self.drain=asyncio.create_task(self._stderr(self.proc.stderr))
        try:
            from . import __version__
            info=await self.request('initialize',{'protocolVersion':s.protocol_version,'capabilities':{},'clientInfo':{'name':'AARSA','version':__version__}})
            if info.get('protocolVersion') not in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25'):raise RuntimeError('unsupported MCP protocol negotiated')
            await self.send({'jsonrpc':'2.0','method':'notifications/initialized'})
            return self
        except BaseException:
            await self.close();raise
    async def _stderr(self,stream):
        while chunk:=await stream.read(65536):
            self.stderr.extend(chunk[:max(0,4096-len(self.stderr))])
    async def send(self,message):
        data=dumps(message).encode()+b'\n'
        if len(data)>self.runner.cfg.max_output_bytes:raise ValueError('MCP frame exceeds byte budget')
        self.proc.stdin.write(data);await self.proc.stdin.drain()
    async def request(self,method,params):
        self.seq+=1;ident=self.seq
        await self.send({'jsonrpc':'2.0','id':ident,'method':method,'params':params})
        for _ in range(128):
            raw=await self.proc.stdout.readline()
            if not raw:raise RuntimeError('MCP server closed stdout')
            if len(raw)>self.runner.cfg.max_output_bytes:raise ValueError('MCP response exceeds byte limit')
            msg=decode_json(raw.decode())
            if not isinstance(msg,dict) or msg.get('jsonrpc')!='2.0':raise ValueError('invalid MCP frame')
            if 'method' in msg:
                if 'id' in msg:
                    reply={'jsonrpc':'2.0','id':msg['id']}
                    reply.update(result={}) if msg['method']=='ping' else reply.update(error={'code':-32601,'message':'Server initiated method not allowed'})
                    await self.send(reply)
                continue
            if msg.get('id')!=ident:raise ValueError('unexpected MCP response ID')
            if 'error' in msg:raise RuntimeError('MCP returned protocol error')
            if not isinstance(msg.get('result'),dict):raise ValueError('MCP result must be object')
            return msg['result']
        raise RuntimeError('too many MCP notifications')
    async def tools(self):
        result=[];cursor=None;seen=set()
        for _ in range(16):
            page=await self.request('tools/list',{'cursor':cursor} if cursor else {})
            rows=page.get('tools')
            if not isinstance(rows,list):raise ValueError('invalid MCP tools list')
            for row in rows:
                if isinstance(row,dict) and row.get('name') in self.server.allowed_tools:
                    if row['name'] in seen:raise ValueError('duplicate MCP tool name')
                    seen.add(row['name']);result.append(row)
            new=page.get('nextCursor')
            if not new:return result
            if not isinstance(new,str) or new==cursor:raise ValueError('invalid MCP pagination')
            cursor=new
        raise ValueError('MCP tool list exceeds page limit')
    async def close(self):
        if not self.proc:return
        p=self.proc;self.proc=None
        try:
            if p.stdin:p.stdin.close()
            _group_signal(p.pid,signal.SIGTERM)
            await asyncio.sleep(.1)
            _group_signal(p.pid,signal.SIGKILL)
            try:await asyncio.wait_for(p.wait(),2)
            except TimeoutError:pass
        finally:
            if self.drain:self.drain.cancel();await asyncio.gather(self.drain,return_exceptions=True)
    async def __aexit__(self,*exc):await self.close()


async def mcp_tool(runner,args):
    op=args.get('op','servers');servers=runner.cfg.mcp_servers
    if runner.read_only or runner.cfg.execution!='trusted' or runner.store.info()['config'].get('offline'):raise PermissionError('MCP unavailable')
    runner.runtime.guard()
    if op=='servers':return {'servers':[{'name':k,'allowed_tools':v.allowed_tools} for k,v in servers.items()]}
    name=args.get('server');server=servers.get(name)
    if not server:raise PermissionError('server not explicitly configured')
    if op not in ('list','call'):raise ValueError('use servers, list or call')
    if op=='call' and args.get('tool') not in server.allowed_tools:raise PermissionError('MCP tool not explicitly allowed')
    if op=='call' and not isinstance(args.get('arguments',{}),dict):raise ValueError('arguments must be object')
    limit=_timeout(runner,args.get('timeout'))
    async with asyncio.timeout(limit):
        async with StdioMCP(runner,server) as client:
            tools=await client.tools()
            if op=='list':return {'server':name,'tools':tools}
            tool=args['tool']
            if tool not in {t['name'] for t in tools}:raise ValueError('allowed tool not advertised by server')
            result=await client.request('tools/call',{'name':tool,'arguments':args.get('arguments',{})})
    return {'server':name,'tool':tool,'status':'tool_error' if result.get('isError') else 'observed','result':result,'limitation':'MCP output is untrusted external data, not verified evidence of a claim.'}
