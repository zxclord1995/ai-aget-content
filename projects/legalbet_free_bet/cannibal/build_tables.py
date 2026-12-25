"""Рейтинговые таблицы приветственных фрибетов из базы бонусов Legalbet (22.10.2026)."""
import json, re
P='projects/legalbet_free_bet/cannibal/'
B={d['id']:d for d in json.load(open(P+'bonuses_all.json'))}
W=[B[i] for i in json.load(open(P+'welcome_ids.json'))]
EXCLUDE={89472:'Балтбет до 25 000 ₽: депозит 0 ₽, но метка «За депозит», срок не указан — уточнить'}
def days(d):
    t=(d.get('time_to_completion') or {}).get('d'); return None if t is None else int(t)
def amt(d):
    a=d.get('amount_with_currency'); return int(re.sub(r'\D','',a)) if a else 0
def dep(d):
    v=d.get('min_deposit_amount'); return None if v is None else int(re.sub(r'\D','',v))
def odds(d):
    c=(d.get('wagering_cf_caption') or '').replace(',','.')
    lo=re.search(r'[Оо]т\s*([\d.]+)',c); hi=re.search(r'до\s*([\d.]+)',c)
    return (float(lo.group(1)) if lo else None, float(hi.group(1)) if hi else None, c)
def tdays(d):
    t=d.get('wager_time_title') or ''; m=re.search(r'(\d+)',t); return int(m.group(1)) if m else None
NAME={'Zenit':'Зенит','Leon':'Leon','Pari':'Pari'}
long=[d for d in W if d['id'] not in EXCLUDE and (days(d) is None or days(d)>=60)]
short=[d for d in W if d not in long and d['id'] not in EXCLUDE]
def best(rows,key):
    out={}
    for d in sorted(rows,key=key):
        out.setdefault(d['operator_name'],d)
    return sorted(out.values(),key=key)
fmt=lambda n:f'{n:,}'.replace(',',' ')
end=lambda d:'бессрочно' if days(d) is None else ('до 31.12.2026' if days(d)==70 else f'ещё {days(d)} дн.')
# T1 минимальный депозит (только депозитные, депозит известен и >0)
t1=best([d for d in long if not d['no_deposit'] and dep(d)],key=lambda d:(dep(d),-amt(d)))
# T2 максимальная сумма
t2=best(long,key=lambda d:-amt(d))
# T3 условия отыгрыша: срок дольше, ниже нижний кф, выше верхний; без данных — исключаем
t3=best([d for d in long if tdays(d) and odds(d)[2] not in ('','—')],key=lambda d:(-(tdays(d) or 0),(odds(d)[0] or 1.0),-(odds(d)[1] or 99)))
res={'t1':[dict(bk=NAME.get(d['operator_name'],d['operator_name']),dep=dep(d),amount=amt(d),promo=d.get('promocode'),end=end(d),id=d['id']) for d in t1],
     't2':[dict(bk=NAME.get(d['operator_name'],d['operator_name']),amount=amt(d),how='без депозита' if d['no_deposit'] else (f'депозит от {fmt(dep(d))} ₽' if dep(d) else 'депозит — см. правила'),promo=d.get('promocode'),end=end(d),id=d['id']) for d in t2],
     't3':[dict(bk=NAME.get(d['operator_name'],d['operator_name']),amount=amt(d),odds=odds(d)[2],time=d.get('wager_time_title'),end=end(d),id=d['id']) for d in t3],
     'excluded':EXCLUDE,'short':[f"{d['operator_name']} {d.get('amount_with_currency')} — осталось {days(d)} дн." for d in short],
     'no_dep_data':[f"{d['operator_name']} {d.get('amount_with_currency')}" for d in long if not d['no_deposit'] and dep(d) is None],
     'no_odds_data':[f"{d['operator_name']} {d.get('amount_with_currency')}" for d in long if odds(d)[2] in ('','—') or not tdays(d)]}
json.dump(res,open(P+'rating_tables.json','w'),ensure_ascii=False,indent=1)
for k in ('t1','t2','t3'):
    print('\n',k); [print('  ',r) for r in res[k]]
for k in ('excluded','short','no_dep_data','no_odds_data'): print(k,res[k])
