"""picks_backtest.py에 쓸 과거 수급·주가를 네이버에서 받는다 (약 1분). 실행: python research/picks_fetch.py <저장할 폴더>"""
import sys,json,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path[:0]=[str(ROOT/"alerts"),str(ROOT/"api")]
import picks,naver
from concurrent.futures import ThreadPoolExecutor
t0=time.time(); base=picks.candidates(); out={}; fail=[]
def one(r):
    rows=[]; q=''
    for _ in range(10):
        for a in range(2):
            try: x=naver.get(f"https://m.stock.naver.com/api/stock/{r['code']}/trend?pageSize=60{q}"); break
            except Exception as e: x=None; time.sleep(.5)
        if x is None: fail.append(r['code']); break
        for y in x:
            v=[naver.num(y.get(k)) for k in('closePrice','foreignerPureBuyQuant','organPureBuyQuant','accumulatedTradingVolume')]
            if y.get('bizdate') and None not in v: rows.append([y['bizdate']]+v)
        if len(x)<60: break
        q='&bizdate='+x[-1]['bizdate']
    return r['code'],dict((z[0],z[1:]) for z in rows)
with ThreadPoolExecutor(10) as p:
    for c,r in p.map(one,base): out[c]=r
k={}
for pg in range(1,12):
    for y in naver.get(f"https://m.stock.naver.com/api/index/KOSPI/price?pageSize=60&page={pg}"): k[y['localTradedAt'][:10].replace('-','')]=naver.num(y['closePrice'])
json.dump({'rows':out,'kospi':k,'names':{r['code']:r['name'] for r in base}},open(sys.argv[1]+'/data.json','w'))
n=[len(v) for v in out.values()]; print(len(out),'종목',min(n),max(n),'일, 실패',len(fail),'지수',len(k),min(k),'초',round(time.time()-t0))
