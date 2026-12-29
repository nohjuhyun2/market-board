"""수급·추세 규칙 9개를 앞뒤 기간으로 나눠 시험한다. 실행: python research/picks_backtest.py <data.json이 있는 폴더>
지금 시총 1조 원 이상인 종목만 쓰므로 살아남은 회사에 유리하게 치우친다. 수수료·세금은 넣지 않는다."""
import json,sys
from statistics import mean,pstdev
D=json.load(open(sys.argv[1]+'/data.json')); K=D['kospi']; days=sorted(K); ix={d:i for i,d in enumerate(days)}; N=len(days)
S={}
for c,r in D['rows'].items():
    P=[None]*N;F=[0]*N;O=[0]*N;V=[0]*N
    for d,(p,f,o,v) in r.items():
        if d in ix and p>0: i=ix[d];P[i],F[i],O[i],V[i]=p,f,o,v
    raw=P[:]; nx=None; fac=1
    for i in range(N-1,-1,-1):       # 분할·병합 보정: 하루 ±31%를 넘으면 비율로 맞춘다
        if raw[i] is None: continue
        if nx is not None and not .69<nx/raw[i]<1.31: fac*=nx/raw[i]
        nx=raw[i]; P[i]=raw[i]*fac
    S[c]=(P,F,O,V,raw)
def feat(c,i):
    P,F,O,V,raw=S[c]
    if i<130 or any(P[j] is None for j in(i,i-1,i-5,i-20,i-60,i-120)) or None in P[i-19:i+1]: return None
    v5=sum(V[i-4:i+1]); v20=sum(V[i-19:i+1])
    if v5<=0 or v20<=0 or sum(V[j]*(raw[j] or 0) for j in range(i-4,i+1))/5<1e10: return None
    f5,o5=F[i-4:i+1],O[i-4:i+1]; q=[p for p in P[i-119:i+1] if p]; r=[P[j]/P[j-1]-1 for j in range(i-18,i+1)]
    return dict(both5=sum(f5)>0 and sum(o5)>0 and sum(x>0 for x in f5)>=3 and sum(x>0 for x in o5)>=3,s5=(sum(f5)+sum(o5))/v5*100,
      f20=sum(F[i-19:i+1])/v20*100,o20=sum(O[i-19:i+1])/v20*100,day=P[i]/P[i-1]-1,run=P[i]/P[i-5]-1,r20=P[i]/P[i-20]-1,r60=P[i]/P[i-60]-1,
      mom=P[i-20]/P[i-120]-1,ma20=P[i]/mean(P[i-19:i+1])-1,ma120=P[i]/mean(q)-1,hi=P[i]/max(q)-1,vol=pstdev(r))
calm=lambda x:x['day']<.05 and x['run']<.10
R={'A 지금 규칙(5일 동반매수)':(lambda x:x['both5'] and x['s5']>=3 and calm(x),lambda x:x['s5']),
'B 20일 동반매수':(lambda x:x['f20']>0 and x['o20']>0 and calm(x),lambda x:x['f20']+x['o20']),
'C 지금 규칙+120일선 위':(lambda x:x['both5'] and x['s5']>=3 and calm(x) and x['ma120']>0,lambda x:x['s5']),
'D 20일 동반매수+120일선 위':(lambda x:x['f20']>0 and x['o20']>0 and calm(x) and x['ma120']>0,lambda x:x['f20']+x['o20']),
'E 6개월 강세(수급 안 봄)':(lambda x:calm(x),lambda x:x['mom']),
'F 6개월 강세+20일 동반매수':(lambda x:x['f20']>0 and x['o20']>0 and calm(x),lambda x:x['mom']),
'G 오름세 중 눌림+동반매수':(lambda x:x['f20']>0 and x['o20']>0 and x['ma120']>0 and x['ma20']<0,lambda x:x['f20']+x['o20']),
'H 덜 출렁이는 종목':(lambda x:calm(x),lambda x:-x['vol']),
'I 외국인·기관이 판 종목':(lambda x:x['f20']<0 and x['o20']<0,lambda x:-(x['f20']+x['o20']))}
lo=131; feats={i:{c:f for c in S for f in[feat(c,i)] if f} for i in range(lo,N-21)}
def fwd(c,i,h):
    P=S[c][0]; return P[i+1+h]/P[i+1]-1 if i+1+h<N and P[i+1] and P[i+1+h] else None
def run(h,a,b,rule):
    ok,key=rule; ek=[];eu=[];w=0;cnt=[]
    for i in range(a,b):
        if i+1+h>=N: break
        U=[y for c in feats[i] for y in[fwd(c,i,h)] if y is not None]
        xs=[y for c in sorted((c for c,x in feats[i].items() if ok(x)),key=lambda c:-key(feats[i][c]))[:5] for y in[fwd(c,i,h)] if y is not None]
        cnt.append(len(xs))
        if len(xs)<3: continue
        m=mean(xs); ek.append(m-(K[days[i+1+h]]/K[days[i+1]]-1)); eu.append(m-mean(U))
    return (mean(ek)*100,mean(eu)*100,sum(e>0 for e in eu)/len(eu)*100,len(eu)) if eu else None
mid=(lo+N-21)//2; print('기간',days[lo],days[mid],days[N-1],'평균 후보',round(mean(len(v) for v in feats.values())))
for h in(20,60):
    print(f'--- {h}거래일 뒤: 코스피 대비%p / 같은 종목군 평균 대비%p / 종목군 이긴 날%')
    for n,r in R.items():
        o=[]
        for a,b in((lo,mid),(mid,N-21)):
            z=run(h,a,b,r); o.append('%+6.1f %+6.1f %4.0f%% (%d일)'%z if z else '-')
        print(n,'| 앞',o[0],'| 뒤',o[1])
