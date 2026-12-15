import unittest
from run import segments, evaluate
from group import process

class Stub:
    def __init__(self,*answers):
        self.answers=iter(answers)
        self.prompts=[]
        self.trace=[]

    def choose(self,prompt,count):
        self.prompts.append(prompt)
        self.trace.append({"prompt":prompt})
        choice=next(self.answers)
        assert choice in range(count)
        return choice

class TestDecision(unittest.TestCase):
    def test_group_scope_and_review(self):
        api=Stub(2,1,1,1,1,0)
        row,=process([("demo","ML-2.2",{"cv":"Иной проект.","form":"Удалил выбросы."})],api)
        self.assertEqual(row["fields"],{"prep":"E2","features":None})
        self.assertTrue(row["conflict"] and row["defer"])
        self.assertTrue(all("Иной проект" not in p for p in api.prompts[1:]))

    def test_skip_is_retained(self):
        result=evaluate({"cv":"Просто список навыков"},"ML-2.2",Stub(0,0))
        self.assertEqual(result["evidence"],[])
        self.assertEqual(result["state"],"INSUFFICIENT")

    def test_only_selected_text(self):
        api=Stub(2,0,1,0)
        result=evaluate({"cv":"Чужие данные. Заполнил пропуски."},"ML-2.2",api)
        self.assertEqual(result["evidence"][0]["quote"],"Заполнил пропуски.")
        self.assertNotIn("Чужие данные",api.prompts[-1])
        self.assertIsNone(result["fields"]["features"])

    def test_repeated_offsets_decimal(self):
        text="  F1 0.85.\nF1 0.85. ROC-AUC 0,87"
        rows=segments({"cv":text})
        self.assertEqual([r["quote"] for r in rows],["F1 0.85.","F1 0.85.","ROC-AUC 0,87"])
        self.assertNotEqual(rows[0]["start"],rows[1]["start"])
        for r in rows:
            self.assertEqual(text[r["start"]:r["end"]],r["quote"])
