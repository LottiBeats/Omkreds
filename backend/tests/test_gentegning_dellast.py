"""
test_gentegning_dellast.py — en gentegnet kurve er den samme som den regnede.

Dellaster, trapezlaster og punktlaster findes kun i ele_segs; ele_udl er (0, 0)
for dem. Gentegningen og overlejringen fik kun ele_udl, og tegnede så M som
rette linjer mellem endekræfterne: på en simpelt understøttet bjælke nul.
"""
import base64

import pytest

import fem_diagrams as fd
import general_frame_fem as gf

MODEL = dict(
    nodes=[dict(id=1, x=0.0, y=0.0), dict(id=2, x=6.0, y=0.0)],
    elements=[dict(id=1, ni=1, nj=2, type='beam', release='none', E_GPa=210.0, A_cm2=53.8, Iz_cm4=8356.0)],
    supports=[dict(node_id=1, ux=True, uy=True, rz=False), dict(node_id=2, ux=False, uy=True, rz=False)])
LASTER = {
    'dellast':   dict(value_kNm=10.0, x1=1.0, x2=3.0),
    'trapez':    dict(value_kNm=2.0, value_end_kNm=8.0),
    # P = 20 kN i x = 2 m: M = P·a·b/L = 26,67 kNm
    'punktlast': dict(value_kNm=20 / 3e-4, x1=2 - 1.5e-4, x2=2 + 1.5e-4),
}


@pytest.fixture
def kurver(monkeypatch):
    """Fang de kurver, der faktisk bliver tegnet: {kind: [(x, v), …]}."""
    fanget = {}
    ægte = fd._sample

    def _sample(kind, el, *a, **k):
        ud = ægte(kind, el, *a, **k)
        fanget.setdefault(kind, []).append(ud)
        return ud
    monkeypatch.setattr(fd, '_sample', _sample)
    return fanget


def _state(client, last):
    l = dict(type='udl', elem_id=1, direction='vertical', lc=1, **last)
    r = client.post('/calc/general-frame-fem', json={**MODEL, 'title': 'B', 'loads': [l],
                    'load_cases': [dict(nr=1, navn='G', kategori='permanent')]})
    assert r.status_code == 200, r.text
    s = r.json()['_summary']
    return s, s['combo_figs'][0]['state']


@pytest.mark.parametrize('navn', LASTER)
def test_gentegnet_kurve_har_det_regnede_moment(client, kurver, navn):
    s, st = _state(client, LASTER[navn])
    kurver.clear()
    r = client.post('/calc/general-frame-fem/diagrams', json={
        **MODEL, 'scale': 2.0,
        **{k: st[k] for k in ('ele_forces', 'ele_udl', 'ele_segs', 'node_disps')}})
    assert r.status_code == 200, r.text
    top = max(abs(v) for _, v in kurver['M'][0])
    assert top == pytest.approx(s['envelope']['1']['M_max_kNm'], rel=0.01)


@pytest.mark.parametrize('navn', LASTER)
def test_overlejringen_har_det_regnede_moment(client, kurver, navn):
    s, st = _state(client, LASTER[navn])
    kurver.clear()
    r = client.post('/calc/general-frame-fem/overlay', json={
        **MODEL, 'serier': [{'navn': 'a', **{k: st[k] for k in ('ele_forces', 'ele_udl', 'ele_segs')}}]})
    assert r.status_code == 200, r.text
    top = max(abs(v) for _, v in kurver['M'][0])
    assert top == pytest.approx(s['envelope']['1']['M_max_kNm'], rel=0.01)


def test_overlejringen_fra_koerslen_har_dellasterne_med(client, monkeypatch):
    """Den figur, rapporten får, tegnes i selve kørslen."""
    set_ = []
    ægte = fd.render_overlay
    monkeypatch.setattr(fd, 'render_overlay', lambda n, e, s, serier, *a, **k: (set_.extend(serier), ægte(n, e, s, serier, *a, **k))[1])
    l = lambda lc: dict(type='udl', elem_id=1, direction='vertical', lc=lc, **LASTER['dellast'])
    r = client.post('/calc/general-frame-fem', json={**MODEL, 'title': 'B', 'loads': [l(1), l(2)],
                    'load_cases': [dict(nr=1, navn='G', kategori='permanent'), dict(nr=2, navn='S', kategori='snow')]})
    assert r.status_code == 200, r.text
    assert len(set_) > 1
    for serie in set_:
        assert serie['ele_segs'][1][0], serie['navn']


def test_deformationen_gentegnes_med_lasten(client, monkeypatch):
    """Bøjningslinjen integreres af M, så uden afsnit blev den også forkert."""
    fanget = {}
    ægte = gf.stoerste_nedboejning

    def _f(*a):
        fanget['w'] = ægte(*a)[0]
        return ægte(*a)
    s, st = _state(client, LASTER['dellast'])
    monkeypatch.setattr(gf, 'stoerste_nedboejning', _f)
    r = client.post('/calc/general-frame-fem/diagrams', json={
        **MODEL, **{k: st[k] for k in ('ele_forces', 'ele_udl', 'ele_segs', 'node_disps')}})
    assert r.status_code == 200, r.text
    assert abs(fanget['w']) * 1e3 == pytest.approx(s['max_uy_mm'], rel=1e-3)
