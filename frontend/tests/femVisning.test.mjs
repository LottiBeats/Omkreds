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
