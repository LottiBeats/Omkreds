/**
 * femEftervisning.js — hvilke snitkræfter et led i rammen eftervises for.
 *
 * Rene funktioner. For træ er det ikke den største kraft, der styrer, men den
 * største kraft/k_mod (EN 1995-1-1 §2.2.3), og moment og forskydning kan have
 * hver sin kombination og hver sin lastvarighed.
 */

// EN 1995-1-1 tabel 3.1, som _KMOD i backend/general_frame_fem.py.
export const KMOD_TIMBER = {
  1: { permanent: 0.6, long: 0.7, medium: 0.8, short: 0.9, instant: 1.1 },
  2: { permanent: 0.6, long: 0.7, medium: 0.8, short: 0.9, instant: 1.1 },
  3: { permanent: 0.5, long: 0.55, medium: 0.65, short: 0.7, instant: 0.9 },
}
const kmod = (sc, dur) => KMOD_TIMBER[sc]?.[dur] ?? 0.9

/**
 * Elementernes træ-indhyldninger samlet til leddets, pr. anvendelsesklasse:
 * momentet fra elementet med størst M/k_mod og forskydningen fra det med
 * størst V/k_mod. De er sjældent det samme element.
 */
export function traeSnitkraefter(indhyldninger) {
  const ud = {}
  for (const sc of [1, 2, 3]) {
    const alle = indhyldninger.map(t => t?.[sc]).filter(Boolean)
    if (!alle.length) continue
    const m = alle.reduce((a, b) => (b.M_Ed_kNm / kmod(sc, b.duration) > a.M_Ed_kNm / kmod(sc, a.duration) ? b : a))
    const vdur = t => t.V_duration ?? t.duration
    const v = alle.reduce((a, b) => (b.V_Ed_kN / kmod(sc, vdur(b)) > a.V_Ed_kN / kmod(sc, vdur(a)) ? b : a))
    ud[sc] = { ...m, V_Ed_kN: v.V_Ed_kN, V_duration: vdur(v), V_combo: v.V_combo ?? v.combo }
  }
  return ud
}

/** Lastvarigheden for et led; uden kombinationer den, brugeren har valgt. */
export function varighedAfLed(timberEnvelope, envelope, elemIds, valgt) {
  const t = traeSnitkraefter(elemIds.map(id => timberEnvelope[id]))[2]
  return t?.duration ?? envelope[elemIds[0]]?.M_duration ?? valgt
}

/**
 * De kombinationer, en søjleeftervisning kan være styret af. Udnyttelsen
 * vokser med både tryk og moment, så en kombination, hvor en anden er mindst
 * lige så stor i begge (for træ divideret med k_mod), kan ikke styre. Resten
 * prøves alle.
 */
export function soejleKandidater(per, timber, sc, minN) {
  const skala = p => (timber ? kmod(sc, p.duration) : 1)
  const alle = per.filter(p => p.Nc >= minN)
    .map(p => ({ p, n: p.Nc / skala(p), m: p.M / skala(p) }))
  return alle.filter((a, i) => !alle.some((b, j) => i !== j
    && b.n >= a.n && b.m >= a.m && (b.n > a.n || b.m > a.m || j < i))).map(a => a.p)
}
