"""E02. Только чтение Google Drive. Исходные файлы остаются в памяти."""
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile
from collections import Counter
from http.client import HTTPSConnection, HTTPException
from urllib.parse import parse_qs, urlsplit
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import pypdfium2 as pdf
from pypdf import PdfReader


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()


def formatted(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2).encode()


def save(path, obj):
    with path.open("xb") as f:
        f.write(formatted(obj))


def drive_id(link):
    """Разрешаем только один файл Google Drive. Сам URL из Excel не запрашиваем."""
    if not link or re.search(r"[\s,;\\]", link) or link.count("://") != 1:
        return None
    try:
        url = urlsplit(link)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc.lower() != "drive.google.com":
        return None
    if url.path in ("/open", "/uc"):
        ids = parse_qs(url.query, keep_blank_values=True).get("id", [])
        value = ids[0] if len(ids) == 1 else ""
    else:
        match = re.fullmatch(r"/file/d/([^/]+)(?:/view|/preview)?/?", url.path)
        value = match[1] if match else ""
    return value if re.fullmatch(r"[A-Za-z0-9_-]+", value) else None



class Unavailable(Exception):
    """Без URL, токенов, ответов сервера и персональных данных."""


def sheet_id(url):
    loc = urlsplit(url)
    hit = re.fullmatch(r"/spreadsheets/d/([A-Za-z0-9_-]+)(?:/.*)?", loc.path)
    if loc.scheme != "https" or loc.netloc != "docs.google.com" or not hit:
        raise ValueError("Нужна ссылка на Google Таблицу")
    return hit[1]


def download(file_id, token, *, sheet=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
        raise ValueError("Некорректный ID")
    if not token:
        url = (f"https://docs.google.com/spreadsheets/d/{file_id}/export?format=xlsx" if sheet else
               f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t")
        for _ in range(8):
            loc = urlsplit(url)
            host = loc.netloc.lower()
            if loc.scheme != "https" or not (host in {"docs.google.com", "drive.google.com",
                    "drive.usercontent.google.com"} or host.endswith(".googleusercontent.com")):
                raise Unavailable("access_denied")
            conn = HTTPSConnection(host, timeout=60)
            try:
                conn.request("GET", loc.path + ("?" + loc.query if loc.query else ""))
                response = conn.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.getheader("Location") or "")
                    continue
                if response.status != 200:
                    raise Unavailable({401: "access_denied", 403: "access_denied", 404: "not_found",
                                       429: "rate_limit"}.get(response.status, f"http_{response.status}"))
                if "text/html" in (response.getheader("Content-Type") or "").lower():
                    raise Unavailable("google_html_page")
                return response.read()
            except (OSError, HTTPException):
                raise Unavailable("network_error") from None
            finally:
                conn.close()
        raise Unavailable("redirect_loop")
    suffix = ("/export?mimeType=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              if sheet else "?alt=media&supportsAllDrives=true")
    conn = HTTPSConnection("www.googleapis.com", timeout=60)
    try:
        conn.request("GET", "/drive/v3/files/" + file_id + suffix,
                     headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        if response.status != 200:
            reason = {401: "auth_error", 403: "access_denied", 404: "not_found",
                      429: "rate_limit"}.get(response.status, f"http_{response.status}")
            raise Unavailable(reason)
        return response.read()
    except (OSError, HTTPException):
        raise Unavailable("network_error") from None
    finally:
        conn.close()


def page(n, text):
    return dict(page=n, field=None, text=text.replace("\r\n", "\n").replace("\r", "\n"))


def quality(text):
    if not text.strip():
        return "empty"
    if any(x in text for x in ("\ufffd", "\x00", "(cid:")):
        return "encoding"
    return "ok"


def pdf_pages(raw):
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
        if not count:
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
        # У колонтитулов и сносок нет однозначной привязки к странице в XML.
        extra = {}
        for name in sorted(z.namelist()):
            if re.fullmatch(r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml", name):
                part = "\n".join("".join(t.text or "" for t in p.iter(w+"t"))
                                 for p in xml(name).iter(w+"p"))
                if part.strip():
                    extra[name] = part
        if not any(t.strip() for t in texts) and any(n.startswith("word/media/") for n in z.namelist()):
            return [page(1, "")], ["scan_candidate"], ["docx_xml"], "pagination_unverified", extra
        return ([page(i,t) for i,t in enumerate(texts,1)],
                list(map(quality,texts)), ["docx_xml"]*len(texts),
                "cached_docx" if reliable else "pagination_unverified", extra)



def render_docx(raw, executable):
    """Локальный PDF-снимок для воспроизводимой пагинации доверенных DOCX."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            if name.endswith(".rels"):
                rels = ET.fromstring(z.read(name))
                if any(r.get("TargetMode") == "External" and not r.get("Type", "").endswith("/hyperlink")
                       for r in rels):
                    raise ValueError("external resource")
            if name.lower().endswith("vbaproject.bin") or name.startswith("word/embeddings/"):
                raise ValueError("active content")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "input.docx"
        source.write_bytes(raw)
        subprocess.run([executable, "-env:UserInstallation=" + (root / "profile").as_uri(),
                        "--headless", "--convert-to", "pdf", "--outdir", tmp, str(source)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return (root / "input.pdf").read_bytes()


def extract(raw):
    kind = "pdf" if b"%PDF-" in raw[:1024] else "docx" if raw.startswith(b"PK") else "unknown"
    obj = dict(file_hash=digest(raw), format=kind, segments=[], status="unsupported")
    if kind == "unknown":
        return obj
    try:
        if kind == "pdf":
            pages, flags, methods, mode = pdf_pages(raw)
        else:
            pages, flags, methods, mode, extra = docx_pages(raw)
            obj["unpaged_parts"] = extra
            if os.environ.get("SOFFICE"):
                try:
                    rendered = render_docx(raw, os.environ["SOFFICE"])
                    converted, checks, readers, _ = pdf_pages(rendered)
                    if not any(s["text"].strip() for s in converted) or "page_error" in checks:
                        raise ValueError("render")
                    obj.update(xml_segments=pages, rendered_sha256=digest(rendered))
                    pages, flags, methods, mode = converted, checks, readers, "rendered_pdf"
                except Exception:
                    obj["render_error"] = True
        has_text = any(p["text"].strip() for p in pages)
        status = "ok" if has_text else "no_text"
        if not has_text and "scan_candidate" in flags:
            status = "scan_candidate"
        if "page_error" in flags:
            status = "partial_read" if has_text else "read_error"
        obj.update(segments=pages, flags=flags, methods=methods, pagination=mode,
                   status=status, text_version=digest(encoded(pages)))
    except PermissionError:
        obj["status"] = "encrypted"
    except Exception:
        obj["status"] = "read_error"
    return obj


def process(rows, fetch, out):
    """Одна запись журнала на каждую связь. Повторный ID не требует нового GET."""
    texts = out / "texts"
    texts.mkdir()
    attempted, documents, journal, seen = {}, {}, [], set()
    link_index = 0
    for row in rows:
        refs = row["urls"] or [None]
        for url in refs:
            record = {k: row[k] for k in ("cohort_id", "candidate_id", "application_id", "source_row")}
            link_index += int(bool(url))
            record.update(link_index=link_index if url else None, access="unchecked", duplicate=False)
            journal.append(record)
            key = drive_id(url)
            if not key:
                record["status"] = "invalid_url" if row["cv"] else "missing_url"
                continue
            record["document_id"] = key
            if key not in attempted:
                try:
                    raw = fetch(key)
                except Unavailable as e:
                    attempted[key] = {"access": str(e), "status": "unavailable"}
                else:
                    sha = digest(raw)
                    if sha not in documents:
                        doc = extract(raw)
                        save(texts / (sha + ".json"), doc)
                        documents[sha] = {k: v for k, v in doc.items()
                                          if k not in ("segments", "unpaged_parts", "xml_segments")}
                    attempted[key] = dict(documents[sha], access="ok", duplicate=sha in seen)
                    seen.add(sha)
            else:
                record["duplicate"] = attempted[key]["access"] == "ok"
            duplicate = record["duplicate"]
            record.update(attempted[key])
            record["duplicate"] |= duplicate
    save(out / "journal.json", journal)
    lines = ["# E02 · Все ссылки", "", "Состав выборки предварительный. Итоговый состав фиксирует E05 в edition/manifest.json."]
    for season in sorted({r["cohort_id"] for r in rows}):
        entries = [r for r in journal if r["cohort_id"] == season]
        lines.append(f"\n## {season}\n")
        for field in ("access", "status", "format", "pagination"):
            counts = Counter(r[field] for r in entries if field in r)
            lines.append(f"- {field} — " + ", ".join(f"{k} {v}" for k, v in counts.items()))
        flags = Counter(f for r in entries for f in r.get("flags", []))
        lines.append("- Страницы — " + ", ".join(f"{k} {v}" for k, v in flags.items()))
        lines.append(f"- Повторы файлов, включая предыдущий сезон — {sum(r['duplicate'] for r in entries)}")
    (out / "E02.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return journal
