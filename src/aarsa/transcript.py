"""Bounded, scroll-stable terminal transcript and lightweight Markdown lexer.

Model text is never interpreted as ANSI escapes or prompt_toolkit markup.
Markdown is styled in the terminal (not executed or fetched).
"""
from __future__ import annotations
import re
from collections import deque
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.document import Document
from .dashboard import safe_text

class TranscriptLexer(Lexer):
    def lex_document(self,document):
        lines=document.lines; fenced=False; code_language=''; code_lines={}
        # A bounded pass once per document change. Highlight only visible lines.
        for n,line in enumerate(lines):
            if line.lstrip().startswith('```'):
                fenced=not fenced;code_language=line.strip()[3:].strip() if fenced else '';code_lines[n]=('fence','')
            elif fenced:code_lines[n]=('code',code_language)
        def get(n):
            if n>=len(lines):return []
            line=lines[n];kind,language=code_lines.get(n,('',''))
            if kind=='fence':return [('class:muted',line)]
            if kind=='code':
                try:
                    from pygments.lexers import get_lexer_by_name
                    from pygments.token import Keyword,String,Comment,Number,Name,Operator
                    lexer=get_lexer_by_name(language or 'text')
                    colors={Keyword:'purple',String:'green',Comment:'muted',Number:'amber',Name.Function:'blue',Operator:'blue'}
                    return [('class:'+next((color for t,color in colors.items() if token in t),'code'),value) for token,value in lexer.get_tokens(line) if value!='\n']
                except Exception:return [('class:code',line)]
            if line.startswith('❯ '):return [('class:user-message',line)]
            if line.startswith(('AARSA ·','AARSA  ')):return [('class:brand',line)]
            if line.startswith(('### ','## ','# ')):return [('class:heading',line)]
            if line.startswith(('+++ ','--- ','@@ ')):return [('class:purple',line)]
            if line.startswith('+'):return [('class:green',line)]
            if line.startswith('-') and not line.startswith('- '):return [('class:red',line)]
            if line.startswith(('✓ ','↳ ','· ')):return [('class:muted',line)]
            if line.startswith(('Error:','Run failed:','Interrupted.')):return [('class:red',line)]
            if line.startswith('> '):return [('class:blue',line)]
            # Preserve source text, including delimiters, for copy/search.
            out=[];pos=0
            for m in re.finditer(r'(`[^`]+`|\*\*[^*]+\*\*)',line):
                out.append(('',line[pos:m.start()]));out.append(('class:code' if m[0].startswith('`') else 'bold',m[0]));pos=m.end()
            out.append(('',line[pos:]));return out
        return get

class Transcript:
    def __init__(self,widget,limit=180000):
        self.widget=widget;self.limit=limit;self.follow=True;self.older=deque(maxlen=32);self.evicted=0
    def clear(self,text=''):
        self.older.clear();self.evicted=0;self.follow=True;self.widget.buffer.set_document(Document(safe_text(text),len(safe_text(text))),bypass_readonly=True)
    def append(self,text):
        buf=self.widget.buffer; old=buf.text; added=safe_text(text); combined=old+added; cut=0
        if len(combined)>self.limit:
            # Keep bounded in-memory pages, durable sessions hold full results.
            cut=max(0,len(combined)-self.limit);nl=combined.find('\n',cut)
            if nl>=0:cut=nl+1
            if cut:
                if len(self.older)==self.older.maxlen:self.evicted+=1
                self.older.append(combined[:cut]);combined=combined[cut:]
        pos=len(combined) if self.follow else max(0,buf.cursor_position-cut)
        buf.set_document(Document(combined,min(pos,len(combined))),bypass_readonly=True)
    def end(self):self.follow=True;self.widget.buffer.cursor_position=len(self.widget.text)
    def search(self,query):
        if not query:return False
        buf=self.widget.buffer; index=buf.text.casefold().find(query.casefold(),buf.cursor_position+1)
        if index<0:index=buf.text.casefold().find(query.casefold())
        if index<0:return False
        self.follow=False;buf.cursor_position=index;return True
