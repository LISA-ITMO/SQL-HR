# Полный пример ответа для одной пары «кандидат × индикатор»

[Как получаем этот ответ и сравниваем B1–B4](method_overview.md)

В учебном примере проверяем ML-2.1 для кандидата P001. Команда применила CatBoost, а кандидат описал свой вклад в подготовку данных. Поэтому подтверждены C1 и C2. Для C3 сведений не хватает. Ожидаемый итог — `PARTIAL`.

Уровень «С» и критерии C1–C3 выбраны для примера. Оба документа вымышлены и описывают один проект. Значения в `metadata` демонстрационные.

```json
{
  "candidate_id": "P001",
  "role": "ML Engineer",
  "krm_version": "ITMO 3.0",
  "competency_id": "ML-2",
  "requirement_id": "ML-2.1",
  "target_level": "С",
  "evidence": [
    {
      "evidence_id": "E01",
      "source": {
        "document_id": "DOC001",
        "filename": "cv.pdf",
        "document_type": "cv",
        "text_version": "v1",
        "page": 2,
        "field": null,
        "start": 0,
        "end": 118
      },
      "quote": "В составе команды разработали модель прогнозирования оттока клиентов с использованием CatBoost. Получили ROC-AUC 0.85."
    },
    {
      "evidence_id": "E02",
      "source": {
        "document_id": "DOC002",
        "filename": "application.json",
        "document_type": "application_form",
        "text_version": "v1",
        "page": null,
        "field": "Опыт работы с машинным обучением",
        "start": 0,
        "end": 76
      },
      "quote": "В проекте прогнозирования оттока клиентов я готовил данные и строил графики."
    }
  ],
  "extracted_facts": [
    {
      "fact_id": "F01",
      "evidence_ids": [
        "E01"
      ],
      "actor": "team",
      "action": "Разработали модель прогнозирования оттока клиентов",
      "project_id": "PR01",
      "project": "Прогнозирование оттока клиентов",
      "technologies": [
        "CatBoost"
      ],
      "result": "ROC-AUC 0.85",
      "attribution": "collective",
      "supported_criteria": [
        "C1",
        "C2"
      ]
    },
    {
      "fact_id": "F02",
      "evidence_ids": [
        "E02"
      ],
      "actor": "candidate",
      "action": "Готовил данные и строил графики",
      "project_id": "PR01",
      "project": "Прогнозирование оттока клиентов",
      "technologies": [],
      "result": null,
      "attribution": "self_reported_individual",
      "supported_criteria": [
        "C1"
      ]
    }
  ],
  "criteria": [
    {
      "criterion_id": "C1",
      "description": "Описана конкретная задача машинного обучения",
      "required": true,
      "applicable": true,
      "status": "SUPPORTED",
      "fact_ids": [
        "F01",
        "F02"
      ],
      "evidence_ids": [
        "E01",
        "E02"
      ],
      "reason": "В обоих документах названа задача прогнозирования оттока клиентов."
    },
    {
      "criterion_id": "C2",
      "description": "Указан метод, который команда применила для решения этой задачи",
      "required": true,
      "applicable": true,
      "status": "SUPPORTED",
      "fact_ids": [
        "F01"
      ],
      "evidence_ids": [
        "E01"
      ],
      "reason": "В резюме указано, что команда использовала CatBoost."
    },
    {
      "criterion_id": "C3",
      "description": "Кандидат лично выбирал и применял метод для этой задачи",
      "required": true,
      "applicable": true,
      "status": "NOT_SUPPORTED",
      "fact_ids": [
        "F01",
        "F02"
      ],
      "evidence_ids": [
        "E01",
        "E02"
      ],
      "reason": "Команда применила CatBoost. Из своих действий кандидат описал подготовку данных и построение графиков. Кто выбирал и обучал модель, неизвестно."
    }
  ],
  "assessment": {
    "state": "PARTIAL",
    "covered_criteria": [
      "C1",
      "C2"
    ],
    "missing_criteria": [
      "C3"
    ],
    "evidence_ids": [
      "E01",
      "E02"
    ],
    "conflict_status": "none_detected",
    "conflicts": [],
    "counterevidence": [],
    "defer_to_human": false,
    "defer_reason": null,
    "reason_codes": [
      "INCOMPLETE_CRITERIA",
      "MISSING_INDIVIDUAL_ATTRIBUTION"
    ],
    "reason": "Задача и метод известны. Документы подтверждают участие кандидата в подготовке данных, но не позволяют установить, выбирал ли он метод и обучал ли модель."
  },
  "metadata": {
    "run_id": "DEMO-001",
    "pipeline": "B4",
    "rubric_version": "demo-v1",
    "rules_version": "demo-v1",
    "run_status": "success"
  }
}
```

## Как проверить пример

- В учебном резюме весь текст страницы 2 совпадает с цитатой E01. В анкете весь ответ на вопрос «Опыт работы с машинным обучением» совпадает с E02. Смещения считаются в символах Unicode от начала страницы или поля, с нуля. Правая граница исключается. Проверка в Python — `text[start:end] == quote`.
- В `criteria` перечислены все рассмотренные факты. В `supported_criteria` у каждого факта указаны только те условия, которые он подтверждает. Поэтому F01 и F02 рассмотрены для C3, но ни один из них не подтверждает C3.
- `NOT_SUPPORTED` у C3 означает, что личное применение метода по этим документам установить нельзя. Описания команды и кандидата совместимы, поэтому список конфликтов пуст. Правила позволяют выбрать `PARTIAL` без ручной проверки.
