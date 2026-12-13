"""Offline E01–E05 pipeline. Default input lives outside the repository."""
import argparse
import ctypes
from datetime import datetime
import importlib.util
import json
import re
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
PY = [sys.executable, "-B", "-X", "utf8"]
KEYS = ("book25", "book26", "cv25", "cv26", "krm", "criteria")
LABELS = ("Заявки 2025/26", "Заявки 2026/27", "Резюме 2025/26", "Резюме 2026/27",
          "КРМ ИТМО 3.0", "Критерии D01")
DEFAULT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LISA-private" / "runs"


class Stop(Exception):
    pass


def private(path):
    if not str(path).strip():
        raise Stop("Выберите локальный путь.")
    p = Path(os.path.abspath(path))
    if str(p).startswith(("//", "\\")):
        raise Stop("Сетевые пути запрещены.")
    if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3):
        raise Stop("Выберите локальный диск.")
    for d in reversed([p, *p.parents]):
        if d.is_symlink() or (d.exists() and getattr(d.lstat(), "st_file_attributes", 0) & 1024):
            raise Stop("Ссылки, облачные заполнители и точки подключения запрещены.")
        if (d / ".git").exists() or d == ROOT or d.name.lower().startswith("onedrive"):
            raise Stop("Выберите закрытую папку вне проекта, Git и синхронизации.")
    return p.resolve()


def inputs(values, base):
    paths = []
    for i, value in enumerate(values):
        p = private(value)
        if i in (2, 3) and p.is_dir():
            if base.is_relative_to(p) or ROOT.is_relative_to(p):
                raise Stop("Выберите отдельную папку резюме без проекта и результатов.")
        else:
            ext = (".xlsx", ".xlsx", ".zip", ".zip", ".xlsx", ".json")[i]
            if not p.is_file() or p.suffix.lower() != ext:
                raise Stop(LABELS[i] + " — проверьте тип и наличие файла.")
            if ext == ".zip" and not zipfile.is_zipfile(p):
                raise Stop(LABELS[i] + " — ZIP не читается.")
        paths.append(p)
    if len(set(paths)) != 6 or paths[2].is_relative_to(paths[3]) or paths[3].is_relative_to(paths[2]):
        raise Stop("Для каждого сезона нужны отдельные исходники без вложения друг в друга.")
    return paths


def dependencies():
    modules = ["openpyxl", "pypdf", "pypdfium2", "reportlab", "docx", "PIL"]
    if sys.version_info < (3, 10) or not __debug__ or any(importlib.util.find_spec(m) is None for m in modules):
        raise Stop("Проверьте Python 3.10+ и пакеты из e02/requirements.txt по README.md.")
    node = shutil.which("node") or Path(sys.executable).parents[1] / "node/bin/node.exe"
    if not Path(node).is_file():
        raise Stop("Нужен Node.js в PATH. См. README.md.")
    return node


def command(label, cwd, *args, timeout=1800):
    env = os.environ.copy()
    for k in ("PYTHONOPTIMIZE", "PYTHONPATH", "NODE_OPTIONS", "NODE_PATH"):
        env.pop(k, None)
    try:
        job = subprocess.run(args, cwd=ROOT / cwd, capture_output=True, stdin=subprocess.DEVNULL,
                             env=env, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise Stop(label + " — ошибка запуска или превышено время ожидания.") from None
    if job.returncode:
        raise Stop(label + " — проверка не пройдена. См. README.md.")
    return job.stdout


class QuoteReport:
    """Keep only validated counters. Never copy subprocess output to the report."""
    def __init__(self, out, node):
        self.node = node
        self.path = out / "E04" / "SUMMARY.md"
        self.path.parent.mkdir(exist_ok=True)
        self.tests = None
        self.results = {}
        self.failed = None
        self.save()

    def save(self):
        state = "FAIL" if self.failed else "PASS" if len(self.results) == 2 else "INCOMPLETE"
        lines = ["# E04 · Проверка цитат", "", f"**Статус — {state}**", "",
                 f"Учебные тесты пройдены — {self.tests if self.tests else 'нет результата'}.",
                 f"Проверки, завершившиеся ошибкой — {int(bool(self.failed))}.", ""]
        if self.failed:
            lines += [f"Остановка на этапе «{self.failed}». Частичные счётчики этого этапа не включены.", ""]
        elif state == "INCOMPLETE":
            lines += ["Не все этапы завершены. См. STATUS.txt в корне запуска.", ""]
        lines += ["| Набор | Статус | Документов | Фрагментов принято | Подмен цитаты отклонено | Неверных версий отклонено |",
                  "|---|---|---:|---:|---:|---:|"]
        for key, name in (("E02", "E02 · до маскирования"), ("E05", "E05 · после маскирования")):
            row = self.results.get(key)
            if row:
                docs, accepted, tampered, stale = row
                lines.append(f"| {name} | PASS | {docs} | {accepted} | {tampered} | {stale if key == 'E05' else '—'} |")
            else:
                status = "FAIL" if self.failed == key else "не выполнено"
                lines.append(f"| {name} | {status} | — | — | — | — |")
        lines += ["", "Для каждой страницы резюме и каждого поля анкеты проверяется один тестовый фрагмент.",
                  "Отклонение намеренной подмены означает успешную проверку. Подмена версии проверяется только на E05.",
                  "Наборы пересекаются. Складывать их для подсчёта уникальных документов нельзя.",
                  "Проверка подтверждает точность цитирования. Оценка компетенций не выполняется.", ""]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(self.path)

    def check(self, key, folder=None):
        try:
            if key == "E04":
                raw = command("E04", "e04", self.node, "test.cjs")
                match = re.fullmatch(rb"OK: ([1-9]\d*) tests", raw.strip())
                if not match:
                    raise ValueError
                self.tests = int(match[1])
            else:
                script = "check_e04.cjs" if key == "E02" else "quotes.cjs"
                stats = json.loads(command(key + " и E04", key.lower(), self.node, script, folder, "--stats"))
                counts = tuple(stats[k] for k in ("documents", "accepted", "tampered", "stale"))
                docs, accepted, tampered, stale = counts
                if (not all(type(n) is int for n in counts) or not 0 < docs <= accepted
                        or tampered != accepted or stale != (accepted if key == "E05" else 0)):
                    raise ValueError
                self.results[key] = counts
        except Exception as exc:
            self.failed = key
            raise Stop("Ошибка проверки цитат. См. E04/SUMMARY.md.") from exc
        finally:
            self.save()


def process(values, base, notify=print, demo=False, ocr=True):
    node = dependencies()
    base = private(base)
    if not demo:
        values = inputs(values, base)
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    prefix = ("demo-" if demo else "run-") + datetime.now().strftime("%Y%m%d-%H%M%S-")
    out = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    report = QuoteReport(out, node)
    def status(msg):
        (out / "STATUS.txt").write_text(msg + "\n", encoding="utf-8-sig")
        notify(msg)
    notes = []
    try:
        if demo:
            status("Подготовка вымышленных исходников")
            from demo_inputs import create
            values = inputs(create(out / "training"), out / "results")
        a, b, x, y, book, rules = values
        regbase, cv, krm, pack = [out / s for s in ("E01", "E02", "E03", "E05")]
        status("E01 · Сопоставление заявок")
        command("E01 — проверьте сезон, лист и заголовки", "e01", *PY, "e01.py",
                "--books", a, b, "--private", regbase)
        reg, = [f.parent for f in regbase.glob("*/applications.csv")]
        status("E03 · Сверка книги и D01")
        command("E03 — проверьте книгу и критерии", "e03", *PY, "e03.py", "export", krm, book, rules)
        command("E03 — сверка ячеек", "e03", *PY, "audit.py", krm, book, rules)
        if any(r["target_level"] is None for r in json.loads(rules.read_bytes())["requirements"]):
            notes.append("Целевой уровень не утверждён.")
        status("E02 · Чтение резюме обоих сезонов")
        command("E02 — проверьте архивы или папки", "e02", *PY, "extract.py", cv, x, y)
        if any((cv / "ocr").glob("*.png")):
            if ocr and os.name == "nt":
                status("E02 · Локальное распознавание сканов")
                try:
                    command("OCR", "e02", *PY, "build_ocr.py", cv)
                    command("OCR", "e02", cv / "LocalOcr.exe", cv)
                except Stop:
                    notes.append("OCR не завершён.")
            notes.append("Сканы требуют проверки.")
        status("E02 · Связывание с заявками")
        command("E02 — сопоставление", "e02", *PY, "prepare.py", cv, reg, a, b)
        selection = json.loads((cv / "E05/extended_30.json").read_bytes())
        if len(selection) != 30 or sum(r["cohort_id"] == "2025/26" for r in selection) != 18:
            raise Stop("E02 — нет состава 18 + 12. Проверьте сезоны и даты изменения резюме. "
                       "Если папка утратила даты, выберите исходный ZIP. См. E02/SUMMARY.md.")
        command("E02 — аудит", "e02", *PY, "audit.py", cv, reg, x, y, a, b, "--new-run")
        status("E04 · Проверка цитат по страницам и полям")
        report.check("E04")
        report.check("E02", cv)
        status("E05 · Псевдонимы, пересечения и проверка пар")
        args = [reg, cv, a, b, rules, pack]
        command("E05 — проверьте достаточность независимых профилей", "e05", *PY, "e05.py", *args)
        command("E05 — проверка выборки", "e05", *PY, "verify.py", *args, "--new-run")
        report.check("E05", pack)
        status(("PASS demo" if demo else "PASS private") +
               " · 30 профилей, 48 и 120 пар. " + " ".join(notes))
        return out
    except Exception as exc:
        error = str(exc) if isinstance(exc, Stop) else "Проверьте входные файлы и права на папку."
        status("НЕ ЗАВЕРШЕНО · " + error)
        raise Stop(error) from None


SEASONS = ("2025-26", "2026-27")
INBOX = DEFAULT.parent / "input"


def layout(root):
    root = private(root)
    if ROOT.is_relative_to(root):
        raise Stop("Выберите отдельную входную папку вне проекта.")
    for season in SEASONS:
        private(root / season / "CV").mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def sources(root):
    """Resolve exactly one input per slot, never pick a file by recency."""
    problems = []

    def files(where, suffix):
        return [private(p) for p in where.iterdir()
                if p.suffix.lower() == suffix and not p.name.startswith("~$") and private(p).is_file()]

    def single(options, label):
        if len(options) != 1:
            problems.append(label + (" — отсутствует" if not options else " — оставьте один вариант"))
            return None
        return options[0]

    books, resumes = [], []
    for season in SEASONS:
        folder = root / season
        books.append(single(files(folder, ".xlsx"), season + " / XLSX с заявками"))
        archives = files(folder, ".zip")
        cv = folder / "CV"
        def contains_documents(directory):
            for path in directory.iterdir():
                item = private(path)
                if item.is_dir():
                    if contains_documents(item):
                        return True
                elif item.suffix.lower() in (".pdf", ".docx") and not item.name.startswith("~$"):
                    return True
            return False
        if contains_documents(cv):
            archives.append(cv)
        resumes.append(single(archives, season + " / ZIP или документы в CV"))
    book = single(files(root, ".xlsx"), "КРМ в корне input / XLSX")
    criteria = single(files(root, ".json"), "Критерии D01 в корне input / JSON")
    if problems:
        raise Stop("Проверьте входные данные:\n  " + "\n  ".join(problems))
    return [*books, *resumes, book, criteria]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--init", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    parser.add_argument("--no-ocr", action="store_true")
    for key in KEYS:
        parser.add_argument("--"+key)
    args = parser.parse_args()
    values = [getattr(args, key) for key in KEYS]
    if any(values):
        if args.input or args.demo or args.init or not all(values):
            raise Stop("Укажите все шесть путей отдельно либо только папку --input.")
    elif not args.demo:
        if args.input and not args.init and not private(args.input).is_dir():
            raise Stop("Входная папка не найдена. Для создания используйте --init.")
        inbox = layout(args.input or INBOX)
        print("Входы:", r"%LOCALAPPDATA%\LISA-private\input" if args.input is None else "--input")
        print("В корень положите КРМ.xlsx и критерии.json. В 2025-26 и 2026-27 — по одной")
        print("таблице заявок XLSX и ZIP. Для отдельных PDF и DOCX используйте подпапки CV.")
        if args.init:
            return
        values = sources(inbox)
    out = process(values, args.output, demo=args.demo, ocr=not args.no_ocr)
    print("Результат:", (r"%LOCALAPPDATA%\LISA-private\runs" if args.output == DEFAULT else "--output"),
          out.name, sep=" ")


if __name__ == "__main__":
    try:
        main()
    except Stop as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Запуск остановлен. Проверьте локальные каталоги и зависимости по README.md.")
