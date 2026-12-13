import io
import unittest
import tempfile
import zipfile
from pathlib import Path
from extract import extract, inventory, load, private, version, page, offline
from prepare import resolve
from reportlab.pdfgen.canvas import Canvas
from docx import Document


def demo():
    pdf=io.BytesIO()
    c=Canvas(pdf,invariant=True)
    for line in ["Data cleaning and feature design for a fictional experiment.",
                 "Trained and evaluated a model on synthetic samples."]:
        c.drawString(55,700,line)
        c.showPage()
    c.save()
    doc=Document()
    doc.add_paragraph("Prepared an evaluation set using synthetic examples.")
    doc.add_page_break()
    doc.add_paragraph("Compared two models and checked for duplicate records.")
    buf=io.BytesIO()
    doc.save(buf)
    return pdf.getvalue(),buf.getvalue()


class OfflineTests(unittest.TestCase):
    def test_demo(self):
        pdf,word=demo()
        for data in [pdf,word]:
            d=extract(data)
            self.assertEqual(len(d["segments"]),2)
            self.assertEqual(d["segments"][1]["page"],2)
            self.assertIn("model",d["segments"][1]["text"])
            self.assertEqual(d["text_version"],version(d["segments"]))
        self.assertEqual(extract(word)["pagination"],"pagination_unverified")

    def test_duplicate(self):
        with tempfile.TemporaryDirectory() as t:
            z=Path(t)/"sample.zip"
            with zipfile.ZipFile(z,"w") as archive:
                archive.writestr("fictional.pdf",demo()[0])
            dest=Path(t)/"out"
            inventory(dest,[z,z])
            self.assertEqual([x["duplicate"] for x in load(dest/"inventory.json")],[False,True])

    def test_errors(self):
        self.assertEqual(extract(b"%PDF-1.4 faulty")["status"],"read_error")
        self.assertEqual(extract(b"PKfaulty")["status"],"read_error")
        self.assertEqual(extract(b"invalid")["status"],"unsupported")

    def test_isolation(self):
        with self.assertRaises(PermissionError):
            offline("socket.connect",())
        with self.assertRaises(ValueError):
            private(Path(__file__).parent/"data")

    def test_version(self):
        self.assertNotEqual(version([page(1,"🧪Ж")]),version([page(1,"🧪 Ж")]))

    def test_collision(self):
        items=[({"cohort_id":"a"},None,None,None)]*12
        m=[[(dict(index=i,season="a",file_hash="test"),1,True,False,3600)] for i in range(12)]
        m[0]=m[1]
        m[2]=[]
        m[3][0]=(m[3][0][0],0,True,False,3600)
        journal,_=resolve(items,m)
        self.assertEqual([r["match"] for r in journal[:5]],
                         ["ambiguous","ambiguous","unresolved","provisional","corroborated"])


if __name__=="__main__":
    unittest.main()
