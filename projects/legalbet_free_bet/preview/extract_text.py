"""Видимый текст контента free-bet (серверный HTML) для сравнения версий."""
import re, sys
from bs4 import BeautifulSoup

def extract(path):
    s = open(path, encoding='utf-8').read()
    s = s[:s.find('<script type="application/json" id="sx-vue-data">')]
    soup = BeautifulSoup(s, 'lxml')
    for t in soup(['script', 'style', 'noscript', 'svg']): t.decompose()
    for t in soup.select('.toc, nav.breadcrumbs, .breadcrumbs'): t.decompose()
    out = []
    h1 = soup.find('h1')
    if h1: out.append('# ' + h1.get_text(' ', strip=True))
    for t in soup.select('.bonus-card, .widget-book-bonus, .filter, .filter__wrap, .sx-rev, .card, .bonus-cards-set, .bonus-cards'): t.decompose()
    body = soup
    for el in body.find_all(['h2', 'h3', 'p', 'li', 'tr']):
        if el.name in ('p', 'li') and el.find_parent(['tr', 'li']) and el.name != 'li': continue
        if el.name == 'li' and el.find_parent('li'): continue
        if el.name == 'tr':
            cells = [c.get_text(' ', strip=True) for c in el.find_all(['td', 'th'], recursive=False)]
            cells = [c for c in cells if c]
            if cells: out.append('| ' + ' | '.join(cells) + ' |')
            continue
        t = re.sub(r'\s+', ' ', el.get_text(' ', strip=True))
        if not t or t.startswith('#'): continue
        if el.name == 'h2': out.append('\n## ' + t)
        elif el.name == 'h3': out.append('\n### ' + t)
        elif el.name == 'li': out.append('- ' + t)
        else: out.append(t)
    return '\n'.join(out) + '\n'

for src, dst in [('free-bet_content_original.html', 'free-bet_text_ДО.md'), ('free-bet_content_edited.html', 'free-bet_text_ПОСЛЕ.md')]:
    open(dst, 'w', encoding='utf-8').write(extract(src))
    print(dst, len(open(dst, encoding='utf-8').read().split()), 'слов')
