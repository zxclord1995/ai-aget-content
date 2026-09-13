"""
Записывает решение по H2-кандидатам для /bukmekerskye-kontory/sets/legalnye-v-rossii/
(«Легальные букмекерские конторы России») в чекпоинт block_a.json: (а) 2 находки
classifier_agent.detect_gaps (реальные пробелы — темы, которых НЕТ ни у одного
конкурента) + (б) 5 находок classifier_agent.detect_consensus_topics (темы,
которые раскрывает БОЛЬШИНСТВО конкурентов, 4-5 из 7 источников, но которых нет
в нашем skeleton — новый код-путь для hub-страниц, см. переписку про то, что
GSC-осевой skeleton отсекает реальные интенты без GSC-объёма или с низким impr).

Решения (см. DECISIONS ниже) — не автоматика: часть источников решения носит
формальный характер (ниже даю обоснование каждого), финальное слово по каждому
пункту остаётся за пользователем при следующем прогоне, если он не согласен —
достаточно поправить статус в чекпоинте вручную или перезапустить этот скрипт
с другим DECISIONS.

Запуск: cd "AI agent content" && python3 projects/legalbet_legalnye_bukmekery_hub/gap_approval_decisions.py
"""

from __future__ import annotations

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
_CHECKPOINT_DIR = _ROOT / "projects" / "legalbet_legalnye_bukmekery_hub" / "checkpoints"

DECISIONS = [
    # --- из classifier_agent.detect_gaps (реальные пробелы, ни у одного конкурента) ---
    {
        "source": "detect_gaps", "heading": "Скрытые ограничения Единого ЦУПИС: лимиты на вывод по разным методам",
        "decision": "ACCEPTED_AS_H2",
        "note": "Конкретная прикладная тема, не раскрыта ни у одного конкурента, полезна читателю.",
    },
    {
        "source": "detect_gaps", "heading": "Экономика легального беттинга: куда уходят налоги и целевые отчисления",
        "decision": "MERGED_INTO_CONSENSUS_TOPIC",
        "note": "Пересекается с consensus-темой «Регулирование и надзор: роль ЕРАИ, ФНС и целевые отчисления» "
                "(её тоже раскрывают конкуренты, просто менее детально про сами отчисления) — не дублируем "
                "отдельным H2, тема про отчисления входит подпунктом в объединённый раздел.",
    },
    # --- factual proposal из detect_gaps — отдельно, не H2 ---
    {
        "source": "detect_gaps_fact", "heading": "~19 млрд ₽ целевых отчислений за 2023 год",
        "decision": "REJECTED",
        "note": "evidence LLM = «у конкурентов цифры нет», а не «нашёл цифру в первоисточнике» — "
                "по факту это не найденный факт, а придуманная модель дополнением по общим знаниям без "
                "проверяемого источника. YMYL-риск, отклонено. Если понадобится — эта тема всё равно "
                "закрыта H2 «Регулирование и надзор» ниже, но без конкретной непроверенной цифры "
                "(писатель либо найдёт реальный источник, либо поставит [TODO]).",
    },
    # --- из classifier_agent.detect_consensus_topics (раскрывает большинство конкурентов, 4-5 из 7) ---
    {
        "source": "detect_consensus_topics",
        "heading": "Топ-10 лучших легальных букмекерских контор России 2026: детальный разбор и оценки",
        "decision": "ACCEPTED_AS_H2", "coverage": "5/7",
        "note": "Главный структурный пробел, который и запустил это разбирательство — именованный рейтинг "
                "с оценками, доминирующий формат у конкурентов, у нас отсутствовал полностью.",
    },
    {
        "source": "detect_consensus_topics", "heading": "Преимущества и недостатки игры у официальных букмекеров РФ",
        "decision": "ACCEPTED_AS_H2", "coverage": "5/7",
        "note": "Плюсы/минусы — стандартный для этой ниши формат, помогает решению читателя.",
    },
    {
        "source": "detect_consensus_topics", "heading": "Критерии выбора надежного букмекера: на что смотреть игроку",
        "decision": "ACCEPTED_AS_H2", "coverage": "5/7",
        "note": "Даёт читателю собственную методологию выбора, а не просто готовый список — снимает часть "
                "вопросов, на которые сейчас отвечает только раздел про проверку лицензии.",
    },
    {
        "source": "detect_consensus_topics", "heading": "Бонусы и фрибеты в легальных конторах: обзор предложений",
        "decision": "ACCEPTED_AS_H2", "coverage": "5/7",
        "note": "Конверсионный раздел, отсутствовал полностью — сейчас у нас про бонусы нет ни слова.",
    },
    {
        "source": "detect_consensus_topics",
        "heading": "Регулирование и надзор: роль ЕРАИ, ФНС и целевые отчисления в легальном беттинге",
        "decision": "ACCEPTED_AS_H2", "coverage": "4/7",
        "note": "Объединяет исходную consensus-тему с деталями по отчислениям из отклонённого gap-предложения "
                "выше (без непроверенной цифры 19 млрд).",
    },
]


def main() -> None:
    (_CHECKPOINT_DIR / "gap_approval_decisions.json").write_text(
        json.dumps(DECISIONS, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    block_a_path = _CHECKPOINT_DIR / "block_a.json"
    block_a = json.loads(block_a_path.read_text(encoding="utf-8"))

    accepted_h2_proposals = [
        {
            "heading": d["heading"],
            "rationale": d["note"],
            "evidence": f"gap_approval_decisions.py: {d['source']}"
            + (f", coverage={d['coverage']}" if "coverage" in d else ""),
            "status": "ACCEPTED",
        }
        for d in DECISIONS
        if d["decision"] == "ACCEPTED_AS_H2"
    ]

    block_a["a11_gap_map"]["available"] = True
    block_a["a11_gap_map"]["data"] = {"h2_proposals": accepted_h2_proposals, "fact_proposal": None}
    block_a["a11_gap_map"]["source"] = "local_saved_pages+classifier_agent(detect_gaps+detect_consensus_topics)+human_review"

    block_a_path.write_text(json.dumps(block_a, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"ACCEPTED_AS_H2 (уйдут в Block B skeleton): {len(accepted_h2_proposals)}")
    for p in accepted_h2_proposals:
        print(f"  - {p['heading']}")
    print(f"\nОбновлён: {block_a_path}")
    print(f"Записаны решения: {_CHECKPOINT_DIR / 'gap_approval_decisions.json'}")


if __name__ == "__main__":
    main()
