"""
Тесты orchestrator/production_agents.py — адаптерного слоя, который впервые
подключает РЕАЛЬНЫЕ agents/block_*/pipeline.py к Runner-протоколам
orchestrator/state_machine.py (до этого модуля StateMachine прогонялся только
против orchestrator/stub_agents.py, см. tests/test_orchestrator.py).

Три вещи, которые здесь важно проверить:
  1) real_client_set()/stub_client_set() вообще строятся без ошибок схемы.
  2) Раннеры реально исполняют пайплайн блоков A/B (без сети — stub-клиенты) и
     передают "старших" предков (block_a) в block_c_runner через ancestor_cache,
     хотя BlockCRunner получает по протоколу только block_b — см. докстрин модуля
     про архитектурный зазор между Runner-протоколом (только предыдущий блок) и
     реальными build_block_c/d/e_artifact (нужен ещё и block_a, и т.д.).
  3) FileArtifactStore-чекпойнт реально пропускает дорогой пересчёт блока A, если
     на диске уже лежит артефакт этой ревизии — не просто проверяет наличие файла,
     а не вызывает build_block_a_artifact вовсе (monkeypatch, который бросает,
     если до него дошло).

Запуск: cd "AI agent content" && python3 -m pytest tests/test_production_agents.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_a as A
from schemas.common import PipelineBlock

from orchestrator.artifact_store import FileArtifactStore, InMemoryArtifactStore
from orchestrator.production_agents import ProjectPaths, make_runners, real_client_set, stub_client_set


def make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод BetBoom", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=False, serp_highlights=False, competitors_list=False, wordstat_export=False
        ),
    )


def test_real_client_set_constructs_without_error(monkeypatch):
    # OpenRouterClassifierClient проверяет наличие ключа уже в __init__ (не откладывает
    # до первого вызова) — тесту нужен только сам факт "конструктор не падает по
    # опечатке/неверному импорту", не реальный сетевой вызов, поэтому ключ подставной.
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-construction-only")
    clients = real_client_set()
    assert clients.classifier is not None
    assert clients.consensus_client is not None


def test_stub_client_set_constructs_without_error():
    clients = stub_client_set()
    assert clients.lead_writer is not None
    assert clients.passage_writer is not None


def test_runner_bundle_has_five_callable_runners():
    paths = ProjectPaths(project_dir=Path("/tmp/_unused_production_agents_test"))
    runners = make_runners(paths, stub_client_set())
    assert callable(runners.block_a_runner)
    assert callable(runners.block_b_runner)
    assert callable(runners.block_c_runner)
    assert callable(runners.block_d_runner)
    assert callable(runners.block_e_runner)


def test_ancestor_cache_threads_block_a_into_block_c_runner(tmp_path, monkeypatch):
    """
    BlockCRunner получает по протоколу только (page_slug, block_b, revision) — без
    block_a. Реальный build_block_c_artifact требует ОБА (см. докстрин production_agents.py).
    Проверяем именно ПРОВОДКУ — что раннер сам подтягивает block_a из process-кэша и
    передаёт его дальше, а не крашится — а не итоговое качество контента (реальная
    генерация текста, проходящая все схемные min_length-констрейнты BlockCArtifact,
    требует настоящих LLM-клиентов, не stub-заглушек с пустыми канонами; это
    отдельный, гораздо более тяжёлый смоук-тест, не задача этого юнит-теста).
    """
    import agents.block_c.pipeline as block_c_pipeline_mod

    captured_kwargs: dict = {}

    def _fake_build_block_c_artifact(**kwargs):
        captured_kwargs.update(kwargs)
        return object(), []  # (артефакт-заглушка, semantic_warnings) — форма build_block_c_artifact()

    monkeypatch.setattr(block_c_pipeline_mod, "build_block_c_artifact", _fake_build_block_c_artifact)

    paths = ProjectPaths(project_dir=tmp_path)
    runners = make_runners(paths, stub_client_set())
    niche_config = make_niche_config()

    block_a = runners.block_a_runner("/test/slug/", niche_config, 1)
    block_b = runners.block_b_runner("/test/slug/", block_a, 1)
    runners.block_c_runner("/test/slug/", block_b, 1)

    assert captured_kwargs.get("block_a") is block_a
    assert captured_kwargs.get("block_b") is block_b


def test_block_c_runner_fails_clearly_if_block_a_never_ran():
    """Прямой вызов block_c_runner без предварительного block_a_runner — понятная ошибка, не KeyError/AttributeError вслепую."""
    paths = ProjectPaths(project_dir=Path("/tmp/_unused_production_agents_test"))
    runners = make_runners(paths, stub_client_set())
    niche_config = make_niche_config()
    block_a = runners.block_a_runner("/other/slug/", niche_config, 1)
    block_b = runners.block_b_runner("/other/slug/", block_a, 1)

    # Второй, независимый набор раннеров — с чистым ancestor_cache, как если бы
    # процесс перезапустили и block_c_runner вызвали не в естественном порядке.
    fresh_runners = make_runners(paths, stub_client_set())
    with pytest.raises(RuntimeError, match="block_c_runner"):
        fresh_runners.block_c_runner("/other/slug/", block_b, 1)


def test_file_artifact_store_checkpoint_skips_real_recompute(tmp_path, monkeypatch):
    store = FileArtifactStore(tmp_path / "state_machine")
    niche_config = make_niche_config()

    paths = ProjectPaths(project_dir=tmp_path)
    runners = make_runners(paths, stub_client_set(), artifact_store=store)

    # Первый вызов — реальный расчёт (stub-клиенты, без сети), сохраняем результат
    # в стор вручную (в реальном прогоне это делает StateMachine.run(), не раннер).
    block_a = runners.block_a_runner("/cp/slug/", niche_config, 1)
    store.save("/cp/slug/", PipelineBlock.A, 1, block_a.model_dump(mode="json"))

    def _boom(**kwargs):
        raise AssertionError("build_block_a_artifact НЕ должен вызываться при существующем чекпойнте")

    import agents.block_a.pipeline as block_a_pipeline_mod
    monkeypatch.setattr(block_a_pipeline_mod, "build_block_a_artifact", _boom)

    # Второй набор раннеров (свежий ancestor_cache), тот же store с уже сохранённой ревизией 1.
    runners_2 = make_runners(paths, stub_client_set(), artifact_store=store)
    reloaded = runners_2.block_a_runner("/cp/slug/", niche_config, 1)
    assert reloaded.meta.page_slug == "/cp/slug/"


def test_in_memory_store_short_circuit_also_works(tmp_path):
    """InMemoryArtifactStore реализует тот же протокол — раннеры не завязаны конкретно на File-бэкенд."""
    store = InMemoryArtifactStore()
    niche_config = make_niche_config()
    paths = ProjectPaths(project_dir=tmp_path)
    runners = make_runners(paths, stub_client_set(), artifact_store=store)

    block_a = runners.block_a_runner("/mem/slug/", niche_config, 1)
    store.save("/mem/slug/", PipelineBlock.A, 1, block_a.model_dump(mode="json"))

    reloaded = runners.block_a_runner("/mem/slug/", niche_config, 1)
    assert reloaded.meta.revision == 1
