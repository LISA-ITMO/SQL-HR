# SQL-HR · пилот Track B 02.1

Проверяем, какие требования ML Engineer подтверждаются анкетой и резюме. Сравниваем решения модели по полным документам и по извлечённым фактам с решениями правил на тех же фактах.

| Задача | Где начать |
|---|---|
| Запустить B1–B4, Verify и расчёт метрик | [Сборка Кирилла](experiments/b021/README.md) · [ноутбук сравнения](experiments/b021/notebooks/02_all_methods.ipynb) |
| Проверить устойчивость ML-2.1 на восемнадцати правках | [Набор validate](experiments/b021/data/validate/README.md) · [ноутбук 04](experiments/b021/notebooks/04_validate.ipynb) |
| Подготовить независимую разметку | [Распределение пар и шаблоны](experiments/b021/task/README.md) |
| Воспроизвести B1–B3, независимую оценку, Verify и тесты Артёма | [Исходные раннеры](experiments/track_b/README.md) |
| Проверить правила сравнения | [Протокол](docs/track-b/paper_02.1/method/comparison_protocol.md) · [метод](docs/track-b/paper_02.1/method/method_overview.md) · [индикаторы КРМ](docs/track-b/paper_02.1/method/krm_pilot_notes.md) |
| Найти материалы статьи | [Пилот 02.1](docs/track-b/paper_02.1/README.md) · [обзор трека](docs/track-b/README.md) · [английский черновик](docs/track-b/paper_draft/paper.md) · [библиография](docs/track-b/paper_draft/references.md) |

## Первый запуск без API

Из корня репозитория в отдельном окружении Python 3.12 выполните

```bash
cd experiments/b021
python -m pip install -r requirements.txt
python -m jupyter lab notebooks/02_all_methods.ipynb
```

В настройках ноутбука выберите `DATASET = "synthetic"`, оставьте `RUN = False` и выполните ячейки до плана запросов. Для 20 учебных пар, одной модели и одного повтора план содержит 80 оценок до учёта сохранённых результатов.

Для реального прогона сверьте версию рубрики с выпуском E05 и инструкцией разметчиков. Храните ключи, анкеты, CV, исходную книгу КРМ и ответы разметчиков вне Git. Перед отправкой провайдеру проверьте обезличивание. Перед коммитом очистите выводы ноутбуков.

## Ветки

Исследовательские PR направляйте в [research/track-b-paper-02.1](https://github.com/LISA-ITMO/SQL-HR/tree/research/track-b-paper-02.1). [Доска команды](https://github.com/orgs/LISA-ITMO/projects/8/views/1).

Приложение SQL-HR, сервер, интерфейс, загрузчик, база и инструкции Docker остаются в [main](https://github.com/LISA-ITMO/SQL-HR/tree/main). [Версия приложения на момент разделения](https://github.com/LISA-ITMO/SQL-HR/tree/b59bbd184957cf77290198d1beae8694f5be0350).
