/**
 * femDiagrams.js — N, V and M along each element, from a stored result.
 *
 * The backend keeps what it takes to draw every combination again without
 * solving again (`diagram_state`: local end forces, distributed loads as
 * segments, node displacements). These are the same expressions it uses for
 * the report figures (general_frame_fem.section_forces_2d and
 * stanglaster.snitkraefter), so the curves on screen and the curves in the
 * PDF describe one calculation:
 *
 *     N(x) = −N_i − ∫₀ˣ w_x dt
 *     V(x) =  V_i + ∫₀ˣ w_y dt
 *     M(x) = −M_i + V_i·x + ∫₀ˣ (x − t)·w_y dt
 *
 * Segments are [w_start, w_end, a, b] with w linear between a and b.
 */

const GAUSS = [[-Math.sqrt(3 / 5), 5 / 9], [0, 8 / 9], [Math.sqrt(3 / 5), 5 / 9]]

function clip(seg, L) {
  const [w1, w2, oa, ob] = seg.map(Number)
  const a = Math.max(0, oa), b = Math.min(L, ob)
  if (b - a <= 1e-12 || ob - oa <= 1e-12) return null
  const wAt = (x) => w1 + (w2 - w1) * (x - oa) / (ob - oa)
  return [wAt(a), wAt(b), a, b]
}

function integrate(seg, x0, x1, f) {
  if (x1 - x0 <= 1e-15) return 0
  const [w1, w2, a, b] = seg
  const w = (t) => w1 + (w2 - w1) * (t - a) / (b - a)
  const m = 0.5 * (x0 + x1), h = 0.5 * (x1 - x0)
  let s = 0
  for (const [xi, wg] of GAUSS) { const t = m + h * xi; s += wg * w(t) * f(t) }
  return s * h
}

export function sectionForces(pl, x, segsY, segsX, L) {
  const [Ni, Vi, Mi] = pl
  let sumY = 0, momY = 0, sumX = 0
  for (const raw of segsY ?? []) {
    const s = clip(raw, L); if (!s) continue
    const oe = Math.min(x, s[3]); if (oe <= s[2]) continue
    sumY += integrate(s, s[2], oe, () => 1)
    momY += integrate(s, s[2], oe, (t) => x - t)
  }
  for (const raw of segsX ?? []) {
    const s = clip(raw, L); if (!s) continue
    const oe = Math.min(x, s[3]); if (oe > s[2]) sumX += integrate(s, s[2], oe, () => 1)
  }
  return { N: -Ni - sumX, V: Vi + sumY, M: -Mi + Vi * x + momY }
}

const lasterPaa = (el, L, state) => {
  const segs = state.ele_segs?.[String(el.id)]
  if (segs) return segs
  const u = state.ele_udl?.[String(el.id)]
  return u ? [[[u[0], u[0], 0, L]], [[u[1], u[1], 0, L]]] : [[], []]
}

/**
 * Hvor N, V eller M kan have sit maksimum. Samme regel som stanglaster.
 * toppunkter i backenden: lasten er stykkevis lineær, så M topper, hvor
 * V = 0, V og N, hvor den samlede last skifter fortegn, og ellers ved et knæk.
 * Alle laster regnes sammen; et toppunkt pr. last er et forkert sted.
 */
function toppunkter(pl, L, segsY, segsX) {
  const klip = segsY.map(s => clip(s, L)).filter(Boolean)
  const klipX = segsX.map(s => clip(s, L)).filter(Boolean)
  const knaek = [0, L, ...klip.flatMap(s => [s[2], s[3]]), ...klipX.flatMap(s => [s[2], s[3]])]
  const xs = [...new Set(knaek)].sort((a, b) => a - b)
  const ud = [...xs]
  for (let i = 1; i < xs.length; i++) {
    const x0 = xs[i - 1], b = xs[i] - x0
    if (b <= 1e-12) continue
    // Den samlede last på stykket: W0 i starten, hældningen k.
    const samlet = (segs) => {
      let W0 = 0, k = 0
      for (const [w1, w2, a, e] of segs) {
        if (a > x0 + b / 2 || e < x0 + b / 2) continue
        const h = (w2 - w1) / (e - a)
        k += h; W0 += w1 + h * (x0 - a)
      }
      return [W0, k]
    }
    const [W0, k] = samlet(klip)
    const V0 = sectionForces(pl, x0, segsY, segsX, L).V
    const roed = []
    if (Math.abs(k) < 1e-14) { if (Math.abs(W0) > 1e-14) roed.push(-V0 / W0) }
    else {
      const d = W0 * W0 - 2 * k * V0
      if (d >= 0) roed.push((-W0 + Math.sqrt(d)) / k, (-W0 - Math.sqrt(d)) / k)
      roed.push(-W0 / k)                                   // V's toppunkt
    }
    const [WX, kx] = samlet(klipX)
    if (Math.abs(kx) > 1e-14) roed.push(-WX / kx)          // N's toppunkt
    for (const u of roed) if (u > 0 && u < b) ud.push(x0 + u)
  }
  return ud
}

/** Hvor kurven skal aflæses: et gitter, begge sider af hvert knæk, og toppunkterne. */
function aflaesninger(el, L, state, n) {
  const pl = state?.ele_forces?.[String(el.id)]
  if (!pl) return []
  if ((el.type ?? 'beam') === 'truss') return [0, L]
  const [sy, sx] = lasterPaa(el, L, state)
  const xs = Array.from({ length: n }, (_, i) => (L * i) / (n - 1))
  for (const seg of [...sy, ...sx]) {
    for (const x of [seg[2], seg[3]]) {
      if (x > 0 && x < L) xs.push(Math.max(0, x - 1e-7), Math.min(L, x + 1e-7))
    }
  }
  return [...new Set([...xs, ...toppunkter(pl, L, sy, sx)])].sort((a, b) => a - b)
}

function aflaes(el, L, state, xs) {
  const pl = state.ele_forces[String(el.id)]
  if ((el.type ?? 'beam') === 'truss') return xs.map(x => ({ x, N: -pl[0], V: 0, M: 0 }))
  const [sy, sx] = lasterPaa(el, L, state)
  return xs.map(x => ({ x, ...sectionForces(pl, x, sy, sx, L) }))
}

/**
 * Samples along one element: [{ x, N, V, M }]. Segment ends are added (just
 * either side) so a jump in V at a partial load shows as a jump, and the
 * peaks, so the largest value on the curve is the one in the table.
 */
export function sampleElement(el, L, state, n = 21) {
  if (!state?.ele_forces?.[String(el.id)]) return null
  return aflaes(el, L, state, aflaesninger(el, L, state, n))
}

/**
 * Is this state a ultimate-limit-state result? A combination with no
 * situation is one (that is how every model was solved before the
 * serviceability combinations existed).
 */
export const isUls = (st) => !st.situation || String(st.situation).startsWith('uls')

export const SITUATION_LABEL = {
  sls_karakteristisk: 'Anvendelse, karakteristisk',
  sls_hyppig:         'Anvendelse, hyppig',
  sls_kvasi:          'Anvendelse, kvasipermanent',
}

/**
 * Den lodrette flytning, resultatlinjen viser, og hvor den kommer fra.
 * Serveren har valgt den: anvendelsens, når den er regnet (summary.flytning).
 * max_uy_mm ved siden af M_max er fra brudkombinationen med størst moment.
 */
export function visteFlytning(summary) {
  const f = summary?.flytning
  if (!f) return { mm: summary?.max_uy_mm, art: null, kombination: summary?.kombination ?? null }
  return {
    mm: f.max_uy_mm,
    art: SITUATION_LABEL[f.situation] ?? (f.situation === 'uls' ? 'Brud' : f.situation ?? null),
    kombination: f.uy_kombination ?? null,
  }
}

/**
 * Det, serveren skal bruge for at tegne et resultat igen. Dellaster,
 * trapezlaster og punktlaster findes kun i ele_segs; ele_udl er (0, 0) for dem.
 */
export const tegnedata = (state) => ({
  ele_forces: state?.ele_forces ?? {},
  ele_udl:    state?.ele_udl    ?? {},
  ele_segs:   state?.ele_segs   ?? {},
  node_disps: state?.node_disps ?? {},
})

/** All the results a stored FEM block offers, as named states. */
export function resultStates(summary) {
  if (!summary) return []
  const combos = summary.combo_figs ?? []
  if (combos.length) return combos.map(c => ({ name: c.name, state: c.state, situation: c.situation ?? null }))
  return summary.diagram_state ? [{ name: 'Beregning', state: summary.diagram_state }] : []
}

/**
 * Min/max envelope over the given states, point by point, with sign — so the
 * largest sagging and the largest hogging moment are both on the drawing,
 * instead of one |M| that could come from either.
 */
export function envelopeSamples(el, L, states) {
  const med = states.map(s => s.state).filter(st => st?.ele_forces?.[String(el.id)])
  if (!med.length) return null
  // Alle kombinationer aflæses de samme steder: hver enkelts knæk og toppunkter.
  const xs = [...new Set(med.flatMap(st => aflaesninger(el, L, st, 21)))].sort((a, b) => a - b)
  const per = med.map(st => aflaes(el, L, st, xs))
  return xs.map((x, i) => {
    const o = { x }
    for (const k of ['N', 'V', 'M']) {
      const v = per.map(c => c[i][k])
      o[k + 'max'] = Math.max(...v); o[k + 'min'] = Math.min(...v)
    }
    return o
  })
}
