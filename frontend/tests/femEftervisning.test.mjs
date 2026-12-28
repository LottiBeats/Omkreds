import test from 'node:test'
import assert from 'node:assert/strict'
import { soejleKandidater, traeSnitkraefter, varighedAfLed } from '../src/lib/femEftervisning.js'

test('forskydningen beholder sin egen lastvarighed og sit eget element', () => {
  // Moment: vind 12/1,1 = 10,9 > lager 7/0,7 = 10. Forskydning: lager 14/0,7 = 20 > vind 15/1,1 = 13,6.
  const el1 = { 1: { M_Ed_kNm: 12, duration: 'instant', combo: 'V', V_Ed_kN: 15, V_duration: 'instant', V_combo: 'V' } }
  const el2 = { 1: { M_Ed_kNm: 7, duration: 'long', combo: 'E', V_Ed_kN: 14, V_duration: 'long', V_combo: 'E' } }
  const t = traeSnitkraefter([el1, el2])[1]
  assert.deepEqual([t.M_Ed_kNm, t.duration, t.V_Ed_kN, t.V_duration], [12, 'instant', 14, 'long'])
})

test('uden kombinationer gælder brugerens lastvarighed', () => {
  assert.equal(varighedAfLed({}, {}, [1], 'medium'), 'medium')
  assert.equal(varighedAfLed({ 1: { 2: { M_Ed_kNm: 3, duration: 'long' } } }, {}, [1], 'medium'), 'long')
})

test('søjlen prøves for hver kombination, der kan være den værste', () => {
  const p = (name, Nc, M, duration = 'short') => ({ name, Nc, M, duration })
  // C er hverken størst i N, i M eller i den ligevægtede sum, men kan styre.
  const per = [p('A', 100, 0), p('B', 0.6, 50), p('C', 90, 12), p('D', 60, 30), p('E', 50, 20)]
  assert.deepEqual(soejleKandidater(per, false, 1, 0.5).map(x => x.name).sort(), ['A', 'B', 'C', 'D'])
  // Træ: 0,8 gange kræfterne med k_mod 0,6 er værre end de fulde med 1,1.
  const t = [p('V', 100, 10, 'instant'), p('G', 80, 8, 'permanent')]
  assert.deepEqual(soejleKandidater(t, true, 1, 0.5).map(x => x.name), ['G'])
  assert.deepEqual(soejleKandidater(t, false, 1, 0.5).map(x => x.name), ['V'])
})
