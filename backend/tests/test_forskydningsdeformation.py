"""
test_forskydningsdeformation.py — bjælkerne bøjer også af forskydning.

Uden den blev nedbøjningen for lille: ca. 2 % for IPE300 over 6 m og 7 % for en
træbjælke med L/h = 15, fordi E/G er 16 i træ og 2,6 i stål.

    simpelt understøttet   w = 5qL⁴/384EI + qL²/8GA_v
    udkraget               w = PL³/3EI + PL/GA_v
    tofags                 R_B = δ₀/f, δ₀ = 5q(2L)⁴/384EI + q(2L)²/8GA_v
                                       f  = (2L)³/48EI + 2L/4GA_v

Limtræ 140x400, GL28c: E = 12,5 GPa, G = 0,65 GPa (EN 14080 tabel 4),
A_v = 5/6·b·h. IPE300: G = 81 GPa (EN 1993-1-1 §3.2.6),
A_v = t_w·(h − t_f) = 7,1·(300 − 10,7) = 2054 mm².
"""
import math

import pytest

TRAE = dict(material='timber', section='140x400', grade='GL28c')
STAAL = dict(material='steel', section='IPE300', grade='S355')
STIV = {   # EI [kNm²], GA_v [kN]
    'trae':  (12.5e6 * 0.14 * 0.4**3 / 12, 0.65e6 * 5 / 6 * 0.14 * 0.4),
    'staal': (210e6 * 8356e-8, 81e6 * 0.0071 * (0.300 - 0.0107)),
}
SNIT = {'trae': TRAE, 'staal': STAAL}
C = lambda n: dict(node_id=n, ux=True, uy=True)
R = lambda n: dict(node_id=n, uy=True)
F = lambda n: dict(node_id=n, ux=True, uy=True, rz=True)


def _kør(client, xy, els, sup, loads, **k):
    r = client.post('/calc/general-frame-fem', json=dict(
        nodes=[dict(id=i + 1, x=x, y=y) for i, (x, y) in enumerate(xy)],
        elements=[dict(id=i + 1, ni=a, nj=b, member_id=1, **s) for i, (a, b, s) in enumerate(els)],
        supports=sup, loads=loads, **k))
    assert r.status_code == 200, r.text
    return r.json()['_summary']


def _bjælke(client, xs, snit, sup, loads):
    return _kør(client, [(x, 0) for x in xs],
                [(i, i + 1, snit) for i in range(1, len(xs))], sup, loads)


Q = lambda e, v: dict(type='udl', elem_id=e, direction='vertical', value_kNm=v)


@pytest.mark.parametrize('m', SNIT)
@pytest.mark.parametrize('xs', [[0, 6], [0, 3, 6], [0, 1.1, 2.7, 6]])
def test_simpelt_understoettet(client, m, xs):
    EI, GA = STIV[m]
    s = _bjælke(client, xs, SNIT[m], [C(1), R(len(xs))], [Q(i, 5) for i in range(1, len(xs))])
    w = 5 * 5 * 6**4 / (384 * EI) + 5 * 36 / (8 * GA)
    assert s['flytning']['max_uy_mm'] == pytest.approx(w * 1e3, rel=1e-3)
    assert s['max_moment_kNm'] == pytest.approx(5 * 36 / 8, rel=1e-3)


@pytest.mark.parametrize('m', SNIT)
def test_udkraget(client, m):
    EI, GA = STIV[m]
    s = _bjælke(client, [0, 2], SNIT[m], [F(1)], [dict(type='nodal', node_id=2, Fy_kN=-8)])
    assert s['flytning']['max_uy_mm'] == pytest.approx((8 * 8 / (3 * EI) + 8 * 2 / GA) * 1e3, rel=1e-3)


@pytest.mark.parametrize('m', SNIT)
def test_tofags_reaktion_og_moment(client, m):
    EI, GA = STIV[m]
    L, q = 4.0, 10.0
    s = _bjælke(client, [0, L, 2 * L], SNIT[m], [C(1), R(2), R(3)], [Q(1, q), Q(2, q)])
    RB = ((5 * q * (2 * L)**4 / (384 * EI) + q * (2 * L)**2 / (8 * GA))
          / ((2 * L)**3 / (48 * EI) + 2 * L / (4 * GA)))
    assert s['reactions']['2']['Fy_kN'] == pytest.approx(RB, abs=0.006)
    MB = abs((2 * q * L - RB) / 2 * L - q * L**2 / 2)
    M = max(abs(r['M_j_kNm']) for r in s['ele_force_table'][:1])
    assert M == pytest.approx(MB, abs=0.02)


def test_raa_stivheder_regnes_uden(client):
    """Kendes kun E, A og I, findes intet forskydningsareal: ren bøjning."""
    s = _bjælke(client, [0, 6], dict(E_GPa=210, A_cm2=53.8, Iz_cm4=8356), [C(1), R(2)], [Q(1, 5)])
    assert s['flytning']['max_uy_mm'] == pytest.approx(5 * 5 * 6**4 / (384 * 17547.6) * 1e3, rel=1e-3)


def _opensees(xy, els, faste, last, m, n=40):
    """Samme ramme med OpenSees' ElasticTimoshenkoBeam, fint delt."""
    ops = pytest.importorskip('openseespy.opensees')
    EI, GA = STIV[m]
    E = {'trae': 12.5e6, 'staal': 210e6}[m]
    G = {'trae': 0.65e6, 'staal': 81e6}[m]
    from section_resolver import resolve_section
    A = resolve_section(*[SNIT[m][k] for k in ('material', 'section', 'grade')])['A_cm2'] * 1e-4
    ops.wipe(); ops.model('basic', '-ndm', 2, '-ndf', 3)
    for i, (x, y) in enumerate(xy):
        ops.node(i + 1, x, y)
    for k in faste:
        ops.fix(k, 1, 1, 1)
    ops.geomTransf('Linear', 1); ops.timeSeries('Linear', 1); ops.pattern('Plain', 1, 1)
    nid, eid = 100, 0
    for a, b in els:
        (xa, ya), (xb, yb) = xy[a - 1], xy[b - 1]
        L = math.hypot(xb - xa, yb - ya); q = last.get((a, b), 0.0)
        forrige = a
        for i in range(1, n + 1):
            if i < n:
                nid += 1; ops.node(nid, xa + (xb - xa) * i / n, ya + (yb - ya) * i / n); nu = nid
            else:
                nu = b
            eid += 1
            ops.element('ElasticTimoshenkoBeam', eid, forrige, nu, E, G, A, EI / E, GA / G, 1)
            if q:   # lodret last som knudelaster på den fine deling
                for k in (forrige, nu):
                    ops.load(k, 0.0, -q * L / n / 2, 0.0)
            forrige = nu
    for i, (k, H) in enumerate(last.get('H', {}).items()):
        ops.load(k, H, 0.0, 0.0)
    ops.system('BandGeneral'); ops.numberer('RCM'); ops.constraints('Plain')
    ops.integrator('LoadControl', 1.0); ops.algorithm('Linear'); ops.analysis('Static')
    assert ops.analyze(1) == 0
    ops.reactions()
    return ({k: ops.nodeDisp(k) for k in range(1, len(xy) + 1)},
            {k: ops.nodeReaction(k) for k in faste})


@pytest.mark.parametrize('m', SNIT)
def test_indspaendt_skraa_ramme_mod_opensees(client, m):
    """Indspændte fødder, skrå rigel, lodret last på den og vandret kraft i hjørnet."""
    xy = [(0, 0), (0, 3), (5, 4), (5, 0)]
    els = [(1, 2), (2, 3), (3, 4)]
    s = _kør(client, xy, [(a, b, SNIT[m]) for a, b in els], [F(1), F(4)],
             [Q(2, 12), dict(type='nodal', node_id=2, Fx_kN=15)])
    u, r = _opensees(xy, els, (1, 4), {(2, 3): 12.0, 'H': {2: 15.0}}, m)
    for n in s['node_disp_table']:
        assert n['ux_mm'] == pytest.approx(u[n['id']][0] * 1e3, rel=2e-3, abs=2e-3)
        assert n['uy_mm'] == pytest.approx(u[n['id']][1] * 1e3, rel=2e-3, abs=2e-3)
    for k in (1, 4):
        for felt, v in zip(('Fx_kN', 'Fy_kN', 'Mz_kNm'), r[k]):
            assert s['reactions'][str(k)][felt] == pytest.approx(v, rel=2e-3, abs=0.02)
