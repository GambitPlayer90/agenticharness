"""Explicitly typed predicates for bounded, solver-backed claim relationships.

The source language is a restricted expression grammar; no eval, functions,
attribute access or raw SMT injection. Int is mathematical integer; uintN is
modular unsigned bitvector, not checked Solidity arithmetic. Equivalence is
relative to the supplied variables and assumptions, never a source-code proof.
"""
from __future__ import annotations
import ast
import json
import re
import uuid
from pathlib import Path
from .workspace import atomic_write


def encode(expression,variables):
    if not isinstance(expression,str) or len(expression)>4096:raise ValueError('predicate exceeds length bound')
    tree=ast.parse(expression,mode='eval')
    if sum(1 for _ in ast.walk(tree))>256:raise ValueError('predicate AST exceeds bound')
    symbols={name:f'v{i}' for i,name in enumerate(sorted(variables))}
    def kind(n):
        if isinstance(n,ast.Name):
            if n.id not in variables:raise ValueError('undeclared variable '+n.id)
            return variables[n.id]
        if isinstance(n,ast.Constant):
            if type(n.value) is bool:return 'bool'
            if type(n.value) is int:return None
            raise ValueError('only integer and boolean literals supported')
        if isinstance(n,ast.UnaryOp):return 'bool' if isinstance(n.op,ast.Not) else kind(n.operand)
        if isinstance(n,ast.BinOp):return merge(kind(n.left),kind(n.right))
        if isinstance(n,(ast.BoolOp,ast.Compare)):return 'bool'
        raise ValueError('unsupported expression syntax')
    def merge(a,b):
        if a is not None and b is not None and a!=b:raise ValueError('mixed sorts require explicit matching types')
        return a or b
    def term(n,expected=None):
        actual=kind(n);sort=merge(actual,expected) or 'int'
        bv=sort.startswith('uint');bits=int(sort[4:]) if bv else None
        if isinstance(n,ast.Name):return symbols[n.id],sort
        if isinstance(n,ast.Constant):
            if type(n.value) is bool:return ('true' if n.value else 'false'),'bool'
            v=n.value
            if abs(v).bit_length()>1024 or sort=='bool':raise ValueError('invalid integer literal')
            if bv:
                if not 0<=v<2**bits:raise ValueError('bitvector literal out of range')
                return f'(_ bv{v} {bits})',sort
            return str(v) if v>=0 else f'(- {-v})',sort
        if isinstance(n,ast.UnaryOp):
            if isinstance(n.op,ast.Not):return f'(not {term(n.operand,"bool")[0]})','bool'
            if isinstance(n.op,ast.USub) and sort!='bool':return f'({"bvneg" if bv else "-"} {term(n.operand,sort)[0]})',sort
            raise ValueError('unsupported unary operator')
        if isinstance(n,ast.BinOp):
            if sort=='bool':raise ValueError('arithmetic requires numeric sort')
            ops={ast.Add:'bvadd' if bv else '+',ast.Sub:'bvsub' if bv else '-',ast.Mult:'bvmul' if bv else '*'}
            op=ops.get(type(n.op))
            if not op:raise ValueError('only +,-,* arithmetic supported')
            return f'({op} {term(n.left,sort)[0]} {term(n.right,sort)[0]})',sort
        if isinstance(n,ast.BoolOp):
            op='and' if isinstance(n.op,ast.And) else 'or' if isinstance(n.op,ast.Or) else None
            if op is None:raise ValueError('unsupported boolean operator')
            return '('+op+' '+' '.join(term(x,'bool')[0] for x in n.values)+')','bool'
        if isinstance(n,ast.Compare):
            if len(n.ops)!=1:raise ValueError('use explicit conjunction for chained comparisons')
            right=n.comparators[0];s=merge(kind(n.left),kind(right)) or 'int';is_bv=s.startswith('uint')
            a,b=term(n.left,s)[0],term(right,s)[0];op=n.ops[0]
            if isinstance(op,ast.Eq):return f'(= {a} {b})','bool'
            if isinstance(op,ast.NotEq):return f'(not (= {a} {b}))','bool'
            if s=='bool':raise ValueError('ordered comparison requires numeric sort')
            ops={ast.Lt:'bvult' if is_bv else '<',ast.LtE:'bvule' if is_bv else '<=',ast.Gt:'bvugt' if is_bv else '>',ast.GtE:'bvuge' if is_bv else '>='}
            operator=ops.get(type(op))
            if operator is None:raise ValueError('unsupported comparison')
            return f'({operator} {a} {b})','bool'
        raise ValueError('unsupported syntax')
    return term(tree.body,'bool')[0]


def make_script(args):
    variables=args.get('variables',{})
    if not isinstance(variables,dict) or len(variables)>32:raise ValueError('variables must be bounded name-to-sort object')
    for name,sort in variables.items():
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}',name) or name in ('True','False') or not isinstance(sort,str):raise ValueError('invalid variable')
        if sort not in ('bool','int') and not(re.fullmatch(r'uint[0-9]{1,3}',sort) and 1<=int(sort[4:])<=256):raise ValueError('sort must be bool, int or uint1..uint256')
    assumptions=args.get('assumptions',[])
    if not isinstance(assumptions,list) or len(assumptions)>16:raise ValueError('assumptions must be bounded list')
    a=encode(args['left'],variables);b=encode(args['right'],variables)
    decl=[]
    for i,name in enumerate(sorted(variables)):
        s=variables[name];sort='Bool' if s=='bool' else 'Int' if s=='int' else f'(_ BitVec {int(s[4:])})';decl.append(f'(declare-const v{i} {sort})')
    formulas=[encode(x,variables) for x in assumptions]
    script=['(set-option :print-success false)',*decl,*[f'(assert {x})' for x in formulas],'(check-sat)']
    for f in (f'(xor {a} {b})',f'(and {a} {b})',f'(and {a} (not {b}))',f'(and {b} (not {a}))'):
        script+=['(push 1)',f'(assert {f})','(check-sat)','(pop 1)']
    return '\n'.join(script)+'\n'


def classify(lines):
    if len(lines)!=5 or any(x not in ('sat','unsat','unknown') for x in lines):return 'unknown'
    context,difference,both,left_only,right_only=lines
    if context=='unsat':return 'inconsistent_assumptions'
    if context!='sat':return 'unknown'
    if difference=='unsat':return 'equivalent_in_model'
    if both=='unsat' and difference=='sat':return 'mutually_exclusive_in_model'
    if left_only=='unsat' and right_only=='sat':return 'left_implies_right_in_model'
    if right_only=='unsat' and left_only=='sat':return 'right_implies_left_in_model'
    if difference=='sat':return 'not_equivalent_in_model'
    return 'unknown'


async def predicate_tool(runner,args):
    runner.runtime.guard()
    script=make_script(args)
    if runner.read_only or runner.cfg.execution=='disabled':raise PermissionError('solver execution not authorized')
    rel=f'.aarsa-lab/logic-{uuid.uuid4().hex}.smt2';p=runner.root/rel
    if p.parent.is_symlink():raise ValueError('unsafe lab root')
    atomic_write(p,script.encode(),0o600)
    try:
        e=await runner.run(['z3','-smt2',rel],timeout=args.get('timeout'))
        record=json.loads(runner.store.get(e['artifact']));lines=record.get('stdout','').split()
        relation=classify(lines) if record.get('exit_code')==0 and not record.get('timed_out') and not record.get('truncated') else 'unknown'
        return {'relation':relation,'checks':lines if len(lines)<=5 else [],'command':e['id'],'formula':runner.store.put(script.encode()),'model':{'variables':args['variables'] if 'variables' in args else {},'assumptions':args.get('assumptions',[])},'limitation':'Only this explicit arithmetic model. No implicit Solidity overflow, path or deployment semantics; unsupported or timed-out queries remain unknown.'}
    finally:p.unlink(missing_ok=True)
