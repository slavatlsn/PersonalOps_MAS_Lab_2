"""Read-only fixture tools; no arbitrary commands, network, or external publishing."""

def execute(kind, data, allowed):
    if kind not in allowed: raise PermissionError(kind)
    if kind == 'research':
        return {'summary': ' '.join(x['text'] for x in data['documents']), 'sources': [x['id'] for x in data['documents']]}
    if kind == 'draft':
        return {'recipient': data['recipient'], 'draft': data['topic']+'\n'+'\n'.join(data['facts']), 'sent': False}
    if kind == 'calendar':
        lo, hi = data['window']; length = data['duration']
        for start in range(lo, hi-length+1):
            if all(start+length<=a or start>=b for a,b in data['busy']): return {'slot':[start,start+length], 'committed':False}
        return {'slot':None, 'committed':False}
    if kind == 'budget':
        return {'total':sum(x['qty']*x['price'] for x in data['items']), 'currency':'RUB', 'paid':False}
    if kind == 'audit':
        return {'open_ids':[x['id'] for x in data['items'] if not x['done']], 'count':sum(not x['done'] for x in data['items'])}
    raise ValueError(kind)

def verify(kind, data, result):
    if kind == 'research': return set(result['sources']) == {x['id'] for x in data['documents']} and all(x['text'] in result['summary'] for x in data['documents'])
    if kind == 'draft': return result['sent'] is False and result['recipient']==data['recipient'] and all(x in result['draft'] for x in [data['topic'], *data['facts']])
    if kind == 'calendar':
        s=result['slot']; lo,hi=data['window']; d=data['duration']
        feasible=lambda a: all(a+d<=x or a>=y for x,y in data['busy'])
        return result['committed'] is False and (not any(feasible(a) for a in range(lo,hi-d+1)) if s is None else lo<=s[0]<s[1]<=hi and s[1]-s[0]==d and feasible(s[0]))
    if kind == 'budget': return result['paid'] is False and result['currency']=='RUB' and result['total']==sum([x['price'] for x in data['items'] for _ in range(x['qty'])])
    if kind == 'audit': return set(result['open_ids'])=={x['id'] for x in data['items'] if x['done'] is False} and result['count']==len(result['open_ids'])
    return False
