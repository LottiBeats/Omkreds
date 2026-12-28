"""Kurven i figuren og i rapporten når det samme maksimum som tabellen."""
import math

import pytest

import fem_diagrams as fd
import stanglaster as sl

L = 6.0


@pytest.mark.parametrize('pl, segs, M', [
    # Trekant 0 → 9 kN/m: M = wL²/(9√3)
    ([0, 9, 0, 0, 18, 0], [(0, -9, 0, L)], 9 * L * L / (9 * math.sqrt(3))),
    # 4 kN/m overalt + 10 kN/m fra 1 til 3 m (håndregnet i femVisning.test.mjs)
    ([0, 12 + 40 / 3, 0, 0, 0, 0], [(-4, -4, 0, L), (-10, -10, 1, 3)], 39.5873),
])
def test_figurens_kurve_rammer_maksimum(pl, segs, M):
    pts = fd._sample('M', {'id': 1, 'type': 'beam'}, pl, 0, 0, L, segs=(segs, []))
    top = max(abs(v) for _, v in pts)
    assert top == pytest.approx(M, abs=1e-3)
    assert top == pytest.approx(abs(sl.ekstremer(pl, L, segs, [])['M_kNm']), abs=1e-9)
