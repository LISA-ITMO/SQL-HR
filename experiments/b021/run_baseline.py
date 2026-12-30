# Один запуск оценивает одну пару «кандидат × требование». Начните чтение с main().
# B1 передаёт модели полные документы, B2 — заранее отобранные цитаты.
# B3 добавляет к цитатам готовые факты. B4 применяет к тем же фактам правила Python.
# Для B2–B4 можно передать документы или повторно использовать сохранённый facts.json.
#
# Путь данных через функции
# 1. prepare_profile выбирает требование. Для B2–B4 extract_facts обрабатывает исходные документы.
# 2. call_model (B1–B3) или decide_by_rules (B4) формирует предварительный ответ.
# 3. build_output проверяет ссылки и собирает итоговую оценку для assessment.json.
# 4. main сохраняет результат и журнал запуска run.json.

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from time import perf_counter

if __package__:
    from .structured_output import response_format, response_validator, validate_response
    from .extraction import extract_facts
    from .assessment_data import flatten_documents, FACT_METHODS, build_e04_package, build_output, is_e04_package, prepare_profile
    from .decision_rules import RULES_VERSION, decide_by_rules
else:
    from structured_output import response_format, response_validator, validate_response
    from extraction import extract_facts
    from assessment_data import flatten_documents, FACT_METHODS, build_e04_package, build_output, is_e04_package, prepare_profile
    from decision_rules import RULES_VERSION, decide_by_rules

PROJECT_ROOT = Path(__file__).resolve().parent
PROMPTS_DIR = Path(__file__).with_name("prompts")
ENV_PATH = PROJECT_ROOT / ".env"
RESULTS_PATH = PROJECT_ROOT / "results" / "track_b"
ENV_KEYS = {"MODEL", "BASE_URL", "API_KEY", "OPENAI_API_KEY", "LLM_MAX_TOKENS"}


# ── Настройки и служебные файлы ───────────────────────────────────────────
def validate_release_rubric(data, rubric, manifest):
    """Bind the external D01 file to every E05 requirement, or to the synthetic snapshot."""
    files = manifest["files"]
    raw = rubric.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    catalog = json.loads(raw)
    if "pairs_validate.json" in files or "pairs_12.json" in files:
        if manifest.get("rubric_sha256") != digest or manifest.get("rubric_version") != catalog["rubric_version"]:
            raise ValueError("Рубрика не совпадает с выпуском validate")
        return catalog
    if "pairs_20.json" in files:
        if files.get("criteria.json") != digest:
            raise ValueError("SHA-256 рубрики не совпадает с учебным выпуском")
        return catalog

    path = data / "requirements.json"
    if "requirements.json" not in files or not path.is_file():
        raise ValueError("В выпуске E05 отсутствует requirements.json")
    encoded = path.read_bytes()
    if hashlib.sha256(encoded).hexdigest() != files["requirements.json"]:
        raise ValueError("Изменён файл requirements.json")
    requirements = json.loads(encoded)
    if set(requirements) != {r["requirement_id"] for r in catalog["requirements"]}:
        raise ValueError("Состав требований E05 не совпадает с рубрикой")
    for rid, record in requirements.items():
        if record.get("d01_sha256") != digest:
            raise ValueError(f"{rid}: SHA-256 рубрики не совпадает с d01_sha256 выпуска E05")
        if record.get("pilot", {}).get("rubric_version") != catalog["rubric_version"]:
            raise ValueError(f"{rid}: версия рубрики не совпадает с выпуском E05")
    return catalog


# Из .env читаем только параметры подключения и генерации из списка ENV_KEYS.
def read_project_env(path):
    try:
        contents = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}

    values = {}
    for line in contents.splitlines():
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if not separator or key not in ENV_KEYS:
            continue

        # Разрешаем значения в кавычках и комментарии после значения без кавычек.
        match = re.fullmatch(r'''(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?''', value.strip())
        if match:
            values[key] = next(group for group in match.groups() if group is not None)

    return values


# В оценку включаем версию метода и рубрики. Подробности запуска остаются в run.json.
def assessment_metadata(log):
    return {
        "run_id": log["run_id"], "pipeline": log["pipeline"], "rubric_version": log["rubric_version"],
        "rules_version": log.get("rules_version", "not_applicable"), "run_status": "success",
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ── Подключение к модели для B1–B3 ────────────────────────────────────────
def add_model_arguments(parser):
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--temperature", type=float, default=0)
    parser.add_argument("--timeout", type=float, default=60)


# Настройки модели для B1–B3. Параметры командной строки имеют приоритет над окружением и .env.
def configure_model(parser, args):
    try:
        project_env = read_project_env(ENV_PATH)
    except (OSError, UnicodeError):
        parser.error("Cannot read the project .env file.")

    args.model = args.model or os.environ.get("MODEL") or project_env.get("MODEL")
    args.base_url = args.base_url or os.environ.get("BASE_URL") or project_env.get("BASE_URL")

    # Явный лимит из командной строки уже проверен парсером как целое число.
    if args.max_tokens is None:
        try:
            args.max_tokens = int(os.environ.get("LLM_MAX_TOKENS") or project_env.get("LLM_MAX_TOKENS") or "2048")
        except ValueError:
            parser.error("LLM_MAX_TOKENS must be an integer.")

    if not args.model or not args.base_url:
        parser.error("Set MODEL and BASE_URL in the project .env or environment, or pass --model and --base-url.")
    if args.max_tokens < 1 or args.timeout <= 0:
        parser.error("The token limit and timeout must be positive.")

    api_key = os.environ.get("API_KEY") or os.environ.get("OPENAI_API_KEY")
    # Ключ из .env разрешаем отправлять только на адрес, указанный в том же файле.
    if not api_key and args.base_url.rstrip("/") == project_env.get("BASE_URL", "").rstrip("/"):
        api_key = project_env.get("API_KEY") or project_env.get("OPENAI_API_KEY")

    # Один клиент на весь запуск. Отключаем повторы для точного учёта запросов.
    # B4 с готовыми фактами не загружает SDK.
    from openai import OpenAI

    args.anonymous = not api_key
    return OpenAI(
        base_url=args.base_url,
        api_key=api_key or "local",
        timeout=args.timeout,
        max_retries=0,
    )


# ── Запрос к модели и обработка ошибок ────────────────────────────────────
# Один запрос к API. В журнале отдельно отмечаем ошибку соединения, отказ модели
# и ошибку разбора ответа, чтобы различать причины неудачного запуска.
def call_model(args, client, prompt, model_input, log):
    # Строгий формат обязателен и для извлечения, и для оценки.
    fmt = response_format(log["stage"], args.method, model_input)
    schema = fmt["json_schema"]["schema"]
    validator = response_validator(schema)
    from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAIError, omit

    log["run_status"] = "request_error"
    log["calls"] += 1
    try:
        completion = client.chat.completions.create(
            model=args.model,
            extra_headers={"Authorization": omit} if args.anonymous else {},
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            response_format=fmt,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(model_input, ensure_ascii=False)},
            ],
        )
    except OpenAIError as error:
        # Не записываем тело ответа провайдера, оно может содержать исходный текст.
        if isinstance(error, APIStatusError):
            log.update(error_type="http_error", http_status=error.status_code)
        elif isinstance(error, APITimeoutError):
            log["error_type"] = "timeout"
        elif isinstance(error, APIConnectionError):
            log["error_type"] = "connection_error"
        else:
            log["error_type"] = type(error).__name__
        raise RuntimeError("Model request failed") from error

    log["run_status"] = "invalid_response"
    log["model_reported"] = completion.model
    usage = completion.usage.model_dump(exclude_unset=True) if completion.usage else None
    log.setdefault("requests", []).append({
        "stage": log["stage"], "model": log["model_reported"], "usage": usage,
        "schema": fmt["json_schema"]["name"],
        "schema_sha256": hashlib.sha256(json.dumps(schema).encode()).hexdigest(),
    })
    if usage:
        totals = log["tokens"] or {}
        for key, value in usage.items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
        log["tokens"] = totals
    choice = completion.choices[0]
    log["finish_reason"] = choice.finish_reason

    # Отказ модели обрабатываем отдельно. Его нельзя считать оценкой INSUFFICIENT.
    message = choice.message
    if message.refusal or log["finish_reason"] == "content_filter":
        log["run_status"] = "refusal"
        raise ValueError("The model refused the assessment")

    # Внешний JSON описывает ответ API. Саму оценку модель возвращает строкой внутри message.
    if log["finish_reason"] != "stop":
        raise ValueError("Incomplete structured response")

    content = message.content
    if not isinstance(content, str):
        raise ValueError("The model did not return text")
    answer = json.loads(content)
    validate_response(answer, validator)
    return answer


def record_failure(log, error):
    log.setdefault("error_type", type(error).__name__)
    if log["run_status"] in ("input_error", "invalid_response") and type(error) is ValueError:
        log["error_detail"] = str(error)


# ── Запуск одного метода ──────────────────────────────────────────────────
# Точка входа. За один запуск выполняется только метод, указанный в --method.
def main(argv=None, *, quiet=False):
    parser = argparse.ArgumentParser(description="Run a Track B method on one candidate and requirement.")
    parser.add_argument("--method", choices=("b1", "b2", *FACT_METHODS), required=True)
    parser.add_argument("--requirement", help="Indicator ID for a raw E05 profile, e.g. ML-2.1")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--rubric", type=Path, help="Shared rubric JSON. Defaults to criteria.json for B2-B4.")
    parser.add_argument("--output-dir", type=Path, help="Defaults to results/track_b/<method>/<timestamp>.")
    add_model_arguments(parser)
    args = parser.parse_args(argv)

    # B1 может получить критерии из входного пакета. Для B2–B4 по умолчанию берём criteria.json.
    if args.method != "b1" and args.rubric is None:
        args.rubric = PROJECT_ROOT / "criteria.json"

    use_rules = args.method == "b4"
    # Для готового файла фактов B4 не требует модели.
    try:
        input_bytes = args.input.read_bytes()
        source = json.loads(input_bytes.decode("utf-8-sig"))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not isinstance(source, dict):
        parser.error("Expected a JSON object")

    raw = "documents" in source
    extracting = raw and args.method != "b1"
    if args.requirement:
        current = source.get("requirement_id") or source.get("requirement", {}).get("requirement_id")
        if current and current != args.requirement:
            parser.error("Input requirement differs from --requirement")
        source["requirement_id"] = args.requirement

    if raw and "requirement" not in source:
        args.rubric = args.rubric or PROJECT_ROOT / "criteria.json"
        manifest_path = args.input.parent / "manifest.json"
        if "profile" in source and manifest_path.is_file():
            try:
                validate_release_rubric(args.input.parent, args.rubric, json.loads(manifest_path.read_bytes()))
            except (OSError, ValueError, KeyError) as error:
                parser.error(str(error))
        if "profile" in source and "requirement_id" not in source:
            parser.error("Pass --requirement for an E05 profile")


    # Каждый запуск получает свою папку. Повторный запуск не должен затереть прошлые результаты.
    if args.output_dir is None:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        args.output_dir = RESULTS_PATH / args.method / run_id
    args.output_dir = args.output_dir.resolve()

    try:
        args.output_dir.mkdir(parents=True)
    except OSError as error:
        parser.exit(1, f"Cannot create run directory: {error}\n")

    started = perf_counter()
    assessment_path = args.output_dir / "assessment.json"
    log_path = args.output_dir / "run.json"

    # Учитываем и извлечение, и проверку, и итоговый запрос к модели.
    log = {
        "run_id": args.output_dir.name,
        "pipeline": args.method.upper(),
        "tokens": None,
        "calls": 0,
        "run_status": "input_error",
    }

    # ── 1. Подготовка данных ──────────────────────────────────────────────
    client = None
    try:
        if extracting or not use_rules:
            client = configure_model(parser, args)
        rubric_source = None
        log["input_sha256"] = hashlib.sha256(input_bytes).hexdigest()
        # В выпуске E05 нет выбранного индикатора. Берём его из --requirement.
        if raw and is_e04_package(source) and "requirement" not in source:
            source = dict(candidate_id=source["profile"]["candidate_id"],
                          projects=source["profile"].get("projects", []),
                          documents=flatten_documents(source), requirement_id=source["requirement_id"])

        # Отдельный хеш рубрики помогает заметить изменение критериев при тех же фактах.
        if args.rubric is not None:
            rubric_bytes = args.rubric.read_bytes()
            log["rubric_sha256"] = hashlib.sha256(rubric_bytes).hexdigest()
            rubric_source = json.loads(rubric_bytes.decode("utf-8-sig"))

        # ── 1а. Общие цитаты и факты для B2–B4 ────────────────────────────
        if extracting:
            documents = prepare_profile(source, rubric_source, method="b1")
            log["model_requested"] = args.model
            log["extraction_prompts"] = {}

            def predict(stage, payload):
                log["stage"] = stage
                prompt = (PROMPTS_DIR / f"{stage}_v1.txt").read_text(encoding="utf-8")
                log["extraction_prompts"][stage] = hashlib.sha256(prompt.encode()).hexdigest()
                return call_model(args, client, prompt, payload, log)

            source = extract_facts(documents, predict)
            log["run_status"] = "write_error"
            facts_path = args.output_dir / "facts.json"
            write_json(facts_path, source)
            input_bytes = facts_path.read_bytes()
            log["run_status"] = "input_error"

        if extracting or args.method in FACT_METHODS or "extracted_facts" in source and args.method == "b2":
            log["facts_sha256"] = hashlib.sha256(input_bytes).hexdigest()

        log["stage"] = "assessment"
        # В assessment_data.py отбираем только те поля, которые разрешены выбранному методу.
        profile = prepare_profile(source, rubric_source, method=args.method)
        log.update(candidate_id=profile["candidate_id"], requirement_id=profile["requirement"]["requirement_id"],
                   rubric_version=profile["rubric_version"])

        # ── 2. Оценка по правилам B4 или через модель B1–B3 ───────────────
        if use_rules:
            log["rules_version"] = RULES_VERSION
            answer = decide_by_rules(profile)
        else:
            prompt_path = PROMPTS_DIR / f"{args.method}_v1.txt"
            prompt = prompt_path.read_text(encoding="utf-8")
            log.update(model_requested=args.model, prompt_version=prompt_path.stem,
                       parameters={"temperature": args.temperature, "max_tokens": args.max_tokens, "timeout_seconds": args.timeout},
                       prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
            answer = call_model(args, client, prompt, profile, log)

        # ── 3. Проверка ответа и сборка результата ────────────────────────
        output = build_output(profile, answer)
        log["state"] = output["assessment"]["state"]
        output["metadata"] = assessment_metadata(log)

        # Если B1 получил пакет E04, возвращаем оценку также в формате исходного пакета.
        package = build_e04_package(source, profile, output) if args.method == "b1" and is_e04_package(source) else None
        if package is not None:
            output = package["answer"]

        # ── 4. Сохранение оценки и журнала ────────────────────────────────
        log["run_status"] = "write_error"
        write_json(assessment_path, output)
        if package is not None:
            write_json(args.output_dir / "e04.json", package)
        log["run_status"] = "success"
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError) as error:
        record_failure(log, error)
    finally:
        if client is not None:
            client.close()

    # После перехваченной ошибки выполнение тоже попадает сюда. В журнале останется этап сбоя.
    log["elapsed_seconds"] = round(perf_counter() - started, 3)
    # Журнал нужен и при ошибке, когда итогового assessment.json нет.
    write_json(log_path, log)

    if log["run_status"] != "success":
        parser.exit(1, f"{log['pipeline']} failed ({log['run_status']}). Log: {log_path}\n")

    if quiet:
        return log
    print(f"{log['pipeline']} выполнен. Оценка: {output['assessment']['state']}")
    print(f"Подробный ответ: {assessment_path}")
    print(f"Журнал запуска: {log_path}")


if __name__ == "__main__":
    main()
