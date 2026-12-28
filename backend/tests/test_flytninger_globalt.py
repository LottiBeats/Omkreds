"""
test_flytninger_globalt.py — δ_x og δ_y er globale komposanter.

Fejlen
------
summarise() overskrev den lodrette flytning med flytningen vinkelret på
stangen. På en søjle er vinkelret = vandret, så en portalramme med vandret last
fik sin sideflytning vist som lodret nedbøjning.

Håndberegningerne står ved hver test.
"""
import math

import pytest

import general_frame_fem as gf

E, A, I = 210.0, 53.8, 8356.0
EI = E * 1e6 * I * 1e-8            # kNm2
EA = E * 1e6 * A * 1e-4            # kN
STAV = dict(type='beam', release='none', E_GPa=E, A_cm2=A, Iz_cm4=I)


def _kør(nodes, elements, supports, loads):
    r = gf.solve(nodes, elements, supports, loads)
    return gf.summarise(nodes, elements, r['node_disps'], r['node_reactions'],
                        r['ele_forces'], supports, loads, r['ele_extremes'],
                        ele_segs=r['ele_segs'])


def _n(*xy):
    return [{'id': i + 1, 'x': x, 'y': y} for i, (x, y) in enumerate(xy)]


FAST = lambda n: dict(node_id=n, ux=True, uy=True, rz=True)
CH = lambda n: dict(node_id=n, ux=True, uy=True, rz=False)
RU = lambda n: dict(node_id=n, ux=False, uy=True, rz=False)


def test_portalramme_med_vandret_last_har_naesten_ingen_lodret_flytning():
    """
    Indspændt portalramme, h = 4 m, L = 6 m, ens profiler, H = 10 kN i hjørnet.

    Riglen bøjer i S-form med hjørnemomentet M i begge ender og nul på midten:
        M(x) = M·(1 − 2x/L)
        EI·v = M·(x²/2 − x³/(3L) − xL/6),  størst ved x = L/2·(1 ± 1/√3)
        |v|max = √3/108 · M·L²/EI  (x = 0,2113·L: 0,02232 − 0,00315 − 0,03522 = −0,01604)
    Dertil kommer kun søjlernes aksiale forlængelse i hjørnerne.
    """
    nodes = _n((0, 0), (0, 4), (6, 4), (6, 0))
    els = [dict(id=1, ni=1, nj=2, **STAV), dict(id=2, ni=2, nj=3, **STAV),
           dict(id=3, ni=3, nj=4, **STAV)]
    sup = [FAST(1), FAST(4)]
    ld = [{'type': 'nodal', 'node_id': 2, 'Fx_kN': 10.0}]
    r = gf.solve(nodes, els, sup, ld)
    s = _kør(nodes, els, sup, ld)

    ux = max(abs(v[0]) for v in r['node_disps'].values()) * 1e3
    # Søjlen har ingen last på sig, og toppen flytter sig mest.
    assert s['max_ux_mm'] == pytest.approx(ux, abs=1e-3)

    M = abs(r['ele_forces'][2][2])
    v_rigel = M * 36 * math.sqrt(3) / (108 * EI) * 1e3
    v_knude = abs(r['node_disps'][2][1]) * 1e3
    assert s['max_uy_mm'] == pytest.approx(v_rigel, abs=v_knude + 1e-3)
    assert s['max_uy_mm'] < 0.2 * s['max_ux_mm']


def test_udkraget_soejle_har_ingen_lodret_flytning():
    """
    Udkraget søjle med vandret kraft i toppen: δ_x = P·h³/(3EI) og δ_y = 0.
    Før blev hele δ_x vist som δ_y.
    """
    s = _kør(_n((0, 0), (0, 4)), [dict(id=1, ni=1, nj=2, **STAV)], [FAST(1)],
             [{'type': 'nodal', 'node_id': 2, 'Fx_kN': 5.0}])
    assert s['max_ux_mm'] == pytest.approx(5 * 64 / (3 * EI) * 1e3, rel=1e-3)
    assert s['max_uy_mm'] == pytest.approx(0.0, abs=1e-6)


def test_vandret_udboejning_midt_paa_en_soejle_taeller_i_ux():
    """
    Søjle med charnier/rulle i enderne og vandret linjelast: knuderne står
    stille, og udbøjningen 5wL⁴/384EI ligger midt på. Før stod den som δ_y,
    og δ_x var 0.
    """
    w, L = 3.0, 5.0
    s = _kør(_n((0, 0), (0, L)), [dict(id=7, ni=1, nj=2, **STAV)],
             [CH(1), dict(node_id=2, ux=True, uy=False, rz=False)],
             [{'type': 'udl', 'elem_id': 7, 'direction': 'horizontal', 'value_kNm': w}])
    assert s['max_ux_mm'] == pytest.approx(5 * w * L**4 / (384 * EI) * 1e3, rel=1e-3)
    assert s['max_ux_elem'] == 7
    assert s['max_ux_x_m'] == pytest.approx(L / 2, abs=0.06)
    assert s['max_uy_mm'] == pytest.approx(0.0, abs=1e-6)


def test_skraa_bjaelke_deles_i_x_og_y():
    """
    Skråt spær 4 × 3 m, charnier nederst og fast vandret/lodret øverst, last q
    vinkelret på. Midterflytningen v = 5qL⁴/384EI vinkelret på spæret har
    komposanterne v·sinα = 0,6v og v·cosα = 0,8v.
    """
    q, L = 4.0, 5.0
    s = _kør(_n((0, 0), (4, 3)), [dict(id=1, ni=1, nj=2, **STAV)], [CH(1), CH(2)],
             [{'type': 'udl', 'elem_id': 1, 'direction': 'perpendicular', 'value_kNm': q}])
    v = 5 * q * L**4 / (384 * EI) * 1e3
    assert s['max_ux_mm'] == pytest.approx(0.6 * v, rel=1e-3)
    assert s['max_uy_mm'] == pytest.approx(0.8 * v, rel=1e-3)


def test_vandret_bjaelke_er_uaendret():
    """5wL⁴/384EI midt i faget, som før."""
    w, L = 10.0, 6.0
    s = _kør(_n((0, 0), (L, 0)), [dict(id=1, ni=1, nj=2, **STAV)], [CH(1), RU(2)],
             [{'type': 'udl', 'elem_id': 1, 'direction': 'vertical', 'value_kNm': w}])
    assert s['max_uy_mm'] == pytest.approx(5 * w * L**4 / (384 * EI) * 1e3, rel=1e-3)
    assert s['max_uy_elem'] == 1
    assert s['max_ux_mm'] == pytest.approx(0.0, abs=1e-6)
