"""Hybrid retrieval with independent textual entailment gate and B4."""
import argparse, getpass, json, os, sys
from pathlib import Path
import requests
import torch
from transformers import AutoTokenizer, AutoModel, AutoModelForSequenceClassification

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent/'pipeline'),str(HERE.parent/'b4')]
from retrieve import BM25
from run import segments
from run_b4 import assess,load_json

class Search:
 def __init__(self):
  self.et=AutoTokenizer.from_pretrained('intfloat/multilingual-e5-small')
  self.em=AutoModel.from_pretrained('intfloat/multilingual-e5-small').eval()
  self.rt=AutoTokenizer.from_pretrained('cross-encoder/mmarco-mMiniLMv2-L12-H384-v1')
  self.rm=AutoModelForSequenceClassification.from_pretrained('cross-encoder/mmarco-mMiniLMv2-L12-H384-v1').eval()
 def embed(self,texts):
  t=self.et(texts,padding=True,truncation=True,max_length=512,return_tensors='pt')
  with torch.inference_mode(): h=self.em(**t).last_hidden_state
  mask=t['attention_mask'].unsqueeze(-1); return torch.nn.functional.normalize((h*mask).sum(1)/mask.sum(1),dim=1)
 def rank(self,query,rows,k=8):
  if not rows:return []
  docs=[r['quote'] for r in rows]
  if getattr(self,'_docs',None)!=docs:
   vectors=self.embed(['passage: '+d for d in docs])
   self._docs,self._bm,self._vectors=docs,BM25(docs),vectors
  bm=self._bm
  lex=[bm.score(query,i) for i in range(len(docs))]
  emb=(self.embed(['query: '+query]) @ self._vectors.T)[0].tolist()
  score=[0.0]*len(docs)
  for values in (lex,emb):
   for pos,i in enumerate(sorted(range(len(docs)),key=lambda i:values[i],reverse=True),1):score[i]+=1/(60+pos)
  pool=sorted(range(len(docs)),key=lambda i:score[i],reverse=True)[:min(20,len(docs))]
  x=self.rt([query]*len(pool),[docs[i] for i in pool],padding=True,truncation=True,max_length=512,return_tensors='pt')
  with torch.inference_mode(): logits=self.rm(**x).logits.reshape(-1).tolist()
  return [dict(rows[i],retrieval_score=score[i],rerank_score=s) for i,s in sorted(zip(pool,logits),key=lambda p:p[1],reverse=True)[:k]]

def call(key,system,user):
 verification=isinstance(user,list)
 string={'type':'string'}
 obj=lambda props:{'type':'object','properties':props,'required':list(props),'additionalProperties':False}
 fact=obj({'claim':string,'evidence_ids':{'type':'array','items':string},'criteria':{'type':'array','items':string},'event_id':{'type':['string','null']},'actor':{'type':'string','enum':['candidate','team','other','unknown']},'action':string,'object':{'type':['string','null']}})
 schema=obj({'results':{'type':'array','items':obj({'index':{'type':'integer'},'label':{'type':'string','enum':['ENTAILED','CONTRADICTED','UNKNOWN']}})}}) if verification else obj({'facts':{'type':'array','items':fact},'applicability':obj({'C3':{'type':['boolean','null']}})})
 model='openai/gpt-4o-mini' if verification else 'anthropic/claude-haiku-4-5'
 format={'type':'json_schema','json_schema':{'name':'verification' if verification else 'facts','strict':True,'schema':schema}}
 for attempt in range(3):
  r=requests.post('https://api.proxyapi.ru/v1/chat/completions',headers={'Authorization':'Bearer '+key},json={'model':model,'response_format':format,'temperature':0,'max_tokens':1800,'messages':[{'role':'system','content':system},{'role':'user','content':json.dumps(user,ensure_ascii=False)}]},timeout=90,allow_redirects=False)
  r.raise_for_status(); d=r.json(); s=d['choices'][0]['message']['content'].strip(); s=s.removeprefix('```json').removeprefix('```').removesuffix('```').strip()
  try:
   from jsonschema import validate
   parsed=json.loads(s); validate(parsed,schema);return parsed,d.get('usage',{})
  except (json.JSONDecodeError, __import__('jsonschema').exceptions.ValidationError):continue
 raise ValueError('Model returned invalid JSON')

def run(docs,key,search,requirement=None):
 rows=segments(docs); rubric=load_json(HERE.parent/'dasha-pr66/criteria.json'); outputs=[]
 for req in rubric['requirements']:
  if requirement and req['requirement_id']!=requirement:continue
  candidates={}
  for c in req['criteria']:
   for r in search.rank(c['description']+' '+(c.get('example') or ''),rows):candidates[r['id']]=r
  evidence=list(candidates.values()); lookup={e['id']:e for e in evidence}
  facts,usage=call(key,'Верни только JSON: {"facts":[{"claim":"атомарное утверждение", "evidence_ids":["E1"], "criteria":["C1"], "event_id":null, "actor":"candidate|team|other|unknown", "action":"текст", "object":null}], "applicability":{}}. Факты только из цитат, отдельный факт на действие. event_id только при явной связи, иначе null. Не считай знание и планы выполненным действием. Для неизвестной применимости C3 используй null.',{'requirement':req,'evidence':evidence})
  valid=[]
  for f in facts.get('facts',[]):
   if not isinstance(f,dict) or not f.get('claim') or not f.get('evidence_ids') or any(x not in lookup for x in f['evidence_ids']):continue
   if any(x not in {c['criterion_id'] for c in req['criteria']} for x in f.get('criteria',[])):continue
   valid.append(f)
  verdicts=[]
  if valid:
   verdicts,_=call(key,'Для каждого утверждения независимо оцени только приведенные цитаты. Верни JSON {"results":[{"index":0,"label":"ENTAILED|CONTRADICTED|UNKNOWN"}]}. Если исполнитель, действие или связь не доказаны явно, выбери UNKNOWN. Не добавляй выводы из общих знаний.',[{'index':i,'claim':f['claim'],'quotes':[lookup[x]['quote'] for x in f['evidence_ids']]} for i,f in enumerate(valid)])
   verdicts=verdicts.get('results',[])
  labels={v.get('index'):v.get('label') for v in verdicts if isinstance(v,dict)}
  b4facts=[]
  for i,f in enumerate(valid):
   if labels.get(i)!='ENTAILED':continue
   b4facts.append({'fact_id':'F'+str(i+1),'evidence_ids':f['evidence_ids'],'project_id':f.get('event_id') or None,'supported_criteria':f.get('criteria',[]),'conflict':False})
  ev=[{'evidence_id':e['id'],'quote':e['quote'],'source':{'document_id':e['document'],'start':e['start'],'end':e['end']}} for e in evidence]
  app=facts.get('applicability',{}); app=app if isinstance(app,dict) else {}
  app={k:v for k,v in app.items() if k in {c['criterion_id'] for c in req['criteria'] if c.get('applicable_when','always')!='always'} and (v is None or type(v) is bool)}
  document={'candidate_id':'profile','requirement_id':req['requirement_id'],'evidence':ev,'extracted_facts':b4facts,'applicability':app}
  assessment=assess(document,rubric)
  outputs.append({'requirement':req['requirement_id'],'candidates':evidence,'facts':valid,'verification':verdicts,'assessment':assessment,'review_required':True,'usage':usage})
 return outputs

def main():
 p=argparse.ArgumentParser();p.add_argument('--input',required=True,type=Path);p.add_argument('--output',required=True,type=Path);args=p.parse_args()
 docs=json.loads(args.input.read_text(encoding='utf-8-sig'));assert set(docs)=={'cv','form'} and all(isinstance(v,str) for v in docs.values())
 key=os.environ.get('PROXYAPI_KEY') or getpass.getpass('ProxyAPI key: ')
 result=run(docs,key,Search());args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
if __name__=='__main__':main()
