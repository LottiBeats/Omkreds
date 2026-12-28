// Det, resultatet viser på skærmen: rigtig kombination og rigtige kurver.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import * as D from '../src/components/fem/femDiagrams.js'

test('δ i resultatlinjen er anvendelsens og nævner kombinationen', () => {
  const s = { max_uy_mm: 23.1, kombination: '6.10b (Sne leder)', flytning: {
    situation: 'sls_karakteristisk', max_uy_mm: 16.8, uy_kombination: 'SLS kar. (Sne leder)' } }
  assert.deepEqual(D.visteFlytning(s), { mm: 16.8, art: 'Anvendelse, karakteristisk', kombination: 'SLS kar. (Sne leder)' })
})

test('uden anvendelse står der, at det er brud', () => {
  const s = { max_uy_mm: 5, kombination: 'A', flytning: { situation: 'uls', max_uy_mm: 6, uy_kombination: 'B' } }
  assert.deepEqual(D.visteFlytning(s), { mm: 6, art: 'Brud', kombination: 'B' })
})

test('påsatte laster uden kombination, og gemte resultater fra før', () => {
  assert.deepEqual(D.visteFlytning({ max_uy_mm: 5, flytning: { situation: null, max_uy_mm: 5, uy_kombination: 'De påsatte laster' } }),
    { mm: 5, art: null, kombination: 'De påsatte laster' })
  assert.deepEqual(D.visteFlytning({ max_uy_mm: 5 }), { mm: 5, art: null, kombination: null })
})

test('gentegningen sender lastafsnittene med', () => {
  const st = { ele_forces: { 1: [0, 1, 0, 0, 1, 0] }, ele_udl: { 1: [0, 0] }, ele_segs: { 1: [[[-10, -10, 1, 3]], []] }, node_disps: { 1: [0, 0, 0] } }
  assert.deepEqual(D.tegnedata(st), st)
  assert.deepEqual(D.tegnedata({ ...st, ele_bue: {}, reactions: {} }), st, 'intet andet med')
  assert.deepEqual(D.tegnedata(null), { ele_forces: {}, ele_udl: {}, ele_segs: {}, node_disps: {} })
})

// ── Toppunkter ──────────────────────────────────────────────────────────────
// En simpelt understøttet bjælke: endekræfterne er [N, V, M] med V_i = R_A.
const bjaelke = (RA, segsY, L) => ({ ele_forces: { 1: [0, RA, 0, 0, 0, 0] }, ele_segs: { 1: [segsY, []] } })
const top = (pts, k = 'M') => pts.reduce((m, p) => (Math.abs(p[k]) > Math.abs(m[k]) ? p : m))
const E1 = { id: 1, type: 'beam' }

test('M-kurven rammer toppunktet for enhver last', () => {
  const L = 6
  // To laster: 4 kN/m på det hele og 10 kN/m fra 1 til 3 m.
  // R_A = 4·3 + 20·4/6 = 25,3333. V = 0: 25,3333 − 4x − 10(x − 1) = 0 → x = 2,5238
  // M = 25,3333·x − 2x² − 5(x − 1)² = 39,5873
  let p = top(D.sampleElement(E1, L, bjaelke(12 + 40 / 3, [[-4, -4, 0, L], [-10, -10, 1, 3]], L)))
  assert.ok(Math.abs(p.x - 2.52381) < 1e-4 && Math.abs(p.M - 39.5873) < 1e-3, JSON.stringify(p))
  // Trekant 0 → 9 kN/m: R_A = wL/6 = 9, x = L/√3, M = wL²/(9√3) = 20,7846
  p = top(D.sampleElement(E1, L, bjaelke(9, [[0, -9, 0, L]], L)))
  assert.ok(Math.abs(p.x - L / Math.sqrt(3)) < 1e-6 && Math.abs(p.M - 324 / (9 * Math.sqrt(3))) < 1e-6)
  // To fulde laster (egenlast og sne): wL²/8 med w = 7 på en L, hvor midten ikke er et gitterpunkt.
  p = top(D.sampleElement(E1, L, bjaelke(21, [[-3, -3, 0, L], [-4, -4, 0, L]], L), 20))
  assert.ok(Math.abs(p.M - 7 * 36 / 8) < 1e-9)
})

test('V-kurven har toppunktet, hvor en trapezlast skifter fortegn', () => {
  // −3 → 6 kN/m over 6 m: w = 0 i x = 2, ∫ = −3 dér.
  const pts = D.sampleElement(E1, 6, bjaelke(0, [[-3, 6, 0, 6]], 6), 20)
  assert.ok(pts.some(p => Math.abs(p.x - 2) < 1e-9 && Math.abs(p.V + 3) < 1e-9))
})

test('indhyldningen har hver kombinations toppunkt', () => {
  const a = { state: bjaelke(0, [], 6) }, b = { state: bjaelke(9, [[0, -9, 0, 6]], 6) }
  // Den første kombination er tom og har ingen toppunkter at låne ud.
  const env = D.envelopeSamples(E1, 6, [a, b])
  const mx = Math.max(...env.map(p => p.Mmax))
  assert.ok(Math.abs(mx - 324 / (9 * Math.sqrt(3))) < 1e-6, `${mx}`)
})
