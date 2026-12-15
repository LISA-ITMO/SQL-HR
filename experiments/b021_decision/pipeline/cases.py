"""Dasha's twenty worked examples, copied from her rules table."""

CASES = [
    {"id": "R01", "requirement_id": "ML-2.1", "cv": "Команда применила CatBoost для оттока", "application": "Я готовил данные и строил графики", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R02", "requirement_id": "ML-2.1", "cv": "Я обучил CatBoost для оттока в A", "application": "В A я выбрал CatBoost", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R03", "requirement_id": "ML-2.1", "cv": "Я обучил CatBoost для оттока в A", "application": "В B я выбрал CatBoost", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R04", "requirement_id": "ML-2.1", "cv": "Знаю CatBoost", "application": "Планирую освоить CatBoost", "state": "INSUFFICIENT", "defer": False, "conflict": False},
    {"id": "R05", "requirement_id": "ML-2.3", "cv": "В A я обучил модель оттока и измерил ROC-AUC на тесте. Классы сбалансированы", "application": "В A я выбрал ROC-AUC для этой модели", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R06", "requirement_id": "ML-2.3", "cv": "В A я обучил модель оттока и измерил ROC-AUC на тесте. Классы сбалансированы", "application": "В B я выбрал ROC-AUC для этой модели", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R07", "requirement_id": "ML-2.3", "cv": "Я обучил модель оттока", "application": "Я выбрал F1 для неё", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R08", "requirement_id": "ML-2.1", "cv": "Я обучил CatBoost для оттока", "application": "Я обучил CatBoost для оттока", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R09", "requirement_id": "ML-2.1", "cv": "Для оттока применили CatBoost", "application": "Метод выбрали и обучили", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R10", "requirement_id": "ML-2.1", "cv": "Я выбрал и обучил CatBoost для оттока", "application": "Метод выбрал только руководитель, я его обучил", "state": "PARTIAL", "defer": True, "conflict": True},
    {"id": "R11", "requirement_id": "ML-2.1", "cv": "Я выбрал и обучил CatBoost для оттока. На тесте ROC-AUC 0,85", "application": "У той же модели на том же тесте ROC-AUC 0,81", "state": "SUPPORTED", "defer": False, "conflict": True},
    {"id": "R12", "requirement_id": "ML-2.1", "cv": "Для оттока я обучил CatBoost", "application": "Для оттока я выбрал XGBoost", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R13", "requirement_id": "ML-2.1", "cv": "В первом запуске я обучил CatBoost для оттока", "application": "Только во втором независимом запуске я выбрал CatBoost", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R14", "requirement_id": "BD-2.1", "cv": "В задаче оттока клиенты train и test не должны пересекаться", "application": "Я проверил пересечение по ID клиента", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R15", "requirement_id": "ML-2.2", "cv": "Я заполнил пропуски медианой", "application": "На тех же данных я отобрал признаки по дисперсии", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R16", "requirement_id": "ML-2.3", "cv": "Я выбрал и измерил F1 на тесте для классификатора", "application": "Доля положительных примеров 1%", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R17", "requirement_id": "ML-2.3", "cv": "Из-за 1% положительных примеров я выбрал PR-AUC", "application": "Я вычислил PR-AUC на тесте для этой модели", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R18", "requirement_id": "ML-2.3", "cv": "Я выбрал и измерил F1 на тесте для классификатора", "application": "Распределение классов неизвестно", "state": "PARTIAL", "defer": False, "conflict": False},
    {"id": "R19", "requirement_id": "ML-2.3", "cv": "Для регрессии цены я выбрал MAE", "application": "Я вычислил MAE на отложенной выборке", "state": "SUPPORTED", "defer": False, "conflict": False},
    {"id": "R20", "requirement_id": "ML-2.1", "cv": "Я обучил CatBoost для оттока в A", "application": "", "state": "PARTIAL", "defer": False, "conflict": False},
]
