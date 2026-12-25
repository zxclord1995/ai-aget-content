"""
generator_feed.py — проекция фактовой библиотеки в то, что едят генераторы текста
Блоков A/C/D. Отдаёт АТОМАРНЫЙ факт (`ярлык: значение единица`), а НЕ готовое
предложение `statement_ru` — чтобы модель писала свою формулировку, а не копировала
факт целиком (иначе дубли и неестественный текст).

Что берётся: merge.for_generator — status=ACTIVE и любой уровень доверия
(OSL/SERP-3+/SERP-1-2 — все три, см. verify.py docstring). В генератор не уходят
только CONFLICTED/STALE/SUPERSEDED/DELETED (status != ACTIVE).

Три формы вывода:
  atomic_facts(...)  -> list[str]   "Размер APK Android: 44.7 МБ"   (для key_facts Блока C)
  pfs_rows(...)      -> list[dict]  {parameter,value,source_url,confidence,...}
                                    (форма PfsRow — для hallucination_audit Блока D)
  as_a5_pfs_section(...) -> dict    FlexibleSection {available,source,data:{rows:[...]}}
                                    (положить в block_a.a5_pfs — тогда C/D/E подхватят
                                     библиотеку без изменений в их коде)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import merge, store
from schemas import fact_library as FL

# 5+ подряд цифр без разделителей — крупная сумма, извлечённая экстрактором из
# словесной формы ("не менее чем 500 миллионов рублей" -> value="500000000",
# найдено на прогоне legalbet_freebet_bez_depozita: этот же факт разными
# писателями пассажей копировался и как "500000000 ₽" (сырое значение), и как
# "500 000 000 ₽" (LLM сама отформатировала при пересказе) — два написания
# одного факта на одной странице, editor поймал как расхождение формата.
# Порог 5, не 4: год (2025), индекс/телефон обычно короче или уже с разделителями
# в исходном value_text — не трогаем их, только чисто цифровую "простыню".
_PLAIN_DIGITS_RE = re.compile(r"^\d{5,}$")


def _format_number(raw: str) -> str:
    """Разряды пробелом, российское написание крупных чисел: 500000000 -> 500 000 000."""
    return f"{int(raw):,}".replace(",", " ")


# 2026-09-27, реальный прогон legalbet_freebet_bez_depozita: часть value_text в
# facts.jsonl несёт редакторскую пометку о качестве самих данных ("1997-1998
# (расходится)", "595 000 ₽ (предположительно, не подтверждено явно)") — это
# заметка ДЛЯ НАС, не факт для читателя, но писатель получает всю строку как
# "проверенный факт" и честно её цитирует, включая пометку. Скобки — не всегда
# мусор (бывают легитимные уточнения вроде "500 000 ₽ (кроме ЮMoney: 15 000 ₽)"),
# поэтому вырезаем только те, что содержат явный маркер неуверенности источника,
# не любые круглые скобки подряд.
_META_UNCERTAINTY_MARKERS = (
    "расходится", "не подтверждено", "предположительно", "возможно отсутствует",
    "не указано в обзоре", "не указана", "требует проверки", "уточняется",
)
_PAREN_RE = re.compile(r"\s*\(([^()]*)\)")


def _strip_meta_uncertainty_notes(text: str) -> str:
    def _maybe_drop(m: "re.Match[str]") -> str:
        inner = m.group(1).lower()
        return "" if any(marker in inner for marker in _META_UNCERTAINTY_MARKERS) else m.group(0)

    return _PAREN_RE.sub(_maybe_drop, text).strip()


def _display_name(vertical: str, slug: str, brand_names: dict[str, str] | None = None) -> str:
    """
    Отображаемое имя бренда для slug (имя папки library/<vertical>/<slug>/) — см.
    докстринг store.load_brand_names про найденный баг (сырой slug "bet_m"/"betcity"
    утекал в текст напрямую). brand_names — передавать явно там, где вызывается в
    цикле по многим сущностям (не перечитывать YAML на каждую), иначе загружается
    здесь. Неизвестный slug (нет в library/<vertical>/brand_names.yaml) — best-effort
    Title Case по словам через "_"/"-", не raise: отсутствие записи в справочнике не
    должно ронять генерацию, только хуже отформатировать один бренд.
    """
    table = brand_names if brand_names is not None else store.load_brand_names(vertical)
    if slug in table:
        return table[slug]
    return " ".join(part.capitalize() for part in slug.replace("-", "_").split("_"))


def _atomic_value(f: "FL.Fact") -> str:
    """1–3 слова: значение + единица. Без предложения."""
    if f.value_text and f.value_text != f.value:
        core = f.value_text
    else:
        value = f.value.strip()
        if _PLAIN_DIGITS_RE.match(value):
            value = _format_number(value)
        core = value + (f" {f.unit}" if f.unit else "")
    return _strip_meta_uncertainty_notes(core.strip())


def _load(vertical: str, entity: str | None) -> list["FL.Fact"]:
    return merge.for_generator(store.load_facts(vertical, entity))


def atomic_facts(vertical: str, entity: str | None, *, limit: int = 25, include_generic: bool = True) -> list[str]:
    """`ярлык: значение` по одному на факт. Порядок: OSL раньше SERP-3+, затем по id."""
    facts = _load(vertical, entity)
    if include_generic and entity is not None:
        facts += _load(vertical, None)
    facts.sort(key=lambda f: (f.verification.value != "OSL", f.id))
    out, seen = [], set()
    for f in facts:
        line = f"{f.predicate_label}: {_atomic_value(f)}"
        if line not in seen:
            seen.add(line)
            out.append(line)
        if len(out) >= limit:
            break
    return out


def pfs_rows(vertical: str, entity: str | None, *, limit: int = 25, include_generic: bool = True) -> list[dict]:
    """
    Форма schemas.block_a.PfsRow — то, с чем сверяется hallucination_audit.matches_pfs.

    scope (2026-09-28, PfsRowScope): факты entity (из library/<vertical>/<entity>/)
    помечаются "entity" — построены из данных именно об этом бренде/продукте.
    Факты _generic (entity=None) помечаются "niche_generic" — общая норма ниши,
    не проверена для конкретной сущности страницы (см. докстринг PfsRowScope про
    реальный найденный случай, когда общий факт с чужой страницы про "окно для
    первого депозита" утёк в текст как будто это подтверждено для Балтбет).
    """
    tagged: list[tuple["FL.Fact", str]] = [(f, "entity") for f in _load(vertical, entity)] if entity is not None else [
        (f, "niche_generic") for f in _load(vertical, None)
    ]
    if include_generic and entity is not None:
        tagged += [(f, "niche_generic") for f in _load(vertical, None)]
    # entity-скоуп впереди niche_generic ДО отсечки по limit — иначе на нишах с
    # длинной _generic-библиотекой (id "_generic/..." лексикографически раньше
    # "<entity>/...") бренд-факты вытеснялись из топ-N общими нормами ниши ещё
    # до того, как writer их увидел (реальный кейс, страница промокода Балтбет
    # 2026-09-29: 25 из 25 строк a5_pfs были niche_generic, ни одной про сам
    # Балтбет, хотя library/betting/baltbet/ уже содержала нужные факты).
    tagged.sort(key=lambda pair: (pair[1] != "entity", pair[0].verification.value != "OSL", pair[0].id))
    rows: list[dict] = []
    for f, scope in tagged[:limit]:
        rows.append(
            {
                "parameter": f.predicate_label,
                "value": _atomic_value(f),
                "source_url": (f.source_docs[0].url or f.source_docs[0].source_file) if f.source_docs else f"library:{f.id}",
                "confidence": 1.0 if f.verification.value == "OSL" else 0.9,
                "duplicates_in_serp": f.consensus_count,
                "source_consensus_count": f.consensus_count,
                "scope": scope,
            }
        )
    return rows


def as_a5_pfs_section(vertical: str, entity: str | None, *, limit: int = 25) -> dict:
    """FlexibleSection-совместимый dict для block_a.a5_pfs (available/source/data)."""
    rows = pfs_rows(vertical, entity, limit=limit)
    return {
        "available": bool(rows),
        "source": f"fact_library/{vertical}/{store._norm.entity_slug(entity)}",
        "data": {"rows": rows},
    }


def _merge_rows_into_section(section, rows: list[dict], *, source_tag: str) -> int:
    """
    Общая механика для merge_into_pfs_section/merge_multi_into_pfs_section: дописать
    rows в section.data['rows'] (дедуп по parameter, существующие строки не трогаются),
    вернуть число реально добавленных. section — любой объект с .available/.source/.data
    (duck typing, НЕ импортируем schemas.block_a здесь — как и остальной модуль).
    """
    data = section.data if isinstance(section.data, dict) else {}
    existing = data.get("rows", []) or []
    have = {str(r.get("parameter", "")).lower() for r in existing if isinstance(r, dict)}
    added = [r for r in rows if r["parameter"].lower() not in have]
    section.available = True
    section.data = {**data, "rows": existing + added}
    if not section.source:
        section.source = source_tag
    return len(added)


def merge_into_pfs_section(section, vertical: str, entity: str | None, *, limit: int = 25) -> int:
    """
    Как merge_into_a5_pfs, но принимает саму FlexibleSection (или любой duck-typed
    объект с .available/.source/.data), а не весь BlockAArtifact — чтобы вызывающий
    код мог смёрджить факты библиотеки ДО сборки финального артефакта, не только
    после (см. agents/block_a/pipeline.py — автослияние прямо внутри build_block_a_artifact).
    entity=None — только _generic (факты уровня ниши, не про бренд).
    """
    rows = pfs_rows(vertical, entity, limit=limit)
    return _merge_rows_into_section(section, rows, source_tag=f"fact_library/{vertical}")


def merge_multi_into_pfs_section(
    section, vertical: str, entities: list[str], *,
    limit_per_entity: int = 15, include_generic: bool = True, limit_generic: int = 10,
) -> int:
    """Как merge_into_pfs_section, но для нескольких сущностей сразу (hub/сравнительные
    страницы, см. pfs_rows_multi) — parameter каждой строки получает префикс бренда."""
    rows = pfs_rows_multi(
        vertical, entities, limit_per_entity=limit_per_entity,
        include_generic=include_generic, limit_generic=limit_generic,
    )
    return _merge_rows_into_section(section, rows, source_tag=f"fact_library/{vertical}(multi:{len(entities)})")


def merge_into_a5_pfs(block_a, vertical: str, entity: str | None, *, limit: int = 25) -> int:
    """
    Дописывает факты библиотеки в block_a.a5_pfs.data['rows'] (дедуп по parameter,
    существующие OSL-строки PFS не трогаются). Возвращает число добавленных строк.
    Вызывать в project run-скрипте ПОСЛЕ Block A, ПЕРЕД Block C/D.
    """
    return merge_into_pfs_section(block_a.a5_pfs, vertical, entity, limit=limit)


def atomic_facts_multi(
    vertical: str, entities: list[str], *, limit_per_entity: int = 15,
    include_generic: bool = True, limit_generic: int = 10,
) -> list[str]:
    """
    Как atomic_facts, но для hub/сравнительных страниц с несколькими брендами сразу
    (напр. «Легальные букмекерские конторы России») — там нет одной target-сущности,
    как у страницы одного продукта. Берёт до limit_per_entity фактов НА КАЖДЫЙ бренд
    (не общий лимит на всех, иначе первые в списке entities забьют квоту) + до
    limit_generic фактов _generic (уровень ниши), с префиксом бренда в ярлыке, чтобы
    факты разных БК не сливались в один безымянный список.

    limit_generic ОБЯЗАТЕЛЬНО конечный (не как раньше — весь _generic без лимита):
    ниже по конвейеру Block C (_key_facts_from_block_a) сам берёт только первые 20
    строк a5_pfs — если _generic окажется здесь длиннее (реально в library/betting/
    их уже 78), он один займёт всю квоту и ни один бренд не попадёт в текст вообще.

    Порядок брендов — ROUND-ROBIN (по одному факту от КАЖДОГО бренда за проход), не
    последовательными блоками "все факты бренда 1, потом все факты бренда 2...": при
    16 брендах и том же обрезании до 20 строк ниже по конвейеру последовательный
    порядок отдал бы весь остаток квоты одному первому бренду, а остальные 15 не
    попали бы в текст вообще. Round-robin гарантирует хоть какое-то представительство
    каждого бренда в итоговом пуле, даже если он потом обрежется.
    """
    generic = _load(vertical, None) if include_generic else []
    generic.sort(key=lambda f: (f.verification.value != "OSL", f.id))

    out: list[str] = []
    seen: set[str] = set()
    for f in generic[:limit_generic]:
        line = f"{f.predicate_label}: {_atomic_value(f)}"
        if line not in seen:
            seen.add(line)
            out.append(line)

    brand_names = store.load_brand_names(vertical)
    per_entity: list[list[str]] = []
    for entity in entities:
        facts = _load(vertical, entity)
        facts.sort(key=lambda f: (f.verification.value != "OSL", f.id))
        name = _display_name(vertical, entity, brand_names)
        per_entity.append([f"{name} — {f.predicate_label}: {_atomic_value(f)}" for f in facts[:limit_per_entity]])
    for i in range(limit_per_entity):
        for lines in per_entity:
            if i < len(lines) and lines[i] not in seen:
                seen.add(lines[i])
                out.append(lines[i])
    return out


def pfs_rows_multi(
    vertical: str, entities: list[str], *, limit_per_entity: int = 15,
    include_generic: bool = True, limit_generic: int = 10,
) -> list[dict]:
    """Как pfs_rows, но для нескольких сущностей сразу (см. atomic_facts_multi) — parameter
    получает префикс бренда, чтобы hallucination_audit мог сверить факт с правильным брендом.
    limit_generic конечный, порядок брендов round-robin — по той же причине, что в
    atomic_facts_multi (docstring там)."""
    generic = pfs_rows(vertical, None, limit=limit_generic) if include_generic else []
    rows: list[dict] = list(generic)
    brand_names = store.load_brand_names(vertical)
    per_entity: list[list[dict]] = []
    for entity in entities:
        name = _display_name(vertical, entity, brand_names)
        per_entity.append([
            {**r, "parameter": f"{name} — {r['parameter']}"}
            for r in pfs_rows(vertical, entity, limit=limit_per_entity, include_generic=False)
        ])
    for i in range(limit_per_entity):
        for entity_rows in per_entity:
            if i < len(entity_rows):
                rows.append(entity_rows[i])
    return rows


def derive_target(niche_config) -> tuple[str, str | None]:
    """(vertical, entity) из NicheConfig. entity — из brand_words/main_entity, грубо."""
    vertical = niche_config.niche.vertical
    ef = niche_config.entity_frame
    entity = getattr(ef, "brand", None) or ef.main_entity
    return vertical, entity
