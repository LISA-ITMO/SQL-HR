"""Общий запуск экспериментов. Каждая завершённая оценка сохраняется отдельно."""
import argparse
import hashlib
import json
import re
from dataclasses import dataclass, asdict
from urllib.parse import quote
from pathlib import Path

import pandas as pd
import run_baseline as runner
from verification import prepare_review, validate_verification
from assessment_data import flatten_documents, prepare_profile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "real"
RUBRIC = ROOT / "criteria.json"
MODELS = ("anthropic/claude-haiku-4-5", "openai/gpt-4.1-mini", "google/gemini-3-flash-preview")


def read(path):
    return json.loads(path.read_bytes())


def dataset_paths(dataset):
    if dataset not in ("real", "synthetic", "validate"):
        raise ValueError("Выберите real, synthetic или validate. В other хранятся исходные материалы.")
    data = ROOT / "data" / dataset
    return data, data / "criteria.json" if dataset == "synthetic" else RUBRIC


def pairs(data=DATA, rubric=RUBRIC):
    manifest = read(data / "manifest.json")
    for name, checksum in manifest["files"].items():
        if hashlib.sha256((data / name).read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Изменён файл {name}")
    sizes = {"pairs_68.json": 68, "pairs_48.json": 48, "pairs_20.json": 20, "pairs_12.json": 12}
    if "pairs_validate.json" in manifest["files"]:
        sizes["pairs_validate.json"] = sum(
            name.startswith("V") and name.endswith(".json") and name[1:-5].isdigit()
            for name in manifest["files"]
        )
    names = sizes.keys() & manifest["files"].keys()
    if len(names) != 1:
        raise ValueError("В выпуске должен быть один список пар")
    filename = names.pop()
    tasks = [(p["candidate_id"], p["requirement_id"]) for p in read(data / filename)]
    catalog = runner.validate_release_rubric(data, rubric, manifest)
    indicators = {r["requirement_id"] for r in catalog["requirements"]}
    if filename == "pairs_68.json":
        if "profiles.json" not in manifest["files"]:
            raise ValueError("В выпуске пилота нет списка профилей")
        ids = read(data / "profiles.json")
        if ids != [f"P{i:03}" for i in range(1, 18)]:
            raise ValueError("Для пилота нужны профили P001–P017 по порядку")
        for cid in ids:
            path = data / f"{cid}.json"
            if path.name not in manifest["files"] or read(path)["profile"]["candidate_id"] != cid:
                raise ValueError(f"Профиль {cid} не соответствует манифесту")
        expected = {(c, r) for c in ids for r in indicators}
    elif filename == "pairs_48.json":
        expected = {(c, r) for c in read(data / "first_12.json") for r in indicators}
    else:
        labels = read(data / "expected.json")
        expected = {(p["candidate_id"], p["requirement_id"]) for p in labels}
        if len(labels) != len(expected):
            raise ValueError("Повторяющиеся ожидания")
        if filename == "pairs_validate.json" and (not tasks or any(
                f"{cid}.json" not in manifest["files"] or rid != "ML-2.1" for cid, rid in tasks)):
            raise ValueError("Некорректный состав validate")
    if (len(tasks) != sizes[filename] or len(tasks) != len(set(tasks))
            or set(tasks) != expected or any(r not in indicators for _, r in tasks)):
        raise ValueError("Состав заданий не соответствует выпуску или рубрике")
    return tasks


@dataclass(frozen=True)
class Settings:
    data: Path = DATA
    rubric: Path = RUBRIC
    output: Path = ROOT / "results"
    verify: bool = False
    verifier: str | None = None
    max_tokens: int = 4096
    timeout: float = 60
    temperature: float = 0
    base_url: str = "https://api.proxyapi.ru/v1"

    def __post_init__(self):
        if self.max_tokens < 1 or self.timeout <= 0 or not 0 <= self.temperature <= 2:
            raise ValueError("Проверьте лимит токенов, тайм-аут и температуру (0–2)")

    def options(self):
        return dict(base_url=self.base_url, max_tokens=self.max_tokens,
                    timeout=self.timeout, temperature=self.temperature)


def select_tasks(settings, candidates=None, indicators=None, limit=None):
    tasks = pairs(settings.data, settings.rubric)
    for values, col in ((candidates, 0), (indicators, 1)):
        if values is not None:
            if isinstance(values, str) or not set(values) <= {pair[col] for pair in tasks}:
                raise ValueError(f"Проверьте список фильтров {values}")
            tasks = [pair for pair in tasks if pair[col] in values]
    if not tasks or (limit is not None and (not isinstance(limit, int) or limit < 1)):
        raise ValueError("Нужна хотя бы одна пара")
    return tasks[:limit]


def experiment(name, settings=Settings()):
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError("В имени эксперимента допустимы буквы, цифры, дефис и подчёркивание")
    # Фильтры и число повторов не меняют отдельный ответ. Настройки генерации меняют.
    fingerprint = hashlib.sha256(json.dumps(settings.options(), sort_keys=True).encode())
    for path in [settings.data / "manifest.json", settings.rubric, *sorted(ROOT.glob("*.py")),
                 *sorted((ROOT / "prompts").glob("*.txt"))]:
        fingerprint.update(path.read_bytes())
    return settings.output / settings.data.name / name / fingerprint.hexdigest()[:12]


def report_dir(root, tasks, models, repeats, judging, judge_model, verify=False, verifier=None):
    selection = json.dumps([tasks, models, repeats, judging, judge_model, verify, verifier]).encode()
    return root / "reports" / hashlib.sha256(selection).hexdigest()[:10]


def cached(folder, execute, enabled, artifact="assessment.json"):
    # Неудачные попытки остаются для диагностики. Успешные повторно не оплачиваются.
    for path in sorted(folder.glob("*/run.json")):
        log = read(path)
        if log["run_status"] == "success" and (path.parent / artifact).exists():
            return path.parent, log
    if not enabled:
        return None, {"run_status": "pending"}

    out = folder / f"{len(list(folder.glob('*'))) + 1:03}"
    try:
        execute(out)
    except (Exception, SystemExit) as exc:
        if not (out / "run.json").exists():
            raise RuntimeError(f"Не удалось запустить {folder.name}") from exc
    return out, read(out / "run.json")


def run_method(folder, method, model, source, req, enabled, settings):
    def execute(out):
        options = [part for k, v in settings.options().items()
                   for part in ("--" + k.replace("_", "-"), str(v))]
        runner.main(["--method", method, "--input", str(source), "--requirement", req,
                     "--rubric", str(settings.rubric), "--model", model, "--output-dir", str(out), *options], quiet=True)

    out, log = cached(folder / method, execute, enabled)
    result = {"method": method.upper(), "status": log["run_status"], "state": log.get("state"),
              "calls": log.get("calls"), "tokens": (log.get("tokens") or {}).get("total_tokens"),
              "error": log.get("http_status") or log.get("error_type")}
    if out:
        result["path"] = str(out.resolve())
    if result["status"] == "success":
        answer = read(out / "assessment.json")
        result.update(defer=answer["assessment"]["defer_to_human"],
                      conflict_status=answer["assessment"]["conflict_status"],
                      reason=answer["assessment"]["reason"], path=str(out.resolve()))
    return result, out


def anonymous(answer):
    # Для обоих методов показываем одинаковые поля без имени модели и метода.
    return {"state": answer["assessment"]["state"], "reason": answer["assessment"]["reason"],
            "criteria": [{key: row[key] for key in ("criterion_id", "status", "reason", "evidence_ids")}
                         for row in answer["criteria"]],
            "evidence": answer["evidence"]}


def judge(out, model, profile_path, req, answers, settings, stage="judge"):
    out.mkdir(parents=True)
    source = read(profile_path)
    profile = prepare_profile(dict(candidate_id=source["profile"]["candidate_id"],
                                   documents=flatten_documents(source), requirement_id=req), read(settings.rubric))
    # Verify получает только основания одного ответа и результат дословной проверки.
    payload = (prepare_review(profile, answers) if stage == "verify_answer"
               else {"profile": profile, "answers": answers})
    prompt = (ROOT / "prompts" / f"{stage}_v1.txt").read_text(encoding="utf-8")
    args = argparse.Namespace(model=model, method="judge", **settings.options())
    log = dict(stage=stage, calls=0, tokens=None, run_status="input_error", model_requested=model)
    try:
        with runner.configure_model(argparse.ArgumentParser(), args) as client:
            response = runner.call_model(args, client, prompt, payload, log)
        if stage == "verify_answer":
            validate_verification(payload, response)
            response = dict(candidate_id=profile["candidate_id"], requirement_id=req,
                            verified=True, **payload, **response)
            runner.write_json(out / "verified.json", response)
        else:
            runner.write_json(out / "assessment.json", response)
        log["run_status"] = "success"
    except Exception as exc:
        runner.record_failure(log, exc)
    runner.write_json(out / "run.json", log)


def verify_single(row, out, profile, req, enabled, settings):
    model = settings.verifier or row["model"]
    row.update(verified=False, verify_model=model, verify_status="pending", verify_verdict=None)
    if row["status"] != "success":
        return
    original = read(out / "assessment.json")
    folder = out / "verified" / quote(model, safe="")
    path, log = cached(folder, lambda target: judge(
        target, model, profile, req, original, settings, "verify_answer"), enabled, artifact="verified.json")
    row["verify_status"] = log["run_status"]
    if log.get("http_status") in (400, 401, 402, 403, 404, 422, 429):
        raise RuntimeError(f"ProxyAPI HTTP {log['http_status']}. Прогон остановлен.")
    if log["run_status"] == "success":
        result = read(path / "verified.json")
        conclusion = result["conclusion"]
        row.update(verified=True, verify_verdict=conclusion["status"],
                   verify_state=conclusion["expected_state"], verify_reason=conclusion["reason"],
                   verify_tokens=(log.get("tokens") or {}).get("total_tokens"),
                   verified_path=str((path / "verified.json").resolve()))


def review(folder, rows, outputs, model, profile, req, repeat, enabled, settings):
    # Во втором повторе меняем порядок, чтобы метод не занимал всегда одну позицию.
    order = ("b1", "b4") if repeat % 2 else ("b4", "b1")
    for row in rows:
        row.update(judge=model, judge_status="pending", verdict=None, judge_state=None)
    if any(row["status"] != "success" for row in rows):
        return
    mapping = dict(zip(order, "AB"))
    answers = {label: anonymous(read(outputs[m] / "assessment.json")) for m, label in mapping.items()}
    path, log = cached(folder / "judge" / quote(model, safe=""),
                       lambda out: judge(out, model, profile, req, answers, settings), enabled)
    if log.get("http_status") in (400, 401, 402, 403, 404, 422, 429):
        raise RuntimeError(f"ProxyAPI HTTP {log['http_status']}. Прогон остановлен.")
    for row in rows:
        row["judge_status"] = log["run_status"]
        row["judge_tokens"] = (log.get("tokens") or {}).get("total_tokens")
        row["judge_path"] = str(path.resolve()) if path else None
        if log["run_status"] == "success":
            answer = read(path / "assessment.json")
            check = answer[mapping[row["method"].lower()]]
            row.update(judge_state=answer["state"], verdict=check["verdict"], comment=check["reason"])


def run(tasks, models, *, judging=False, enabled=False, name="all_methods",
        settings=Settings(), repeats=None, judge_model=None, progress=None):
    repeats = (2 if judging else 1) if repeats is None else repeats
    if not isinstance(repeats, int) or repeats < 1:
        raise ValueError("Число повторов должно быть целым положительным")
    if isinstance(models, str) or not models or len(set(models)) != len(models):
        raise ValueError("Укажите список разных моделей")
    if judging and not judge_model and len(models) < 2:
        raise ValueError("Для ротации нужны минимум две модели или отдельный судья")
    if judge_model in models:
        raise ValueError("Отдельный судья не должен оценивать сам себя")
    for model in [*models, *filter(None, [judge_model, settings.verifier])]:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*/[a-zA-Z0-9][a-zA-Z0-9_.:-]*", model):
            raise ValueError("Ожидается имя модели вида provider/model")
    # A notebook can reuse a plan after the rubric or release has changed.
    allowed = set(pairs(settings.data, settings.rubric))
    if not set(tasks) <= allowed:
        raise ValueError("Задания не входят в выбранный выпуск")
    root = experiment(name, settings)
    total = len(tasks) * len(models) * repeats
    if enabled:
        root.mkdir(exist_ok=True, parents=True)
        config = dict(**{k: str(v) if isinstance(v, Path) else v for k,v in asdict(settings).items()},
                      dataset=settings.data.name, edition_id=read(settings.data / "manifest.json")["edition_id"],
                      rubric_version=read(settings.rubric)["rubric_version"],
                      models=models, judge_model=judge_model, repeats=repeats, judging=judging, tasks=tasks)
        # Отдельный отчёт на выборку. Пробный запуск не перезаписывает сводку всего выпуска.
        report = report_dir(root, tasks, models, repeats, judging, judge_model, settings.verify, settings.verifier)
        report.mkdir(exist_ok=True, parents=True)
        runner.write_json(report / "settings.json", config)
    rows = []
    completed = 0
    for candidate, req in tasks:
        profile = settings.data / f"{candidate}.json"
        for i, model in enumerate(models):
            for repeat in range(1, repeats + 1):
                folder = root / candidate / req / quote(model, safe="") / str(repeat)
                outputs, group = {}, []
                # B4 создаёт facts.json один раз. B2 и B3 читают тот же файл.
                for method in (("b1", "b4") if judging else ("b1", "b4", "b2", "b3")):
                    info = dict(candidate=candidate, requirement=req, model=model, repeat=repeat)
                    source = profile
                    if method in ("b2", "b3"):
                        base = outputs["b4"]
                        if base is None or not (base / "facts.json").exists():
                            status = "blocked" if enabled else "pending"
                            group.append(dict(info, method=method.upper(), status=status, state=None))
                            continue
                        source = base / "facts.json"
                    result, outputs[method] = run_method(folder, method, model, source, req, enabled, settings)
                    group.append({**info, **result})
                    if result.get("error") in (400, 401, 402, 403, 404, 422, 429):
                        raise RuntimeError(f"ProxyAPI HTTP {result['error']}. Прогон остановлен.")
                if settings.verify:
                    for row in group:
                        verify_single(row, outputs.get(row["method"].lower()), profile, req, enabled, settings)
                if judging:
                    if judge_model:
                        reviewer = judge_model
                    else:
                        others = models[i+1:] + models[:i]
                        reviewer = others[(repeat-1) % len(others)]
                    review(folder, group, outputs, reviewer, profile, req, repeat, enabled, settings)
                rows.extend(group)
                completed += 1
                if enabled and progress:
                    progress(completed, total, candidate, req, model, repeat, group)
    table = pd.DataFrame(rows).sort_values(["candidate", "requirement", "model", "repeat", "method"])
    # Один запрос судьи проверяет сразу два ответа. Считаем его один раз.
    cost = {"B1": 1, "B2": 1, "B3": 1, "B4": 2}
    table["remaining_calls"] = table.method.map(cost).where(table.status != "success", 0)
    if judging:
        table["remaining_calls"] += ((table.method == "B1") & (table.judge_status != "success")).astype(int)
    if settings.verify:
        table["remaining_calls"] += (~table.verified).astype(int)
    if enabled:
        filename = "results_verified.csv" if settings.verify else "results.csv"
        table.to_csv(report / filename, index=False, encoding="utf-8-sig")
    return table
