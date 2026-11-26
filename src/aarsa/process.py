"""Bounded subprocess execution. Linux process groups; sandbox mode adds PID isolation."""
from __future__ import annotations
import asyncio
import os
import signal
from dataclasses import dataclass
from pathlib import Path

@dataclass
class ProcessResult:
    code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    truncated: bool = False

async def execute(argv: list[str], cwd: Path, env: dict[str,str], timeout: float, limit: int, stdin: bytes | None = None, *, on_output=None) -> ProcessResult:
    spawn=asyncio.create_task(asyncio.create_subprocess_exec(*argv,cwd=cwd,env=env,stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True))
    try: proc=await asyncio.shield(spawn)
    except asyncio.CancelledError:
        # A cancellation while spawn is in-flight must not orphan the child.
        try:
            proc=await spawn
            try: os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            await proc.communicate()
        finally: raise
    out=bytearray(); err=bytearray(); truncated=False
    async def drain(stream, buf, name):
        nonlocal truncated
        while chunk := await stream.read(65536):
            space=max(0,limit-len(buf)); buf.extend(chunk[:space]); truncated |= len(chunk)>space
            if on_output is not None:
                on_output(name,chunk)
    async def feed():
        if stdin is not None:
            try: proc.stdin.write(stdin); await proc.stdin.drain()
            except (BrokenPipeError,ConnectionResetError): pass
            finally: proc.stdin.close()
    readers=[asyncio.create_task(drain(proc.stdout,out,"stdout")),asyncio.create_task(drain(proc.stderr,err,"stderr")),asyncio.create_task(feed())]
    async def kill():
        # Kill the group even if the leader already exited (descendant may hold a pipe).
        try: os.killpg(proc.pid,signal.SIGTERM)
        except ProcessLookupError: pass
        await asyncio.sleep(.15)
        try: os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        try: await asyncio.wait_for(proc.wait(),2)
        except TimeoutError: pass
        for task in readers:
            if not task.done(): task.cancel()
        await asyncio.gather(*readers,return_exceptions=True)
    timed_out=False
    try:
        async with asyncio.timeout(timeout):
            await proc.wait(); await asyncio.gather(*readers)
    except TimeoutError:
        timed_out=True
    finally:
        # Also reap surviving same-group children after normal completion.
        cleanup=asyncio.create_task(kill())
        try: await asyncio.shield(cleanup)
        except asyncio.CancelledError: await cleanup; raise
    return ProcessResult(proc.returncode if proc.returncode is not None else -1,bytes(out),bytes(err),timed_out,truncated)
