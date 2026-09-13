"""Пакет агентов пайплайна A->B->C->D->E. Делает agents/block_a, agents/block_b
и т.д. импортируемыми по квалифицированному имени (agents.block_a.pipeline),
чтобы одноимённые pipeline.py в разных блоках не конфликтовали при `import pipeline`
из внешнего вызывающего кода (см. docstring agents/block_b/pipeline.py)."""
