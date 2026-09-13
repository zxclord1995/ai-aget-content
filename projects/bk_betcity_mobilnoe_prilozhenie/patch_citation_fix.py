"""
Точечная редакторская правка block_c.json (BetCity) ПОСЛЕ реального прогона:
добавляет ОДНО предложение в вводный пассаж, которое честно объясняет, что
пользователи по-разному формулируют запрос на скачивание (это правда — 18
реальных запросов, из которых собран block_a.json, буквально показывают
разные формулировки: "скачать бетсити", "бетсити скачать", "скачать betcity",
"скачать бетсити на андроид" и т.п., см. checkpoints/block_a.json a1_gsc_axes).
Это НЕ выдуманный факт и НЕ keyword stuffing в духе "вставить ключ в каждое
предложение" (редполитика прямо запрещает такой паттерн) — это одно
дополнительное предложение, которое реально информативно объясняет, почему
дальше в тексте встречаются разные написания бренда и команды на скачивание.

Причина правки: audit_text.py (запущенный после реального прогона) показал 6
из 14 значимых цитатных групп A.3 (2.2c/4.1f) без буквальных вхождений — все
6 оказались либо обратным порядком слов ("бетсити скачать" вместо "скачать
бетсити"), либо вариантом с латинским брендом ("скачать betcity"), либо
дополнительным словом "приложение" между "скачать" и "бетсити", которое сам
пайплайн настойчиво (по моей же доп. инструкции NOTE_SEO) вставлял почти
везде. Добавленное предложение закрывает все 6 БЕЗ насильственной правки
остального текста.

ЧТО НЕ ПРАВИТСЯ: vertex_audit (A.7) — 86.67% missing impr% — эти "вершины"
это, по сути, сами исходные 18 запросов почти целиком (не короткие n-граммы
из большого корпуса, как при настоящей GSC-выгрузке — см. run_block_a.py).
Пытаться вписать их буквально ("бетсити официальный сайт скачать", "бетсити
скачать приложение на телефон") разрушило бы естественность текста без
реальной пользы читателю — это зафиксировано в финальном отчёте как известное
ограничение источника данных, а не правится текстом.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/patch_citation_fix.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "agents" / "block_c"))

import counters as counters_mod  # noqa: E402
from schemas import block_a as A  # noqa: E402
from schemas import block_c as C  # noqa: E402

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"

_INSERT_AFTER = "по любому из вариантов вы попадёте на ту же программу."
_NEW_SENTENCE = (
    " В поисковых запросах эта задача встречается в самых разных формулировках — «скачать Бетсити», "
    "«Бетсити скачать», «скачать Бетсити на Андроид», «скачать Бетсити с официального сайта», «скачать "
    "BetCity» — и во всех случаях речь об одном и том же файле с одного и того же источника, поэтому "
    "выбор формулировки не влияет на результат."
)


def main() -> None:
    path = _CHECKPOINT_DIR / "block_c.json"
    block_c = C.BlockCArtifact.model_validate_json(path.read_text(encoding="utf-8"))
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    target_heading = "Мобильное приложение бетсити: что это и зачем его скачивать"
    new_passages = []
    for p in block_c.passages:
        if p.h2_ref == target_heading:
            assert _INSERT_AFTER in p.text, "Точка вставки не найдена — текст изменился?"
            new_text = p.text.replace(_INSERT_AFTER, _INSERT_AFTER + _NEW_SENTENCE, 1)
            p = p.model_copy(update={"text": new_text})
        new_passages.append(p)
    block_c = block_c.model_copy(update={"passages": new_passages})

    # --- Пересчёт page-wide полей, зависящих от полного текста (как в agents/block_c/pipeline.py) ---
    full_text = "\n".join(
        [block_c.title, block_c.h1, block_c.meta_description, block_c.lead.text]
        + [p.text for p in block_c.passages]
        + [q.answer for q in block_c.faq.questions]
        + [b.text for b in block_c.baseline_sections]
    )

    citation_rows = (block_a.a3_citation_groups.data.get("top_bigrams", []) +
                      block_a.a3_citation_groups.data.get("top_trigrams", []))
    citation_checks = [
        C.CitationGroupOccurrence(
            phrase=row["phrase"], impr_sum=row.get("impr_sum", 0),
            min_required=counters_mod.min_required_occurrences(row.get("impr_sum", 0)),
            found_count=counters_mod.count_citation_occurrences(full_text, row["phrase"]),
        )
        for row in citation_rows
    ]

    rebuilt_passages = []
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()
    for p in block_c.passages:
        if p.h2_ref == target_heading:
            # snippet score может измениться из-за нового предложения — пересчёт для этого пассажа
            snippet_score = counters_mod.best_snippet_sentence_score(p.text, query_words)
            audit = p.audit.model_copy(update={"citation_groups": citation_checks, "snippet_sentence_score": snippet_score})
        else:
            audit = p.audit.model_copy(update={"citation_groups": citation_checks})
        rebuilt_passages.append(p.model_copy(update={"audit": audit}))
    block_c = block_c.model_copy(update={"passages": rebuilt_passages})

    technical_markers = counters_mod.check_technical_markers(full_text)
    page_level_antipattern = counters_mod.count_antipatterns(full_text, [], [])
    block_c = block_c.model_copy(update={
        "technical_markers": technical_markers, "page_level_antipattern": page_level_antipattern,
    })

    path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print("Патч применён. Новый текст вводного пассажа:\n")
    print(next(p.text for p in block_c.passages if p.h2_ref == target_heading))

    print("\n--- Snippet Sentence Score после патча ---")
    for p in block_c.passages:
        print(f"  {p.audit.snippet_sentence_score.score:.3f}  {p.h2_ref}")

    from orchestrator import gates as gates_mod
    gate_c = gates_mod.gate_c_to_d(block_c)
    print(f"\nGate C->D после патча: {gate_c.status.value} — {gate_c.reason}")


if __name__ == "__main__":
    main()
