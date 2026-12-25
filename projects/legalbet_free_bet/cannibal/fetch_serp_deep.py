"""Google топ-30 через xmlriver постранично (Google отдаёт 10 результатов на страницу)."""
import json, os, sys, time, requests, warnings
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree
from urllib.parse import urlparse
P = 'projects/legalbet_free_bet/cannibal/'
base = json.load(open(P + 'serp_google_2026-10-22.json'))
base.update(json.load(open(P + 'serp_google_head_2026-10-22.json')))

def page(q, n):
    for _ in range(5):
        r = requests.get('http://xmlriver.com/search_google/xml', timeout=60, params={
            'user': os.environ['XMLRIVER_USER_ID'], 'key': os.environ['XMLRIVER_API_KEY'],
            'query': q, 'loc': 2643, 'page': n})
        root = ElementTree.fromstring(r.content)
        if root.find('./response/error') is None:
            return [(doc.findtext('url') or '').strip()
                    for doc in root.findall('./response/results/grouping/group/doc')]
        time.sleep(2)
    return None

def one(q):
    urls = [r['url'] for r in base[q]['rows']]
    ok = True
    for n in (2, 3):
        got = page(q, n)
        if got is None:
            ok = False; break
        urls += [u for u in got if u and u not in urls]
    return q, {**base[q], 'rows': [{'pos': i + 1, 'url': u, 'domain': urlparse(u).netloc.removeprefix('www.')}
                                   for i, u in enumerate(urls)], 'depth_ok': ok}

with ThreadPoolExecutor(4) as ex:
    out = dict(ex.map(one, list(base)))
json.dump(out, open(P + 'serp_google_top30_2026-10-22.json', 'w'), ensure_ascii=False, indent=1)
print('done', len(out), 'incomplete', sum(not v['depth_ok'] for v in out.values()))
