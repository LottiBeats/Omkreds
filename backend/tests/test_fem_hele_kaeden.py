"""
test_fem_hele_kaeden.py — fra lasten på skærmen til tallet i rapporten.

Ni konstruktioner med kendt løsning regnes ad den vej, programmet selv bruger:
skærmens kode (frontend/src/components/fem) deler og vender stængerne og folder
lasterne ud, /calc/general-frame-fem regner, og resultatet, kurverne på skærmen
og PDF'en holdes mod den lukkede formel og mod PyNite.

Hver konstruktion regnes som tegnet, delt, tegnet modsat og begge dele, med
lasten på leddet og på elementet. Alle udgaver skal give det samme.

EI = 210e6·8356e-8 = 17 547,6 kNm² (IPE300-inerti). A er sat højt, så de lukkede
formler, der ser bort fra aksial forkortelse, kan bruges direkte.
"""
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

if not shutil.which('node'):
    pytest.skip('node findes ikke', allow_module_level=True)

E, A, I = 210.0, 50000.0, 8356.0
EI = E * 1e6 * I * 1e-8


def _node(ind):
    r = subprocess.run(['node', str(Path(__file__).with_name('fem_kaede.mjs'))],
                       input=json.dumps(ind), capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _model(xy, stænger, sup, loads):
    """stænger: [(ni, nj, release)], ét led pr. stang."""
    return dict(
        nodes=[dict(id=i + 1, x=x, y=y) for i, (x, y) in enumerate(xy)],
        elements=[dict(id=i + 1, ni=a, nj=b, member_id=i + 1, type='beam', release=r,
                       E_GPa=E, A_cm2=A, Iz_cm4=I) for i, (a, b, r) in enumerate(stænger)],
        supports=sup, loads=loads)


C = lambda n: dict(node_id=n, ux=True, uy=True)
R = lambda n: dict(node_id=n, uy=True)
F = lambda n: dict(node_id=n, ux=True, uy=True, rz=True)
Q = lambda e, v, d='vertical', **k: dict(type='udl', target='member', member_id=e, elem_id=e,
                                         direction=d, value_kNm=v, **k)
P = lambda e, v, a, d='vertical': dict(type='point', target='member', member_id=e, elem_id=e,
                                       direction=d, value_kN=v, a=a)

L1, w = 8.0, 6.0
h, B = 4.0, 6.0
c5, s5 = 0.8, 0.6                       # spær 3-4-5: 6,4 m vandret, 4,8 m lodret
# Portal med charnierfødder og vandret w på den ene søjle: overtallig H i den
# modsatte fod, k = h/B med ens inerti: H = w·h·(5k + 6)/(8·(2k + 3)).
_k = h / B
_H = w * h * (5 * _k + 6) / (8 * (2 * _k + 3))
# Trekantlast: V = 0 ved x = L/√3; M = wL²/(9√3); u = 0,006522·wL⁴/EI.
# Gerber: fag 6 m, charnier 1,5 m ude, indhængt fag 4,5 m.
_g, _u, _i = 6.0, 1.5, 4.5
_MB = w * _i / 2 * _u + w * _u**2 / 2

# navn: (model, |M|max, |V|max, δ [mm] eller None, delepunkter)
SAGER = {
    'simpelt understoettet': (
        _model([(0, 0), (L1, 0)], [(1, 2, 'none')], [C(1), R(2)], [Q(1, w)]),
        w * L1**2 / 8, w * L1 / 2, 5 * w * L1**4 / (384 * EI) * 1e3,
        [(1, 3, 0)]),
    'udkraget': (
        _model([(0, 0), (3, 0)], [(1, 2, 'none')], [F(1)], [P(1, 10, 3)]),
        30, 10, 10 * 27 / (3 * EI) * 1e3, [(1, 1.3, 0)]),
    'tofags': (
        _model([(0, 0), (5, 0), (10, 0)], [(1, 2, 'none'), (2, 3, 'none')],
               [C(1), R(2), R(3)], [Q(1, w), Q(2, w)]),
        w * 25 / 8, 5 * w * 5 / 8, w * 5**4 / (184.6 * EI) * 1e3, [(1, 2, 0), (2, 8, 0)]),
    'punktlast': (
        _model([(0, 0), (L1, 0)], [(1, 2, 'none')], [C(1), R(2)], [P(1, 20, 3)]),
        20 * 3 * 5 / 8, 20 * 5 / 8,
        20 * 3 * (L1**2 - 9)**1.5 / (9 * math.sqrt(3) * L1 * EI) * 1e3, [(1, 3.7, 0)]),
    'dellast': (   # last på de første 3 m: R = w·3·6,5/8, M = R²/(2w)
        _model([(0, 0), (L1, 0)], [(1, 2, 'none')], [C(1), R(2)], [Q(1, w, x1=0, x2=3)]),
        (w * 3 * 6.5 / 8)**2 / (2 * w), w * 3 * 6.5 / 8, None, [(1, 1.7, 0)]),
    'trekantlast': (
        _model([(0, 0), (L1, 0)], [(1, 2, 'none')], [C(1), R(2)], [Q(1, 0, value_end_kNm=w)]),
        w * L1**2 / (9 * math.sqrt(3)), w * L1 / 3, 0.0065222 * w * L1**4 / EI * 1e3,
        [(1, 3, 0)]),
    'portal med vind': (
        _model([(0, 0), (0, h), (B, h), (B, 0)],
               [(1, 2, 'none'), (2, 3, 'none'), (3, 4, 'none')], [C(1), C(4)],
               [Q(1, w, 'horizontal')]),
        # Windward-foden: H1 = wh − H; søjlens største M = H1²/2w eller hjørnet H·h
        max((w * h - _H)**2 / (2 * w), _H * h), w * h - _H, None,
        [(1, 0, 1.5), (2, 2, h), (3, B, 1)]),
    'skraat spaer': (  # lodret last pr. m bjælke: w·cosα på tværs over 8 m
        _model([(0, 0), (L1 * c5, L1 * s5)], [(1, 2, 'none')], [C(1), R(2)], [Q(1, w)]),
        w * c5 * L1**2 / 8, w * c5 * L1 / 2, None, [(1, 3 * c5, 3 * s5)]),
    'charnier (gerber)': (
        _model([(0, 0), (_g, 0), (_g + _u, 0), (_g + _u + _i, 0)],
               [(1, 2, 'none'), (2, 3, 'end'), (3, 4, 'none')], [C(1), R(2), R(4)],
               [Q(1, w), Q(2, w), Q(3, w)]),
        max(_MB, (w * _g / 2 - _MB / _g)**2 / (2 * w)), w * _g / 2 + _MB / _g, None,
        [(1, 2, 0), (3, 9, 0)]),
}
UDGAVER = ('tegnet', 'delt', 'vendt', 'delt+vendt', 'elementlast delt')


def _udgave(model, delepunkter, u):
    m = json.loads(json.dumps(model))
    if u.startswith('elementlast'):
        for l in m['loads']:
            l['target'] = 'elem'
            l.pop('member_id')
    vend = [e['id'] for e in m['elements']] if 'vendt' in u else []
    if u == 'delt+vendt':
        vend = [e['id'] for e in m['elements']][::2] + [len(m['elements']) + 1]
    return dict(model=m, vend=vend, **{'del': delepunkter if 'delt' in u else []})


@pytest.fixture(scope='module')
def kørt():
    from fastapi.testclient import TestClient
    import main
    client = TestClient(main.app)
    nøgler = [(n, u) for n in SAGER for u in UDGAVER]
    modeller = _node({'udfold': [_udgave(SAGER[n][0], SAGER[n][4], u) for n, u in nøgler]})['udfold']
    svar = {}
    for k, m in zip(nøgler, modeller):
        r = client.post('/calc/general-frame-fem', json=dict(title='K', **m))
        assert r.status_code == 200, (k, r.text)
        svar[k] = dict(model=m, svar=r.json())
    kurver = _node({'kurver': [dict(nodes=v['model']['nodes'], elements=v['model']['elements'],
                                    state=v['svar']['_summary']['diagram_state'])
                               for v in svar.values()]})['kurver']
    for v, k in zip(svar.values(), kurver):
        v['kurver'] = k
    return svar


ALLE = [(n, u) for n in SAGER for u in UDGAVER]


def _top(s, k, enhed):
    return max(r[f'{k}_max_{enhed}'] for r in s['ele_force_table'])


@pytest.mark.parametrize('navn,udgave', ALLE)
def test_lukket_formel(kørt, navn, udgave):
    _, M, V, u, _ = SAGER[navn]
    s = kørt[navn, udgave]['svar']['_summary']
    assert abs(_top(s, 'M', 'kNm')) == pytest.approx(M, rel=2e-3)
    assert abs(_top(s, 'V', 'kN')) == pytest.approx(V, rel=2e-3)
    if u is not None:
        assert s['flytning']['max_uy_mm'] == pytest.approx(u, rel=2e-3)


@pytest.mark.parametrize('navn,udgave', ALLE)
def test_kurverne_paa_skaermen_har_tabellens_maksimum(kørt, navn, udgave):
    v = kørt[navn, udgave]
    s = v['svar']['_summary']
    assert v['kurver']['M'] == pytest.approx(abs(_top(s, 'M', 'kNm')), rel=1e-3, abs=0.01)
    assert v['kurver']['V'] == pytest.approx(abs(_top(s, 'V', 'kN')), rel=1e-3, abs=0.01)


@pytest.mark.parametrize('navn,udgave', ALLE)
def test_pynite(kørt, navn, udgave):
    pytest.importorskip('Pynite')
    import fem_pynite
    import main
    from general_frame_fem import stoerste_flytninger
    m = kørt[navn, udgave]['model']
    d = main.GenFrameFemInput(**m).model_dump()
    r = fem_pynite.solve(d['nodes'], d['elements'], d['supports'], d['loads'], None)
    s = kørt[navn, udgave]['svar']['_summary']
    f = stoerste_flytninger(d['nodes'], d['elements'], r['ele_forces'], r.get('ele_segs'),
                            r['node_disps'])
    assert s['flytning']['max_ux_mm'] == pytest.approx(abs(f['ux']['v']) * 1e3, rel=2e-3, abs=2e-3)
    assert s['flytning']['max_uy_mm'] == pytest.approx(abs(f['uy']['v']) * 1e3, rel=2e-3, abs=2e-3)
    for rad in s['ele_force_table']:
        for felt, v in zip(('N_i_kN', 'V_i_kN', 'M_i_kNm', 'N_j_kN', 'V_j_kN', 'M_j_kNm'),
                           r['ele_forces'][rad['id']]):
            assert abs(rad[felt]) == pytest.approx(abs(v), rel=2e-3, abs=0.02), felt


@pytest.mark.parametrize('navn', SAGER)
def test_deling_og_retning_aendrer_intet(kørt, navn):
    ref = kørt[navn, 'tegnet']['svar']['_summary']
    for u in UDGAVER[1:]:
        s = kørt[navn, u]['svar']['_summary']
        for k in ('max_ux_mm', 'max_uy_mm'):
            assert s['flytning'][k] == pytest.approx(ref['flytning'][k], rel=2e-3, abs=2e-3), (u, k)
        for k, e in (('M', 'kNm'), ('V', 'kN'), ('N', 'kN')):
            assert abs(_top(s, k, e)) == pytest.approx(abs(_top(ref, k, e)), rel=1e-3, abs=0.01), (u, k)


@pytest.mark.parametrize('navn', SAGER)
def test_pdf_viser_de_samme_tal(kørt, navn):
    fitz = pytest.importorskip('pymupdf')
    from pdf_builder import build_pdf_simpel
    svar = kørt[navn, 'delt+vendt']['svar']
    s = svar['_summary']
    pdf = build_pdf_simpel([{'id': 1, 'type': 'general_frame_fem',
                             'data': {'title': 'K', **svar}}], titel='T')
    tekst = re.sub(r'\s+', ' ', ' '.join(p.get_text() for p in fitz.open(stream=pdf, filetype='pdf')))
    for v in (abs(_top(s, 'M', 'kNm')), abs(_top(s, 'V', 'kN')), s['flytning']['max_uy_mm']):
        assert f'{v:.2f}'.replace('.', ',') in tekst, v
