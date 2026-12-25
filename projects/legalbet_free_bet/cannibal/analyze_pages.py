import sys,glob,re,json,os
sys.path.insert(0,'.')
from bs4 import BeautifulSoup
from agents.block_a.content_extractor import smart_extract
D='projects/legalbet_free_bet/cannibal/pages/'
KEY={'за регистрацию':r'за регистрац|при регистрац','с фрибетом':r'с фрибет','где дают':r'где (дают|есть|можно получить|взять)','без депозита':r'без депозит|бездеп','за депозит':r'за (депозит|пополнен)','фрибет*':r'фрибет'}
out={}
for f in sorted(glob.glob(D+'*.html')):
  html=open(f,encoding='utf-8',errors='ignore').read(); s=BeautifulSoup(html,'lxml')
  slug='/'+os.path.basename(f)[:-5].replace('_','/')+'/'
  can=s.find('link',rel='canonical'); rob=s.find('meta',attrs={'name':'robots'})
  d=s.find('meta',attrs={'name':'description'})
  main=s.select_one('main.site-content') or s.select_one('main') or s
  text=smart_extract(html).text.lower(); w=len(text.split())
  links={}
  for a in main.find_all('a',href=True):
    h=a['href'].split('#')[0].split('?')[0].replace('https://legalbet.ru','')
    if h.startswith('/bonus/sets/free') or h.startswith('/bonus/sets/bonus-bez') or 'fribet' in h:
      links.setdefault(h,[]).append(a.get_text(' ',strip=True)[:60])
  out[slug]={'title':s.title.get_text(strip=True) if s.title else '','desc':d.get('content') if d else '',
    'h1':[h.get_text(' ',strip=True) for h in main.find_all('h1')],'h2':[h.get_text(' ',strip=True) for h in main.find_all('h2')],
    'canonical':can.get('href') if can else None,'robots':rob.get('content') if rob else None,'words':w,
    'key_per1k':{k:round(len(re.findall(v,text))/max(w,1)*1000,1) for k,v in KEY.items()},
    'links':{k:v for k,v in links.items()}}
json.dump(out,open('projects/legalbet_free_bet/cannibal/pages_analysis.json','w'),ensure_ascii=False,indent=1)
for k,v in out.items():
  print(f"\n#### {k}  words={v['words']} canon={v['canonical']} robots={v['robots']}")
  print(' T:',v['title']); print(' D:',(v['desc'] or '')[:200]); print(' H1:',v['h1'])
  print(' H2:',' | '.join(x[:60] for x in v['h2'][:30]))
  print(' keys/1k:',v['key_per1k'])
  fb={h:a for h,a in v['links'].items() if h=='/bonus/sets/free-bet/'}
  print(' links->free-bet:',fb.get('/bonus/sets/free-bet/',[])[:8])
