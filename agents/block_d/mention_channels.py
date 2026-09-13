"""
mention_channels.py — код-валидатор Mention Channels (3.5), НЕ агент.

"Присутствует ли триплет в этом канале" — буквальный подстроковый поиск Subject/
Object по уже собранным полям block_c.json (ТЗ 2.5: countable — код). Доверять
модели-генератору триплета самой перечислить свои каналы бессмысленно: она не
видела финальный текст пассажей других H2 и не может знать, попало ли Subject/
Object буквально в Title/Meta/другие секции.

Осознанное сужение: IMG_ALT_TAG (нет данных об изображениях на этом этапе
пайплайна) и ANCHOR_ONSITE/ANCHOR_OFFDOMAIN (нет графа перелинковки — anchor_triplets
в BlockDArtifact остаётся пустым списком, см. docstring pipeline.py) не проверяются
здесь и не входят в возвращаемый список каналов. URL тоже не проверяется (URL
Блока не содержит семантики отдельных триплетов, только главной сущности страницы).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_d as D

MentionChannel = D.MentionChannel


def _found(needle: str, haystack: str) -> bool:
    return bool(needle) and needle.lower() in haystack.lower()


def compute_mention_channels(
    *,
    subject: str,
    object_: str,
    title: str,
    meta_description: str,
    content_texts: list[str],
) -> list["MentionChannel"]:
    channels: list[MentionChannel] = []

    if _found(subject, title) or _found(object_, title):
        channels.append(MentionChannel.TITLE)

    content_blob = "\n".join(content_texts)
    if _found(subject, content_blob) or _found(object_, content_blob):
        channels.append(MentionChannel.CONTENT)

    if _found(subject, meta_description) or _found(object_, meta_description):
        channels.append(MentionChannel.META_CONTENT_TAG)

    return channels
