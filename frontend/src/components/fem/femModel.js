/**
 * femModel.js — editing operations on a 2D frame model.
 *
 * The model is the FEM block's own data, unchanged:
 *   nodes      [{ id, x, y }]                                   metres, y up
 *   elements   [{ id, ni, nj, type: 'beam'|'truss',
 *                 release: 'none'|'start'|'end'|'both',
 *                 member_id, material, section, grade }]       or raw E_GPa/A_cm2/Iz_cm4
 *   supports   [{ node_id, ux, uy, rz }]
 *   loads      [{ type: 'nodal', node_id, Fx_kN, Fy_kN, Mz_kNm, lc }
 *               { type: 'udl', target: 'member'|'elem', member_id|elem_id,
 *                 direction, value_kNm, x1?, x2?, value_end_kNm?, lc }]
 *   load_cases [{ nr, navn, kategori, gruppe? }]
 *   equal_dofs [{ r_node, c_node, dofs }]
 *
 * Every function takes a model and returns a new one; nothing is mutated, so
 * the editor's undo (which keeps previous block data) just works.
 */

export const EPS = 1e-6

const nextId = (list, key = 'id') => list.reduce((m, x) => Math.max(m, Number(x[key]) || 0), 0) + 1

export function emptyModel() {
  return { nodes: [], elements: [], supports: [], loads: [], load_cases: [], equal_dofs: [] }
}

export function pick(d) {
  return {
    nodes:      d.nodes      ?? [],
    elements:   d.elements   ?? [],
    supports:   d.supports   ?? [],
    loads:      d.loads      ?? [],
    load_cases: d.load_cases ?? [],
    equal_dofs: d.equal_dofs ?? [],
  }
}

export const round = (v, step = 1e-4) => Math.round(v / step) * step

export function nodeAt(m, x, y, tol = 1e-4) {
  return m.nodes.find(n => Math.abs(n.x - x) < tol && Math.abs(n.y - y) < tol) ?? null
}

/** Add a node, or return the one already at that point. */
export function addNode(m, x, y) {
  const hit = nodeAt(m, x, y)
  if (hit) return { model: m, id: hit.id }
  const id = nextId(m.nodes)
  return { model: { ...m, nodes: [...m.nodes, { id, x: round(x), y: round(y) }] }, id }
}

export function elementLength(m, el) {
  const a = m.nodes.find(n => n.id === el.ni), b = m.nodes.find(n => n.id === el.nj)
  return a && b ? Math.hypot(b.x - a.x, b.y - a.y) : 0
}

/**
 * Add a member between two nodes. A drawn member is one member (its own
 * member_id); it may later be split into several elements at nodes, which
 * keeps the member_id so design and reporting still see one rafter.
 */
export function addElement(m, ni, nj, props = {}) {
  if (ni === nj) return { model: m, id: null }
  const dup = m.elements.find(e => (e.ni === ni && e.nj === nj) || (e.ni === nj && e.nj === ni))
  if (dup) return { model: m, id: dup.id }
  const id = nextId(m.elements)
  const member_id = nextId(m.elements, 'member_id')
  const el = { id, ni, nj, type: 'beam', release: 'none', member_id, ...props }
  return { model: { ...m, elements: [...m.elements, el] }, id }
}

/** Parameter t ∈ (0,1) of the closest point on an element, and the distance to it. */
export function projectOnElement(m, el, x, y) {
  const a = m.nodes.find(n => n.id === el.ni), b = m.nodes.find(n => n.id === el.nj)
  if (!a || !b) return null
  const dx = b.x - a.x, dy = b.y - a.y
  const L2 = dx * dx + dy * dy
  if (L2 < EPS) return null
  const t = Math.max(0, Math.min(1, ((x - a.x) * dx + (y - a.y) * dy) / L2))
  const px = a.x + t * dx, py = a.y + t * dy
  return { t, x: px, y: py, dist: Math.hypot(x - px, y - py) }
}

const releaseAt = (rel, end) => rel === 'both' || rel === end
const releaseOf = (s, e) => (s && e ? 'both' : s ? 'start' : e ? 'end' : 'none')

const tal = (v, std) => (v == null || v === '' ? std : Number(v))
const r6 = (v) => Math.round(v * 1e6) / 1e6

/**
 * En last på et element af længden L, delt i afstanden s fra i-enden:
 * [lasten på første del, lasten på anden del], null hvor den ikke når ud.
 *
 * Før fik begge dele en kopi: en punktlast på 20 kN blev til 40, og en
 * trapezlast begyndte forfra i den nye knude.
 */
function delElementlast(ld, s, L) {
  if (ld.type === 'point') {
    const a = tal(ld.a, L / 2)
    return a <= s + 1e-9 ? [{ ...ld, a: r6(a) }, null] : [null, { ...ld, a: r6(a - s) }]
  }
  const x1 = tal(ld.x1, 0), x2 = tal(ld.x2, L)
  const trapez = ld.value_end_kNm != null && ld.value_end_kNm !== ''
  // Konstant over hele stangen: den samme last på begge dele.
  if (!trapez && x1 <= 1e-9 && x2 >= L - 1e-9) return [ld, ld]
  const w1 = tal(ld.value_kNm, 0), w2 = trapez ? Number(ld.value_end_kNm) : w1
  const w = (x) => (x2 - x1 > 1e-12 ? w1 + (w2 - w1) * (x - x1) / (x2 - x1) : w1)
  const del = (fra, til) => {
    const a = Math.max(x1, fra), b = Math.min(x2, til)
    if (b - a <= 1e-9) return null
    const ud = { ...ld }
    delete ud.x1; delete ud.x2
    if (a - fra > 1e-9) ud.x1 = r6(a - fra)
    if (til - b > 1e-9) ud.x2 = r6(b - fra)
    if (trapez) { ud.value_kNm = r6(w(a)); ud.value_end_kNm = r6(w(b)) }
    return ud
  }
  return [del(0, s), del(s, L)]
}

/**
 * Split an element at the point (x, y) on it: the first part keeps the id and
 * the start release, the second gets a new id and the end release. Both keep
 * the member_id, section and material. A load aimed at the old element is cut
 * at the new node, so the two parts together carry what the one did.
 */
export function splitElement(m, elemId, x, y) {
  const el = m.elements.find(e => e.id === elemId)
  if (!el) return { model: m, nodeId: null }
  const { model: m1, id: k } = addNode(m, x, y)
  if (k === el.ni || k === el.nj) return { model: m1, nodeId: k }
  const newId = nextId(m1.elements)
  const first  = { ...el, nj: k, release: releaseOf(releaseAt(el.release, 'start'), false) }
  const second = { ...el, id: newId, ni: k, release: releaseOf(false, releaseAt(el.release, 'end')) }
  const elements = m1.elements.flatMap(e => (e.id === el.id ? [first, second] : [e]))
  const n1 = m1.nodes.find(n => n.id === el.ni), nk = m1.nodes.find(n => n.id === k)
  const L = elementLength(m1, el), sk = Math.hypot(nk.x - n1.x, nk.y - n1.y)
  const loads = m1.loads.flatMap(l => {
    if ((l.target ?? 'elem') !== 'elem' || l.elem_id !== el.id || l.type === 'nodal') return [l]
    const [a, b] = delElementlast(l, sk, L)
    return [...(a ? [a] : []), ...(b ? [{ ...b, elem_id: newId }] : [])]
  })
  return { model: { ...m1, elements, loads }, nodeId: k }
}

/** Toggle a moment release at one end of an element, by the node it touches. */
export function toggleRelease(m, elemId, nodeId) {
  return {
    ...m,
    elements: m.elements.map(e => {
      if (e.id !== elemId) return e
      const s = releaseAt(e.release, 'start'), en = releaseAt(e.release, 'end')
      if (e.ni === nodeId) return { ...e, release: releaseOf(!s, en) }
      if (e.nj === nodeId) return { ...e, release: releaseOf(s, !en) }
      return e
    }),
  }
}

/** Is there a hinge at this node (some, but not all, beam ends released)? */
export function hasNodeHinge(m, nodeId) {
  const ends = m.elements.filter(e => (e.type ?? 'beam') === 'beam' && (e.ni === nodeId || e.nj === nodeId))
  return ends.some(e => releaseAt(e.release, e.ni === nodeId ? 'start' : 'end'))
}

/**
 * Hinge at a node, as RFEM models it: every beam end at the node is released
 * except one, which keeps the node's rotation stiff. Releasing all of them
 * leaves the rotation undefined and the backend rejects the model.
 * Toggling again removes every release at the node.
 */
export function toggleNodeHinge(m, nodeId) {
  const touching = m.elements.filter(e => (e.type ?? 'beam') === 'beam' && (e.ni === nodeId || e.nj === nodeId))
  if (touching.length < 2) return m
  const on = hasNodeHinge(m, nodeId)
  const keep = touching[0].id
  return {
    ...m,
    elements: m.elements.map(e => {
      if (!touching.some(t => t.id === e.id)) return e
      const atStart = e.ni === nodeId
      const s = releaseAt(e.release, 'start'), en = releaseAt(e.release, 'end')
      const want = on ? false : e.id !== keep
      return { ...e, release: atStart ? releaseOf(want, en) : releaseOf(s, want) }
    }),
  }
}

export const SUPPORT_TYPES = [
  { key: 'fixed',  label: 'Indspændt',        ux: true,  uy: true,  rz: true },
  { key: 'pinned', label: 'Charnier (fast)',  ux: true,  uy: true,  rz: false },
  { key: 'roller', label: 'Rulle (lodret)',   ux: false, uy: true,  rz: false },
  { key: 'rollerx',label: 'Rulle (vandret)',  ux: true,  uy: false, rz: false },
]

export function supportType(s) {
  if (!s) return null
  return SUPPORT_TYPES.find(t => t.ux === !!s.ux && t.uy === !!s.uy && t.rz === !!s.rz)?.key ?? 'custom'
}

export function setSupport(m, nodeId, typeKey) {
  const others = m.supports.filter(s => s.node_id !== nodeId)
  if (!typeKey) return { ...m, supports: others }
  const t = SUPPORT_TYPES.find(x => x.key === typeKey)
  return { ...m, supports: [...others, { node_id: nodeId, ux: t.ux, uy: t.uy, rz: t.rz }] }
}

/** Next support type in the cycle, for clicking a node repeatedly. */
export function cycleSupport(m, nodeId) {
  const cur = supportType(m.supports.find(s => s.node_id === nodeId))
  const order = ['pinned', 'roller', 'fixed', 'rollerx', null]
  const i = cur ? order.indexOf(cur) : -1
  return setSupport(m, nodeId, order[(i + 1) % order.length])
}

/** Delete nodes, elements and loads — and everything that pointed at them. */
export function deleteSelection(m, sel) {
  const nodeIds = new Set(sel.filter(s => s.kind === 'node').map(s => s.id))
  const elemIds = new Set(sel.filter(s => s.kind === 'elem').map(s => s.id))
  const loadIdx = new Set(sel.filter(s => s.kind === 'load').map(s => s.id))
  const elements = m.elements.filter(e => !elemIds.has(e.id) && !nodeIds.has(e.ni) && !nodeIds.has(e.nj))
  const alive = new Set(elements.map(e => e.id))
  const members = new Set(elements.map(e => e.member_id))
  // A node left with no element and no support is debris — take it too.
  const used = new Set(elements.flatMap(e => [e.ni, e.nj]))
  const nodes = m.nodes.filter(n => !nodeIds.has(n.id) && (used.has(n.id) || m.supports.some(s => s.node_id === n.id && !nodeIds.has(n.id))))
  const liveNode = new Set(nodes.map(n => n.id))
  const loads = m.loads.filter((l, i) => {
    // Loads from "Laster på rammen" are removed there, not here.
    if (loadIdx.has(i)) return l.kilde === 'rammelaster'
    if (l.type === 'nodal') return liveNode.has(l.node_id)
    if ((l.target ?? 'elem') === 'member') return members.has(l.member_id)
    return alive.has(l.elem_id)
  })
  return {
    ...m, nodes, elements, loads,
    supports: m.supports.filter(s => liveNode.has(s.node_id)),
    equal_dofs: m.equal_dofs.filter(q => liveNode.has(q.r_node) && liveNode.has(q.c_node)),
  }
}

export function updateNode(m, id, patch) {
  return { ...m, nodes: m.nodes.map(n => (n.id === id ? { ...n, ...patch } : n)) }
}

export function updateElements(m, ids, patch) {
  const set = new Set(ids)
  return { ...m, elements: m.elements.map(e => (set.has(e.id) ? { ...e, ...patch } : e)) }
}

/** Everything in a member, for "select the whole rafter". */
export function memberElements(m, memberId) {
  return m.elements.filter(e => e.member_id === memberId)
}

export function bounds(m) {
  if (!m.nodes.length) return { minX: 0, minY: 0, maxX: 10, maxY: 5 }
  const xs = m.nodes.map(n => n.x), ys = m.nodes.map(n => n.y)
  return { minX: Math.min(...xs), maxX: Math.max(...xs), minY: Math.min(...ys), maxY: Math.max(...ys) }
}

/**
 * Smelt knude `fra` sammen med knude `til`: alt, der pegede på `fra`, peger
 * nu på `til`. En knude trukket oven i en anden gav før to knuder i det samme
 * punkt, der ikke var forbundet, og ingen advarsel — konstruktionen var delt
 * i to uden at nogen kunne se det. Stænger mellem de to (længde nul) fjernes
 * med deres laster; understøtninger lægges sammen (den stiveste pr. retning).
 */
export function mergeNodes(m, fra, til) {
  if (fra === til) return m
  const swap = (id) => (id === fra ? til : id)
  const elements0 = m.elements.map(e => ({ ...e, ni: swap(e.ni), nj: swap(e.nj) }))
  const nul = new Set(elements0.filter(e => e.ni === e.nj).map(e => e.id))
  const elements = elements0.filter(e => !nul.has(e.id))
  const members = new Set(elements.map(e => e.member_id))
  const loads = m.loads
    .map(l => (l.type === 'nodal' && l.node_id === fra ? { ...l, node_id: til } : l))
    .filter(l => {
      if (l.type === 'nodal') return true
      if ((l.target ?? 'elem') === 'member') return members.has(l.member_id)
      return !nul.has(l.elem_id)
    })
  const sFra = m.supports.find(s => s.node_id === fra)
  const sTil = m.supports.find(s => s.node_id === til)
  let supports = m.supports.filter(s => s.node_id !== fra && s.node_id !== til)
  if (sFra || sTil) {
    supports = [...supports, {
      ...(sTil ?? sFra), node_id: til,
      ux: !!(sFra?.ux || sTil?.ux), uy: !!(sFra?.uy || sTil?.uy), rz: !!(sFra?.rz || sTil?.rz),
    }]
  }
  const equal_dofs = (m.equal_dofs ?? [])
    .map(q => ({ ...q, r_node: swap(q.r_node), c_node: swap(q.c_node) }))
    .filter(q => q.r_node !== q.c_node)
  return { ...m, nodes: m.nodes.filter(n => n.id !== fra), elements, loads, supports, equal_dofs }
}

/**
 * Steder, hvor tegningen ser forbundet ud, men modellen ikke er det:
 * to stænger, der krydser uden en fælles knude, og en knude, der ligger på en
 * stang uden at være en af dens ender. Begge regnes som adskilte, og intet i
 * resultatet siger det. Returnerer korte tekster til en advarsel.
 */
export function uforbundne(m) {
  const nb = Object.fromEntries(m.nodes.map(n => [n.id, n]))
  const seg = m.elements.map(e => ({ e, a: nb[e.ni], b: nb[e.nj] })).filter(s => s.a && s.b)
  const ud = []
  const tol = 1e-6
  // Knude på en stang
  for (const s of seg) {
    const dx = s.b.x - s.a.x, dy = s.b.y - s.a.y, L2 = dx * dx + dy * dy
    if (L2 < tol) continue
    for (const n of m.nodes) {
      if (n.id === s.e.ni || n.id === s.e.nj) continue
      const t = ((n.x - s.a.x) * dx + (n.y - s.a.y) * dy) / L2
      if (t <= 1e-6 || t >= 1 - 1e-6) continue
      const px = s.a.x + t * dx, py = s.a.y + t * dy
      if (Math.hypot(n.x - px, n.y - py) < 1e-4) ud.push(`Knude ${n.id} ligger på stang ${s.e.id} uden at være forbundet med den`)
    }
  }
  // Krydsende stænger
  for (let i = 0; i < seg.length; i++) {
    for (let j = i + 1; j < seg.length; j++) {
      const p = seg[i], q = seg[j]
      if ([p.e.ni, p.e.nj].some(x => x === q.e.ni || x === q.e.nj)) continue
      const r = { x: p.b.x - p.a.x, y: p.b.y - p.a.y }, sv = { x: q.b.x - q.a.x, y: q.b.y - q.a.y }
      const den = r.x * sv.y - r.y * sv.x
      if (Math.abs(den) < 1e-12) continue
      const qp = { x: q.a.x - p.a.x, y: q.a.y - p.a.y }
      const t = (qp.x * sv.y - qp.y * sv.x) / den, u = (qp.x * r.y - qp.y * r.x) / den
      if (t > 1e-6 && t < 1 - 1e-6 && u > 1e-6 && u < 1 - 1e-6) ud.push(`Stang ${p.e.id} og ${q.e.id} krydser uden en fælles knude`)
    }
  }
  return ud
}

/**
 * Skæringspunkterne mellem en linje gennem p1 og p2 og stængerne:
 * [{ x, y, s }] sorteret efter s, positionen langs linjen (0 i p1, 1 i p2).
 * Med `uendelig` (standard) regnes linjen ud over p1 og p2 -- en vandret linje
 * i en højde skal skære hele modellen, ikke kun det stykke, der blev tegnet.
 * Stænger, der ligger på selve linjen, giver ingen skæring. Et punkt, flere
 * stænger mødes i (en knude), tælles én gang.
 */
export function skaeringer(m, p1, p2, { uendelig = true } = {}) {
  const ux = p2.x - p1.x, uy = p2.y - p1.y
  if (Math.hypot(ux, uy) < EPS) return []
  const byId = Object.fromEntries(m.nodes.map(n => [n.id, n]))
  const ud = []
  for (const el of m.elements) {
    const a = byId[el.ni], b = byId[el.nj]
    if (!a || !b) continue
    const vx = b.x - a.x, vy = b.y - a.y
    const d = ux * vy - uy * vx
    if (Math.abs(d) < EPS) continue                       // parallel eller på linjen
    const wx = a.x - p1.x, wy = a.y - p1.y
    const s = (wx * vy - wy * vx) / d                     // langs linjen
    const t = (wx * uy - wy * ux) / d                     // langs stangen
    if (t < -EPS || t > 1 + EPS) continue
    if (!uendelig && (s < -EPS || s > 1 + EPS)) continue
    const x = round(p1.x + s * ux), y = round(p1.y + s * uy)
    if (!ud.some(p => Math.hypot(p.x - x, p.y - y) < 1e-4)) ud.push({ x, y, s })
  }
  return ud.sort((a, b) => a.s - b.s)
}

/**
 * Knuder, hvor linjen gennem p1 og p2 skærer stængerne: stænger deles i
 * skæringspunkterne, og et punkt, der allerede er en knude, genbruges.
 * Med `stang` tegnes der også en stang langs linjen fra første til sidste
 * skæring, delt i knuderne (fx et hanebånd i en bestemt højde), med `props`
 * som tværsnit og materiale.
 * Returnerer { model, nodeIds, nye } -- nye er antallet af nye knuder.
 */
export function skaerLinje(m, p1, p2, { uendelig = true, stang = false, props = {} } = {}) {
  const punkter = skaeringer(m, p1, p2, { uendelig })
  let model = m
  const nodeIds = []
  let nye = 0
  for (const p of punkter) {
    const foer = model.nodes.length
    const hit = nodeAt(model, p.x, p.y)
    if (hit) { nodeIds.push(hit.id); continue }
    // Den stang, punktet ligger på i den model, vi er nået til (en tidligere
    // deling kan have givet den et nyt id).
    const el = model.elements.find(e => {
      const pr = projectOnElement(model, e, p.x, p.y)
      return pr && pr.dist < 1e-4 && pr.t > EPS && pr.t < 1 - EPS
    })
    const r = el ? splitElement(model, el.id, p.x, p.y) : { ...addNode(model, p.x, p.y), nodeId: null }
    model = r.model
    nodeIds.push(r.nodeId ?? r.id)
    if (model.nodes.length > foer) nye++
  }
  if (stang && nodeIds.length >= 2) {
    // Én stang (ét member_id) langs hele linjen, delt i elementer i knuderne,
    // så dimensioneringen ser ét hanebånd og ikke fem småstykker.
    const member_id = nextId(model.elements, 'member_id')
    for (let i = 1; i < nodeIds.length; i++) {
      const foer = model.elements.length
      const r = addElement(model, nodeIds[i - 1], nodeIds[i], props)
      model = r.model
      // Kun en ny stang får det fælles member_id; findes stangen allerede, røres den ikke.
      if (model.elements.length > foer) model = { ...model, elements: model.elements.map(e => (e.id === r.id ? { ...e, member_id } : e)) }
    }
  }
  return { model, nodeIds, nye }
}
