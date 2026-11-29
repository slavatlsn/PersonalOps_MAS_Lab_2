"""Deterministic discrete-event core; both policies share agents and transport."""
import heapq, json, statistics
from collections import Counter
from .agents import ExecutionAgent, GoalSteward, rank
from .scenarios import GOALS, PROFILES, generate

LATENCY = .10  # logical minutes per one-way message; fan-out is parallel
STATUS_DELAY = 20.0  # central registry receives local load announcements after 20 min
MODES = ('central','contract_net')

class SimClock:
    def __init__(self): self.now=0.; self._seq=0; self.queue=[]
    def at(self, t, fn, *args):
        self._seq+=1; heapq.heappush(self.queue,(round(t,6), self._seq, fn, args))
    def run(self):
        while self.queue:
            self.now,_,fn,args=heapq.heappop(self.queue); fn(*args)

class MessageBus:
    def __init__(self, clock, log): self.clock=clock; self.log=log; self.messages=[]
    def send(self, sender, recipient, verb, tid, payload=None):
        if sender==recipient: raise ValueError('self message')
        if not (sender=='planning_agent' or recipient=='planning_agent'): raise PermissionError('channel')
        msg={'message_id':f'M{len(self.messages)+1:06}', 'conversation_id':tid, 'trace_id':tid,
             'sender':sender,'recipient':recipient,'performative':verb,'task_ids':[] if tid.startswith('LOAD:') else [tid],
             'payload':payload or {},'at':self.clock.now,'deliver_at':round(self.clock.now+LATENCY,6)}
        msg['bytes']=len(json.dumps(msg,ensure_ascii=False,separators=(',',':')).encode()); self.messages.append(msg)
        self.log('message',tid,**msg)

class Simulation:
    def __init__(self, mode, events):
        if mode not in MODES: raise ValueError(mode)
        self.mode=mode; self.clock=SimClock(); self.trace=[]; self.bus=MessageBus(self.clock,self.log)
        self.agents={k:ExecutionAgent(k,v) for k,v in PROFILES.items()}
        self.goals={k:GoalSteward(k,*v) for k,v in GOALS.items()}
        self.registry={k:{'queue':0.,'busy':0.} for k in self.agents}
        self.tasks={}; self.candidates={}; self.sources=set(); self.seen=set(); self.pending=False
        self.events=events; self.assignments=[]; self.blocked=0; self.duplicates=0
        for e in events: self.clock.at(e['at'],self.event,e)
    @property
    def now(self): return self.clock.now
    def log(self, typ, tid, **payload):
        self.trace.append({'seq':len(self.trace)+1,'time':self.now,'type':typ,'trace_id':tid,**payload})
    def event(self,e):
        if e['event_id'] in self.seen: return
        self.seen.add(e['event_id']); typ=e['type']; tid=e.get('task_id',e.get('task',{}).get('id','SYSTEM'))
        self.log('external_event',tid,event_id=e['event_id'],event_type=typ)
        if typ=='MESSAGE':
            t=e['task']; source=t['source']
            if source in self.sources: self.duplicates+=1; self.log('duplicate',tid,source=source); return
            self.sources.add(source)
            if 'input' not in t or 'deadline' not in t:
                self.blocked+=1; self.log('policy_block',tid,reason='unstructured external text; no authorized task'); return
            self.candidates[tid]=t; self.log('candidate',tid,source=source,confidence=t['confidence'])
        elif typ=='CONFIRM':
            if tid in self.candidates: self.confirm(self.candidates.pop(tid))
        elif typ=='TASK_CONFIRMED': self.confirm(e['task'])
        elif typ=='LOCAL_LOAD':
            aid=e['agent']; agent=self.agents[aid]; agent.busy_until=max(agent.busy_until,e['until'])
            self.log('local_load',f'LOAD:{aid}',agent=aid,until=agent.busy_until)
            if self.mode=='central': self.clock.at(self.now+STATUS_DELAY,self.status,aid,agent.busy_until)
        elif typ=='REVIEW':
            for id in e['task_ids']:
                if id in self.tasks and self.tasks[id]['status']=='awaiting_review':
                    self.tasks[id]['status']='approved'; self.log('human_review',id,decision=e['decision'])
        self.dispatch()
    def status(self, aid, busy):
        self.bus.send(aid,'planning_agent','STATUS',f'LOAD:{aid}',{'busy_until':busy})
        self.clock.at(self.now+LATENCY,self.update_status,aid,busy)
    def update_status(self,aid,busy): self.registry[aid]['busy']=max(self.registry[aid]['busy'],busy)
    def confirm(self,t):
        if t['id'] in self.tasks: return
        row=dict(t,status='confirmed',confirmed_at=self.now,priority=self.goals[t['goal_id']].priority)
        self.tasks[t['id']]=row
        self.log('confirmed',t['id'],source=t['source'])
        self.bus.send(f'goal:{t["goal_id"]}','planning_agent','PROPOSE',t['id'],self.goals[t['goal_id']].propose(t))
        self.clock.at(self.now+LATENCY,self.ready,t['id'])
    def ready(self,tid): self.tasks[tid]['status']='queued'; self.dispatch()
    def dispatch(self):
        if self.pending: return
        # A dependency may be a failed or not-yet-released task. No dependent assignment before verified completion.
        for t in self.tasks.values():
            if t['status']=='queued' and (any(self.tasks.get(x,{}).get('status') in ('unassigned','failed') for x in t['dependencies']) or self.now>=t['deadline']):
                t['status']='unassigned'; t['reason']='dependency failed or deadline elapsed'; self.log('unassigned',t['id'],reason=t['reason'])
        ready=[t for t in self.tasks.values() if t['status']=='queued' and all(self.tasks.get(x,{}).get('status') in ('awaiting_review','approved') for x in t['dependencies'])]
        if not ready:return
        t=min(ready,key=lambda t:(t['deadline'],-t['priority'],t['id'])); t['status']='allocating'; t['dispatch_at']=self.now; self.pending=True
        if self.mode=='central': self.central(t,set())
        else: self.cfp(t)
    def central(self,t,tried):
        # Predictions from the cached directory, no access to private current load.
        candidates=[]
        for aid,agent in self.agents.items():
            if aid in tried: continue
            r=self.registry[aid]; b,_=agent.offer(t,self.now+LATENCY,queue=r['queue'],busy=r['busy'])
            if b: candidates.append(b)
        if not candidates: self.unassigned(t,'no feasible cached offer'); return
        bid=min(candidates,key=lambda b:rank(b,t,self.now)); aid=bid['agent']; tried.add(aid)
        self.bus.send('planning_agent',aid,'REQUEST',t['id'],{'estimate':bid})
        self.clock.at(self.now+LATENCY,self.reserve,t,aid,tried)
    def cfp(self,t):
        for aid in self.agents:
            self.bus.send('planning_agent',aid,'CFP',t['id'],{'kind':t['kind'],'deadline':t['deadline'],'budget':t['budget'],'duration':t['duration']})
        self.clock.at(self.now+LATENCY,self.collect,t)
    def collect(self,t):
        bids=[]
        for aid,a in self.agents.items():
            # Estimate actual possible reservation time, including award transit.
            b,reason=a.offer(t,self.now+2*LATENCY)
            self.bus.send(aid,'planning_agent','BID' if b else 'REFUSE',t['id'],b or {'reason':reason})
            if b:bids.append(b)
        self.clock.at(self.now+LATENCY,self.award,t,bids)
    def award(self,t,bids):
        if not bids: self.unassigned(t,'all agents refused'); return
        winner=min(bids,key=lambda b:rank(b,t,self.now)); aid=winner['agent']
        for b in bids:
            self.bus.send('planning_agent',b['agent'],'AWARD' if b is winner else 'REJECT',t['id'],{'offer':b})
        self.clock.at(self.now+LATENCY,self.reserve,t,aid,None)
    def reserve(self,t,aid,tried):
        a=self.agents[aid]; b,reason=a.reserve(t,self.now)
        payload=b or {'reason':reason,'busy_until':a.busy_until,'queue_until':a.queue_until}
        self.bus.send(aid,'planning_agent','AGREE' if b else 'REFUSE',t['id'],payload)
        if b:
            t['assignment']=b; t['status']='reserved'; self.assignments.append(dict(b,task_id=t['id'],confirmed_at=t['confirmed_at']))
            self.log('reservation',t['id'],**b)
            self.clock.at(b['start'],self.start,t,aid); self.clock.at(b['end'],self.finish,t,aid)
        self.clock.at(self.now+LATENCY,self.ack,t,aid,b,tried,payload)
    def ack(self,t,aid,b,tried,payload):
        if b:
            self.registry[aid]['queue']=b['end']; t['assigned_at']=self.now; self.pending=False; self.dispatch()
        elif tried is not None:
            self.registry[aid]={'busy':payload['busy_until'],'queue':payload['queue_until']}; self.central(t,tried)
        else:self.unassigned(t,'award invalidated by local load')
    def unassigned(self,t,reason):
        t['status']='unassigned'; t['reason']=reason; self.log('unassigned',t['id'],reason=reason); self.pending=False; self.dispatch()
    def start(self,t,aid): t['status']='executing'; self.log('start',t['id'],agent=aid)
    def finish(self,t,aid):
        output,ok=self.agents[aid].perform(t)
        self.bus.send(aid,'planning_agent','RESULT' if ok else 'FAILURE',t['id'],{'verified_locally':ok,'result':output})
        self.clock.at(self.now+LATENCY,self.receive_result,t,output,ok)
    def receive_result(self,t,output,ok):
        from .tools import verify
        verified=ok and verify(t['kind'],t['input'],output)
        t['result']=output; t['verified_at']=self.now; t['status']='awaiting_review' if verified else 'failed'
        self.log('verified' if verified else 'verification_failed',t['id'],result=output); self.dispatch()
    def run(self):
        self.clock.run()
        for t in self.tasks.values():
            if t['status']=='queued': t['status']='unassigned'; t['reason']='unresolved dependency'; self.log('unassigned',t['id'],reason=t['reason'])
        return self.report()
    def report(self):
        ts=list(self.tasks.values()); done=[t for t in ts if t['status'] in ('approved','awaiting_review')]; count=len(ts)
        start=min((t['confirmed_at'] for t in ts),default=0); end=max((t['verified_at'] for t in done),default=start); span=max(0,end-start)
        counts=Counter(m['performative'] for m in self.bus.messages); byte_count=sum(m['bytes'] for m in self.bus.messages)
        violations=[]
        for a in self.agents.values():
            for i,b in enumerate(a.reservations):
                t=self.tasks[b['task_id']]
                if b['end']>t['deadline']+1e-6 or b['cost']>t['budget'] or t['kind'] not in a.profile or b['start']<t['confirmed_at']: violations.append(t['id'])
                if i and b['start']<a.reservations[i-1]['end']-1e-6: violations.append(t['id']+':overlap')
                if any(self.tasks[d].get('verified_at',float('inf'))>b['start'] for d in t['dependencies']): violations.append(t['id']+':dependency')
        if len({x['task_id'] for x in self.assignments})!=len(self.assignments): violations.append('duplicate reservation')
        avg=lambda x: statistics.mean(x) if x else 0.
        metrics={'confirmed':count,'assigned':len(self.assignments),'verified':len(done),'approved':sum(t['status']=='approved' for t in ts),
                 'unassigned':sum(t['status']=='unassigned' for t in ts),'assignment_rate':len(self.assignments)/count if count else 0,
                 'makespan_min':span,'assign_latency_min':avg([t['assigned_at']-t['confirmed_at'] for t in ts if 'assigned_at' in t]),
                 'flow_time_min':avg([t['verified_at']-t['confirmed_at'] for t in done]), 'messages':len(self.bus.messages),'bytes':byte_count,
                 'coord_cost':round(len(self.bus.messages)*.02+byte_count*.00001,6), 'execution_cost':sum(b['cost'] for b in self.assignments),
                 'utilization':sum(b['duration'] for b in self.assignments)/(len(self.agents)*span) if span else 0,
                 'hard_violations':len(violations),'blocked_external':self.blocked,'duplicates':self.duplicates}
        return {'mode':self.mode,'metrics':metrics,'message_counts':dict(counts),'violations':violations,'tasks':ts,'assignments':self.assignments,'trace':self.trace}

def run(mode,scenario='routine',seed=42,events=None):
    return Simulation(mode,generate(scenario,seed) if events is None else events).run()
