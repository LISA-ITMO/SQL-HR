import unittest
from e05 import pairs
from overlap import Graph,repositories
from privacy import clean,deny,private,digest,encoded
from pathlib import Path


class Checks(unittest.TestCase):
    def test_pairs(self):
        for size in (12,18,30):
            self.assertEqual(len(pairs(range(size))),4*size)
        with self.assertRaises(ValueError):
            pairs(["same","same"])

    def test_repository(self):
        self.assertEqual(repositories("github.com/sample-lab/toy.git/tree/main"),
                         repositories("GITHUB.COM/sample-lab/toy"))
        self.assertFalse(repositories("github.com/sample-lab"))

    def test_transitive_project(self):
        g=Graph()
        g.content("a",'проект «Учебный макет»',"form")
        g.content("b",'проект «Учебный макет»',"cv")
        g.put("b","file","synthetic")
        g.put("c","file","synthetic")
        g.finish()
        self.assertEqual(g.find("a"),g.find("c"))

    def test_generic_topic(self):
        g=Graph()
        for p in ["a","b"]:
            g.content(p,"Python, ML Engineer, «Анализ данных»","form")
        g.finish()
        self.assertNotEqual(g.find("a"),g.find("b"))
        self.assertIn("b",g.weak["a"])

    def test_similar_docs(self):
        g=Graph()
        sample=" ".join("token"+str(i) for i in range(90))
        g.content("a",sample,"cv")
        g.content("b",sample+" edited","cv")
        g.finish()
        self.assertIn("near_document",g.edges["a","b"])

    def test_redact(self):
        raw="Заголовок\nУчебныйПрофиль\n"+"demo"+"@"+"example.invalid\n"+"0"*10+"\nСравнил модели."
        masked,log=clean(raw,{"учебныйпрофиль"},True)
        self.assertEqual(len(log),4)
        self.assertEqual(masked.splitlines(),["[скрыто]"]*4+["Сравнил модели."])
        self.assertNotEqual(digest(encoded(raw)),digest(encoded(masked)))

    def test_private(self):
        with self.assertRaises(ValueError):
            private(Path(__file__).parent)
        with self.assertRaises(PermissionError):
            deny("socket.connect",())


if __name__=="__main__":
    unittest.main()
