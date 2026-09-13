"""
Тесты orchestrator/findings_ledger.py: реестр находок с обязательным
resolution_reason при закрытии статусом ACCEPTED.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_findings_ledger.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orchestrator.findings_ledger import (
    Finding,
    FindingSeverity,
    FindingStatus,
    FindingsLedger,
    add_finding,
    load_ledger,
    open_blocking_findings,
    resolve_finding,
    save_ledger,
)


def test_accepted_without_reason_rejected_at_construction() -> None:
    with pytest.raises(ValidationError):
        Finding(
            id="x", block="C", category="citation_groups", severity=FindingSeverity.P2,
            summary="test", status=FindingStatus.ACCEPTED, resolution_reason=None,
        )


def test_accepted_with_blank_reason_rejected() -> None:
    with pytest.raises(ValidationError):
        Finding(
            id="x", block="C", category="citation_groups", severity=FindingSeverity.P2,
            summary="test", status=FindingStatus.ACCEPTED, resolution_reason="   ",
        )


def test_add_then_resolve_accepted_requires_reason() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    ledger = add_finding(
        ledger, id="4.1f-gap", block="C", category="citation_groups",
        severity=FindingSeverity.P2, summary="Цитатная группа не набрала минимум",
    )
    with pytest.raises(ValueError):
        resolve_finding(ledger, id="4.1f-gap", status=FindingStatus.ACCEPTED, resolution_reason=None)

    resolved = resolve_finding(
        ledger, id="4.1f-gap", status=FindingStatus.ACCEPTED,
        resolution_reason="Решение пользователя не гнаться за 100% на этом правиле.",
    )
    assert resolved.findings[0].status == FindingStatus.ACCEPTED
    assert resolved.findings[0].resolved_at is not None


def test_resolve_fixed_does_not_require_reason() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    ledger = add_finding(
        ledger, id="hallucination-1", block="D", category="hallucination_audit",
        severity=FindingSeverity.P0, summary="Триплет №3 UNVERIFIED",
    )
    resolved = resolve_finding(ledger, id="hallucination-1", status=FindingStatus.FIXED)
    assert resolved.findings[0].status == FindingStatus.FIXED
    assert resolved.findings[0].resolution_reason is None


def test_duplicate_id_rejected() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    ledger = add_finding(ledger, id="a", block="C", category="x", severity=FindingSeverity.P1, summary="s")
    with pytest.raises(ValueError):
        add_finding(ledger, id="a", block="C", category="x", severity=FindingSeverity.P1, summary="s2")


def test_resolve_missing_id_raises_keyerror() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    with pytest.raises(KeyError):
        resolve_finding(ledger, id="missing", status=FindingStatus.FIXED)


def test_resolve_back_to_open_rejected() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    ledger = add_finding(ledger, id="a", block="C", category="x", severity=FindingSeverity.P1, summary="s")
    with pytest.raises(ValueError):
        resolve_finding(ledger, id="a", status=FindingStatus.OPEN)


def test_open_blocking_findings_filters_p0_open_only() -> None:
    ledger = FindingsLedger(page_slug="/test/")
    ledger = add_finding(ledger, id="p0-open", block="D", category="x", severity=FindingSeverity.P0, summary="s")
    ledger = add_finding(ledger, id="p0-fixed", block="D", category="x", severity=FindingSeverity.P0, summary="s")
    ledger = add_finding(ledger, id="p2-open", block="C", category="x", severity=FindingSeverity.P2, summary="s")
    ledger = resolve_finding(ledger, id="p0-fixed", status=FindingStatus.FIXED)

    blocking = open_blocking_findings(ledger)
    assert [f.id for f in blocking] == ["p0-open"]


def test_load_ledger_missing_file_returns_empty(tmp_path) -> None:
    ledger = load_ledger(tmp_path / "findings.json", page_slug="/new/")
    assert ledger.page_slug == "/new/"
    assert ledger.findings == []


def test_save_then_load_roundtrip(tmp_path) -> None:
    path = tmp_path / "sub" / "findings.json"
    ledger = FindingsLedger(page_slug="/rt/")
    ledger = add_finding(ledger, id="a", block="C", category="x", severity=FindingSeverity.P1, summary="s")
    save_ledger(ledger, path)

    assert path.exists()
    loaded = load_ledger(path, page_slug="/rt/")
    assert loaded == ledger
