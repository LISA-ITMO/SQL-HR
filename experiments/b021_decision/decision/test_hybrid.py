import sys,unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import hybrid

class FakeSearch:
 def rank(self,q,rows,k=8):return rows

class PipelineTest(unittest.TestCase):
 def test_entailment_gate_and_offsets(self):
  def fake(key,system,user):
   if 'results' in system:return {'results':[{'index':0,'label':'UNKNOWN'}]},{}
   return {'facts':[{'claim':'лично выбрал','evidence_ids':['E1'],'criteria':['C1'],'event_id':None}], 'applicability':{}},{}
  docs={'cv':'Команда обучила CatBoost.','form':''}
  with patch.object(hybrid,'call',fake):rows=hybrid.run(docs,'fake',FakeSearch())
  self.assertEqual(len(rows),4)
  for r in rows:
   self.assertEqual(r['assessment']['extracted_facts'],[])
   e=r['candidates'][0];self.assertEqual(docs[e['document']][e['start']:e['end']],e['quote'])
   self.assertTrue(r['review_required'])
 def test_empty_documents(self):
  with patch.object(hybrid,'call',return_value=({'facts':[],'applicability':{}},{})):
   rows=hybrid.run({'cv':'','form':''},'fake',FakeSearch())
  self.assertEqual(len(rows),4)

if __name__=='__main__':unittest.main()
