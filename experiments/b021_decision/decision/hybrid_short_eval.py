import sys,getpass,json,time
from pathlib import Path
from hybrid_short import run
from cases import CASES
root=Path(__file__).parent
old={r['id']:r for r in map(json.loads,(root/'hybrid_cases.jsonl').read_text(encoding='utf8').splitlines())}
class CachedSearch:
 def __init__(self,items):self.items=items
 def rank(self,query,rows,k=8):return self.items
key=getpass.getpass('Key: ')
with (root/'hybrid_utf8_cases.jsonl').open('x',encoding='utf8') as f:
 for c in CASES:
  try:
   x=run({'cv':c['cv'],'form':c['application']},key,CachedSearch(old[c['id']]['evidence']),c['requirement_id'])[0];a=x['assessment']['assessment'];row={'id':c['id'],'expected':c['state'],'actual':a['state'],'conflict':a['conflict_status'],'defer':a['defer_to_human'],'facts':x['facts'],'verification':x['verification'],'criterion_tasks':x['criterion_tasks'],'criterion_checks':x['criterion_checks'],'evidence':x['candidates'],'usage':x['usage']}
  except Exception as e:row={'id':c['id'],'error':type(e).__name__+': '+str(e)[:200]}
  print(json.dumps(row,ensure_ascii=False),file=f,flush=True);print(c['id'],row.get('actual',row.get('error')),flush=True)
