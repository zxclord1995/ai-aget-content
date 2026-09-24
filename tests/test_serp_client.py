"""
Харвест-паспорт на живом пути (П1, 1.5 плана внедрения legalbet-skill):
fetch_google_serp() должен реально проставлять source_class/harvested_at на
SerpSnippetRow, а не оставлять их на дефолтах "unknown"/None, как было до
исправления (integrations/serp_client.py — сравни с offline-путём
collector_serp.parse_serp_bold_export, который это уже делал).
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from integrations import serp_client as serp_client_mod  # noqa: E402

_XML_ONE_ORGANIC_RESULT = """<?xml version="1.0" encoding="UTF-8"?>
<yandexsearch>
  <response>
    <results>
      <grouping>
        <group id="1">
          <doc>
            <url>https://sport.vbr.ru/promo</url>
            <title>Промокод <hlword>бетбум</hlword></title>
            <passages>
              <passage><![CDATA[Промокод <hlword>бетбум</hlword> начисляет фрибет 10000 рублей за регистрацию.]]></passage>
            </passages>
          </doc>
        </group>
      </grouping>
    </results>
  </response>
</yandexsearch>
"""


def _fake_response(xml_text: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=xml_text.encode("utf-8"),
        raise_for_status=lambda: None,
    )


def test_fetch_google_serp_populates_source_class_and_harvested_at(monkeypatch):
    monkeypatch.setattr(
        serp_client_mod.requests, "get", lambda *a, **kw: _fake_response(_XML_ONE_ORGANIC_RESULT)
    )

    result = serp_client_mod.fetch_google_serp("промокод бетбум", user_id="u", api_key="k", retries=0)

    assert len(result.rows) == 1
    row = result.rows[0]
    # text_bold непустой, is_featured=False (нет <zeroposition>) -> "body", не "unknown"
    assert row.source_class == "body"
    assert row.harvested_at == date.today()


def test_fetch_google_serp_classifies_zeroposition_row_as_lead(monkeypatch):
    xml = _XML_ONE_ORGANIC_RESULT.replace(
        "</results>",
        "</results>\n    <zeroposition><type>organic_result</type>"
        "<url>https://sport.vbr.ru/promo</url><snippet>текст</snippet></zeroposition>",
    )
    monkeypatch.setattr(serp_client_mod.requests, "get", lambda *a, **kw: _fake_response(xml))

    result = serp_client_mod.fetch_google_serp("промокод бетбум", user_id="u", api_key="k", retries=0)

    row = result.rows[0]
    assert row.is_featured is True
    # source_class считается ПОСЛЕ zeroposition-патча is_featured -> "lead", не "body"
    assert row.source_class == "lead"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
