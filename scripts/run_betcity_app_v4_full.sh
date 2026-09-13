#!/usr/bin/env bash
# Полный прогон пайплайна "с нуля" для страницы
# «Мобильное приложение Бетсити на Андроид и iPhone» (локаль RU, тип PILLAR).
#   1. фактовая библиотека betting/BetCity (аддитивно)
#   2. свежие входы Block A: GSC из Wordstat + живой SERP xmlriver
#   3. копия входов под _v4-имена (v3 не трогаем)
#   4. сквозной A->B->C->D->E в projects/.../checkpoints_v4 + final_v4
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"

set -a
# shellcheck disable=SC1091
source "$ROOT/.env"
set +a

PROJ="$ROOT/projects/bk_betcity_mobilnoe_prilozhenie"
IN="$PROJ/input"
TS="$(date +%Y%m%d_%H%M%S)"
LOG="$PROJ/run_v4_full_${TS}.log"

echo "=== [$(date '+%F %T')] v4 full run START ===" | tee -a "$LOG"

# 0. чистый старт: v4-каталогов быть не должно
rm -rf "$PROJ/checkpoints_v4" "$PROJ/final_v4"

# 0b. бэкап v3-входов (prep перезапишет _v3-имена свежими данными)
for f in gsc_from_wordstat_v3.xlsx serp_export_xmlriver_v3.xlsx serp_paa_v3.txt; do
  [ -f "$IN/$f" ] && cp -p "$IN/$f" "$IN/${f}.bak_${TS}" || true
done

# 1. фактовая библиотека
echo "--- [1/4] build_fact_library_betcity.py ---" | tee -a "$LOG"
python3 scripts/build_fact_library_betcity.py 2>&1 | tee -a "$LOG"

# 2. свежие входы Block A (живой xmlriver SERP по топ-14 запросам Wordstat)
echo "--- [2/4] prep_betcity_v3_inputs.py ---" | tee -a "$LOG"
python3 scripts/prep_betcity_v3_inputs.py 2>&1 | tee -a "$LOG"

# 3. копия под _v4-имена
echo "--- [3/4] copy inputs -> _v4 ---" | tee -a "$LOG"
cp -p "$IN/gsc_from_wordstat_v3.xlsx"    "$IN/gsc_from_wordstat_v4.xlsx"
cp -p "$IN/serp_export_xmlriver_v3.xlsx" "$IN/serp_export_xmlriver_v4.xlsx"
[ -f "$IN/serp_paa_v3.txt" ] && cp -p "$IN/serp_paa_v3.txt" "$IN/serp_paa_v4.txt" || true

# 4. сквозной прогон
echo "--- [4/4] run_end_to_end_betcity_app_v4.py ---" | tee -a "$LOG"
python3 scripts/run_end_to_end_betcity_app_v4.py 2>&1 | tee -a "$LOG"

echo "=== [$(date '+%F %T')] v4 full run DONE ===" | tee -a "$LOG"
echo "LOG: $LOG"
