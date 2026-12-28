"""
test_gunstig_variabel.py — en gunstig variabel last skal ikke hjælpe.

EN 1990 tabel A1.2: variable laster har γ_Q = 0, når de er gunstige. Før var de
medvirkende altid med, så vindsug på 0,3·1,5·V blev trukket fra sneen.

Simpelt understøttet, L = 6 m, L²/8 = 4,5. G = 2, sne S = 4, vindsug V = −6 kN/m:
    med vind  1,0·2 + 1,5·4 − 0,45·6 = 5,3 kN/m → 23,85 kNm
    uden      1,0·2 + 1,5·4          = 8,0 kN/m → 36,00 kNm
"""
import pytest

from frame_load_cases import kombinationer_af_tilfaelde, sls_saet
from stanglaster import ekstremer, snitkraefter

LC = [dict(nr=1, navn='G', kategori='permanent'), dict(nr=2, navn='S', kategori='snow'),
      dict(nr=3, navn='V', kategori='wind')]
UDL = lambda v, lc: dict(type='udl', elem_id=1, direction='vertical', value_kNm=v, lc=lc)
LAST = [UDL(2, 1), UDL(4, 2), UDL(-6, 3)]
STAAL = dict(E_GPa=210, A_cm2=53.8, Iz_cm4=8356)


def _s(client, lc=LC, last=LAST):
    r = client.post('/calc/general-frame-fem', json=dict(
        nodes=[dict(id=1, x=0, y=0), dict(id=2, x=6, y=0)],
        elements=[dict(id=1, ni=1, nj=2, member_id=1, **STAAL)],
        supports=[dict(node_id=1, ux=True, uy=True), dict(node_id=2, uy=True)],
        loads=last, load_cases=lc, kmod_varianter=False))
    assert r.status_code == 200, r.text
    return r.json()['_summary']


def test_sneen_faar_ikke_hjaelp_af_vindsuget(client):
    assert _s(client)['envelope']['1']['M_max_kNm'] == pytest.approx(36.0, abs=0.01)


def test_heller_ikke_i_anvendelsen(client):
    """w af 2 + 4 = 6 kN/m, ikke 6 − 0,3·6 = 4,2: 5·6·6⁴/384EI = 5,77 mm."""
    s = _s(client)
    w = 5 * 6 * 6**4 / (384 * 17547.6) * 1e3
    assert s['flytning']['max_uy_mm'] == pytest.approx(w, rel=2e-3)
    assert s['sls']['w_inst_mm'] == pytest.approx(w, rel=2e-3)


def test_loeftet_uden_nyttelast(client):
    """Vind leder: 0,9·2 − 1,5·6 = −7,2 kN/m → 32,4 kNm, uden 0,75·N til hjælp."""
    lc = [LC[0], LC[2], dict(nr=4, navn='N', kategori='imposed', nyttelastkategori='A')]
    s = _s(client, lc, [UDL(2, 1), UDL(-6, 3), UDL(3, 4)])
    assert s['envelope']['1']['M_max_kNm'] == pytest.approx(32.4, abs=0.01)


def test_ingen_kombination_regnes_to_gange():
    k = kombinationer_af_tilfaelde(LC, LAST, kmod_varianter=True, anvendelse=True,
                                   gunstig_variabel=True)
    n = [(x.get('situation'), tuple(sorted((a, f) for a, f in x['factor_table'].items() if f)))
         for x in k]
    assert len(n) == len(set(n))


def test_sne_er_nul_under_ledende_vind_ogsaa_i_anvendelsen():
    """DS/EN 1990 DK NA tabel A1.1: ψ₀ = 0 for sne, når vinden er dominerende."""
    k = kombinationer_af_tilfaelde(LC, LAST, anvendelse=True)
    v = [x for x in k if x['name'].startswith('SLS kar. (V leder)')]
    assert v and all(x['factor_table'].get('S', 0) == 0 for x in v)


def test_normalkraftens_toppunkt_inde_paa_stangen():
    """
    Last langs stangen fra +6 til −6 kN/m over 4 m, N_i = 0. N(x) = −∫w dx topper,
    hvor w = 0: x = 2 m, |N| = 6·2/2 = 6 kN. I enderne er N = 0.
    """
    pl, sx = [0.0, 0.0, 0.0], [(6.0, -6.0, 0.0, 4.0)]
    e = ekstremer(pl, 4.0, [], sx)
    assert abs(e['N_kN']) == pytest.approx(6.0) and e['x_N_m'] == pytest.approx(2.0)
    assert e['N_kN'] == pytest.approx(snitkraefter(pl, 2.0, [], sx, 4.0)[0])


def test_straekningen_mellem_knuderne_taelles_med(client):
    """
    Vandret last p = 100 kN/m langs en stang fastholdt i begge ender, L = 6 m,
    EA = 210e6·53,8e-4 = 1129800 kN: u_midt = p·L²/8EA = 0,398 mm. Begge knuder
    står stille, så før blev der svaret 0.
    """
    r = client.post('/calc/general-frame-fem', json=dict(
        nodes=[dict(id=1, x=0, y=0), dict(id=2, x=6, y=0)],
        elements=[dict(id=1, ni=1, nj=2, **STAAL)],
        supports=[dict(node_id=n, ux=True, uy=True, rz=True) for n in (1, 2)],
        loads=[dict(type='udl', elem_id=1, direction='horizontal', value_kNm=100)]))
    f = r.json()['_summary']['flytning']
    assert f['max_ux_mm'] == pytest.approx(100 * 36 / 8 / 1129800 * 1e3, abs=1e-3)
    assert f['max_ux_x_m'] == pytest.approx(3.0, abs=0.05)


def test_mange_samtidige_laster_afvises_i_stedet_for_at_haenge():
    lc = [dict(nr=i, navn=f'N{i}', kategori='imposed', gruppe=f'g{i}') for i in range(1, 11)]
    with pytest.raises(ValueError, match='grupper'):
        kombinationer_af_tilfaelde(lc, [UDL(1, i) for i in range(1, 11)], gunstig_variabel=True)


@pytest.mark.parametrize('kat, psi0, varighed', [('E', 0.6, 'long'), ('A', 0.3, 'medium')])
def test_lagerlast_som_dominerende(kat, psi0, varighed):
    """
    DS/EN 1990 DK NA tabel A1.1: ψ₀ = 0,6 for sne og vind, når nyttelast i
    kategori E er dominerende, ellers 0,3. EN 1995-1-1 tabel 2.2: lager er
    langtidslast, bolig mellemlang. Lastmodulet (load_combo) har de samme tal.
    """
    from load_combo import _DURATION_MAP, _psi0
    lc = [*LC, dict(nr=5, navn='N', kategori='imposed', nyttelastkategori=kat)]
    last = [*LAST, UDL(5, 5)]
    k = kombinationer_af_tilfaelde(lc, last, anvendelse=True, gunstig_variabel=True)
    uls = next(x for x in k if x['name'].startswith('6.10b (N leder)'))
    assert uls['factor_table']['S'] == uls['factor_table']['V'] == pytest.approx(1.5 * psi0)
    sls = next(x for x in k if x['name'].startswith('SLS kar. (N leder)'))
    assert sls['factor_table']['S'] == pytest.approx(psi0)
    alene = next(x for x in k if x['aktive'] == ['N'] and x['name'].startswith('6.10b ('))
    assert alene['governing_duration'] == varighed
    assert _psi0('S', kat) == _psi0('W', kat) == psi0 and _DURATION_MAP[kat] == varighed
    faktorer = {s['navn'] for s in sls_saet(lc, last)[1]}
    assert f'G + {psi0:.1f}·S + {psi0:.1f}·V + N' in faktorer
