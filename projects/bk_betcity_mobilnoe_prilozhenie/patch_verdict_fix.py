"""
Точечная правка "Вывод: стоит ли скачивать приложение бетсити" — бриф (см. общий
бриф Winline, переиспользованный для BetCity) прямо требует для этого H2:
"Итоговый вердикт от конкретного эксперта (имя, должность, ссылка на профиль)
— ОБЯЗАТЕЛЬНО сбалансированно: отдельный подблок 'что стоит улучшить' с
реальными претензиями". Реальный сгенерированный текст даёт сбалансированный
вердикт, но (а) не называет конкретного эксперта — у нас его физически нет
(б) не выделяет отдельный подблок претензий (они были только в разделе
"Преимущества и недостатки" выше). Это добавляется здесь явно, с честным
[TODO] на месте отсутствующей личности эксперта — не выдумывается имя.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/patch_verdict_fix.py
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

_TARGET_HEADING = "Вывод: стоит ли скачивать приложение бетсити"

_BYLINE = (
    "\n\n[TODO: нужен реальный источник — имя эксперта, должность в редакции и ссылка на его профиль на "
    "legalbet.ru, который подписывает этот вердикт лично; на момент подготовки материала конкретный автор "
    "вердикта не назначен, поэтому оценка публикуется как редакционная, без личной подписи.]"
)

_WHAT_TO_IMPROVE = (
    "\n\n**Что стоит улучшить:**\n"
    "- вес установочного файла для Android — точную цифру БЕТСИТИ не публикует в карточке загрузки "
    "[TODO: нужен реальный источник], и на смартфонах с почти заполненной памятью это создаёт проблемы при установке;\n"
    "- обновления идут не из магазина приложений — каждую новую версию вы ставите вручную с сайта, "
    "автообновления в фоне, как у приложений из Google Play, здесь нет;\n"
    "- функциональность и способ установки на iOS отличаются от Android-версии, и часть этих различий "
    "[TODO: нужен реальный источник — какие конкретно ограничения на iOS] не устранена уже несколько версий подряд."
)


def main() -> None:
    path = _CHECKPOINT_DIR / "block_c.json"
    block_c = C.BlockCArtifact.model_validate_json(path.read_text(encoding="utf-8"))
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    new_passages = []
    for p in block_c.passages:
        if p.h2_ref == _TARGET_HEADING:
            new_text = p.text + _BYLINE + _WHAT_TO_IMPROVE
            p = p.model_copy(update={"text": new_text})
        new_passages.append(p)
    block_c = block_c.model_copy(update={"passages": new_passages})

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
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()
    rebuilt_passages = []
    for p in block_c.passages:
        if p.h2_ref == _TARGET_HEADING:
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

    from orchestrator import gates as gates_mod
    gate_c = gates_mod.gate_c_to_d(block_c)
    print(f"Gate C->D после патча: {gate_c.status.value} — {gate_c.reason}")
    for p in block_c.passages:
        if p.h2_ref == _TARGET_HEADING:
            print(f"\nНовый текст:\n{p.text}")
            print(f"\nSnippet score: {p.audit.snippet_sentence_score.score}")


if __name__ == "__main__":
    main()
