"""Bounded public-document retrieval, independent of inference/search providers.

The HTTP client connects to the actual checked address (no DNS rebinding window),
verifies TLS for the original hostname, and validates every redirect. It never
sends credentials, cookies or ambient proxy settings. HTML is data, not code.
"""
from __future__ import annotations
import asyncio
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import os
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit, urljoin
from .store import digest, dumps

class FetchError(RuntimeError): pass


def public_url(url):
    if not isinstance(url,str) or not 1<=len(url)<=4096 or any(ord(c)<33 or c=='\\' for c in url):
        raise FetchError('Invalid document URL.')
    try:
        u=urlsplit(url)
        port=u.port or (443 if u.scheme=='https' else 80)
        host=u.hostname
        if u.scheme not in ('http','https') or not host or u.username is not None or u.password is not None or port!=(443 if u.scheme=='https' else 80):raise ValueError()
        if '%' in host or host.rstrip('.').lower() in ('localhost','localhost.localdomain'):raise ValueError()
        host=host.encode('idna').decode('ascii').rstrip('.')
        if not host:raise ValueError()
    except (ValueError,UnicodeError) as e:raise FetchError('Use a public HTTP(S) URL without credentials or nonstandard ports.') from e
    # Do not accidentally transmit an ambient secret in a generated URL.
    for name,secret in os.environ.items():
        if len(secret)>=8 and any(x in name.upper() for x in ('API_KEY','PASSWORD','PRIVATE_KEY','SECRET','TOKEN')) and secret in url:
            raise FetchError('URL contains an environment credential; refused.')
    from urllib.parse import quote
    netloc='['+host+']' if ':' in host else host
    path=quote(u.path or '/',safe="/%:@!$&'()*+,;=-._~")
    query=quote(u.query,safe="/%:@!$&'()*+,;=?-._~")
    return urlunsplit((u.scheme,netloc,path,query,''))


def resolve_public(host,port):
    try:rows=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    except OSError as exc:raise FetchError('Public host DNS resolution failed.') from exc
    ips=[]
    for _,_,_,_,address in rows:
        ip=ipaddress.ip_address(address[0]);mapped=getattr(ip,'ipv4_mapped',None);test=mapped or ip
        if not test.is_global or test.is_multicast or test.is_reserved or test.is_loopback or test.is_link_local or test.is_unspecified or getattr(ip,'scope_id',None):
            raise FetchError('Document host resolves to a non-public address.')
        if str(ip) not in ips:ips.append(str(ip))
    if not ips:raise FetchError('Document host has no usable addresses.')
    return ips

class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self,host,port,ip,timeout,tls):
        super().__init__(host,port,timeout=timeout);self.ip=ip;self.tls=tls
    def connect(self):
        self.sock=socket.create_connection((self.ip,self.port),self.timeout)
        if self.tls:
            try:self.sock=ssl.create_default_context().wrap_socket(self.sock,server_hostname=self.host)
            except BaseException:self.sock.close();raise


def download(url,limit,timeout):
    """Return bytes and metadata. Sync network I/O runs outside the UI thread."""
    deadline=time.monotonic()+timeout;original=public_url(url);url=original;redirects=[]
    for _ in range(6):
        remaining=deadline-time.monotonic()
        if remaining<=0:raise FetchError('Document retrieval deadline reached.')
        u=urlsplit(url);tls=u.scheme=='https';port=443 if tls else 80
        ips=resolve_public(u.hostname,port)
        error=None;connection=None;response=None
        for ip in ips[:4]:
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            c=_PinnedHTTP(u.hostname,port,ip,min(remaining,8),tls)
            try:
                c.request('GET',u.path+('?' + u.query if u.query else ''),headers={'User-Agent':'AARSA/5.2 document-reader','Accept':'text/html,text/plain,application/pdf,application/json,text/markdown,application/xml;q=0.8','Accept-Encoding':'identity','Connection':'close'})
                response=c.getresponse();connection=c;break
            except (OSError,http.client.HTTPException) as exc:error=exc;c.close()
        if response is None:raise FetchError('Document connection failed: '+(type(error).__name__ if error else 'deadline'))
        try:
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if not location:raise FetchError('Redirect missing destination.')
                target=public_url(urljoin(url,location))
                if tls and urlsplit(target).scheme!='https':raise FetchError('HTTPS downgrade redirect refused.')
                if target in [original,*redirects]:raise FetchError('Redirect loop.')
                redirects.append(target);url=target;continue
            if response.status!=200:raise FetchError(f'Document returned HTTP {response.status}; content not read.')
            if (response.getheader('Content-Encoding') or 'identity').lower()!='identity':raise FetchError('Server ignored identity encoding; compressed document not read.')
            length=response.getheader('Content-Length')
            if length and int(length)>limit:raise FetchError('Document exceeds configured byte limit.')
            body=bytearray()
            while True:
                if time.monotonic()>=deadline:raise FetchError('Document retrieval deadline reached.')
                chunk=response.read1(min(65536,limit+1-len(body)))
                if not chunk:break
                body.extend(chunk)
                if len(body)>limit:raise FetchError('Document exceeds configured byte limit.')
            if length and len(body)!=int(length):raise FetchError('Incomplete HTTP body.')
            return bytes(body),{'requested_url':original,'url':url,'redirects':redirects,'content_type':response.getheader('Content-Type') or 'application/octet-stream','http_status':response.status,'retrieved_at':time.time()}
        except (OSError,http.client.HTTPException,ValueError) as exc:raise FetchError('Document read failed: '+type(exc).__name__) from exc
        finally:connection.close()
    raise FetchError('Document exceeded redirect limit.')

class _HTML(HTMLParser):
    BLOCK={'p','br','div','li','tr','td','th','h1','h2','h3','h4','h5','h6','section','article','main','pre','blockquote','hr','dt','dd'}
    HIDE={'script','style','template','noscript','svg','head'}
    def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.links=[];self.hidden=[];self.title=[];self.in_title=False
    def handle_starttag(self,tag,attrs):
        if tag=='title':self.in_title=True
        if tag in self.HIDE:self.hidden.append(tag)
        if self.hidden:return
        if tag in self.BLOCK:self.parts.append('\n')
        if tag=='a' and len(self.links)<500:
            href=dict(attrs).get('href')
            if href:self.links.append(href)
    def handle_endtag(self,tag):
        if tag=='title':self.in_title=False
        if self.hidden:
            if tag==self.hidden[-1]:self.hidden.pop()
            return
        if tag in self.BLOCK:self.parts.append('\n')
    def handle_data(self,data):
        if self.in_title:self.title.append(data)
        if not self.hidden:self.parts.append(data)


def extract(raw,meta):
    ct=meta['content_type'].split(';',1)[0].lower().strip();links=[];title='';warnings=[]
    if ct=='application/pdf' or raw.startswith(b'%PDF-'):
        try:from pypdf import PdfReader
        except ImportError as exc:raise FetchError('PDF support requires pip install aarsa[pdf].') from exc
        import io
        reader=PdfReader(io.BytesIO(raw));pieces=[]
        if reader.is_encrypted:raise FetchError('Encrypted PDF is not supported.')
        if len(reader.pages)>200:raise FetchError('PDF exceeds 200-page extraction limit.')
        for i,page in enumerate(reader.pages):
            pieces.append(f'\n[Page {i+1}]\n'+(page.extract_text() or ''))
            if sum(map(len,pieces))>2_000_000:raise FetchError('PDF extracted text exceeds limit.')
        text='\n'.join(pieces);warnings.append('PDF text extraction; scanned images and visual layouts are not interpreted.')
    elif ct.startswith('text/') or ct in ('application/json','application/xml','application/xhtml+xml','application/javascript'):
        match=re.search(r'charset\s*=\s*["\']?([\w-]+)',meta['content_type'],re.I)
        try:text=raw.decode(match.group(1) if match else 'utf-8',errors='replace')
        except LookupError:text=raw.decode('utf-8',errors='replace')
        if ct in ('text/html','application/xhtml+xml'):
            parser=_HTML();parser.feed(text);parser.close();text=''.join(parser.parts);title=' '.join(parser.title)[:250]
            for href in parser.links:
                try:link=public_url(urljoin(meta['url'],href))
                except FetchError:continue
                if link not in links:links.append(link)
            warnings.append('Static HTML text only; JavaScript-rendered content is not executed.')
    else:raise FetchError('Unsupported document content type: '+ct[:100])
    # Remove control characters, preserve paragraph boundaries and page references.
    text='\n'.join(re.sub(r'[\t ]+',' ',line).strip() for line in text.splitlines())
    text=re.sub(r'\n{3,}','\n\n',text).strip()
    text=''.join(c for c in text if c=='\n' or (ord(c)>=32 and ord(c)!=127))
    if not text or (ct in ('text/html','application/xhtml+xml') and len(text)<80):raise FetchError('No substantial readable text; page may require a browser, authentication, or JavaScript.')
    if len(text.encode())>2_000_000:raise FetchError('Extracted document exceeds text limit.')
    return text,{'title':title,'links':links[:100],'warnings':warnings,'characters':len(text)}

async def fetch(store,cfg,budget,url,*,downloader=None,refresh=False):
    if not cfg.web_enabled or not cfg.web_fetch_enabled:raise FetchError('Public document retrieval is disabled.')
    url=public_url(url);cache='web_fetch/'+digest(url.encode());old=store.meta(cache)
    if old and not refresh:return old|{'cached':True}
    if budget.remaining()<=0:raise FetchError('Local time allowance reached.')
    attempts=int(store.meta('web_fetch_attempts',0))
    if attempts>=cfg.web_fetch_calls:raise FetchError('Local document request allowance reached.')
    store.set_meta('web_fetch_attempts',attempts+1)
    store.event('web.fetch.started',url=url)
    timeout=min(cfg.web_fetch_timeout,budget.remaining())
    try:
        async with asyncio.timeout(timeout):
            raw,meta=await asyncio.to_thread(downloader or download,url,cfg.web_fetch_max_bytes,timeout)
            text,details=await asyncio.to_thread(extract,raw,meta)
    except TimeoutError as exc:raise FetchError('Document retrieval timed out.') from exc
    record=meta|details|{'raw_artifact':store.put(raw),'text_artifact':store.put(text.encode())}
    store.set_meta(cache,record);store.event('web.fetch.finished',url=meta['url'],characters=details['characters'],title=details['title'])
    return record


def explicit_document_urls(task):
    # Narrow convenience path: a clear request to retrieve supplied documents.
    if not re.search(r"\b(read|fetch|open|retrieve|visit|review|summari[sz]e)\b",task,re.I):return []
    if re.search(r"\b(?:do not|don't|never|without|avoid)\s+(?:\w+\s+){0,3}(?:read|fetch|open|retrieve|visit|review)\b",task,re.I):return []
    urls=[]
    for raw in re.findall(r"https?://[^\s<>\"'`]+",task):
        try:url=public_url(raw.rstrip('.,;)]}'))
        except FetchError:continue
        if url not in urls:urls.append(url)
    return urls[:8]
