"""Opt-in search-service adapter. No fabricated search results or arbitrary URLs.

Brave uses its official fixed API endpoint. SearXNG uses an explicitly supplied
user-controlled JSON endpoint. Only search queries are sent; returned snippets
are untrusted observations, not instructions. No implicit webpage execution.
"""
from __future__ import annotations
import asyncio
import json
import os
import time
from urllib.parse import urlsplit
import httpx
from .store import digest,dumps

BRAVE_URL='https://api.search.brave.com/res/v1/web/search'

class SearchError(RuntimeError):pass


def normalize_results(data,kind,count):
    rows=data.get('web',{}).get('results',[]) if kind=='brave' else data.get('results',[])
    out=[];seen=set()
    for r in rows if isinstance(rows,list) else []:
        if not isinstance(r,dict):continue
        url=r.get('url'); title=r.get('title',''); snippet=r.get('description',r.get('content',''))
        if not isinstance(url,str) or url in seen or len(url)>4096:continue
        u=urlsplit(url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:continue
        seen.add(url)
        out.append({'title':str(title)[:300],'url':url,'snippet':str(snippet)[:1500]})
        if len(out)>=count:break
    return out


async def search(store,cfg,budget,query,count=None,*,transport=None):
    if not cfg.web_enabled or cfg.web_search_provider=='disabled':raise SearchError('Web search is disabled. Use /web-config brave or /web-config searxng URL (and configure the search-service credential if required).')
    if not isinstance(query,str) or not query.strip() or len(query)>1000:raise ValueError('search query must contain 1–1000 characters')
    # Refuse obvious secrets and raw credential values. This is not general DLP.
    if any(secret and len(secret)>=8 and secret in query for name,secret in os.environ.items() if any(marker in name.upper() for marker in ('API_KEY','TOKEN','SECRET','PASSWORD','PRIVATE_KEY'))):raise SearchError('Query contains a credential value; refused.')
    query=query.strip();count=min(cfg.web_search_limit,max(1,int(count or cfg.web_search_limit)))
    cache='web_search/'+digest(dumps([cfg.web_search_provider,cfg.web_search_url,query,count]).encode())
    old=store.meta(cache)
    if old is not None:return old|{'cached':True}
    if budget.remaining()<=0:raise SearchError('Local time limit reached before web search.')
    attempts=int(store.meta('web_search_attempts',0))
    if attempts>=cfg.web_search_calls:raise SearchError('Local web-search request allowance reached.')
    store.set_meta('web_search_attempts',attempts+1)
    headers={'Accept':'application/json'}
    if cfg.web_search_provider=='brave':
        key=os.getenv(cfg.web_search_key_env)
        if not key:raise SearchError('Missing search-service key in '+cfg.web_search_key_env+' (separate from LLM key).')
        headers['X-Subscription-Token']=key;url=BRAVE_URL;params={'q':query,'count':min(count,20),'text_decorations':False}
    else:
        url=cfg.web_search_url.rstrip('/');url=url if url.endswith('/search') else url+'/search';params={'q':query,'format':'json'}
    store.event('web.search.started',provider=cfg.web_search_provider,query=query)
    try:
        async with httpx.AsyncClient(transport=transport,follow_redirects=False,trust_env=False,timeout=min(20.,budget.remaining())) as client:
            async with client.stream('GET',url,params=params,headers=headers) as r:
                if not r.is_success:raise SearchError(f'Search service HTTP {r.status_code}; check search endpoint/key or rate limits.')
                data=bytearray()
                async for chunk in r.aiter_bytes():
                    data.extend(chunk)
                    if len(data)>2_000_000:raise SearchError('Search response exceeds size limit.')
        value=json.loads(data)
        if not isinstance(value,dict):raise SearchError('Search response is not a JSON object.')
        results=normalize_results(value,cfg.web_search_provider,count)
    except (httpx.HTTPError,ValueError,TimeoutError) as exc:raise SearchError('Search request failed: '+type(exc).__name__) from exc
    record={'provider':cfg.web_search_provider,'query':query,'retrieved_at':time.time(),'results':results}
    store.set_meta(cache,record);store.event('web.search.finished',provider=cfg.web_search_provider,results=len(results))
    return record


def format_search(record):
    results=record.get('results',[])
    if not results:return 'Web search returned no results.'
    return '\n\n'.join(f"[{i}] {r['title']}\n{r['url']}\n{r['snippet']}" for i,r in enumerate(results,1))
