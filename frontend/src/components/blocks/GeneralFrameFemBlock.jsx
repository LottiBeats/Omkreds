/**
 * GeneralFrameFemBlock.jsx — general 2D frame/truss FEM block
 *
 * Users define:
 *   - Nodes (id, x, y)
 *   - Elements (id, ni→nj, type, E, A, Iz, moment release)
 *   - Supports (node, ux/uy/rz)
 *   - Loads (nodal Fx/Fy/Mz or element UDL wy/wx)
 *
 * Results (from OpenSeesPy + OpsVis):
 *   - 3 matplotlib figures: deformed shape, bending moment, shear
 *   - Summary: max displacements, max moment, reactions
 */
import React, { useEffect, useRef, useState } from 'react'
import { expandLoads, loadSpan, splitMemberLoad } from '../fem/femLoads.js'
import { calcGeneralFrameFem, previewGeneralFrameFem,
         redrawGeneralFrameFemDiagrams,
         overlayGeneralFrameFemDiagrams,
         kombinationerGeneralFrameFem,
         calcTimberBeam, calcSteelBeam,
         calcTimberColumn, calcSteelColumn } from '../../api/client.js'
import { sampleElement, visteFlytning } from '../fem/femDiagrams.js'
import { maxUtilization, utilColor } from '../CalcResultView.jsx'
import Field from './Field.jsx'
import NumericInput from './NumericInput.jsx'
import ModelSketch from './ModelSketch.jsx'
import FemWorkspace from '../fem/FemWorkspace.jsx'
import { createPortal } from 'react-dom'
import { isStaleResult, hashCalcInputs } from '../../lib/calcState.js'
import { STEEL_SECTIONS } from '../../lib/staalprofiler.js'

/**
 * Handlingskategorierne. Kategorien bærer ψ og lastvarigheden — derfor står
 * de på tilfældet og ikke på den enkelte last.
 */
const KATEGORIER = [
  { value: 'permanent', label: 'G  Permanent', hint: 'Egenlast — med i hver kombination' },
  { value: 'imposed',   label: 'Q  Nyttelast', hint: 'ψ₀ = 0,7 · middel varighed' },
  { value: 'snow',      label: 'S  Sne',       hint: 'ψ₀ = 0,3 (0 når vind leder) · kort varighed' },
  { value: 'wind',      label: 'W  Vind',      hint: 'ψ₀ = 0,3 · øjeblikkelig varighed' },
]

/**
 * Én række i lasttilfælde-tabellen.
 *
 * Gruppen er RFEM's "load case relation": to tilfælde i samme gruppe
 * udelukker hinanden og kommer aldrig i den samme kombination. Står den tom,
 * hører tilfældet til sin kategori — så to vindtilfælde udelukker hinanden af
 * sig selv, hvilket er det rigtige gæt: to vindretninger lagt sammen er 70 %
 * for meget sidelast.
 */
function LasttilfaeldeRow({ t, onChange, onRemove }) {
  const erPermanent = t.kategori === 'permanent'
  return (
    <div style={{ ...s.listRow, marginTop: 4 }}>
      <span style={{ ...s.miniLabel, width: 34, paddingBottom: 5 }}>LC{t.nr}</span>
      <div style={s.fieldWrap}>
        <label style={s.miniLabel}>Navn</label>
        <input style={{ ...s.smallInput, width: 168 }}
          value={t.navn ?? ''}
          placeholder={`Lasttilfælde ${t.nr}`}
          onChange={e => onChange({ ...t, navn: e.target.value })} />
      </div>
      <div style={s.fieldWrap}>
        <label style={s.miniLabel}>Kategori</label>
        <select style={{ ...s.smallInput, width: 132 }}
          value={t.kategori ?? 'permanent'}
          title={KATEGORIER.find(k => k.value === t.kategori)?.hint}
          onChange={e => onChange({ ...t, kategori: e.target.value,
                                    gruppe: e.target.value === 'permanent'
                                      ? undefined : t.gruppe })}>
          {KATEGORIER.map(k => (
            <option key={k.value} value={k.value}>{k.label}</option>
          ))}
        </select>
      </div>
      {!erPermanent && (
        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Gruppe</label>
          <input style={{ ...s.smallInput, width: 110 }}
            value={t.gruppe ?? ''}
            placeholder={t.kategori}
            title="Tilfælde i samme gruppe udelukker hinanden. Tom = kategorien, så to vindtilfælde er alternativer af sig selv."
            onChange={e => onChange({ ...t, gruppe: e.target.value || undefined })} />
        </div>
      )}
      <span style={{ fontSize: 10.5, color: '#6E6E73', alignSelf: 'flex-end',
                     paddingBottom: 4 }}>
        {KATEGORIER.find(k => k.value === t.kategori)?.hint}
      </span>
      <button style={{ ...s.removeBtn, marginLeft: 'auto' }} onClick={onRemove}>✕</button>
    </div>
  )
}

// ── Section presets ───────────────────────────────────────────────────────────

// A section is a *reference*, not a set of numbers copied onto the element.
// The backend derives E, A and I from it, and the member check generated below
// inherits the same reference — so the analysis and the verification cannot end
// up describing different sections.
const MATERIALS = [
  { key: 'steel',  label: 'Stål',  grades: ['S235', 'S275', 'S355', 'S420'] },
  { key: 'timber', label: 'Træ',   grades: ['C18', 'C24', 'C30', 'GL24c', 'GL24h', 'GL28c', 'GL28h', 'GL30c'] },
]

// Which verification belongs with each material. Mirrors
// CHECK_TYPE_FOR_MATERIAL in backend/section_resolver.py.
const CHECK_TYPE_FOR_MATERIAL = { steel: 'steel_beam', timber: 'timber_beam' }


// Et profil, der ikke er på listen, vises som sig selv (markeret) i stedet
// for at <select> stille viser det første.
const steelOptions = (cur) => [
  ...(cur && !STEEL_SECTIONS.includes(cur) ? [<option key="_ukendt" value={cur}>{cur} (ukendt profil)</option>] : []),
  ...STEEL_SECTIONS.map(x => <option key={x}>{x}</option>),
]

// ── Tiny helpers ──────────────────────────────────────────────────────────────

function NumField({ label, val, set, width = 72, galt = false, titel }) {
  return (
    <div style={s.fieldWrap}>
      <label style={{ ...s.miniLabel, ...(galt ? { color: '#c0392b' } : {}) }}>
        {label}
      </label>
      <NumericInput
        style={{ ...s.smallInput, width,
                 ...(galt ? { borderColor: '#c0392b', background: '#fff5f4',
                              color: '#c0392b' } : {}) }}
        value={val} onChange={set} title={titel} />
    </div>
  )
}

function SectionLabel({ text }) {
  return <div style={s.sectionLabel}>{text}</div>
}

// ── Row components ────────────────────────────────────────────────────────────

function NodeRow({ node, onChange, onRemove }) {
  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <NumField label="ID"   val={node.id} set={v => onChange({ ...node, id: Math.round(v) })} width={44} />
        <NumField label="x (m)" val={node.x}  set={v => onChange({ ...node, x: v })} />
        <NumField label="y (m)" val={node.y}  set={v => onChange({ ...node, y: v })} />
      </div>
      <button onClick={onRemove} style={s.removeBtn}>✕</button>
    </div>
  )
}

// ── Member utilisation ────────────────────────────────────────────────────────
//
// The question the block exists to answer is "is 45x145 enough" — and until now
// answering it meant creating a separate check block per member, running each
// one, and reading the ratio four blocks further down. The actions are already
// exported per member; the check endpoints already accept them directly. So the
// answer belongs on the member's own row, next to the section that decides it.

/** A member with a moment release at both ends carries axial force only. */
function isAxialOnly(member) {
  return member.els.every(el =>
    el.type === 'truss' || el.release === 'both')
}

/**
 * Utilisation for one member, from the same endpoint the documented check
 * block calls — so the number on the row and the number in the report cannot
 * come from two different calculations.
 */
/**
 * Brugerens egen knæklængde for et led, som i FEM-Design og RFEM:
 * { mode: 'auto' | 'beta' | 'length', value }. 'beta' er β·L (L = leddets
 * længde), 'length' er en fast længde i m. Uden en gyldig værdi gælder den
 * automatiske.
 */
export function knaekLaengde(spec, L, auto) {
  if (!spec || !spec.mode || spec.mode === 'auto') return auto
  const v = Number(String(spec.value ?? '').replace(',', '.'))
  if (!(v > 0)) return auto
  return spec.mode === 'beta' ? v * L : v
}
const harEgen = (spec) => !!spec && spec.mode && spec.mode !== 'auto' && Number(String(spec.value ?? '').replace(',', '.')) > 0

async function beamCheck(member, actions, settings, ltb = {}) {
  const first = member.els[0] ?? {}
  const common = {
    label:   `M${member.id}`,
    span_m:  Number(member.L.toFixed(3)),
    M_Ed_kNm_direct: actions.M_max_kNm ?? 0,
    V_Ed_kN_direct:  actions.V_max_kN  ?? 0,
  }
  // Kipning følger leddets afstivning ud af planen, som søjleeftervisningen
  // gør. Før blev stålbjælken eftervist helt uden kipning og træbjælken med
  // fastholdt trykrand, uanset hvad der var valgt: en 8 m uafstivet IPE300
  // med M = 200 kNm gav η = 0,99 i stedet for ca. 3.
  const bracing = ltb.bracing ?? defaultBracing(first.material)
  const egenLT = harEgen(ltb.lt)
  const L_LT = knaekLaengde(ltb.lt, member.L, bracing === 'nodes' ? (ltb.maxElem ?? member.L) : member.L)
  if (first.material === 'timber') {
    const dims = timberDims(first.section)
    if (!dims) return { skipped: 'tværsnit kan ikke læses' }
    const blocks = await calcTimberBeam({
      ...common, b_mm: dims.b, h_mm: dims.h,
      timber_grade:  first.grade ?? 'C24',
      service_class: settings.service_class,
      load_duration: actions.M_duration ?? settings.load_duration,
      compression_edge_restrained: bracing === 'continuous' && !egenLT,
      l_ef_m: bracing === 'continuous' && !egenLT ? null : Number(L_LT.toFixed(3)),
    })
    // Beregningen gemmes med, så den kan vises, når leddet vælges i
    // modelvinduet (som "detaljerede resultater" i FEM-Design).
    return { eta: maxUtilization(blocks), blocksBeam: blocks }
  }
  const blocks = await calcSteelBeam({
    ...common, section: first.section, grade: first.grade ?? 'S355',
    ltb_restrained: false, ltb_length_m: Number(L_LT.toFixed(3)),
  })
  return { eta: maxUtilization(blocks), blocksBeam: blocks }
}

function timberDims(section) {
  const m = /^\s*(\d+(?:[.,]\d+)?)\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*$/.exec(section ?? '')
  if (!m) return null
  const a = parseFloat(m[1].replace(',', '.')), c = parseFloat(m[2].replace(',', '.'))
  return { b: Math.min(a, c), h: Math.max(a, c) }
}

/**
 * Per ultimate-limit-state combination: the largest |M|, the largest
 * compression and the largest tension anywhere in the member. N and M come
 * from the same combination — the envelope keeps them apart, so pairing the
 * envelope's N with its M could combine two load cases that never act
 * together (and its k_mod belongs to neither).
 */
function forcesPerCombination(member, states, lengthOf) {
  return states.map(st => {
    let M = 0, Nc = 0, Nt = 0
    for (const el of member.els) {
      const pts = sampleElement(el, lengthOf(el), st.state)
      if (!pts) continue
      for (const p of pts) {
        M = Math.max(M, Math.abs(p.M))
        Nc = Math.max(Nc, -p.N)          // N < 0 er tryk
        Nt = Math.max(Nt, p.N)
      }
    }
    return { name: st.name, duration: st.duration, M, Nc, Nt }
  })
}

// k_mod for konstruktionstræ, kun til at vælge kandidatkombinationer.
const KMOD_PICK = { permanent: 0.6, long: 0.7, medium: 0.8, short: 0.9, instant: 1.1 }

/** Out-of-plane restraint of a member; the default is the usual case per material. */
export function defaultBracing(material) { return material === 'timber' ? 'continuous' : 'nodes' }

/**
 * Utilisation for one member.
 *
 * Bending and shear come from the beam check, as before. A member that is in
 * compression in any combination is also checked as a column (EN 1995-1-1
 * §6.3.2/6.3.3 or EN 1993-1-1 §6.3.3) with N and M from the same combination,
 * that combination's load duration, and the in-plane buckling length the
 * analysis found (Wood). Out of plane, the member's restraint decides.
 *
 * The number on the row is the larger of the two. Tension with bending is not
 * checked here and is said so.
 */
async function checkMember(member, actions, settings, ctx = {}) {
  const first = member.els[0] ?? {}
  if (!first.material || !first.section) return { skipped: 'intet tværsnit' }
  // A member with no moment (truss bar, or hinged at both ends): a bending
  // check would report η = 0 and mean nothing. In compression it is still a
  // column, checked with M = 0; in tension it is said to need its own check.
  const axial = isAxialOnly(member)
  if (axial && !ctx.states?.length) return { skipped: 'aksialt led — eftervises særskilt', axial: true }

  const bracingLtb = ctx.bracing ?? defaultBracing(first.material)
  const maxElemLtb = ctx.lengthOf ? Math.max(...member.els.map(e => ctx.lengthOf(e))) : member.L
  const kn = ctx.knaek ?? {}
  const beam = axial ? { eta: 0 } : await beamCheck(member, actions, settings,
    { bracing: bracingLtb, maxElem: maxElemLtb, lt: kn.lt })
  if (beam.skipped || !ctx.states?.length) return beam

  const per = forcesPerCombination(member, ctx.states, ctx.lengthOf)
  const NcMax = Math.max(0, ...per.map(p => p.Nc))
  const NtMax = Math.max(0, ...per.map(p => p.Nt))
  if (NcMax < AXIAL_NOTE_KN) {
    if (axial) {
      return { skipped: NtMax >= AXIAL_NOTE_KN
        ? `træk N = ${NtMax.toFixed(1).replace('.', ',')} kN — eftervises særskilt`
        : 'ingen normalkraft', axial: true }
    }
    return { ...beam, mode: 'beam', tension: NtMax >= AXIAL_NOTE_KN ? NtMax : null }
  }

  // Candidate combinations: most compression, most moment, and the largest
  // combined share (divided by k_mod for timber). At most three checks.
  const MMax = Math.max(1e-9, ...per.map(p => p.M))
  const timber = first.material === 'timber'
  const score = p => (p.Nc / NcMax + p.M / MMax) / (timber ? (KMOD_PICK[p.duration] ?? 0.9) : 1)
  const comp = per.filter(p => p.Nc >= AXIAL_NOTE_KN)
  const picks = [...new Set([
    comp.reduce((a, b) => (b.Nc > a.Nc ? b : a)),
    comp.reduce((a, b) => (b.M > a.M ? b : a)),
    comp.reduce((a, b) => (score(b) > score(a) ? b : a)),
  ])]

  // Buckling lengths: in plane from the analysis, out of plane from the restraint.
  const bl = ctx.bucklingLengths ?? {}
  const sway = ctx.sway
  const LcrAuto = Math.max(0, ...member.els.map(e => {
    const r = bl[String(e.id)] ?? bl[e.id]
    return r ? (sway ? r.L_cr_sw_m : r.L_cr_ns_m) ?? 0 : 0
  })) || member.L
  const maxElem = Math.max(...member.els.map(e => ctx.lengthOf(e)))
  const bracing = ctx.bracing ?? defaultBracing(first.material)
  // Brugerens knæklængder går forud for analysens og afstivningens.
  const Lcr = knaekLaengde(kn.y, member.L, LcrAuto)
  const egenZ = harEgen(kn.z)
  const Lz = knaekLaengde(kn.z, member.L, bracing === 'nodes' ? maxElem : member.L)
  const Llt = knaekLaengde(kn.lt, member.L, bracing === 'nodes' ? maxElem : member.L)

  let best = null
  for (const p of picks) {
    let blocks
    if (timber) {
      const dims = timberDims(first.section)
      if (!dims) return beam
      // Om den stærke akse (i planen) med L_cr, om den svage med afstivningens
      // eller brugerens længde. Før blev den største af dem brugt om begge.
      const fastholdt = bracing === 'continuous' && !egenZ
      const ltbFast = bracing === 'continuous' && !harEgen(kn.lt)
      blocks = await calcTimberColumn({
        label: `M${member.id}`,
        length_m: Number(Lcr.toFixed(3)),
        length_z_m: fastholdt ? null : Number(Lz.toFixed(3)),
        N_Ed_kN: Number(p.Nc.toFixed(3)), M_Ed_kNm: Number(p.M.toFixed(3)),
        b_mm: dims.b, h_mm: dims.h,
        timber_grade: first.grade ?? 'C24',
        service_class: settings.service_class,
        load_duration: p.duration ?? settings.load_duration,
        weak_axis_restrained: fastholdt,
        l_ef_ltb_m: ltbFast ? null : Number(Llt.toFixed(3)),
      })
    } else {
      blocks = await calcSteelColumn({
        label: `M${member.id}`, section: first.section, grade: first.grade ?? 'S355',
        length_m: Number(member.L.toFixed(3)),
        N_Ed_kN: Number(p.Nc.toFixed(3)), M_y_Ed_kNm: Number(p.M.toFixed(3)),
        k_y: Number((Lcr / member.L).toFixed(4)), k_z: Number((Lz / member.L).toFixed(4)),
        ltb_restrained: false, L_LTB_m: Number(Llt.toFixed(3)),
      })
    }
    const eta = maxUtilization(blocks)
    if (eta != null && (!best || eta > best.eta)) best = { eta, combo: p.name, N: p.Nc, M: p.M, duration: p.duration, blocks }
  }
  if (!best) return { ...beam, mode: 'beam' }
  return {
    eta: Math.max(beam.eta ?? 0, best.eta),
    mode: 'column',
    etaBeam: axial ? null : beam.eta, etaColumn: best.eta, axial,
    combo: best.combo, N_Ed_kN: best.N, M_Ed_kNm: best.M, duration: best.duration,
    L_cr_m: Number(Lcr.toFixed(3)), L_cr_z_m: Number(Lz.toFixed(3)), L_LT_m: Number(Llt.toFixed(3)), bracing,
    tension: NtMax >= AXIAL_NOTE_KN ? NtMax : null,
    blocksBeam: axial ? null : beam.blocksBeam, blocksColumn: best.blocks,
  }
}


/**
 * The row check above is a beam check: bending and shear only. A rafter or a
 * column also carries a normal force, and a green η that leaves it out says
 * "holder" about a member nobody has checked for compression and buckling.
 *
 * So every rated member that carries a normal force is marked as such, from the
 * member forces the run already exported. The number stays (it is a correct
 * bending/shear utilisation) but it is no longer presented as the answer.
 * Done at render time, so results stored before this change are marked too.
 */
const AXIAL_NOTE_KN = 0.5

// k_mod for konstruktionstræ, EN 1995-1-1 tabel 3.1 — samme værdier som
// backend/general_frame_fem.py bruger til at finde den dimensionerende
// kombination. Bruges kun til at vælge mellem elementerne i et led.
const KMOD_TIMBER = {
  1: { permanent: 0.6, long: 0.7, medium: 0.8, short: 0.9, instant: 1.1 },
  2: { permanent: 0.6, long: 0.7, medium: 0.8, short: 0.9, instant: 1.1 },
  3: { permanent: 0.5, long: 0.55, medium: 0.65, short: 0.7, instant: 0.9 },
}

function withAxial(checks, exports) {
  if (!checks) return checks
  const byMember = {}
  for (const e of exports?.elements ?? []) {
    if (e.id >= 1000 && e.member_id != null) byMember[e.member_id] = e
  }
  const out = {}
  for (const [id, c] of Object.entries(checks)) {
    // Checked with N (as a column): nothing left out. Checked as a beam with
    // a known tension: that tension is what was left out.
    if (c?.mode === 'column') { out[id] = c; continue }
    if (c?.mode === 'beam') { out[id] = c.tension != null ? { ...c, N_kN: c.tension } : c; continue }
    const N = byMember[id]?.N_max_kN
    out[id] = (c && typeof c.eta === 'number' && typeof N === 'number' && Math.abs(N) >= AXIAL_NOTE_KN)
      ? { ...c, N_kN: N }
      : c
  }
  return out
}


// ── Members ───────────────────────────────────────────────────────────────────
//
// A rafter is one member. That it is analysed as four elements is a property of
// the calculation, not of the structure, and the automatic subdivision made
// that worse rather than better: it removed the typing and replaced it with a
// wall of near-identical rows to scroll past. So members are what is shown, and
// the elements they are made of sit behind a disclosure.

function groupMembers(elements, nodes) {
  const byId = Object.fromEntries((nodes ?? []).map(n => [n.id, n]))
  const seen = new Map()
  const loose = []

  for (const el of elements ?? []) {
    if (el.member_id == null) { loose.push(el); continue }
    if (!seen.has(el.member_id)) seen.set(el.member_id, [])
    seen.get(el.member_id).push(el)
  }

  const length = (els) => els.reduce((sum, el) => {
    const a = byId[el.ni], b = byId[el.nj]
    return sum + (a && b ? Math.hypot(b.x - a.x, b.y - a.y) : 0)
  }, 0)

  const members = [...seen.entries()].map(([id, els]) => ({
    id, els,
    ni: els[0]?.ni, nj: els[els.length - 1]?.nj,
    L: length(els),
  }))
  members.sort((a, b) => a.id - b.id)
  return { members, loose }
}


/** Which member decides it — so the conclusion is not something to work out. */
function Verdict({ members, checks }) {
  if (!checks) return null
  const rated = members
    .map(m => ({ m, c: checks[m.id] }))
    .filter(x => x.c && typeof x.c.eta === 'number')
  if (rated.length === 0) return null

  const worst   = rated.reduce((a, b) => (b.c.eta > a.c.eta ? b : a))
  const failed  = rated.filter(x => x.c.eta > 1).length
  const skipped = members.length - rated.length
  const axial   = rated.filter(x => x.c.N_kN != null).length
  // Not "Alle led holder" while a normal force has been left out: amber, and
  // say which part of the answer is still missing.
  const col = failed ? utilColor(worst.c.eta) : axial ? '#b45309' : utilColor(worst.c.eta)

  return (
    <div style={{ ...s.verdict, borderLeftColor: col }}>
      <strong style={{ color: col }}>
        {failed > 0 ? `${failed} af ${rated.length} led holder ikke`
          : axial > 0 ? `Bøjning og forskydning holder — ${axial} led har normalkraft, der ikke er eftervist her`
          : 'Alle led holder'}
      </strong>
      <span style={s.verdictDetail}>
        bestemmende: Led {worst.m.id} · η = {worst.c.eta.toFixed(2).replace('.', ',')}
        {skipped > 0 && ` · ${skipped} led eftervises særskilt`}
      </span>
    </div>
  )
}


/** The answer, on the row that decides it. */
function Utilisation({ check }) {
  if (!check) return <span style={s.etaPending}>—</span>
  if (check.skipped) return <span style={s.etaSkipped}>{check.skipped}</span>
  if (check.error) return <span style={s.etaError} title={check.error}>kunne ikke regnes</span>
  if (check.eta == null) return <span style={s.etaSkipped}>ingen kontrol</span>

  const eta = check.eta
  const partial = check.N_kN != null && eta <= 1
  const col = partial ? '#b45309' : utilColor(eta)
  return (
    <span style={s.etaWrap} title={
      eta > 1 ? 'Udnyttelsen overskrider 1,0'
      : partial ? `Kun bøjning og forskydning. N = ${Math.abs(check.N_kN).toFixed(1).replace('.', ',')} kN er ikke medregnet — eftervis leddet som søjle eller bjælke-søjle med N og M.`
      : undefined}>
      <span style={{ ...s.etaBarTrack }}>
        <span style={{ ...s.etaBarFill,
                       width: `${Math.min(100, eta * 100)}%`, background: col }} />
      </span>
      <span style={{ ...s.etaValue, color: col }}>
        η = {eta.toFixed(2).replace('.', ',')}
      </span>
      <span style={{ ...s.etaMark, color: col }}>{eta > 1 ? '✗' : partial ? '!' : '✓'}</span>
      {check.mode === 'column' && <span style={s.etaSkipped} title={`N+M som søjle i ${check.combo} · L_cr = ${check.L_cr_m} m`}>N+M</span>}
      {partial && <span style={s.etaSkipped}>kun M+V · N ikke medregnet</span>}
    </span>
  )
}


function MemberRow({ member, check, onSection, onRemove }) {
  const first    = member.els[0] ?? {}
  const material = first.material ?? ''
  const mixed    = member.els.some(e =>
    e.material !== first.material || e.section !== first.section || e.grade !== first.grade)

  function setMaterial(key) {
    if (!key) return onSection({ material: undefined, section: undefined, grade: undefined })
    const def = MATERIALS.find(m => m.key === key)
    onSection({
      material: key,
      grade:   def?.grades?.includes(first.grade) ? first.grade : def?.grades?.[key === 'steel' ? 2 : 1],
      section: key === 'steel' ? (STEEL_SECTIONS.includes(first.section) ? first.section : 'IPE300')
                               : (/^\s*\d/.test(first.section ?? '') ? first.section : '45x145'),
    })
  }

  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <div style={s.memberTag}>Led {member.id}</div>
        <div style={s.memberMeta}>
          knude {member.ni} → {member.nj} · L = {member.L.toFixed(2)} m ·{' '}
          {member.els.length} {member.els.length === 1 ? 'element' : 'elementer'}
        </div>

        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Materiale</label>
          <select style={{ ...s.smallInput, width: 84 }} value={material}
            onChange={e => setMaterial(e.target.value)}>
            <option value="">Egne tal</option>
            {MATERIALS.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}
          </select>
        </div>

        {material && (
          <>
            <div style={s.fieldWrap}>
              <label style={s.miniLabel}>Tværsnit</label>
              {material === 'steel' ? (
                <select style={{ ...s.smallInput, width: 96 }} value={first.section ?? ''}
                  onChange={e => onSection({ section: e.target.value })}>
                  {steelOptions(first.section)}
                </select>
              ) : (
                <input style={{ ...s.smallInput, width: 88 }} value={first.section ?? ''}
                  placeholder="b×h i mm"
                  onChange={e => onSection({ section: e.target.value })} />
              )}
            </div>
            <div style={s.fieldWrap}>
              <label style={s.miniLabel}>Kvalitet</label>
              <select style={{ ...s.smallInput, width: 78 }} value={first.grade ?? ''}
                onChange={e => onSection({ grade: e.target.value })}>
                {(MATERIALS.find(m => m.key === material)?.grades ?? [])
                  .map(g => <option key={g}>{g}</option>)}
              </select>
            </div>
          </>
        )}

        {mixed && <span style={s.mixedWarn}>elementerne har forskellige tværsnit</span>}
        <span style={{ flex: 1 }} />
        <Utilisation check={check} />
      </div>
      <button onClick={onRemove} style={s.removeBtn} title="Fjern hele leddet">✕</button>
    </div>
  )
}


function ElemRow({ elem, onChange, onRemove, nodeIds = [] }) {
  // Et element, der peger paa en knude, der ikke findes, er den fejl der
  // faktisk sker: man taster 0, fordi knuder godt kunne taelles fra nul.
  // Serveren siger det pent nu, men den siger det foerst naar man trykker
  // Koer. Her ses det med det samme, hvor tallet staar.
  const ukendt = id => nodeIds.length > 0 && !nodeIds.includes(id)
  const material = elem.material ?? ''
  const matDef   = MATERIALS.find(m => m.key === material)
  // With a section reference the backend owns E/A/I; showing editable fields
  // would invite them to disagree with the section.
  const derived  = !!(material && elem.section)

  function setMaterial(key) {
    if (!key) {
      const { material: _m, section: _s, grade: _g, ...rest } = elem
      onChange(rest)                       // back to raw E/A/I
      return
    }
    const def = MATERIALS.find(m => m.key === key)
    onChange({
      ...elem,
      material: key,
      grade: def?.grades?.includes(elem.grade) ? elem.grade : def?.grades?.[key === 'steel' ? 2 : 1],
      section: key === 'steel' ? (STEEL_SECTIONS.includes(elem.section) ? elem.section : 'IPE300')
                               : (/^\s*\d/.test(elem.section ?? '') ? elem.section : '140x360'),
    })
  }

  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <NumField label="ID" val={elem.id} set={v => onChange({ ...elem, id: Math.round(v) })} width={44} />
        <NumField label="ni" val={elem.ni} set={v => onChange({ ...elem, ni: Math.round(v) })} width={44}
                  galt={ukendt(elem.ni)}
                  titel={ukendt(elem.ni) ? `Der er ingen knude ${elem.ni}` : undefined} />
        <NumField label="nj" val={elem.nj} set={v => onChange({ ...elem, nj: Math.round(v) })} width={44}
                  galt={ukendt(elem.nj)}
                  titel={ukendt(elem.nj) ? `Der er ingen knude ${elem.nj}` : undefined} />

        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Type</label>
          <select style={{ ...s.smallInput, width: 66 }} value={elem.type ?? 'beam'}
            onChange={e => onChange({ ...elem, type: e.target.value })}>
            <option value="beam">Beam</option>
            <option value="truss">Truss</option>
          </select>
        </div>

        {(elem.type ?? 'beam') === 'beam' && (
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Release</label>
            <select style={{ ...s.smallInput, width: 72 }} value={elem.release ?? 'none'}
              onChange={e => onChange({ ...elem, release: e.target.value })}>
              <option value="none">None</option>
              <option value="start">Pin i</option>
              <option value="end">Pin j</option>
              <option value="both">Pin both</option>
            </select>
          </div>
        )}

        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Materiale</label>
          <select style={{ ...s.smallInput, width: 84 }} value={material}
            onChange={e => setMaterial(e.target.value)}>
            <option value="">Egne tal</option>
            {MATERIALS.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}
          </select>
        </div>

        {derived && (
          <>
            <div style={s.fieldWrap}>
              <label style={s.miniLabel}>Tværsnit</label>
              {material === 'steel' ? (
                <select style={{ ...s.smallInput, width: 96 }} value={elem.section}
                  onChange={e => onChange({ ...elem, section: e.target.value })}>
                  {steelOptions(elem.section)}
                </select>
              ) : (
                <input style={{ ...s.smallInput, width: 96 }} value={elem.section}
                  placeholder="b x h mm"
                  onChange={e => onChange({ ...elem, section: e.target.value })} />
              )}
            </div>
            <div style={s.fieldWrap}>
              <label style={s.miniLabel}>Kvalitet</label>
              <select style={{ ...s.smallInput, width: 84 }} value={elem.grade ?? ''}
                onChange={e => onChange({ ...elem, grade: e.target.value })}>
                {(matDef?.grades ?? []).map(g => <option key={g}>{g}</option>)}
              </select>
            </div>
          </>
        )}

        {!derived && (
          <>
            <NumField label="E (GPa)" val={elem.E_GPa  ?? 210}  set={v => onChange({ ...elem, E_GPa:  v })} />
            <NumField label="A (cm²)" val={elem.A_cm2  ?? 39.1} set={v => onChange({ ...elem, A_cm2:  v })} />
            {(elem.type ?? 'beam') === 'beam' && (
              <NumField label="Iz (cm⁴)" val={elem.Iz_cm4 ?? 3892} set={v => onChange({ ...elem, Iz_cm4: v })} width={88} />
            )}
          </>
        )}
        <NumField label="Group" val={elem.member_id ?? 0}
          set={v => onChange({ ...elem, member_id: v > 0 ? Math.round(v) : undefined })}
          width={52} />
      </div>
      <button onClick={onRemove} style={s.removeBtn}>✕</button>
    </div>
  )
}

// ── Member load expansion ─────────────────────────────────────────────────────
// Loads that target a member_id are expanded to one load per sub-element.
function expandMemberLoads(loads, elements, nodes) {
  const nodesById = Object.fromEntries((nodes ?? []).map(n => [n.id, n]))
  const result = []
  for (const ld of loads) {
    if (ld.load_type === 'udl' && ld.member_id != null) {
      // member_id → expand to all elements belonging to that member
      const memberElems = elements.filter(e => e.member_id === ld.member_id)
      if (memberElems.length === 0) { result.push(ld); continue }
      // Samme vej som modellens egne laster, så et element tegnet modsat får
      // den vinkelrette last ind på den samme side af leddet.
      result.push(...splitMemberLoad(ld, memberElems, nodesById))
    } else if (ld.load_type === 'udl' && ld.elem_ids != null) {
      // elem_ids array → one load per element
      for (const eid of ld.elem_ids) {
        result.push({ ...ld, elem_id: eid, elem_ids: undefined })
      }
    } else {
      result.push(ld)
    }
  }
  return result
}

function SupportRow({ sup, onChange, onRemove }) {
  function tog(key) { onChange({ ...sup, [key]: !sup[key] }) }
  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <NumField label="Node" val={sup.node_id} set={v => onChange({ ...sup, node_id: Math.round(v) })} width={50} />
        {['ux', 'uy', 'rz'].map(dof => (
          <div key={dof} style={s.fieldWrap}>
            <label style={s.miniLabel}>{dof}</label>
            <input type="checkbox" checked={!!sup[dof]} onChange={() => tog(dof)}
              style={{ width: 18, height: 18, cursor: 'pointer' }} />
          </div>
        ))}
        <span style={s.hint}>
          {[sup.ux && 'ux', sup.uy && 'uy', sup.rz && 'rz'].filter(Boolean).join('+') || 'free'}
        </span>
      </div>
      <button onClick={onRemove} style={s.removeBtn}>✕</button>
    </div>
  )
}

// A positive w always acts in the direction named here — negative is uplift or
// suction. The hint under the field says so, because the previous behaviour
// (positive acting upwards) taught anyone who used the block to type a minus.
const UDL_DIRECTIONS = [
  { value: 'vertical',     label: '↓ Lodret (egenlast / nyttelast)', hint: '+ virker nedad' },
  { value: 'projected',    label: '❄ Sne (vandret projektion)',      hint: '+ virker nedad, pr. m vandret' },
  { value: 'horizontal',   label: '→ Vandret (vind på væg)',         hint: '+ virker mod højre (+x)' },
  { value: 'perpendicular',label: '⊥ Vinkelret (vind på flade)',     hint: '+ trykker ind på fladen' },
]

// Virkningen afgør γ og ψ₀ efter DS/EN 1990 DK NA:2024. "—" betyder: ingen
// kombinering — lasten påsættes som den står, og blokken kører én beregning.
// Det er standarden, og det er dét, der holder den simple vej simpel.
const VIRKNINGER = [
  { value: '',          label: '— ingen',      hint: 'lasten påsættes som den står' },
  { value: 'permanent', label: 'G  Egenlast',  hint: 'γ = 1,2 i 6.10a · 1,0 i 6.10b' },
  { value: 'imposed',   label: 'Q  Nyttelast', hint: 'ψ₀ = 0,7' },
  { value: 'snow',      label: 'S  Sne',       hint: 'ψ₀ = 0,3 · 0 når vinden leder' },
  { value: 'wind',      label: 'W  Vind',      hint: 'ψ₀ = 0,3' },
]

/**
 * Vindblokkene i dokumentet, og opslaget i deres eksport.
 *
 * Vinden er regnet FØR modellen og står i sit eget afsnit. Her hentes
 * resultatet — ikke en ny beregning. Zonetrykket kommer fra den blok, der
 * står i rapporten, så det tal, der påsættes, er det tal, der er
 * dokumenteret.
 */
function vindZone(vindBlokke, label, zone, c_pi) {
  const b = vindBlokke.find(x => x.data?._exports?.label === label)
            ?? vindBlokke[0]
  const zoner = b?.data?._exports?.zoner ?? []
  return zoner.find(r => r.zone === zone
                      && Math.abs((r.c_pi ?? 0) - c_pi) < 1e-9) ?? null
}

const VIND_ZONER = [
  { v: 'D', l: 'D — væg, luv' },
  { v: 'E', l: 'E — væg, læ' },
  { v: 'G', l: 'G — tag, luv, kantzone' },
  { v: 'H', l: 'H — tag, luv' },
  { v: 'I', l: 'I — tag, læ' },
  { v: 'J', l: 'J — tag, læ, ved kippen' },
]

function LoadRow({ load, onChange, onRemove, comboBlocks, tilfaelde = [],
                  vindBlokke = [] }) {
  const lt = load.type ?? 'nodal'
  // Delvis eller varierende last er undtagelsen, ikke reglen. Felterne ligger
  // paa en linje for sig, der kun foldes ud naar de bruges — editoren er
  // omkring 320 px bred, og tre felter mere paa hovedlinjen braekker den.
  const harUdvidet = load.x1 != null || load.x2 != null
                     || load.value_end_kNm != null
  const [udvidet, setUdvidet] = useState(harUdvidet)
  const selCombo = lt === 'combo_udl'
    ? (comboBlocks.find(b => b.data.label === load.combo_label) ?? comboBlocks[0])
    : null
  const comboW = selCombo?.data?._exports?.E_d_uls

  const selVind = lt === 'vind_udl'
    ? (vindBlokke.find(b => b.data?._exports?.label === load.vind_label)
       ?? vindBlokke[0])
    : null
  const vindRaekke = lt === 'vind_udl'
    ? vindZone(vindBlokke, load.vind_label, load.zone ?? 'D',
               load.c_pi ?? 0.2)
    : null
  const kantzone = selVind?.data?._exports?.kantzone_m

  // UDL sub-fields
  const udlTarget    = load.target    ?? 'elem'   // 'elem' | 'member'
  const udlDirection = load.direction ?? 'vertical'

  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Type</label>
          <select style={{ ...s.smallInput, width: 88 }} value={lt}
            onChange={e => onChange({ ...load, type: e.target.value })}>
            <option value="nodal">Punktlast</option>
            <option value="udl">Linjelast</option>
            <option value="combo_udl">Kombi-linjelast</option>
            <option value="vind_udl">Vindlast (zone)</option>
          </select>
        </div>

        {lt === 'nodal' && <>
          <NumField label="Node"     val={load.node_id ?? 1} set={v => onChange({ ...load, node_id: Math.round(v) })} width={50} />
          <NumField label="Fx (kN)"  val={load.Fx_kN  ?? 0}  set={v => onChange({ ...load, Fx_kN:  v })} />
          <NumField label="Fy (kN)"  val={load.Fy_kN  ?? 0}  set={v => onChange({ ...load, Fy_kN:  v })} />
          <NumField label="Mz (kNm)" val={load.Mz_kNm ?? 0}  set={v => onChange({ ...load, Mz_kNm: v })} />
        </>}

        {lt === 'udl' && <>
          {/* Target: element or member group */}
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Target</label>
            <select style={{ ...s.smallInput, width: 80 }} value={udlTarget}
              onChange={e => onChange({ ...load, target: e.target.value })}>
              <option value="elem">Element</option>
              <option value="member">Member</option>
            </select>
          </div>
          {udlTarget === 'member'
            ? <NumField label="Group" val={load.member_id ?? 1} set={v => onChange({ ...load, member_id: Math.round(v) })} width={52} />
            : <NumField label="Elem"  val={load.elem_id  ?? 1} set={v => onChange({ ...load, elem_id:   Math.round(v) })} width={52} />
          }
          {/* Direction */}
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Direction</label>
            <select style={{ ...s.smallInput, width: 188 }} value={udlDirection}
              onChange={e => onChange({ ...load, direction: e.target.value })}>
              {UDL_DIRECTIONS.map(d => <option key={d.value} value={d.value}>{d.label}</option>)}
            </select>
          </div>
          <NumField label="w (kN/m)" val={load.value_kNm ?? load.wy_kNm ?? 10}
            set={v => onChange({ ...load, value_kNm: v })} />
          <span style={s.dirHint}>
            {UDL_DIRECTIONS.find(x => x.value === udlDirection)?.hint}
          </span>
          {!udvidet && (
            <button style={s.udvidBtn} onClick={() => setUdvidet(true)}
                    title="Lasten dækker kun et stykke af stangen, eller varierer langs den">
              ⇥ del / varierende
            </button>
          )}
        </>}

        {/* Hvilket lasttilfælde lasten hører til.
            Som i RFEM og FEM-Design: identiteten står ét sted — i tilfældet —
            og ikke tastet på hver enkelt last. Kategorien på tilfældet bærer
            ψ og lastvarigheden; navnet er det, der står i rapporten.

            Er der ingen tilfælde oprettet, vises feltet ikke: så kører
            blokken som en enkelt beregning med lasterne, som de står. */}
        {lt !== 'combo_udl' && tilfaelde.length > 0 && (
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Lasttilfælde</label>
            <select style={{ ...s.smallInput, width: 150,
                             ...(load.lc == null
                                 ? { borderColor: '#e67e22', color: '#e67e22' } : {}) }}
              value={load.lc == null ? '' : String(load.lc)}
              title={load.lc == null
                ? 'Lasten hører ikke til et tilfælde og indgår ikke i nogen kombination'
                : undefined}
              onChange={e => onChange({
                ...load,
                lc: e.target.value === '' ? undefined : Number(e.target.value),
                // Den gamle vej kan ikke gælde samtidig. Blev de stående
                // begge to, ville der være to svar på, hvad lasten er.
                virkning: undefined, variant: undefined,
              })}>
              <option value="">— intet</option>
              {tilfaelde.map(t => (
                <option key={t.nr} value={String(t.nr)}>
                  LC{t.nr} {t.navn}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Den gamle vej: virkning og variant på lasten selv. Vises kun i et
            dokument, der allerede er lavet sådan — så det bliver ved med at
            kunne rettes — og forsvinder, når der oprettes lasttilfælde. */}
        {lt !== 'combo_udl' && tilfaelde.length === 0 && load.virkning && (
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Virkning (gammel)</label>
            <select style={{ ...s.smallInput, width: 104 }}
              value={load.virkning ?? ''}
              title="Den gamle vej. Opret lasttilfælde ovenfor for at bruge den nye."
              onChange={e => onChange({ ...load, virkning: e.target.value || undefined,
                                        variant: e.target.value ? load.variant : undefined })}>
              {VIRKNINGER.map(v => (
                <option key={v.value} value={v.value}>{v.label}</option>
              ))}
            </select>
          </div>
        )}
        {lt !== 'combo_udl' && tilfaelde.length === 0 && load.virkning
          && load.virkning !== 'permanent' && (
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Variant</label>
            <input style={{ ...s.smallInput, width: 96 }}
              value={load.variant ?? ''}
              placeholder="fx venstre"
              onChange={e => onChange({ ...load, variant: e.target.value || undefined })} />
          </div>
        )}

        {lt === 'vind_udl' && <>
          <NumField label="Elem" val={load.elem_id ?? 1}
            set={v => onChange({ ...load, elem_id: Math.round(v) })} width={50} />
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Vindlast</label>
            {vindBlokke.length === 0
              ? <span style={{ fontSize: 10, color: '#e67e22' }}>
                  Ingen vindlast-blok — regn vinden først
                </span>
              : <select style={{ ...s.smallInput, width: 96 }}
                  value={selVind?.data?._exports?.label ?? ''}
                  onChange={e => onChange({ ...load, vind_label: e.target.value })}>
                  {vindBlokke.map(b => (
                    <option key={b.id} value={b.data?._exports?.label ?? ''}>
                      {b.data?._exports?.label ?? b.data?.label}
                    </option>
                  ))}
                </select>}
          </div>
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Zone</label>
            <select style={{ ...s.smallInput, width: 168 }}
              value={load.zone ?? 'D'}
              onChange={e => onChange({ ...load, zone: e.target.value })}>
              {VIND_ZONER.map(z => (
                <option key={z.v} value={z.v}>{z.l}</option>
              ))}
            </select>
          </div>
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>c<sub>pi</sub></label>
            <select style={{ ...s.smallInput, width: 64 }}
              value={String(load.c_pi ?? 0.2)}
              title="Begge indvendige tryk skal eftervises. Læg dem i hvert sit lasttilfælde."
              onChange={e => onChange({ ...load, c_pi: Number(e.target.value) })}>
              <option value="0.2">+0,20</option>
              <option value="-0.3">−0,30</option>
            </select>
          </div>
          {/* Det tal, der faktisk påsættes. Står det ikke her, er forskellen
              på en zone og en anden usynlig, indtil FEM'en er kørt. */}
          <span style={{ fontSize: 11, color: vindRaekke ? '#1D1D1F' : '#e67e22',
                         alignSelf: 'flex-end', paddingBottom: 4 }}>
            {vindRaekke
              ? (vindRaekke.w_kNm != null
                  ? `w = ${vindRaekke.w_kNm.toFixed(3).replace('.', ',')} kN/m`
                  : `w = ${vindRaekke.w_kNm2.toFixed(3).replace('.', ',')} kN/m² — sæt rammeafstanden i vindlast-blokken`)
              : 'zonen findes ikke i den blok — er vinden kørt?'}
          </span>
          {kantzone != null && ['G', 'J'].includes(load.zone) && (
            <button style={s.udvidBtn}
              title={`Kantzonen er e/10 = ${kantzone} m. G måles fra tagfoden, J fra kippen — vælg selv hvilken ende af stangen det er.`}
              onClick={() => { setUdvidet(true); onChange({
                ...load,
                x1: load.zone === 'G' ? 0 : undefined,
                x2: load.zone === 'G' ? kantzone : undefined,
              }) }}>
              ⇥ kantzone {String(kantzone).replace('.', ',')} m
            </button>
          )}
        </>}

        {lt === 'combo_udl' && <>
          <NumField label="Elem" val={load.elem_id ?? 1} set={v => onChange({ ...load, elem_id: Math.round(v) })} width={50} />
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>Combo</label>
            {comboBlocks.length === 0
              ? <span style={{ fontSize: 10, color: '#e67e22' }}>Ingen kombinationsblokke</span>
              : <select style={{ ...s.smallInput, width: 120 }}
                  value={selCombo?.data?.label ?? ''}
                  onChange={e => onChange({ ...load, combo_label: e.target.value })}>
                  {comboBlocks.map(b => (
                    <option key={b.id} value={b.data.label ?? ''}>{b.data.label}</option>
                  ))}
                </select>
            }
          </div>
          <div style={s.fieldWrap}>
            <label style={s.miniLabel}>wy (kN/m)</label>
            {comboW != null
              ? <span style={{ fontSize: 12, color: '#27ae60', fontWeight: 700, padding: '4px 6px' }}>
                  {comboW.toFixed(2)}
                </span>
              : <span style={{ fontSize: 10, color: '#e67e22', padding: '4px 6px' }}>kør kombinationen først</span>
            }
          </div>
        </>}
      </div>

      {/* Delvis eller varierende last.
          Tomme felter betyder det almindelige: hele stangen, konstant. Det er
          derfor de er tomme og ikke udfyldt med 0 og L — et 0 i "fra" ser ud
          som en beslutning, og en tom celle ser ud som "ikke relevant". */}
      {lt === 'udl' && udvidet && (
        <div style={s.udvidRow}>
          <NumField label="fra (m)" width={62}
            val={load.x1 ?? ''} set={v => onChange({ ...load, x1: v })} />
          <NumField label="til (m)" width={62}
            val={load.x2 ?? ''} set={v => onChange({ ...load, x2: v })} />
          <NumField label="w slut (kN/m)" width={82}
            val={load.value_end_kNm ?? ''}
            set={v => onChange({ ...load, value_end_kNm: v })} />
          <span style={s.dirHint}>
            {(load.target ?? 'elem') === 'member'
              ? 'målt langs hele leddet fra dets start · tom = hele leddet · tom slutværdi = konstant'
              : 'tom = hele stangen · tom slutværdi = konstant'}
          </span>
          <button style={s.udvidBtn}
            onClick={() => { setUdvidet(false)
                             onChange({ ...load, x1: undefined, x2: undefined,
                                        value_end_kNm: undefined }) }}
            title="Ryd og fold sammen — lasten dækker igen hele stangen">
            ✕ ryd
          </button>
        </div>
      )}

      <button onClick={onRemove} style={s.removeBtn}>✕</button>
    </div>
  )
}

// ── Equal-DOF row (pin joints between co-located nodes) ──────────────────────

function EqualDOFRow({ eq, onChange, onRemove }) {
  const dofs = eq.dofs ?? [1, 2]
  function toggleDof(d) {
    const next = dofs.includes(d) ? dofs.filter(x => x !== d) : [...dofs, d].sort()
    onChange({ ...eq, dofs: next })
  }
  return (
    <div style={s.listRow}>
      <div style={s.listRowInner}>
        <NumField label="Retained node"    val={eq.r_node ?? 1}
          set={v => onChange({ ...eq, r_node: Math.round(v) })} width={56} />
        <NumField label="Constrained node" val={eq.c_node ?? 2}
          set={v => onChange({ ...eq, c_node: Math.round(v) })} width={56} />
        <div style={s.fieldWrap}>
          <label style={s.miniLabel}>Shared DOFs</label>
          <div style={{ display: 'flex', gap: 6, paddingTop: 4 }}>
            {[['ux', 1], ['uy', 2], ['rz', 3]].map(([lbl, d]) => (
              <label key={d} style={{ fontSize: 11, display: 'flex', alignItems: 'center', gap: 3, cursor: 'pointer' }}>
                <input type="checkbox" checked={dofs.includes(d)}
                  onChange={() => toggleDof(d)} />
                {lbl}
              </label>
            ))}
          </div>
        </div>
        <span style={{ ...s.hint, alignSelf: 'center' }}>
          {dofs.includes(3) ? 'rigid' : 'pin joint'}
        </span>
      </div>
      <button onClick={onRemove} style={s.removeBtn}>✕</button>
    </div>
  )
}

// ── Result panel ──────────────────────────────────────────────────────────────

const TABS = ['Figurer', 'Stabilitet', 'Elementer', 'Knuder', 'Laster', 'Reaktioner']
/**
 * Two decimals on every number reads as precision the analysis does not have —
 * "1052856.00 kNm" is four significant digits of noise. Scale the decimals to
 * the magnitude instead.
 */
function fmt(v) {
  if (v == null || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  return v.toFixed(a >= 1000 ? 0 : a >= 100 ? 1 : 2)
}

// Udnyttelseskurverne haenger BAGEST, saa de indekser der allerede peger paa
// model, deformation, M, V og N ikke flytter sig. De er der kun, naar mindst
// én stang har et traetvaersnit — slice() nedenfor klipper listen til det
// antal figurer, der faktisk kom.
const FIG_LABELS       = ['Statisk model', 'Deformation', 'Moment', 'Forskydning', 'Normalkraft',
                          'η — bøjning', 'η — forskydning']
const COMBO_FIG_LABELS = ['Deformation', 'Moment', 'Forskydning', 'Normalkraft',
                          'η — bøjning', 'η — forskydning']
// Overlay har ingen deformeret form. Den tegnes af den flyttede geometri og
// ikke af en kurve langs staven, saa seks af dem oven i hinanden er en tegning
// af noget andet end en sammenligning.
const OVERLAY_FIG_LABELS = ['Moment', 'Forskydning', 'Normalkraft']

function Tbl({ headers, rows, zebra = true }) {
  return (
    <table style={s.table}>
      <thead><tr>{headers.map(h => <th key={h} style={s.th}>{h}</th>)}</tr></thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} style={{ background: zebra && i % 2 ? '#fafafa' : '#fff' }}>
            {row.map((cell, j) => (
              <td key={j} style={{ ...s.td, fontWeight: j > 0 ? 600 : 400 }}>{cell ?? '—'}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// ── Create-check dropdown button (shown per element row) ─────────────────────

const CHECK_TYPES = [
  { type: 'steel_beam',  label: 'Stålbjælke (EC3)' },
  { type: 'beam_column', label: 'Søjle-bjælke N+M (EC3)' },
  { type: 'timber_beam', label: 'Træbjælke (EC5)' },
  { type: 'rc_beam',     label: 'Betonbjælke (EC2)' },
]

function CreateCheckButton({ elemId, elemL, blockId, onAddBlock, material }) {
  const [open, setOpen] = useState(false)
  if (!onAddBlock) return null
  const suggested = CHECK_TYPE_FOR_MATERIAL[material]

  function create(type) {
    onAddBlock(type, {
      label:        `E${elemId}`,
      title:        `${CHECK_TYPES.find(c => c.type === type)?.label} — Elem ${elemId}`,
      load_source:  'fem',
      fem_block_id: blockId,
      fem_elem_id:  elemId,
      fem_end:      'max',
      span_m:       parseFloat(elemL.toFixed(2)),
    })
    setOpen(false)
  }

  return (
    <div style={{ position: 'relative', display: 'inline-block' }}>
      <button
        onClick={e => { e.stopPropagation(); setOpen(o => !o) }}
        style={{ fontSize: 10, padding: '2px 7px', background: '#1e3a5f', color: '#fff',
                 border: 'none', cursor: 'pointer', borderRadius: 2, whiteSpace: 'nowrap' }}>
        → Eftervis
      </button>
      {open && (
        <>
          <div style={{ position: 'fixed', inset: 0, zIndex: 99 }}
               onClick={() => setOpen(false)} />
          <div style={{ position: 'absolute', top: '100%', right: 0, zIndex: 100,
                        background: '#fff', border: '1px solid #e0e0e0',
                        boxShadow: '0 4px 16px rgba(0,0,0,0.12)', minWidth: 190, paddingBlock: 4 }}>
            {[...CHECK_TYPES].sort((a, b) =>
                (b.type === suggested ? 1 : 0) - (a.type === suggested ? 1 : 0)).map(c => (
              <button key={c.type} onClick={() => create(c.type)}
                style={{ display: 'block', width: '100%', textAlign: 'left', padding: '6px 12px',
                         fontSize: 12, background: 'none', border: 'none', cursor: 'pointer',
                         fontFamily: 'inherit' }}
                onMouseEnter={e => e.currentTarget.style.background = '#f1f5f9'}
                onMouseLeave={e => e.currentTarget.style.background = 'none'}>
                {c.label}{c.type === suggested ? '  ·  passer til materialet' : ''}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}


function ResultPanel({ figs, summary, onAddBlock, onAddBlocks, blockId, title,
                       nodes, elements, supports }) {
  const [open,      setOpen]      = useState(true)
  const [tab,       setTab]       = useState('Figurer')
  const [figIdx,    setFigIdx]    = useState(0)
  const [comboIdx,  setComboIdx]  = useState(null)  // null = static model
  // Redrawn figures live beside the stored ones rather than replacing them.
  // The scale is a way of looking at the result, not part of it — what the
  // report prints stays what the run produced until it is run again.
  const [scale,     setScale]     = useState(summary?.diagram_scale ?? 1)
  const [scaledFigs, setScaledFigs] = useState({})
  const [redrawing, setRedrawing] = useState(false)
  // Hvilke kombinationer overlayet viser. null = alle. Et Set ville vaere
  // mindre at skrive, men en liste kan sammenlignes med === i en useEffect.
  const [valgte,    setValgte]    = useState(null)
  const [overlayEgen, setOverlayEgen] = useState(null)   // egne figurer, eller null

  // A new run means new figures. Redrawn ones from the previous run belong to
  // a result that no longer exists, and leaving them on screen would show a
  // curve from the old model under the new model's numbers.
  useEffect(() => {
    setScaledFigs({})
    // Et fravalg hoerer til den koersel, det blev lavet i. Beholdt paa tvaers
    // ville man se et overlay af tre kombinationer fra en model, der nu har
    // fem — og listen under figuren ville sige noget andet end tegningen.
    setValgte(null)
    setOverlayEgen(null)
  }, [figs])

  // Vælges en kombination, der ikke blev tegnet ved kørslen, hentes dens
  // figurer nu. Snitkræfterne ligger allerede i 'state', så det er en
  // gentegning og ikke en ny beregning — tallene kan ikke ændre sig.
  useEffect(() => {
    if (comboIdx === null || comboIdx === 'overlay') return
    const cf = (summary?.combo_figs ?? [])[comboIdx]
    if (!cf || (cf.figs && cf.figs.length) || scaledFigs[comboIdx] !== undefined) return
    redraw(scale, cf.state, comboIdx, true)
  }, [comboIdx, summary])

  /** Tegn overlayet med netop de kombinationer, der er slaaet til. */
  async function tegnOverlay(navne, skala) {
    if (!nodes?.length) return
    const alle = summary?.combo_figs ?? []
    const brug = alle.filter(cf => navne === null || navne.includes(cf.name))
    if (!brug.length) { setOverlayEgen([]); return }
    // Alle til, og standardskala: saa er serverens egen figur den rigtige, og
    // der er ingen grund til at hente den igen.
    if (navne === null && Math.abs(skala - 1) < 1e-9) {
      setOverlayEgen(null); return
    }
    setRedrawing(true)
    try {
      const res = await overlayGeneralFrameFemDiagrams({
        nodes, elements, supports,
        serier: brug.map(cf => ({
          navn:       cf.name,
          ele_forces: cf.state?.ele_forces ?? {},
          ele_udl:    cf.state?.ele_udl    ?? {},
        })),
        scale: skala,
      })
      setOverlayEgen(res._figs_b64)
    } catch {
      // Slaar tegningen fejl, bliver den forrige staaende. Den viser stadig
      // rigtige tal — bare ikke det udsnit, der lige blev valgt — saa en
      // advarsel ville vaere mere alarmerende end sagen er.
      setOverlayEgen(null)
    } finally {
      setRedrawing(false)
    }
  }

  async function redraw(value, state, key, tving = false) {
    if (!state || !nodes?.length) return
    // Ved standardskala er serverens egne figurer de rigtige, og der er ingen
    // grund til at hente dem igen — MEDMINDRE der ikke er nogen. Der tegnes
    // kun én kombination ved kørslen (den dimensionsgivende), fordi de fire
    // matplotlib-figurer koster 516 ms pr. kombination mod 1 ms for selve
    // beregningen. De øvrige hentes her, når nogen faktisk vil se dem.
    if (value === 1 && !tving) { setScaledFigs(f => ({ ...f, [key]: null })); return }
    setRedrawing(true)
    try {
      const res = await redrawGeneralFrameFemDiagrams({
        nodes, elements, supports,
        ele_forces: state.ele_forces ?? {},
        ele_udl:    state.ele_udl    ?? {},
        node_disps: state.node_disps ?? {},
        scale: value,
      })
      setScaledFigs(f => ({ ...f, [key]: res._figs_b64 }))
    } catch {
      // A failed redraw leaves the stored figures on screen. They are the
      // ones the report uses anyway, so there is nothing to warn about.
      setScaledFigs(f => ({ ...f, [key]: null }))
    } finally {
      setRedrawing(false)
    }
  }

  const flyt = visteFlytning(summary)

  function generateA2() {
    if (!onAddBlocks) return
    const heading = title ?? '2D Frame FEM'
    const memberExports = summary?._exports?.elements ?? []
    // Prefer member-level entries (id >= 1000); fall back to element-level
    const entries = memberExports.filter(e => e.id >= 1000).length > 0
      ? memberExports.filter(e => e.id >= 1000)
      : memberExports

    const newBlocks = []

    // Heading
    newBlocks.push({ type: 'heading', data: { level: 2, text: `A2 — ${heading}` } })

    // Static model figure
    if (figs?.[0]) {
      newBlocks.push({ type: 'image', data: {
        image_b64: `data:image/png;base64,${figs[0]}`,
        caption: 'Fig. 1 — Statisk model og last', width_pct: 100,
      }})
    }
    // Bending moment diagram (index 2 = BMD in standard order)
    const bmdIdx = figs?.length >= 3 ? 2 : (figs?.length >= 2 ? 1 : -1)
    if (bmdIdx >= 0 && figs?.[bmdIdx]) {
      newBlocks.push({ type: 'image', data: {
        image_b64: `data:image/png;base64,${figs[bmdIdx]}`,
        caption: 'Fig. 2 — Momentkurve', width_pct: 100,
      }})
    }

    if (entries.length > 0) {
      newBlocks.push({ type: 'heading', data: { level: 3, text: 'Eftervisning af stænger' } })
      entries.forEach((entry, i) => {
        // The verification follows the element's material. Without a section
        // reference there is nothing to go on, so fall back to steel and say so
        // in the title rather than silently producing the wrong check.
        const type = CHECK_TYPE_FOR_MATERIAL[entry.material] ?? 'steel_beam'
        const data = {
          title:        entry.label ?? `Element ${entry.id}`,
          label:        `M${i + 1}`,
          load_source:  'fem',
          fem_block_id: blockId,
          fem_elem_id:  entry.id,
          fem_end:      'max',
          span_m:       parseFloat((entry.L_m ?? 1).toFixed(2)),
        }
        if (entry.material === 'steel' && entry.section) {
          data.section = entry.section
          if (entry.grade) data.grade = entry.grade
        }
        if (entry.material === 'timber' && entry.section) {
          const m = /^\s*(\d+(?:[.,]\d+)?)\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*$/.exec(entry.section)
          if (m) {
            data.b_mm = parseFloat(m[1].replace(',', '.'))
            data.h_mm = parseFloat(m[2].replace(',', '.'))
          }
          if (entry.grade) data.grade = entry.grade
        }
        newBlocks.push({ type, data })
      })
    }

    onAddBlocks(newBlocks)
  }

  return (
    <div style={s.resultPanel}>
      {/* Header bar */}
      <button style={s.summaryBar} onClick={() => setOpen(o => !o)}>
        {/* Overskriften på en kørsel er de fire tal eftervisningen falder på.
            M stod her alene, mens V og N skulle findes i elementtabellen. */}
        <span style={s.summaryBadge}>
          M<sub>max</sub> = {fmt(summary.max_moment_kNm)} kNm
          {summary.max_shear_ele != null && <>
            &nbsp;·&nbsp;V<sub>max</sub> = {fmt(summary.max_shear_kN)} kN
          </>}
          {summary.max_axial_ele != null && <>
            &nbsp;·&nbsp;N<sub>max</sub> = {fmt(summary.max_axial_kN)} kN
          </>}
          {summary.kombination && <> ({summary.kombination})</>}
          &nbsp;·&nbsp;
          δ<sub>y</sub> = {fmt(flyt.mm)} mm
          {(flyt.art || flyt.kombination) && <> ({[flyt.art, flyt.kombination].filter(Boolean).join(': ')})</>}
        </span>
        <span style={{ flex: 1 }} />
        {onAddBlocks && (
          <button
            onClick={e => { e.stopPropagation(); generateA2() }}
            style={{ fontSize: 11, padding: '3px 10px', background: '#1e3a5f', color: '#fff',
                     border: 'none', cursor: 'pointer', borderRadius: 2, marginRight: 8 }}>
            ✦ Generate A2
          </button>
        )}
        <span style={s.summaryChevron}>{open ? 'Hide ▲' : 'Show ▼'}</span>
      </button>

      {open && (
        <div style={s.resultBody}>

          {(summary.advarsler ?? []).map((a, i) => (
            <div key={i} style={{ padding: '6px 10px', marginBottom: 8, background: '#fffbeb', color: '#92400e',
                                  border: '1px solid #fde68a', borderRadius: 4, fontSize: 12 }}>⚠ {a}</div>
          ))}

          {/* Tab bar */}
          <div style={{ display: 'flex', gap: 4, marginBottom: 12, flexWrap: 'wrap' }}>
            {TABS.map(t => (
              <button key={t}
                style={{ ...s.tabBtn, ...(tab === t ? s.tabBtnActive : {}) }}
                onClick={() => setTab(t)}>
                {t}
              </button>
            ))}
          </div>

          {/* ── Figures ── */}
          {tab === 'Figurer' && figs?.length > 0 && (() => {
            const comboFigs    = summary?.combo_figs ?? []
            const hasComboFigs = comboFigs.length > 0
            const overlayFigs  = summary?.overlay_figs ?? []
            const hasOverlay   = overlayFigs.length > 0

            // Active figure set. The static set carries the model sketch in
            // front, so the redraw — which only makes the four result curves —
            // has to be spliced back in behind it.
            const isOverlay  = comboIdx === 'overlay' && hasOverlay
            const isStatic   = !isOverlay && (comboIdx === null || !hasComboFigs)
            const baseFigs   = isOverlay ? (overlayEgen ?? overlayFigs)
                             : isStatic  ? figs
                             : (comboFigs[comboIdx]?.figs ?? [])
            // Ordinatskalaen kan ikke tegnes om for et overlay: redraw-
            // endepunktet tager ét saet snitkraefter, og et overlay er mange.
            // state = null skjuler skyderen i stedet for at vise en, der ikke
            // gør noget.
            const redrawn    = isOverlay ? null
                             : scaledFigs[isStatic ? 'static' : comboIdx]
            const activeFigs = redrawn
              ? (isStatic ? [baseFigs[0], ...redrawn] : redrawn)
              : baseFigs
            const labels     = isOverlay
              ? OVERLAY_FIG_LABELS.slice(0, activeFigs.length)
              : isStatic
                ? FIG_LABELS.slice(0, activeFigs.length)
                : COMBO_FIG_LABELS.slice(0, activeFigs.length)
            const idx = Math.min(figIdx, activeFigs.length - 1)
            // Overlayet har sit eget endepunkt, der ogsaa tager en skala, saa
            // skyderen virker her nu. state bruges kun til at afgoere, OM den
            // vises; selve gentegningen gaar gennem tegnOverlay().
            const state = isOverlay
                        ? (summary?.diagram_state ?? null)
                        : isStatic
                          ? summary?.diagram_state
                          : (comboFigs[comboIdx]?.state ?? summary?.diagram_state)
            const valgteNavne = valgte ?? comboFigs.map(cf => cf.name)

            return (
              <div>
                {/* Combination selector — only when combo mode */}
                {hasComboFigs && (
                  <div style={{ marginBottom: 10 }}>
                    <div style={s.detailLabel}>Lastkombination</div>
                    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 4 }}>
                      <button
                        style={{ ...s.tabBtn, ...(isStatic ? s.tabBtnActive : {}) }}
                        onClick={() => setComboIdx(null)}>
                        Statisk model
                      </button>
                      {comboFigs.map((cf, ci) => (
                        <button key={ci}
                          style={{ ...s.tabBtn, ...(comboIdx === ci ? s.tabBtnActive : {}) }}
                          onClick={() => { setComboIdx(ci); setFigIdx(0) }}>
                          {cf.name}
                        </button>
                      ))}
                      {/* Alle kombinationer oven paa hinanden. Staar sidst,
                          fordi det er et opslag man laver EFTER at have set
                          den enkelte — og fordi listen ellers begynder med
                          noget, der kun findes ved mere end én kombination. */}
                      {hasOverlay && (
                        <button
                          style={{ ...s.tabBtn,
                                   ...(isOverlay ? s.tabBtnActive : {}),
                                   fontWeight: 600 }}
                          onClick={() => { setComboIdx('overlay'); setFigIdx(0) }}
                          title="Alle kombinationers kurver i ét plot, med fælles ordinatskala">
                          ⧉ Alle kombinationer
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {/* Hvilke kombinationer overlayet viser.
                    Fire kurver paa den samme ramme ligger taet, og tre af dem
                    kan godt vaere naesten ens — saa er det ikke tegningen, der
                    skal laeses bedre, det er de to man faktisk sammenligner,
                    der skal blive tilbage. */}
                {isOverlay && (
                  <div style={{ marginBottom: 10 }}>
                    <div style={s.detailLabel}>Vis kombinationer</div>
                    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap',
                                  marginTop: 4, alignItems: 'center' }}>
                      {comboFigs.map((cf, ci) => {
                        const til = valgteNavne.includes(cf.name)
                        return (
                          <button key={ci} disabled={redrawing}
                            style={{ ...s.tabBtn,
                                     ...(til ? s.tabBtnActive : {}),
                                     opacity: til ? 1 : 0.45 }}
                            onClick={() => {
                              const naeste = til
                                ? valgteNavne.filter(n => n !== cf.name)
                                : [...valgteNavne, cf.name]
                              // Raekkefoelgen skal foelge kombinationerne og
                              // ikke rekkefoelgen man klikkede i — ellers
                              // skifter farverne, hver gang man slaar noget
                              // til igen.
                              const ordnet = comboFigs
                                .map(x => x.name)
                                .filter(n => naeste.includes(n))
                              setValgte(ordnet)
                              tegnOverlay(ordnet, scale)
                            }}>
                            {til ? '☑' : '☐'}  {cf.name}
                          </button>
                        )
                      })}
                      {valgte && (
                        <button style={s.scaleReset} disabled={redrawing}
                          onClick={() => { setValgte(null)
                                           tegnOverlay(null, scale) }}>
                          Vis alle
                        </button>
                      )}
                      {redrawing && <span style={s.scaleBusy}>tegner …</span>}
                    </div>
                    {valgteNavne.length === 0 && (
                      <div style={{ fontSize: 12, color: '#e67e22',
                                    marginTop: 6 }}>
                        Ingen kombinationer valgt — slå mindst én til for at se
                        en kurve.
                      </div>
                    )}
                  </div>
                )}

                {/* Diagram type tabs */}
                <div style={{ display: 'flex', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
                  {labels.map((lbl, i) => (
                    <button key={i}
                      style={{ ...s.tabBtn, ...(idx === i ? s.tabBtnActive : {}) }}
                      onClick={() => setFigIdx(i)}>
                      {lbl}
                    </button>
                  ))}
                </div>
                {/* Ordinatskala. Den automatiske skala gør den største
                    ordinat lige høj hver gang, hvilket er rigtigt lige indtil
                    kurverne støder ind i nabofagene på en ramme — eller indtil
                    en næsten ret kurve skal aflæses. Den rører kun tegningen:
                    tallene kommer fra den kørsel der allerede er lavet. */}
                {idx > 0 && state && (
                  <div style={s.scaleRow}>
                    <span style={s.detailLabel}>Ordinat</span>
                    <input type="range" min="0.3" max="3" step="0.1"
                      value={scale} disabled={redrawing}
                      onChange={e => setScale(parseFloat(e.target.value))}
                      onMouseUp={e => isOverlay
                        ? tegnOverlay(valgte, parseFloat(e.target.value))
                        : redraw(parseFloat(e.target.value), state,
                                 isStatic ? 'static' : comboIdx)}
                      onKeyUp={e => isOverlay
                        ? tegnOverlay(valgte, parseFloat(e.target.value))
                        : redraw(parseFloat(e.target.value), state,
                                 isStatic ? 'static' : comboIdx)}
                      onTouchEnd={e => isOverlay
                        ? tegnOverlay(valgte, scale)
                        : redraw(scale, state, isStatic ? 'static' : comboIdx)}
                      style={{ flex: 1, maxWidth: 220 }} />
                    <span style={s.scaleValue}>{scale.toFixed(1)}×</span>
                    {scale !== 1 && (
                      <button style={s.scaleReset} disabled={redrawing}
                        onClick={() => { setScale(1)
                          if (isOverlay) tegnOverlay(valgte, 1)
                          else redraw(1, state, isStatic ? 'static' : comboIdx) }}>
                        Nulstil
                      </button>
                    )}
                    {redrawing && <span style={s.scaleBusy}>tegner …</span>}
                  </div>
                )}
                {activeFigs[idx] && (
                  <img src={`data:image/png;base64,${activeFigs[idx]}`}
                    alt={labels[idx]}
                    style={{ width: '100%', display: 'block' }} />
                )}
              </div>
            )
          })()}

          {/* ── Buckling ── */}
          {tab === 'Stabilitet' && (() => {
            const acr         = summary?.alpha_cr ?? null
            const buckLengths = summary?.buckling_lengths   ?? {}
            const buckRows   = Object.entries(buckLengths)
            const acrColor = !acr ? '#94a3b8'
              : acr.klasse === 'ikke svajfølsom' ? '#15803d'
              : acr.klasse === 'svajfølsom'      ? '#b45309' : '#dc2626'
            return (
              <div>
                {/* Sway stability — EN 1993-1-1 § 5.2.1(4)B */}
                {acr ? (
                  <div style={{ border: '1px solid #e2e8f0', borderLeft: `3px solid ${acrColor}`,
                                background: '#f8fafc', padding: '12px 14px', marginBottom: 16 }}>
                    <div style={{ display: 'flex', gap: 12, alignItems: 'baseline', flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 13, fontWeight: 700 }}>
                        α_cr = {acr.alpha_cr ?? '∞'}
                      </span>
                      <span style={{ fontSize: 11.5, fontWeight: 700, color: acrColor,
                                     textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                        {acr.klasse}
                      </span>
                      <span style={{ fontSize: 11, color: '#94a3b8' }}>{acr.metode}</span>
                    </div>
                    <div style={{ fontSize: 12, color: '#475569', lineHeight: 1.55, marginTop: 7 }}>
                      {acr.konsekvens}
                    </div>
                    <div style={{ fontSize: 11, color: '#64748b', marginTop: 9, fontFamily: 'var(--font-mono, monospace)' }}>
                      V_Ed = {acr.V_Ed_kN} kN · h = {acr.h_m} m ·
                      {' '}H = φ·V_Ed = {acr.H_probe_kN} kN · δ_H = {acr.delta_H_mm} mm
                      {' '}· φ = {acr.phi} (α_h = {acr.alpha_h}, α_m = {acr.alpha_m}, m = {acr.antal_soejler})
                    </div>
                    {(acr.forbehold ?? []).map((f, i) => (
                      <div key={i} style={{ fontSize: 11, color: '#b45309', marginTop: 6, lineHeight: 1.5 }}>
                        {f}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ ...s.hint, padding: '8px 0' }}>
                    α_cr kunne ikke bestemmes — kræver søjler fra en understøtning og lodret last.
                  </div>
                )}

                {/* Buckling length table */}
                {buckRows.length > 0 && (
                  <div style={{ marginTop: 16 }}>
                    <div style={s.detailLabel}>
                      Effective buckling lengths — Wood's stiffness-distribution method (EN 1993-1-1 Annex B)
                    </div>
                    <div style={{ ...s.hint, marginBottom: 6 }}>
                      η = relative rotational stiffness at each end (0 = fixed, 1 = pinned).
                      Non-sway: k ∈ [0.5, 1.0] · Sway: k ≥ 1.0.
                      Select the applicable case for the actual frame bracing condition.
                    </div>
                    <Tbl
                      headers={['Elem', 'L (m)', 'N_Ed (kN)', 'η_i', 'η_j',
                                'k (non-sway)', 'L_cr,ns (m)', 'k (sway)', 'L_cr,sw (m)']}
                      rows={buckRows.map(([eid, v]) => [
                        eid,
                        v.L_m.toFixed(3),
                        v.N_Ed_kN.toFixed(1),
                        v.eta_i.toFixed(3),
                        v.eta_j.toFixed(3),
                        v.k_ns.toFixed(3),
                        v.L_cr_ns_m.toFixed(3),
                        v.k_sw.toFixed(3),
                        v.L_cr_sw_m.toFixed(3),
                      ])}
                    />
                  </div>
                )}
              </div>
            )
          })()}

          {/* ── Elements ── */}
          {/* ── Envelope (combination mode) ── */}
          {tab === 'Elementer' && summary?.envelope && (
            <div style={{ marginBottom: 14 }}>
              <div style={s.detailLabel}>Envelope — worst case per element (all combinations)</div>
              <Tbl
                headers={['Elem', 'M_max (kNm)', 'Governing combo (M)', 'V_max (kN)', 'N_max (kN)']}
                rows={Object.entries(summary.envelope).map(([eid, v]) => [
                  eid,
                  v.M_max_kNm.toFixed(2), v.M_combo,
                  v.V_max_kN.toFixed(2),  v.N_max_kN.toFixed(2),
                ])}
              />
            </div>
          )}

          {tab === 'Elementer' && (
            <div>
              <div style={s.detailLabel}>Tværsnit</div>
              <Tbl
                headers={['Elem', 'Type', 'ni→nj', 'L (m)', 'Tværsnit', 'E (GPa)', 'A (cm²)', 'Iz (cm⁴)', 'Release']}
                rows={(summary.ele_force_table ?? []).map(e => [
                  e.id, e.type, `${e.ni}→${e.nj}`, e.L_m.toFixed(2),
                  e.section_resolved?.beskrivelse ?? (e.section ?? 'egne tal'),
                  e.E_GPa, e.A_cm2, e.type === 'beam' ? e.Iz_cm4 : '—', e.release,
                ])}
              />
              {/* A mistyped section falls back to the element's own numbers —
                  say so, or the analysis quietly runs on the wrong stiffness. */}
              {(summary.ele_force_table ?? []).filter(e => e.section_error).map(e => (
                <div key={e.id} style={{ fontSize: 11, color: '#b45309', marginTop: 6 }}>
                  Element {e.id}: {e.section_error} — der er regnet med elementets egne E/A/I.
                </div>
              ))}
              <div style={{ ...s.hint, marginTop: 6 }}>
                Er der valgt et tværsnit, udledes E, A og Iz af det — og eftervisningen
                nedenfor arver samme tværsnit, så de to ikke kan komme til at afvige.
              </div>
              <div style={{ ...s.detailLabel, marginTop: 12 }}>Snitkræfter (lokale akser)</div>
              <table style={s.table}>
                <thead>
                  <tr>
                    {['Elem','N_i (kN)','V_i (kN)','M_i (kNm)','N_j (kN)','V_j (kN)','M_j (kNm)',
                      'M_max (kNm)','ved x (m)',''].map(h => (
                      <th key={h} style={s.th}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(summary.ele_force_table ?? []).map((e, i) => (
                    <tr key={e.id} style={{ background: i % 2 ? '#fafafa' : '#fff' }}>
                      <td style={{ ...s.td, fontWeight: 400 }}>{e.id}</td>
                      <td style={s.td}>{e.N_i_kN.toFixed(2)}</td>
                      <td style={s.td}>{e.V_i_kN.toFixed(2)}</td>
                      <td style={s.td}>{e.M_i_kNm.toFixed(2)}</td>
                      <td style={s.td}>{e.N_j_kN.toFixed(2)}</td>
                      <td style={s.td}>{e.V_j_kN.toFixed(2)}</td>
                      <td style={s.td}>{e.M_j_kNm.toFixed(2)}</td>
                      {/* The design moment. On a member with a distributed
                          load it sits between the nodes, so the end columns
                          above can both read zero while this does not. */}
                      <td style={{ ...s.td, fontWeight: 700 }}>
                        {e.M_max_kNm != null ? e.M_max_kNm.toFixed(2) : '—'}
                      </td>
                      <td style={s.td}>
                        {e.x_M_max_m != null ? e.x_M_max_m.toFixed(2) : '—'}
                      </td>
                      <td style={{ ...s.td, padding: '3px 6px' }}>
                        <CreateCheckButton
                          elemId={e.id}
                          elemL={e.L_m}
                          blockId={blockId}
                          onAddBlock={onAddBlock}
                          material={e.material}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* ── Nodes ── */}
          {tab === 'Knuder' && (
            <Tbl
              headers={['Node', 'x (m)', 'y (m)', 'δ_x (mm)', 'δ_y (mm)', 'θ_z (mrad)']}
              rows={(summary.node_disp_table ?? []).map(n => [
                n.id, n.x_m, n.y_m,
                n.ux_mm.toFixed(3), n.uy_mm.toFixed(3), n.rz_mrad.toFixed(3),
              ])}
            />
          )}

          {/* ── Loads ── */}
          {tab === 'Laster' && (
            (summary.loads_table ?? [])[0]?.vaerdi != null ? (
              <Tbl
                headers={['Type', 'Hvor', 'Lasttilfælde', 'Retning', 'Størrelse']}
                rows={summary.loads_table.map(l => [l.type, l.target, l.lasttilfaelde, l.retning, l.vaerdi])}
              />
            ) : (
              <Tbl
                headers={['Type', 'Target', 'Fx (kN)', 'Fy (kN)', 'Mz (kNm)', 'wy (kN/m)', 'wx (kN/m)']}
                rows={(summary.loads_table ?? []).map(l => [
                  l.type, l.target,
                  l.Fx_kN  != null ? l.Fx_kN.toFixed(2)  : '—',
                  l.Fy_kN  != null ? l.Fy_kN.toFixed(2)  : '—',
                  l.Mz_kNm != null ? l.Mz_kNm.toFixed(2) : '—',
                  l.wy_kNm != null ? l.wy_kNm.toFixed(2) : '—',
                  l.wx_kNm != null ? l.wx_kNm.toFixed(2) : '—',
                ])}
              />
            )
          )}

          {/* ── Reactions ── */}
          {tab === 'Reaktioner' && (
            <Tbl
              headers={['Node', 'Fx (kN)', 'Fy (kN)', 'Mz (kNm)']}
              rows={Object.entries(summary.reactions ?? {}).map(([nid, R]) => [
                nid, R.Fx_kN.toFixed(2), R.Fy_kN.toFixed(2), R.Mz_kNm.toFixed(2),
              ])}
            />
          )}

        </div>
      )}
    </div>
  )
}

// ── Main block ────────────────────────────────────────────────────────────────

export default function GeneralFrameFemBlock({ block, onChange, blocks = [], onAddBlock, onAddBlocks, standalone = null }) {
  const d = block.data
  const [running, setRunning] = useState(false)
  const [error,   setError]   = useState(null)
  const [wsOpen,  setWsOpen]  = useState(false)

  const comboBlocks      = blocks.filter(b => b.type === 'load_combo')
  // Vindblokke med et resultat. En uberegnet blok har ingen zoner at hente,
  // og at vise den i listen ville love noget, den ikke kan holde.
  const vindBlokke       = blocks.filter(
    b => b.type === 'wind_load' && (b.data?._exports?.zoner ?? []).length)
  const loadCaseBlocks   = blocks.filter(b => b.type === 'frame_load_cases')
  const selLoadCaseBlock = loadCaseBlocks.find(b => b.id === d.load_cases_block_id)
                           ?? loadCaseBlocks[0]
  const loadCaseCombos   = selLoadCaseBlock?.data?._exports?.combinations ?? []
  const loadCasesReady   = loadCaseCombos.length > 0

  const loadMode = d.load_mode ?? 'simple'   // 'simple' | 'load_cases' (gammel)

  // Modellens lasttilfælde — som i RFEM og FEM-Design.
  //
  // De bor i blokken, ved siden af den model de virker på. Tom liste betyder,
  // at blokken opfører sig præcis som før de fandtes: én beregning med
  // lasterne, som de står, eller den gamle virkning/variant-vej.
  const tilfaelde = d.load_cases ?? []

  // k_mod følger den KORTESTE lastvarighed i kombinationen (EN 1995-1-1
  // §3.1.3). En medvirkende vindlast med ψ₀ = 0,3 ændrer næsten ingenting ved
  // snitkraften, men løfter k_mod fra 0,90 til 1,10 — altså bæreevnen med
  // 22 %. Derfor dannes kombinationerne også uden de kortvarige medvirkende.
  //
  // Kun når der er træ i modellen. For stål kan de aldrig blive
  // dimensionsgivende — færre laster, samme bæreevne — så dér ville de kun
  // være ekstra rækker i rapporten.
  const harTrae = (d.elements ?? []).some(e => e.material === 'timber')

  function saetTilfaelde(liste) { update({ load_cases: liste }) }
  function opdaterTilfaelde(i, v) {
    const a = [...tilfaelde]; a[i] = v; saetTilfaelde(a)
  }
  function tilfoejTilfaelde() {
    // Nummeret må ikke genbruges: lasterne peger på det, og et genbrugt
    // nummer ville flytte en last til et andet tilfælde uden at nogen rørte
    // lasten.
    const nr = tilfaelde.reduce((m, t) => Math.max(m, t.nr ?? 0), 0) + 1
    const kat = tilfaelde.length === 0 ? 'permanent' : 'imposed'
    saetTilfaelde([...tilfaelde, {
      nr, navn: kat === 'permanent' ? 'Egenlast' : `Lasttilfælde ${nr}`,
      kategori: kat,
    }])
  }
  function fjernTilfaelde(i) {
    const fjernet = tilfaelde[i]
    // ÉT update-kald. update() spreder ...d fra den gengivelse, funktionen
    // blev lavet i, så to kald efter hinanden ville lade det andet skrive det
    // førstes ændring væk — uden en fejl at se.
    //
    // Lasterne, der pegede på tilfældet, mister deres tilknytning i stedet
    // for at pege på noget, der ikke findes. De bliver stående og markeres;
    // en last, der forsvandt sammen med sit tilfælde, ville være en lydløs
    // ændring af modellen.
    update({
      load_cases: tilfaelde.filter((_, j) => j !== i),
      loads: (d.loads ?? []).map(l =>
        l.lc === fjernet?.nr ? { ...l, lc: undefined } : l),
    })
  }

  const [previewing, setPreviewing] = useState(false)
  // The raw lists start closed once there is a model to hide — they are the
  // way in when there is nothing yet, and clutter once there is.
  const [rawOpen, setRawOpen] = useState((d.elements ?? []).length === 0)

  function update(changes) {
    onChange({ ...block, data: { ...d, ...changes } })
  }

  // Et resultat kommer ind flere sekunder efter, der blev trykket Regn. Det
  // skal flettes ind i blokken, som den ser ud NU — ellers slettes alt, der
  // blev rettet imens (en knude tilføjet under kørslen forsvandt igen).
  const seneste = useRef(block)
  seneste.current = block
  function opdaterSeneste(changes) {
    const b = seneste.current
    onChange({ ...b, data: { ...b.data, ...changes } })
  }

  async function handlePreview() {
    setPreviewing(true)
    try {
      const res = await previewGeneralFrameFem({
        title: d.title ?? '2D Frame FEM',
        nodes: d.nodes ?? [], elements: d.elements ?? [],
        supports: d.supports ?? [], loads: d.loads ?? [],
        equal_dofs: equalDofs,
      })
      update({ _model_b64: res._model_b64 })
    } catch (err) {
      setError(err.message)
    } finally {
      setPreviewing(false)
    }
  }

  // Nodes
  const nodes = d.nodes ?? []
  function updateNode(i, v)  { const a = [...nodes]; a[i] = v; update({ nodes: a }) }
  function addNode()          { const id = (nodes[nodes.length - 1]?.id ?? 0) + 1
                                update({ nodes: [...nodes, { id, x: 0, y: 0 }] }) }
  function removeNode(i)      { update({ nodes: nodes.filter((_, j) => j !== i) }) }

  // Elements
  const elements = d.elements ?? []
  function updateElem(i, v)  { const a = [...elements]; a[i] = v; update({ elements: a }) }
  function addElem()          { const id = (elements[elements.length - 1]?.id ?? 0) + 1
                                const ni = nodes[nodes.length - 2]?.id ?? 1
                                const nj = nodes[nodes.length - 1]?.id ?? 2
                                update({ elements: [...elements, { id, ni, nj, type: 'beam', release: 'none', E_GPa: 210, A_cm2: 39.1, Iz_cm4: 3892 }] }) }
  function removeElem(i)      { update({ elements: elements.filter((_, j) => j !== i) }) }

  // ── Members ─────────────────────────────────────────────────────────────────
  const { members, loose } = groupMembers(elements, nodes)
  const memberChecks = withAxial(d._member_checks, d._exports)

  /** One section for the whole member — it is one piece of timber. */
  function setMemberSection(memberId, patch) {
    update({ elements: elements.map(el => {
      if (el.member_id !== memberId) return el
      const next = { ...el, ...patch }
      for (const k of ['material', 'section', 'grade'])
        if (next[k] === undefined) delete next[k]
      return next
    }) })
  }

  /** Removing a member takes its elements, and the nodes nothing else holds. */
  function removeMember(memberId) {
    const keep = elements.filter(el => el.member_id !== memberId)
    const used = new Set()
    for (const el of keep) { used.add(el.ni); used.add(el.nj) }
    for (const sp of supports) used.add(sp.node_id)
    for (const eq of equalDofs) { used.add(eq.r_node); used.add(eq.c_node) }
    update({ elements: keep, nodes: nodes.filter(n => used.has(n.id)) })
  }

  // Supports
  const supports = d.supports ?? []
  function updateSup(i, v)   { const a = [...supports]; a[i] = v; update({ supports: a }) }
  function addSup()           { update({ supports: [...supports, { node_id: nodes[0]?.id ?? 1, ux: true, uy: true, rz: false }] }) }
  function removeSup(i)       { update({ supports: supports.filter((_, j) => j !== i) }) }

  // Equal-DOF constraints
  const equalDofs = d.equal_dofs ?? []

  // Blokken starter tom, saa "Koer FEM" kan trykkes paa ingenting. Serveren
  // afviser det pent -- validate_model siger praecis hvad der mangler -- men
  // en rundtur til serveren for at faa at vide, at man ikke har tegnet noget
  // endnu, er ikke et svar, det er en forsinkelse.
  const tomModel = nodes.length < 2 || elements.length === 0
  function updateEqDof(i, v) { const a = [...equalDofs]; a[i] = v; update({ equal_dofs: a }) }
  function addEqDof()        { update({ equal_dofs: [...equalDofs, { r_node: 1, c_node: 2, dofs: [1, 2] }] }) }
  function removeEqDof(i)    { update({ equal_dofs: equalDofs.filter((_, j) => j !== i) }) }

  // Loads
  const loads = d.loads ?? []
  function updateLoad(i, v)  { const a = [...loads]; a[i] = v; update({ loads: a }) }
  function addLoad(type)      { update({ loads: [...loads,
    type === 'udl'
      ? { type: 'udl', target: 'elem', elem_id: elements[0]?.id ?? 1, direction: 'vertical', value_kNm: 10 }
      : type === 'vind_udl'
      ? { type: 'vind_udl', elem_id: elements[0]?.id ?? 1,
          vind_label: vindBlokke[0]?.data?._exports?.label ?? '',
          zone: 'D', c_pi: 0.2 }
      : type === 'combo_udl'
      ? { type: 'combo_udl', elem_id: elements[0]?.id ?? 1, combo_label: comboBlocks[0]?.data?.label ?? '' }
      : { type: 'nodal',     node_id: nodes[0]?.id    ?? 1, Fx_kN: 0, Fy_kN: 0, Mz_kNm: 0 }
  ]}) }
  function removeLoad(i)      { update({ loads: loads.filter((_, j) => j !== i) }) }

  // Baerer bare én last en virkning, kombineres der. Det er hele kontakten:
  // ingen tilstand at vaelge, ingen knap at finde -- feltet paa lasten er
  // baade valget og forklaringen.
  // Der kombineres, saa snart der er et lasttilfaelde -- eller, i et gammelt
  // dokument, en last der baerer en virkning.
  const kombinerer = tilfaelde.length > 0 || loads.some(l => l.virkning)
  const antalVirkninger = tilfaelde.length > 0
    ? tilfaelde.length
    : new Set(loads.filter(l => l.virkning)
                   .map(l => l.virkning + (l.variant ? '·' + l.variant : ''))).size
  // Laster uden tilfaelde indgaar ikke i nogen kombination. Det skal siges --
  // en last, der stilfaerdigt falder ud, giver en for lille eftervisning, og
  // alle tallene i den ser normale ud.
  const udenTilfaelde = tilfaelde.length > 0
    ? loads.filter(l => l.type !== 'combo_udl' && l.lc == null).length
    : 0

  // Kombinationstabellen, FØR der køres.
  //
  // Den kommer fra serveren og ikke fra en kopi af EN 1990 her i browseren.
  // En tabel, der regnes af noget andet end det, der regner, kan vise noget
  // andet end det, der bliver eftervist — og den ville se fuldstændig rigtig
  // ud imens.
  const [kombiTabel, setKombiTabel] = useState([])
  const [kombiFejl,  setKombiFejl]  = useState(null)

  // Faktorerne afhænger kun af HVILKE virkninger der er påsat og af
  // konsekvensklassen — ikke af hvor store lasterne er. Derfor hentes der
  // ikke en ny tabel, hver gang der tastes et tal.
  const kombiNoegle = JSON.stringify([
    loads.map(l => [l.virkning ?? '', l.variant ?? '', l.lc ?? '']),
    tilfaelde.map(t => [t.nr, t.navn, t.kategori, t.gruppe ?? '', t.nyttelastkategori ?? '']),
    d.egne_kombinationer ?? [], !!d.kun_egne,
    d.consequence_class ?? 'CC2',
    d.method ?? '6.10ab',
    d.gunstig_egenlast !== false,
    harTrae,
  ])

  useEffect(() => {
    if (!kombinerer || loadMode !== 'simple') { setKombiTabel([]); return }
    let afbrudt = false
    const t = setTimeout(async () => {
      try {
        const r = await kombinationerGeneralFrameFem({
          loads,
          load_cases:        tilfaelde,
          method:            d.method ?? '6.10ab',
          consequence_class: d.consequence_class ?? 'CC2',
          gunstig_egenlast:  d.gunstig_egenlast !== false,
          kmod_varianter:    harTrae,
          egne_kombinationer: d.egne_kombinationer ?? [],
          kun_egne:          !!d.kun_egne,
        })
        if (!afbrudt) { setKombiTabel(r.kombinationer ?? []); setKombiFejl(null) }
      } catch (e) {
        // Tabellen er en forhåndsvisning. Kan den ikke hentes, siges det —
        // men "Kør FEM" spærres ikke: kørslen danner sine kombinationer selv.
        if (!afbrudt) { setKombiTabel([]); setKombiFejl(e.message ?? String(e)) }
      }
    }, 250)
    return () => { afbrudt = true; clearTimeout(t) }
  }, [kombiNoegle, kombinerer, loadMode])

  // Fravalgte kombinationer, ved navn. Navnet bærer faktorerne, så ændrer
  // lasterne sig, passer et gammelt fravalg ikke længere på nogen kombination
  // — og så falder det bort, og kombinationen køres. Den vej er den rigtige:
  // en glemt udelukkelse giver en eftervisning for meget, ikke en for lidt.
  const fravalg = d.combo_fravalg ?? []
  function toggleKombi(navn) {
    update({ combo_fravalg: fravalg.includes(navn)
      ? fravalg.filter(n => n !== navn)
      : [...fravalg, navn] })
  }
  const tilvalgte = kombiTabel.filter(k => !fravalg.includes(k.name))
  // Alt fravalgt er ikke et fravalg, det er en tom eftervisning. Serveren
  // afviser den — knappen skal ikke sende afsted for at få det at vide.
  const alleFravalgt = kombinerer && kombiTabel.length > 0
                       && tilvalgte.length === 0
  // Handlingerne på tværs af alle kombinationer, i den rækkefølge de dukker op.
  const kombiHandlinger = []
  for (const k of kombiTabel)
    for (const h of Object.keys(k.factor_table ?? {}))
      if (!kombiHandlinger.includes(h)) kombiHandlinger.push(h)

  async function handleRun() {
    setRunning(true); setError(null)
    // Hashen af de inddata, der regnes på. Resultatet stemples med den (og
    // ikke med blokkens inddata, når svaret kommer), så en ændring under
    // kørslen markerer resultatet som forældet i stedet for at skjule det.
    const koertHash = hashCalcInputs(d)
    try {
      // En dellast med Fra >= Til blev stille til ingenting, når den blev delt
      // ud på stangens elementer, og en Til ud over stangen blev klippet af.
      const dk = (v) => Number(v).toFixed(2).replace('.', ',')
      const fejl = []
      for (const ld of loads) {
        if (ld.type !== 'udl' || (ld.x1 == null && (ld.x2 == null || ld.x2 === ''))) continue
        const L = loadSpan(ld, elements, nodes)
        if (!(L > 0)) continue
        const f = Number(ld.x1 ?? 0), t = ld.x2 != null && ld.x2 !== '' ? Number(ld.x2) : L
        const hvor = (ld.target ?? 'elem') === 'member' ? `stang ${ld.member_id}` : `element ${ld.elem_id}`
        if (f < -1e-6 || t > L + 1e-6) fejl.push(`Linjelasten på ${hvor} går fra x = ${dk(f)} til ${dk(t)} m, men ${hvor} er ${dk(L)} m lang.`)
        else if (t - f <= 1e-9) fejl.push(`Linjelasten på ${hvor} går fra x = ${dk(f)} til ${dk(t)} m. "Fra" skal være mindre end "Til".`)
      }
      if (fejl.length) throw new Error('Modellen kan ikke regnes:\n· ' + fejl.join('\n· '))

      let resolvedLoads = []
      let combinations  = []
      // Erklæret HER og ikke inde i else-grenen. Den bruges i kaldet nedenfor,
      // som ligger uden for grenen — og en let-erklæring i en blok findes ikke
      // udenfor den. Det er samme fejl som exports_ i træbjælken: den ville
      // kun vise sig, når man faktisk brugte simpel tilstand.
      let sls = {}

      if (loadMode === 'load_cases') {
        // Combination mode — expand any member_id loads to constituent elem_ids, then pass to backend
        combinations = loadCaseCombos.map(combo => ({
          ...combo,
          loads: expandMemberLoads(combo.loads, elements, nodes),
        }))
      } else {
        // Simple mode — resolve combo_udl, expand member UDL to per-element loads
        const resolved = loads.flatMap(ld => {
          if (ld.type === 'vind_udl') {
            // Zonetrykket hentes i vindblokkens eksport. Findes zonen ikke,
            // bliver lasten IKKE til nul: den sendes videre som den er, og
            // serveren afviser den. En vindlast, der stilfærdigt blev nul,
            // ville se ud som en model uden vind — og alle tal i den ville
            // se normale ud.
            const r = vindZone(vindBlokke, ld.vind_label, ld.zone ?? 'D',
                               ld.c_pi ?? 0.2)
            if (!r) return [ld]
            const w = r.w_kNm != null ? r.w_kNm : r.w_kNm2
            return [{ ...ld, type: 'udl', direction: 'perpendicular',
                      value_kNm: w, zone: undefined, vind_label: undefined,
                      c_pi: undefined }]
          }
          if (ld.type === 'combo_udl') {
            const cb = comboBlocks.find(b => b.data.label === ld.combo_label) ?? comboBlocks[0]
            const w  = cb?.data?._exports?.E_d_uls ?? 0
            return [{ type: 'udl', elem_id: ld.elem_id ?? 1, wy_kNm: w, wx_kNm: 0 }]
          }
          // Punktlast på en stang → et smalt afsnit på elementet under den.
          if (ld.type === 'point') return expandLoads([ld], elements, nodes)
          if (ld.type === 'udl' && ld.target === 'member' && ld.member_id != null) {
            // Member load → the elements under it. Fra/til are measured
            // along the whole member, so a load on the first e/10 of a rafter
            // lands on the first element only, however the rafter is split.
            return expandLoads([ld], elements, nodes)
          }
          return [ld]
        })

        // ── Anvendelsesgrænsetilstand ────────────────────────────────────
        // Lasterne påføres igen med deres karakteristiske værdier: G alene og
        // Q alene. Analysen er lineær, så to ekstra kørsler giver alt hvad
        // §2.2.3(5) skal bruge — den permanente del kryber fuldt, den
        // variable kun med sin kvasi-permanente andel.
        //
        // Kun når ALLE linjelaster kommer fra en lastkombination. Er der en
        // håndtastet last iblandt, kender vi ikke dens opdeling, og et
        // ufuldstændigt sæt ville give en for LILLE nedbøjning — værre end
        // ingen.
        const udlLaster = loads.filter(l => l.type === 'udl' || l.type === 'combo_udl')
        const alleFraKombi = udlLaster.length > 0
                             && udlLaster.every(l => l.type === 'combo_udl')

        const slsSaet = (noegle) => loads.flatMap(ld => {
          if (ld.type !== 'combo_udl') return []
          const cb = comboBlocks.find(b => b.data.label === ld.combo_label) ?? comboBlocks[0]
          const w  = cb?.data?._exports?.[noegle]
          return w ? [{ type: 'udl', elem_id: ld.elem_id ?? 1, wy_kNm: w, wx_kNm: 0 }] : []
        })

        if (alleFraKombi) {
          const cb0 = comboBlocks.find(b => b.data.label === udlLaster[0].combo_label)
                      ?? comboBlocks[0]
          sls = {
            loads_sls_G: slsSaet('G_k'),
            loads_sls_Q: slsSaet('Q_k_sum'),
            psi_2: cb0?.data?._exports?.psi_2 ?? 0,
          }
        }
        resolvedLoads = resolved
      }

      const res = await calcGeneralFrameFem({
        title:        d.title ?? '2D Frame FEM',
        nodes, elements, supports,
        loads:        resolvedLoads,
        combinations,
        // Modellens lasttilfælde. Er de der, kombineres der over dem; er de
        // tomme, falder serveren tilbage på virkning/variant på den enkelte
        // last, og et gammelt dokument regner præcis som før.
        load_cases:   tilfaelde,
        situationer:  d.situationer ?? [],
        equal_dofs:   equalDofs,
        diagram_scale: d.diagram_scale ?? 1,
        consequence_class: d.consequence_class ?? 'CC2',
        method:       d.method ?? '6.10ab',
        // Fravalgte kombinationer sendes med ved navn. De står i dokumentet,
        // så en eftervisning, hvor en kombination er udeladt, siger det selv.
        combo_fravalg: fravalg,
        egne_kombinationer: d.egne_kombinationer ?? [],
        kun_egne:      !!d.kun_egne,
        egenvaegt:     d.egenvaegt ?? null,
        // Egenlasten som gunstig. Slået til, hvis feltet aldrig er rørt —
        // derfor !== false og ikke ?? true: et gammelt dokument uden feltet
        // skal have de gunstige kombinationer med, ikke undvære dem.
        gunstig_egenlast: d.gunstig_egenlast !== false,
        // Samme vaerdi som forhaandsvisningen faar. Divergerede de to, ville
        // tabellen vise andre kombinationer end dem, der blev eftervist.
        kmod_varianter:   harTrae,
        service_class: d.service_class ?? 1,
        load_duration: d.load_duration ?? 'medium',
        limit_inst:    d.limit_inst    ?? 400,
        limit_net_fin: d.limit_net_fin ?? 300,
        ...sls,
      })

      // Build _exports so capacity check blocks can read element forces.
      //
      // The design action is the worst value *along* the element, which the
      // backend now reports as N/V/M_max. Reading the end values instead
      // understates the moment on every member with a distributed load — on a
      // simply supported span the ends carry none at all. The fallbacks keep
      // results produced by an older backend readable.
      const worstM = e => e.M_max_kNm ?? Math.max(Math.abs(e.M_i_kNm), Math.abs(e.M_j_kNm))
      const worstV = e => e.V_max_kN  ?? Math.max(Math.abs(e.V_i_kN),  Math.abs(e.V_j_kN))
      const worstN = e => e.N_max_kN  ?? Math.max(Math.abs(e.N_i_kN),  Math.abs(e.N_j_kN))

      const eleTable        = res._summary?.ele_force_table ?? []
      const envelope        = res._summary?.envelope        ?? {}
      const timberEnvelope  = res._summary?.timber_envelope ?? {}

      // Member-level entries: worst-case forces across all sub-elements (id = 1000 + member_id)
      const memberIds = [...new Set(elements.filter(e => e.member_id != null).map(e => e.member_id))]
      const memberEntries = memberIds.map(mid => {
        const subElems = eleTable.filter(e => {
          const def = elements.find(el => el.id === e.id)
          return def?.member_id === mid
        })
        if (subElems.length === 0) return null
        const firstE = subElems[0]; const lastE = subElems[subElems.length - 1]
        const totalL = subElems.reduce((s, e) => s + e.L_m, 0)
        // For timber: find sub-element with worst M/k_mod ratio (SC2 as representative)
        // timber_envelope stores this per service class
        // Sammenlignes på M/k_mod, ikke på M: det element med det største
        // moment er ikke nødvendigvis det dimensionerende, hvis dets moment
        // kommer fra en kortere lastvarighed.
        const ratio = (te, sc) => te.M_Ed_kNm / (KMOD_TIMBER[sc]?.[te.duration] ?? 0.9)
        let bestTimberSC2 = { M_Ed_kNm: 0, V_Ed_kN: 0, duration: 'short', combo: '' }
        subElems.forEach(e => {
          const te = timberEnvelope[e.id]?.[2]  // SC2
          if (te && ratio(te, 2) > ratio(bestTimberSC2, 2)) bestTimberSC2 = te
        })
        const memberTimber = subElems.reduce((acc, e) => {
          ;[1, 2, 3].forEach(sc => {
            const te = timberEnvelope[e.id]?.[sc]
            if (!te) return
            const prev = acc[sc]
            if (!prev || ratio(te, sc) > ratio(prev, sc)) acc[sc] = te
          })
          return acc
        }, {})

        // M_duration: from M/k_mod governing (SC2), fallback to plain M envelope
        const bestMDuration = bestTimberSC2.duration ?? envelope[subElems[0]?.id]?.M_duration ?? 'short'

        return {
          id:             1000 + mid,
          member_id:      mid,
          label:          `Member ${mid}  (Elem ${subElems.map(e => e.id).join('+')}  ${firstE.ni}→${lastE.nj}  L=${totalL.toFixed(2)}m)`,
          // The section reference and the real length. Without them the check
          // generated from this member fell back to a steel IPE300 over a 1 m
          // span — printed, in a document about a C24 roof, as if it meant
          // something. The sub-elements of a member share one section.
          material:       firstE.material,
          section:        firstE.section,
          grade:          firstE.grade,
          L_m:            totalL,
          M_max_kNm:      Math.max(...subElems.map(worstM)),
          V_max_kN:       Math.max(...subElems.map(worstV)),
          N_max_kN:       Math.max(...subElems.map(worstN)),
          M_duration:     bestMDuration,
          timber:         memberTimber,   // {1: {M_Ed_kNm, V_Ed_kN, duration, combo}, 2: ..., 3: ...}
          M_i_kNm: firstE.M_i_kNm, V_i_kN: firstE.V_i_kN, N_i_kN: firstE.N_i_kN,
          M_j_kNm: lastE.M_j_kNm,  V_j_kN: lastE.V_j_kN,  N_j_kN: lastE.N_j_kN,
        }
      }).filter(Boolean)

      const exports_ = {
        elements: [
          ...memberEntries,
          ...eleTable.map(e => ({
            id:         e.id,
            label:      `Elem ${e.id}  (${e.ni}→${e.nj}, L=${e.L_m}m)`,
            material:   e.material,
            section:    e.section,
            grade:      e.grade,
            // Stivheden følger med, så en eftervisning kan se, om elementet
            // overhovedet er af det materiale, den regner det som. Et element
            // med E = 210 GPa og en C24-eftervisning giver et rigtigt moment
            // og en nedbøjning, der er ~19× for lille.
            E_GPa:      e.E_GPa,
            L_m:        e.L_m,
            M_max_kNm:  worstM(e),
            V_max_kN:   worstV(e),
            N_max_kN:   worstN(e),
            M_duration: envelope[e.id]?.M_duration ?? 'short',
            timber:     timberEnvelope[e.id] ?? {},
            M_i_kNm: e.M_i_kNm, V_i_kN: e.V_i_kN, N_i_kN: e.N_i_kN,
            M_j_kNm: e.M_j_kNm, V_j_kN: e.V_j_kN, N_j_kN: e.N_j_kN,
          })),
        ],
      }

      // One run answers the whole question: the frame, and then whether each
      // member holds. Doing it here rather than in N separate blocks is the
      // difference between an analysis you must then interpret and an answer.
      const memberActions = Object.fromEntries(
        exports_.elements.filter(e => e.id >= 1000)
          .map(e => [e.member_id, e]))
      // What the column checks need: every ULS combination's state (with its
      // load duration), the buckling lengths and whether the frame sways.
      const sm = res._summary ?? {}
      const allStates = (sm.combo_figs ?? []).length
        ? sm.combo_figs.map(c => ({ name: c.name, state: c.state, duration: c.duration, situation: c.situation }))
        : (sm.diagram_state ? [{ name: 'Beregning', state: sm.diagram_state, duration: d.load_duration ?? 'medium' }] : [])
      const ulsStates = allStates.filter(st => !st.situation || String(st.situation).startsWith('uls'))
      const nodeById = Object.fromEntries((d.nodes ?? []).map(n => [n.id, n]))
      const lengthOf = el => {
        const a = nodeById[el.ni], b = nodeById[el.nj]
        return a && b ? Math.hypot(b.x - a.x, b.y - a.y) : 0
      }
      const klasse = String(sm.alpha_cr?.klasse ?? '')
      const ctxBase = {
        states: ulsStates, lengthOf,
        bucklingLengths: sm.buckling_lengths ?? {},
        sway: /svajfølsom/.test(klasse) && !/ikke/.test(klasse),
      }
      const checks = {}
      await Promise.all(members.map(async m => {
        try {
          checks[m.id] = await checkMember(m, memberActions[m.id] ?? {}, {
            service_class: d.service_class ?? 1,
            load_duration: d.load_duration ?? 'medium',
          }, { ...ctxBase, bracing: (d.member_bracing ?? {})[m.id], knaek: (d.member_knaek ?? {})[m.id] })
        } catch (err) {
          checks[m.id] = { error: err.message }
        }
      }))

      opdaterSeneste({
        _figs_b64:        res._figs_b64,
        _summary:         res._summary,
        _result:          res._result,
        _exports:         exports_,
        _member_checks:   checks,
        _alpha_cr:        res._summary?.alpha_cr ?? null,
        _buckling_lengths:res._summary?.buckling_lengths   ?? {},
        _run_hash:        koertHash,
      })
    } catch (err) {
      setError(err.message)
      // Drop the previous run's results. Leaving them on screen next to an
      // error message is how a rejected model ends up quoted in a report.
      opdaterSeneste({
        _figs_b64: null, _summary: null, _result: null,
        _exports: null, _member_checks: null,
        _alpha_cr: null, _buckling_lengths: {},
      })
    } finally {
      setRunning(false)
    }
  }

  // Det selvstændige program (femapp.jsx) viser kun modelvinduet, fyldt ud
  // over hele skærmen, med programmets egne knapper (Ny, Åbn, Gem, PDF) i
  // stedet for "Tilbage til dokumentet".
  if (standalone) {
    return (
      <FemWorkspace
        title={d.title ?? 'Rammeberegning'}
        data={d}
        onModelChange={(model) => update(model)}
        onRun={handleRun}
        running={running}
        error={error}
        stale={isStaleResult(block)}
        hasResult={!!(d._result || d._summary)}
        memberChecks={memberChecks}
        reactions={d._summary?.reactions}
        summary={d._summary}
        kombinationer={{ tabel: kombiTabel, fejl: kombiFejl, fravalg, toggle: toggleKombi }}
        actions={standalone.actions}
        indlejret={!!standalone.indlejret}
      />
    )
  }

  return (
    <div style={s.wrapper}>

      <input type="text" value={d.title ?? '2D Frame FEM'}
        onChange={e => update({ title: e.target.value })}
        placeholder="Analysetitel" style={s.titleInput} />

      {/* The model workspace: draw, load and read the results on the model
          itself, as in RFEM or FEM-Design. It edits this block's data. */}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <button className="ui-btn ui-btn--primary" onClick={() => setWsOpen(true)}>
          ⤢ Åbn modelvindue
        </button>
        <span style={{ fontSize: 12, color: 'var(--muted)' }}>
          Tegn modellen, læg laster på og se resultaterne på modellen.
        </span>
      </div>
      {wsOpen && createPortal(
        <FemWorkspace
          title={d.title ?? 'Rammeberegning'}
          data={d}
          onModelChange={(model) => update(model)}
          onClose={() => setWsOpen(false)}
          onRun={handleRun}
          running={running}
          error={error}
          stale={isStaleResult(block)}
          hasResult={!!(d._result || d._summary)}
          memberChecks={memberChecks}
          reactions={d._summary?.reactions}
          summary={d._summary}
          kombinationer={{ tabel: kombiTabel, fejl: kombiFejl, fravalg, toggle: toggleKombi }}
        />,
        document.body)}

      {/* Live geometry sketch — instant feedback while editing */}
      <ModelSketch nodes={nodes} elements={elements}
        supports={supports} equalDofs={equalDofs} loads={loads} />


      {/* Members — the structure as it is thought about */}
      {members.length > 0 && (
        <>
          <div style={s.rowHeader}>
            <SectionLabel text="Led" />
            <span style={s.rowHeaderHint}>tværsnittet gælder hele leddet</span>
            <span style={{ flex: 1 }} />
            <label style={s.inlineLabel}>Anvendelsesklasse</label>
            <select style={{ ...s.smallInput, width: 46 }} value={d.service_class ?? 1}
              onChange={e => update({ service_class: Number(e.target.value), _member_checks: null })}>
              {[1, 2, 3].map(x => <option key={x} value={x}>{x}</option>)}
            </select>
            <label style={s.inlineLabel}>Lastvarighed</label>
            <select style={{ ...s.smallInput, width: 92 }} value={d.load_duration ?? 'medium'}
              onChange={e => update({ load_duration: e.target.value, _member_checks: null })}>
              <option value="permanent">Permanent</option>
              <option value="long">Lang</option>
              <option value="medium">Middel</option>
              <option value="short">Kort</option>
              <option value="instant">Øjeblikkelig</option>
            </select>
          </div>
          {members.map(m => (
            <MemberRow key={m.id} member={m}
              check={(memberChecks ?? {})[m.id]}
              onSection={patch => setMemberSection(m.id, patch)}
              onRemove={() => removeMember(m.id)} />
          ))}
          <Verdict members={members} checks={memberChecks} />
        </>
      )}

      {/* Nodes and elements — the calculation model behind the members */}
      <div style={s.rowHeader}>
        <button style={s.discloseBtn} onClick={() => setRawOpen(o => !o)}>
          {rawOpen ? '▾' : '▸'}&nbsp; Beregningsmodel
        </button>
        <span style={s.rowHeaderHint}>
          {nodes.length} knuder · {elements.length} elementer
          {equalDofs.length > 0 && ` · ${equalDofs.length} charnierbinding${equalDofs.length > 1 ? 'er' : ''}`}
          {loose.length > 0 && ` · ${loose.length} uden for et led`}
        </span>
      </div>

      {rawOpen && (
        <>
          <div style={s.rowHeader}>
            <SectionLabel text="Knuder" />
            <button style={s.addBtn} onClick={addNode}>+ Knude</button>
          </div>
          {nodes.map((n, i) => (
            <NodeRow key={i} node={n} onChange={v => updateNode(i, v)} onRemove={() => removeNode(i)} />
          ))}

          <div style={s.rowHeader}>
            <SectionLabel text="Elementer" />
            <button style={s.addBtn} onClick={addElem}>+ Element</button>
          </div>
          {elements.map((el, i) => (
            <ElemRow key={i} elem={el} onChange={v => updateElem(i, v)}
                     onRemove={() => removeElem(i)}
                     nodeIds={nodes.map(n => n.id)} />
          ))}

          {/* equalDOF is how a hinge is written for the solver, not something
              anyone thinks in. Generated systems bring their own; this is here
              for a model built by hand. */}
          <div style={s.rowHeader}>
            <SectionLabel text="Charnierbindinger (equalDOF)" />
            <button style={s.addBtn} onClick={addEqDof}>+ Charnier</button>
          </div>
          {equalDofs.map((eq, i) => (
            <EqualDOFRow key={i} eq={eq}
              onChange={v => updateEqDof(i, v)}
              onRemove={() => removeEqDof(i)} />
          ))}
        </>
      )}

      {/* Supports */}
      <div style={s.rowHeader}>
        <SectionLabel text="Understøtninger" />
        <button style={s.addBtn} onClick={addSup}>+ Understøtning</button>
      </div>
      {supports.map((sup, i) => (
        <SupportRow key={i} sup={sup} onChange={v => updateSup(i, v)} onRemove={() => removeSup(i)} />
      ))}

      {/* Laster.
          Tilstandsknapperne "Simpel / Lastkombinationer" stod her og valgte
          mellem to veje ind. Den ene -- Frame Load Cases -- er ude af
          paletten, fordi den spurgte om elementnumre i en blok, der ikke
          viste modellen, og lagde vind fra begge sider i den samme
          kombination. En knap, der vaelger en vej, man ikke laengere kan
          bygge, er ikke et valg, det er en faelde.

          Dokumenter, der allerede staar i den tilstand, koerer uaendret --
          gengivelsen nedenfor er der stadig -- men der staar hvad de er. */}
      {loadMode === 'load_cases' && (
        <div style={{ background: '#fff7ed', border: '1px solid #fed7aa',
                      color: '#c2410c', fontSize: 11.5, padding: '8px 12px',
                      borderRadius: 2, margin: '4px 0 8px' }}>
          Denne blok henter sine kombinationer fra en <strong>Frame
          Load Cases</strong>-blok. Den vej er udgaaet: elementnumrene blev
          tastet i blinde, og vind fra begge sider kunne havne i den samme
          kombination. Opret lasttilfaelde her i blokken i stedet.
          <button style={{ ...s.addBtn, marginLeft: 10 }}
            onClick={() => update({ load_mode: 'simple' })}>
            Skift til lasttilfaelde
          </button>
        </div>
      )}

      {/* Lasttilfældene. Står OVER lasterne, fordi det er rækkefølgen:
          opret tilfældene, læg lasterne i dem, se kombinationerne, kør.
          Det er arbejdsgangen fra RFEM og FEM-Design. */}
      {loadMode === 'simple' && (<>
        <div style={s.rowHeader}>
          <SectionLabel text="Lasttilfælde" />
          <button style={{ ...s.addBtn, marginLeft: 'auto' }}
            onClick={tilfoejTilfaelde}>+ Lasttilfælde</button>
        </div>
        {tilfaelde.length === 0 && (
          <div style={{ fontSize: 11, color: '#6E6E73', margin: '0 0 8px' }}>
            Uden lasttilfælde køres der én beregning med lasterne, som de står.
            Opret dem for at få EN 1990-kombinationer.
          </div>
        )}
        {tilfaelde.map((t, i) => (
          <LasttilfaeldeRow key={t.nr} t={t}
            onChange={v => opdaterTilfaelde(i, v)}
            onRemove={() => fjernTilfaelde(i)} />
        ))}
        <div style={{ ...s.rowHeader, marginTop: 14 }}>
          <SectionLabel text="Laster" />
          <button style={{ ...s.addBtn, marginLeft: 'auto' }}
            onClick={() => addLoad('nodal')}>+ Punktlast</button>
          <button style={s.addBtn} onClick={() => addLoad('udl')}>+ Linjelast</button>
          {vindBlokke.length > 0 && (
            <button style={s.addBtn} onClick={() => addLoad('vind_udl')}>
              + Vindlast
            </button>
          )}
        </div>
        {loads.some(ld => ld.kilde === 'rammelaster') && (
          <div style={{ fontSize: 12, color: '#555', padding: '6px 0' }}>
            🔒 {loads.filter(ld => ld.kilde === 'rammelaster').length} laster kommer fra <b>Laster på rammen</b> og rettes dér.
          </div>
        )}
        {loads.map((ld, i) => ld.kilde === 'rammelaster' ? null : (
          <LoadRow key={i} load={ld} comboBlocks={comboBlocks} tilfaelde={tilfaelde}
            vindBlokke={vindBlokke}
            onChange={v => updateLoad(i, v)} onRemove={() => removeLoad(i)} />
        ))}
      </>)}

      {/* Partialkoefficienterne hoerer til kombinationerne, ikke til
          lasterne -- derfor staar de her, lige over tabellen de styrer, og
          ikke oppe ved lastraekkerne hvor de ingenting afgoer. */}
      {/* Konsekvensklassen afgør K_FI (0,9 / 1,0 / 1,1) og dermed hver
          eneste partialkoefficient. Den vises kun, når der faktisk
          kombineres — men så SKAL den vises: en klasse, blokken antog i
          stilhed, er præcis den slags, der ikke må stå usagt i en
          eftervisning. */}
      {loadMode === 'simple' && kombinerer && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8,
                      margin: '2px 0 8px' }}>
          <span style={s.miniLabel}>Konsekvensklasse</span>
          <select style={{ ...s.smallInput, width: 76 }}
            value={d.consequence_class ?? 'CC2'}
            onChange={e => update({ consequence_class: e.target.value })}>
            <option value="CC1">CC1</option>
            <option value="CC2">CC2</option>
            <option value="CC3">CC3</option>
          </select>
          <span style={{ fontSize: 11, color: '#6E6E73' }}>
            K<sub>FI</sub> = {{ CC1: '0,9', CC2: '1,0', CC3: '1,1' }[d.consequence_class ?? 'CC2']}
            {'  ·  '}{antalVirkninger}{' '}
            {tilfaelde.length > 0 ? 'lasttilfælde' : 'virkninger påsat'}
            {' — kombinationerne dannes af dem'}
          </span>
          {udenTilfaelde > 0 && (
            <span style={{ fontSize: 11, color: '#e67e22', fontWeight: 600 }}>
              ⚠ {udenTilfaelde} last{udenTilfaelde === 1 ? '' : 'er'} uden
              lasttilfælde — {udenTilfaelde === 1 ? 'den indgår' : 'de indgår'}{' '}
              ikke i nogen kombination
            </span>
          )}

          {/* Løfter vinden i taget, er det den LILLE egenlast, der er farlig,
              og så er 0,90·G en anden — og værre — eftervisning end 1,00·G.
              Slået til som udgangspunkt: en manglende kombination er den
              forkerte vej at tage fejl. Fravalget står i dokumentet. */}
          <label style={{ fontSize: 11, color: '#6E6E73', display: 'flex',
                          alignItems: 'center', gap: 4, marginLeft: 'auto',
                          cursor: 'pointer' }}
            title="Regner hver 6.10b én gang til med γ_G,inf = 0,90. Det er de kombinationer, der afgør et løft — vindsug på et let tag. Koster én ekstra lineær kørsel pr. kombination.">
            <input type="checkbox"
              checked={d.gunstig_egenlast !== false}
              onChange={e => update({ gunstig_egenlast: e.target.checked })} />
            Også egenlasten som gunstig (γ<sub>G,inf</sub> = 0,90)
          </label>
        </div>
      )}

      {/* Kombinationstabellen — hvad der faktisk bliver regnet.
          Den står her, under lasterne og over knappen, fordi det er
          rækkefølgen: sæt virkning på lasterne, se hvad det giver, kør.
          Uden den er kombineringen en black box: man påsætter fire laster og
          får et svar, uden nogensinde at have set de fem kombinationer. */}
      {loadMode === 'simple' && kombinerer && (kombiTabel.length > 0 || kombiFejl) && (
        <div style={{ margin: '10px 0 4px', border: '1px solid #E5E5EA',
                      borderRadius: 8, overflow: 'hidden' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8,
                        padding: '6px 10px', background: '#F7F7F9',
                        borderBottom: '1px solid #E5E5EA' }}>
            <span style={{ fontSize: 12, fontWeight: 700 }}>
              Lastkombinationer
            </span>
            <span style={{ fontSize: 11, color: '#6E6E73' }}>
              DS/EN 1990 DK NA:2024
              {kombiTabel.length > 0 && ` · ${tilvalgte.length} af ${kombiTabel.length} køres`}
            </span>
          </div>

          {kombiFejl
            ? <div style={{ padding: '8px 10px', fontSize: 11, color: '#e67e22' }}>
                Kunne ikke hente tabellen: {kombiFejl}. Kørslen danner selv sine
                kombinationer — kun forhåndsvisningen mangler.
              </div>
            : <>
              <div style={{ overflowX: 'auto' }}>
                <table style={{ borderCollapse: 'collapse', fontSize: 11,
                                width: '100%' }}>
                  <thead>
                    <tr style={{ background: '#FCFCFD' }}>
                      <th style={s.kombiTh}></th>
                      <th style={{ ...s.kombiTh, textAlign: 'left' }}>Kombination</th>
                      {kombiHandlinger.map(h => (
                        <th key={h} style={s.kombiTh}>γ·{h}</th>
                      ))}
                      <th style={s.kombiTh} title="Korteste varighed blandt de variable laster i kombinationen — den styrer k_mod">
                        k<sub>mod</sub>-varighed
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {kombiTabel.map(k => {
                      const fra = fravalg.includes(k.name)
                      return (
                        <tr key={k.name} style={{
                          borderTop: '1px solid #F0F0F2',
                          opacity: fra ? 0.45 : 1,
                          textDecoration: fra ? 'line-through' : 'none' }}>
                          <td style={{ ...s.kombiTd, textAlign: 'center' }}>
                            <input type="checkbox" checked={!fra}
                              onChange={() => toggleKombi(k.name)}
                              title={fra ? 'Slået fra — indgår ikke i eftervisningen'
                                         : 'Slå fra, hvis kombinationen ikke kan optræde'} />
                          </td>
                          <td style={{ ...s.kombiTd, textAlign: 'left',
                                       whiteSpace: 'nowrap' }}>{k.name}</td>
                          {kombiHandlinger.map(h => {
                            const f = (k.factor_table ?? {})[h]
                            const med = f != null && Math.abs(f) > 1e-10
                            return (
                              <td key={h} style={{ ...s.kombiTd,
                                                   color: med ? '#1D1D1F' : '#C7C7CC' }}>
                                {med ? f.toFixed(2).replace('.', ',') : '—'}
                              </td>
                            )
                          })}
                          <td style={{ ...s.kombiTd, color: '#6E6E73' }}>
                            {k.governing_duration}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              <div style={{ padding: '6px 10px', fontSize: 10.5,
                            color: '#6E6E73', background: '#FCFCFD',
                            borderTop: '1px solid #F0F0F2' }}>
                En tom celle betyder, at virkningen ikke indgår i den
                kombination — ikke at den indgår med nul. Virkninger med samme
                betegnelse men forskellig variant udelukker hinanden og
                optræder aldrig sammen.
                {fravalg.length > 0 && (
                  <> <strong>Fravalgte kombinationer står ved navn i
                  dokumentet</strong> — et fravalg er en vurdering af
                  konstruktionen, ikke et resultat af beregningen.</>
                )}
              </div>
              {tilvalgte.length === 0 && (
                <div style={{ padding: '6px 10px', fontSize: 11,
                              color: '#e74c3c', background: '#FFF5F5' }}>
                  Alle kombinationer er slået fra — der er ingenting at
                  eftervise. Slå mindst én til.
                </div>
              )}
            </>}
        </div>
      )}

      {/* Actions */}
      <div style={s.actionRow}>
        <button style={{ ...s.btn, ...s.btnRun,
                         opacity: (tomModel || alleFravalgt
                                   || (loadMode === 'load_cases' && !loadCasesReady)) ? 0.5 : 1 }}
          onClick={handleRun}
          disabled={running || previewing || tomModel || alleFravalgt
                    || (loadMode === 'load_cases' && !loadCasesReady)}
          title={tomModel
                   ? 'Der er ingen model at regne på — tilføj mindst to knuder og et element'
                   : alleFravalgt
                     ? 'Alle lastkombinationer er slået fra — slå mindst én til'
                   : loadMode === 'load_cases' && !loadCasesReady
                     ? 'Kør lastkombinations-blokken først' : 'Ctrl+Enter'}>
          {running ? '⏳  Beregner…' : '▶  Kør FEM'}
        </button>
        {/* The sketch above is the working view; this renders the same model
            at report quality. Naming it for the report keeps anyone from
            pressing it just to see what they have built. */}
        <button style={s.btn} onClick={handlePreview} disabled={running || previewing}
          title="Tegner modellen i rapportkvalitet. Til redigering er skitsen ovenfor nok — den viser også laster og charnierer.">
          {previewing ? '⏳ …' : '🖨  Figur til rapport'}
        </button>
        {d._summary && (
          <button style={s.btn}
            onClick={() => update({ _figs_b64: null, _summary: null, _result: null, _model_b64: null })}>
            ✕  Ryd
          </button>
        )}
      </div>

      {error && <div style={s.error}>{error}</div>}

      {/* Static model preview */}
      {d._model_b64 && !d._summary && (
        <div style={s.resultPanel}>
          <div style={{ ...s.summaryBar, cursor: 'default' }}>
            <span style={s.summaryBadge}>Statisk model</span>
          </div>
          <div style={{ padding: '12px 14px' }}>
            <img src={`data:image/png;base64,${d._model_b64}`}
              alt="Statisk model" style={{ width: '100%', display: 'block' }} />
          </div>
        </div>
      )}

      {d._summary && d._figs_b64 && (
        <ResultPanel
          figs={d._figs_b64}
          summary={{ ...d._summary, _exports: d._exports }}
          onAddBlock={onAddBlock}
          onAddBlocks={onAddBlocks}
          blockId={block.id}
          title={d.title}
          nodes={nodes}
          elements={elements}
          supports={supports}
        />
      )}

    </div>
  )
}

// ── Styles ────────────────────────────────────────────────────────────────────

const s = {
  wrapper:      { display: 'flex', flexDirection: 'column', gap: 8 },
  titleInput:   { border: '1px solid #e8e8e8', padding: '6px 10px', fontSize: 13,
                  fontWeight: 600, outline: 'none', fontFamily: 'inherit',
                  width: '100%', boxSizing: 'border-box' },
  rowHeader:    { display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 },
  sectionLabel: { fontSize: 10, fontWeight: 700, color: '#aaa', letterSpacing: '0.1em',
                  textTransform: 'uppercase' },
  listRow:      { display: 'flex', alignItems: 'flex-end', gap: 8,
                  background: '#fafafa', border: '1px solid #f0f0f0',
                  padding: '8px 10px', borderRadius: 2 },
  listRowInner: { display: 'flex', flex: 1, gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' },
  fieldWrap:    { display: 'flex', flexDirection: 'column', gap: 3 },
  miniLabel:    { fontSize: 10, fontWeight: 600, color: '#888', letterSpacing: '0.04em' },
  kombiTh:      { padding: '5px 8px', fontSize: 10, fontWeight: 700,
                  color: '#6E6E73', textAlign: 'right', whiteSpace: 'nowrap' },
  kombiTd:      { padding: '4px 8px', textAlign: 'right', whiteSpace: 'nowrap' },
  smallInput:   { border: '1px solid #e0e0e0', padding: '4px 6px', fontSize: 12,
                  fontFamily: 'inherit', outline: 'none', boxSizing: 'border-box' },
  hint:         { fontSize: 10, color: '#bbb', alignSelf: 'center' },
  udvidRow:     { display: 'flex', gap: 8, alignItems: 'flex-end',
                  flexWrap: 'wrap', marginTop: 6, paddingTop: 6,
                  borderTop: '1px dashed #e5e7eb' },
  udvidBtn:     { fontSize: 10.5, padding: '2px 7px', background: '#fff',
                  color: '#6b7280', border: '1px solid #e5e7eb',
                  borderRadius: 3, cursor: 'pointer', whiteSpace: 'nowrap' },
  removeBtn:    { background: 'none', border: 'none', color: '#ccc', cursor: 'pointer',
                  fontSize: 14, padding: '4px 6px', lineHeight: 1, alignSelf: 'flex-start' },
  addBtn:       { background: '#f5f5f7', border: '1px solid #e8e8e8', padding: '4px 10px',
                  fontSize: 11, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit',
                  letterSpacing: '0.04em', color: '#555' },
  actionRow:    { display: 'flex', gap: 8, marginTop: 4 },
  sketchWrap:   { border: '1px solid #e8e8e8', background: '#fcfcfb', padding: '8px 10px 6px' },
  sketchLabel:  { fontSize: 9, fontWeight: 700, color: '#bbb', letterSpacing: '0.1em',
                  textTransform: 'uppercase', marginBottom: 4 },
  sketchLegend: { fontSize: 10, color: '#94a3b8', marginTop: 4, fontFamily: 'monospace' },
  sketchEmpty:  { border: '1px dashed #e0e0e0', background: '#fcfcfb', padding: '18px 12px',
                  fontSize: 12, color: '#bbb', textAlign: 'center' },
  inlineLabel:  { fontSize: 10, fontWeight: 700, letterSpacing: '0.04em',
                  textTransform: 'uppercase', color: '#b8b8bd' },
  verdict:      { display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap',
                  background: '#fbfbfc', borderLeft: '3px solid #ccc',
                  padding: '8px 12px', margin: '2px 0 4px', fontSize: 12.5 },
  verdictDetail:{ fontSize: 11.5, color: '#94a3b8', fontFamily: 'monospace' },
  etaWrap:      { display: 'flex', alignItems: 'center', gap: 7, whiteSpace: 'nowrap' },
  etaBarTrack:  { display: 'inline-block', width: 62, height: 6, background: '#eeeef0' },
  etaBarFill:   { display: 'block', height: '100%' },
  etaValue:     { fontSize: 12, fontWeight: 700, fontFamily: 'monospace' },
  etaMark:      { fontSize: 12, fontWeight: 700 },
  etaPending:   { fontSize: 11, color: '#c8c8cc' },
  etaSkipped:   { fontSize: 10.5, color: '#94a3b8' },
  etaError:     { fontSize: 10.5, color: '#b45309' },
  memberTag:    { fontSize: 11, fontWeight: 700, color: '#1e3a5f', background: '#eef2f7',
                  border: '1px solid #dbe3ec', padding: '3px 9px', whiteSpace: 'nowrap' },
  memberMeta:   { fontSize: 11, color: '#94a3b8', fontFamily: 'monospace', whiteSpace: 'nowrap' },
  mixedWarn:    { fontSize: 10.5, color: '#b45309' },
  rowHeaderHint:{ fontSize: 10.5, color: '#b8b8bd' },
  discloseBtn:  { background: 'none', border: 'none', padding: 0, cursor: 'pointer',
                  fontFamily: 'inherit', fontSize: 10, fontWeight: 700, color: '#9a9aa0',
                  letterSpacing: '0.1em', textTransform: 'uppercase' },
  btn:          { background: '#f5f5f7', border: '1px solid #e8e8e8', padding: '7px 14px',
                  fontSize: 12, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit',
                  letterSpacing: '0.04em' },
  btnRun:       { background: '#111', color: '#fff', border: '1px solid #111' },
  dirHint:      { fontSize: 10, color: '#8a8a8e', alignSelf: 'flex-end',
                  paddingBottom: 6, whiteSpace: 'nowrap' },
  // whiteSpace: model-validation errors are a bulleted list, one fault per line
  error:        { background: '#fdf3f2', border: '1px solid #f5c6c6',
                  borderLeft: '3px solid #c0392b', padding: '10px 14px',
                  fontSize: 12, color: '#c0392b', lineHeight: 1.6,
                  whiteSpace: 'pre-line' },
  resultPanel:  { border: '1px solid #e8e8e8', marginTop: 2 },
  summaryBar:   { display: 'flex', alignItems: 'center', gap: 8, width: '100%',
                  background: '#f5f5f7', border: 'none', borderBottom: '1px solid #e8e8e8',
                  padding: '7px 12px', cursor: 'pointer', fontFamily: 'inherit', textAlign: 'left' },
  summaryBadge: { fontSize: 11, fontWeight: 700, color: '#27ae60' },
  summaryChevron: { fontSize: 10, color: '#aaa' },
  resultBody:   { padding: '12px 14px' },
  tabBtn:       { background: '#f5f5f7', border: '1px solid #e8e8e8', padding: '4px 12px',
                  fontSize: 11, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit',
                  letterSpacing: '0.04em', color: '#555' },
  tabBtnActive: { background: '#111', color: '#fff', border: '1px solid #111' },
  table:        { width: '100%', borderCollapse: 'collapse', fontSize: 12, fontFamily: 'monospace' },
  th:           { textAlign: 'left', padding: '6px 10px', borderBottom: '1px solid #e8e8e8',
                  fontSize: 10, fontWeight: 700, color: '#888', letterSpacing: '0.06em',
                  textTransform: 'uppercase', background: '#fafafa', fontFamily: 'inherit' },
  td:           { padding: '5px 10px', borderBottom: '1px solid #f0f0f0', fontSize: 12 },
  detailLabel:  { fontSize: 10, fontWeight: 700, color: '#aaa', letterSpacing: '0.1em',
                  textTransform: 'uppercase', marginBottom: 6 },
  scaleRow:     { display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8,
                  padding: '6px 2px' },
  scaleValue:   { fontSize: 11, fontWeight: 700, color: '#555', minWidth: 32,
                  fontFamily: 'monospace' },
  scaleReset:   { background: 'none', border: 'none', fontSize: 11, color: '#777',
                  cursor: 'pointer', textDecoration: 'underline', fontFamily: 'inherit',
                  padding: 0 },
  scaleBusy:    { fontSize: 11, color: '#aaa', fontStyle: 'italic' },
}
