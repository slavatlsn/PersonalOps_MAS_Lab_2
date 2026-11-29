from dataclasses import dataclass, field
from .tools import execute, verify

@dataclass
class GoalSteward:
    id: str
    priority: int
    text: str
    tasks: set = field(default_factory=set)
    def propose(self, task):
        self.tasks.add(task['id'])
        return {'priority':self.priority, 'deadline':task['deadline'], 'reason':f'Продвижение подтверждённой цели: {self.text}'}

@dataclass
class ExecutionAgent:
    id: str
    profile: dict
    queue_until: float = 0
    busy_until: float = 0
    reservations: list = field(default_factory=list)
    def offer(self, task, at, *, queue=None, busy=None):
        if task['kind'] not in self.profile: return None, 'capability'
        speed, rate, confidence = self.profile[task['kind']]
        duration = round(task['duration']*speed, 4)
        start = max(at, self.queue_until if queue is None else queue, self.busy_until if busy is None else busy)
        end = round(start+duration, 6); cost = round(duration*rate, 4)
        if cost > task['budget']: return None, 'budget'
        if end > task['deadline']+1e-8: return None, 'deadline'
        return {'agent':self.id,'start':round(start,6),'end':end,'duration':duration,'cost':cost,'confidence':confidence}, ''
    def reserve(self, task, now):
        bid, reason = self.offer(task, now)
        if bid:
            self.queue_until=bid['end']; self.reservations.append(dict(bid,task_id=task['id']))
        return bid, reason
    def perform(self, task):
        output=execute(task['kind'],task['input'],self.profile)
        return output,verify(task['kind'],task['input'],output)

def rank(bid, task, now):
    # Same score in both mechanisms: normalized latency, cost and uncertainty.
    return (.65*(bid['end']-now)/max(task['deadline']-now,1e-6)+.25*bid['cost']/task['budget']+.10*(1-bid['confidence']),bid['agent'])
