"""
test_flytning_kombination.py — den viste δ_y er anvendelsens, og den bærer
navnet på sin kombination.

Resultatlinjen viste flytningen fra brudkombinationen med det største moment.
Håndberegning for den simpelt understøttede bjælke her (IPE300, L = 6 m,
G = 5 kN/m, Q = 6 kN/m nyttelast kat. A):

    EI = 210e6 · 8356e-8 = 17 547,6 kNm²
    karakteristisk  w = 5 + 6 = 11 kN/m:       5·11·6⁴/(384·EI)    = 10,58 mm
    brud (6.10b)    w = 1,0·5 + 1,5·6 = 14:    5·14·6⁴/(384·EI)    = 13,46 mm
"""
import pytest

EI = 210e6 * 8356e-8
W = lambda w: 5 * w * 6**4 / (384 * EI) * 1e3

MODEL = dict(
    title='Bjælke',
    nodes=[dict(id=1, x=0, y=0), dict(id=2, x=6, y=0)],
    elements=[dict(id=1, ni=1, nj=2, member_id=1, E_GPa=210, A_cm2=53.8, Iz_cm4=8356)],
    supports=[dict(node_id=1, ux=True, uy=True), dict(node_id=2, uy=True)],
)
UDL = lambda v, **k: dict(type='udl', elem_id=1, direction='vertical', value_kNm=v, **k)
TILF = dict(load_cases=[dict(nr=1, navn='Egenlast', kategori='permanent'),
                        dict(nr=2, navn='Nyttelast', kategori='imposed', nyttelastkategori='A')],
            loads=[UDL(5, lc=1), UDL(6, lc=2)])


def _s(client, **k):
    r = client.post('/calc/general-frame-fem', json={**MODEL, **k})
    assert r.status_code == 200, r.text
    return r.json()


def test_anvendelse_vises_naar_den_findes(client):
    f = _s(client, **TILF)['_summary']['flytning']
    assert f['situation'] == 'sls_karakteristisk'
    assert f['max_uy_mm'] == pytest.approx(W(11), rel=1e-3)
    assert f['uy_kombination']
    s = _s(client, **TILF)['_summary']
    # Brudkombinationens flytning findes stadig, men med sit navn.
    assert s['max_uy_mm'] == pytest.approx(W(14), rel=1e-3)
    assert s['kombination'] in s['combinations']


def test_stoerste_flytning_soeges_i_alle_karakteristiske(client):
    """Q opad er størst uden G: den værste kombination er ikke den første."""
    f = _s(client, load_cases=TILF['load_cases'] + [dict(nr=3, navn='Vind', kategori='wind')],
           loads=[UDL(1, lc=1), UDL(2, lc=2), UDL(9, lc=3)])['_summary']['flytning']
    # Vind ledende, nyttelast ψ₀·2: DK NA kat. A ψ₀ = 0,5 → 1 + 9 + 1 = 11
    assert f['max_uy_mm'] == pytest.approx(W(11), rel=1e-3)
    assert 'Vind' in f['uy_kombination']


def test_kun_brud_siger_at_det_er_brud(client):
    svar = _s(client, combinations=[
        dict(name='6.10b', loads=[dict(load_type='udl', elem_id=1, value_kNm=14)]),
        dict(name='6.10a', loads=[dict(load_type='udl', elem_id=1, value_kNm=7)])])
    f = svar['_summary']['flytning']
    assert f['situation'] == 'uls'
    assert f['uy_kombination'] == '6.10b'
    assert f['max_uy_mm'] == pytest.approx(W(14), rel=1e-3)


def test_uden_kombinationer_er_det_de_paasatte_laster(client):
    f = _s(client, loads=[UDL(10)])['_summary']['flytning']
    assert f['situation'] is None
    assert f['uy_kombination'] == 'De påsatte laster'
    assert f['max_uy_mm'] == pytest.approx(W(10), rel=1e-3)


def test_g_og_q_fra_lastkombinationsblokken_giver_ogsaa_anvendelse(client):
    f = _s(client, loads=[UDL(14)], loads_sls_G=[UDL(5)], loads_sls_Q=[UDL(6)],
           psi_2=0.2)['_summary']['flytning']
    assert f['situation'] == 'sls_karakteristisk'
    assert f['max_uy_mm'] == pytest.approx(W(11), rel=1e-3)


def test_pdf_har_anvendelsens_tal_og_kombination(client):
    import fitz
    from pdf_builder import build_pdf_simpel
    svar = _s(client, **TILF)
    pdf = build_pdf_simpel([{'id': 1, 'type': 'general_frame_fem',
                             'data': {'title': 'B', **svar}}], titel='T')
    tekst = ' '.join(''.join(p.get_text() for p in fitz.open(stream=pdf, filetype='pdf')).split())
    hoved = tekst[tekst.index('HOVEDRESULTATER'):][:900]
    assert f"{W(11):.2f}".replace('.', ',') + ' mm' in hoved, hoved
    assert f"{W(14):.2f}".replace('.', ',') + ' mm' not in hoved
    assert 'nvendelse, karakteristisk' in hoved
    assert svar['_summary']['flytning']['uy_kombination'].split()[0] in hoved
