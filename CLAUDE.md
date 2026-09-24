# AI agent content — SEO content pipeline

Система генерации SEO-текстов на базе Master Prompt v6.6: конвейер из 5 блоков
(A→B→C→D→E), где каждый блок — код-коллекторы + LLM-агенты + гейт (блокирующее
условие) перед переходом дальше. Полная архитектура и обоснование —
[`TZ_SEO_Pipeline_Architecture.md`](TZ_SEO_Pipeline_Architecture.md). Не пытайтесь
пересобрать архитектуру из кода "с нуля" — сначала прочитайте этот файл, он
задокументирован как обязательный к соблюдению граф блоков.

## Как запустить пайплайн на странице

Есть два пути — используйте первый для новых проектов, второй уже отработан на
всех существующих `projects/*`, трогать его не нужно.

### 1. Единая точка входа (`scripts/run_pipeline.py`) — рекомендуется для новых страниц

Ведёт прогон через реальный `orchestrator/state_machine.py` (гейты, ретраи,
эскалация, журнал переходов, чекпойнты на диске — всё по-настоящему, не инлайновый
if/elif в скрипте):

```bash
python3 scripts/run_pipeline.py \
  --niche-config projects/my_project/niche_config.json \
  --page-slug "/some/slug/" \
  --project-dir projects/my_project \
  --gsc-export projects/my_project/input/gsc_export.xlsx \
  --serp-export projects/my_project/input/serp_export.xlsx \
  --competitor-page projects/my_project/input/competitor1.html \
  --competitor-page projects/my_project/input/competitor2.html
```

Флаги:
- `--stub-clients` — без сети/ключей, только для смоук-теста проводки (гейты/ретраи/
  журнал), НЕ для проверки качества контента — заглушки возвращают канонические
  ответы без структуры, реальные структурные гейты (например V4 в Block B) их не
  пропустят дальше пары ревизий, и это ожидаемо.
- `--non-interactive` — никогда не спрашивать оператора: падает/блокируется вместо
  вопроса (для CI). Без этого флага пайплайн реально останавливается и спрашивает
  в терминале, когда есть что спросить (см. ниже).
- `--allow-todo-markers` — не блокировать публикацию из-за незакрытых `[TODO]`.
- `--reviewer <email>` — кто резолвит Human Gate записи (по умолчанию
  `seo.advert21@gmail.com`).

Прогон резюмируемый: чекпойнты каждого блока лежат в
`<project-dir>/checkpoints/state_machine/`, отдельно от плоской раскладки
`block_a.json` и т.п., которую использует путь №2 ниже — файл найден на диске,
дорогой LLM-вызов не повторяется.

### 2. Исторический путь — `scripts/run_end_to_end_*.py` / `projects/*/run_block_*.py`

Так были собраны все текущие `projects/*` до этой сессии: каждый скрипт напрямую
вызывает `agents/block_*/pipeline.py` и сам инлайново гоняет `orchestrator/gates.py`,
не проходя через `state_machine.py`. Рабочий, проверенный путь — не трогайте и не
удаляйте эти скрипты, когда возвращаетесь к уже существующему проекту.

## Переменные окружения

`.env` в корне — реальные ключи, никогда не коммитится (`.gitignore`). Ничего не
подгружает `.env` автоматически (в кодовой базе нет `python-dotenv` или подобного)
— перед запуском экспортируйте переменные в окружение, например:

```bash
set -a && source .env && set +a
```

| Переменная | Для чего |
|---|---|
| `ANTHROPIC_API_KEY` | Прямой Anthropic API (запасной путь; основной — `agents/headless_claude.py` через CLI `claude` вашей Claude Code-сессии, без этого ключа) |
| `OPENROUTER_API_KEY` | Классификатор Block A (`OpenRouterClassifierClient`) + генерация пассажей Block C (`OpenRouterPassageWriterClient`, Gemini 3.8 Flash по умолчанию в `production_agents.real_client_set()` — отдельный usage-based биллинг, не лимит сессии Claude Code) и другие OpenRouter-вызовы |
| `GOOGLE_KNOWLEDGE_GRAPH_API_KEY` | `agents/block_d/kg_lookup.py` — реальный HTTPS-вызов Knowledge Graph Search API |
| `GOOGLE_SEARCH_API_KEY` | Google Custom Search (если используется в сборе конкурентов) |
| `XMLRIVER_USER_ID` / `XMLRIVER_API_KEY` | `integrations/serp_client.py` — реальный SERP через xmlriver (прокси Google), автоматически на каждом прогоне через `production_agents.block_a_runner` (топ-20 запросов GSC/Wordstat/Ahrefs → живой SERP + bold/top → 1-2 живых конкурента поверх сохранённых файлов, см. `agents/block_a/live_serp_collector.py`). Обязательная проверка в preflight — без рабочего XMLRIVER `scripts/run_pipeline.py` не стартует |
| `LOGFIRE_TOKEN` | `agents/observability.py` — опционально, трекинг LLM-вызовов (промпт/ответ/токены/латентность/block+agent) через Logfire. Без токена трейсинг не отправляется в облако — не запускать пайплайн не мешает |
| `LLM_TRACE_LOG_DIR` | `agents/observability.py` — опционально, локальный JSONL-лог LLM-вызовов (`<dir>/llm_calls.jsonl`) без внешних зависимостей, если `LOGFIRE_TOKEN` не задан. Без обеих переменных трейсинг выключен (`NoopLlmCallTracer`) |

См. `.env.example` для актуального списка ключей без значений.

## Observability LLM-вызовов

`agents/observability.py` — трекинг вызовов `agents/openrouter_client.py` и
`agents/headless_claude.py`: промпт (system+user), ответ, prompt/completion
tokens, латентность попытки, имя блока/агента. По умолчанию выключен
(`NoopLlmCallTracer`) — не пишет никуда, не требует зависимостей, не влияет на
тесты. Включается `LOGFIRE_TOKEN` (нужен `pip install logfire`, не прогнано
вживую в этой среде — нет сети/токена) или `LLM_TRACE_LOG_DIR` (локальный
JSONL, прогнан и покрыт `tests/test_observability.py`).

`call_structured()` в обоих транспортах принимает опциональные `block`/`agent`
(напр. `block="block_c", agent="passage_writer_agent"`) — попадают в трейс
каждой попытки вызова. Подключено пока только в
`agents/block_c/passage_writer_agent.py` (Headless- и OpenRouterPassageWriterClient)
как рабочий пример — остальные `*_agent.py` продолжают работать без меток
(`block`/`agent` опциональны, дефолт "unknown" в трейсе), подключать
адресно по необходимости, не массово.

Трейс оборачивает ОДНУ попытку вызова (`_attempt` внутри `call_structured()`),
не весь вызов с ретраями/фолбэком — иначе латентность/токены нескольких
попыток схлопнутся в одну запись. Обёрнут ВНУТРИ `rate_limiter.throttle()`,
не снаружи — иначе в латентность попадёт время ожидания слота лимитера.
Конфликтов с `rate_limiter.py` нет и не может быть по построению: трейсер —
либо no-op, либо append-only запись в свой файл, либо исходящий запрос к
Logfire, ни один не берёт лок `rate_limiter`'а.

## Архитектура блоков и гейтов

```
Блок A (сбор+классификация) → gate_a_to_b → Блок B (skeleton) → gate_b_to_c
  → Блок C (тексты пассажей) → gate_c_to_d → Блок D (триплеты) → gate_d_to_e
  → Блок E (валидаторы + consensus) → gate_e_to_publish
  → [Human Gate, только если факт HIGH-risk не верифицирован] → публикация
```

- Гейты — чистые функции в `orchestrator/gates.py`, без побочных эффектов; гейт-фейл
  штатно ведёт к ретраю на конкретный шаг (`orchestrator/retry_policy.py`), не к
  падению процесса.
- Правила для каждого блока — `rules/block_*_rules.md`, читаются агентами построчно
  через `load_rules_slice()`, не весь мастер-промпт целиком.
- Артефакты валидируются Pydantic-схемами `schemas/block_*.schema.py`.
- `orchestrator/production_agents.py` — адаптер, подключающий реальные
  `agents/block_*/pipeline.py` к `state_machine.py`. Важный нюанс: раннеры C/D/E по
  протоколу получают только артефакт непосредственного предшественника, но реальные
  `build_block_c/d/e_artifact()` требуют больше (например Block E нужны A, B, C и D
  разом) — решено через process-local кэш предков внутри `make_runners()`, подробности
  в докстринге модуля.

## Что реально спрашивает оператора (а не падает/молчит)

До этой сессии в кодовой базе не было ни одного `input()` — недостающие поля
`niche_config` падали как `ValidationError`, незакрытые `[TODO: нужен реальный
источник]` маркеры в тексте никто не проверял программно, а очередь Human Gate
(`human_review/queue.py`) заполнялась, но никогда не опустошалась. `scripts/run_pipeline.py`
+ `orchestrator/operator_io.py` закрывают все три случая (в интерактивном режиме;
`--non-interactive` вместо вопроса печатает причину и завершает процесс с ненулевым
кодом):

1. Недостающее/невалидное поле `niche_config` — вопрос по каждому полю, ответ
   сохраняется в `<project-dir>/niche_config.resolved.json`.
2. Незакрытые `[TODO]`-маркеры перед публикацией (`orchestrator/gates.scan_for_todo_markers`)
   — подтверждение "публиковать всё равно?" вместо тихой публикации.
3. Факты высокого риска из Block E (`consensus_check`, правило 9.6b) — очередь
   `human_review/queue.py` реально показывается оператору, решение патчит
   `ConsensusCheckRow.verified` и пересчитывает гейт (раньше `resolve()` ничего не
   писал обратно в артефакт — решение ревьюера терялось, см. докстринг модуля).

## Известные ограничения (честно, не скрыто)

- **Публикация в CMS не подключена вживую** — `integrations/cms_publish_client.HttpCmsPublishClient`
  существует, но ни разу не запускался против реальной CMS (нет доступа/креденшлов
  в этой среде). Сегодняшняя "публикация" — `InMemoryCmsPublishClient` (стаб) +
  экспорт `BlockC.docx` для копирайтера/ревьюера (`integrations/docx_export.py`).
- **GSC — не live API.** `agents/block_a/collector_gsc.py` парсит вручную скачанный
  .xlsx-экспорт из интерфейса Search Console, не вызывает Search Console API.
- **Postgres-бэкенды не прогнаны вживую** (`orchestrator/artifact_store.PostgresArtifactStore`,
  `journal.PostgresTransitionJournal`, `human_review/queue.PostgresHumanReviewQueue`) —
  в этой среде нет доступного сервера. Реальная персистентность сегодня —
  `File*`-варианты тех же протоколов (диск, JSON/JSONL).
- `fact_library/` — отдельная подсистема со своим бэклогом известных проблем
  извлечения фактов, см. [`fact_library/BACKLOG.md`](fact_library/BACKLOG.md).
  Не расширять её из задач оркестратора без явного запроса.

## Тесты

```bash
python3 -m pytest tests/ -q
```

На момент написания: 543 теста, без сети/ключей (все реальные LLM/API-клиенты
используются через `Stub*Client` в тестах). `tests/test_end_to_end.py` намеренно
ожидает, что Block E не проходит гейт на части реального прогона — см. докстринг
файла, это не регрессия.

Быстрый смоук-тест проводки (не качества контента) без сети/ключей:

```bash
python3 scripts/run_pipeline.py --stub-clients --non-interactive --allow-todo-markers \
  --niche-config <niche_config.json> --page-slug /test/ --project-dir /tmp/smoke \
  --gsc-export <существующий GSC export> --serp-export <существующий SERP export> \
  --competitor-page <существующая страница конкурента>
```
