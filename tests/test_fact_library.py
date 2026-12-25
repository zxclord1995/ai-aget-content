"""
Юнит-тесты кода фактовой библиотеки (LLM-экстрактор не вызывается — Stub).
Покрыто: normalize (единицы/числа/предикаты), verify (порог консенсуса, конфликт,
official), merge (идемпотентность, locked, corrections: override / DELETED /
ручной факт).
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import merge, normalize as N, verify as V
from schemas import fact_library as FL
from schemas.common import VerifiedSource

_TAX = {
    "categories": {
        "APP_TECH": {"description": "", "predicates": {"android_apk_size": "Размер APK"}},
        "FEATURES": {"description": "", "predicates": {"cashout": "Кэшаут"}},
        "OTHER": {"description": "", "predicates": {}},
    }
}


# --------------------------------------------------------------------- normalize


def test_canon_number_and_unit():
    assert N.canon_number("10 000") == "10000"
    assert N.canon_number("7,0") == "7.0"
    assert N.canon_number("3.8") == "3.8"
    assert N.canon_number("около") == "около"
    assert N.canon_unit("Мб") == "МБ"
    assert N.canon_unit("рублей") == "₽"
    assert N.canon_unit(None) is None


def test_resolve_predicate_known_vs_new():
    assert N.resolve_predicate(category="APP_TECH", raw_key="android_apk_size", taxonomy=_TAX) == (
        "APP_TECH", "android_apk_size", False,
    )
    cat, slug, is_new = N.resolve_predicate(category="APP_TECH", raw_key="APK Weight", taxonomy=_TAX)
    assert is_new and slug == "apk_weight" and cat == "APP_TECH"


def test_resolve_predicate_cross_category_canonical():
    # LLM положил cashout в APP_TECH, но канон — FEATURES/cashout
    cat, slug, is_new = N.resolve_predicate(category="APP_TECH", raw_key="cashout", taxonomy=_TAX)
    assert (cat, slug, is_new) == ("FEATURES", "cashout", False)


def test_fact_id_and_entity_slug():
    assert N.fact_id(entity="BetCity", category="APP_TECH", predicate="android_apk_size") == "betcity/APP_TECH/android_apk_size"
    assert N.fact_id(entity=None, category="LIMITS", predicate="min_bet") == "_generic/LIMITS/min_bet"


def _raw(**kw):
    base = dict(
        category="APP_TECH", predicate_key="android_apk_size", predicate_label="Размер APK",
        is_new_predicate=False, value="38", unit="МБ", value_text=None,
        statement_ru="Размер APK BetCity для Android — 38 МБ", quote="весит 38 МБ", about_entity=True,
    )
    base.update(kw)
    return FL.RawFact(**base)


def _src(domain, *, official=False, doc_hash=None):
    return FL.SourceDoc(
        doc_hash=doc_hash or f"h_{domain}", domain=domain, source_file=f"{domain}.html",
        quote="весит 38 МБ", is_official=official,
    )


def _extracted(raw, src):
    return N.normalize_fact(raw=raw, vertical="betting", entity="BetCity", taxonomy=_TAX, source_doc=src)


def test_canon_bool_known_phrasings_and_unknown():
    assert N.canon_bool("поддерживается") == "да"
    assert N.canon_bool(" Есть ") == "да"
    assert N.canon_bool("не поддерживается") == "нет"
    assert N.canon_bool("Отсутствует") == "нет"
    assert N.canon_bool("доступен без ограничений") is None  # не в словаре — не бинарный


def test_normalize_fact_canonicalizes_bool_value():
    fact = _extracted(
        _raw(predicate_key="cashout", value="поддерживается", unit=None, statement_ru="У BetCity есть кэшаут"),
        _src("a.ru"),
    )
    assert fact.value == "да"
    assert fact.value_text is None  # value_text не трогаем — его и не было


def test_normalize_fact_shortens_long_value_and_warns():
    long_value = "Приложение доступно для скачивания непосредственно с сайта"
    warnings: list[str] = []
    fact = N.normalize_fact(
        raw=_raw(predicate_key="ios_source", value=long_value, unit=None, statement_ru="..."),
        vertical="betting", entity="BetCity", taxonomy=_TAX, source_doc=_src("a.ru"),
        warnings=warnings,
    )
    assert fact.value == "Приложение доступно для скачивания непосредственно…"
    assert fact.value_text == long_value  # полная фраза сохранена
    assert len(warnings) == 1 and "ios_source" in warnings[0]


def test_normalize_fact_keeps_short_multiword_atomic_values():
    # 4 слова — легитимное атомарное значение (юрлицо/адрес), не обрывок предложения.
    # Порог 3 резал это на реальном прогоне (legalbet.ru/Winline) — калибровка до 5.
    fact = _extracted(_raw(predicate_key="legal_entity", value='ООО «Управляющая компания НКС»', unit=None), _src("a.ru"))
    assert fact.value == 'ООО «Управляющая компания НКС»'


def test_normalize_fact_without_warnings_param_still_works():
    # старые вызовы (без warnings=) не должны падать — обрезка всё равно применяется
    fact = _extracted(_raw(value="Приложение доступно для скачивания непосредственно с сайта", unit=None), _src("a.ru"))
    assert fact.value == "Приложение доступно для скачивания непосредственно…"


# ------------------------------------------------------------------------ verify


def test_verify_below_threshold_kept_as_serp1_2():
    # Раньше <3 доменов = drop. Теперь верификация "правда ли это" происходит ПОСЛЕ
    # генерации (Block D/E) — здесь ничего не отбрасывается, только честный уровень.
    ex = [_extracted(_raw(), _src("a.ru")), _extracted(_raw(), _src("b.ru"))]  # 2 домена < 3
    facts, dropped, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert dropped == [] and len(facts) == 1
    assert facts[0].verification == VerifiedSource.SERP_1_2
    assert facts[0].consensus_count == 2 and facts[0].status == FL.FactStatus.ACTIVE


def test_verify_single_source_kept_as_serp1_2():
    ex = [_extracted(_raw(), _src("a.ru"))]  # 1 домен
    facts, dropped, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert dropped == [] and len(facts) == 1
    assert facts[0].verification == VerifiedSource.SERP_1_2


def test_verify_serp3plus_active():
    ex = [_extracted(_raw(), _src(d)) for d in ("a.ru", "b.ru", "c.ru")]
    facts, dropped, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert dropped == [] and len(facts) == 1
    f = facts[0]
    assert f.verification == VerifiedSource.SERP_3_PLUS
    assert f.consensus_count == 3 and f.status == FL.FactStatus.ACTIVE
    assert f.id == "betcity/APP_TECH/android_apk_size"


def test_verify_official_single_source_is_osl():
    ex = [_extracted(_raw(), _src("betcity.ru", official=True))]
    facts, dropped, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert len(facts) == 1 and facts[0].verification == VerifiedSource.OSL


def test_verify_conflict_when_two_values_pass():
    ex = [_extracted(_raw(value="38"), _src(d)) for d in ("a.ru", "b.ru", "c.ru")]
    ex += [_extracted(_raw(value="40", statement_ru="Размер APK BetCity — 40 МБ"), _src(d)) for d in ("d.ru", "e.ru", "f.ru")]
    facts, _, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert len(facts) == 1
    f = facts[0]
    assert f.status == FL.FactStatus.CONFLICTED
    assert len(f.conflicts) == 1 and f.conflicts[0].value in ("38", "40")


def test_verify_minor_disagreement_not_conflict():
    ex = [_extracted(_raw(value="38"), _src(d)) for d in ("a.ru", "b.ru", "c.ru")]
    ex += [_extracted(_raw(value="39"), _src("d.ru"))]  # 1 домен — не проходит порог
    facts, _, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert facts[0].status == FL.FactStatus.ACTIVE
    assert facts[0].value == "38" and len(facts[0].conflicts) == 1


def test_verify_tie_at_weak_level_is_conflicted():
    # 1 домен против 1 домена, разные значения — правда неочевидна, это конфликт,
    # а не "первый попавшийся факт побеждает".
    ex = [_extracted(_raw(value="38"), _src("a.ru"))]
    ex += [_extracted(_raw(value="40", statement_ru="Размер APK BetCity — 40 МБ"), _src("b.ru"))]
    facts, _, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert facts[0].status == FL.FactStatus.CONFLICTED


def test_verify_official_outnumbered_is_still_conflicted():
    # official (1 источник) против 5 независимых агрегаторов с ДРУГИМ значением —
    # намеренно не резолвится автоматически в пользу official: расхождение реальное,
    # уходит в CONFLICTED на ручное разрешение (corrections.yaml), не тихо в пользу
    # официального источника большинством аргументов.
    ex = [_extracted(_raw(value="38"), _src("betcity.ru", official=True))]
    ex += [
        _extracted(_raw(value="40", statement_ru="Размер APK BetCity — 40 МБ"), _src(d))
        for d in ("a.ru", "b.ru", "c.ru", "d.ru", "e.ru")
    ]
    facts, _, _ = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert facts[0].status == FL.FactStatus.CONFLICTED
    assert facts[0].verification == VerifiedSource.OSL  # официальный источник остаётся primary по rank()


def test_verify_new_predicate_reported():
    ex = [_extracted(_raw(predicate_key="apk_weight", is_new_predicate=True), _src(d)) for d in ("a.ru", "b.ru", "c.ru")]
    _, _, new_predicates = V.verify_facts(ex, vertical="betting", entity="BetCity", threshold=3)
    assert ("APP_TECH", "apk_weight", "Размер APK") in new_predicates


# ------------------------------------------------------------------------- merge


def _fact(fid="betcity/APP_TECH/android_apk_size", value="38", **kw):
    base = dict(
        id=fid, vertical="betting", entity="BetCity", category="APP_TECH",
        predicate="android_apk_size", predicate_label="Размер APK", value=value, unit="МБ",
        statement_ru=f"Размер APK — {value} МБ", verification=VerifiedSource.SERP_3_PLUS,
        consensus_count=3, source_docs=[_src("a.ru")],
    )
    base.update(kw)
    return FL.Fact(**base)


def test_merge_new_and_idempotent():
    existing: list[FL.Fact] = []
    incoming = [_fact()]
    merged, _ = merge.merge_facts(existing, incoming)
    assert len(merged) == 1
    merged2, _ = merge.merge_facts(merged, incoming)
    assert len(merged2) == 1  # без дублей


def test_merge_updates_unlocked_value():
    cur = [_fact(value="38")]
    new = [_fact(value="40", source_docs=[_src("b.ru"), _src("c.ru"), _src("d.ru")])]
    merged, _ = merge.merge_facts(cur, new)
    assert merged[0].value == "40"
    assert {(d.domain) for d in merged[0].source_docs} >= {"a.ru", "b.ru", "c.ru", "d.ru"}


def test_merge_respects_locked():
    cur = [_fact(value="40", locked=True, verification=VerifiedSource.OSL)]
    new = [_fact(value="38", source_docs=[_src("b.ru")])]
    merged, warns = merge.merge_facts(cur, new)
    assert merged[0].value == "40" and merged[0].verification == VerifiedSource.OSL
    assert any(d.domain == "b.ru" for d in merged[0].source_docs)  # источник дописан


def test_corrections_override_and_delete_and_manual():
    facts = [_fact(value="38")]
    corrections = {
        "betcity/APP_TECH/android_apk_size": {"value": "40", "verification": "OSL", "locked": True, "note": "с офсайта"},
        "betcity/FEATURES/cashout": {"status": "DELETED"},  # id не существует, только status -> пропуск с warning
        "betcity/LIMITS/min_bet": {"value": "10", "statement_ru": "Минимальная ставка в приложении BetCity — 10 ₽"},
    }
    out, warns = merge.apply_corrections(facts, corrections, vertical="betting")
    by_id = {f.id: f for f in out}
    assert by_id["betcity/APP_TECH/android_apk_size"].value == "40"
    assert by_id["betcity/APP_TECH/android_apk_size"].verification == VerifiedSource.OSL
    assert by_id["betcity/APP_TECH/android_apk_size"].locked is True
    assert "betcity/LIMITS/min_bet" in by_id  # ручной факт создан
    assert by_id["betcity/LIMITS/min_bet"].locked is True
    assert any("cashout" in w for w in warns)


def test_for_generator_includes_serp1_2_excludes_conflicted():
    # SERP_1_2 теперь ИДЁТ в генератор (единственный источник с реальной цитатой —
    # это не менее надёжно, чем "ничего", а реальная проверка того, что написано,
    # происходит после генерации, см. verify.py). Единственный фильтр — CONFLICTED
    # (правда неочевидна) и не-ACTIVE статусы.
    facts = [
        _fact(fid="x/APP_TECH/a", verification=VerifiedSource.SERP_3_PLUS),
        _fact(fid="x/APP_TECH/b", verification=VerifiedSource.SERP_1_2),
        _fact(fid="x/APP_TECH/c", verification=VerifiedSource.OSL, status=FL.FactStatus.CONFLICTED),
        _fact(fid="x/APP_TECH/d", verification=VerifiedSource.SERP_1_2, status=FL.FactStatus.DELETED),
    ]
    ok = merge.for_generator(facts)
    assert [f.id for f in ok] == ["x/APP_TECH/a", "x/APP_TECH/b"]


# --------------------------------------------------------------- generator_feed

from fact_library import generator_feed as GF  # noqa: E402


def test_generator_feed_atomic_not_sentence(monkeypatch):
    lib = [
        _fact(fid="betcity/APP_TECH/android_apk_size", value="44.7",
              predicate_label="Размер APK Android",
              statement_ru="Размер приложения BetCity для Android составляет 44,7 МБ."),
        _fact(fid="betcity/RATING/store_rating", value="3.8", unit="звёзд",
              predicate_label="Оценка в сторе",
              statement_ru="Оценка приложения BetCity в RuStore — 3,8 звезды.",
              verification=VerifiedSource.OSL),
        _fact(fid="betcity/LICENSE/is_legal_rf", value="да", predicate_label="Легальность в РФ",
              statement_ru="...", status=FL.FactStatus.CONFLICTED),  # отфильтруется
    ]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: lib if e else [])

    atoms = GF.atomic_facts("betting", "BetCity")
    assert atoms == ["Оценка в сторе: 3.8 звёзд", "Размер APK Android: 44.7 МБ"]  # OSL первым
    # ключевое: statement_ru НЕ протекает в генератор
    assert not any("составляет" in a or "приложение BetCity" in a.lower() for a in atoms)
    assert all(len(a) < 45 for a in atoms)


def test_generator_feed_pfs_rows_shape(monkeypatch):
    lib = [_fact(fid="betcity/LIMITS/min_bet", value="10", unit="₽", predicate_label="Мин. ставка",
                 verification=VerifiedSource.SERP_3_PLUS, consensus_count=3)]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: lib if e else [])
    rows = GF.pfs_rows("betting", "BetCity")
    assert rows[0]["parameter"] == "Мин. ставка" and rows[0]["value"] == "10 ₽"
    assert rows[0]["confidence"] == 0.9 and rows[0]["source_consensus_count"] == 3


def test_generator_feed_pfs_rows_scope_entity_vs_generic(monkeypatch):
    """
    2026-09-28, реальный прогон legalbet_promokod_baltbet: _generic-факты (общие
    по нише, не про конкретный бренд) шли в PFS неотличимо от entity-фактов —
    scope должен разделять их (см. схема PfsRowScope).
    """
    entity_facts = [_fact(fid="betcity/LIMITS/min_bet", value="10", unit="₽", predicate_label="Мин. ставка")]
    generic_facts = [_fact(fid="_generic/BONUS/wager_norm", value="x5-x15", unit=None,
                            predicate_label="Норма вейджера")]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: entity_facts if e else generic_facts)
    rows = GF.pfs_rows("betting", "BetCity")
    scopes = {r["parameter"]: r["scope"] for r in rows}
    assert scopes["Мин. ставка"] == "entity"
    assert scopes["Норма вейджера"] == "niche_generic"


def test_generator_feed_pfs_rows_pure_generic_call_is_niche_generic(monkeypatch):
    """entity=None (страница без резолвнутого бренда) — единственный источник и
    есть _generic, весь пул должен быть помечен niche_generic, не "entity"."""
    generic_facts = [_fact(fid="_generic/BONUS/wager_norm", value="x5-x15", unit=None,
                            predicate_label="Норма вейджера")]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: [] if e else generic_facts)
    rows = GF.pfs_rows("betting", None)
    assert rows[0]["scope"] == "niche_generic"


def test_generator_feed_merge_into_a5_pfs(monkeypatch):
    from schemas import block_a as A

    lib = [_fact(fid="betcity/LIMITS/min_bet", value="10", unit="₽", predicate_label="Мин. ставка")]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: lib if e else [])

    block_a = A.BlockAArtifact.model_construct(
        a5_pfs=A.FlexibleSection(available=True, source="pfs_builder",
                                 data={"rows": [{"parameter": "Промокод", "value": "RB2500"}]}),
    )
    added = GF.merge_into_a5_pfs(block_a, "betting", "BetCity")
    params = {r["parameter"] for r in block_a.a5_pfs.data["rows"]}
    assert added == 1 and params == {"Промокод", "Мин. ставка"}


def _multi_lib(v, e):
    """Разные факты по (vertical, entity) — для мульти-брендовых тестов hub-страниц."""
    by_entity = {
        None: [_fact(fid="_generic/REGULATION/gambling_age_limit", entity=None, value="18",
                      unit="лет", category="OTHER", predicate="age_limit",
                      predicate_label="Возраст участника")],
        "Fonbet": [_fact(fid="fonbet/LIMITS/min_bet", entity="Fonbet", value="10", unit="₽",
                          predicate_label="Мин. ставка")],
        "Winline": [_fact(fid="winline/LIMITS/min_bet", entity="Winline", value="50", unit="₽",
                           predicate_label="Мин. ставка")],
    }
    return by_entity.get(e, [])


def test_generator_feed_atomic_facts_multi_prefixes_brand_and_includes_generic(monkeypatch):
    monkeypatch.setattr(GF.store, "load_facts", _multi_lib)
    atoms = GF.atomic_facts_multi("betting", ["Fonbet", "Winline"])
    assert "Возраст участника: 18 лет" in atoms  # generic без префикса бренда
    assert "Fonbet — Мин. ставка: 10 ₽" in atoms
    assert "Winline — Мин. ставка: 50 ₽" in atoms


def test_generator_feed_atomic_facts_multi_limit_per_entity_not_shared(monkeypatch):
    many = [
        _fact(fid=f"fonbet/OTHER/f{i}", entity="Fonbet", value=str(i), predicate=f"f{i}",
              predicate_label=f"Факт {i}")
        for i in range(5)
    ]
    monkeypatch.setattr(GF.store, "load_facts", lambda v, e: many if e == "Fonbet" else [])
    atoms = GF.atomic_facts_multi("betting", ["Fonbet"], limit_per_entity=2, include_generic=False)
    assert len(atoms) == 2  # лимит применяется НА бренд, не срезает список раньше


def test_generator_feed_pfs_rows_multi_prefixes_parameter(monkeypatch):
    monkeypatch.setattr(GF.store, "load_facts", _multi_lib)
    rows = GF.pfs_rows_multi("betting", ["Fonbet", "Winline"])
    params = {r["parameter"] for r in rows}
    assert "Fonbet — Мин. ставка" in params and "Winline — Мин. ставка" in params
    assert "Возраст участника" in params  # generic без префикса


# ---------------------------------------------------------------------------
# _display_name / brand_names.yaml — найденный баг 2026-09-25 (прогон
# legalbet_freebet_bez_depozita): _multi-функции подставляли в текст СЫРОЙ
# slug папки ("bet_m", "betcity") вместо имени бренда.
# ---------------------------------------------------------------------------


def _slug_lib(v, e):
    by_entity = {
        None: [],
        "bet_m": [_fact(fid="bet_m/COMPANY/founded_year", entity="bet_m", value="2025", unit="",
                         category="COMPANY", predicate="founded_year", predicate_label="Год основания")],
    }
    return by_entity.get(e, [])


def test_display_name_resolves_slug_to_brand_name():
    assert GF._display_name("betting", "bet_m", {"bet_m": "Бет-М"}) == "Бет-М"


def test_display_name_falls_back_to_title_case_for_unknown_slug():
    """Неизвестный slug — не raise, best-effort Title Case, не сырой slug как есть."""
    assert GF._display_name("betting", "some_new_bk", {}) == "Some New Bk"


def test_atomic_facts_multi_uses_brand_name_not_raw_slug(monkeypatch):
    monkeypatch.setattr(GF.store, "load_facts", _slug_lib)
    monkeypatch.setattr(GF.store, "load_brand_names", lambda v: {"bet_m": "Бет-М"})
    atoms = GF.atomic_facts_multi("betting", ["bet_m"], include_generic=False)
    assert atoms == ["Бет-М — Год основания: 2025"]
    assert not any("bet_m" in a for a in atoms)  # сырой slug нигде не утёк


def test_pfs_rows_multi_uses_brand_name_not_raw_slug(monkeypatch):
    monkeypatch.setattr(GF.store, "load_facts", _slug_lib)
    monkeypatch.setattr(GF.store, "load_brand_names", lambda v: {"bet_m": "Бет-М"})
    rows = GF.pfs_rows_multi("betting", ["bet_m"], include_generic=False)
    assert rows[0]["parameter"] == "Бет-М — Год основания"


# ---------------------------------------------------------------------------
# _atomic_value: разрядка крупных чисел — найденный баг 2026-09-25 (один и тот
# же факт "500000000 ₽" vs "500 000 000 ₽" в разных пассажах одной страницы).
# ---------------------------------------------------------------------------


def test_atomic_value_adds_thousands_separator_to_plain_digit_money():
    f = _fact(value="500000000", unit="₽", value_text=None,
               predicate_label="Размер банковской гарантии БК")
    assert GF._atomic_value(f) == "500 000 000 ₽"


def test_atomic_value_does_not_reformat_short_numbers_like_years():
    f = _fact(value="2025", unit="", value_text=None, predicate_label="Год основания")
    assert GF._atomic_value(f) == "2025"


def test_atomic_value_does_not_touch_value_text_when_present():
    """value_text (готовая формулировка вроде 'не менее чем пять лет') не трогаем —
    разрядка только для чисто цифрового value без своей текстовой формы."""
    f = _fact(value="5", unit="лет", value_text="не менее чем пять лет",
               predicate_label="Срок действия банковской гарантии")
    assert GF._atomic_value(f) == "не менее чем пять лет"


# ---------------------------------------------------------------------------
# _atomic_value: скобочные пометки о неуверенности источника — найденный баг
# 2026-09-27 (legalbet_freebet_bez_depozita): "1997-1998 (расходится)" уходило
# в key_facts как "проверенный факт", писатель честно его цитировал целиком,
# включая пометку, — редактор ловил "внутреннюю редакторскую заметку" в тексте.
# ---------------------------------------------------------------------------


def test_atomic_value_strips_source_uncertainty_notes():
    f = _fact(value="1997-1998 (расходится)", unit="", value_text="1997-1998 (расходится)",
               predicate_label="Год основания")
    assert GF._atomic_value(f) == "1997-1998"


def test_atomic_value_strips_unconfirmed_note_with_comma():
    f = _fact(value="595000", unit="₽", value_text="595 000 ₽ (предположительно, не подтверждено явно)",
               predicate_label="Максимальная выплата")
    assert GF._atomic_value(f) == "595 000 ₽"


def test_atomic_value_keeps_legitimate_parenthetical_clarification():
    """Скобки — не всегда мусор: легитимное уточнение (не маркер неуверенности
    источника) должно остаться, иначе теряем реальный факт."""
    f = _fact(
        value="500000", unit="₽ (кроме ЮMoney: 15 000 ₽)", value_text="500 000 ₽ (кроме ЮMoney: 15 000 ₽)",
        predicate_label="Максимальная выплата",
    )
    assert GF._atomic_value(f) == "500 000 ₽ (кроме ЮMoney: 15 000 ₽)"


def test_generator_feed_atomic_facts_multi_round_robins_brands_not_sequential_blocks():
    """16 брендов x несколько фактов каждый, но ниже по конвейеру (Block C
    _key_facts_from_block_a) всё обрежется до первых 20 строк — если бренды идут
    последовательными блоками, весь остаток квоты после _generic достаётся ОДНОМУ
    первому бренду, остальные 15 не попадут в текст вообще. Round-robin должен
    вместо этого дать каждому бренду шанс попасть хотя бы одной строкой раньше,
    чем второй бренд."""
    many_brands = [f"Brand{i}" for i in range(16)]

    def _load(v, e):
        if e is None:
            return []
        return [
            _fact(fid=f"{e.lower()}/OTHER/f{j}", entity=e, value=str(j), predicate=f"f{j}",
                  predicate_label=f"Факт {j}")
            for j in range(3)
        ]

    import fact_library.generator_feed as GF2
    orig = GF2.store.load_facts
    GF2.store.load_facts = _load
    try:
        atoms = GF2.atomic_facts_multi("betting", many_brands, limit_per_entity=3, include_generic=False)
    finally:
        GF2.store.load_facts = orig

    first_20 = atoms[:20]
    brands_in_first_20 = {a.split(" — ")[0] for a in first_20}
    # round-robin: первый проход (0-й факт каждого бренда) уже покрывает всех 16
    # брендов внутри первых 20 строк — последовательный порядок дал бы только 6-7.
    assert len(brands_in_first_20) >= 16
