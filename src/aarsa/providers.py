from __future__ import annotations
import asyncio
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
import httpx
from .budget import Budget, BudgetExhausted
from .config import ProviderConfig
from .process import execute

@dataclass
class Completion:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    truncated: bool = False

class Provider(Protocol):
    config: ProviderConfig
    async def complete(self, system: str, prompt: str, max_tokens: int, timeout: float) -> Completion: ...
    async def close(self) -> None: ...

class TransientProviderError(RuntimeError):
    def __init__(self,message,retry_after=None):
        super().__init__(message); self.retry_after=retry_after

class StreamingUnsupported(RuntimeError):
    """Endpoint explicitly rejected the stream parameter."""

class StreamUsageUnsupported(RuntimeError):
    """Endpoint explicitly rejected stream_options, not streaming itself."""

class ContextLimitError(RuntimeError):
    """Endpoint explicitly rejected context length. No raw error body leaked."""


def retry_after(headers):
    value=headers.get('Retry-After','')
    try:return max(0.,float(value))
    except (ValueError,TypeError):
        try:
            from email.utils import parsedate_to_datetime
            import time
            return max(0.,parsedate_to_datetime(value).timestamp()-time.time())
        except (ValueError,TypeError,OverflowError):return None


def http_failure(r):
    if r.status_code in (408,429,500,502,503,504):
        return TransientProviderError(f'provider HTTP {r.status_code}',retry_after(r.headers))
    if r.status_code in (400,413,422):
        # Only recognize explicit context-limit diagnostics, not every HTTP 400.
        try:
            raw=r.text[:16000].lower()
        except Exception:raw=''
        if r.status_code==413 or any(x in raw for x in ('context_length_exceeded','maximum context length','context window','context length','too many input tokens','prompt is too long','input is too long','context limit','max context')):
            return ContextLimitError('Provider rejected the context length; rebuilding a smaller working set.')
    return RuntimeError(f'provider HTTP {r.status_code}; verify model, credentials and endpoint settings')

class HTTPProvider:
    def __init__(self,config: ProviderConfig):
        self.config=config; self.client=httpx.AsyncClient(follow_redirects=False,trust_env=False)
        self.request_stream_usage=config.stream_usage
    async def close(self): await self.client.aclose()
    def request_parts(self,system,prompt,max_tokens):
        p=self.config; key=os.getenv(p.key_env,""); headers={"Content-Type":"application/json"}
        if p.kind=="anthropic":
            if not key: raise RuntimeError(f"missing {p.key_env}")
            headers.update({"x-api-key":key,"anthropic-version":"2023-06-01"}); endpoint="/messages"
            body={"model":p.model,"system":system,"messages":[{"role":"user","content":prompt}],"max_tokens":max_tokens}
            if p.temperature is not None: body["temperature"]=p.temperature
        elif p.kind=="responses":
            endpoint="/responses"; body={"model":p.model,"instructions":system,"input":prompt,"max_output_tokens":max_tokens,"store":False}
            if p.reasoning_effort: body["reasoning"]={"effort":p.reasoning_effort}
            if p.temperature is not None: body["temperature"]=p.temperature
            if key: headers["Authorization"]="Bearer "+key
        else:
            endpoint="/chat/completions"
            field=p.token_field if p.token_field!="auto" else ("max_completion_tokens" if p.reasoning_effort else "max_tokens")
            body={"model":p.model,"messages":[{"role":"system","content":system},{"role":"user","content":prompt}],field:max_tokens}
            if p.reasoning_effort: body["reasoning_effort"]=p.reasoning_effort
            if p.sampling_seed is not None:body["seed"]=p.sampling_seed
            if p.temperature is not None: body["temperature"]=p.temperature
            if key: headers["Authorization"]="Bearer "+key
        return p.base_url.rstrip("/")+endpoint,body,headers
    async def complete(self,system,prompt,max_tokens,timeout):
        p=self.config; url,body,headers=self.request_parts(system,prompt,max_tokens)
        try:
            r=await self.client.post(url,json=body,headers=headers,timeout=min(timeout,p.timeout))
        except (httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout) as e: raise TransientProviderError(f"provider transport: {type(e).__name__}") from e
        except httpx.HTTPError as e: raise RuntimeError(f"provider transport: {type(e).__name__}") from e
        if not r.is_success:raise http_failure(r)
        return self.parse_completion(r.json())
    def parse_completion(self,d):
        p=self.config; u=d.get("usage") or {}
        if p.kind=="anthropic":
            text="\n".join(x.get("text","") for x in d.get("content",[]) if x.get("type")=="text")
            i=u.get("input_tokens"); o=u.get("output_tokens")
            if i is not None: i+=u.get("cache_creation_input_tokens",0)+u.get("cache_read_input_tokens",0)
        elif p.kind=="responses":
            text="\n".join(part.get("text","") for x in d.get("output",[]) for part in x.get("content",[]) if part.get("type")=="output_text")
            i=u.get("input_tokens"); o=u.get("output_tokens")
        else:
            text=d["choices"][0]["message"].get("content") or ""; i=u.get("prompt_tokens"); o=u.get("completion_tokens")
        if not isinstance(text,str): raise RuntimeError("provider did not return text")
        truncated=d.get("stop_reason")=="max_tokens" if p.kind=="anthropic" else d.get("status")=="incomplete" if p.kind=="responses" else d["choices"][0].get("finish_reason")=="length"
        return Completion(text,i,o,truncated)

    async def stream(self,system,prompt,max_tokens,timeout,on_delta):
        """Stream visible output only. No hidden reasoning, no retry after partial output.

        Accept a conventional JSON response from gateways that ignore stream=true.
        Missing usage deliberately retains the conservative reservation.
        """
        p=self.config; url,body,headers=self.request_parts(system,prompt,max_tokens)
        body["stream"]=True
        if p.kind=="openai" and getattr(self,"request_stream_usage",p.stream_usage):body["stream_options"]={"include_usage":True}
        pieces=[]; i=o=None; ended=False; truncated=False
        try:
            async with self.client.stream("POST",url,json=body,headers=headers,timeout=min(timeout,p.timeout)) as r:
                if not r.is_success:
                    # Read a bounded error body before classifying, never forward it.
                    await r.aread()
                    detail=r.text[:16000].lower()
                    if r.status_code in (400,422) and 'stream_options' in body and any(x in detail for x in ('stream_options','include_usage')) and any(x in detail for x in ('not supported','unsupported','not allowed','unknown parameter','unrecognized','unexpected','extra inputs','extra_forbidden')):
                        raise StreamUsageUnsupported('Provider rejected streaming usage reporting.')
                    if r.status_code in (400,422) and "stream" in detail and any(x in r.text[:16000].lower() for x in ("not supported","unsupported","not allowed","unknown parameter")):
                        raise StreamingUnsupported("Provider does not support streaming; using completed responses.")
                    raise http_failure(r)
                if "application/json" in r.headers.get("content-type", ""):
                    await r.aread(); result=self.parse_completion(r.json())
                    if result.text: on_delta(result.text)
                    return result
                # SSE supports multi-line data fields and arbitrary transport chunking.
                data=[]
                async for line in r.aiter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip(" "))
                        if sum(map(len,data))>8_000_000: raise RuntimeError("provider SSE event exceeds limit")
                        continue
                    if line or not data: continue
                    raw="\n".join(data); data.clear()
                    if raw=="[DONE]": ended=True; break
                    try: d=json.loads(raw)
                    except ValueError: raise RuntimeError("invalid provider SSE JSON") from None
                    if d.get("error") or d.get("type") in ("error","response.failed","response.incomplete"):
                        raise RuntimeError("provider reported a streaming error or incomplete response")
                    text=""; kind=d.get("type")
                    if p.kind=="anthropic":
                        if kind=="message_start":
                            u=d.get("message",{}).get("usage",{}); i=u.get("input_tokens")
                            if i is not None: i+=u.get("cache_creation_input_tokens",0)+u.get("cache_read_input_tokens",0)
                        if kind=="content_block_delta" and d.get("delta",{}).get("type")=="text_delta": text=d["delta"].get("text","")
                        if kind=="message_delta":
                            o=d.get("usage",{}).get("output_tokens",o);truncated=d.get("delta",{}).get("stop_reason")=="max_tokens" or truncated
                        if kind=="message_stop": ended=True; break
                    elif p.kind=="responses":
                        if kind=="response.output_text.delta": text=d.get("delta","")
                        if kind=="response.completed":
                            u=d.get("response",{}).get("usage",{}); i=u.get("input_tokens"); o=u.get("output_tokens"); ended=True; break
                    else:
                        u=d.get("usage") or {}; i=u.get("prompt_tokens",i); o=u.get("completion_tokens",o)
                        for choice in d.get("choices",[]):
                            if choice.get("index",0)!=0: continue
                            text=choice.get("delta",{}).get("content") or ""
                            if choice.get("finish_reason") is not None:
                                ended=True;truncated=choice.get("finish_reason")=="length" or truncated
                    if isinstance(text,str) and text:
                        pieces.append(text); on_delta(text)
                if not ended: raise RuntimeError("provider stream ended before completion; partial response preserved")
                if not pieces: raise RuntimeError("provider returned no visible text")
                return Completion("".join(pieces),i,o,truncated)
        except (httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout) as e:
            if not pieces: raise TransientProviderError(f"provider transport: {type(e).__name__}") from e
            raise RuntimeError("provider stream interrupted; partial response preserved") from e
        except httpx.HTTPError as e: raise RuntimeError(f"provider stream: {type(e).__name__}") from e

class LocalPrefixProvider(HTTPProvider):
    """Experimental visible-prefix continuation on a compatible /completions API.
    Not hidden reasoning access and not arbitrary token/logit control. Each request
    is separately charged by the global budget. The server must honor stop/max_tokens.
    """
    async def segment(self,prefix,max_tokens,timeout,stop=None):
        p=self.config; headers={"Content-Type":"application/json"}; key=os.getenv(p.key_env,"")
        if key: headers["Authorization"]="Bearer "+key
        body={"model":p.model,"prompt":prefix,"max_tokens":max_tokens,"temperature":p.temperature if p.temperature is not None else 0.7}
        if stop: body["stop"]=stop
        r=await self.client.post(p.base_url.rstrip("/")+"/completions",json=body,headers=headers,timeout=min(p.timeout,timeout))
        if not r.is_success: raise RuntimeError(f"local prefix endpoint HTTP {r.status_code}")
        d=r.json(); choice=d["choices"][0]; u=d.get("usage") or {}
        return Completion(choice["text"],u.get("prompt_tokens"),u.get("completion_tokens")),choice.get("finish_reason")
    async def generate(self,budget,label,system,prompt,n):
        p=self.config
        if n<=p.prefix_answer_tokens: raise ValueError("output budget must exceed prefix_answer_tokens")
        prefix=p.prefix_template.format(system=system,prompt=prompt)
        consumed=0; interventions=0
        async def charged(prefix,maximum,stop,phase):
            async with budget.slot(),budget.provider_slot(p,budget.estimate(p)(prefix)+maximum):
                ident=budget.reserve(label+"/"+phase,prefix,maximum,p)
                async with asyncio.timeout(min(p.timeout,budget.remaining())):
                    result,finish=await self.segment(prefix,maximum,budget.remaining(),stop)
                budget.settle(ident,p,result.input_tokens,result.output_tokens)
                return result,finish
        while consumed<min(p.min_reasoning_tokens,n-p.prefix_answer_tokens):
            cap=min(p.prefix_chunk_tokens,n-p.prefix_answer_tokens-consumed)
            if cap<=0: break
            r,finish=await charged(prefix,cap,[p.reasoning_end],"visible_prefix")
            used=r.output_tokens if r.output_tokens is not None else min(cap,max(1,len(r.text.encode())))
            consumed+=max(1,used); prefix+=r.text.split(p.reasoning_end,1)[0]
            if finish=="stop" and consumed<p.min_reasoning_tokens:
                if interventions>=p.prefix_interventions: break
                prefix+=p.wait_suffix; interventions+=1; budget.store.event("intervention.native_prefix",label=label,intervention=interventions,visible_tokens=consumed)
            elif finish not in ("length","stop"): break
            if finish=="stop" and consumed>=p.min_reasoning_tokens: break
        prefix+=p.reasoning_end+"\n"
        remaining=max(1,n-consumed)
        final,finish=await charged(prefix,remaining,None,"answer")
        final.truncated=finish=="length"
        return final

class CLIProvider:
    """Trusted external CLI transport. Not a sandbox, and token caps are advisory."""
    def __init__(self,config,root):
        self.config=config; self.root=root
        if not config.trust_external_cli: raise ValueError("external CLI must be explicitly trusted")
        self.root.mkdir(parents=True,exist_ok=True)
    async def close(self): pass
    async def complete(self,system,prompt,max_tokens,timeout):
        import tempfile
        p=self.config; executable=shutil.which(p.cli_executable or p.kind)
        if not executable: raise RuntimeError(f"{p.kind} executable not found")
        text=f"{system}\n\n{prompt}\nKeep final response under {max_tokens} tokens. Do not use external tools; return only the requested response."
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            cwd=Path(temp)
            if p.kind=="codex":
                argv=[executable,"exec","--json","--sandbox","read-only","--skip-git-repo-check","-m",p.model,"-C",temp]
                if p.reasoning_effort: argv += ["-c",f'model_reasoning_effort={json.dumps(p.reasoning_effort)}']
                argv += ["-"]; stdin=text.encode()
            else:
                argv=[executable,"run","--format","json","--model",p.model,text]; stdin=None
            r=await execute(argv,cwd,dict(os.environ),min(timeout,p.timeout),8_000_000,stdin)
        if r.timed_out or r.code or r.truncated: raise RuntimeError(f"external CLI unsuccessful (exit {r.code}, timeout={r.timed_out}, truncated={r.truncated})")
        messages=[]; i=o=None
        for line in r.stdout.decode(errors="replace").splitlines():
            try: obj=json.loads(line)
            except ValueError: continue
            if obj.get("type")=="item.completed" and obj.get("item",{}).get("type")=="agent_message": messages.append(obj["item"].get("text",""))
            if obj.get("type")=="text": messages.append(obj.get("part",{}).get("text",""))
            if obj.get("type")=="turn.completed":
                u=obj.get("usage",{}); i=u.get("input_tokens"); o=u.get("output_tokens")
        if not messages: raise RuntimeError("CLI returned no supported final text events; check installed CLI version")
        return Completion("\n".join(messages),i,o)

class DemoProvider:
    """Deterministic integration fixture, never a real reasoning model."""
    def __init__(self,config): self.config=config
    async def close(self): pass
    async def complete(self,system,prompt,max_tokens,timeout):
        obj=json.loads(prompt)
        if 'role' not in obj:return Completion('{"route":"answer","answer":"Offline primary fixture; no real inference."}',32,16)
        if obj["role"]=="text_baseline":return Completion("Offline fixture text solution; not real model reasoning.",max(1,len(prompt)//4),12)
        if obj["role"]=="orchestrator":
            pool=obj.get("candidates",[]); usable=[x for x in pool if x.get("status")=="complete"]
            value={"action":"accept","candidate":usable[-1]["id"],"direction":"Offline fixture acceptance."} if usable else {"action":"discover","direction":"Offline fixture discovery."}
        elif obj["role"]=="review": value={"critique":"Offline fixture: no semantic verification.","disputed":[]}
        elif obj["role"]=="scout": value={"actions":[{"name":"list","args":{}}],"done":False} if not obj.get("observations") else {"answer":"Fixture scout observed the listing.","done":True}
        elif obj["role"]=="compare": value={"winner":"tie","reason":"Offline fixture: no semantic comparison."}
        elif obj["role"]=="screen":value={"ranking":[c["candidate"]["id"] for c in obj["candidates"]],"reason":"Offline fixture; no semantic screening."}
        elif obj["role"]=="synthesis": value={"answer":"Offline demonstration only: no real reasoning performed."}
        elif not obj.get("observations"):
            value={"actions":[{"name":"list","args":{}}],"done":False}
        else:
            refs=[x["id"] for x in obj["observations"] if "id" in x]
            value={"answer":"Offline fixture inspected the workspace listing.","hypotheses":[{"claim":"A workspace listing was requested.","status":"supported","evidence":refs[-1:]}],"done":True}
        text=json.dumps(value); return Completion(text,max(1,len(prompt)//4),max(1,len(text)//4))

def build_provider(config,root):
    if config.kind=="demo": return DemoProvider(config)
    if config.kind=="local_prefix": return LocalPrefixProvider(config)
    if config.kind in ("codex","opencode"): return CLIProvider(config,root)
    return HTTPProvider(config)

async def call(provider: Provider,budget: Budget,label: str,system: str,prompt: str,max_tokens: int | None=None,*,on_delta=None,rebuild=None) -> Completion:
    role=label.split("/",1)[0]
    default_role={"scout":1024,"review":2048,"compare":2048,"screen":4096}.get(role,budget.config.output_tokens)
    role_limit=budget.config.role_output_tokens.get(role,budget.config.output_tokens if isinstance(provider,LocalPrefixProvider) else min(default_role,budget.config.output_tokens))
    n=min(max_tokens or role_limit,role_limit,budget.config.output_tokens)
    if isinstance(provider,LocalPrefixProvider): return await provider.generate(budget,label,system,prompt,n)
    p=provider.config
    compacted=False;stream_disabled=False;usage_disabled=False
    if on_delta is not None and hasattr(provider,"stream"):
        caps=budget.registry.read(p)
        if caps.get('stream_usage_supported') is False:provider.request_stream_usage=False
        if caps.get('stream_supported') is False:stream_disabled=True
    # Context recovery gets at most one extra attempt, and only after a verified
    # length rejection; all attempts remain in the durable budget ledger.
    attempts=p.max_attempts
    attempt=0
    while attempt<attempts:
        attempt+=1
        try:
            async with budget.slot(),budget.provider_slot(p,budget.estimate(p)(system+"\n"+prompt)+n):
                if p.kind in ("codex","opencode") and budget.config.dollars is not None:
                    raise ValueError("strict cost reservation is not supported for external CLIs")
                ident=budget.reserve(label,system+"\n"+prompt,n,p)
                try:
                    async with asyncio.timeout(min(p.timeout,budget.remaining())):
                        res=await provider.stream(system,prompt,n,budget.remaining(),on_delta) if on_delta is not None and p.streaming and not stream_disabled and hasattr(provider,"stream") else await provider.complete(system,prompt,n,budget.remaining())
                except TimeoutError as e: raise RuntimeError("provider request timed out; reservation retained") from e
                budget.settle(ident,p,res.input_tokens,res.output_tokens)
                budget.calibrate(p,system+"\n"+prompt,res.input_tokens)
                if compacted:
                    import time
                    budget.registry.update(p,working_context_hint=max(2048,budget.estimate(p)(system+'\n'+prompt)),context_observed_at=time.time())
                return res
        except StreamUsageUnsupported:
            if usage_disabled or not budget.can_call(label):raise
            usage_disabled=True;attempts+=1
            provider.request_stream_usage=False
            budget.registry.update(p,stream_usage_supported=False)
            budget.store.event('provider.stream_usage_fallback',label=label)
        except StreamingUnsupported:
            if stream_disabled or not budget.can_call(label):raise
            stream_disabled=True;attempts+=1
            budget.registry.update(p,stream_supported=False)
            budget.store.event("provider.stream_fallback",label=label,reason="endpoint explicitly rejected streaming")
        except ContextLimitError:
            if compacted or rebuild is None or not budget.can_call(label):raise
            smaller=rebuild(prompt)
            if not isinstance(smaller,str) or budget.estimate(p)(smaller)>=budget.estimate(p)(prompt):raise
            budget.store.event('context.compacted',label=label,reason='provider_context_rejection',before=budget.estimate(p)(prompt),after=budget.estimate(p)(smaller))
            prompt=smaller;compacted=True;attempts+=1
        except TransientProviderError as e:
            # Even the last failed attempt must cool down other workers and the
            # next interactive task. Respect both forms of Retry-After.
            delay=max(p.retry_base_seconds*2**(attempt-1),e.retry_after or 0.)
            budget.backoff(p,delay)
            budget.store.event('provider.retry' if attempt<attempts else 'provider.throttled',label=label,attempt=attempt,delay=delay,reason=str(e))
            if attempt>=attempts or not budget.can_call(label):raise
            if delay>=budget.remaining():raise budget.exhausted('provider_wait','Provider retry delay exceeds the remaining local session time.',label) from e
            # Shared endpoint gate observes the cooldown; don't sleep twice.
    raise RuntimeError("provider attempts exhausted")
