"""
test_sls_spaend.py — nedbøjning i spændet, holdt mod spændets længde.

Tre fejl i anvendelsesafsnittet:
 a) grænsen L/400 brugte elementets længde. Deles en bjælke, halveres L.
 b) |w_G| og |w_Q| blev lagt sammen, også når de ligger hvert sit sted eller
    har modsat fortegn.
 c) nedbøjningen var hele flytningen vinkelret på stangen. En portalrammes
    sideflytning stod som nedbøjning af søjlen.

Håndberegningerne står ved hver test. EI = 210e6·8356e-8 = 17 547,6 kNm².
"""
import math

import pytest

E, A, I = 210.0, 53.8, 8356.0
EI = E * 1e6 * I * 1e-8
P = dict(E_GPa=E, A_cm2=A, Iz_cm4=I)
LC = [dict(nr=1, navn='G', kategori='permanent'), dict(nr=2, navn='Q', kategori='snow')]
W = lambda w, L: 5 * w * L**4 / (384 * EI) * 1e3


def _kør(client, xy, els, sup, loads, lc=LC, **k):
    r = client.post('/calc/general-frame-fem', json=dict(
        title='T', nodes=[dict(id=i + 1, x=x, y=y) for i, (x, y) in enumerate(xy)],
        elements=els, supports=sup, loads=loads, load_cases=lc, **k))
    assert r.status_code == 200, r.text
    return r.json()


def _el(i, a, b, member=None, **k):
    return {**P, **dict(id=i, ni=a, nj=b, member_id=member), **k}


CH = lambda n: dict(node_id=n, ux=True, uy=True)
RU = lambda n: dict(node_id=n, uy=True)
FAST = lambda n: dict(node_id=n, ux=True, uy=True, rz=True)
UDL = lambda e, v, lc, d='vertical', **k: dict(type='udl', elem_id=e, direction=d, value_kNm=v, lc=lc, **k)


@pytest.mark.parametrize('deling', [[0, 8], [0, 4, 8], [0, 1, 3, 4.5, 8]])
@pytest.mark.parametrize('member', [1, None])
def test_graensen_er_spaendets_ogsaa_naar_bjaelken_er_delt(client, deling, member):
    """8 m bjælke, G = 2, Q = 3 kN/m: w = 5·5·8⁴/384EI = 15,20 mm, L/400 = 20 mm."""
    n = len(deling)
    s = _kør(client, [(x, 0) for x in deling],
             [_el(i, i, i + 1, member) for i in range(1, n)], [CH(1), RU(n)],
             [UDL(i, v, lc) for i in range(1, n) for v, lc in ((2, 1), (3, 2))])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(W(5, 8), rel=2e-3)
    assert s['L_ref_m'] == pytest.approx(8.0)
    assert s['eta_inst'] == pytest.approx(W(5, 8) / 20, rel=2e-3)


def test_g_og_q_i_hver_sit_fag_laegges_ikke_sammen(client):
    """
    To adskilte bjælker på 6 m: G kun på den ene, Q kun på den anden.
    w = max(5·4·6⁴/384EI; 5·5·6⁴/384EI) = 4,81 mm, ikke summen 8,66.
    """
    s = _kør(client, [(0, 0), (6, 0), (10, 0), (16, 0)], [_el(1, 1, 2, 1), _el(2, 3, 4, 2)],
             [CH(1), RU(2), CH(3), RU(4)], [UDL(1, 4, 1), UDL(2, 5, 2)])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(W(5, 6), rel=2e-3)
    assert s['w_inst_G_mm'] == pytest.approx(0, abs=1e-6)
    assert s['elem_id'] == 2


def test_modsat_rettet_last_traekkes_fra(client):
    """G = 4 ned, Q = 10 op: w = 5·(10 − 4)·6⁴/384EI = 5,77 mm opad."""
    s = _kør(client, [(0, 0), (6, 0)], [_el(1, 1, 2, 1)], [CH(1), RU(2)],
             [UDL(1, 4, 1), UDL(1, -10, 2)])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(W(6, 6), rel=2e-3)
    assert s['w_inst_G_mm'] == pytest.approx(-W(4, 6), rel=2e-3)
    assert s['w_inst_Q_mm'] == pytest.approx(W(10, 6), rel=2e-3)


def test_egenlasten_alene_er_vaerst_naar_q_loefter(client):
    """G = 5 ned, Q = 3 op: G alene (w = 5) er værre end G + Q (w = 2)."""
    s = _kør(client, [(0, 0), (6, 0)], [_el(1, 1, 2, 1)], [CH(1), RU(2)],
             [UDL(1, 5, 1), UDL(1, -3, 2)])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(W(5, 6), rel=2e-3)
    assert s['w_inst_Q_mm'] == pytest.approx(0, abs=1e-6)


def test_krybning_punkt_for_punkt(client):
    """
    Træ, G = 4 ned og Q = 10 op (sne ψ₂ = 0), k_def = 0,6:
      w_inst: G+Q → 6 op, G alene → 4 ned             ⇒ 6
      w_fin:  G+Q → 10 − 4·1,6 = 3,6 op, G alene → 6,4 ⇒ 6,4
    """
    s = _kør(client, [(0, 0), (4, 0)], [_el(1, 1, 2, 1, E_GPa=11, Iz_cm4=14762)], [CH(1), RU(2)],
             [UDL(1, 4, 1), UDL(1, -10, 2)], service_class=1)['_summary']['sls']
    w = lambda q: 5 * q * 4**4 / (384 * 11e6 * 14762e-8) * 1e3
    assert s['k_def'] == 0.6
    assert s['w_inst_mm'] == pytest.approx(w(6), rel=2e-3)
    assert s['w_fin_mm'] == pytest.approx(w(6.4), rel=2e-3)


def test_sideflytning_er_ikke_nedboejning(client):
    """
    Portalramme med vandret kraft i hjørnet: søjlen er ubelastet mellem
    knuderne. Nedbøjningen er udbøjningen fra korden,
        søjle: M·h²/(9√3·EI) med hjørnemomentet M = H·h/2,
    og sideflytningen oplyses for sig.
    """
    h, L, H = 4.0, 6.0, 10.0
    svar = _kør(client, [(0, 0), (0, h), (L, h), (L, 0)],
                [_el(1, 1, 2, 1), _el(2, 2, 3, 2), _el(3, 3, 4, 3)], [CH(1), CH(4)],
                [dict(type='nodal', node_id=2, Fx_kN=H, lc=2)])
    s = svar['_summary']['sls']
    M = H * h / 2                                  # 20 kNm
    w = M * h**2 / (9 * math.sqrt(3) * EI) * 1e3
    # Riglen: √3/108·M·L²/EI er 1/108·√3 mod søjlens 1/(9√3) = √3/27 — over 6 m
    # mod 4 m er søjlen værst: √3/27·16 > √3/108·36.
    assert s['w_inst_mm'] == pytest.approx(w, rel=0.01)
    assert s['L_ref_m'] == pytest.approx(h)
    f = svar['_summary']['flytning']
    assert f['max_ux_mm'] > 8 * s['w_inst_mm']
    tekst = ' '.join(str(b) for b in svar['_result'])
    assert 'sideflytning' in tekst.lower()


def test_leddet_i_gulvets_flytning_taeller_ikke_som_nedboejning_men_vises(client):
    """
    En 4 m sekundærbjælke (ubelastet) mellem midten af to 8 m bjælker kan ikke
    tegnes i et plan; her i stedet en bjælke på en eftergivelig søjle: den
    flytter sig med søjlen uden at bøje. w er spændets egen, δ_y er hele.
    """
    svar = _kør(client, [(0, 0), (0, 3), (6, 3), (6, 0)],
                [_el(1, 1, 2, 1, A_cm2=0.5), _el(2, 2, 3, 2, release='both'), _el(3, 3, 4, 3, A_cm2=0.5)],
                [FAST(1), FAST(4)], [UDL(2, 4, 1), UDL(2, 6, 2)])
    s, f = svar['_summary']['sls'], svar['_summary']['flytning']
    # Søjlerne: N = 30 kN, ΔL = N·h/EA = 30·3/(210e6·0,5e-4) = 8,571 mm
    assert s['w_inst_mm'] == pytest.approx(W(10, 6), rel=2e-3)
    assert f['max_uy_mm'] == pytest.approx(W(10, 6) + 30 * 3 / (210e6 * 0.5e-4) * 1e3, rel=2e-3)


def test_kontinuerlig_bjaelke_holdes_mod_faget_og_ikke_hele_laengden(client):
    """
    Generatoren giver alle fag samme led. Tre fag à 5 m med w = 10 kN/m:
    ydre fag 0,00688·w·L⁴/EI (Teknisk Ståbi), og L er 5 m, ikke 15.
    """
    s = _kør(client, [(0, 0), (5, 0), (10, 0), (15, 0)], [_el(i, i, i + 1, 1) for i in (1, 2, 3)],
             [CH(1), RU(2), RU(3), RU(4)],
             [UDL(e, v, lc) for e in (1, 2, 3) for v, lc in ((4, 1), (6, 2))])['_summary']['sls']
    assert s['L_ref_m'] == pytest.approx(5.0)
    assert s['w_inst_mm'] == pytest.approx(0.00688 * 10 * 5**4 / EI * 1e3, rel=0.01)


def test_udkraget_ende_maales_fra_understoetningen(client):
    """Udkraget 3 m, w = 5: wL⁴/8EI — ikke udbøjningen fra korden til spidsen."""
    s = _kør(client, [(0, 0), (1.3, 0), (3, 0)], [_el(1, 1, 2, 1), _el(2, 2, 3, 1)], [FAST(1)],
             [UDL(e, v, lc) for e in (1, 2) for v, lc in ((2, 1), (3, 2))])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(5 * 3**4 / (8 * EI) * 1e3, rel=2e-3)
    assert s['L_ref_m'] == pytest.approx(3.0)


def test_gitterdragerens_hoved_maales_over_hele_draget(client):
    """
    Underflangen er delt i knudepunkterne (hvert felt sit eget led, som når den
    tegnes felt for felt). Dragets nedbøjning er over 6 m, ikke pr. felt.

    Arbejdsligningen for de to lige store P = 30 kN i underflangens knuder:
    δ = ΣN²L/(2P·EA), med N = 30√2 i 4 gitterstænger (√2 m), 30 i 2 og 60 i ét
    underflangefelt, 60 i 2 overflangefelter (alle 2 m):
    ΣN²L = 4·1800·√2 + 2·900·2 + 3600·2 + 2·3600·2 = 35 382
    """
    xy = [(0, 0), (2, 0), (4, 0), (6, 0), (1, 1), (3, 1), (5, 1)]
    par = [(1, 2), (2, 3), (3, 4), (5, 6), (6, 7), (1, 5), (5, 2), (2, 6), (6, 3), (3, 7), (7, 4)]
    svar = _kør(client, xy, [_el(i + 1, a, b, i + 1, type='truss', A_cm2=5) for i, (a, b) in enumerate(par)],
                [CH(1), RU(4)], [dict(type='nodal', node_id=n, Fy_kN=-F, lc=lc)
                                 for n in (2, 3) for F, lc in ((10, 1), (20, 2))])
    s = svar['_summary']['sls']
    assert s['L_ref_m'] == pytest.approx(6.0)
    assert s['w_inst_mm'] \
        == pytest.approx((7200 * 2**0.5 + 25200) / (60 * 210e6 * 5e-4) * 1e3, rel=1e-3)
    # Overflangens midterknude går dybere; det er med i den lodrette flytning.
    assert svar['_summary']['flytning']['max_uy_mm'] > s['w_inst_mm']


@pytest.mark.parametrize('vendt', [(), (2,), (1, 2)])
def test_uaendret_naar_et_element_er_tegnet_modsat(client, vendt):
    els = [_el(i, *((i + 1, i) if i in vendt else (i, i + 1)), 1) for i in (1, 2)]
    s = _kør(client, [(0, 0), (2, 1), (6, 3)], els, [CH(1), RU(3)],
             [UDL(e, v, lc) for e in (1, 2) for v, lc in ((2, 1), (3, 2))])['_summary']['sls']
    L = math.hypot(6, 3)
    # Lodret last w pr. m bjælke: w·cosα vinkelret på, over den skrå længde.
    assert s['w_inst_mm'] == pytest.approx(W(5 * 6 / L, L), rel=2e-3)
    assert s['L_ref_m'] == pytest.approx(L)
