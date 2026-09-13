#!/usr/bin/env python3
"""
gap_compare.py — сравнительный прогон ДО смены методологии.

Текущий «разрыв» (по СРЕДНЕМУ норм. конкурентов) vs предлагаемый
(по МЕДИАНЕ присутствующих конкурентов) + разброс мин–макс.
НИЧЕГО не меняет в bigram_analysis — только переисчисляет метрику на тех же данных.

Запуск (freebets):
  py gap_compare.py --input pages/freebets
  py gap_compare.py --input pages/freebets --show 0    # все строки в stdout
  py gap_compare.py --our our.html --competitor c1.html --competitor c2.html

Выход:
  stdout            — top-N side-by-side + сводка
  gap_compare.csv   — полная таблица, столбцы по каждому конкуренту (для Excel)

Как читать колонки:
  cov            у скольких конкурентов биграмма есть (охват)
  of             наших вхождений (сырьё)
  our/1k         наша плотность на 1000 слов
  конкуренты /1k плотности конкурентов на 1000 слов в порядке из шапки — здесь виден набивщик
  ТЕК            текущий разрыв (СРЕДНЕЕ) — ровно то, что сейчас в дашборде
  НОВ            разрыв по МЕДИАНЕ присутствующих конкурентов
  флаги          FLIP→x   направление сменилось (фикс что-то поменял)
                 ⚠NN%     один конкурент даёт NN% всех вхождений (выброс-набивщик)
                 ×A→×B    разрыв сжался (оба ↓, но медиана меньше)

Валидация: колонка ТЕК обязана совпасть с ×N↓ в дашборде для тех же биграмм.
Если совпала — «текущее» воспроизведено верно, можно доверять сравнению.
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path

import bigram_analysis as ba

ARROW = {"down": "↓", "up": "↑", "equal": "≈", "absent": "нет"}


def fmt_gap(ratio, direction):
    if direction == 'absent':
        return '(нет)'
    if direction == 'down':
        return f'×{ratio:.1f}↓'
    if direction == 'up':
        return f'×{ratio:.1f}↑'
    return '≈'


def ratio_dir(our, comp):
    """Та же логика направления, что в инструменте, но comp = медиана."""
    if our <= 0:
        return (None, 'absent')
    if our < comp:
        return (comp / our, 'down')
    if our > comp:
        return (our / max(comp, 1e-4), 'up')
    return (1.0, 'equal')


def main():
    ap = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__
    )
    ap.add_argument("--input")
    ap.add_argument("--our", action="append")
    ap.add_argument("--competitor", action="append")
    ap.add_argument("--min-freq", type=int, default=2)
    ap.add_argument("--top-n", type=int, default=300)
    ap.add_argument("--show", type=int, default=30, help="строк в stdout (0 = все)")
    ap.add_argument("--out", default="gap_compare.csv")
    args = ap.parse_args()

    our_files, comp_files = ba.collect_files(args)
    if not our_files or not comp_files:
        print("Нет входных файлов. См. --input <dir с our/ и competitors/>.", file=sys.stderr)
        return 1

    print("Извлечение...")
    our_pages = [ba.analyze_page(f) for f in our_files]
    comp_pages = [ba.analyze_page(f) for f in comp_files]

    top, _ = ba.compute_aggregates(
        our_pages, comp_pages, min_freq=args.min_freq, top_n=args.top_n
    )
    n_comp = len(comp_pages)
    our_tokens = sum(p['n_tokens'] for p in our_pages) or 1
    comp_labels = [p['label'] for p in comp_pages]

    rows = []
    for b in top:
        bg = b['_bg_tuple']
        of = b['of']
        our_norm = (of / our_tokens) * 1000
        raw = [p['bigram_counts'].get(bg, 0) for p in comp_pages]
        norms = [(c / max(p['n_tokens'], 1)) * 1000 for c, p in zip(raw, comp_pages)]
        present = [x for x in norms if x > 0]

        mean_all = sum(norms) / n_comp
        median_all = statistics.median(norms)
        median_present = statistics.median(present) if present else 0.0
        cmin = min(present) if present else 0.0
        cmax = max(present) if present else 0.0
        cf = b['cf']
        max_share = (max(raw) / cf) if cf else 0.0

        cur_r, cur_d = b['ratio'], b['direction']            # инструмент = СРЕДНЕЕ
        new_r, new_d = ratio_dir(our_norm, median_present)   # предлагаемое = МЕДИАНА

        flags = []
        if cur_d != new_d:
            flags.append(f"FLIP→{ARROW[new_d]}")
        elif cur_d == 'down' and new_d == 'down' and cur_r and new_r and cur_r >= 1.5 * new_r:
            flags.append(f"×{cur_r:.1f}→×{new_r:.1f}")
        if max_share >= 0.6 and n_comp >= 2:
            flags.append(f"⚠{max_share:.0%}")

        rows.append({
            'bg': b['bg'], 'cov': b['cov'], 'of': of, 'our_norm': our_norm,
            'raw': raw, 'norms': norms, 'mean_all': mean_all, 'median_all': median_all,
            'median_present': median_present, 'cmin': cmin, 'cmax': cmax,
            'cf': cf, 'max_share': max_share,
            'cur': fmt_gap(cur_r, cur_d), 'new': fmt_gap(new_r, new_d),
            'cur_d': cur_d, 'new_d': new_d, 'flags': ' '.join(flags),
        })

    # ---- stdout ----
    show = len(rows) if args.show == 0 else min(args.show, len(rows))
    print(f"\nКонкуренты (порядок колонки /1k): {', '.join(comp_labels)}")
    print(f"Наша норма /1k считается от {our_tokens} слов\n")
    hdr = (f"{'#':>3} {'биграмма':<28} {'cov':>4} {'of':>3} {'our/1k':>6}  "
           f"{'конкуренты /1k':<20} {'ТЕК':>7} {'НОВ':>7}  флаги")
    print(hdr)
    print('-' * len(hdr))
    for i, r in enumerate(rows[:show], 1):
        dist = '/'.join(f'{x:.0f}' if x == int(x) else f'{x:.1f}' for x in r['norms'])
        bg = r['bg'] if len(r['bg']) <= 28 else r['bg'][:27] + '…'
        print(f"{i:>3} {bg:<28} {str(r['cov'])+'/'+str(n_comp):>4} {r['of']:>3} "
              f"{r['our_norm']:>6.1f}  {dist:<20} {r['cur']:>7} {r['new']:>7}  {r['flags']}")

    flips = sum(1 for r in rows[:show] if r['cur_d'] != r['new_d'])
    rescued = sum(1 for r in rows[:show] if r['cur_d'] == 'down' and r['new_d'] in ('equal', 'up'))
    outlier = sum(1 for r in rows[:show] if r['max_share'] >= 0.6 and n_comp >= 2)
    print('-' * len(hdr))
    print(f"Показано {show} из {len(rows)}.  Сменили направление: {flips}.  "
          f"Из них «фантом снят» (было ↓ → ≈/↑): {rescued}.  "
          f"Выброс-driven (1 конкурент ≥60% вхождений): {outlier}.")

    # ---- csv (полная таблица, ; -разделитель под Excel-RU, BOM для кириллицы) ----
    out = Path(args.out)
    with out.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(['биграмма', 'cov', 'of', 'our_per1k']
                   + [f'{l}_raw' for l in comp_labels]
                   + [f'{l}_per1k' for l in comp_labels]
                   + ['mean_all', 'median_all', 'median_present', 'min', 'max',
                      'cf', 'max_share', 'ТЕК_разрыв', 'НОВ_разрыв', 'флаги'])
        for r in rows:
            w.writerow(
                [r['bg'], f"{r['cov']}/{n_comp}", r['of'], round(r['our_norm'], 2)]
                + r['raw']
                + [round(x, 2) for x in r['norms']]
                + [round(r['mean_all'], 2), round(r['median_all'], 2),
                   round(r['median_present'], 2), round(r['cmin'], 2), round(r['cmax'], 2),
                   r['cf'], round(r['max_share'], 2), r['cur'], r['new'], r['flags']]
            )
    print(f"\nПолная таблица: {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
