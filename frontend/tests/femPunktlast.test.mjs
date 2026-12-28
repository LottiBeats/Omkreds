// En punktlast sendes til løseren som en linjelast over et ganske kort stykke.
// Kraften i det stykke skal være P, uanset stangens længde og lastens sted.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { expandLoads } from '../src/components/fem/femLoads.js'

test('linjelasten under en punktlast har kraften P', () => {
  // Afrundingen af x1/x2 til 1e-6 m er op til 1 % af stykket (L/20000).
  for (const L of [0.8, 1, 2.35, 3, 4.123, 5.148, 6, 12.7]) {
    for (const a of [0.1, L / 3, 0.4567, L - 0.01, L]) {
      const [p] = expandLoads([{ type: 'point', target: 'elem', elem_id: 1, value_kN: 20, a }],
        [{ id: 1, ni: 1, nj: 2 }], [{ id: 1, x: 0, y: 0 }, { id: 2, x: L, y: 0 }])
      const F = p.value_kNm * (p.x2 - p.x1)
      assert.ok(Math.abs(F - 20) < 1e-6, `L = ${L}, a = ${a}: ${F} kN`)
      assert.ok(p.x1 >= 0 && p.x2 <= L + 1e-9)
      assert.equal(p.punkt_kN, 20)
    }
  }
})
