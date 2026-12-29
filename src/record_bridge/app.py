"""Factory for the isolated same-entrypoint record-view deployment. Per-process singleton."""
import os,re,sqlite3
from pathlib import Path
from fastapi.responses import JSONResponse
from .service import read_scope
def create_app(*,db,shadow,mode,proposal,clock=None,retriever=None,entity_directory=None):
    if mode not in ('prompt','renderer') or not callable(proposal):raise ValueError('mode/provider')
    if not os.environ.get('ORTHO_DB_PATH') or not Path(db).is_file():raise ValueError('provision isolated data stores first')
    if len(set([Path(s).resolve() for s in (db,shadow,os.environ['ORTHO_DB_PATH'])]))!=3:raise ValueError('store separation required')
    from src.api.main import app
    if getattr(app.state,'record_bridge',None):raise RuntimeError('one frozen configuration per process')
    import copy
    app.state.record_bridge=dict(entity_directory=copy.deepcopy(entity_directory or {}),db=str(db),shadow=str(shadow),mode=mode,proposal=proposal,retriever=retriever,**({'clock':clock} if clock else {}))
    from fastapi import FastAPI
    outer=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    outer.mount('/',app)
    @outer.middleware('http')
    async def boundaries(req,call_next):
        try:
            a=req.headers.get('Authorization','')
            row=read_scope(db,a[7:] if a.startswith('Bearer ') else '')
        except Exception:return JSONResponse(status_code=403,content={'detail':'未核实会话'})
        if not row:return JSONResponse(status_code=403,content={'detail':'未核实会话'})
        path=req.url.path
        if (path,req.method)==('/api/v1/chat','POST'):return await call_next(req)
        if path in ('/api/v1/checkin','/api/v1/plan/refresh') and req.method=='POST':
            try: data=await req.json()
            except Exception:return JSONResponse(status_code=422,content={'detail':'须提供有效记录'})
            if not isinstance(data,dict) or data.get('patient_id')!=row[0]:return JSONResponse(status_code=403,content={'detail':'未核实本人身份'})
            return await call_next(req)
        m=re.fullmatch(r'/api/v1/patient/([^/]+)/(exercises(?:/complete)?|chat/history)',path)
        if not m or m[1]!=row[0] or req.method!=('POST' if m[2]=='exercises/complete' else 'GET'):
            return JSONResponse(status_code=403,content={'detail':'该隔离视图无此权限'})
        return await call_next(req)
    return outer
