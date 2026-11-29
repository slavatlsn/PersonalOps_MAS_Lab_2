"""Paired experiments with immutable event streams and reproducible bootstrap CIs."""
import argparse,csv,json,hashlib,statistics,random
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode
from .scenarios import CASES, generate
from .engine import MODES, run

KEYS=['assignment_rate','makespan_min','assign_latency_min','flow_time_min','messages','bytes','coord_cost','execution_cost','utilization','hard_violations']
def fetch_events(base,scenario,seed):
    rows=[]; after=0
    while True:
        with urlopen(base.rstrip('/')+'/mock/events?'+urlencode({'scenario':scenario,'seed':seed,'after':after,'limit':25}),timeout=10) as r: p=json.load(r)
        rows.extend(p['events']);after=p['next_after']
        if not p['has_more']:return rows

def write_csv(path,rows):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def main():
    p=argparse.ArgumentParser();p.add_argument('--repeats',type=int,default=30);p.add_argument('--seed',type=int,default=42);p.add_argument('--out',type=Path,default=Path('results'));p.add_argument('--api');p.add_argument('--scenario',choices=list(CASES));a=p.parse_args()
    if a.repeats<1:p.error('repeats >= 1')
    a.out.mkdir(parents=True,exist_ok=True); rows=[]; summary=[]; deltas=[]
    for scenario in ([a.scenario] if a.scenario else CASES):
        paired=[]
        for seed in range(a.seed,a.seed+a.repeats):
            events=fetch_events(a.api,scenario,seed) if a.api else generate(scenario,seed)
            digest=hashlib.sha256(json.dumps(events,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            pair=[]
            for mode in MODES:
                r=run(mode,events=events);m=r['metrics'];assert not r['violations'],r['violations'];pair.append(m)
                rows.append(dict(scenario=scenario,seed=seed,mode=mode,event_sha256=digest,**m))
                if seed==a.seed:
                    (a.out/f'{scenario}_{mode}.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
            if seed==a.seed:(a.out/f'{scenario}_events.json').write_text(json.dumps(events,ensure_ascii=False,indent=2),encoding='utf-8')
            paired.append(pair)
        for i,mode in enumerate(MODES):
            for k in KEYS:
                v=[pair[i][k] for pair in paired];summary.append(dict(scenario=scenario,mode=mode,metric=k,n=len(v),mean=statistics.mean(v),sd=statistics.stdev(v) if len(v)>1 else 0))
        for k in KEYS:
            v=[pair[1][k]-pair[0][k] for pair in paired]; rng=random.Random(2026)
            boot=sorted(statistics.mean(rng.choices(v,k=len(v))) for _ in range(2000));deltas.append(dict(scenario=scenario,metric=k,delta_mean=statistics.mean(v),ci_low=boot[49],ci_high=boot[1949]))
    write_csv(a.out/'runs.csv',rows);write_csv(a.out/'summary.csv',summary);write_csv(a.out/'paired_deltas.csv',deltas)
    print(f'{len(rows)} runs; all hard invariants passed; {a.out}')
    for s in dict.fromkeys(r['scenario'] for r in rows):
        print(s,[(m,round(next(r['mean'] for r in summary if r['scenario']==s and r['mode']==m and r['metric']=='assignment_rate')*100,1)) for m in MODES])
if __name__=='__main__':main()
