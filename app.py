import asyncio
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
import csv
import httpx
from fastapi import FastAPI,HTTPException,Query
from fastapi.responses import FileResponse
import engine as e
from aiops import telemetry
from aiops.api import router

@asynccontextmanager
async def lifecycle(app):
    if not e.directory(e.DEMO).exists():
        e.seed()
    telemetry.configure()
    async def schedule():
        while True:
            app.state.log=await asyncio.to_thread(e.tick)
            await asyncio.sleep(300)
    app.state.log=[]
    job=asyncio.create_task(schedule())
    try:
        yield
    finally:
        job.cancel()

app=FastAPI(title='ChargeOps · Local',lifespan=lifecycle)
app.include_router(router)

@app.get('/')
def home():
    return FileResponse(Path(__file__).with_name('index.html'))

@app.get('/readyz')
def health():
    return {'ready':True,'schedule':'04:15 Australia/Melbourne','last_check':[
        (v['day'],v['status']) for v in app.state.log]}

@app.get('/diagnose/{order}')
def diagnose(order:str,cutoff:int=Query(20,ge=0,le=86400)):
    if order not in e.EVENTS:
        raise HTTPException(404,'未知模拟订单')
    return e.diagnose(order,cutoff)

@app.post('/daily/{day}')
def daily(day:date):
    try:
        return e.reconcile(day.isoformat())
    except (ValueError,csv.Error) as exc:
        raise HTTPException(422,str(exc)) from exc

@app.get('/runs')
def history():
    from contextlib import closing
    with closing(e.db()) as c:
        return c.execute('SELECT id,day,fingerprint FROM runs ORDER BY id DESC LIMIT 50').fetchall()

@app.post('/brief/{order}')
def brief(order:str,day:date=date.fromisoformat(e.DEMO),cutoff:int=Query(20,ge=0,le=86400)):
    report=daily(day) if order=='daily' else diagnose(order,cutoff)
    try:
        return e.explain(report)
    except (httpx.HTTPError,KeyError,ValueError,TypeError) as exc:
        raise HTTPException(502,'检查 Ollama 服务与模型名称') from exc
