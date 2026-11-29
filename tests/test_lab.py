from personalops.engine import run, MODES
from personalops.scenarios import generate,CASES,PROFILES,sample_input
from personalops.tools import execute,verify
from personalops.benchmark import fetch_events
from fastapi.testclient import TestClient
from personalops.api import app
import pytest

@pytest.mark.parametrize('scenario',CASES)
@pytest.mark.parametrize('mode',MODES)
def test_invariants(scenario,mode):
    r=run(mode,scenario,42);m=r['metrics'];assert not r['violations'];assert m['confirmed']==CASES[scenario][0];assert m['assigned']==m['verified'];assert m['confirmed']==m['assigned']+m['unassigned'];assert m['blocked_external']==1
    assert all(t['id']!='UNTRUSTED' for t in r['tasks']);assert len({a['task_id'] for a in r['assignments']})==len(r['assignments'])
    assert all(t['status']!='approved' or t['id'] in ('T001','T002','T003') for t in r['tasks'])
    verbs=r['message_counts']; assert ('CFP' in verbs)==(mode=='contract_net'); assert ('REQUEST' in verbs)==(mode=='central')
    for a in r['assignments']:
        t=next(t for t in r['tasks'] if t['id']==a['task_id']);assert t['kind'] in PROFILES[a['agent']];assert verify(t['kind'],t['input'],t['result'])

def test_reproducibility():assert run('contract_net','dynamic',13)==run('contract_net','dynamic',13)

def test_candidate_and_duplicate_delivery():
    events=generate('routine',42); events=[e for e in events if e['type']!='CONFIRM'];r=run('central',events=events+events);assert r['metrics']['confirmed']==sum(e['type']=='TASK_CONFIRMED' for e in events)

def test_contract_net_protocol():
    r=run('contract_net','routine',42);messages=[x for x in r['trace'] if x['type']=='message']
    for a in r['assignments']:
        ms=[m for m in messages if m['trace_id']==a['task_id']];assert sum(m['performative']=='CFP' for m in ms)==len(PROFILES)
        assert sum(m['performative']=='AWARD' for m in ms)==1;assert sum(m['performative']=='AGREE' for m in ms)==1
        assert next(m for m in ms if m['performative']=='AWARD')['recipient']==a['agent']

def test_tools_gate():
    with pytest.raises(PermissionError):execute('budget',sample_input('budget',1),{'draft'})
    assert not verify('draft',sample_input('draft',1),{'recipient':'x','draft':'x','sent':True})

def test_api(monkeypatch,tmp_path):
    import personalops.api as api
    monkeypatch.setattr(api,'DB',tmp_path/'runs.sqlite3');c=TestClient(app);assert c.get('/health').json()['mock']
    after=0;rows=[]
    while True:
        p=c.get('/mock/events',params={'scenario':'burst','seed':42,'after':after,'limit':7}).json();rows+=p['events'];after=p['next_after']
        if not p['has_more']:break
    assert rows==generate('burst',42)
    res=c.post('/runs',json={'mode':'central','scenario':'routine','seed':42});assert res.status_code==200
    r=c.get('/runs/'+res.json()['run_id']).json();assert r['metrics']==run('central','routine',42)['metrics'];assert c.get('/runs/not-found').status_code==404
    assert c.post('/runs',json={'mode':'invalid'}).status_code==422;assert c.get('/').status_code==200
