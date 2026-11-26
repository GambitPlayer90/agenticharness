"""OpenAI-compatible function transport for the primary agent.

Native requests use the same charged call() path as structured requests. No tool
is executed here. The dispatcher validates every decoded action separately.
"""
from __future__ import annotations
import json
import httpx
from .providers import Completion, http_failure, TransientProviderError

class NativeToolsUnsupported(RuntimeError): pass
class NativeProtocolError(ValueError): pass

def checked_response(fn):
    """Classify malformed responses without catching transport or budget failures."""
    from functools import wraps
    @wraps(fn)
    async def wrapped(*args,**kwargs):
        try:return await fn(*args,**kwargs)
        except (ValueError,KeyError,IndexError,TypeError,AttributeError) as exc:
            raise NativeProtocolError("Malformed native response; no invocation executed") from exc
    return wrapped


def decode_json(text):
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError('Duplicate JSON key: '+k)
            result[k]=v
        return result
    return json.loads(text,object_pairs_hook=unique,parse_constant=lambda v: (_ for _ in ()).throw(ValueError('Invalid JSON constant')))


class NativeTools:
    def __init__(self,backend):self.backend=backend;self.config=backend.config
    @checked_response
    async def complete(self,system,prompt,max_tokens,timeout):
        packet=decode_json(prompt);url,body,headers=self.backend.request_parts(system,'',max_tokens)
        body['messages']=[{'role':'system','content':system},*packet['messages']]
        body['tools']=packet['tools'];body['tool_choice']='auto'
        try:r=await self.backend.client.post(url,json=body,headers=headers,timeout=min(timeout,self.config.timeout))
        except (httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout) as exc:raise TransientProviderError('Provider connection failed: '+type(exc).__name__) from exc
        except httpx.HTTPError as exc:raise RuntimeError('Provider transport: '+type(exc).__name__) from exc
        if not r.is_success:
            detail=r.text[:16000].lower()
            if r.status_code in (400,404,422) and any(k in detail for k in ('tool_choice','function calling','function_call','tool calls','tool_calls','tools','tool use')) and any(k in detail for k in ('unsupported','not support','unknown','not allowed','unrecognized','unexpected','extra inputs','not available','extra_forbidden')):
                raise NativeToolsUnsupported('Gateway rejected native function calling.')
            raise http_failure(r)
        data=r.json();choice=data['choices'][0];msg=choice['message'];usage=data.get('usage') or {}
        text=msg.get('content') or '';calls=msg.get('tool_calls') or []
        if not isinstance(text,str) or not isinstance(calls,list) or len(calls)>16:raise ValueError('Invalid native model response')
        if choice.get('finish_reason')=='length':return Completion(json.dumps({'answer':text,'actions':[],'done':False}),usage.get('prompt_tokens'),usage.get('completion_tokens'),True)
        if calls and choice.get('finish_reason') not in ('tool_calls','function_call','stop'):raise ValueError('Native calls missing terminal finish reason')
        actions=[];normalized=[];seen=set()
        for t in calls:
            ident=t.get('id');f=t.get('function') or {};name=f.get('name');arguments=f.get('arguments')
            if t.get('type','function')!='function' or not isinstance(ident,str) or not ident or len(ident)>200 or ident in seen or not isinstance(name,str) or not isinstance(arguments,str) or len(arguments)>100000:raise ValueError('Invalid native tool envelope')
            seen.add(ident);args=decode_json(arguments)
            if not isinstance(args,dict):raise ValueError('Tool arguments must be an object')
            actions.append({'name':name,'args':args});normalized.append({'id':ident,'type':'function','function':{'name':name,'arguments':arguments}})
        result={'answer':text,'actions':actions,'done':not actions,'native_calls':normalized}
        return Completion(json.dumps(result,ensure_ascii=False),usage.get('prompt_tokens'),usage.get('completion_tokens'),choice.get('finish_reason')=='length')

    @checked_response
    async def stream(self,system,prompt,max_tokens,timeout,on_delta):
        """Assemble visible content and complete native call arguments from SSE.

        No incomplete or malformed invocation is returned to the dispatcher.
        A gateway ignoring streaming can return the standard JSON response.
        """
        from .providers import StreamUsageUnsupported,StreamingUnsupported
        packet=decode_json(prompt);url,body,headers=self.backend.request_parts(system,'',max_tokens)
        body['messages']=[{'role':'system','content':system},*packet['messages']]
        body.update(tools=packet['tools'],tool_choice='auto',stream=True)
        if getattr(self,'request_stream_usage',self.config.stream_usage):body['stream_options']={'include_usage':True}
        text=[];calls={};usage={};ended=False;finish=None;size=0
        def assemble():
            if finish=='length':return Completion(json.dumps({'answer':''.join(text),'actions':[],'done':False}),usage.get('prompt_tokens'),usage.get('completion_tokens'),True)
            if calls and finish not in ('tool_calls','function_call','stop'):raise ValueError('Native calls missing terminal finish reason')
            actions=[];normalized=[];seen=set()
            for _,c in sorted(calls.items()):
                ident=c['id'];name=c['name'];args=c['arguments']
                if not ident or len(ident)>200 or ident in seen or not name:raise ValueError('Incomplete native tool invocation')
                seen.add(ident);obj=decode_json(args)
                if not isinstance(obj,dict):raise ValueError('Native tool arguments are not an object')
                actions.append({'name':name,'args':obj});normalized.append({'id':ident,'type':'function','function':{'name':name,'arguments':args}})
            return Completion(json.dumps({'answer':''.join(text),'actions':actions,'done':not actions,'native_calls':normalized},ensure_ascii=False),usage.get('prompt_tokens'),usage.get('completion_tokens'),finish=='length')
        try:
            async with self.backend.client.stream('POST',url,json=body,headers=headers,timeout=min(timeout,self.config.timeout)) as r:
                if not r.is_success:
                    await r.aread();detail=r.text[:16000].lower()
                    rejected=any(k in detail for k in ('unsupported','not support','unknown','not allowed','unrecognized','unexpected','extra inputs','not available','extra_forbidden'))
                    if r.status_code in (400,422) and rejected and any(k in detail for k in ('stream_options','include_usage')):raise StreamUsageUnsupported('Gateway rejected streaming usage options.')
                    if r.status_code in (400,404,422) and rejected and any(k in detail for k in ('tool_choice','function calling','function_call','tool calls','tool_calls','tools','tool use')):raise NativeToolsUnsupported('Gateway rejected native function calling.')
                    if r.status_code in (400,422) and rejected and 'stream' in detail:raise StreamingUnsupported('Gateway rejected streaming.')
                    raise http_failure(r)
                if 'application/json' in r.headers.get('content-type',''):
                    await r.aread();d=r.json();choice=d['choices'][0];msg=choice['message'];usage=d.get('usage') or {};finish=choice.get('finish_reason');part=msg.get('content') or ''
                    if not isinstance(part,str):raise ValueError('Invalid model content')
                    text.append(part)
                    for i,t in enumerate(msg.get('tool_calls') or []):
                        f=t.get('function') or {};calls[i]={'id':t['id'],'name':f['name'],'arguments':f['arguments']}
                    if len(calls)>16:raise ValueError('Too many native calls')
                    result=assemble()
                    if part:on_delta(part)
                    return result
                data=[]
                async for line in r.aiter_lines():
                    if line.startswith('data:'):
                        data.append(line[5:].lstrip(' '));size+=len(line)
                        if size>8_000_000:raise RuntimeError('Provider SSE exceeds byte limit')
                        continue
                    if line or not data:continue
                    raw='\n'.join(data);data=[]
                    if raw=='[DONE]':ended=True;break
                    d=decode_json(raw)
                    if d.get('error'):raise RuntimeError('Provider reported stream failure')
                    if isinstance(d.get('usage'),dict):usage=d['usage']
                    for choice in d.get('choices',[]):
                        if choice.get('index',0)!=0:continue
                        delta=choice.get('delta',{});part=delta.get('content') or ''
                        if isinstance(part,str) and part:text.append(part);on_delta(part)
                        for t in delta.get('tool_calls') or []:
                            index=t.get('index')
                            if type(index) is not int or not 0<=index<16:raise ValueError('Invalid native call index')
                            c=calls.setdefault(index,{'id':'','name':'','arguments':''});f=t.get('function') or {}
                            for key,value in [('id',t.get('id')),('name',f.get('name')),('arguments',f.get('arguments'))]:
                                if value is not None:
                                    if not isinstance(value,str):raise ValueError('Invalid native delta')
                                    c[key]+=value
                            if len(c['arguments'])>100000 or len(c['id'])>200 or len(c['name'])>128:raise ValueError('Native argument limit exceeded')
                        if choice.get('finish_reason') is not None:finish=choice['finish_reason'];ended=True
                if not ended:raise RuntimeError('Provider stream ended before completion; no partial invocation executed')
                if finish=='length':return Completion(json.dumps({'answer':''.join(text),'actions':[],'done':False}),usage.get('prompt_tokens'),usage.get('completion_tokens'),True)
                return assemble()
        except (httpx.ConnectError,httpx.ConnectTimeout,httpx.PoolTimeout) as exc:
            if not text and not calls:raise TransientProviderError('Provider connection failed: '+type(exc).__name__) from exc
            raise RuntimeError('Provider stream interrupted after output.') from exc
        except httpx.HTTPError as exc:raise RuntimeError('Provider stream interrupted: '+type(exc).__name__) from exc
