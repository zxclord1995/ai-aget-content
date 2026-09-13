#!/usr/bin/env python3
"""
tier1_preview.py — диагностика Tier 1 (concentration-сигнал) поверх ГОТОВОГО data.json.
Ничего не переизвлекает, основной тул не трогает. Читает out/<topic>/data.json,
печатает ДО/ПОСЛЕ и калибровочные топы, чтобы подобрать пороги на реальных данных.

  py tier1_preview.py                      # default: out/freebets/data.json
  py tier1_preview.py out/cs2go/data.json
"""
import json
import math
import sys
from pathlib import Path

# --- пороги: крутить здесь по итогам реального прогона ---
UBIQ_MIN     = 0.80   # cov/N выше которого биграмма "вездесущая"
GINI_GEN_MAX = 0.40   # gAll ниже которого распределение "ровное" → generic
TOPN_BEFORE  = 30
TOPN_AFTER   = 20
TOPN_CALIB   = 15


def gini(xs):
    xs = sorted(xs)
    n = len(xs)
    s = sum(xs)
    if n == 0 or s == 0:
        return 0.0
    cum = sum(i * x for i, x in enumerate(xs, 1))
    return (2 * cum) / (n * s) - (n + 1) / n


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "out/freebets/data.json")
    if not path.exists():
        sys.exit(f"Не найден {path}. Укажи путь: py tier1_preview.py out/<topic>/data.json")
    data = json.loads(path.read_text(encoding="utf-8"))

    comp = [p for p in data["pages"] if p["type"] == "comp"]
    tok = {p["label"]: max(p.get("tokens", 0), 1) for p in comp}
    labels = [p["label"] for p in comp]
    N = len(labels)
    if N == 0:
        sys.exit("В data.json нет конкурентов (type=comp).")

    rows = []
    for b in data["bigrams"]:
        v = [b.get(L, 0) / tok[L] * 1000 for L in labels]   # норм. плотность по конкуренту
        cov = sum(1 for x in v if x > 0)
        vpos = [x for x in v if x > 0]
        g_all = gini(v)
        g_pos = gini(vpos) if len(vpos) > 1 else 0.0
        idf = math.log(N / cov) if cov else math.log(N + 1)
        mxsh = max(v) / sum(v) if sum(v) else 0.0
        generic = (cov / N >= UBIQ_MIN) and (g_all < GINI_GEN_MAX)
        rows.append({
            "bg": b["bg"], "cf": b["cf"], "cov": cov,
            "on": b.get("our_norm", 0.0), "cn": b.get("avg_comp_norm", 0.0),
            "ratio": b.get("ratio"), "dir": b.get("direction", ""),
            "gap": b.get("gapScore", 0.0),
            "idf": idf, "g_all": g_all, "g_pos": g_pos, "mxsh": mxsh,
            "generic": generic,
        })

    def rstr(r):
        d = r["dir"]
        if d == "absent":
            return "НЕТ"          # у нас нет вовсе — самый чистый разрыв
        if d == "up":
            return f"+{r['ratio']}"  # у нас БОЛЬШЕ
        if d == "equal":
            return "="
        return f"{r['ratio']}" if r["ratio"] is not None else "—"  # у нас меньше

    H = (f"{'биграмма':30} {'cf':>3} {'cov':>4} {'our':>5} {'cmp':>5} "
         f"{'разрыв':>6} {'idf':>4} {'gAll':>4} {'gPos':>4} {'maxsh':>5}  верд.")

    def line(r):
        return (f"{r['bg'][:30]:30} {r['cf']:>3} {str(r['cov']) + '/' + str(N):>4} "
                f"{r['on']:>5.1f} {r['cn']:>5.1f} {rstr(r):>6} "
                f"{r['idf']:>4.2f} {r['g_all']:>4.2f} {r['g_pos']:>4.2f} {r['mxsh']:>5.2f}  "
                f"{'GENERIC' if r['generic'] else 'topical'}")

    by_gap = sorted(rows, key=lambda r: -r["gap"])
    print(f"\n=== ДО: top-{TOPN_BEFORE} по gapScore (как в дашборде сейчас) ===  N={N} конкурентов")
    print(H)
    for r in by_gap[:TOPN_BEFORE]:
        print(line(r))

    after = [r for r in by_gap if not r["generic"]]
    n_gen = len(rows) - len(after)
    print(f"\n=== ПОСЛЕ: те же, GENERIC скрыты (отсеяно {n_gen} из {len(rows)}) — top-{TOPN_AFTER} ===")
    print(H)
    for r in after[:TOPN_AFTER]:
        print(line(r))

    print(f"\n--- что ушло в GENERIC (вездесущие + ровные) — top-{TOPN_CALIB} по cf ---")
    gens = sorted([r for r in rows if r["generic"]], key=lambda r: -r["cf"])
    for r in gens[:TOPN_CALIB]:
        print(f"  {r['bg'][:34]:34} cf={r['cf']:>3} cov={r['cov']}/{N} gAll={r['g_all']:.2f}")
    if not gens:
        print("  (пусто — пороги не сработали, ослабь GINI_GEN_MAX / UBIQ_MIN)")

    print(f"\n--- самые КОНЦЕНТРИРОВАННЫЕ (topical-кандидаты, cov>=2) — top-{TOPN_CALIB} по gAll ---")
    conc = sorted([r for r in rows if r["cov"] >= 2], key=lambda r: -r["g_all"])
    for r in conc[:TOPN_CALIB]:
        print(f"  {r['bg'][:34]:34} cf={r['cf']:>3} cov={r['cov']}/{N} "
              f"gAll={r['g_all']:.2f} maxsh={r['mxsh']:.2f}")


if __name__ == "__main__":
    main()
