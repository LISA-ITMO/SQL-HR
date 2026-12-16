# SQL-HR

SQL-HR — сервис подбора кандидатов из CSV-базы с LLM (OpenAI-совместимый API), FastAPI и Streamlit.

## Пилот B 02.1 · 7–13 декабря 2026 года

По резюме и анкете LISA проверяем, какие из четырёх требований ML Engineer кандидат подтвердил документами. Для каждого решения сохраняем цитаты и объясняем, каких сведений не хватает.

[Задачи команды](https://github.com/orgs/LISA-ITMO/projects/8) · [План спринта](docs/track-b/paper_02.1/plan.md) · [Описание метода](docs/track-b/paper_02.1/method/method_overview.md) · [Четыре индикатора КРМ](docs/track-b/paper_02.1/method/krm_pilot_notes.md) · [Пример JSON](docs/track-b/paper_02.1/method/output_example.md)

| Когда | Что готовим |
|---|---|
| 7–8 декабря | Согласуем требования, рубрику и формат данных |
| 9–10 декабря | Собираем 12 профилей, описываем правила и начинаем независимую разметку |
| 11 декабря | Проверяем всю цепочку на учебном примере |
| 12 декабря | Сравниваем B1, B3 и B4 на одних и тех же парах |
| 13 декабря | Показываем повторный запуск и разбираем ошибки |

Дарья отвечает за требования и рубрику, Екатерина за данные и JSON, Кирилл за извлечение и правила B4, Артём за сравнения и метрики. Для B3 и B4 берём один файл фактов, чтобы проверить, как меняется результат, когда решение вместо LLM принимают правила Python.

PR направляйте в `research/track-b-paper-02.1`. В GitHub размещайте код, учебные примеры и сводные результаты. Анкеты, резюме, личные ссылки и исходную книгу КРМ храните в закрытом хранилище.

[Материалы пилота](docs/track-b/paper_02.1/README.md) · [Широкий трек B](docs/track-b/README.md) · [Английский черновик](docs/track-b/paper_draft/paper.docx) · [Черновик в Markdown](docs/track-b/paper_draft/paper.md) · [Библиография](docs/track-b/paper_draft/references.md) · [Матрица литературы](docs/track-b/paper_draft/track-b-literature-matrix.xlsx)

## Деплой

1. Клонировать репозиторий и дать разрешения:
```bash
git clone -b main https://github.com/LISA-ITMO/SQL-HR
cd SQL-HR
mkdir -p results

# Для Linux
chmod 777 data results
chmod 755 db
```

2. Скопировать `candidates.csv` в папку `data/`.

3. Переименовать 'example.env' в `.env` заполнить поля `MODEL`, `API_KEY`, `BASE_URL`.
Текущее значение:
```env
MODEL=gpt-oss:120b
API_KEY=secret_key
BASE_URL=http://192.168.103.19:11434/v1
```

4. Запуск:
```bash
docker-compose up --build
```

5. Чтобы пересоздать БД:
- остановить сервисы:
```bash
docker-compose down
```
- удалить данные Postgres из папки `db/postgres`.

6. Запустить заново:
```bash
docker-compose up --build
```
