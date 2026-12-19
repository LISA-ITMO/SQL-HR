"""Применение правил B4 к подготовленным фактам без обращения к модели."""

from collections import defaultdict

RULES_VERSION = "b4-v0.3"


# Для условного критерия различаем три случая. True — применим, False — исключён,
# None — данных недостаточно, чтобы определить применимость.
def applicability_of(criterion: dict, overrides: dict) -> bool | None:
    criterion_id = criterion["criterion_id"]
    if criterion_id in overrides:
        return overrides[criterion_id]
    if criterion.get("applicable_when", "always") == "always":
        return True
    return None


# B4. Связи факта с критериями уже указаны в supported_criteria.
# Правила решают, достаточно ли этих отметок в рамках одного проекта.
def decide_by_rules(profile):
    """Use only the facts of one project to decide a requirement."""
    requirement = profile["requirement"]
    requirement_id = requirement["requirement_id"]
    criteria = requirement["criteria"]

    # ── 1. Группировка фактов по проектам ─────────────────────────────────
    groups: dict[str, list] = defaultdict(list)
    conflicts = []
    for fact in profile["extracted_facts"]:
        # Без project_id используем ID самого факта, чтобы не объединить несвязанные события.
        groups[fact.get("project_id") or fact["fact_id"]].append(fact)

        # Сохраняем все конфликты для отчёта. Их влияние на итог определим после выбора проекта.
        if fact.get("conflict"):
            conflicts.append({
                "evidence_ids": fact["evidence_ids"],
                "reason": f"Противоречие отмечено в факте {fact['fact_id']}.",
            })

    # ── 2. Применимость критериев и подсчёт подтверждений ─────────────────
    overrides = profile.get("applicability", {})
    per_project = profile.get("project_applicability", {})

    def applicability(key):
        settings = {**overrides, **per_project.get(key, {})}
        return {item["criterion_id"]: applicability_of(item, settings) for item in criteria}

    # Для каждого проекта считаем множество подтверждённых критериев.
    # Несколько фактов по одному критерию дают одну отметку.
    def supported_by(group, applicable):
        found = set()
        for fact in group:
            if fact.get("conflict") and fact.get("conflict_affects_requirement", True):
                continue
            found.update(fact.get("supported_criteria", []))

        # В зачёт идут только критерии с известной положительной применимостью.
        return {item for item in found if applicable[item] is True}


    # Конфликт блокирует решение по проекту, если явно не указано, что он не влияет на требование.
    def blocked(key):
        return any(f.get("conflict") and f.get("conflict_affects_requirement", True)
                   for f in groups[key])

    # ── 3. Выбор проекта ──────────────────────────────────────────────────
    ranked = [(supported_by(group, applicability(key)), key) for key, group in groups.items()]

    # Сначала выбираем проект с наибольшим числом подтверждений. При равенстве
    # предпочитаем проект без блокирующего конфликта, затем сортируем по ID.
    def rank(item):
        support, key = item
        # При разных условиях C3 полностью подтверждённый проект имеет приоритет.
        flags = applicability(key)
        full = all(flags[c["criterion_id"]] is False or c["criterion_id"] in support
                   for c in criteria if c.get("required", True))
        return (bool(per_project) and (not full or blocked(key)), -len(support), blocked(key), key)

    ranked.sort(key=rank)
    best_support, best_key = ranked[0] if ranked else (set(), None)

    # В tied попадают проекты с тем же набором критериев, что у лучшего проекта.
    # Одного совпадения количества критериев недостаточно.
    applicable = applicability(best_key)
    tied = [key for support, key in ranked if support == best_support]

    # Отдельно учитываем обязательные критерии, для которых ещё неясно, применимы ли они.
    required_applicable = [item["criterion_id"] for item in criteria if item.get("required", True) and applicable[item["criterion_id"]] is True]
    unknown_required = [item["criterion_id"] for item in criteria if item.get("required", True) and applicable[item["criterion_id"]] is None]

    # Для полного подтверждения все обязательные применимые критерии должны быть
    # закрыты в одном проекте. Неизвестная применимость обязательного критерия мешает этому.
    complete = set(required_applicable) <= best_support and not unknown_required

    # Объединение по всем проектам помогает отличить частичное подтверждение от отсутствия данных.
    anywhere = set()
    for support, _key in ranked:
        anywhere |= support

    # ── 4. Проверка конфликтов и выбор итогового статуса ──────────────────
    blocks_full = any(blocked(key) for key in groups)

    # Если выбранный проект сам подтверждает всё требование, конфликты в других проектах
    # остаются в отчёте, но сами по себе не требуют ручной проверки.
    if complete and best_key is not None and not blocked(best_key):
        blocks_full = False

    # Если несколько проектов дают одинаковый неполный набор, сохраняем частичный итог,
    # но не приписываем подтверждение отдельных критериев произвольно выбранному проекту.
    split = len(tied) > 1 and not complete

    # state хранит итог по требованию, chosen — критерии, которые можно зачесть в выбранном проекте.
    if complete and not blocks_full and not split:
        state = "SUPPORTED"
        chosen = best_support
    elif anywhere:
        state = "PARTIAL"
        chosen = set() if split else best_support
    else:
        state = "INSUFFICIENT"
        chosen = set()

    # Передача человеку — отдельный признак. Она может сопровождать частичную оценку.
    defer = blocks_full

    # ── 5. Обоснование по каждому критерию ────────────────────────────────
    # Для каждого критерия сохраняем объяснение и ссылки на факты выбранного проекта.
    rows = []
    for item in criteria:
        criterion_id = item["criterion_id"]
        is_applicable = applicable[criterion_id]

        # Различаем неприменимое условие и нехватку данных о его применимости.
        if is_applicable is False:
            status = "NOT_APPLICABLE"
            reason = "Условие к этой задаче не применяется."
        elif is_applicable is None:
            status = "NOT_SUPPORTED"
            reason = "Неизвестно, применяется ли условие. Полное подтверждение заблокировано."
        elif criterion_id in chosen:
            status = "SUPPORTED"
            reason = f"Условие закрыто фактами одного проекта ({best_key})."
        elif criterion_id in anywhere and split:
            status = "NOT_SUPPORTED"
            reason = "Условие есть в документах, но не вместе с остальными в одном проекте."
        else:
            status = "NOT_SUPPORTED"
            reason = "В фактах одного проекта нет отметки, что условие выполнено."

        # В обоснование включаем только факты выбранного проекта без существенного конфликта.
        used = [
            fact for fact in groups[best_key]
            if criterion_id in fact.get("supported_criteria", [])
            and not (fact.get("conflict") and fact.get("conflict_affects_requirement", True))
        ] if status == "SUPPORTED" else []

        rows.append({
            "criterion_id": criterion_id,
            "applicable": is_applicable,
            "status": status,
            "fact_ids": [fact["fact_id"] for fact in used],
            "evidence_ids": sorted({evidence_id for fact in used for evidence_id in fact["evidence_ids"]}),
            "reason": reason,
        })

    # ── 6. Итог и причины решения ─────────────────────────────────────────
    missing = set(required_applicable).difference(chosen).union(unknown_required)
    reason_codes = []

    # Причин может быть несколько. Например, одновременно не хватает фактов и есть конфликт.
    if missing:
        reason_codes.append("INCOMPLETE_CRITERIA")
    if unknown_required:
        reason_codes.append("UNKNOWN_APPLICABILITY")
    if split:
        reason_codes.append("SPLIT_ACROSS_PROJECTS")
    if conflicts:
        reason_codes.append("CONFLICT")
    if "C3" in missing and requirement_id == "ML-2.1":
        reason_codes.append("MISSING_INDIVIDUAL_ATTRIBUTION")

    return {
        "criteria": rows,
        "assessment": {
            "state": state,
            "evidence_ids": sorted({evidence_id for row in rows for evidence_id in row["evidence_ids"]}),
            "conflict_status": "unresolved" if conflicts else "none_detected",
            "conflicts": conflicts,
            "counterevidence": [],
            "defer_to_human": defer,
            "defer_reason": "Источники расходятся так, что это меняет итог." if defer else None,
            "reason_codes": reason_codes,
            "reason": {
                "SUPPORTED": "Все применимые условия закрыты фактами одного проекта.",
                "PARTIAL": "Часть условий подтверждена. Полного согласованного набора нет.",
                "INSUFFICIENT": "Ни одно условие по документам не подтверждено.",
            }[state],
        },
    }
