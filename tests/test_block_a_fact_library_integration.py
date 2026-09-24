"""
Тесты автослияния fact_library -> A.5 PFS прямо внутри build_block_a_artifact
(agents/block_a/pipeline.py) — фича из сессии 2026-09-14: "нужно, чтобы работало
ВСЕГДА при генерации текста в нише беттинг", не только когда run-скрипт проекта
сам вручную дёргает generator_feed.

Минимальные синтетические входы (без реальных GSC/SERP/конкурентных файлов
проекта, в отличие от test_block_a_pipeline.py) — здесь проверяется только сама
проводка (vertical_dir exists -> merge), не остальные секции Block A.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import pipeline as P  # noqa: E402
import classifier_agent as CA  # noqa: E402

from schemas import block_a as A  # noqa: E402
from fact_library import store as fl_store_mod  # noqa: E402


def _niche_config(*, vertical: str, main_entity: str = "Fonbet", page_type: A.PageType = A.PageType.NICHE) -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity=main_entity, entity_type="бренд", trigger="поиск", context="контекст",
        ),
        niche=A.NicheMeta(vertical=vertical, is_ymyl=True, page_type=page_type),
        target=A.TargetConfig(target_query="тест", url_slug="/test/"),
        inputs_available=A.InputsAvailable(
            gsc_export=False, serp_highlights=False, competitors_list=False, wordstat_export=False,
        ),
    )


def _build(niche_config) -> "A.BlockAArtifact":
    artifact, _ = P.build_block_a_artifact(
        page_slug="/test/",
        niche_config=niche_config,
        gsc_export_path=None,
        serp_export_path=None,
        competitor_page_paths=[],
        classifier=CA.StubClassifierClient(),
    )
    return artifact


def test_noop_when_vertical_has_no_library_on_disk():
    """Ниша без library/<vertical>/ на диске — a5_pfs остаётся как был (available=False),
    ничего не падает. Реальная гарантия для всех текущих тестов (vertical='беттинг' —
    кириллица, не совпадает с реальным library/betting/)."""
    artifact = _build(_niche_config(vertical="несуществующая_ниша_xyz"))
    assert artifact.a5_pfs.available is False


def test_single_entity_page_pulls_brand_and_generic_facts(monkeypatch, tmp_path):
    (tmp_path / "fonbet").mkdir(parents=True)
    (tmp_path / "_generic").mkdir(parents=True)
    (tmp_path / "fonbet" / "facts.jsonl").touch()  # list_entities требует реальный facts.jsonl
    (tmp_path / "_generic" / "facts.jsonl").touch()
    monkeypatch.setattr(fl_store_mod, "vertical_dir", lambda v: tmp_path)

    def _load_facts(vertical, entity):
        # store.load_facts резолвит путь через entity_slug() — реальный код не
        # чувствителен к регистру/исходной форме имени сущности, только к слагу
        # (list_entities отдаёт имя каталога, т.е. уже слаг, не исходный "Fonbet").
        if entity is not None and entity.lower() == "fonbet":
            return [_fact("fonbet/LIMITS/min_bet", "Fonbet", "Мин. ставка", "10", "₽")]
        if entity is None:
            return [_fact("_generic/OTHER/age_limit", None, "Возраст участника", "18", "лет")]
        return []

    monkeypatch.setattr(fl_store_mod, "load_facts", _load_facts)

    artifact = _build(_niche_config(vertical="betting_test", main_entity="Fonbet"))
    assert artifact.a5_pfs.available is True
    params = {r["parameter"] for r in artifact.a5_pfs.data["rows"]}
    assert params == {"Мин. ставка", "Возраст участника"}
    assert artifact.a5_pfs.source == "fact_library/betting_test"


def test_hub_page_pulls_all_entities_with_brand_prefix(monkeypatch, tmp_path):
    for d in ("fonbet", "winline", "_generic"):
        (tmp_path / d).mkdir(parents=True)
    monkeypatch.setattr(fl_store_mod, "vertical_dir", lambda v: tmp_path)
    monkeypatch.setattr(fl_store_mod, "list_entities", lambda v: ["Fonbet", "Winline"])

    def _load_facts(vertical, entity):
        if entity == "Fonbet":
            return [_fact("fonbet/LIMITS/min_bet", "Fonbet", "Мин. ставка", "10", "₽")]
        if entity == "Winline":
            return [_fact("winline/LIMITS/min_bet", "Winline", "Мин. ставка", "50", "₽")]
        return []

    monkeypatch.setattr(fl_store_mod, "load_facts", _load_facts)

    artifact = _build(_niche_config(vertical="betting_test", page_type=A.PageType.HUB))
    assert artifact.a5_pfs.available is True
    params = {r["parameter"] for r in artifact.a5_pfs.data["rows"]}
    assert "Fonbet — Мин. ставка" in params
    assert "Winline — Мин. ставка" in params
    assert "multi:2" in artifact.a5_pfs.source


def _fact(fid, entity, predicate_label, value, unit):
    from schemas import fact_library as FL
    from schemas.common import VerifiedSource

    return FL.Fact(
        id=fid, vertical="betting_test", entity=entity, category="OTHER", predicate=fid.split("/")[-1],
        predicate_label=predicate_label, value=value, unit=unit, statement_ru=f"{predicate_label}: {value} {unit}",
        verification=VerifiedSource.SERP_1_2, consensus_count=1,
        source_docs=[FL.SourceDoc(doc_hash="x", source_file="x.pdf", quote="x")],
    )
