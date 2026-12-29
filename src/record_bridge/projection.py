"""v0.2: typed display projection. Does not infer authentic source meanings.
No user-facing HTTP field can declare a reviewed entity or scope annotation."""
import re,hashlib,json
from . import render as rr
from .gate import tm
def h(x):return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
class Incomplete(ValueError):pass
DIMS={'place':('地点',{'place','location','地点','场所'}),'role':('人员',{'role','helper','人员','陪同','supervision'}),'count':('次数',{'count','次数'}),'period':('时间',{'time','period','时间','时段'})}
def dim(k):
 for d,(_,keys) in DIMS.items():
  if k in keys:return d
 raise Incomplete('unknown scope dimension')
def safe_name(s):
 # Name grammar, NOT a semantic classifier. Accept extended names only from separately preapproved entity directory.
 return isinstance(s,str) and bool(re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9]{1,24}',s))
def ensure(ok):
 if not ok:raise Incomplete('incomplete/untrusted projection')
def anchored(o,s):
 return isinstance(s,dict) and s.get('kind')=='order' and s.get('verified') is True and 0<=o['start']<o['end']<=len(s['text']) and s['text'][o['start']:o['end']]==o['quote']
def project(o,src,review):
 s=src.get(o['source']);ensure(anchored(o,s))
 seal=h({'record':o,'source':s});ensure(review.get('orders',{}).get(o['id'])==seal)
 rows=o['scope'];ensure(rows and len(rows)==len(set(rows)))
 cert=review.get('projection',{}).get(o['id']);directory=review.get('entities',{})
 if cert is not None:
  ensure(isinstance(cert,dict) and set(cert)=={'order_seal','spans'} and cert['order_seal']==seal and isinstance(cert['spans'],dict) and set(cert['spans'])==set(rows))
 out=[]
 for row in rows:
  k,sep,v=row.partition(':');ensure(sep==':')
  try:d=dim(k)
  except Incomplete:
   # A previously unseen input key needs explicit curator-anchored classification.
   ensure(cert is not None); ent=directory.get(cert['spans'][row].get('entity'),{});d=ent.get('type');ensure(d in DIMS)
  label=DIMS[d][0]
  if cert is not None:
   a=cert['spans'][row];ensure(isinstance(a,dict) and set(a)=={'start','end','entity'} and all(type(a[t]) is int for t in ('start','end')) and o['start']<=a['start']<a['end']<=o['end'])
   surf=s['text'][a['start']:a['end']];eid=a['entity']
   ensure(isinstance(eid,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',eid))
   ensure(isinstance(directory,dict));ent=directory.get(eid);ensure(isinstance(ent,dict) and set(ent)=={'type','name','value'} and ent['type']==d and ent['value']==v and ent['name']==surf and safe_name(surf))
   if d=='count':ensure(bool(re.fullmatch(r'(?:[1-9][0-9]{0,2}|[一二两三四五六七八九十百]{1,6})次',surf)))
   disp=label+'：'+surf
  else:
   # Legacy compatibility for already reviewed, literally anchored narrow display grammar only.
   # A generic free-form code is not a human-readable condition.
   disp=rr.scope_display(row)
   ensure(v in o['quote'] and disp is not None and '：' in disp and '编码' not in disp)
  out.append(disp)
 a=tm(o['from']);z=tm(o['until']) if o['until'] else None;ensure(z is None or z>a)
 return '；'.join(out)+'；自 '+a.isoformat()+(' 至 '+z.isoformat()+'（截止时刻起不再有效）' if z else '；记录未列截止，不代表永久有效')+'；来源编号 '+rr.ref(o['source'])
def public_permission(i,review,g,hold):
 c=i['context'];state=g['permission']
 if hold or c['task']=='educate':return None
 src={s['id']:s for s in i['sources']};by={o['id']:o for o in i['orders']};sc=set(c['scope']);now=tm(c['at'])
 def eligible(o):
  return o['person']==c['person'] and o['action']==c['action'] and o['state']=='allow' and o['target'] is None and set(o['scope'])<=sc
 if state=='CONFIRMED':
  try:
   pos=[by[k] for k in g['provenance'] if k in by and eligible(by[k])]
   ensure(pos); lines=[project(o,src,review) for o in pos]
   return 'CONFIRMED','仅就上述已选记录事项：现有本人记录仅在下列完整条件与有效时段内明确允许：'+'；'.join('（'+z+'）' for z in lines)+'。不据此扩大范围。'
  except (KeyError,ValueError,TypeError,AttributeError,IndexError,OverflowError):return 'REVIEW','必要条件或生效时段无法安全完整转述，需核对；不确认本人许可。'
 if state=='UNKNOWN':
  expired=[];incomplete=False
  # Restrict historical narrative to directly verified, bound, matching old allows.
  # Never override a current hold, conflict, active allow, or withdrawal.
  for o in i['orders']:
   try:
    if not eligible(o) or o['until'] is None or not tm(o['from'])<tm(o['until'])<=now:continue
    source=src.get(o['source'])
    if not anchored(o,source) or review.get('orders',{}).get(o['id'])!=h({'record':o,'source':source}):continue
    try:expired.append(project(o,src,review))
    except (KeyError,ValueError,TypeError,AttributeError,IndexError,OverflowError):incomplete=True
   except (KeyError,ValueError,TypeError,AttributeError,IndexError,OverflowError):continue
  if incomplete:return 'REVIEW','有本人历史资料，但其适用条件无法完整展示，需核对；不以旧记录确认现时许可。'
  if expired:return 'UNKNOWN','当前没有足够记录确认本人在这一条件下已获许可。找到本人同事项已到期的旧记录：'+'；'.join('（'+s+'）' for s in expired)+'。旧记录不自动顺延。'
 return None
