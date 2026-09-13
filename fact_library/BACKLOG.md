# fact_library — беклог

Отложенные доработки. Порядок — примерный приоритет.

## 1. Обновление библиотеки: устаревание + журнал изменений

Сейчас повторный прогон обновляет значения молча, `STALE`/`SUPERSEDED` в схеме есть,
но никто их не ставит; дифф между прогонами не виден.

- [ ] `ttl_days` на категорию в `library/<vertical>/taxonomy.yaml` (дефолт 90).
      Ориентир: `LICENSE`/`COMPANY` — 365; `APP_TECH`/`APP_BONUS`/`RATING`/`MARKETS` — 30–45;
      `INSTALL`/`FEATURES`/`LIMITS`/`PAYMENTS`/`SUPPORT` — 90.
- [ ] `mark_stale(facts, today)` в `merge.py`: `not locked` и `today - last_seen > ttl`
      → `status=STALE`; при повторном подтверждении → обратно `ACTIVE`.
      `generator_feed.for_generator` уже отфильтрует `STALE` (он не `ACTIVE`).
- [ ] `library/<vertical>/<entity>/changelog.jsonl` — на прогон дописывать
      `{run_date, fact_id, field, old, new}` при смене value/verification/status
      у `not locked` факта, плюс события `new` / `stale` / `recovered`.
- [ ] `BuildReport`: поля `changed`, `went_stale`, `recovered`.
- [ ] Освежение = пересохранить страницы конкурентов + перезапустить раннер.
      Автофетча в среде нет. Напоминание — через `/schedule` помесячно на волатильные ниши.

## 2. Универсальный раннер вместо скрипта на бренд

- [ ] `scripts/build_fact_library.py --vertical betting --entity BetCity [--threshold N] [--dry-run]`.
- [ ] Раскладка входа по нишам: `input/<vertical>/<entity_slug>/*.mhtml|html|docx`,
      раннер глобит эту папку и пишет в зеркальный `library/<vertical>/<entity_slug>/`.
- [ ] `library/<vertical>/niche.yaml`: `vertical`, `consensus_threshold`,
      `official_domains: {Бренд: домен}`, позже — `ttl` и `authoritative_domains`.
- [ ] Добавление ниши = `taxonomy.yaml` + `niche.yaml` + папка входа, без правки Python.
- Автоопределение бренда со страницы НЕ делаем — бренд задаётся явно.

## 3. Факты уровня ниши (не про бренд) — `_generic`

Механизм есть (`entity=None` → `library/<vertical>/_generic/`, `generator_feed`
подмешивает в каждый бренд через `include_generic=True`). Не хватает:

- [ ] Ниша-категории в `taxonomy.yaml`: `REGULATION`, `TAX`, `MARKET`,
      `RESPONSIBLE_GAMING`, `GLOSSARY` (не про оператора).
- [ ] «Ниша-режим» экстрактора: ветка `entity=None` в `extractor_agent.build_user_content`
      — «общие факты о нише/регулировании/терминах, не про конкретного оператора».
- [ ] `authoritative_domains` в `niche.yaml` (pravo.gov.ru, nalog.gov.ru, publication.pravo.gov.ru,
      сайт ЕЦУПИС/СРО): один такой источник → `OSL`, без требования консенсуса ≥3.
- [ ] Вход: `input/<vertical>/_laws/`, `input/<vertical>/_ref/` (тексты законов,
      реестр ФНС, глоссарии терминов).

## 4. Качество извлечения — вскрылось на прогоне «Лига Ставок» (8 источников + офиц. страница)

- [ ] **`value` часто = обрывок предложения, не 1–3 слова.** Экстрактор кладёт
      описательную фразу в `value_text` вместо атомарного значения
      (`ios_source` = «Приложение доступно для скачивания непосредственно…»).
      `generator_feed.atomic_facts` тогда отдаёт в модель предложение — ровно то,
      чего быть не должно. Ужесточить правило в `rules/fact_extractor_rules.md`
      (`value` — максимум 3 слова; фразы запрещены) + code-guard в `normalize.py`:
      обрезать `value`/`value_text` длиннее N слов, логировать в warnings.
- [ ] **Бинарные предикаты не нормализованы в да/нет.** `is_legal_rf`,
      `google_play_available`, `cashout`, `sbp_support`, `notifications`,
      `offline_bet_slip`… Часть уже «да», часть — предложения. Ввести в таксономии
      `type: bool` на предикат; `normalize.py` приводит к `да`/`нет` по словарю
      (`_YES`/`_NO` уже есть в verify.py — переиспользовать).
- [ ] **Перечислимые предикаты взрываются в гигантский `conflicts[]`.**
      `deposit_methods`, `identification_methods`, `withdrawal_methods` — каждый
      источник формулирует список по-своему, exact-match консенсус-ключ плодит
      value-группы. Ввести `type: enum`: значение = union атомарных пунктов
      (нормализованных), консенсус по вхождению пункта, при наличии OSL — брать
      список из официального источника.
- [ ] **Дублирование единицы.** `«1 807 отзывов отзывов»`, `«…исходов исходов»`,
      `«1000 рублей для карт… ₽»` — `value_text` уже содержит слово-единицу, а
      `_atomic_value`/normalize добавляют `unit` сверху. Не добавлять `unit`, если
      он (или его слово-форма) уже присутствует в `value`/`value_text`.
- [ ] **LLM путает предикат.** `is_legal_rf` получил факт про вывод через ЦУПИС;
      `bonus_wager_requirement` = «важно читать условия». Лёгкая проверка: ключевое
      слово `predicate_label` встречается в `statement_ru`, иначе → `OTHER` +
      warning. Или второй проход-валидатор.
- [x] **Порог ≥3 резал реальные факты даже при 8 источниках + офиц. странице —
      РЕШЕНО.** `verify.py`/`merge.py` переписаны: ничего не отбрасывается по
      слабости консенсуса на хранении, `SERP-1-2` тоже идёт в генератор — реальная
      проверка того, что попало в текст, происходит после генерации (Block D/E,
      которые для этого и существуют). Миграция `fact_library/migrate_dropped.py`
      подняла уже извлечённые дропнутые факты в оба существующих проекта:
      BetCity 3→61 факт, Лига Ставок ~38→78. `CONFLICTED` остался единственным
      реальным фильтром (правда неочевидна — альтернатива не слабее основной).

## 5. Кэш LLM-экстракции по doc_hash

- [ ] Кэшировать `RawFactBatch` по `doc_hash` (тот же файл в разных прогонах не
      вызывает модель заново). Инвалидация — по смене `doc_hash` (текст изменился).
      Критично при массовом прогоне: N брендов × M страниц вызовов.
