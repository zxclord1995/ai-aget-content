"""
Тесты reconciliation-цикла Human Gate в scripts/run_pipeline.py._drain_human_review.

До этого модуля integrations/publish_pipeline.run_publication() заполнял
human_review/queue.py корректно (BLOCKED_HUMAN_REVIEW -> enqueue), но НИЧЕГО не
опустошало очередь и не показывало её оператору — human_review/queue.py.resolve()
сам не пишет обратно в block_e.json (см. его докстрин), так что решение ревьюера
раньше терялось при следующей ревизии. _drain_human_review — то, что закрывает
этот цикл: резолвит очередь, патчит ConsensusCheckRow.verified, пересчитывает
gate_e_to_publish и публикует, если гейт теперь пройден.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_human_review_wiring.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from human_review.queue import FileHumanReviewQueue, ReviewItem, ReviewStatus

from tests.test_publication_pipeline import _make_block_c, _make_block_e

from scripts.run_pipeline import _drain_human_review


class _ApprovingPrompt:
    def ask(self, question: str, *, default: str | None = None) -> str:
        raise AssertionError("_drain_human_review не должен спрашивать свободный текст")

    def confirm(self, question: str, *, default: bool = False) -> bool:
        return True


class _RejectingPrompt:
    def confirm(self, question: str, *, default: bool = False) -> bool:
        return False


def test_drain_human_review_approves_patches_gate_and_publishes(tmp_path):
    block_c = _make_block_c(title="Промокод бетбум 2026", passages_text={"Раздел": "Текст без маркеров."})
    block_e = _make_block_e()
    row = block_e.consensus_check.rows[0]
    assert row.blocks_publication is True  # HIGH risk, verified=False — исходно блокирует

    queue = FileHumanReviewQueue(tmp_path / "queue.json")
    queue.enqueue(ReviewItem(page_slug="/bk/betboom/promokod/", revision=1, fact=row.fact, action_required=row.action))

    exit_code = _drain_human_review(
        queue=queue, block_c=block_c, block_e=block_e, page_slug="/bk/betboom/promokod/",
        revision=1, reviewer="tester@example.com", prompt=_ApprovingPrompt(), project_dir=tmp_path,
    )

    assert exit_code == 0
    assert (tmp_path / "final" / "promokod_betbum.docx").exists()  # имя из h1, не фикс. "BlockC.docx"
    assert queue.pending() == []
    # resolve() сам не пишет reviewer/status глубже — но факт должен быть VERIFIED на диске
    stored = queue._read_all()
    assert all(item.status == ReviewStatus.VERIFIED for item in stored.values())


def test_drain_human_review_rejected_fact_stays_blocked_and_does_not_publish(tmp_path):
    block_c = _make_block_c(title="x", passages_text={"Раздел": "Текст."})
    block_e = _make_block_e()
    row = block_e.consensus_check.rows[0]

    queue = FileHumanReviewQueue(tmp_path / "queue.json")
    queue.enqueue(ReviewItem(page_slug="/x/", revision=1, fact=row.fact, action_required=row.action))

    exit_code = _drain_human_review(
        queue=queue, block_c=block_c, block_e=block_e, page_slug="/x/",
        revision=1, reviewer="tester@example.com", prompt=_RejectingPrompt(), project_dir=tmp_path,
    )

    assert exit_code == 2
    assert not (tmp_path / "final").exists()  # ничего не опубликовано — папки с экспортом нет вовсе


def test_drain_human_review_empty_queue_is_a_no_op():
    from tests.test_publication_pipeline import _make_block_c as make_c, _make_block_e as make_e

    block_c = make_c(title="x", passages_text={"Раздел": "Текст."})
    block_e = make_e()
    queue = FileHumanReviewQueue(Path("/tmp/_unused_human_review_wiring_test.json"))

    exit_code = _drain_human_review(
        queue=queue, block_c=block_c, block_e=block_e, page_slug="/x/", revision=1,
        reviewer="tester@example.com", prompt=_ApprovingPrompt(), project_dir=Path("/tmp"),
    )
    assert exit_code == 2
