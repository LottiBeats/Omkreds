// Kører skærmens egen kode for test_fem_hele_kaeden.py: del og vend stænger,
// fold lasterne ud som ved "Beregn", og aflæs kurverne som på skærmen.
// Ind på stdin: {"udfold": [{model, del: [[elem, x, y]], vend: [elem]}]}
//          eller {"kurver": [{nodes, elements, state}]}
import { readFileSync } from 'node:fs'
const fem = new URL('../../frontend/src/components/fem/', import.meta.url)
const { splitElement, elementLength } = await import(new URL('femModel.js', fem))
const { expandLoads, flipElements } = await import(new URL('femLoads.js', fem))
const { sampleElement } = await import(new URL('femDiagrams.js', fem))

const ind = JSON.parse(readFileSync(0, 'utf8'))
const ud = {}
if (ind.udfold) ud.udfold = ind.udfold.map(({ model, del = [], vend = [] }) => {
  let m = model
  for (const [e, x, y] of del) m = splitElement(m, e, x, y).model
  if (vend.length) m = flipElements(m, vend)
  return { ...m, loads: expandLoads(m.loads, m.elements, m.nodes) }
})
if (ind.kurver) ud.kurver = ind.kurver.map(({ nodes, elements, state }) => {
  const top = { N: 0, V: 0, M: 0 }
  for (const el of elements)
    for (const p of sampleElement(el, elementLength({ nodes }, el), state) ?? [])
      for (const k of ['N', 'V', 'M']) top[k] = Math.max(top[k], Math.abs(p[k]))
  return top
})
process.stdout.write(JSON.stringify(ud))
