"""
test_sls_krybning_pdf.py — hver variabel last kryber med sin egen ψ₂, og
nedbøjningsafsnittet kommer med i PDF'en.

EN 1995-1-1 §2.2.3(5):
    w_fin = w_G(1 + k_def) + w_Q1(1 + ψ₂,₁·k_def) + Σ w_Qi(ψ₀,ᵢ + ψ₂,ᵢ·k_def)
"""
import pytest

XY = dict(nodes=[dict(id=1, x=0, y=0), dict(id=2, x=6, y=0)],
          elements=[dict(id=1, ni=1, nj=2, member_id=1, E_GPa=11.0, A_cm2=560, Iz_cm4=50000)],
          supports=[dict(node_id=1, ux=True, uy=True), dict(node_id=2, uy=True)])
W = lambda q: 5 * q * 6**4 / (384 * 11e6 * 50000e-8) * 1e3
UDL = lambda v, lc: dict(type='udl', elem_id=1, direction='vertical', value_kNm=v, lc=lc)


def _kør(client, lc, loads):
    r = client.post('/calc/general-frame-fem', json=dict(**XY, loads=loads, load_cases=lc,
                                                         service_class=1))
    assert r.status_code == 200, r.text
    return r.json()


G = dict(nr=1, navn='G', kategori='permanent')
SNE = dict(nr=2, navn='Sne', kategori='snow')
NYT = dict(nr=3, navn='Nyttelast', kategori='imposed', nyttelastkategori='A')


def test_hver_last_kryber_med_sin_egen_psi2(client):
    """
    G = 2, sne = 4 (ψ₀ 0,3, ψ₂ 0), nyttelast kat. A = 3 (ψ₀ 0,5, ψ₂ 0,2); k_def 0,6.
      Sne leder:       2·1,6 + 4 + 3·(0,5 + 0,2·0,6) = 9,06 kN/m
      Nyttelast leder: 2·1,6 + 3·(1 + 0,2·0,6) + 4·0,3 = 7,76
    """
    s = _kør(client, [G, SNE, NYT], [UDL(2, 1), UDL(4, 2), UDL(3, 3)])['_summary']['sls']
    assert s['w_inst_mm'] == pytest.approx(W(2 + 4 + 1.5), rel=2e-3)
    assert s['w_fin_mm'] == pytest.approx(W(9.06), rel=2e-3)


def test_kun_egenlast_faar_ogsaa_et_nedboejningsafsnit(client):
    """w_fin = w_G·(1 + 0,6)."""
    s = _kør(client, [G], [UDL(2, 1)])['_summary']['sls']
    assert s['w_fin_mm'] == pytest.approx(W(3.2), rel=2e-3)


def _pdf(svar):
    fitz = pytest.importorskip('pymupdf')
    from pdf_builder import build_pdf_simpel
    pdf = build_pdf_simpel([{'id': 1, 'type': 'general_frame_fem', 'data': {'title': 'B', **svar}}],
                           titel='T')
    return ' '.join(' '.join(p.get_text() for p in fitz.open(stream=pdf, filetype='pdf')).split())


def test_pdf_har_nedboejningen(client):
    svar = _kør(client, [G, SNE], [UDL(2, 1), UDL(4, 2)])
    t = _pdf(svar)
    assert 'anvendelsesgrænsetilstand' in t.lower()
    for v in (svar['_summary']['sls']['w_inst_mm'], svar['_summary']['sls']['w_fin_mm']):
        assert f'{v:.2f}'.replace('.', ',') + ' mm' in t
    assert 'L/400' in t and 'L/300' in t


def test_en_fejl_i_afsnittet_siges_hoejt(client, monkeypatch):
    import frame_load_cases

    def _nej(*a, **k):
        raise RuntimeError('prøve')
    monkeypatch.setattr(frame_load_cases, 'sls_saet', _nej)
    lc, l = [G, SNE], [UDL(2, 1), UDL(4, 2)]
    svar = _kør(client, lc, l)
    assert svar['_summary']['sls'] is None
    assert 'kunne ikke' in svar['_summary']['sls_fejl']
    assert 'kunne ikke' in ' '.join(str(b) for b in svar['_result'])
    assert 'kunne ikke' in _pdf(svar)
