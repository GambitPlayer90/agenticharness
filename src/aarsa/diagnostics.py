from __future__ import annotations
import asyncio
import os
from urllib.parse import urlsplit
from .providers import HTTPProvider
from .config import ProviderConfig

async def probe(provider: ProviderConfig):
    """Explicit small completion, not a hidden health-check or a model-list assumption."""
    if provider.kind=='demo':return 'Offline fixture; no live endpoint to test.'
    if provider.kind not in ('openai','responses','anthropic'):return 'Connection testing is available for HTTP API providers.'
    if not provider.model:return 'No model configured.'
    if not os.getenv(provider.key_env) and urlsplit(provider.base_url).hostname not in ('localhost','127.0.0.1','::1'):
        return 'API key missing. Open /provider and enter the key again.'
    p=HTTPProvider(provider)
    try:
        async with asyncio.timeout(min(20.,provider.timeout)):
            r=await p.complete('This is a connectivity check. Respond with OK.','OK?',256,20.)
        if not r.text.strip():return 'Endpoint responded, but the model returned no visible text.'
        return 'Connected: model returned visible output.'
    except Exception as e:
        # Do not display response bodies, credentials or provider-generated text.
        msg=str(e)
        for code,note in [('401','Authentication failed; re-enter API key.'),('403','Provider denied access to this model or endpoint.'),('404','Endpoint or model not found; check the base URL and exact model ID.'),('429','Provider rate limit or quota reached.'),('400','Provider rejected the request; check model ID and advanced API settings.'),('503','Provider temporarily unavailable.')]:
            if f'HTTP {code}' in msg:return note
        if isinstance(e,TimeoutError):return 'Connection timed out.'
        if 'provider transport:' in msg:return 'Connection failed: '+msg.partition(':')[2].strip()
        return 'Connection test failed ('+type(e).__name__+'). Check endpoint, network and model.'
    finally:await p.close()

async def models(provider):
    if provider.kind not in ('openai','responses'):return []
    import httpx
    headers={};key=os.getenv(provider.key_env)
    if key:headers['Authorization']='Bearer '+key
    try:
        async with httpx.AsyncClient(follow_redirects=False,trust_env=False,timeout=10) as client:
            r=await client.get(provider.base_url.rstrip('/')+'/models',headers=headers)
            if not r.is_success:return []
            return sorted({x['id'] for x in r.json().get('data',[]) if isinstance(x,dict) and isinstance(x.get('id'),str)})[:2000]
    except (httpx.HTTPError,ValueError,TypeError):return []

async def probe_tools(provider,home,*,factory=HTTPProvider):
    """One bounded synthetic native-call probe. No tool execution or private data."""
    import json
    from .native_tools import NativeTools,NativeToolsUnsupported,NativeProtocolError
    from .capabilities import CapabilityRegistry
    if provider.kind!='openai':return 'Native tool probe requires an OpenAI-compatible Chat Completions endpoint; structured protocol remains available.'
    if not provider.model:return 'No model configured.'
    p=factory(provider);registry=CapabilityRegistry(home)
    packet={'messages':[{'role':'user','content':'Call the diagnostic_echo function with value ping. Do not answer with prose.'}],'tools':[{'type':'function','function':{'name':'diagnostic_echo','description':'Synthetic compatibility check. No execution.','parameters':{'type':'object','properties':{'value':{'type':'string'}},'required':['value'],'additionalProperties':False}}}]}
    try:
        async with asyncio.timeout(min(20.,provider.timeout)):
            r=await NativeTools(p).complete('This is a synthetic API compatibility check. Use the supplied tool.',json.dumps(packet),256,20.)
        data=json.loads(r.text)
        if not r.truncated and data.get('actions')==[{'name':'diagnostic_echo','args':{'value':'ping'}}]:
            registry.update(provider,native_tools_supported=True,tool_probe='valid_call',tool_probe_usage=r.input_tokens is not None and r.output_tokens is not None)
            return 'Native tools: valid function call returned (not executed). Usage '+('reported.' if r.input_tokens is not None and r.output_tokens is not None else 'not reported.')
        registry.update(provider,tool_probe='inconclusive')
        return 'Native tools: endpoint responded but did not produce the requested call. Inconclusive; try structured mode.'
    except NativeToolsUnsupported:
        registry.update(provider,native_tools_supported=False,tool_probe='unsupported')
        return 'Native tools explicitly rejected. Auto mode will use structured compatibility.'
    except NativeProtocolError:
        registry.update(provider,tool_probe='malformed')
        return 'Native tools: malformed response. Auto mode can fall back for this session.'
    except Exception as exc:return 'Tool diagnostic failed ('+type(exc).__name__+'). Check connection/model.'
    finally:await p.close()


def web_status(cfg):
    t=cfg.tools
    if cfg.offline or not t.web_enabled:return 'Web: disabled'
    fetch='Direct public URL fetching: '+('enabled (no search key needed)' if t.web_fetch_enabled else 'disabled')
    if t.web_search_provider=='disabled':search='Search: not configured. /web-config brave or /web-config searxng URL'
    elif t.web_search_provider=='brave':search='Search: Brave · '+('credential set' if os.getenv(t.web_search_key_env) else 'credential missing: '+t.web_search_key_env)
    else:search='Search: SearXNG · configured (connectivity untested)'
    return fetch+'\n'+search
