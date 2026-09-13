# Фактовая библиотека по нише

Извлекает из конкурентных страниц (`.html` / `.mhtml` / `.docx` / `.txt`) все
атомарные проверяемые факты о сущности, верифицирует их консенсусом источников и
накапливает по ключу `(vertical, entity)` — между проектами-страницами, не внутри
одного.

## Где что лежит

```
library/<vertical>/
    taxonomy.yaml            # РУЧНАЯ таксономия: categories -> predicates. Ведёшь ты.
    taxonomy_unmapped.yaml   # автособранные новые предикаты с прогонов, на разбор
    index.db                 # ПРОИЗВОДНЫЙ SQLite-индекс (пересобирается, можно удалить)
    _generic/                # факты уровня ниши (entity не задан)
    <entity_slug>/           # напр. betcity/
        facts.jsonl          # ← КАНОН. 1 факт = 1 строка JSON. Правится руками, коммитится.
        corrections.yaml     # ← ручные правки поверх автоизвлечения (patch по Fact.id)
        dropped.jsonl        # защитный случай (0 источников) — на практике почти всегда пусто
        sources.jsonl        # реестр разобранных документов (hash, домен, дата)
        facts.xlsx           # генерируемый вид для чтения / round-trip правок
```

## Конвейер (`fact_library/build.py`)

| Шаг | Код/LLM | Что делает |
|---|---|---|
| ingest | код | страница → чистый текст статьи (срез nav/footer), `doc_hash` |
| extract | **LLM**, 1 вызов на документ | текст → список `RawFact` с дословной цитатой и категорией |
| normalize | код | единицы (`Мб`→`МБ`), числа (`10 000`→`10000`), предикат → таксономия |
| verify | код | консенсус доменов + официальный домен → уровень доверия, конфликты |
| merge | код | идемпотентно в `facts.jsonl` + применение `corrections.yaml` |

## Один факт

```json
{
  "id": "betcity/APP_TECH/android_apk_size",
  "vertical": "betting", "entity": "BetCity",
  "category": "APP_TECH", "predicate": "android_apk_size",
  "predicate_label": "Размер установочного файла для Android (МБ)",
  "value": "44.7", "unit": "МБ", "value_text": null,
  "statement_ru": "Размер APK приложения BetCity для Android — около 44,7 МБ",
  "verification": "SERP-3+", "consensus_count": 3,
  "status": "ACTIVE", "locked": false,
  "source_docs": [
    {"doc_hash": "56a59d2b…", "domain": null, "source_file": "…RuStore.html",
     "quote": "Размер 44.7 MB", "extracted_at": "2026-09-09", "is_official": false}
  ],
  "conflicts": [],
  "first_seen": "2026-09-09", "last_seen": "2026-09-09", "note": null
}
```

`verification` — тот же словарь, что колонка 27 Блока D (`schemas.common.VerifiedSource`):
`OSL` (официальный домен) · `SERP-3+` (≥3 независимых источника) · `SERP-1-2` ·
`OWN` · `UNVERIFIED`.

**Порог хранения — все три уровня** (`OSL`/`SERP-3+`/`SERP-1-2`) идут и в
`facts.jsonl`, и в генератор (`for_generator`/`generator_feed`). Ничего не
отбрасывается по слабости консенсуса на входе: настоящая проверка того, что
реально попало в текст, происходит ПОСЛЕ генерации — `agents/block_d/
hallucination_audit.py` (по каждому триплету) и `agents/block_e/
consensus_check_agent.py` (риск фактов вне консенсуса, отдельный LLM-вызов).
Два живых прогона (BetCity, Лига Ставок) показали, что фильтр на входе резал
60–95% реально извлечённых фактов с настоящими цитатами ещё до того, как текст
вообще писался — генератор оставлял `[TODO]` там, где факт физически лежал в
`dropped.jsonl`. Единственное, что реально исключает факт из генератора —
`status != ACTIVE` (в первую очередь `CONFLICTED`: правда неочевидна).

`status`: `ACTIVE` (идёт в генератор) · `CONFLICTED` (источники расходятся,
альтернатива не слабее основной — в генератор НЕ идёт, разреши в
`corrections.yaml`) · `STALE` · `SUPERSEDED` · `DELETED`.

## Как править вручную — три способа

### 1. Прямо в `facts.jsonl`
Открываешь строку факта, меняешь `value` / `statement_ru` / что нужно, ставишь
`"locked": true`. Дальше повторные `build.py` эту строку **не перезаписывают** —
только дописывают новые `source_docs`.

### 2. `corrections.yaml` (не трогая `facts.jsonl`)
```yaml
# Ключ = Fact.id. Применяется в самом конце, поверх всего.
betcity/APP_TECH/android_apk_size:
  value: "45"
  unit: "МБ"
  statement_ru: "Размер APK BetCity для Android — 45 МБ (betcity.ru, сентябрь 2026)"
  verification: OSL
  locked: true
  note: "конкуренты писали 44.7, на офсайте 45"

betcity/FEATURES/poker:            # удалить ошибочно извлечённый факт
  status: DELETED

betcity/LIMITS/min_bet:            # добавить факт, которого не было у конкурентов
  value: "10"
  statement_ru: "Минимальная ставка в приложении BetCity — 10 ₽"
  verification: OWN
```
Разрешённые поля: `value unit value_text statement_ru predicate_label category
predicate verification status locked consensus_count note`. Неизвестные поля
игнорируются с предупреждением. Если `id` не найден, но заданы `value` и
`statement_ru` — создаётся ручной факт (`locked: true`).

### 3. `facts.xlsx` round-trip
```python
from fact_library import xlsx_io
xlsx_io.import_xlsx_to_corrections("betting", "BetCity")   # xlsx → corrections.yaml
```
Экспортируешь (делает `build.py`), правишь ячейки в Excel, ставишь `locked=TRUE`
в зафиксированных строках, сохраняешь, запускаешь импорт — отличия от `facts.jsonl`
дописываются в `corrections.yaml` (существующие правки не затираются).

## Таксономия

`library/<vertical>/taxonomy.yaml` ведёшь руками. Экстрактор кладёт факт в
существующую категорию/предикат, где может; неизвестный предикат помечает и
складывает в `taxonomy_unmapped.yaml` — оттуда переносишь в `taxonomy.yaml` либо
удаляешь как мусор. `predicate_key` входит в `Fact.id`, менять его = потерять
историю факта.

## Запуск

```bash
python3 scripts/build_fact_library_betcity.py
```
Идемпотентно: повторный запуск не плодит дубли, не трогает `locked`, заново
применяет `corrections.yaml`.
