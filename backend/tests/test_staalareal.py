"""
test_staalareal.py — arealet af I- og H-profiler regnes af målene.

    A = 2·b·t_f + (h − 2·t_f)·t_w + (4 − π)·r²

Før blev det regnet af vægten (m/ρ). Vægten i kataloget var for IPE og de fleste
HEA ca. 2 % for høj, og HEB340, 360 og 400 stod med 137,8, 148,2 og 162,4 kg/m.

IPE300: 2·150·10,7 + (300 − 21,4)·7,1 + 0,8584·15² = 3210 + 1978,1 + 193,1
      = 5381 mm² = 53,81 cm²
HEB240: 2·240·17 + 206·10 + 0,8584·21² = 8160 + 2060 + 378,6 = 105,99 cm²
"""
import pytest

from section_catalog import column_properties, load_steel_profiles, steel_area_cm2
from section_resolver import egenvaegt_kg_m, resolve_steel

# Euronorm 19-57 og 53-62 [cm²]
TABEL = {'IPE200': 28.5, 'IPE300': 53.8, 'IPE600': 156.0, 'HEA120': 25.3,
         'HEA200': 53.8, 'HEA300': 112.5, 'HEB200': 78.1, 'HEB240': 106.0,
         'HEB340': 170.9, 'HEB360': 180.6}


@pytest.mark.parametrize('navn,A', TABEL.items())
def test_arealet_er_tabellens(navn, A):
    assert resolve_steel(navn)['A_cm2'] == pytest.approx(A, rel=2e-3)
    assert column_properties(navn)['A_cm2'] == pytest.approx(A, rel=2e-3)


@pytest.mark.parametrize('navn,kg', [('HEB340', 134), ('HEB360', 142), ('HEB400', 155)])
def test_vaegten_af_de_store_heb(navn, kg):
    """ρ·A: 170,9·0,785 = 134,2; 180,6·0,785 = 141,8; 197,8·0,785 = 155,3."""
    assert egenvaegt_kg_m('steel', navn) == kg


def test_vinkelstaal_regnes_fortsat_af_vaegten():
    """Kataloget har ikke vinklernes radier: L70x70x7 vejer 7,38 kg/m → 9,40 cm²."""
    assert load_steel_profiles()['L70X70X7']['r_mm'] is None
    assert resolve_steel('L70x70x7')['A_cm2'] == pytest.approx(9.40, rel=1e-3)


@pytest.mark.parametrize('p', [p for p in load_steel_profiles().values() if p['r_mm']],
                         ids=lambda p: p['designation'])
def test_vaegten_passer_med_maalene(p):
    """m = ρ·A inden for tabellens afrunding (IPE300: 53,81·0,785 = 42,2 kg/m)."""
    assert p['weight_kg_per_m'] == pytest.approx(steel_area_cm2(p)[0] * 0.785, rel=8e-3)


def test_heb400_har_13_5_mm_krop():
    """A = 2·300·24 + 352·13,5 + 0,8584·27² = 197,8 cm²."""
    assert load_steel_profiles()['HEB400']['tw_mm'] == 13.5
    assert resolve_steel('HEB400')['A_cm2'] == pytest.approx(197.8, rel=1e-3)
