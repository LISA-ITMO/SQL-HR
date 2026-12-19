"""B021. Запуск по двум ссылкам из sources.json. Учебный режим — --demo."""
import argparse
import csv
import getpass
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import applications
from e03 import e03
import resumes
from resumes import digest, encoded
import selection

HERE = Path(__file__).resolve().parent
DEFAULT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LISA-private"
CONFIG = HERE / "sources.json"


def setup_config(path):
    """Создать настройки один раз, сохраняя введённые пользователем ссылки."""
    if path.absolute() != CONFIG or path.is_symlink():
        path = local(path)
    if path.exists():
        return path
    template = (HERE / "sources.example.json").read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(template)
    return path


def local(path):
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("Только локальные пути")
    p = Path(path).resolve()
    if p.is_relative_to(HERE) or any((d / ".git").exists() for d in (p, *p.parents)):
        raise ValueError("Закрытая папка должна находиться вне репозитория")
    return p


def check_release(out):
    manifest = json.loads((out / "edition/manifest.json").read_bytes())
    mapping = json.loads((out / "control/crosswalk.json").read_bytes())
    revision = {k: manifest[k] for k in ("version", "profiles", "requirements_sha256")}
    if digest(encoded(revision)) != manifest["edition_id"]:
        raise ValueError("ID выпуска")
    if set(mapping) != {p["candidate_id"] for p in manifest["profiles"]}:
        raise ValueError("Связь с заявками")
    dev, reserve = set(), set()
    for r in manifest["profiles"]:
        item = mapping[r["candidate_id"]]
        group = dev if r["split"] == "development" else reserve
        group.update([item["candidate_id"], item["component"], *item["files"]])
    if dev & reserve:
        raise ValueError("Пересечение частей")
    first = [x for x in manifest["profiles"] if x["split"] == "development"][:12]
    for name, profiles in [("development", first), ("edition", manifest["profiles"])]:
        path = out / name
        m = json.loads((path / "manifest.json").read_bytes())
        if m["profiles"] != profiles or m["edition_id"] != manifest["edition_id"]:
            raise ValueError("Состав выпуска изменён")
        files = {f.name: digest(f.read_bytes()) for f in path.iterdir() if f.name != "manifest.json"}
        if files != m["files"]:
            raise ValueError("Контрольные суммы выпуска не совпадают")
        ids = [r["candidate_id"] for r in profiles]
        versions = {r["candidate_id"]: r["evidence_set_version"] for r in profiles}
        if {f.stem for f in path.glob("P[0-9]*.json")} != set(ids):
            raise ValueError("Лишний или отсутствующий профиль")
        for code in ids:
            if files[code + ".json"] != versions[code]:
                raise ValueError("Версия профиля")
        requirements = json.loads((path / "requirements.json").read_bytes())
        if digest(encoded(requirements)) != manifest["requirements_sha256"]:
            raise ValueError("Версия требований")
        pairs = f"pairs_{4*len(ids)}.json"
        idx = ("first" if name == "development" else "extended") + f"_{len(ids)}.json"
        expected_files = {pairs, idx, "requirements.json", *(x + ".json" for x in ids)}
        if name == "development" and "README.md" in files:
            expected_files.add("README.md")
        if set(files) != expected_files:
            raise ValueError("Посторонние файлы выпуска")
        actual = json.loads((path / pairs).read_bytes())
        expected = selection.pairs(ids, requirements)
        # Старые выпуски v2 дублировали версию профиля в каждой паре.
        if actual and "evidence_set_version" in actual[0]:
            expected = [dict(candidate_id=p, requirement_id=r, evidence_set_version=versions[p])
                        for p in ids for r in requirements]
        if json.loads((path / idx).read_bytes()) != ids or actual != expected:
            raise ValueError("ID или пары")
        if name == "development":
            readme = (out / "README.md").read_text(encoding="utf8")
            if not all("development/" + f in readme for f in (idx, pairs)) or "edition/first_" in readme:
                raise ValueError("Инструкция первого запуска")


def write_summary(out, checks):
    def read(name):
        return json.loads((out / name).read_bytes())

    rows = read("private/applications.json")
    journal = read("private/journal.json")
    profiles = read("edition/manifest.json")["profiles"]
    first = len(read("development/manifest.json")["profiles"])
    requirements = read("edition/requirements.json")
    reserve = sum(p["split"] == "reserve" for p in profiles)
    people = {r["isu"] for r in rows if r["isu"]}
    documents = {r["file_hash"]: r for r in journal if "file_hash" in r}
    complete = sum(d["status"] == "ok" for d in documents.values())
    partial = sum(d["status"] == "partial_read" for d in documents.values())
    scans = sum(d["status"] == "scan_candidate" for d in documents.values())
    duplicates = sum(bool(r.get("duplicate")) for r in journal)
    unavailable = sum(r["status"] == "unavailable" for r in journal)
    result = "ошибка" if checks[-1].startswith("FAIL") else "проверки пройдены"
    lines = [
        f"# ML Engineer · {out.name}",
        "",
        f"**Первый прогон — {first}/12 профилей, {4*first} пар. Всего — {len(profiles)}/30.**",
        "[Открыть комплекты и инструкцию](README.md)",
        "",
        "| Этап | Результат |",
        "|---|---|",
        f"| [E01 · Анкеты](private/E01.md) | {len(rows)} заявок, {len(people)} разных ИСУ. ML Engineer выбрали в {sum(r['ml'] for r in rows)} заявках. |",
        f"| [E02 · CV](private/E02.md) | {len(documents)} разных файлов. Текст получен у {complete + partial}, из них частично у {partial}. Возможных сканов — {scans}. Недоступных записей — {unavailable}, повторов — {duplicates}. |",
        f"| [E03 · КРМ](private/krm/) | Загружено {len(requirements)} требований. {', '.join(requirements)}. |",
        f"| E04 · Цитаты | {result}. Подробности ниже. |",
        f"| [E05 · Отбор](E05.md) | Для разработки — {len(profiles)-reserve}, из них в первом прогоне — {first}. В резерве — {reserve}. Всего пар — {4*len(profiles)}. |",
        "",
        "| Сезон | Заявки | ML Engineer | Заявки с текстом CV | В выборке |",
        "|---|---:|---:|---:|---:|",
    ]
    for season in sorted({r["cohort_id"] for r in rows}):
        cohort = [r for r in rows if r["cohort_id"] == season]
        with_text = {r["application_id"] for r in journal if r["cohort_id"] == season
                     and r["status"] in ("ok", "partial_read")}
        selected = sum(p["cohort_id"] == season for p in profiles)
        lines.append(f"| {season} | {len(cohort)} | {sum(r['ml'] for r in cohort)} | {len(with_text)} | {selected} |")
    lines.extend(["", "До выдачи нужна ручная сверка связей и маскирования.", "",
                  "## E04 · Локальные проверки", "", *checks, ""])
    (out / "SUMMARY.md").write_text("\n".join(lines), encoding="utf8")


def validate(out):
    node = shutil.which("node") or Path(sys.executable).parents[1] / "node/bin/node.exe"
    if not Path(node).is_file():
        raise RuntimeError("Установите Node.js 18+")
    steps = [["test.cjs"], ["adapter.cjs", "--test"], ["adapter.cjs", "--check", str(out / "edition")]]
    lines = []
    for args in steps:
        result = subprocess.run([node, *args], cwd=HERE / "e04", capture_output=True)
        if result.returncode:
            lines.append("FAIL " + " ".join(args[:2]))
            write_summary(out, lines)
            raise RuntimeError("E04: " + args[0])
        lines.append(result.stdout.decode().strip())
    lines.append("PASS · Локальные проверки. Вызов модели не выполнялся.")
    write_summary(out, lines)


def pipeline(root, books, fetch, krm, criteria):
    root = local(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret = root / "secret.key"
    if not secret.exists():
        with secret.open("xb") as f:
            f.write(secrets.token_bytes(32))
    key = secret.read_bytes()
    if len(key) != 32:
        raise ValueError("Ключ псевдонимизации")
    out = root / datetime.now().strftime("v2-%Y%m%d-%H%M%S-%f")
    private = out / "private"
    private.mkdir(parents=True, mode=0o700)
    print("Результаты:", out.name)
    rows = applications.process(books, key, private)
    journal = resumes.process(rows, fetch, private)
    print("E01/E02:", len(rows), "строк,", len(journal), "статусов")
    e03.export(private / "krm", krm, criteria)
    requirements = {rid: e03.load_requirement(private / "krm", rid) for rid in e03.MAP}
    first, total = selection.build(rows, journal, out, requirements)
    manifest = json.loads((out / "edition/manifest.json").read_bytes())
    with (out / "dataset_manifest.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["candidate_id", "cohort_id", "split", "experience",
                                                     "work", "evidence_set_version"])
        writer.writeheader()
        writer.writerows(manifest["profiles"])
    check_release(out)
    validate(out)
    print(f"E03–E05: 4 требования, {first}/12, {total}/30. Сверка выпуска пройдена.")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Другой путь к настройкам")
    parser.add_argument("--demo", action="store_true", help="Учебный запуск без сети")
    parser.add_argument("--setup", action="store_true", help="Подготовить настройки и выйти")
    parser.add_argument("--auth", action="store_true", help="Ввести токен для закрытых файлов")
    parser.add_argument("--output", type=Path, default=DEFAULT / "runs")
    parser.add_argument("--verify", type=Path, help="Повторно проверить выпуск без сети")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if args.verify:
        out = local(args.verify)
        check_release(out)
        validate(out)
        print("Проверка пройдена")
        return
    root = local(args.output)
    if args.demo:
        from test_pipeline import create
        with tempfile.TemporaryDirectory() as tmp:
            books, files, krm, criteria = create(Path(tmp) / "demo")
            pipeline(root / "demo", books, files.__getitem__, krm, criteria)
        return
    config = setup_config(args.config or CONFIG)
    if args.setup:
        print(config)
        return
    cfg = json.loads(config.read_text(encoding="utf-8-sig"))
    for key in (*applications.SEASONS, "krm", "criteria"):
        value = cfg.get(key)
        if not isinstance(value, str) or not value.strip() or value.strip().startswith("<"):
            sys.exit(f"Заполните поле {key} в {config}")
        cfg[key] = value.strip()
        if key in applications.SEASONS and not cfg[key].startswith("https://"):
            sys.exit(f"Укажите HTTPS-ссылку на таблицу {key} в {config}")
    sheets = [resumes.sheet_id(cfg[s]) for s in applications.SEASONS]
    if sheets[0] == sheets[1]:
        raise ValueError("Две одинаковые формы")
    paths = [local(config.parent / cfg[k]) for k in ("krm", "criteria")]
    if not all(p.is_file() for p in paths):
        raise FileNotFoundError("КРМ или D01")
    if args.auth and not sys.stdin.isatty():
        raise ValueError("Для ввода токена нужен терминал")
    token = getpass.getpass("Google Drive OAuth access token: ").strip() if args.auth else ""
    if args.auth and not token:
        raise ValueError("Пустой токен")
    books = [resumes.download(i, token, sheet=True) for i in sheets]
    out = pipeline(root / "real", books, lambda i: resumes.download(i, token), *paths)
    journal = json.loads((out / "private/journal.json").read_bytes())
    if any(r["access"] in ("auth_error", "network_error", "rate_limit") for r in journal):
        sys.exit("Есть ошибки доступа. Сохранены фактические результаты и журнал E02.")


if __name__ == "__main__":
    try:
        main()
    except resumes.Unavailable as exc:
        sys.exit("Google Drive: " + str(exc))
    except FileNotFoundError:
        sys.exit("Не найден локальный файл. Проверьте конфигурацию, книгу КРМ, D01 и папку выпуска.")
    except PermissionError:
        sys.exit("Недостаточно прав для чтения или записи локальных файлов.")
    except Exception as exc:
        # Не выводить тело HTTP-ответа, содержимое ячеек и пути к входам.
        frame = exc.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        sys.exit(f"Ошибка {type(exc).__name__} в {Path(frame.tb_frame.f_code.co_filename).name}:{frame.tb_lineno}")
