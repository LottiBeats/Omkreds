"""
Forskydningen har sin egen lastvarighed (EN 1995-1-1 §2.2.3 og §6.1.7).

To kræfter i samme bjælke, L = 6 m: lagerlast (langtidslast, k_mod 0,70) som
punktlast 1 m fra vederlaget og vind (k_mod 1,10) som linjelast.
    Lager  1,5·12 = 18 kN: V = 18·5/6 = 15 kN,  M = 15·1 = 15 kNm
    Vind   1,5·4 = 6 kN/m: V = 6·6/2 = 18 kN,   M = 6·36/8 = 27 kNm
    M/k_mod: 15/0,7 = 21,4 < 27/1,1 = 24,5  → momentet følger vinden
    V/k_mod: 15/0,7 = 21,4 > 18/1,1 = 16,4  → forskydningen følger lageret
"""
import pytest

from general_frame_fem import solve_combinations
from conftest import find_check


def test_indhyldningen_giver_v_sin_egen_kombination():
    nodes = [dict(id=1, x=0, y=0), dict(id=2, x=6, y=0)]
    el = [dict(id=1, ni=1, nj=2, type='beam', E_GPa=11, A_cm2=200, Iz_cm4=66666)]
    sup = [dict(node_id=1, ux=True, uy=True), dict(node_id=2, uy=True)]
    # Punktlasten som et smalt afsnit på 2 mm.
    E = dict(type='udl', elem_id=1, wy_kNm=9000.0, wx_kNm=0.0, x1=0.999, x2=1.001)
    V = dict(type='udl', elem_id=1, wy_kNm=6.0, wx_kNm=0.0)
    ud = solve_combinations(nodes, el, sup, [
        dict(name='E', loads=[E], governing_duration='long'),
        dict(name='V', loads=[V], governing_duration='instant')], [], make_figs=False)
    t = ud[1][1][1]
    assert (t['combo'], t['duration']) == ('V', 'instant')
    assert t['M_Ed_kNm'] == pytest.approx(27, abs=0.01)
    assert (t['V_combo'], t['V_duration']) == ('E', 'long')
    assert t['V_Ed_kN'] == pytest.approx(15, abs=0.01)


def test_eftervisningen_bruger_forskydningens_k_mod(client):
    """140x400 GL28c: τ = 1,5·15/(0,67·56000) = 0,600 MPa og
    f_v,d = 0,70·3,5/1,30 = 1,885 MPa → 0,318. Med vindens k_mod: 0,202."""
    krop = dict(span_m=6, b_mm=140, h_mm=400, timber_grade='GL28c', service_class=1,
                M_Ed_kNm_direct=27, V_Ed_kN_direct=15, load_duration='instant')
    f = lambda **x: find_check(client.post('/calc/timber-beam', json={**krop, **x}).json(), 'Forskydning')['ratio']
    assert f(load_duration_V='long') == pytest.approx(0.318, abs=0.002)
    assert f() == pytest.approx(0.318 * 0.7 / 1.1, abs=0.002)
