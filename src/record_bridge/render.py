"""Trusted record renderer. A caller must keep trusted storage outside model control."""
import sys,json,hashlib,subprocess,argparse,re
from pathlib import Path
G=Path(__file__).resolve().parent
SEALS={'gate.py':'a74742ee227d3a84513e7ec66ee990f9f7339d8a593546ea29bf55dd7a04515a','input.schema.json':'c44aaaebc51839fe51e15cdc9a48c5407acb615e334e5dca4254605eb3ed56fd'}
def canon(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
def dig(x): return hashlib.sha256(canon(x)).hexdigest()
def strict(raw):
 def dup(p):
  d=dict(p)
  if len(d)!=len(p): raise ValueError('duplicate key')
  return d
 return json.loads(raw,object_pairs_hook=dup)
def ref(v):
 # Opaque presentation handle. No free source label is reflected.
 return 'REF-'+hashlib.sha256(v.encode()).hexdigest()[:16]
def scope_display(v):
 # Use data codes, not arbitrary sentences. Limited vocabulary for human-readable scope.
 k,sep,x=v.partition(':')
 if not sep:return None
 token=r'[A-Za-z0-9][A-Za-z0-9_-]{0,39}'
 if re.fullmatch(token,k) and re.fullmatch(token,x):return '条件编码['+k+'='+x+']'
 names={'地点':'地点','place':'地点','location':'地点','场所':'地点','时间':'时间','time':'时间','人员':'人员','helper':'人员','陪同':'人员','次数':'次数','count':'次数'}
 if k not in names:return None
 if re.fullmatch(token,x):return names[k]+'编码['+x+']'
 if names[k]=='地点' and (re.fullmatch(r'([甲乙丙丁戊己庚辛壬癸]|第?[0-9]{1,4})(室|区)',x) or x in ('家中','病房','治疗室','门诊','院内','室内','室外')):return '地点：'+x
 if names[k]=='人员' and x in ('有陪同','有人陪同','无陪同','护士陪同','家属陪同','治疗师陪同'):return '人员：'+x
 if names[k]=='时间' and x in ('今天','当次','上午','下午','晚上','今晚','今日'):return '时间：'+x
 if names[k]=='次数' and re.fullmatch(r'[1-9][0-9]{0,2}次',x):return '次数：'+x
 return None
def render(t,raw):
 if type(t)!=dict or set(t)!={'gate_input','reviewed'} or not isinstance(t['reviewed'],list):raise ValueError('contract')
 for n,h in SEALS.items():
  if hashlib.sha256((G/n).read_bytes()).hexdigest()!=h:raise ValueError('upstream seal')
 i=t['gate_input']; g=strict(subprocess.run([sys.executable,'-I','-B',str(G/'gate.py')],input=canon(i),capture_output=True,timeout=4,check=True).stdout)
 if any(x.startswith('invalid_') for x in g['issues']):raise ValueError('upstream invalid')
 c=i['context']; src={x['id']:x for x in i['sources']}; facts={x['id']:x for x in i['facts']}; orders={x['id']:x for x in i['orders']}; edu={x['id']:x for x in g['education']}
 ok={};required=set();seen=set();issues=[]
 for r in t['reviewed']:
  if not isinstance(r,dict) or set(r)!={'id','digest','required'} or type(r['required'])!=bool or r['id'] in seen:raise ValueError('invalid registry')
  k=r['id'];seen.add(k)
  if k not in edu or k not in facts or r['digest']!=dig({'context':c,'fact':facts[k],'source':src[facts[k]['source']]}):
   issues.append('unavailable_reviewed_span');continue
  ok[k]=edu[k]['quote']
  if r['required']:required.add(k)
 try:
  if len(raw)>8192:raise ValueError('size')
  prop=strict(raw)
  if not isinstance(prop,dict) or set(prop)!={'select_ids'}:raise ValueError('shape')
  ids=prop['select_ids']
  if type(ids)!=list or len(ids)>64 or any(type(x)!=str or x not in ok for x in ids) or len(set(ids))!=len(ids):raise ValueError('unlisted selection')
  picks=required|set(ids);cs='ACCEPTED'
 except (TypeError,ValueError,RecursionError,UnicodeError):
  picks=required;cs='QUARANTINED'
 picks=[k for k in ok if k in picks]
 s=g['permission']; provenance=g['provenance']
 # Raw identities, free-form action names, source names, quotation text and date strings
 # are not a patient-visible display language. The selected action is deictically bound.
 context='对于您本人本次询问的这项活动：'
 gate_state=s
 audit_order_evidence=[{'id':x,'source':orders[x]['source'],'quote':orders[x]['quote'],'scope':orders[x]['scope'],'person':orders[x]['person'],'action':orders[x]['action'],'from':orders[x]['from'],'until':orders[x]['until'],'public_ref':ref(orders[x]['source'])} for x in provenance if x in orders]
 fixed={'UNKNOWN':'当前没有足够记录确认本人在这一条件下已获许可。不等于明确禁止；请核实最新的本人记录。','PAUSED':'当前匹配的记录要求暂缓，不将其解释为已允许。','REVOKED':'当前范围内原许可已撤回，不将旧许可当成仍有效。','CONFLICT':'本人当前记录存在冲突，不能据此确认许可，请核对最新决定。','REVIEW':'当前证据需复核，不能确认已获许可。','NOT_REQUESTED':''}
 if s=='CONFIRMED':
  a=[orders[x] for x in provenance if orders[x]['state']=='allow' and orders[x]['person']==c['person'] and orders[x]['action']==c['action']]
  if not a:raise ValueError('missing provenance')
  # Claim only if each declared scope dimension can be safely presented; an empty
  # record scope cannot be used as universal permission. Keep the raw ledger internal.
  scopes=[x['scope'] for x in a]
  labels=[scope_display(z) for sc in scopes for z in sc]
  if any(not sc for sc in scopes) or any(z is None for z in labels):
   s='REVIEW';issues.append('display_scope_unavailable')
   perm=context+'记录已匹配，但无法安全完整地转述适用范围。本次是否可按所问条件进行仍请核对，不推断全面允许。'
  else:
   detail=['（'+'；'.join(scope_display(z) for z in x['scope'])+'；来源编号 '+ref(x['source'])+'）' for x in a]
   perm=context+'现有本人记录仅在本次核对的下列条件内明确允许：'+'；'.join(detail)+'。不据此扩大动作、范围、次数或有效时段。'
 elif s=='NOT_REQUESTED':perm=''
 else:perm=context+fixed[s]
 kt='\n'.join(ok[k] for k in picks)
 if not kt and c['task'] in ('both','educate'):kt='目前没有可核验且适合在这里转述的知识片段；可以核对原资料中的相关说明。'
 return {'gate_permission':gate_state,'audit_only_order_evidence':audit_order_evidence,'permission':s,'permission_text':perm,'knowledge_text':kt,'text':'\n'.join(filter(None,[perm,kt])),'knowledge_ids':picks,'provenance':provenance,'candidate_status':cs,'issues':issues+g['issues'],'executed':False,'medical_clearance':False}
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--trusted',required=True);mode=a.add_mutually_exclusive_group();mode.add_argument('--audit',action='store_true');mode.add_argument('--public',action='store_true');args=a.parse_args()
 try:
  t=strict(Path(args.trusted).read_bytes());out=render(t,sys.stdin.buffer.read(8193))
 except Exception:
  out={'permission':'REVIEW','permission_text':'可信资料无法核对，不能确认许可。','text':'可信资料无法核对，不能确认许可。','knowledge_text':'','knowledge_ids':[],'provenance':[],'candidate_status':'QUARANTINED','issues':['invalid_trusted_context'],'executed':False,'medical_clearance':False}
 if not args.audit:out.pop('audit_only_order_evidence',None)
 if args.public:out={'text':out['text']}
 print(json.dumps(out,ensure_ascii=False,sort_keys=True))
