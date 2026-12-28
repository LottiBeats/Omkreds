// Lasterne fra tegningen til løseren: en last skal være den samme last, når
// stangen deles, og når et element i den er tegnet modsat.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { splitElement, skaerLinje } from '../src/components/fem/femModel.js'
import { expandLoads } from '../src/components/fem/femLoads.js'

/** Et element fra (0,0) til (bx,by) med de givne laster. */
const enStang = (loads, bx = 6, by = 0) => ({
  nodes: [{ id: 1, x: 0, y: 0 }, { id: 2, x: bx, y: by }],
  elements: [{ id: 1, ni: 1, nj: 2, type: 'beam', release: 'none', member_id: 1 }],
  supports: [], loads, load_cases: [], equal_dofs: [],
})

/**
 * Lasten, som løseren får den, samlet over modellen: kraften [Fx, Fy] (y op)
 * og momentet om (0,0). Samme retninger som general_frame_fem._project_load.
 */
function resultant(m) {
  const nb = Object.fromEntries(m.nodes.map(n => [n.id, n]))
  let Fx = 0, Fy = 0, M = 0
  for (const l of expandLoads(m.loads, m.elements, m.nodes)) {
    const e = m.elements.find(q => q.id === l.elem_id)
    const a = nb[e.ni], b = nb[e.nj], L = Math.hypot(b.x - a.x, b.y - a.y)
    const c = (b.x - a.x) / L, s = (b.y - a.y) / L
    const x1 = l.x1 ?? 0, x2 = l.x2 ?? L
    let w1 = l.value_kNm ?? 0, w2 = l.value_end_kNm ?? w1, ret
    if (l.direction == null) { w1 = w2 = 1; ret = [s * l.wy_kNm + c * (l.wx_kNm ?? 0), -c * l.wy_kNm + s * (l.wx_kNm ?? 0)] }
    else ret = { vertical: [0, -1], projected: [0, -Math.abs(c)], horizontal: [1, 0], perpendicular: [s, -c] }[l.direction]
    const F = (w1 + w2) / 2 * (x2 - x1)
    const S = (x2 - x1) * (w1 * (2 * x1 + x2) + w2 * (x1 + 2 * x2)) / 6      // ∫ w·x dx
    Fx += F * ret[0]; Fy += F * ret[1]
    M += (F * a.x + S * c) * ret[1] - (F * a.y + S * s) * ret[0]
  }
  return [Fx, Fy, M]
}
const ens = (a, b, tol = 1e-6, navn = '') => a.forEach((v, i) =>
  assert.ok(Math.abs(v - b[i]) <= tol * Math.max(1, Math.abs(b[i])), `${navn} [${i}]: ${v} mod ${b[i]}`))

// ── 1. Stangen deles ────────────────────────────────────────────────────────

test('punktlast på 20 kN er stadig 20 kN, når elementet deles', () => {
  const m = enStang([{ type: 'point', target: 'elem', elem_id: 1, direction: 'vertical', value_kN: 20, a: 2 }])
  const d = splitElement(m, 1, 3, 0).model
  assert.equal(d.loads.length, 1)
  // Statik: F = 20 kN ned, moment om (0,0) = 20·2 = 40 kNm med uret.
  ens(resultant(d), [0, -20, -40])
  // På den anden halvdel: a måles fra den nye knude.
  const e = splitElement(m, 1, 1.5, 0).model
  assert.equal(e.loads.length, 1)
  assert.equal(e.loads[0].elem_id, 2)
  assert.ok(Math.abs(e.loads[0].a - 0.5) < 1e-9)
  ens(resultant(e), [0, -20, -40])
})

test('punktlast uden angivet sted står på midten — også efter en deling', () => {
  const m = enStang([{ type: 'point', target: 'elem', elem_id: 1, direction: 'vertical', value_kN: 20 }])
  ens(resultant(splitElement(m, 1, 2, 0).model), [0, -20, -60])
})

test('punktlast præcis i delingspunktet tælles én gang', () => {
  const m = enStang([{ type: 'point', target: 'elem', elem_id: 1, direction: 'vertical', value_kN: 20, a: 2 }])
  const d = splitElement(m, 1, 2, 0).model
  assert.equal(d.loads.length, 1)
  ens(resultant(d), [0, -20, -40], 1e-4)
})

test('dellast, trapezlast og fuld last deles efter position', () => {
  for (const [last, facit] of [
    // 10 kN/m fra 1 til 3 m: F = 20, tyngdepunkt 2 m
    [{ value_kNm: 10, x1: 1, x2: 3 }, [0, -20, -40]],
    // 2 → 8 kN/m over 6 m: F = 30, ∫w·x = 2·18 + 6·36/3 = 36 + 72 = 108
    [{ value_kNm: 2, value_end_kNm: 8 }, [0, -30, -108]],
    // trekant 0 → 6 kN/m fra 2 til 5 m: F = 9, tyngdepunkt 2 + 2/3·3 = 4 m
    [{ value_kNm: 0, value_end_kNm: 6, x1: 2, x2: 5 }, [0, -9, -36]],
    [{ value_kNm: 5 }, [0, -30, -90]],
  ]) {
    const m = enStang([{ type: 'udl', target: 'elem', elem_id: 1, direction: 'vertical', ...last }])
    ens(resultant(m), facit, 1e-6, 'udelt')
    for (const x of [0.5, 1, 2.2, 3, 4.7]) {
      ens(resultant(splitElement(m, 1, x, 0).model), facit, 1e-6, `${JSON.stringify(last)} delt i ${x}`)
    }
  }
})

test('en dellast, der kun rører den ene halvdel, bliver ikke lagt på den anden', () => {
  const m = enStang([{ type: 'udl', elem_id: 1, direction: 'vertical', value_kNm: 10, x1: 0, x2: 2 }])
  const d = splitElement(m, 1, 3, 0).model
  assert.deepEqual(d.loads.map(l => l.elem_id), [1])
})

test('gentagne delinger, skrå stang og alle retninger giver samme resultant', () => {
  for (const direction of ['vertical', 'projected', 'horizontal', 'perpendicular']) {
    const m = enStang([
      { type: 'udl', target: 'elem', elem_id: 1, direction, value_kNm: 1, value_end_kNm: 4, x1: 0.7, x2: 4.4, lc: 2 },
      { type: 'point', target: 'elem', elem_id: 1, direction: direction === 'projected' ? 'vertical' : direction, value_kN: 7, a: 3.1, lc: 1 },
    ], 4, 3)
    const f = resultant(m)
    // Snitlinjer i fire højder deler stangen i fem.
    let d = m
    for (const y of [0.6, 1.2, 1.8, 2.4]) d = skaerLinje(d, { x: 0, y }, { x: 1, y }).model
    assert.equal(d.elements.length, 5)
    ens(resultant(d), f, 1e-4, direction)
    assert.ok(d.loads.every(l => l.lc === 1 || l.lc === 2), 'lasttilfældet følger med')
  }
})

test('en last på leddet (member) røres ikke af delingen', () => {
  const l = { type: 'udl', target: 'member', member_id: 1, direction: 'vertical', value_kNm: 3, x1: 1, x2: 2 }
  const m = enStang([l])
  const d = splitElement(m, 1, 1.5, 0).model
  assert.deepEqual(d.loads, [l])
  ens(resultant(d), resultant(m))
})
