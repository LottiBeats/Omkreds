"""
test_fem_tilfaeldige_rammer.py — tilfældige rammer mod en uafhængig facitløser.

Rammer med 1-3 fag, 1-2 etager, skrå rigler, charnierer, diagonaler, stål og
træ, hel-, trapez-, del- og punktlaster i alle fire retninger. Stængerne deles
og vendes tilfældigt af skærmens egen kode, og kørslen sammenlignes med
uafhaengig_ramme.py: flytninger, reaktioner, N, V og M, og for
lastkombinationerne den værste af alle EN 1990-kombinationer, dannet her for sig.
"""
import itertools
import math
import random

import pytest

pytest.importorskip('openseespy.opensees')
import uafhaengig_ramme as ur
from test_fem_hele_kaeden import _node


def ramme(seed):
    R=random.Random(seed); nb=R.randint(1,3); ns=R.randint(1,2)
    xs=[0]; [xs.append(round(xs[-1]+R.uniform(3,7),2)) for _ in range(nb)]
    kn={};i=0;nr={}
    for et in range(ns+1):
        for j,x in enumerate(xs):
            i+=1; nr[et,j]=i
            y=0 if et==0 else et*3.2+(R.choice([0,0,R.uniform(-.5,1.2)]) if et==ns else 0)
            kn[i]=(x,round(y,2))
    charn=R.random()<.5
    foed={nr[0,j]:(1,1,1 if charn or j==0 or R.random()<.5 else 0) for j in range(nb+1)}
    st={}; k=0
    sj=R.choice(['HEA200','IPE300','140x400']); bj=R.choice(['IPE200','IPE300','140x400','100x300'])
    for et in range(ns):
        for j in range(nb+1):
            k+=1; e=(nr[et,j],nr[et+1,j]); st[k]=((*e,sj,'none',False) if R.random()<.7 else (e[1],e[0],sj,'none',False))
        for j in range(nb):
            k+=1; e=(nr[et+1,j],nr[et+1,j+1]); c=R.choice(['none','start','end','both']) if charn else 'none'
            st[k]=((*e,bj,c,False) if R.random()<.7 else (e[1],e[0],bj,c,False))
            if R.random()<.35: k+=1; st[k]=(nr[et,j],nr[et+1,j+1],'IPE200','none',True)
    L=lambda s:math.dist(kn[st[s][0]],kn[st[s][1]])
    la=[]
    for s,v in st.items():
        if v[4]: continue
        for _ in range(R.choice([0,1,1,2])):
            l=dict(stang=s,direction=R.choice(['vertical','projected','horizontal','perpendicular']),lc=R.randint(1,5)); ll=L(s)
            t=R.random()
            if t<.25: l.update(P=round(R.uniform(-20,30),2),a=round(R.uniform(.1,.9)*ll,3),direction=R.choice(['vertical','horizontal','perpendicular']))
            else:
                w=round(R.uniform(-4,10),2); l.update(w1=w,w2=w,x1=0.,x2=ll,fuld=True)
                if t<.65: 
                    a,b=sorted((R.uniform(0,.9),R.uniform(.1,1))); 
                    l.update(x1=round(a*ll,3),x2=round(max(b,a+.05)*ll,3),w2=round(R.uniform(-4,10),2),fuld=False)
                    l['x2']=min(l['x2'],math.floor(ll*1000)/1000)
            la.append(l)
    la.append(dict(knude=nr[ns,0],Fx=round(R.uniform(-15,15),1),Fy=round(R.uniform(-15,5),1),Mz=0. if any(v[3]!='none' for v in st.values()) else round(R.uniform(-8,8),1),lc=R.randint(1,5)))
    return kn,st,foed,la
def prog(kn,st,foed,la,R,lc=False):
    mat=lambda s: dict(material=ur.KVALITET.get(s,('steel','S355'))[0],section=s,grade=ur.KVALITET.get(s,('steel','S355'))[1])
    els=[dict(id=k,ni=a,nj=b,release=c,type='truss' if g else 'beam',member_id=k,**mat(s)) for k,(a,b,s,c,g) in st.items()]
    loads=[]
    for l in la:
        e={'lc':l['lc']} if lc else {}
        if 'knude' in l: loads.append(dict(type='nodal',node_id=l['knude'],Fx_kN=l['Fx'],Fy_kN=l['Fy'],Mz_kNm=l['Mz'],**e)); continue
        t=R.choice(['member','elem']); b=dict(target=t,direction=l['direction'],**e); b['member_id' if t=='member' else 'elem_id']=l['stang']
        if 'P' in l: b.update(type='point',value_kN=l['P'],a=l['a'])
        else:
            b.update(type='udl',value_kNm=l['w1'])
            if not l['fuld']: b.update(x1=l['x1'],x2=l['x2'],value_end_kNm=l['w2'])
        loads.append(b)
    dele=[]
    for k,(a,b,s,c,g) in st.items():
        if not g and R.random()<.5:
            t=R.uniform(.2,.8); (x0,y0),(x1,y1)=kn[a],kn[b]; dele.append([k,x0+(x1-x0)*t,y0+(y1-y0)*t])
    model=dict(nodes=[dict(id=i,x=x,y=y) for i,(x,y) in kn.items()],elements=els,supports=[dict(node_id=i,ux=True,uy=True,rz=bool(f[2])) for i,f in foed.items()],loads=loads)
    n=max(st)+len(dele)
    return dict(model=model,vend=[e for e in range(1,n+1) if R.random()<.35 and not (e in st and st[e][4])],**{'del':dele})


def _kald(client, m, **extra):
    r = client.post('/calc/general-frame-fem', json=dict(m, **extra))
    assert r.status_code == 200, r.text
    return r.json()['_summary']


@pytest.mark.parametrize('foerste', [0, 6, 12, 18])
def test_ét_lastsaet(client, foerste):
    froe = range(foerste, foerste + 6)
    fund = [ramme(s) for s in froe]
    ud = _node({'udfold': [prog(*f, random.Random(10**6 + s)) for s, f in zip(froe, fund)]})['udfold']
    for s, f, m in zip(froe, fund, ud):
        S = _kald(client, m)
        u, R, ds = ur.loes(*f)
        al = [p for d in ds.values() for p in d]
        um = max(max(abs(p[1]), abs(p[2])) for p in al) * 1e3
        F = max(max(abs(p[3]), abs(p[4])) for p in al)
        M = max(abs(p[5]) for p in al)
        for n in S['node_disp_table']:
            if n['id'] in u:
                assert (n['ux_mm'], n['uy_mm']) == pytest.approx(
                    [v * 1e3 for v in u[n['id']][:2]], abs=2e-3 * um + 1e-3), s
        for k, x in R.items():
            q = S['reactions'][str(k)]
            assert (q['Fx_kN'], q['Fy_kN']) == pytest.approx(x[:2], abs=2e-3 * F + 1e-3), s
            assert q['Mz_kNm'] == pytest.approx(x[2], abs=2e-3 * M + 1e-3), s
        for i, r in ((1, 'ux'), (2, 'uy')):
            assert S['flytning'][f'max_{r}_mm'] == pytest.approx(
                max(abs(p[i]) for p in al) * 1e3, abs=2e-3 * um + 1e-3), s
        mem = {e['id']: e['member_id'] for e in m['elements']}
        for k, d in ds.items():
            rk = [q for q in S['ele_force_table'] if mem[q['id']] == k]
            for i, n, sk in ((3, 'N_max_kN', F), (4, 'V_max_kN', F), (5, 'M_max_kNm', M)):
                assert max(abs(q[n]) for q in rk) == pytest.approx(
                    max(abs(p[i]) for p in d), abs=2e-3 * sk + 1e-3), (s, k, n)


LC = [dict(nr=1, navn='G', kategori='permanent'), dict(nr=2, navn='S', kategori='snow'),
      dict(nr=3, navn='V1', kategori='wind'), dict(nr=4, navn='V2', kategori='wind'),
      dict(nr=5, navn='N', kategori='imposed', nyttelastkategori='A')]
PSI0 = {2: 0.3, 3: 0.3, 4: 0.3, 5: 0.5}        # DS/EN 1990 DK NA tabel A1.1


def _kombinationer(g, q):
    """Én vind ad gangen, hver last som ledende, og hver medvirkende med og uden."""
    ud = []
    for v in (3, 4):
        for led in (2, v, 5):
            med = [t for t in (2, v, 5) if t != led]
            for n in range(3):
                for uden in itertools.combinations(med, n):
                    ud.append({1: g, led: q, **{
                        t: q * (0 if led == v and t == 2 else PSI0[t])
                        for t in med if t not in uden}})
    return ud


@pytest.mark.parametrize('foerste', [5000, 5003, 5006, 5009])
def test_lastkombinationerne(client, foerste):
    froe = range(foerste, foerste + 3)
    fund = [ramme(s) for s in froe]
    ud = _node({'udfold': [prog(*f, random.Random(s), lc=True) for s, f in zip(froe, fund)]})['udfold']
    for s, (kn, st, foed, la), m in zip(froe, fund, ud):
        S = _kald(client, m, load_cases=LC)
        # Nul-laster bliver stående, så alle tilfælde deler stængerne ens.
        nul = ('P', 'w1', 'w2', 'Fx', 'Fy', 'Mz')
        pr = {nr: ur.loes(kn, st, foed, [
            l if l['lc'] == nr else {k: 0.0 if k in nul else v for k, v in l.items()}
            for l in la])[2] for nr in range(1, 6)}
        top = lambda ko, i, k: max(
            abs(sum(c * pr[nr][k][j][i] for nr, c in f.items()))
            for f in ko for j in range(len(pr[1][k])))
        uls = [{1: 1.2}] + _kombinationer(1.0, 1.5) + _kombinationer(0.9, 1.5)
        mem = {e['id']: e['member_id'] for e in m['elements']}
        for i, n in ((3, 'N_max_kN'), (4, 'V_max_kN'), (5, 'M_max_kNm')):
            facit = {k: top(uls, i, k) for k in st}
            for k in st:
                a = max(S['envelope'][str(e)][n] for e in mem if mem[e] == k)
                assert a == pytest.approx(facit[k], abs=2e-3 * max(facit.values()) + 2e-3), (s, k, n)
        for i, r in ((1, 'ux'), (2, 'uy')):
            assert S['flytning'][f'max_{r}_mm'] == pytest.approx(
                max(top(_kombinationer(1.0, 1.0), i, k) for k in st) * 1e3, rel=2e-3, abs=2e-3), s
