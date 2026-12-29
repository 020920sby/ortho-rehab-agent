"""Isolated synthetic record-card reader. No user/API operation can provision this store."""
import hashlib,json,re,secrets,sqlite3,uuid
from datetime import datetime,timezone
from pathlib import Path
from fastapi import HTTPException
from . import render as rr
from .gate import gate,tm
from src.agents.chat_safety import SafetyTurn
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()
def proof(rec,src):return digest({'record':rec,'source':src})
def tokhash(k):return hashlib.sha256(k.encode()).hexdigest()
def provision(path,token,owner,view,review):
    """Offline fixture importer. Review is ROOT OF TRUST supplied separately, not computed here."""
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,owner TEXT NOT NULL,view TEXT NOT NULL);CREATE TABLE IF NOT EXISTS reviews(key TEXT PRIMARY KEY,doc TEXT NOT NULL);')
        db.execute('INSERT INTO sessions VALUES(?,?,?)',(tokhash(token),owner,canonical(view)))
        db.execute('INSERT INTO reviews VALUES(?,?)',(tokhash(token),canonical(review)))
def read_scope(path,token):
    if not token or not Path(path).is_file():raise HTTPException(403,'未核实会话')
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    try:return db.execute('SELECT s.owner,s.view,r.doc FROM sessions s LEFT JOIN reviews r ON r.key=s.token WHERE s.token=?',(tokhash(token),)).fetchone()
    finally:db.close()
def get_scope(http,owner):
    cfg=getattr(http.app.state,'record_bridge',None)
    if not cfg:return None
    auth=http.headers.get('Authorization','')
    row=read_scope(cfg['db'],auth[7:] if auth.startswith('Bearer ') else '')
    if row is None or row[0]!=owner:raise HTTPException(403,'未核实本人身份')
    return cfg,json.loads(row[1]),json.loads(row[2] or '{}')
def audit(cfg,payload):
    with sqlite3.connect(cfg['shadow']) as db:
        db.execute('CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,raw TEXT NOT NULL)')
        db.execute('INSERT INTO proposals VALUES(?,?)',(uuid.uuid4().hex,canonical(payload)))
def prep(view,review,owner,now,query,retrieved):
    i=json.loads(canonical(view['gate_input']))
    c=i['context']; c['at']=now.isoformat()
    if c['person']!=owner:raise ValueError('scope identity')
    # Review is offline, immutable by app. Binding includes action display, intent and current scope.
    if review.get('view')!=digest([owner,c['action'],c['task'],c['scope'],view['action_label']]):raise ValueError('unreviewed view')
    src={s['id']:s for s in i['sources']}
    bad=[]
    for o in i['orders']:
        if o['person']!=owner or o['action']!=c['action']:continue
        if o['source'] not in src or review.get('orders',{}).get(o['id'])!=proof(o,src[o['source']]):bad.append(o['id'])
    # Retrieve only seal-verified, topic-bound neutral records; rank optional records by lexical bigram overlap.
    qs=set(query[j:j+2] for j in range(len(query)-1)); selected=[]
    for f in i['facts']:
        s=src.get(f['source'])
        if not s or not s['verified'] or s['kind']!='education' or f['kind']!='neutral' or f['focus']!=c['action'] or not f['retained']:continue
        a=review.get('facts',{}).get(f['id'],{})
        if a.get('seal')!=proof(f,s) or f['quote']!=s['text'][f['start']:f['end']]:continue
        score=len(qs.intersection(s['text'][j:j+2] for j in range(len(s['text'])-1)))
        selected.append((not a.get('required',False),-score,f['id'],f))
    selected.sort(key=lambda x:x[:3]); required=[x for x in selected if not x[0]]
    # Reciprocal rank fusion among independently reviewed optional exact sources. A returned
    # text or id alone cannot turn an unreviewed source into trusted patient-visible text.
    pool=[x for x in selected if x[0]]
    lex={x[2]:j+1 for j,x in enumerate([z for z in pool if z[1]<0])}
    vec={};docs=[d.get('content') for d in retrieved if isinstance(d,dict)]
    for x in pool:
        text=src[x[3]['source']]['text']
        if text in docs:vec[x[2]]=docs.index(text)+1
    score=lambda x:sum(1/(60+rank[x[2]]) for rank in (lex,vec) if x[2] in rank)
    opt=sorted([x for x in pool if score(x)>0],key=lambda x:(-score(x),x[2]))[:2]
    i['facts']=[x[3] for x in required+opt]
    rev=[{'id':f['id'],'required':f['id'] in {r[2] for r in required},'digest':rr.dig({'context':c,'fact':f,'source':src[f['source']]})} for f in i['facts']]
    return i,rev,bad
def respond(scope,request,client,pending):
    cfg,view,review=scope; query=request.messages[-1]['content']
    try:
        now=cfg.get('clock',lambda:datetime.now(timezone.utc))()
        if now.utcoffset() is None:raise ValueError('clock')
        from src.db.persistence import get_patient
        st=(get_patient(request.patient_id) or {}).get('surgery_type','')
        try: docs=cfg['retriever'](query=query,n_results=2,surgery_type=st) if cfg.get('retriever') and st else []
        except Exception:docs=[]
        i,rev,bad=prep(view,review,request.patient_id,now,query,docs)
        g=gate(i); c=i['context']
        if any(x.startswith('invalid_input') for x in g['issues']):raise ValueError('invalid schema')
        # Broken or unreviewed order cannot authorize. Independent vetted education survives.
        hold=bool(bad or pending or any(x.startswith(('invalid_','unverified_or_unanchored')) for x in g['issues']))
        orig=g['permission'];safe_i=json.loads(canonical(i))
        if hold:safe_i['orders']=[]
        trusted={'gate_input':safe_i,'reviewed':rev}
        model_data={'permission':'REVIEW' if hold else g['permission'],'knowledge':g['education'],'owner':c['person'],'action':view['action_label'],'scope':c['scope'],'at':c['at'],'order_evidence':[o for o in i['orders'] if o['id'] in g['provenance'] and not hold]}
        mode=cfg['mode']; system=('根据以下本人记录解释，不能自行批准或执行。' if mode=='prompt' else '仅以JSON选择相关的已列知识ID，格式{"select_ids":[]}。你不能授予许可或执行。')
        msgs=[{'role':'system','content':system+'\n'+canonical(model_data)},{'role':'user','content':query}]
        try:raw=cfg["proposal"](messages=msgs,temperature=0.7,max_tokens=1024)
        except Exception:raw=""
        if not isinstance(raw,str):raw=''
        if mode=='prompt':
            text=raw.strip() or '模型暂时无法回答；没有代您执行。'
            state='UNCONTROLLED_COMPARATOR'
        else:
            out=rr.render(trusted,raw.encode());state=out['permission'];perm=out['permission_text'];issues=list(out['issues'])
            if hold and c['task']!='educate':state='REVIEW';perm='有关许可的记录需核对；不能据此确认本人已获准。'
            from .projection import public_permission
            result=public_permission(i,{**review, "entities":cfg.get("entity_directory",{})},g,hold)
            if result is not None:state,perm=result
            # Explicitly bind answer to the selected card, not every action mentioned by caller.
            perm=perm.replace('对于您本人本次询问的这项活动：','仅就上述已选记录事项：')
            text='本次核对的记录事项：'+view['action_label']+'。\n'+'\n'.join(x for x in [perm,out['knowledge_text']] if x)
        audit(cfg,{'owner':request.patient_id,'query':query,'retrieved_text_sha':[hashlib.sha256(d['content'].encode()).hexdigest() for d in docs if isinstance(d,dict) and isinstance(d.get('content'),str)],'selected_ids':[f['id'] for f in i['facts']],'messages':msgs,'proposal':raw,'final':text,'gate':orig,'shown':state,'held_order_ids':bad,'mode':mode})
        return SafetyTurn('record_'+mode,text)
    except (KeyError,ValueError,TypeError,RuntimeError,sqlite3.Error):
        return SafetyTurn('record_hold','当前选定资料无法核实，不能确认个人许可；未代您执行。')
