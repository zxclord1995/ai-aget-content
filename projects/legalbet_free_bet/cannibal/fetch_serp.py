"""Снимает живой Google-топ-30 (xmlriver) по запросам из отчёта каннибализации."""
import json, sys, time, openpyxl, warnings
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
from integrations.serp_client import fetch_google_serp

wb = openpyxl.load_workbook('projects/legalbet_bonus_leon/input/cannibalization.xlsx', read_only=True)
seen = {}
for r in list(wb['Детализация'].iter_rows(values_only=True))[1:]:
    seen.setdefault(r[5], int(r[6]))
queries = list(seen)

def one(q):
    for attempt in range(3):
        try:
            res = fetch_google_serp(q, groupby=30)
            return q, {
                'freq': seen[q],
                'rows': [{'pos': r.position, 'url': r.url, 'domain': r.domain} for r in res.rows],
                'featured': res.featured_snippet_url,
                'ai_overview': res.ai_overview_present,
                'paa': res.related_questions,
            }
        except Exception as e:
            err = str(e); time.sleep(3)
    return q, {'freq': seen[q], 'error': err}

with ThreadPoolExecutor(4) as ex:
    out = dict(ex.map(one, queries))
json.dump(out, open('projects/legalbet_free_bet/cannibal/serp_google_2026-10-22.json', 'w'), ensure_ascii=False, indent=1)
print('done', len(out), 'errors', sum('error' in v for v in out.values()))
