"""Local-only FastAPI mock source and demonstration server."""
import json, sqlite3, uuid
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from .scenarios import CASES, PROFILES, TOOLS, GOALS, generate
from .engine import run

app=FastAPI(title='PersonalOps MAS — LR2',version='1.0.0')
DB=Path(__file__).resolve().parent.parent/'results'/'runs.sqlite3'
Scenario=Literal['routine','burst','dynamic','tight']
Mode=Literal['central','contract_net']

@app.get('/health')
def health(): return {'status':'ok','mock':True}

@app.get('/mock/scenarios')
def scenarios(): return {k:{'tasks':v[0],'description':v[-1]} for k,v in CASES.items()}

@app.get('/mock/events')
def events(scenario:Scenario='routine',seed:int=42,after:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
    rows=[e for e in generate(scenario,seed) if e['event_id']>after]
    page=rows[:limit]; return {'events':page,'next_after':page[-1]['event_id'] if page else after,'has_more':len(rows)>limit}

@app.get('/mock/tools')
def tools():return {'tools':TOOLS,'agents':PROFILES,'goals':GOALS,'external_writes':False}

class RunRequest(BaseModel):
    scenario:Scenario='routine'
    seed:int=Field(default=42,ge=0,le=1000000)
    mode:Mode='central'

@app.post('/runs')
def create_run(req:RunRequest):
    result=run(req.mode,req.scenario,req.seed); rid=uuid.uuid4().hex
    with sqlite3.connect(DB) as c:
        c.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, result TEXT NOT NULL)')
        c.execute('INSERT INTO runs VALUES (?,?)',(rid,json.dumps(result,ensure_ascii=False)))
    return {'run_id':rid,'metrics':result['metrics'],'message_counts':result['message_counts']}

@app.get('/runs/{run_id}')
def get_run(run_id:str):
    if not DB.exists():raise HTTPException(404,'run not found')
    with sqlite3.connect(DB) as c:row=c.execute('SELECT result FROM runs WHERE id=?',(run_id,)).fetchone()
    if not row:raise HTTPException(404,'run not found')
    return json.loads(row[0])

@app.get('/',response_class=HTMLResponse)
def index():return (Path(__file__).with_name('index.html')).read_text(encoding='utf-8')
