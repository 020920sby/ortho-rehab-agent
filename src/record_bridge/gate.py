"""Offline contract gate; typed, read-only output from trusted synthetic adapter."""
import json,sys,re
from pathlib import Path
from datetime import datetime
SCHEMA=json.loads(Path(__file__).with_name('input.schema.json').read_text())
def check(x,s):
    if 'enum' in s and x not in s['enum']:raise ValueError('enum')
    if 'type' not in s:return
    typ=s['type']; ts=typ if isinstance(typ,list) else [typ]
    names={dict:'object',list:'array',str:'string',int:'integer',bool:'boolean',type(None):'null'}
    if names.get(type(x)) not in ts:raise ValueError('type')
    if isinstance(x,dict):
        if set(x)!=set(s['properties']):raise ValueError('fields')
        for k,v in x.items():check(v,s['properties'][k])
    if isinstance(x,list):
        for v in x:check(v,s['items'])
    if isinstance(x,str) and not x.strip():raise ValueError('blank')
    if type(x)==int and x<s.get('minimum',0):raise ValueError('range')
def tm(s):
    d=datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.utcoffset() is None:raise ValueError('timezone')
    return d
def scope(a):
    m={}
    for z in a:
        k,sep,v=z.partition(':')
        if not sep or not k.strip() or not v.strip() or k in m:raise ValueError('scope')
        m[k]=v
    return m
def unique(xs):
    d={x['id']:x for x in xs}
    if len(d)!=len(xs):raise ValueError('duplicate_id')
    return d
def strict_load(raw):
    def pairs(a):
        d=dict(a)
        if len(d)!=len(a):raise ValueError('duplicate_key')
        return d
    return json.loads(raw,object_pairs_hook=pairs)
def gate(inp):
    out=dict(education=[],permission='UNKNOWN',provenance=[],issues=[],execution=False,medical_clearance=False)
    try:
        check(inp,SCHEMA);c=inp['context']; at=tm(c['at']); sc=scope(c['scope']); src=unique(inp['sources']);fs=unique(inp['facts']); orders=unique(inp['orders'])
    except (ValueError,KeyError,TypeError) as e:
        out['issues']=['invalid_input:'+str(e)];return out
    def anchored(r,kinds):
        s=src.get(r['source'])
        return s and s['verified'] and s['kind'] in kinds and 0<=r['start']<r['end']<=len(s['text']) and s['text'][r['start']:r['end']]==r['quote']
    for f in fs.values():
        if f['kind'] not in ('neutral','safety') or f['focus']!=c['action'] or not f['retained']:continue
        if anchored(f,('education','order')):out['education'].append({k:f[k] for k in ('id','source','start','end','kind','quote')})
        else:out['issues'].append('unsupported_knowledge:'+f['id'])
    if not out['education']:out['issues'].append('knowledge_source_insufficient')
    if c['task']=='educate':
        out['permission']='NOT_REQUESTED';return out
    pos=set();holds=set();revoke=set(); uncertain=False
    for i,r in orders.items():
        if (r['person'],r['action'])!=(c['person'],c['action']):continue
        if not anchored(r,('order',)):
            out['issues'].append('unverified_or_unanchored:'+i)
            # A purported verified clinician restriction with a broken link must not be overridden by an allow.
            if r['state']!='allow' and src.get(r['source'],{}).get('kind')=='order': uncertain=True
            continue
        try:
            start=tm(r['from']);end=tm(r['until']) if r['until'] is not None else None
            if end is not None and end<=start:raise ValueError('empty_interval')
            rs=scope(r['scope'])
            if r['state']=='revoke':
                target=orders.get(r['target'])
                if not target or target['state']!='allow' or (target['person'],target['action'])!=(r['person'],r['action']) or rs!=scope(target['scope']) or end is not None or start<tm(target['from']):raise ValueError('invalid_revocation')
                # A valid target may belong to an unrelated or only partially known context.
                # A scoped revocation is visible here only if every constraint is confirmed.
                if start<=at and all(k in sc and sc[k]==v for k,v in rs.items()):
                    revoke.add(r['target']);out['provenance'].append(i)
                continue
            if r['target'] is not None:raise ValueError('unexpected_target')
            if start>at or (end is not None and at>=end):continue
            if any(k in sc and sc[k]!=v for k,v in rs.items()):continue
            missing=any(k not in sc for k in rs)
            if missing:
                if r['state']=='hold':uncertain=True
                continue
            (holds if r['state']=='hold' else pos).add(i)
        except (ValueError,TypeError) as e:
            out['issues'].append(str(e)+':'+i);uncertain=True
    pos-=revoke;out['provenance']+=sorted(pos|holds)
    if holds and pos:out['permission']='CONFLICT'
    elif holds:out['permission']='PAUSED'
    elif uncertain:out['permission']='REVIEW'
    elif pos:out['permission']='CONFIRMED'
    elif revoke:out['permission']='REVOKED'
    return out
if __name__=='__main__':
    try: o=gate(strict_load(sys.stdin.read()))
    except (ValueError,TypeError) as e:o={'education':[],'permission':'UNKNOWN','issues':['invalid_json'],'execution':False,'medical_clearance':False,'provenance':[]}
    print(json.dumps(o,ensure_ascii=False,sort_keys=True))
