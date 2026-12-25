"""
pfs_builder.py — код-построение A.5 Product Fact Sheet (правило 1.4b-EXT, Слой 3
Official Source Layer). Полностью алгоритмический — фильтр по домену + regex-
экстракция кода + группировка/консенсус, не LLM (ТЗ 2.5).

Правило по буквальному тексту строит OSL из "трёх слоёв" SERP-выгрузки (полный
сниппет, не только text_bolds). У нашего bbbold.xlsx полного сниппета нет — есть
только text_bolds (тот же пробел, что и у a2_catalog/a3_citation_groups, см.
докстринг agents/block_a/pipeline.py). Здесь Official Source Layer строится из
text_bolds official-домена — уже, чем "полный сниппет", но не пустая имитация:
bold-фрагменты официального домена всё ещё first-party источник (сам эмпирический
пример правила 9.10 берёт bold-подсветки за источник).

Обнаруженный при доработке кейс, который и оправдывает существование этого
модуля: без official-домена generator текста опирался на промокоды сторонних
агрегаторов, которые смешивали факты РАЗНЫХ букмекеров (LUXURY — промокод
бренда Pari, не BetBoom, попал в текст как "промокод BetBoom" — реальная находка
на проекте /bk/betboom/promokod/). PFS с приоритетом official-домена — это и
есть механизм, которым правило 3.11/2.6b должны были поймать такую подмену, но
не могли, пока a5_pfs оставался пустым.

Два источника значений PFS, по буквальной норме правила 3.11 Verified_Source:
  OSL       — value встречается в text_bold строк с official-доменом (confidence 1.0).
  SERP-3+   — value не найден на official-домене, но встречается в body_text >=3
              независимых конкурентов (confidence 0.9, тот же порог, что
              hallucination_audit.compute_verified_source).
Значения с confidence < SERP-3+ (0/1/2 конкурента) в PFS не попадают — это ровно
тот случай, где сторонний источник недостаточно консенсусный, чтобы стать
"ground truth", а не просто одним мнением.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_a as A

# Промокод: непрерывный блок заглавных латинских букв/цифр, 5+ символов, целым
# словом — отсекает "BetBoom"/"БетБум" (смешанный регистр) и короткие аббревиатуры.
_PROMO_CODE_RE = re.compile(r"\b([A-Z][A-Z0-9]{4,})\b")

_MIN_CONSENSUS_FOR_FALLBACK = 3  # SERP-3+ порог, тот же что hallucination_audit.py


@dataclass(frozen=True)
class PfsCandidate:
    parameter: str
    value: str
    source_url: str
    confidence: float
    duplicates_in_serp: int


def extract_promo_codes(text: str, *, exclude_words: set[str] | None = None) -> list[str]:
    """
    Все кандидаты в промокоды (заглавный латинский код) из текстового фрагмента.
    exclude_words — слова, которые regex формально ловит (заглавные 5+ латинских
    символов), но которые НЕ промокод: чаще всего название бренда самого текста
    ("BETBOOM" в подсветках официального домена — упоминание бренда, не код).
    """
    exclude_upper = {w.upper() for w in (exclude_words or set())}
    return [c for c in _PROMO_CODE_RE.findall(text or "") if c.upper() not in exclude_upper]


def build_official_promo_code_rows(
    *, serp_rows: list, official_domain: str, brand_words: set[str] | None = None,
    other_brand_words: set[str] | None = None, source_url: str | None = None,
) -> list["A.PfsRow"]:
    """
    OSL-кандидаты промокодов: коды, встреченные в text_bold строк SERP-выгрузки
    с доменом, совпадающим с official_domain (или его поддоменом). duplicates_in_serp
    — сколько раз код встретился на official-домене (не общий SERP-объём).

    other_brand_words — см. докстринг build_serp_consensus_promo_code_rows ниже;
    здесь риск ниже (текст уже отфильтрован по official_domain), но эффект от
    добавления симметричный и без цены, поэтому применяется тем же способом.
    """
    if not official_domain:
        return []
    official_domain_l = official_domain.lower().lstrip(".")
    exclude_words = (brand_words or set()) | (other_brand_words or set())
    code_counts: Counter[str] = Counter()
    for row in serp_rows:
        domain = (getattr(row, "domain", "") or "").lower()
        base_domain = (getattr(row, "base_domain", "") or "").lower()
        if not (domain == official_domain_l or domain.endswith("." + official_domain_l)
                or base_domain == official_domain_l or base_domain.endswith("." + official_domain_l)):
            continue
        text_bold = getattr(row, "text_bold", None) or ""
        for code in extract_promo_codes(text_bold, exclude_words=exclude_words):
            code_counts[code] += 1

    return [
        A.PfsRow(
            parameter="Промокод (официальный источник)", value=code,
            source_url=source_url or f"https://{official_domain}",
            confidence=1.0, duplicates_in_serp=count,
        )
        for code, count in code_counts.most_common()
    ]


def build_serp_consensus_promo_code_rows(
    *, competitor_body_texts_by_domain: dict[str, str], exclude_codes: set[str] | None = None,
    brand_words: set[str] | None = None, other_brand_words: set[str] | None = None,
) -> list["A.PfsRow"]:
    """
    Fallback-слой, когда official-домена нет в SERP-выгрузке вообще (не путать с
    "код не найден на official-домене" — это разные ситуации): промокод,
    встреченный в >=3 независимых body_text конкурентов, тот же порог SERP-3+,
    что hallucination_audit.compute_verified_source. exclude_codes — коды, уже
    закрытые OSL-слоем (не дублировать с меньшей confidence).

    other_brand_words (2026-09-28, реальный прогон legalbet_promokod_baltbet):
    этот слой не проверяет, что найденный код относится к ЦЕЛЕВОМУ бренду —
    просто самый частый ALL-CAPS токен по конкурентам. Реальный найденный
    случай: 5 конкурентов упомянули "BETBOOM" (не Балтбет, другой букмекер) в
    своих текстах — код прошёл порог консенсуса и подставился в PFS Балтбет как
    "его" промокод. Тот же класс бага, что докстринг модуля уже описывает для
    инцидента на проекте BetBoom (там подставился код Pari) — оба раза это
    ЧУЖОЕ ИМЯ БРЕНДА, форматом похожее на промокод. other_brand_words —
    отображаемые имена ВСЕХ остальных брендов ниши (library/<vertical>/
    brand_names.yaml, без бренда текущей страницы) — не гарантия (у бренда
    может быть и реальный код, похожий на чьё-то имя, редкий случай), но
    убирает самый частый и самый опасный источник подмены почти бесплатно.
    """
    exclude_codes = exclude_codes or set()
    exclude_words = brand_words
    other_brand_words = other_brand_words or set()
    code_domains: dict[str, set[str]] = {}
    for domain, body_text in competitor_body_texts_by_domain.items():
        for code in set(extract_promo_codes(body_text, exclude_words=exclude_words)):
            code_domains.setdefault(code, set()).add(domain)

    other_brand_words_upper = {w.upper() for w in other_brand_words}
    rows: list["A.PfsRow"] = []
    for code, domains in code_domains.items():
        if code in exclude_codes or len(domains) < _MIN_CONSENSUS_FOR_FALLBACK:
            continue
        if code.upper() in other_brand_words_upper:
            continue
        rows.append(
            A.PfsRow(
                parameter="Промокод (консенсус конкурентов, official-домен недоступен)",
                value=code, source_url=f"consensus:{','.join(sorted(domains))}",
                confidence=0.9, duplicates_in_serp=len(domains),
                source_consensus_count=len(domains),
            )
        )
    return rows


def build_pfs_rows(
    *, serp_rows: list, official_domain: str | None,
    competitor_body_texts_by_domain: dict[str, str] | None = None,
    brand_words: set[str] | None = None, other_brand_words: set[str] | None = None,
) -> list["A.PfsRow"]:
    """
    Собирает A.5 PFS: OSL-слой (official_domain в SERP) как основной источник,
    SERP-consensus как fallback ТОЛЬКО для кодов, не покрытых OSL (не для всех
    подряд — иначе низкоconfidence-фон конкурентов забивал бы уже верифицированный
    официальный код). brand_words — слова главной сущности/бренда (main_entity),
    исключаемые из кандидатов в промокоды (см. докстринг extract_promo_codes).
    other_brand_words — имена ВСЕХ ОСТАЛЬНЫХ брендов ниши, см. докстринг
    build_serp_consensus_promo_code_rows про реальный найденный случай подмены.
    """
    osl_rows = build_official_promo_code_rows(
        serp_rows=serp_rows, official_domain=official_domain or "",
        brand_words=brand_words, other_brand_words=other_brand_words,
    )
    osl_codes = {r.value for r in osl_rows}
    fallback_rows = build_serp_consensus_promo_code_rows(
        competitor_body_texts_by_domain=competitor_body_texts_by_domain or {},
        exclude_codes=osl_codes, brand_words=brand_words, other_brand_words=other_brand_words,
    )
    return osl_rows + fallback_rows
