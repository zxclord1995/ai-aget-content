# Как реально работает пайплайн (as-built, по коду на 2026-09-18)

Этот файл — не замена `TZ_SEO_Pipeline_Architecture.md` (это ТЗ, "как должно быть
задумано") и не замена `CLAUDE.md` (это краткая шпаргалка по запуску). Здесь —
подробный разбор того, что реально делает код прямо сейчас: какие функции
вызываются, что считается кодом, а что решает LLM, какие места — заглушки или
компромиссы, и почему они приняты именно так.

---

## 1. Общая картина

На вход пайплайн получает `{page_slug, niche_config}` (плюс опциональные файлы:
GSC-выгрузка, SERP-выгрузка, HTML-страницы конкурентов). На выходе — артефакт
`block_e.json` со статусом публикации и (если нужно) экспорт `BlockC.docx` для
копирайтера.

Прогон идёт через 5 блоков строго по цепочке:

```
Block A (сбор + классификация)
   → gate_a_to_b
Block B (skeleton — план H2/H3)
   → gate_b_to_c
Block C (тексты пассажей)
   → gate_c_to_d
Block D (триплеты — фактурная разметка)
   → gate_d_to_e
Block E (валидаторы + consensus-check)
   → gate_e_to_publish
   → [Human Gate, если факт HIGH-risk] → публикация
```

Каждый блок — это **раннер** (функция `page_slug, предыдущий_артефакт, revision →
новый_артефакт`), гейт после него — **чистая функция без побочных эффектов**
(`orchestrator/gates.py`), которая либо пропускает дальше, либо возвращает
`retry_step` — номер шага (1-19 из мастер-промпта), на который нужно откатиться.
Ретрай — штатный сценарий, не исключение.

---

## 2. Оркестратор: state machine, гейты, retry

### 2.1 `orchestrator/state_machine.py`

`StateMachine.run(page_slug, niche_config)` — главный цикл (до 100 итераций,
иначе `MaxIterationsExceeded` — это уже баг проводки, не штатный гейт-фейл).
На каждой итерации:

1. Берёт раннер текущего блока и вызывает его с предыдущим артефактом.
2. Сохраняет результат в `ArtifactStore` (версионирование по `(page_slug, block,
   revision)`).
3. Прогоняет гейт этого блока над свежим артефактом.
4. Спрашивает `RetryPolicy.decide(...)`, что делать дальше.
5. Пишет запись в `TransitionJournal` (кто/когда/почему перешёл или откатился).

Раннер вызывается **строго** с артефактом непосредственного предшественника —
никакой "истории чата" между блоками. Это заложено в саму сигнатуру типов
(`BlockARunner`, `BlockBRunner`, ...) в state_machine.py.

**Частичный ретрай.** Если раннер блока в своей сигнатуре объявляет параметры
`previous_artifact`/`retry_scope` (проверяется через `inspect.signature` —
т.е. это opt-in per-раннер, а не общее для всех поведение), при RETRY именно
этого блока ему передаётся старый артефакт и список пострадавших элементов
(`h2_ref`/`heading_path`), чтобы перегенерировать не блок целиком, а только их.
Сейчас так умеет только `block_d_runner` — раньше Block D пересобирал **все**
триплеты страницы даже когда Hallucination Audit находил проблему в одном-двух
пассажах.

### 2.2 `orchestrator/gates.py`

Каждый гейт — чистая функция `(артефакт) -> GateResult`
(`gate_name`, `status`, `retry_step`, `reason`, `warnings`, опц. `retry_scope`).
Карта "шаг мастер-промпта (1-19) → блок пайплайна" (`STEP_TO_BLOCK`) переводит
`retry_step` в конкретный блок для отката.

Важный принцип: если проверка зависит от секции артефакта, которой физически
нет на проекте (`FlexibleSection.available=False` — например нет GSC-выгрузки),
гейт **не блокирует** пайплайн — превращает условие в warning. Иначе проект без
GSC никогда бы не прошёл гейт A→B.

Гейты по блокам:

- **`gate_a_to_b`** — правило 1.4c/1.4d: каждая GSC-ось с `impr_pct >= 3` должна
  иметь хотя бы одну морфо-группу. Плюс warning (не блок), если объём GSC-выгрузки
  ниже нормы по типу страницы (niche 150 / pillar,hub 500 запросов, v8.2 п.2.3).
- **`gate_b_to_c`** — тест 1.5 (дублирующиеся H2/H3) + Skeleton Matrix Validation
  V1-V4 (см. §4 ниже, разбор по коду). Любой провал V1-V4 → retry_step=6.
- **`gate_c_to_d`** —
  1) `editor_review.severity == "major"` → FAILED, retry_step=8. Добавлено
     2026-09-17: раньше editor реально писал "major" почти на каждом прогоне
     (H2 в произвольном порядке, смысловые дубли), но это был только текстовый
     warning, ничего не блокировавший — оператор прочитал черновик и сказал
     "структура текста кал", то же самое editor уже писал каждый раз, просто
     это никого не останавливало.
  2) Snippet Sentence Score < 0.9 у пассажа (правило 9.1c) — метрика считается
     всегда и лежит в артефакте, но сам **блок гейта отключён**
     (`ENFORCE_SNIPPET_SENTENCE_SCORE = False`, с 2026-09-16): на реальных
     прогонах чаще ловил семантически верные, но не буквально фразированные
     формулировки ("БК" вместо "букмекерские конторы"), из-за чего Block C уходил
     в дорогие полные перегенерации ради формальности. Чтобы вернуть — поставить
     `True` в `orchestrator/gates.py`.
- **`gate_d_to_e`** — `page_roles.is_implicit == True` → FAILED (retry_step=8,
  переписать lead). Триплеты с `Verified_Source == UNVERIFIED` (не прошли
  Hallucination Audit) → FAILED, retry_step=16, `retry_scope` = список
  `heading_path` (не индексов триплетов — см. §2.1 про частичный ретрай).
  Недостаток mention channels (правило 3.5, нужно 3 канала, ALT/ANCHOR_ONSITE не
  собираются вообще в этом пайплайне) — смягчено до warning, не блокирует:
  жёсткий блок душил бы публикацию систематически, не по вине конкретного прогона.
- **`gate_e_to_publish`** — 4-в-1 Яндекс (citation groups + BERT-поля) →
  FAILED если не закрыты; факты HIGH-risk без верификации (правило 9.6b) →
  **не retry, а `BLOCKED_HUMAN_REVIEW`** (точечный Human Gate на конкретный факт,
  не откат блока); блокирующие GAP-строки, L5-скор ниже целевого, блокирующие
  пункты финального чек-листа — всё ещё FAILED.

Плюс отдельная (не-гейт) функция `scan_for_todo_markers(block_c)` — ищет
буквальный `[TODO` во всех текстовых полях (lead/пассажи/FAQ/baseline).
Ничего не блокирует сама — решение (спросить оператора, отказаться публиковать)
принимает `scripts/run_pipeline.py`.

### 2.3 `orchestrator/retry_policy.py`

Чистая функция `(from_block, GateResult, история_попыток) -> RetryPlan` с 4
исходами:

- **ADVANCE** — гейт прошёл → следующий блок (`A→B→C→D→E→None`, где `None`
  на выходе из E означает "готово к публикации").
- **RETRY** — гейт не прошёл, лимит попыток не исчерпан (по умолчанию 3 на блок)
  → откат на `step_to_block(retry_step)`.
- **ESCALATE** — гейт не проходит уже 4-й раз подряд для одного блока — не "долго
  перегенерировать", а сигнал, что данные/агент блока сломаны и нужен человек.
- **HUMAN_REVIEW** — `BLOCKED_HUMAN_REVIEW` (правило 9.6b), НЕ откат на
  предыдущий блок.

### 2.4 `orchestrator/production_agents.py` — адаптер к реальным агентам

До этого модуля `StateMachine` в проде не запускался вообще — только в
`tests/test_orchestrator.py` против заглушек (`orchestrator/stub_agents.py`).
Реальные прогоны (`scripts/run_end_to_end_*.py`, `projects/*/run_block_*.py`)
вызывали `agents/block_*/pipeline.py` напрямую и сами инлайново гоняли гейты,
минуя state machine целиком.

Архитектурный зазор, который этот модуль обходит: протоколы раннеров передают
агенту строго артефакт предыдущего блока, но реальные
`build_block_c/d/e_artifact()` требуют больше (Block C нужен A и B, Block D —
A и C, Block E — A, B, C и D разом). Решение — `process-local` кэш предков
(`ancestor_cache`) внутри `make_runners()`: по мере прохождения A→B→C→D→E каждый
раннер кладёт свой результат в кэш, более поздние раннеры читают оттуда более
ранние артефакты. Это не новое хранилище — `ArtifactStore` остаётся единственной
персистентностью между процессами, кэш нужен только внутри одного вызова
`StateMachine.run()`.

**Чекпойнты**: каждый раннер сначала пытается `_load_checkpoint(block, page_slug,
revision)` — если артефакт уже лежит на диске (`ArtifactStore`), дорогой
LLM-вызов не повторяется. Это то, что делает прогон резюмируемым.

Клиенты — два набора:

- `real_client_set()` — реальные LLM/HTTP-клиенты (см. §7 про транспорт).
  `passage_writer` — единственный, кто ходит не в headless Claude CLI, а в
  OpenRouter (Gemini) — решение оператора 2026-09-16: самая частая по числу
  вызовов часть Block C переведена на отдельный usage-based биллинг, чтобы не
  съедать лимит сессии Claude Code.
- `stub_client_set()` — без сети/ключей, короткие но ненулевые ответы (для
  смоук-теста проводки, не качества).

---

## 3. Block A — сбор и классификация

`agents/block_a/pipeline.py` (743 строки) — код-коллекторы → LLM-классификатор
→ сборка `BlockAArtifact` (секции `a1`…`a17`, каждая — `FlexibleSection` с
флагом `available`).

### 3.1 Что заполняется чистым кодом (без LLM)

- `a3_citation_groups` (`citation_group_builder.py`) — топ-15 биграмм + топ-15
  триграмм по impression-доле, с фильтром обрывков на границах фраз (предлоги
  и т.п.).
- `a7_vertices` (`vertex_extractor.py`), `a9_predicate_map`
  (`predicate_extractor.py`, топ-7 предикатов-вершин), `a10_bold_families`
  (`bold_family_builder.py`), `a13_question_map` (`question_map_builder.py`),
  `a16_featured_snippets` (из SERP-выгрузки).
- `a2_catalog` — только узкий срез (чужие промокоды, T20/DO_NOT_MENTION),
  **не** полный каталог T1-T26 из мастер-промпта.
- `a17_intent_coverage` (`intent_library/coverage_matrix.py`) — см. ниже.

### 3.2 Что делает LLM

`classifier_agent.py` (620 строк) — единственное место LLM-вызовов в Block A,
4 задачи:

- `classify_axes` → `a1_gsc_axes` (группировка хвостов GSC в морфо-группы/оси).
- `classify_headings` (SEMANTIC/STRUCTURAL) → `a6_csm` (карта заголовков
  конкурентов).
- `detect_gaps` + `detect_consensus_topics` (два разных вызова) → `a11_gap_map`.

Модель по умолчанию — `claude-sonnet-5` (понижено с opus 2026-09-17). Реально
используемый клиент в проде — `OpenRouterClassifierClient`
(`google/gemini-3-flash-preview` по умолчанию), прогнан вживую с 2026-08-17.

`attribute_map_agent.py` — опционально заполняет `a12_attribute_map`, но
`attribute_map_client` в `real_client_set()` по умолчанию `None` — ни один
реальный прогон пока его не подключал.

Порядок важен: `a1_gsc_axes` строится в два прохода — сначала LLM-группировка
хвостов, а класс `1.4h` дописывается **после** того, как посчитан `a6_csm`
(нужно число покрытий конкурентами).

### 3.3 Что обычно `available=False`

`a4_paa_map` (нет отдельного PAA-источника — частично закрыто через `a13`),
полный `a2_catalog` (T1-T26), `a5_pfs` без указанного `official_source_domain`,
`a12_attribute_map` без клиента, `a17_intent_coverage` без словаря интентов
нужной вертикали.

### 3.4 `live_serp_collector.py` — живой сбор через XMLRIVER

Работает автоматически при каждом реальном прогоне (не только по флагу):
`select_top_queries` (топ-20 запросов GSC/Wordstat/Ahrefs по impr) →
`collect_live_serp` (по одному XMLRIVER-запросу на каждый; сбой одного запроса
копится в `failed_queries`, не роняет весь сбор) → `select_new_competitor_urls`
(1-2 новых домена сверх уже переданных вручную файлов) → `fetch_competitor_page`
(живой HTTP-фетч страницы). Результат смешивается с офлайн-файлами наравне —
дальнейший код не различает источник строки. Недоступность XMLRIVER ловит
`agents/preflight.py` **до** старта прогона.

### 3.5 `fact_library` внутри Block A

Автослияние в `a5_pfs` прямо внутри `build_block_a_artifact` (безопасно, если
`library/<vertical>/` не существует). Для HUB-страниц — round-robin по всем
накопленным сущностям (`merge_multi_into_pfs_section`), для обычных страниц —
fuzzy-match главной сущности против уже накопленного в библиотеке
(`_resolve_fact_library_entity`, по `entity_slug`).

`limit_generic=10` — жёсткий лимит на общие (не про конкретный бренд) факты
ниши: Block C дальше берёт только первые 20 строк `a5_pfs`
(`_key_facts_from_block_a`), и без этого лимита 78 `_generic`-фактов
(лицензирование/налоги/регулирование в `library/betting/`) заняли бы всю квоту,
и ни один бренд не попал бы в текст.

### 3.6 `intent_library` (A.17) — против "аишных заголовков"

Прямая причина появления этого модуля (запрос оператора 2026-09-16: "модели
придумывают странные аишные заголовки"). Без Page Intent Set
`skeleton_builder` обосновывает лишние H2 ("Отзывы игроков", "Методология
рейтинга") только общими знаниями о нише — темами, звучащими уместно, но не
подтверждёнными реальным спросом/конкурентами именно этой страницы.

`coverage_matrix.py` считает 4 сигнала на каждый интент словаря вертикали:
`gsc_impr_pct`, `csr_coverage` (покрытие в заголовках конкурентов),
`paa_triggers`, `bolds_matches`. `trigger_rules.py` — универсальный
интерпретатор правил (AND/OR по operator) решает `decision`
(включая `SKIP`). Всё, что не `SKIP`, попадает в Page Intent Set, который
Block B читает как `intent_candidates` — валидные `intent_id` защищены от
затирания при перестроении скелета.

---

## 4. Block B — skeleton (план H2/H3)

`agents/block_b/pipeline.py`:

1. **`skeleton_builder_agent.py`** (LLM, `claude-sonnet-5`) строит только
   content-H2: заголовок, формула (F1-F9), `fanout_axis_type`.
2. **`outline_builder_agent.py`** (LLM, отдельный вызов **после**) видит весь
   Skeleton + весь пул фактов + все кандидаты FAQ разом и раздаёт по строкам
   `content_brief`/`must_use_facts`. Добавлено после реального прогона, где
   8 из 10 FAQ без этого шага отвечали практически одно и то же.
3. **`baseline_builder.py`** — шаблонный код, не LLM:
   - `build_baseline_rows` (5.1d) — FAQ+Методология всегда для YMYL,
     "Ответственная игра" — только для gambling-вертикалей;
   - `build_product_ymyl_rows` (5.1f, 3 H2);
   - `build_decision_support_rows` (5.1h, 2 H2);
   - `assemble_full_skeleton` — сквозная перенумерация всего скелета.

### 4.1 `skeleton_validator.py` — V1-V4 (буквально по коду)

- **V1**: для CONTENT-строк с заданным `axis_class` — класс оси должен входить
  в `V1_VALID_H2_CLASSES` (иначе H2 построен на оси, для которой правило
  1.4h/5.1e его не разрешает).
- **V2**: каждая GSC-ось с `impr_pct >= 2` должна иметь `covered_by` — строку
  Skeleton, у которой `gsc_axis_ref == axis_name`.
- **V3**: каждая ось класса `KEEP_CONVERSION` должна иметь точку входа — H2
  **или** H3 (это отдельная, более мягкая проверка, чем V2, где годится
  только H2).
- **V4** — структурный баланс, счётчики только среди **content H2-строк**
  (не H2+H3 — это было баг-фиксом 2026-09-17):
  - `definitional_count >= 1`,
  - `catalog_with_f7_table_count >= 1` (formula=F7),
  - `procedural_count >= 1`,
  - `0 <= conditional_count <= 1`,
  - `1 <= keep_conversion_count <= 2`,
  - `0 <= niche_differentiator_count <= 2`.

Норма числа content-H2 по типу страницы (используется и здесь, и как целевой
диапазон в промпте skeleton_builder — **один источник правды**,
`H2_COUNT_NORMS_BY_PAGE_TYPE` в `orchestrator/gates.py`): niche 5-8, pillar
8-16, hub 12-16.

---

## 5. Block C — тексты пассажей

`agents/block_c/pipeline.py` (895 строк). Порядок:

```
lead_writer (1 LLM-вызов)
  → passage_writer (1 вызов на каждый content-H2 / FAQ / non-FAQ baseline)
  → counters.py (код: 6 из 7 критериев аудита)
  → passage_auditor (batch-LLM, только текст, без метаданных)
  → editor_agent (опционально, 1 вызов на всю статью)
```

### 5.1 `passage_auditor_agent.py` — 7 критериев (`PassageAuditCriteria`)

`atomic_answer`, `hook`, `bm25tp_anchor`, `citation_groups`,
`thematic_environment`, `snippet_sentence_score`, `antipattern`.

Из них **чистый код** (`counters.py`): atomic_answer, bm25tp_anchor,
citation_groups, thematic_environment, snippet_sentence_score, antipattern
(6 из 7). `hook` — гибрид: наличие 2-го предложения — код; "работает ли как
обещание" (`hook_quality_ok`) — решает LLM.

Аудитор батчится по 8 пассажей за вызов (`_BATCH_SIZE=8`), дополнительно
проверяет естественность (абзацы больше чем на одну тему, парцелляция,
приказной тон) и антифейковую конструкцию (А/Б по правилу 2.6d).

### 5.2 `editor_agent.py`

`severity` (`ok`/`minor`/`major`) отдаётся моделью напрямую, кодом не
пересчитывается. Один вызов на всю статью целиком; шаг полностью опционален
(`editor=None` — раннер его просто пропускает, гейт C→D тоже пропускает эту
проверку — см. §2.2).

### 5.3 `competitor_coverage_agent.py`

1 LLM-вызов на страницу: по outline + корпусу текстов конкурентов выдаёт по
каждому H2 `leads_with`/предпочтительный `format`/явные пробелы. Используется
как контекст для writer'а и может переопределить эвристику формата пассажа.

### 5.4 Snippet Sentence Score — формула (`counters.py`)

```
Score = 0.8 * query_coverage + 0.2 * phrase_bonus
```

`query_coverage` — доля уникальных слов запроса, найденных в пассаже после
нормализации (транслит + обрезка русских окончаний, порог схожести
`SequenceMatcher.ratio() >= 0.70`). `phrase_bonus` — честная оговорка в
докстринге: источник (мастер-промпт) не задаёт эту часть буквальной формулой,
поэтому это эвристика через `_min_window_span` — длина кратчайшего скользящего
окна текста, содержащего все слова запроса (чем компактнее, тем выше бонус).

### 5.5 Модель для пассажей

`passage_writer_agent.py` по умолчанию (headless/Anthropic-клиенты) — 
`claude-opus-5`. Но `orchestrator/production_agents.py:real_client_set()`
реально использует **`OpenRouterPassageWriterClient`**
(`google/gemini-3.8-flash` по умолчанию) — решение оператора 2026-09-16 после
сравнения вживую: самая дорогая по числу вызовов часть Block C переведена на
отдельный usage-based биллинг OpenRouter, не съедающий лимит Claude Code
сессии.

---

## 6. Block D — триплеты (фактурная разметка)

`agents/block_d/pipeline.py`. Каждый триплет — 27 полей (`TripletRow`): №,
Subject, Canonical Entity, MID, KG Category, Trusted Aliases, Surface Forms,
Predicate, Object, Type, PS, Salience, Topicality, Connectedness, Entity
Confidence, Mention Confidence, Status, Sentiment Polarity, UD Pattern,
Expected Case, Mention Channels, Heading Path, Best Realization Form,
Provenance Text Span, Path Membership, Disambiguation Phrase, Verified_Source.

LLM (`triplet_generator_agent.py`) отдаёт только черновик `TripletDraft`
(~13 полей). Всё остальное — код: `Status`/`Verified_Source`/`Mention
Channels` считаются пайплайном, `MID`/`KG Category` — через
`agents/block_d/kg_lookup.py` (реальный HTTPS-вызов Google Knowledge Graph
Search API).

### 6.1 `hallucination_audit.py`

`needs_hallucination_check` — фильтр по типу триплета: проверяются только
TEMPORAL/QUANTITATIVE с числом в Object, именованные DEFINITION и TRUST;
остальное сразу получает `VerifiedSource.OWN` (не UNVERIFIED, проверка не
нужна).

`matches_pfs` — двунаправленный substring-матч со схлопыванием пробелов-разрядов
чисел (значение из a5_pfs содержится в триплете ИЛИ наоборот). Если PFS не
совпал — считается `count_competitor_mentions` по сохранённым полным текстам
страниц конкурентов: `>=3` совпадения → `SERP_3_PLUS` (вес 0.9), `1-2` →
`SERP_1_2` (0.7), `0` → `UNVERIFIED` (это и есть то, что блокирует гейт D→E).

Ранее (до правки 2026-09-16) Block D сверялся только с `block_a.a5_pfs`,
который из-за `limit_generic=10` в Block A отсекал большую часть
`fact_library` — реальные уже верифицированные факты (например "легальный
оператор = юрлицо РФ") оставались недоступны Block D и уходили в UNVERIFIED
без причины. Сейчас `block_d_runner` подтягивает дополнительно до 100 строк
fact_library напрямую (`extra_pfs_rows`).

### 6.2 `page_roles.is_implicit`

Чистый код: `not _entity_appears_in_body(main_entity, content_blob)` —
буквальный поиск всех значимых слов (длиннее 2 символов) главной сущности
страницы в собранном теле текста (lead + пассажи + FAQ). `is_reference_page`
наследуется из `pivot_decision.needs_own_page` (решение ещё из Block A).
`is_author`/`is_publisher` всегда `False` — их нельзя вывести из данных одной
страницы.

### 6.3 `mention_channels.py`

Код: подстроковый поиск Subject/Object в Title, в текстах CONTENT-блоков и в
`meta_description` (META_CONTENT_TAG). `IMG_ALT_TAG` и `ANCHOR_*` никогда не
заполняются — нет данных об изображениях и внутренней перелинковке (отсюда
warning про mention channels в гейте D→E, не блок).

---

## 7. Block E — валидаторы и consensus-check

`agents/block_e/pipeline.py` — всего 45 строк:

```python
artifact = aggregator.build_block_e_artifact(...)
gate_result = gate_e_to_publish(artifact)
# PASSED -> publication_status = READY
# BLOCKED_HUMAN_REVIEW -> publication_status = READY_BLOCKED
#     + заполняется human_gate.blocking_fact_refs
# FAILED -> артефакт остаётся DRAFT, дальше решает retry_policy.py
```

### 7.1 `consensus_check_agent.py` — единственный LLM-вызов Block E

Сравнивает наши ключевые факты (из `a5_pfs`) с полными текстами страниц
конкурентов, классифицирует `verdict`
(`full_consensus`/`partial_consensus`/`outside_consensus`) и, для
`outside_consensus`, `risk_level` (уникальный/TRUST/низкий/средний/высокий —
правило 9.6b). **Блокирует публикацию не модель, а код**:
`ConsensusCheckRow.blocks_publication` — булево поле схемы, порог HIGH задан в
самой Pydantic-схеме, не в тексте, который вернула модель.

### 7.2 `four_in_one_yandex_check` — 4 проверки, все код

- `citation_groups_audit` — буквальные вхождения биграмм/триграмм A.3,
  **пересчитывается заново** на финальном собранном тексте после Block D, не
  наследуется из `block_c.json` (ТЗ 2.5: гейт — код над свежими данными, не
  доверие истории чата).
- `bert_fields_check` — 4 поля, которые реально видит BERT Яндекса: TITLE,
  H1 + первые 60 слов H2/H3, lead + первые 60 слов первого пассажа,
  META_DESCRIPTION. Countable-поиск слов главного запроса в каждом поле.
- `sentence_based_check` — есть ли хотя бы одно предложение, содержащее все
  слова запроса разом.
- `title_formula_check`.

### 7.3 Остальные секции — откуда берутся

- `gap_checklist` (`gap_checklist.py`, код) — каждое GAP-предложение из `a11`
  со статусом `PENDING` становится BLOCKING-строкой, не пропускает публикацию,
  пока человек не проставит `ACCEPTED`/`REJECTED`.
- `score_audit` (L1-L5, честная оговорка: "0/1/2 × вес" источник не задаёт
  буквальной формулой — каждый слой считается как `% пройденных
  под-проверок`). L1 — из V1-V4 Block B; L2 — atomic answer 15-70 слов;
  L3 — доля не-UNVERIFIED триплетов; L4 — 4-в-1 Яндекс; L9 — доля пассажей,
  прошедших ≥5 из 7 критериев аудита (не строго все 7 — `bm25tp_anchor` и
  `thematic_environment` условны); L5 — среднее L1-L4+L9.
- `final_checklist` (`aggregator.py`, код) — смесь BLOCKING (технические
  метки, чужие промокоды, filler-фразы, топ-7 канонических предикатов,
  vertex_audit, покрытие атрибутов, структурный baseline) и WARNING-пунктов
  (объём/плотность текста, редундантность, tocScore, IGS-покрытие функций,
  FSPE/AIO-метрики, гео-чеклист).

### 7.4 Связь с Block A

`citation_group_builder.py` считает топ-15+15 биграмм/триграмм **один раз** в
Block A; Block C использует тот же список для распределения по H2 писателю и
для встроенного (черновикового) аудита; Block E пересчитывает буквальные
вхождения **заново** на итоговом тексте — числа из `block_c.json` там не
используются как истина.

---

## 8. Транспорт до LLM

### 8.1 `agents/headless_claude.py`

Основной путь для большинства агентов (не требует `ANTHROPIC_API_KEY`,
использует уже авторизованную подписку Claude Code CLI). Механизм —
`subprocess.run(["claude", "-p", user_content, "--output-format", "json",
"--tools", "", "--no-session-persistence", "--system-prompt", system,
"--json-schema", schema, "--model", model, ...])`, `stdin=DEVNULL`. Бинарь
резолвится через `shutil.which("claude")`, при отсутствии — по glob-пути внутри
установленного VS Code-расширения. Ответ парсится из stdout как JSON, поле
`structured_output` валидируется в Pydantic-модель.

Fallback-цепочки по умолчанию: `claude-opus-5 → claude-sonnet-5`,
`claude-sonnet-5 → claude-haiku-4-5-20251001` (отключается
`LLM_FALLBACK_DISABLE=1`).

### 8.2 `agents/openrouter_client.py`

`requests.post("https://openrouter.ai/api/v1/chat/completions", ...)`,
`Authorization: Bearer {OPENROUTER_API_KEY}`. Использует
`response_format={"type": "json_schema", "strict": true}` с патчем схемы
(`_patch_schema_for_openai_strict` — добавляет `additionalProperties: false` и
все ключи в `required`, поскольку Pydantic не всегда так делает для вложенных
моделей). Экспоненциальный backoff между ретраями. Модель по умолчанию —
`google/gemini-3-flash-preview` (classifier) /
`google/gemini-3.8-flash` (passage writer).

### 8.3 `agents/model_transport.py`

Общая классификация сбоев: `invalid api key`, `credit balance is too low`,
`has not been trusted` и т.п. → **fatal** (не ретраится, поднимается сразу);
`rate limit`, `overloaded`, `timeout` → **retryable**. `run_with_fallback()`
перебирает цепочку моделей `[primary, *extra]` с ретраями на каждой; fatal-сбой
прерывает перебор цепочки немедленно.

---

## 9. Оператор: вопросы, TODO, Human Gate, preflight

### 9.1 `orchestrator/operator_io.py`

`InteractiveOperatorPrompt.ask/confirm` реально вызывают `input()`.
`NonInteractiveOperatorPrompt` вместо вопроса либо возвращает default, либо
бросает `OperatorInputRequired` (это то, что превращается в ненулевой код
завершения процесса при `--non-interactive`).

### 9.2 `scripts/run_pipeline.py`

- **Недостающие поля niche_config**: цикл — пробует
  `NicheConfig.model_validate(raw)`, при `ValidationError` для каждой ошибки
  строит вопрос по пути поля (`loc`), пишет ответ обратно в `raw` через
  `_set_by_path`, повторяет валидацию — пока не пройдёт. Итог сохраняется в
  `<project-dir>/niche_config.resolved.json`.
- **TODO-маркеры**: вызывает `gates.scan_for_todo_markers(block_c)`; если
  найдены — при `--allow-todo-markers` продолжает, при `--non-interactive` без
  этого флага завершает процесс с ошибкой, иначе спрашивает
  `prompt.confirm("публиковать всё равно?")`.
- **Human Gate**: `_drain_human_review` — итерирует `queue.pending()`, по
  каждому факту спрашивает подтверждение у оператора, резолвит через
  `queue.resolve()`, затем **вручную** пересобирает `ConsensusCheckRow.verified
  = True` в свежих строках артефакта и **заново вызывает**
  `gates.gate_e_to_publish` — раньше `queue.resolve()` сам ничего не писал
  обратно в артефакт, и решение ревьюера терялось (см. докстринг модуля
  `human_review/queue.py`).

### 9.3 `human_review/queue.py`

Протокол `HumanReviewQueue` (`enqueue`/`pending`/`resolve`), три бэкенда:
`InMemoryHumanReviewQueue`, `FileHumanReviewQueue` (диск, JSON — используется
по умолчанию в `run_pipeline.py`,
`<project-dir>/checkpoints/human_review_queue.json`),
`PostgresHumanReviewQueue` (существует, но не прогнан вживую — нет доступного
сервера в этой среде). Очередь — точечная, на конкретный факт (одна строка
`ConsensusCheckRow` с `risk=HIGH`, `verified=False`), не на всю страницу целиком.

### 9.4 `agents/preflight.py`

Три реальные проверки перед стартом (не статическое чтение конфига):

- `check_claude_cli()` — реальный короткий пинг через `headless_claude` на
  модели haiku (не чтение `hasTrustDialogAccepted` из `~/.claude.json` — этот
  способ оказался ненадёжным).
- `check_openrouter(required)` — проверка наличия `OPENROUTER_API_KEY` в
  окружении (без реального вызова, чтобы не тратить квоту).
- `check_xmlriver(required)` — реальный короткий SERP-запрос через
  `integrations/serp_client.fetch_google_serp` (не просто проверка ключей —
  сервис замечен транзиентно падающим на первой попытке).

`preflight_or_exit()` вызывается из `run_pipeline.py:main()` до первого
реального вызова, если не передан `--stub-clients`.

---

## 10. Правила и схемы

### 10.1 `rules/*.md` (9 файлов)

`block_a_rules.md` … `block_e_rules.md` — по одному на блок пайплайна.
Дополнительно: `catalog_entity_extractor_rules.md`,
`competitor_coverage_rules.md`, `fact_extractor_rules.md`,
`semantic_gap_rules.md` — для вспомогательных агентов (fact_library extractor,
competitor_coverage_agent, catalog entity extractor, semantic gap agent).

Важный нюанс (расходится с формулировкой ТЗ про "load_rules_slice()"): единой
общей функции нарезки правил в кодовой базе нет. Каждый `*_agent.py` (13 мест)
читает **весь свой** файл `rules/block_X_rules.md` целиком
(`_RULES_PATH.read_text()`). "Срез" — это то, что мастер-промпт вручную
разложили на отдельные файлы по блокам ещё при первичной разработке, а не
рантайм-нарезка одной функцией.

### 10.2 `schemas/*.py`

- **`common.py`** — общие типы: `PipelineBlock`, `PageType`, `ArtifactMeta`,
  `GateStatus`, `VerifiedSource`, `ConsensusRiskLevel`, `FanOutAxisType`,
  `AxisClass1_4h`, `PassageFormula`, `PassageFormat`, `BoldAnchorStatus`,
  `OverlayFlags`, `FlexibleSection`, `SourceUrl`, `DateRef`.
- **`block_a.schema.py` → `BlockAArtifact`**: `meta`, `niche_config`,
  `pivot_decision`, `a1_gsc_axes` … `a17_intent_coverage` (все —
  `FlexibleSection`).
- **`block_b.schema.py` → `BlockBArtifact`**: `meta`, `active_overlays`,
  `skeleton: list[SkeletonRow]`, `validation: SkeletonMatrixValidation`,
  `faq_outline`, `baseline_sections`, `product_ymyl_5_1f`,
  `decision_support_5_1h`.
- **`block_c.schema.py` → `BlockCArtifact`**: `meta`, `active_overlays`,
  `title`, `meta_description`, `h1`, `lead`, `passages`, `faq`, `tables`,
  `antifake_markers`, `baseline_sections`, `toc`, `strategic_places`,
  `technical_markers`, `page_level_antipattern`, `editor_review`.
- **`block_d.schema.py` → `BlockDArtifact`**: `meta`,
  `triplets: list[TripletRow]`, `page_roles`, `path_chains`,
  `anchor_triplets`.
- **`block_e.schema.py` → `BlockEArtifact`**: `meta`, `active_overlays`,
  `four_in_one_yandex_check`, `consensus_check`, `freshness`,
  `gap_checklist`, `vertex_audit`, `canonical_predicate_report`,
  `score_audit`, `structural_baseline_checklist`, `attribute_coverage`,
  `final_checklist`, `human_gate`, `publication_status`.

### 10.3 Тесты (`tests/`)

543 теста без сети/ключей (все клиенты — `Stub*Client`). Ключевые файлы:

- **`test_orchestrator.py`** — гейты + retry_policy + state machine на
  заглушках (`orchestrator/stub_agents.py`), проверяет саму проводку, не
  качество контента.
- **`test_end_to_end.py`** — сквозной прогон A→B→C→D→E→publish на реальной
  странице (BetBoom). Докстринг прямо фиксирует: Block E **намеренно** не
  проходит гейт на этом прогоне — `vertex_audit` честно ловит, что короткий
  тестовый текст покрывает лишь малую долю реальных GSC-вершин, это правильное
  поведение гейта (5.1i/5.1g), а не регрессия.
- **`test_production_agents.py`** — тестирует сам адаптер
  `orchestrator/production_agents.py`: сборку `real_client_set()`/
  `stub_client_set()`, передачу предков через `ancestor_cache`, и что
  `FileArtifactStore`-чекпойнт реально пропускает пересчёт блока, если артефакт
  уже на диске.

---

## 11. Известные компромиссы (сводка, детали — в CLAUDE.md)

- Публикация в CMS не подключена вживую — реальная "публикация" сегодня это
  экспорт `BlockC.docx` для ревьюера + `InMemoryCmsPublishClient`-стаб.
- GSC — не live API, а ручной `.xlsx`-экспорт из интерфейса.
- Postgres-бэкенды (`ArtifactStore`, `TransitionJournal`,
  `HumanReviewQueue`) существуют как классы, но не прогнаны против реального
  сервера — реальная персистентность сегодня — файловые варианты (диск,
  JSON/JSONL).
- Snippet Sentence Score (гейт C→D) и часть mention channels (гейт D→E)
  сознательно ослаблены до warning — см. §2.2/§6.3 про причины.
