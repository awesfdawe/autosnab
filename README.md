# АвтоСнаб

Прототип ИИ-закупщика для ресторанов и HoReCa: принимает заявку на русском языке, находит подходящие позиции в прайсе поставщиков (`catalog.json`) и выбирает самое выгодное предложение с учётом кратности упаковок и остатков.

Подробное устройство алгоритма поиска описано в [SEARCH.md](SEARCH.md).

## Стек

- Python 3.15+, управление зависимостями через `uv`
- Backend: Litestar
- Нечёткий поиск: `rapidfuzz`
- LLM: OpenAI-совместимый клиент (`openai`, режимы `chat_completions` и `responses`)
- Frontend: статический HTML / CSS / JS без сборщика (`src/autosnab/static/`)

## Быстрый старт

1. Установите зависимости:
   ```bash
   uv sync
   ```

2. Создайте `.env` на основе `.env.example`:
   ```bash
   cp .env.example .env
   ```
   Укажите как минимум `LLM_API_KEY`, при необходимости `LLM_BASE_URL`, `LLM_MODEL` и `LLM_API_MODE` (`chat_completions` или `responses`).

3. Запустите сервер:
   ```bash
   uv run autosnab
   ```
   Веб-интерфейс будет доступен по адресу `http://localhost:8000`.

## Проверка точности на `examples.json`

Для пакетного прогона заявок из `examples.json` и сверки с `example_answers.json`:

```bash
uv run autosnab-check
```

Полезные флаги:
- `--input <path>` — другой файл заявок (по умолчанию `examples.json`)
- `--expected <path>` — другой файл эталонов (по умолчанию `example_answers.json`)
- `--api-url http://localhost:8000` — проверка через запущенный HTTP-сервер вместо локального сервиса
- `--json` — вывод отчёта в JSON

## API-эндпоинты

- `GET /` — веб-интерфейс (подбор с диалогом, общая корзина с доставкой, загрузка CSV/XLSX и grid-каталог)
- `GET /catalog` — список всех позиций из `catalog.json`
- `GET /tariffs` — тарифы поставщиков (`min_order_rub` и `delivery_rub`)
- `GET /health` — проверка состояния сервиса и количества позиций
- `POST /search` — подбор по одному запросу (`{"query": "...", "previous_need": ...}`) с уточнением фасовки, сравнением до 3 вариантов и `trace`
- `POST /basket` — подбор самой дешёвой полной корзины с учётом минимальной суммы и доставки по поставщикам
- `POST /import/parse` и `POST /import/parse-text` — разбор заявки из CSV/XLSX или табличного текста с валидацией единиц и пропусков
- `POST /export/csv` — выгрузка готовой закупки в CSV (`offer_id`, `packs`, ...)
- `POST /evaluate` — пакетная обработка массива `[{"request_id": "...", "text": "..."}]`

## Сборка фронтенда для Space

```bash
uv run autosnab-space-build
```

Скрипт создаёт каталог `dist/space/` и архив `dist/autosnab-space.zip` со структурой:

```
index.html
_redirects
static/styles.css
static/app.js
```

Архив готов для загрузки в Space. На Space фронтенд обращается к бэкенду через `/__space/backend/`, локально — к корню сервера.

## Разработка и проверки

```bash
uv run ruff format
uv run ruff check
uv run ty check
uv run pytest -v
node --check src/autosnab/static/app.js
```
