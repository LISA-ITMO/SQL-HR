"""Offline extraction. Never open external relationships or embedded objects."""
import hashlib
import io
import json
import logging
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def offline(event, args):
    if event.startswith(("socket.", "urllib.", "http.client.", "ftplib.", "webbrowser.")):
        raise PermissionError("offline")


sys.addaudithook(offline)
logging.disable(logging.CRITICAL)

import pypdfium2 as pdf
from pypdf import PdfReader

LIMIT = 64 * 1024**2


def sha(b):
    return hashlib.sha256(b).hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def version(segments):
    return sha(json.dumps(segments, sort_keys=True, ensure_ascii=False).encode())


def page(n, text):
    return dict(page=n, field=None, text=text)


def quality(text):
    if not text.strip():
        return "empty"
    if text.count("\ufffd") + text.count("\x00") > len(text)*.01 or "(cid:" in text:
        return "encoding"
    if sum(c.isalpha() for c in text) < 30:
        return "sparse"
    return "ok"


def pdf_pages(raw, digest, images):
    pages, flags, methods = [], [], []
    fallback = None
    try:
        doc = pdf.PdfDocument(raw)
    except pdf.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise PermissionError from None
        doc = None
        fallback = PdfReader(io.BytesIO(raw))
        if fallback.is_encrypted:
            raise PermissionError
    try:
        count = len(doc) if doc is not None else len(fallback.pages)
        if not 0 < count <= 300:
            raise ValueError
        for i in range(count):
            text, method, p, status = "", "none", None, "page_error"
            try:
                if doc is not None:
                    p = doc[i]
                    tp = p.get_textpage()
                    text = tp.get_text_bounded()
                    tp.close()
                    method = "pdfium"
                    status = quality(text)
            except Exception:
                pass
            if status != "ok":
                try:
                    if fallback is None:
                        fallback = PdfReader(io.BytesIO(raw))
                    alt = fallback.pages[i].extract_text() or ""
                    if quality(alt) == "ok" or (not text and alt):
                        text, method, status = alt, "pypdf", quality(alt)
                    elif method == "none":
                        status = "empty"
                except Exception:
                    pass
            if p is not None:
                try:
                    if status != "ok" and (status == "encoding" or any(
                            o.type == pdf.raw.FPDF_PAGEOBJ_IMAGE for o in p.get_objects())):
                        status = "scan_candidate" if status != "encoding" else status
                        if images:
                            bitmap = p.render(scale=2100/max(p.get_size()))
                            bitmap.to_pil().save(images/f"{digest}_{i+1}.png")
                            bitmap.close()
                except Exception:
                    status = "render_error"
                finally:
                    p.close()
            pages.append(page(i+1, text))
            flags.append(status)
            methods.append(method)
    finally:
        if doc is not None:
            doc.close()
    return pages, flags, methods, "pdf"


def docx_pages(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(x.file_size for x in z.infolist()) > LIMIT:
            raise ValueError
        if "word/document.xml" not in z.namelist():
            raise ValueError
        def xml(name):
            b = z.read(name)
            if b"<!DOCTYPE" in b:
                raise ValueError
            return ET.fromstring(b)
        body = xml("word/document.xml")
        total = None
        if "docProps/app.xml" in z.namelist():
            try:
                total = int(xml("docProps/app.xml").findtext("{*}Pages", "0"))
            except (TypeError, ValueError):
                pass
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        cached = any(True for _ in body.iter(w+"lastRenderedPageBreak"))
        chunks = [[]]
        for el in body.iter():
            if el.tag == w+"t":
                chunks[-1].append(el.text or "")
            elif el.tag == w+"tab":
                chunks[-1].append("\t")
            elif el.tag == w+"lastRenderedPageBreak" or (
                    el.tag == w+"br" and el.get(w+"type") == "page" and not cached):
                chunks.append([])
            elif el.tag in (w+"p", w+"br", w+"cr"):
                chunks[-1].append("\n")
        texts = ["".join(c) for c in chunks]
        reliable = total == len(texts) and (cached or total == 1)
        return ([page(i,t) for i,t in enumerate(texts,1)],
                list(map(quality,texts)), ["docx_xml"]*len(texts),
                "cached_docx" if reliable else "pagination_unverified")


def extract(raw, images=None):
    digest = sha(raw)
    kind = "pdf" if b"%PDF-" in raw[:1024] else "docx" if raw.startswith(b"PK") else "unknown"
    obj = dict(file_hash=digest, format=kind, segments=[], flags=[], methods=[],
               pagination="unknown", status="unsupported")
    try:
        if kind == "unknown":
            return obj
        pages, flags, methods, mode = pdf_pages(raw,digest,images) if kind=="pdf" else docx_pages(raw)
        obj.update(segments=pages, flags=flags, methods=methods, pagination=mode)
        finish(obj)
    except PermissionError:
        obj["status"] = "locked"
    except Exception:
        obj["status"] = "read_error"
    return obj


def finish(obj):
    obj["text_version"] = version(obj["segments"])
    obj["status"] = "ok" if (obj["segments"] and set(obj["flags"]) == {"ok"}
                            and obj["pagination"] != "pagination_unverified") else "review"


def private(path):
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("local only")
    path = path.resolve()
    if any((p/".git").exists() for p in (path,*path.parents)) or path.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("private output must be outside project")
    return path


class ResumeFolder:
    """Local, read-only equivalent of the ZIP operations used by E02."""
    def __init__(self, path):
        self.root = private(path)
        self.files = {}
        self.collect(self.root)
        if not self.files:
            raise ValueError("No PDF or DOCX")

    def collect(self, folder):
        for item in sorted(folder.iterdir(), key=lambda p: p.name):
            if item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & 1024:
                raise ValueError("Linked folder entry")
            if item.is_dir():
                self.collect(item)
            elif item.is_file() and item.suffix.lower() in {".pdf", ".docx"} and not item.name.startswith("~$"):
                name = item.relative_to(self.root).as_posix()
                self.files[zipfile.ZipInfo.from_file(item, name, strict_timestamps=False)] = item

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def infolist(self):
        return list(self.files)

    def read(self, info):
        path = self.files[info]
        if not path.resolve().is_relative_to(self.root) or path.stat().st_size != info.file_size:
            raise ValueError("Folder changed during processing")
        return path.read_bytes()


def open_resumes(path):
    p = Path(path)
    if str(p).startswith(("//", "\\\\")) or p.is_symlink():
        raise ValueError("Local path required")
    return ResumeFolder(p) if p.is_dir() else zipfile.ZipFile(p)


def inventory(out, archives):
    out = private(out)
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    images, texts = out/"ocr", out/"texts"
    images.mkdir()
    texts.mkdir()
    entries = []
    for season, path in zip(("2025/26","2026/27"), archives, strict=True):
        with open_resumes(path) as z:
            for i,f in enumerate(z.infolist()):
                if f.is_dir():
                    continue
                rec = dict(season=season, index=i, name=f.filename, stamp=f.date_time,
                           file_hash="", status="archive_error")
                entries.append(rec)
                if f.file_size > LIMIT:
                    rec["status"] = "size_limit"
                    continue
                try:
                    raw = z.read(f)
                except Exception:
                    continue
                digest = sha(raw)
                dest = texts/(digest+".json")
                rec.update(file_hash=digest, duplicate=dest.exists(), status="read")
                if not dest.exists():
                    write(dest,extract(raw,images))
    write(out/"inventory.json",entries)
    print("inventory",len(entries),"unique",len(list(texts.glob("*.json"))),"ocr",len(list(images.glob("*.png"))))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("archives", type=Path, nargs=2)
    args = parser.parse_args()
    inventory(args.out,args.archives)
