"""
general_frame_fem.py
====================
General 2D elastic frame/truss FEM solver using OpenSeesPy.

Accepts arbitrary nodes, elements, supports and loads — not limited
to any fixed frame topology.

Node DOFs (2D, ndf=3): [ux, uy, rz]

Element types
-------------
'beam'  → elasticBeamColumn (axial + shear + bending)
'truss' → Truss (axial only, no bending)

Moment releases (beam elements only)
-------------------------------------
'none'  → fully rigid both ends
'start' → pin at node i
'end'   → pin at node j
'both'  → pin at both ends

Sign conventions
----------------
- eleLoad wy < 0 → downward (gravity direction)
- Nodal load Fx/Fy/Mz in global axes (x=right, y=up)
- eleForce returns [N_i, V_i, M_i, N_j, V_j, M_j] local coords

Dependencies: numpy, matplotlib. openseespy kun hvis
OMKREDS_FEM_LOESER=opensees -- se solve() laengere nede.
"""

# Catch Exception, not ImportError: openseespy ships a compiled extension, and
# an installed-but-unloadable build (missing MSVC runtime, unsupported Python)
# raises RuntimeError from its own import wrapper. Importing this module must
# degrade to "solver unavailable" in that case, not crash the whole backend.
try:
    import openseespy.opensees as ops
    _OPS_AVAILABLE = True
except Exception:
    ops = None
    _OPS_AVAILABLE = False

# opsvis was imported here to draw the section-force diagrams. They are drawn
# by fem_diagrams now, from the section forces rather than from OpenSees' live
# model state, so this module no longer needs it at all.

import math
import os as _os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import io
import base64


# ---------------------------------------------------------------------------
# Model validation
# ---------------------------------------------------------------------------

class ModelError(ValueError):
    """
    The model cannot be analysed, or the analysis produced a result that is not
    a structural response.

    Carries a message written for the engineer using the block, not a stack
    trace: the endpoint passes it straight through as the 422 detail.
    """
    pass


def _rz_stiffness_ends(el):
    """
    (bool, bool) — does this element restrain rotation at its i-end / j-end?

    Truss elements carry axial force only. A beam with both end moments
    released does the same. Neither contributes anything to the rz degree of
    freedom at its nodes.
    """
    if el.get('type', 'beam') == 'truss':
        return False, False
    rel = el.get('release', 'none')
    return rel not in ('start', 'both'), rel not in ('end', 'both')


def fasthold_frie_rotationer(nodes, elements, supports, equal_dofs=None):
    """
    Understoetningerne med rotationen fastholdt i de knuder, der ingen
    rotationsstivhed har (kun gitterstaenger / dobbelt-udloeste bjaelker).

    Rotationen dér er ubestemt og uden betydning: den indgaar ikke i nogen
    stangs stivhed, og en fastholdelse tager intet moment, fordi der intet
    moment er. Det er sadan FEM-Design og RFEM regner et gitter. Returnerer
    (supports, auto) -- auto er de knuder, der fik fastholdelsen.
    """
    has_rz = {n['id']: False for n in nodes}
    connected = set()
    for el in elements:
        connected.add(el['ni']); connected.add(el['nj'])
        si, sj = _rz_stiffness_ends(el)
        if si and el['ni'] in has_rz: has_rz[el['ni']] = True
        if sj and el['nj'] in has_rz: has_rz[el['nj']] = True
    rz_fixed = {s['node_id'] for s in supports if s.get('rz')}
    for eq in (equal_dofs or []):
        if 3 in {int(d) for d in eq.get('dofs', [1, 2])}:
            r, c = eq['r_node'], eq['c_node']
            if has_rz.get(r) or has_rz.get(c) or r in rz_fixed or c in rz_fixed:
                has_rz[r] = has_rz[c] = True
    auto = {nid for nid, ok in has_rz.items()
            if not ok and nid not in rz_fixed and nid in connected}
    if not auto:
        return supports, set()
    ud = []
    for s in supports:
        ud.append({**s, 'rz': True} if s['node_id'] in auto else s)
    har = {s['node_id'] for s in supports}
    ud += [{'node_id': nid, 'ux': False, 'uy': False, 'rz': True}
           for nid in sorted(auto - har)]
    return ud, auto


def _uden_auto_reaktioner(res, auto):
    """Den automatiske rotationsfastholdelse er ikke en understoetning."""
    for nid in auto:
        r = res['node_reactions'].get(nid)
        if r is not None:
            r[2] = 0.0
    return res


def saml_charnierer(elements, supports=(), loads=(), equal_dofs=()):
    """
    Et charnier, hvor ALLE bjælkeender i knuden er udløst, regnet som RFEM gør.

    Tegner man et kipcharnier ved at udløse begge spær, har knuden en rotation,
    som ingen stang holder fast -- stivhedsmatricen er singulær, og modellen
    afvises. Men konstruktionen er den samme som med én udløsning: moment
    kan ikke gå fra den ene stang til den anden, når der ikke er noget i
    knuden at gå igennem. n stænger i et charnier har n - 1 udløsninger.

    Så én ende (stangen med laveste id) får sin stivhed tilbage, og snit-
    kræfterne bliver de samme: moment nul i alle ender ved knuden.

    Undtaget er knuder med et påsat knudemoment -- det skal have en stang at gå
    i, og hvilken er et valg, brugeren skal træffe -- og knuder, hvis rotation
    er bundet med equalDOF. De bliver ved validate_model's fejlbesked.

    Returnerer (elementer, [knude-id'er der blev samlet]). Listen ændres ikke.
    """
    beam_ends = {}
    for el in elements:
        if el.get('type', 'beam') == 'truss':
            continue
        si, sj = _rz_stiffness_ends(el)
        for nid, stiff, end in ((el['ni'], si, 'start'), (el['nj'], sj, 'end')):
            beam_ends.setdefault(nid, []).append((el['id'], stiff, end))
    rz_fixed = {s['node_id'] for s in supports if s.get('rz')}
    tied = set()
    for eq in (equal_dofs or []):
        if 3 in {int(d) for d in eq.get('dofs', [1, 2])}:
            tied.add(eq['r_node']); tied.add(eq['c_node'])
    moment_nodes = {ld.get('node_id') for ld in (loads or [])
                    if ld.get('type') == 'nodal' and abs(float(ld.get('Mz_kNm') or 0)) > 1e-12}

    keep = {}     # elem id -> the end that gets its stiffness back
    samlet = []
    for nid, ends in beam_ends.items():
        if (len(ends) < 2 or any(stiff for _, stiff, _ in ends)
                or nid in rz_fixed or nid in tied or nid in moment_nodes):
            continue
        eid, _, end = min(ends, key=lambda t: t[0])
        if eid in keep:          # begge ender af samme stang -- tag den næste
            rest = [t for t in ends if t[0] != eid]
            if not rest:
                continue
            eid, _, end = min(rest, key=lambda t: t[0])
        keep.setdefault(eid, set()).add(end)
        samlet.append(nid)
    if not keep:
        return list(elements), []

    def _uden(rel, ends):
        s_rel = rel in ('start', 'both') and 'start' not in ends
        e_rel = rel in ('end', 'both') and 'end' not in ends
        return 'both' if s_rel and e_rel else 'start' if s_rel else 'end' if e_rel else 'none'

    ud = [dict(el, release=_uden(el.get('release', 'none'), keep[el['id']]))
          if el['id'] in keep else el for el in elements]
    return ud, sorted(samlet)


def _rigid_body_rank(supports, dict_nodes, equal_dofs):
    """
    Rank of the support constraints against the three rigid-body modes of a
    plane structure: translation x, translation y, rotation about z.

    A constrained DOF kills one linear combination of (tx, ty, theta), where a
    rigid-body displacement at (x, y) is  ux = tx - theta*y,  uy = ty + theta*x.
    Rank 3 means the structure cannot move as a rigid body; anything less is a
    mechanism and the stiffness matrix is singular.

    equalDOF ties are folded in first: tying a DOF of one node to the same DOF
    of a restrained node restrains it too, at its own coordinates — which can
    contribute rank of its own.
    """
    import numpy as np

    fixed = {}   # node_id → set of dof numbers (1=ux, 2=uy, 3=rz)
    for sup in supports:
        nid = sup['node_id']
        s = fixed.setdefault(nid, set())
        if sup.get('ux'): s.add(1)
        if sup.get('uy'): s.add(2)
        if sup.get('rz'): s.add(3)

    # Propagate through equalDOF ties until nothing new appears. The tie is an
    # equality, so restraint travels in both directions.
    for _ in range(len(equal_dofs or []) + 1):
        changed = False
        for eq in (equal_dofs or []):
            r, c = eq['r_node'], eq['c_node']
            tied = {int(d) for d in eq.get('dofs', [1, 2])}
            for a, b in ((r, c), (c, r)):
                gained = (fixed.get(a, set()) & tied) - fixed.get(b, set())
                if gained:
                    fixed.setdefault(b, set()).update(gained)
                    changed = True
        if not changed:
            break

    rows = []
    for nid, dofs in fixed.items():
        n = dict_nodes.get(nid)
        if n is None:
            continue
        if 1 in dofs: rows.append([1.0, 0.0, -float(n['y'])])
        if 2 in dofs: rows.append([0.0, 1.0,  float(n['x'])])
        if 3 in dofs: rows.append([0.0, 0.0,  1.0])

    if not rows:
        return 0
    return int(np.linalg.matrix_rank(np.array(rows), tol=1e-9))


def validate_model(nodes, elements, supports, loads=None, equal_dofs=None):
    """
    Reject models that cannot produce a meaningful result, before they reach
    the solver.

    This exists because OpenSees does not reject them either. A singular
    stiffness matrix — a mechanism, a node with no rotational stiffness, a
    floating node — is solved by the BandGeneral solver without complaint:
    analyze() returns 0 and the displacements come back as whatever the
    factorisation produced, typically many metres. Those numbers then look
    exactly like a result. Catching the cause here is the only place the user
    can be told what is actually wrong with their model.

    Raises ModelError listing every problem found, so the engineer can fix them
    in one pass instead of one per run.
    """
    errors = []

    if not nodes:
        raise ModelError('Modellen har ingen knuder.')
    if not elements:
        raise ModelError('Modellen har ingen elementer.')

    # ── Identity ──────────────────────────────────────────────────────────────
    seen = set()
    for n in nodes:
        if n['id'] in seen:
            errors.append(f'Knude {n["id"]} er defineret mere end én gang.')
        seen.add(n['id'])
    dict_nodes = {n['id']: n for n in nodes}

    seen = set()
    for el in elements:
        if el['id'] in seen:
            errors.append(f'Element {el["id"]} er defineret mere end én gang.')
        seen.add(el['id'])

    # ── Element geometry and section properties ───────────────────────────────
    for el in elements:
        eid = el['id']
        for end, nid in (('start', el['ni']), ('slut', el['nj'])):
            if nid not in dict_nodes:
                errors.append(f'Element {eid} har {end}knude {nid}, som ikke findes.')
        if el['ni'] in dict_nodes and el['nj'] in dict_nodes:
            ni, nj = dict_nodes[el['ni']], dict_nodes[el['nj']]
            if math.hypot(nj['x'] - ni['x'], nj['y'] - ni['y']) < 1e-9:
                errors.append(
                    f'Element {eid} har længden 0 — knude {el["ni"]} og {el["nj"]} '
                    f'ligger samme sted. Brug en equalDOF-binding i stedet for et '
                    f'element, hvis de skal kobles sammen.')
        for key, label in (('E_GPa', 'E'), ('A_cm2', 'A'), ('Iz_cm4', 'I')):
            if key == 'Iz_cm4' and el.get('type', 'beam') == 'truss':
                continue   # a truss carries axial force only — I is not used
            # Absent is fine: solve() supplies the same defaults it always has.
            # Present but zero or negative is not — that is a member with no
            # stiffness, which makes the matrix singular.
            if el.get(key) is None:
                continue
            try:
                v = float(el[key])
            except (TypeError, ValueError):
                errors.append(f'Element {eid} har en ugyldig værdi for {label}.')
                continue
            if v <= 0.0:
                errors.append(f'Element {eid} har {label} = {v:g}. '
                              f'Vælg et profil eller indtast tværsnitsdata.')

    # ── Supports and constraints reference real nodes ─────────────────────────
    for sup in supports:
        if sup['node_id'] not in dict_nodes:
            errors.append(f'Understøtning er sat på knude {sup["node_id"]}, som ikke findes.')
    for eq in (equal_dofs or []):
        for role, nid in (('fastholdt', eq['r_node']), ('bundet', eq['c_node'])):
            if nid not in dict_nodes:
                errors.append(f'equalDOF henviser til {role} knude {nid}, som ikke findes.')
        if eq['r_node'] == eq['c_node']:
            errors.append(f'equalDOF binder knude {eq["r_node"]} til sig selv.')

    # ── Loads reference real targets ──────────────────────────────────────────
    elem_ids = {el['id'] for el in elements}
    for ld in (loads or []):
        if ld.get('type') == 'nodal':
            if ld.get('node_id') not in dict_nodes:
                errors.append(f'Der er en knudelast på knude {ld.get("node_id")}, som ikke findes.')
        elif ld.get('type') == 'udl':
            if ld.get('elem_id') not in elem_ids:
                errors.append(f'Der er en linjelast på element {ld.get("elem_id")}, som ikke findes.')
                continue
            # En dellast med Fra >= Til blev stille til nul, og en Til ud over
            # stangen blev stille klippet af. Begge er en tastefejl, der skal
            # siges.
            x1, x2 = ld.get('x1'), ld.get('x2')
            if x1 is None and x2 is None:
                continue
            el = next(e for e in elements if e['id'] == ld['elem_id'])
            a, b = dict_nodes.get(el['ni']), dict_nodes.get(el['nj'])
            if a is None or b is None:
                continue
            L = math.hypot(float(b['x']) - float(a['x']), float(b['y']) - float(a['y']))
            f = float(x1 or 0.0)
            t = float(x2) if x2 is not None else L
            dk = lambda v: f'{v:.2f}'.replace('.', ',')
            if f < -1e-6 or t > L + 1e-6:
                errors.append(f'Linjelasten på element {el["id"]} går fra x = {dk(f)} til '
                              f'{dk(t)} m, men elementet er {dk(L)} m langt.')
            elif t - f <= 1e-9:
                errors.append(f'Linjelasten på element {el["id"]} går fra x = {dk(f)} til '
                              f'{dk(t)} m. "Fra" skal være mindre end "Til".')

    # ── Floating nodes ────────────────────────────────────────────────────────
    connected = set()
    for el in elements:
        connected.add(el['ni']); connected.add(el['nj'])
    tied = set()
    for eq in (equal_dofs or []):
        tied.add(eq['r_node']); tied.add(eq['c_node'])
    for n in nodes:
        if n['id'] not in connected and n['id'] not in tied:
            errors.append(
                f'Knude {n["id"]} er ikke forbundet til noget element. '
                f'Fjern den, eller forbind den.')

    # ── Rotational stiffness ──────────────────────────────────────────────────
    # The failure mode behind most "60 m deflection" results: a node that only
    # touches truss elements or doubly-released beams has an rz degree of
    # freedom with no stiffness at all, and the model is built with ndf=3.
    has_rz = {n['id']: False for n in nodes}
    for el in elements:
        si, sj = _rz_stiffness_ends(el)
        if si and el['ni'] in has_rz: has_rz[el['ni']] = True
        if sj and el['nj'] in has_rz: has_rz[el['nj']] = True
    rz_fixed = {s['node_id'] for s in supports if s.get('rz')}
    for eq in (equal_dofs or []):
        if 3 in {int(d) for d in eq.get('dofs', [1, 2])}:
            # rz is tied — the pair only needs stiffness or restraint once
            r, c = eq['r_node'], eq['c_node']
            ok = has_rz.get(r) or has_rz.get(c) or r in rz_fixed or c in rz_fixed
            if ok:
                has_rz[r] = has_rz[c] = True
    loose = sorted(nid for nid, ok in has_rz.items()
                   if not ok and nid not in rz_fixed and nid in connected)
    # En knude, hvor kun gitterstaenger eller dobbelt-udloeste bjaelker moedes,
    # har ingen rotationsstivhed. Den var en fejl, og et rent gitter kunne
    # derfor slet ikke regnes. Rotationen er uden betydning dér -- intet i
    # knuden kan optage et moment -- saa loeserne fastholder den selv
    # (fasthold_frie_rotationer). Kun et moment PAA en saadan knude er stadig
    # en fejl: der er ikke noget, der kan tage det.
    if loose:
        momenter = sorted({int(ld['node_id']) for ld in (loads or [])
                           if ld.get('type') == 'nodal'
                           and abs(float(ld.get('Mz_kNm') or 0)) > 1e-12
                           and int(ld['node_id']) in set(loose)})
        if momenter:
            errors.append(
                ('Knude ' if len(momenter) == 1 else 'Knuderne ') +
                ', '.join(str(i) for i in momenter) +
                ' har et påsat moment, men kun gitterstænger eller bjælker med '
                'charnier i knuden, så intet kan optage det. Fjern momentet, '
                'eller lad en stang være stift forbundet til knuden.')

    # ── Rigid-body stability ──────────────────────────────────────────────────
    rank = _rigid_body_rank(supports, dict_nodes, equal_dofs)
    if rank < 3:
        missing = {0: 'ingen understøtninger', 1: 'kun én', 2: 'kun to'}.get(rank, '')
        errors.append(
            f'Understøtningerne fastholder ikke konstruktionen — {missing} af de tre '
            f'stivlegemebevægelser (flytning x, flytning y, rotation) er låst. '
            f'Konstruktionen er en mekanisme og kan ikke regnes.')

    if errors:
        raise ModelError('Modellen kan ikke regnes:\n· ' + '\n· '.join(errors))


def check_results(nodes, node_disps, ele_forces, ref_size):
    """
    Refuse to report a solution that is not a structural response.

    Two things are caught. Non-finite numbers, which mean the factorisation
    failed outright. And displacements far beyond the size of the structure:
    the analysis is linear and small-displacement, so a result of that
    magnitude is not a deflection the theory can describe — it is a
    near-singular stiffness matrix that happened to factor.

    Displacements beyond span/10 are no longer refused: fem_direkte checks the
    condition number before it solves, so a near-singular matrix is caught
    there. A large displacement that gets this far is a structure that is far
    too weak -- the user must see η ≫ 1, not be told the model is unstable.
    It is returned as a warning. Only a displacement of more than a hundred
    times the structure's size is still refused as numerical nonsense.

    Returns a list of warnings (Danish text).
    """
    for nid, d in node_disps.items():
        if not all(math.isfinite(v) for v in d):
            raise ModelError(
                f'Beregningen gav et ugyldigt resultat i knude {nid}. '
                f'Stivhedsmatricen er singulær — modellen er underfastholdt.')
    for eid, f in ele_forces.items():
        if not all(math.isfinite(v) for v in f):
            raise ModelError(
                f'Beregningen gav en ugyldig snitkraft i element {eid}. '
                f'Stivhedsmatricen er singulær — modellen er underfastholdt.')

    size = max(ref_size, 1.0)
    worst_nid, worst = None, 0.0
    for nid, d in node_disps.items():
        u = math.hypot(d[0], d[1])
        if u > worst:
            worst_nid, worst = nid, u
    mm = f'{worst * 1e3:,.0f}'.replace(',', '.')   # Danish thousands separator
    if worst > 100.0 * size:
        raise ModelError(
            f'Beregningen gav en flytning på {mm} mm i knude {worst_nid} '
            f'({worst / max(ref_size, 1e-9):.0f} gange konstruktionens udstrækning). '
            f'Det er ikke en flytning — det er en næsten singulær stivhedsmatrix. '
            f'Kontrollér understøtninger, elementforbindelser og tværsnitsdata.')
    if worst > size / 10.0:
        gange = f'{worst / max(ref_size, 1e-9):.2f}'.replace('.', ',')
        return [
            f'Meget stor flytning: {mm} mm i knude {worst_nid} '
            f'({gange} gange konstruktionens udstrækning). '
            f'Beregningen er lineær og gælder kun for små flytninger — '
            f'tværsnittene er sandsynligvis alt for små, eller der mangler '
            f'afstivning. Kontrollér tværsnit, understøtninger og charnierer.'
        ]
    return []


# ---------------------------------------------------------------------------
# Section forces between the element ends
# ---------------------------------------------------------------------------

def section_forces_2d(pl, x, wy=0.0, wx=0.0):
    """
    Section forces (N, V, M) at distance *x* from end i of a plane frame element.

        N(x) = -N_i - wx*x
        V(x) =  V_i + wy*x
        M(x) = -M_i + V_i*x + wy*x^2/2

    where (N_i, V_i, M_i) are the element's *local* end forces and (wy, wx) are
    the values handed to eleLoad -beamUniform. This is the same distribution
    opsvis integrates to draw the diagrams, so the reported figures and the
    reported numbers describe one structure.
    """
    N_i, V_i, M_i = pl[0], pl[1], pl[2]
    return (-N_i - wx * x,
             V_i + wy * x,
            -M_i + V_i * x + 0.5 * wy * x * x)


def section_force_extremes(pl, L, wy=0.0, wx=0.0):
    """
    The largest N, V and M anywhere along the element, not only at its ends.

    An element under a distributed load reaches its greatest moment between the
    nodes: for a simply supported member the ends carry no moment at all while
    midspan carries wL²/8. Reading design actions off the end forces alone —
    which is all eleForce reports — therefore understates them, silently, on
    every member that carries a distributed load.

    N and V vary linearly, so their extremes are at the ends. M is quadratic in
    x, so the stationary point is included when it falls inside the element.
    Values are returned signed, picking whichever extreme is largest in
    magnitude, together with where along the element it occurs.
    """
    xs = [0.0, L]
    if abs(wy) > 1e-12:
        x_stat = -pl[1] / wy          # V(x) = 0
        if 0.0 < x_stat < L:
            xs.append(x_stat)

    def _stoerre(ny, hidtil):
        """
        Er 'ny' stoerre end den hidtil stoerste -- med et slip, saa et uafgjort
        ikke bliver afgjort af afrunding?

        Der stod et simpelt > her, og det var ustabilt i praecis det mest
        almindelige tilfaelde, der findes: en symmetrisk bjaelke med jaevnt
        fordelt last har V(0) = -V(L). De to ender er lige store, saa hvilken
        der "vinder", blev afgjort af den sidste bit -- og de to har modsat
        fortegn. Den samme konstruktion kunne derfor give -13,404 kN i ét
        dokument og +13,404 kN i det naeste.

        Fundet, da to loesere, der var enige om hver endekraft til ni decimaler,
        rapporterede modsat fortegn paa V_kN: den ene ende laa 7e-15 hoejere hos
        den ene af dem.

        Med et slip vinder den foerste kandidat et uafgjort, og xs begynder ved
        x = 0. Stoerrelsen er den samme uanset; det er fortegnet og
        placeringen, der nu ligger fast.
        """
        return abs(ny) > abs(hidtil) * (1.0 + 1e-9) + 1e-12

    best = {'N_kN': 0.0, 'V_kN': 0.0, 'M_kNm': 0.0,
            'x_N_m': 0.0, 'x_V_m': 0.0, 'x_M_m': 0.0}
    for x in xs:
        N, V, M = section_forces_2d(pl, x, wy, wx)
        if _stoerre(N, best['N_kN']):  best['N_kN'],  best['x_N_m'] = N, x
        if _stoerre(V, best['V_kN']):  best['V_kN'],  best['x_V_m'] = V, x
        if _stoerre(M, best['M_kNm']): best['M_kNm'], best['x_M_m'] = M, x
    return best


# ---------------------------------------------------------------------------
# Buckling lengths — Wood's stiffness-distribution method (EN 1993-1-1 Annex B)
# ---------------------------------------------------------------------------

def compute_buckling_lengths(nodes, elements, supports, ele_forces, ele_extremes=None):
    """
    Estimate effective buckling lengths per beam element using Wood's simplified
    stiffness-distribution formulas (equivalent to EN 1993-1-1 Annex B).

    Returns
    -------
    dict  { elem_id: {L_m, eta_i, eta_j,
                      k_ns, L_cr_ns_m,   # non-sway
                      k_sw, L_cr_sw_m,   # sway
                      N_Ed_kN} }
    Only beam elements are included.
    """
    from collections import defaultdict

    dict_nodes = {n['id']: n for n in nodes}

    # Support condition → rotational fixity
    fixed_rot = {s['node_id'] for s in supports if s.get('rz', False)}
    pin_sup   = {s['node_id'] for s in supports
                 if s.get('ux') and s.get('uy') and not s.get('rz')}

    # EI/L (kN·m) per beam element
    ei_l = {}
    for el in elements:
        if el.get('type', 'beam') != 'beam':
            continue
        ni = dict_nodes[el['ni']]; nj = dict_nodes[el['nj']]
        L  = math.hypot(nj['x'] - ni['x'], nj['y'] - ni['y'])
        E  = float(el.get('E_GPa', 210)) * 1e6     # kN/m²
        Iz = float(el.get('Iz_cm4', 5000)) * 1e-8   # m⁴
        ei_l[el['id']] = (E * Iz / L) if L > 1e-9 else 0.0

    # Sum of EI/L at each node (all connected beam elements)
    node_sum = defaultdict(float)
    for el in elements:
        if el.get('type', 'beam') != 'beam':
            continue
        for nid in (el['ni'], el['nj']):
            node_sum[nid] += ei_l.get(el['id'], 0.0)

    results = {}
    for el in elements:
        if el.get('type', 'beam') != 'beam':
            continue
        eid = el['id']
        ni  = dict_nodes[el['ni']]; nj = dict_nodes[el['nj']]
        L   = math.hypot(nj['x'] - ni['x'], nj['y'] - ni['y'])
        f   = ele_forces.get(eid, [0.0]*6)
        # The axial force in the member, not the average of the two end forces:
        # those are equal and opposite for a member without a longitudinal load,
        # so averaging them reported N_Ed = 0 for every column in the table.
        # N(x) = -N_i - wx*x, so N(0) = -N_i.
        ext = (ele_extremes or {}).get(eid)
        N   = ext['N_kN'] if ext else -f[0]
        K_e = ei_l.get(eid, 0.0)

        def _eta(nid):
            if nid in fixed_rot:
                return 0.0   # fixed support → full rotational restraint
            if nid in pin_sup:
                return 1.0   # pin support → no rotational restraint
            total = node_sum.get(nid, K_e)
            return (K_e / total) if total > 1e-12 else 1.0

        e1, e2 = _eta(el['ni']), _eta(el['nj'])

        # Wood's non-sway formula (k ∈ [0.5, 1.0])
        d_ns = 2 - 0.364*(e1+e2) - 0.247*e1*e2
        k_ns = max(0.5, (1 + 0.145*(e1+e2) - 0.265*e1*e2) / d_ns) if abs(d_ns) > 1e-9 else 1.0

        # Wood's sway formula (k ≥ 1.0)
        d_sw = 1 - 0.8*(e1+e2) + 0.6*e1*e2
        if abs(d_sw) < 1e-6:
            k_sw = 5.0
        else:
            k_sw = max(1.0, math.sqrt(max((1 - 0.2*(e1+e2) - 0.12*e1*e2) / d_sw, 0.0)))

        results[eid] = {
            'L_m':       round(L,       3),
            'eta_i':     round(e1,      3),
            'eta_j':     round(e2,      3),
            'k_ns':      round(k_ns,    3),
            'L_cr_ns_m': round(k_ns*L,  3),
            'k_sw':      round(k_sw,    3),
            'L_cr_sw_m': round(k_sw*L,  3),
            'N_Ed_kN':   round(N,       3),
        }
    return results


# ---------------------------------------------------------------------------
# Sway stability — alpha_cr per EN 1993-1-1 § 5.2.1(4)B
# ---------------------------------------------------------------------------

def _columns(nodes, elements, supports):
    """
    The storey columns: beam members that rise from a supported node.

    Deliberately not "whatever is more vertical than horizontal" — a rafter
    steeper than 45 degrees would be swept up by that rule, corrupting both the
    column count and the eaves level. Anchoring on the supports also fixes what
    the result means: this is the bottom storey, which is what
    § 5.2.1(4)B is applied to per storey and is normally the governing one.
    """
    dn = {n['id']: n for n in nodes}
    sup_ids = {s['node_id'] for s in supports}
    out = []
    for el in elements:
        if el.get('type', 'beam') != 'beam':
            continue
        ni, nj = dn.get(el['ni']), dn.get(el['nj'])
        if not ni or not nj:
            continue
        for bot, top in ((ni, nj), (nj, ni)):
            if bot['id'] in sup_ids and top['y'] - bot['y'] > 1e-6:
                out.append({'elem': el, 'top': top, 'bot': bot})
                break
    return out


def _roof_slope_deg(nodes, elements, supports):
    """Steepest slope among the beam members that are not storey columns."""
    dn = {n['id']: n for n in nodes}
    col_ids = {c['elem']['id'] for c in _columns(nodes, elements, supports)}
    worst = 0.0
    for el in elements:
        if el.get('type', 'beam') != 'beam' or el['id'] in col_ids:
            continue
        ni, nj = dn.get(el['ni']), dn.get(el['nj'])
        if not ni or not nj:
            continue
        dx, dy = nj['x'] - ni['x'], nj['y'] - ni['y']
        if abs(dx) < 1e-9:
            continue                      # truly vertical — not a rafter
        worst = max(worst, abs(math.degrees(math.atan2(dy, dx))))
    return worst


def compute_alpha_cr(nodes, elements, supports, ele_forces, node_reactions,
                     equal_dofs=None):
    """
    Sway stability of the frame, expressed as alpha_cr = F_cr / F_Ed.

    Method — EN 1993-1-1 § 5.2.1(4)B:

        alpha_cr = (H_Ed / V_Ed) x (h / delta_H,Ed)

    H_Ed/delta_H is a sway stiffness, and for a linear analysis delta_H scales
    with H_Ed, so the ratio does not depend on the size of the horizontal load
    used to measure it.  That matters here: most load combinations have no
    lateral load at all.  We therefore probe the frame with the equivalent
    horizontal forces for the sway imperfection (§ 5.3.2(7)), H = phi x V_Ed,
    which are forces the engineer would have to apply anyway — so the numbers
    in the report mean something rather than being an arbitrary unit load.

    Returns None when the frame has no identifiable columns, and marks the
    result as out of scope when the standard's own conditions are not met.
    """
    # Der stod "if not _OPS_AVAILABLE: return None" her.
    #
    # Den spaerre bandt rammens sidestivhed til én bestemt loeser. Med
    # fem_direkte og fem_pynite ved siden af betyder "openseespy mangler" ikke
    # laengere "der er ingen loeser" -- og saa returnerede alpha_cr None paa
    # enhver maskine uden OpenSees, uanset hvad der faktisk regnede. Beregningen
    # ville ogsaa vaere forsvundet stiltiende, hvis produktionen skiftede loeser.
    #
    # Proeveberegningen nedenfor er allerede pakket ind, saa "ingen loeser"
    # haandteres dér, hvor det opstaar.
    cols = _columns(nodes, elements, supports)
    if not cols:
        return None

    dn = {n['id']: n for n in nodes}
    sup_ids = {s['node_id'] for s in supports}
    if not sup_ids:
        return None

    base_y  = sum(dn[i]['y'] for i in sup_ids if i in dn) / len(sup_ids)
    top_ids = sorted({c['top']['id'] for c in cols})
    top_y   = sum(dn[i]['y'] for i in top_ids) / len(top_ids)
    h = top_y - base_y
    if h <= 1e-6:
        return None

    # V_Ed — total vertical load carried, read off the support reactions
    V_Ed = sum(node_reactions.get(i, [0, 0, 0])[1] for i in sup_ids)
    V_Ed = abs(V_Ed)
    if V_Ed < 1e-6:
        return None

    # Sway imperfection, § 5.3.2(3):  phi = phi_0 x alpha_h x alpha_m
    m = len(cols)
    alpha_h = max(2.0 / 3.0, min(1.0, 2.0 / math.sqrt(h)))
    alpha_m = math.sqrt(0.5 * (1.0 + 1.0 / m)) if m else 1.0
    phi = (1.0 / 200.0) * alpha_h * alpha_m

    H_probe = phi * V_Ed
    probe_loads = [
        {'type': 'nodal', 'node_id': nid, 'Fx_kN': H_probe / len(top_ids),
         'Fy_kN': 0.0, 'Mz_kNm': 0.0}
        for nid in top_ids
    ]

    try:
        probe = solve(nodes, elements, supports, probe_loads, equal_dofs)
    except Exception:
        return None

    ux_top  = sum(probe['node_disps'][i][0] for i in top_ids) / len(top_ids)
    ux_base = (sum(probe['node_disps'][i][0] for i in sup_ids if i in dn)
               / len(sup_ids)) if sup_ids else 0.0
    delta_H = abs(ux_top - ux_base)

    # A frame stiff enough to barely sway is not a stability problem; reporting
    # a huge number would only invite false precision.
    if delta_H < 1e-9:
        alpha_cr = float('inf')
    else:
        alpha_cr = (H_probe / V_Ed) * (h / delta_H)

    if   alpha_cr >= 10.0: klasse, konsekvens = 'ikke svajfølsom', (
        'Andenordens effekter kan ignoreres — førsteordens analyse er tilstrækkelig '
        '(EN 1993-1-1 § 5.2.1(3)).')
    elif alpha_cr >= 3.0:  klasse, konsekvens = 'svajfølsom', (
        f'Andenordens effekter skal medtages. Sidesvajmomenterne kan forstærkes med '
        f'faktoren 1/(1-1/alpha_cr) = {1.0/(1.0 - 1.0/alpha_cr):.3f} '
        f'(§ 5.2.2(5)B), eller der kan regnes fuld andenordens analyse.')
    else:                  klasse, konsekvens = 'meget svajfølsom', (
        'alpha_cr < 3 — forstærkningsmetoden må ikke anvendes. Der skal regnes fuld '
        'andenordens analyse med imperfektioner (§ 5.2.2).')

    # § 5.2.1(4)B applies to portal frames with shallow roof slopes and to
    # beam-and-column plane frames. Say so when we are outside that.
    slope = _roof_slope_deg(nodes, elements, supports)
    forbehold = []
    if slope > 26.0:
        forbehold.append(
            f'Taghældningen er {slope:.0f}°. § 5.2.1(4)B gælder for flade '
            f'taghældninger (under 26°) — alpha_cr skal her bestemmes ved en '
            f'egenværdianalyse i stedet.')
    forbehold.append(
        'Formlen forudsætter desuden, at normalkraften i bjælker og spær ikke er '
        'betydende (§ 5.2.1(4)B). Kontrollér dette for det aktuelle system.')
    forbehold.append(
        'alpha_cr er bestemt for den nederste etage, som normalt er den afgørende. '
        'Ved flere etager bør de øvrige etager efterses særskilt.')

    return {
        'alpha_cr':    round(alpha_cr, 2) if alpha_cr != float('inf') else None,
        'klasse':      klasse,
        'konsekvens':  konsekvens,
        'forbehold':   forbehold,
        'metode':      'EN 1993-1-1 § 5.2.1(4)B',
        # The inputs, so the number can be checked by hand
        'h_m':         round(h, 3),
        'V_Ed_kN':     round(V_Ed, 2),
        'H_probe_kN':  round(H_probe, 3),
        'delta_H_mm':  round(delta_H * 1000.0, 3),
        'phi':         round(phi, 5),
        'alpha_h':     round(alpha_h, 3),
        'alpha_m':     round(alpha_m, 3),
        'antal_soejler': m,
        'taghaeldning_deg': round(slope, 1),
    }


# ---------------------------------------------------------------------------
# Hvilken loeser der regner
# ---------------------------------------------------------------------------
# Der er tre implementationer af den samme kontrakt:
#
#   direkte    fem_direkte.py   stivhedsmatricerne her, kun numpy   (standard)
#   opensees   nedenfor         kompileret C++, virker ikke paa Windows
#   pynite     fem_pynite.py    ren Python, 3D bag en oversaettelse
#
# solve() vaelger mellem dem ét sted. Det er vigtigere, end det ser ud:
# solve() kaldes tre steder -- fra endepunktet, fra solve_combinations() én gang
# pr. lastkombination, og fra compute_alpha_cr() med proevelaster. Skiftede man
# kun importen i main.py, ville eftervisningen koere én loeser og rammens
# sidestivhed en anden, i det samme dokument. Her kan det ikke ske.
#
# OMKREDS_FEM_LOESER kan saette den om uden en ny udrulning -- kun en
# genstart af tjenesten. Det er der, fordi det her er et vaerktoej, der bruges
# til rigtigt arbejde: gaar noget galt en formiddag, skal det kunne rulles
# tilbage uden at vente paa nogen.
_VALGT_LOESER = _os.environ.get('OMKREDS_FEM_LOESER', 'direkte').strip().lower()


def solve(nodes, elements, supports, loads, equal_dofs=None):
    """
    Loes den plane ramme med den valgte loeser.

    Samme parametre og samme returvaerdi uanset hvilken. De tre er sammenlignet
    tal for tal i tests/test_fem_solvers_agree.py, der hvor mere end én af dem
    kan importeres.

    Forskydningsdeformationen (elementer med G_GPa og Av_cm2) er kun med i
    'direkte'. De to andre faar elementerne uden, og de regner ren boejning.
    """
    if _VALGT_LOESER != 'direkte':
        for el in elements:
            el.pop('G_GPa', None)
            el.pop('Av_cm2', None)

    if _VALGT_LOESER == 'opensees':
        return solve_opensees(nodes, elements, supports, loads, equal_dofs)

    # Importeres her og ikke i toppen: fem_direkte og fem_pynite henter selv
    # validate_model og section_force_extremes fra dette modul, saa en import
    # oppe i filen ville vaere cirkulaer. Efter foerste kald er det et opslag i
    # sys.modules.
    if _VALGT_LOESER == 'pynite':
        from fem_pynite import solve as _loes
    elif _VALGT_LOESER == 'direkte':
        from fem_direkte import solve as _loes
    else:
        raise ValueError(
            "OMKREDS_FEM_LOESER er sat til %r. Gyldige vaerdier er "
            "'direkte', 'opensees' og 'pynite'." % _VALGT_LOESER)

    return _loes(nodes, elements, supports, loads, equal_dofs)


def _solve_opensees_raw(nodes, elements, supports, loads, equal_dofs=None):
    """
    Build and solve a 2D linear elastic frame/truss model.

    Parameters
    ----------
    nodes : list of dict
        Each: {id: int, x: float, y: float}
    equal_dofs : list of dict, optional
        Each: {r_node: int, c_node: int, dofs: list[int]}
        Ties the listed DOFs of c_node to r_node (1=ux, 2=uy, 3=rz).
        Use to model pin joints between co-located nodes:
          equalDOF(ridge_left, ridge_right, [1, 2])  →  shared translation, free rotation
    elements : list of dict
        Each: {id, ni, nj, type ('beam'|'truss'),
               E_GPa, A_cm2, Iz_cm4,
               release ('none'|'start'|'end'|'both')}
    supports : list of dict
        Each: {node_id: int, ux: bool, uy: bool, rz: bool}
    loads : list of dict
        Each (nodal):  {type:'nodal', node_id, Fx_kN, Fy_kN, Mz_kNm}
        Each (udl):    {type:'udl',   elem_id, wy_kNm, wx_kNm}

    Returns
    -------
    dict with node_disps, node_reactions, ele_forces
    """
    if not _OPS_AVAILABLE:
        raise ImportError("openseespy is required. pip install openseespy")

    # Reject unanalysable models here rather than letting OpenSees "solve" them:
    # it does not report a singular stiffness matrix, it factors it anyway.
    validate_model(nodes, elements, supports, loads, equal_dofs)

    ops.wipe()
    ops.model('basic', '-ndm', 2, '-ndf', 3)

    # Geometric transformation (one per orientation — reuse tags)
    _transf_cache = {}

    def _transf_tag(ni_id, nj_id):
        nx = dict_nodes[ni_id]; ny = dict_nodes[nj_id]
        dx = ny['x'] - nx['x']; dy = ny['y'] - nx['y']
        length = math.hypot(dx, dy)
        if length < 1e-12:
            raise ValueError(f"Element connecting node {ni_id}→{nj_id} has zero length.")
        # Use Linear transform for all; tag = 1 (reuse)
        if 1 not in _transf_cache:
            ops.geomTransf('Linear', 1)
            _transf_cache[1] = True
        return 1

    # Index nodes by id
    dict_nodes = {n['id']: n for n in nodes}

    # Define nodes
    for n in nodes:
        ops.node(n['id'], float(n['x']), float(n['y']))

    # Supports
    for sup in supports:
        ops.fix(sup['node_id'],
                1 if sup.get('ux') else 0,
                1 if sup.get('uy') else 0,
                1 if sup.get('rz') else 0)

    # Equal-DOF constraints (pin joints between co-located nodes)
    for eq in (equal_dofs or []):
        dofs = [int(d) for d in eq.get('dofs', [1, 2])]
        ops.equalDOF(int(eq['r_node']), int(eq['c_node']), *dofs)

    # Elements
    for el in elements:
        eid  = el['id']
        ni   = el['ni']
        nj   = el['nj']
        # Use kN/m unit system: E in kN/m² (kPa), A in m², Iz in m⁴
        # → eleForce returns kN and kN·m, OpsVis labels in kN / kN·m
        E    = float(el.get('E_GPa',  210.0)) * 1e6   # GPa → kN/m²
        A    = float(el.get('A_cm2',  50.0))  * 1e-4  # cm² → m²
        Iz   = float(el.get('Iz_cm4', 5000.0))* 1e-8  # cm⁴ → m⁴
        etype   = el.get('type', 'beam')
        release = el.get('release', 'none')

        ttag = _transf_tag(ni, nj)

        if etype == 'truss':
            from openseespy.opensees import uniaxialMaterial
            mat_tag = 1000 + eid
            ops.uniaxialMaterial('Elastic', mat_tag, E)
            ops.element('Truss', eid, ni, nj, A, mat_tag)
        else:
            rel_code = {'none': 0, 'start': 1, 'end': 2, 'both': 3}.get(release, 0)
            if rel_code == 0:
                ops.element('elasticBeamColumn', eid, ni, nj, A, E, Iz, ttag)
            else:
                ops.element('elasticBeamColumn', eid, ni, nj, A, E, Iz, ttag,
                            '-release', rel_code)

    # Loads
    # The uniform load on each element is kept as it was handed to eleLoad, so
    # the section forces between the nodes can be reconstructed afterwards.
    ele_udl = {}
    has_loads = bool(loads)
    if has_loads:
        ops.timeSeries('Constant', 1)
        ops.pattern('Plain', 1, 1)
        for ld in loads:
            if ld['type'] == 'nodal':
                # Loads already in kN / kN·m — pass directly
                ops.load(ld['node_id'],
                         float(ld.get('Fx_kN',  0.0)),
                         float(ld.get('Fy_kN',  0.0)),
                         float(ld.get('Mz_kNm', 0.0)))
            elif ld['type'] == 'udl':
                # OpenSees' eleLoad -beamUniform kan kun laegge en konstant last
                # over HELE stangen. En dellast eller en varierende last kan den
                # ikke faa at vide om, og det er den tavse slags: lasten ville
                # blive lagt ud over hele laengden med startvaerdien, og
                # resultatet ville komme ud groent og forkert. Derfor siger den
                # fra her i stedet. fem_direkte og fem_pynite kan begge dele.
                _slut = ld.get('value_end_kNm')
                _varierer = (_slut is not None
                             and abs(float(_slut) - float(ld.get('value_kNm', 0.0))) > 1e-12)
                if ld.get('x1') is not None or ld.get('x2') is not None or _varierer:
                    raise ModelError(
                        f'Lasten paa element {ld["elem_id"]} daekker kun en del af '
                        f'stangen eller varierer langs den. Den loeser kan '
                        f'OMKREDS_FEM_LOESER=opensees ikke regne — vaelg '
                        f"'direkte' (standard) eller 'pynite'.")
                direction = ld.get('direction')
                if direction is not None:
                    # New-style load: project from global direction to local element axes
                    proj = _project_load(
                        {'load_type': 'udl', 'elem_id': ld['elem_id'],
                         'direction': direction,
                         'value_kNm': float(ld.get('value_kNm', 0.0))},
                        elements, dict_nodes,
                    )
                    if proj is None:
                        continue
                    wy_ops = -float(proj['wy_kNm'])
                    wx_ops =  float(proj['wx_kNm'])
                else:
                    # Legacy: direct local axes (wy positive = downward in UI)
                    wy_ops = -float(ld.get('wy_kNm', 0.0))
                    wx_ops =  float(ld.get('wx_kNm', 0.0))
                ops.eleLoad('-ele', ld['elem_id'], '-type', '-beamUniform', wy_ops, wx_ops)
                # Several loads can share an element — they superpose
                prev_y, prev_x = ele_udl.get(ld['elem_id'], (0.0, 0.0))
                ele_udl[ld['elem_id']] = (prev_y + wy_ops, prev_x + wx_ops)

    # Analysis
    ops.system('BandGeneral')
    ops.numberer('RCM')
    ops.constraints('Transformation')
    ops.integrator('LoadControl', 1)
    ops.algorithm('Linear')
    ops.analysis('Static')
    ok = ops.analyze(1)
    if ok != 0:
        raise RuntimeError("OpenSeesPy analysis failed.")

    ops.reactions()

    # Extract results
    node_disps     = {n['id']: ops.nodeDisp(n['id'])     for n in nodes}
    node_reactions = {n['id']: ops.nodeReaction(n['id']) for n in nodes}

    # Element forces — in LOCAL axes.
    #
    # eleForce returns the resisting forces in *global* axes, so reading them
    # as [N, V, M] only happens to work for members that run along x. On a
    # rafter it reported the global vertical component as the axial force. The
    # local set is what N and V are supposed to mean, and it is what opsvis
    # draws its diagrams from, so both now come from the same place.
    ele_forces   = {}
    ele_extremes = {}
    for el in elements:
        eid = el['id']
        ni, nj = dict_nodes[el['ni']], dict_nodes[el['nj']]
        L = math.hypot(nj['x'] - ni['x'], nj['y'] - ni['y'])

        if el.get('type', 'beam') == 'truss':
            # Axial only. eleResponse gives it directly; eleForce would need
            # resolving out of the global components.
            # OpenSees' axialForce er POSITIV I TRAEK. Der stod -N her, og det
            # vendte gitterstangen om: en stang, der blev trukket, kom ud som
            # -100 kN, og pdf_builder skriver "tryk" om alt under nul. En
            # traekstang stod altsaa i dokumentet som en trykstang, og en
            # trykstang som en traekstang.
            #
            # Bjaelkerne var upaavirkede -- deres N kommer fra
            # section_force_extremes -- saa de to elementtyper rapporterede
            # modsat fortegn af den samme ting. Ingen af de lukkede former
            # kunne se det: der fandtes ingen gitterstang blandt dem.
            # test_fem_solvers_agree fandt det, da direkte og pynite var enige
            # om +100 og OpenSees alene sagde -100.
            axial = ops.eleResponse(eid, 'axialForce')
            N = float(axial[0]) if axial else 0.0
            ele_forces[eid]   = [-N, 0.0, 0.0, N, 0.0, 0.0]
            ele_extremes[eid] = {'N_kN': N, 'V_kN': 0.0, 'M_kNm': 0.0,
                                 'x_N_m': 0.0, 'x_V_m': 0.0, 'x_M_m': 0.0}
            continue

        pl = ops.eleResponse(eid, 'localForces')
        if len(pl) == 6:
            wy, wx = ele_udl.get(eid, (0.0, 0.0))
            ele_extremes[eid] = section_force_extremes(pl, L, wy, wx)
        else:
            # Unexpected build — fall back to what was read before so the
            # analysis still returns something, and record that the span
            # maximum is unknown rather than reporting the end value as one.
            pl = list(ops.eleForce(eid))
            ele_extremes[eid] = None
        ele_forces[eid] = list(pl)

    # A model can pass validate_model() and still be near-singular — a joint
    # braced only by a nearly-parallel pair of members, say. The result is the
    # same "structure moved 60 m" answer, so it is caught on the way out too.
    xs = [n['x'] for n in nodes]; ys = [n['y'] for n in nodes]
    ref_size = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    check_results(nodes, node_disps, ele_forces, ref_size)

    # NOTE — there used to be an ops.eigen() call here whose mode shapes were
    # reported as buckling modes. They were not: the transformation is Linear,
    # so there is no geometric stiffness, and the masses were fictitious unit
    # masses. The result was the vibration modes of an imaginary system, with
    # no relation to alpha_cr. Stability is now assessed by compute_alpha_cr()
    # against EN 1993-1-1 § 5.2.1(4)B instead.

    return {
        'node_disps':     node_disps,
        'node_reactions': node_reactions,
        'ele_forces':     ele_forces,
        'ele_extremes':   ele_extremes,
        # The uniform load per element in the eleLoad sense. Without it the end
        # forces alone cannot say what happens between the nodes, so both the
        # span extremes and the diagrams would have to guess.
        'ele_udl':        ele_udl,
            }


# ---------------------------------------------------------------------------
# Multi-combination solver (Frame Load Cases)
# ---------------------------------------------------------------------------

def _project_load(ld, elements, dict_nodes):
    """
    Convert a frame-load-case load to the internal eleLoad/nodal format
    used by solve(), applying geometry-based projection where needed.

    Sign convention
    ---------------
    The returned wy is in *input* convention — positive means the load acts in
    the direction the engineer chose (downward for gravity, +X for wind, into
    the surface for perpendicular) — because solve() negates it on the way into
    eleLoad, whose local y points 90 degrees anticlockwise from the element
    axis. Returning OpenSees convention here instead would double-negate and
    apply gravity upwards.

    Directions
    ----------
    'vertical'   : global Y downward — projects onto local element axes.
                   For horizontal elements this is simply wy = p.
    'projected'  : snow on horizontal projection.
                   p [kN/m horizontal] → as 'vertical' with p·|cosα|
    'horizontal' : global X (wind) → wy = p·sinα, wx_local = p·cosα
    """
    if ld.get('load_type') == 'nodal':
        return {
            'type':    'nodal',
            'node_id': ld['node_id'],
            'Fx_kN':   float(ld.get('Fx_kN',  0.0)),
            'Fy_kN':   float(ld.get('Fy_kN',  0.0)),
            'Mz_kNm':  float(ld.get('Mz_kNm', 0.0)),
        }

    eid = ld['elem_id']
    el  = next((e for e in elements if e['id'] == eid), None)
    if el is None:
        return None

    ni = dict_nodes[el['ni']]; nj = dict_nodes[el['nj']]
    dx = nj['x'] - ni['x'];   dy = nj['y'] - ni['y']
    L  = math.hypot(dx, dy) or 1e-9
    ca = dx / L   # cos of element angle from horizontal
    sa = dy / L   # sin of element angle from horizontal

    p   = float(ld.get('value_kNm', 0.0))
    direction = ld.get('direction', 'vertical')

    if direction == 'projected':
        # Snow load per unit horizontal length, global downward.
        # Per unit element length: p·|cosα| downward — the length of the
        # horizontal projection, whichever way the element is drawn. It was
        # p·cosα, and on a rafter drawn from right to left (cosα < 0) the snow
        # acted upwards: the right-hand rafter of a pitched roof modelled from
        # the eaves to the ridge got its snow load turned round.
        # Then exactly as 'vertical' with that intensity:
        # local y: dot((0,-1), (-sa, ca))  = -ca  →  wy = +p·|ca|·ca
        # local x: dot((0,-1), ( ca, sa))  = -sa  →  wx = -p·|ca|·sa
        k  = p * abs(ca)
        wy =  k * ca
        wx = -k * sa

    elif direction == 'horizontal':
        # Wind: p kN/m globally rightward (positive X).
        # local y: dot((1,0), (-sa, ca))  = -sa  →  eleLoad wy = -p·sa,
        #          so the input-convention value is +p·sa
        # local x: dot((1,0), ( ca, sa))  =  ca  →  wx =  p·ca (not negated)
        wy = p * sa
        wx = p * ca

    elif direction == 'perpendicular':
        # Load perpendicular to element surface.
        # Positive p = pressing INTO surface from outside (e.g. wind pressure).
        # Negative p = suction (pulling away from surface).
        # solve() does: wy_ops = -wy_kNm, so returning wy = +p gives wy_ops = -p
        # which is negative local y = pressing into surface. ✓
        wy = p
        wx = 0.0

    else:  # 'vertical' or default — global Y downward
        # local y: dot((0,-1), (-sa, ca))  = -ca  →  eleLoad wy = -p·ca,
        #          so the input-convention value solve() will negate is +p·ca
        # local x: dot((0,-1), ( ca, sa))  = -sa  →  wx = -p·sa (not negated)
        wy =  p * ca
        wx = -p * sa

    return {'type': 'udl', 'elem_id': eid, 'wy_kNm': wy, 'wx_kNm': wx}


# Noeglen for brudgraensen. Den staar her og i load_combo, og de skal stave den
# ens; det er billigere end at importere lastmodulet ind i loeseren.
ULS_NOEGLE = 'uls'


def _indhyl(elements, resultater):
    """
    Vaerste M, V og N pr. element paa tvaers af ÉN bunke kombinationer.

    Bunken er én dimensioneringssituation. Blandes de, bliver indhyldningen
    et resultat, der ikke svarer til nogen kombination, nogen har regnet.
    """
    # k_mod per service class and load duration  (EN 1995-1-1 Table 3.1)
    _KMOD = {
        1: {'permanent': 0.60, 'long': 0.70, 'medium': 0.80, 'short': 0.90, 'instant': 1.10},
        2: {'permanent': 0.60, 'long': 0.70, 'medium': 0.80, 'short': 0.90, 'instant': 1.10},
        3: {'permanent': 0.50, 'long': 0.55, 'medium': 0.65, 'short': 0.70, 'instant': 0.90},
    }

    # Envelope — worst-case M, V, N per element across all combinations (for steel/RC)
    # timber_envelope — combination governing max(M/k_mod) per service class (EN 1995-1-1 §2.2.3)
    envelope         = {}
    timber_envelope  = {}   # {sc: {eid: {M_Ed, V_Ed, duration, combo}}}

    for el in elements:
        eid  = el['id']
        best = {'M': 0.0, 'M_combo': '', 'M_duration': 'short',
                'V': 0.0, 'V_combo': '', 'V_duration': 'short',
                'N': 0.0, 'N_combo': '', 'N_duration': 'short'}
        timber_best = {sc: {'ratio': 0.0, 'M_Ed': 0.0, 'V_Ed': 0.0, 'dur': 'short', 'combo': '',
                            'V_ratio': 0.0, 'V_dur': 'short', 'V_combo': ''}
                       for sc in (1, 2, 3)}
        for r in resultater:
            f = r['ele_forces'].get(eid, [0.0] * 6)
            # The envelope is what the member checks are designed against, so
            # it has to be the worst value anywhere along the element, not the
            # worst of its two ends.
            ext = (r.get('ele_extremes') or {}).get(eid)
            if ext:
                M, V, N = abs(ext['M_kNm']), abs(ext['V_kN']), abs(ext['N_kN'])
            else:
                M = max(abs(f[2]), abs(f[5]))
                V = max(abs(f[1]), abs(f[4]))
                N = max(abs(f[0]), abs(f[3]))
            dur = r.get('governing_duration', 'short')
            if M > best['M']: best['M'] = M; best['M_combo'] = r['name']; best['M_duration'] = dur
            if V > best['V']: best['V'] = V; best['V_combo'] = r['name']; best['V_duration'] = dur
            if N > best['N']: best['N'] = N; best['N_combo'] = r['name']; best['N_duration'] = dur
            # Timber governing: max(M / k_mod) per service class
            for sc in (1, 2, 3):
                kmod = _KMOD[sc].get(dur, 0.9)
                ratio = M / kmod if kmod > 0 else 0.0
                if ratio > timber_best[sc]['ratio']:
                    timber_best[sc].update(ratio=ratio, M_Ed=M, dur=dur, combo=r['name'])
                # Forskydningen for sig: stoerste V/k_mod med sin egen
                # varighed. Den hoerer sjaeldent til momentets kombination.
                ratio = V / kmod if kmod > 0 else 0.0
                if ratio > timber_best[sc]['V_ratio']:
                    timber_best[sc].update(V_ratio=ratio, V_Ed=V, V_dur=dur, V_combo=r['name'])
        envelope[eid] = {
            'M_max_kNm':   round(best['M'], 3), 'M_combo': best['M_combo'], 'M_duration': best['M_duration'],
            'V_max_kN':    round(best['V'], 3), 'V_combo': best['V_combo'], 'V_duration': best['V_duration'],
            'N_max_kN':    round(best['N'], 3), 'N_combo': best['N_combo'], 'N_duration': best['N_duration'],
        }
        timber_envelope[eid] = {
            sc: {
                'M_Ed_kNm':  round(timber_best[sc]['M_Ed'], 3),
                'V_Ed_kN':   round(timber_best[sc]['V_Ed'], 3),
                'duration':  timber_best[sc]['dur'],
                'combo':     timber_best[sc]['combo'],
                'V_duration': timber_best[sc]['V_dur'],
                'V_combo':   timber_best[sc]['V_combo'],
            }
            for sc in (1, 2, 3)
        }


    return envelope, timber_envelope


def solve_opensees(nodes, elements, supports, loads, equal_dofs=None):
    """Som _solve_opensees_raw, med rotationen fastholdt i rene gitterknuder."""
    validate_model(nodes, elements, supports, loads, equal_dofs)
    sup, auto = fasthold_frie_rotationer(nodes, elements, supports, equal_dofs)
    return _uden_auto_reaktioner(_solve_opensees_raw(nodes, elements, sup, loads, equal_dofs), auto)


def solve_combinations(nodes, elements, supports, combinations, equal_dofs=None,
                       make_figs=False, ref_size=1.0, diagram_scale=1.0):
    """
    Run the FEM once per load combination and return envelope results.

    Parameters
    ----------
    combinations : list of dicts
        Each: { name: str, loads: [frame-load-case load dicts] }
    make_figs : bool
        If True, store per-combination diagrams in all_results[i]['figs'].
        They are drawn from that combination's own section forces, so the
        timing no longer matters — it used to, when opsvis read the live
        OpenSeesPy model and every figure showed the last combination solved.
    diagram_scale : float
        The engineer's ordinate scaling, passed through to the diagrams.

    Returns
    -------
    envelope        : dict  {elem_id: {M_max_kNm, M_combo, M_duration, ...}}
                      BRUDGRAENSEN, naar kombinationerne baerer en situation.
    timber_envelope : dict  {elem_id: {1: {M_Ed_kNm, V_Ed_kN, duration, combo}, 2: ..., 3: ...}}
    all_results     : list of {name, situation, governing_duration, node_disps,
                      ele_forces, node_reactions[, figs]}
    indhyldninger   : dict  {situation: {envelope, timber_envelope}} -- én kurv
                      pr. dimensioneringssituation. Styrke laeser 'uls',
                      nedboejning en af 'sls_*', brand 'als_brand'.
    """
    dict_nodes = {n['id']: n for n in nodes}
    all_results = []

    for combo in combinations:
        resolved = []
        for ld in combo.get('loads', []):
            # Laster i modellens eget format (type = 'udl' / 'nodal') gaar
            # uaendret til solve(), der selv haandterer retning, x1/x2 og
            # value_end_kNm. Foer blev de ogsaa sendt gennem _project_load,
            # der kun kender én fuld, konstant intensitet: med lasttilfaelde
            # blev en dellast og en trapezlast regnet som konstant over hele
            # stangen med startvaerdien.
            if ld.get('type') in ('udl', 'nodal'):
                if ld['type'] == 'udl' and not any(e['id'] == ld.get('elem_id') for e in elements):
                    continue
                resolved.append(ld)
                continue
            proj = _project_load(ld, elements, dict_nodes)
            if proj is not None:
                resolved.append(proj)

        result = solve(nodes, elements, supports, resolved, equal_dofs)
        entry = {
            'name':               combo['name'],
            'situation':          combo.get('situation'),
            'governing_duration': combo.get('governing_duration', 'short'),
            'node_disps':         result['node_disps'],
            'node_reactions':     result['node_reactions'],
            'ele_forces':         result['ele_forces'],
            'ele_extremes':       result.get('ele_extremes', {}),
            'ele_udl':            result.get('ele_udl', {}),
            'ele_segs':           result.get('ele_segs', {}),
            'advarsler':          result.get('advarsler', []),
        }
        if make_figs:
            entry['figs'] = make_figures(
                combo['name'], nodes, elements, supports, [],
                result['ele_forces'], result['node_disps'], ref_size,
                ele_udl=result.get('ele_udl', {}), scale=diagram_scale,
                ele_segs=result.get('ele_segs', {}),
            )
        all_results.append(entry)

    # Indhyldning PR. DIMENSIONERINGSSITUATION. Foer laa alle kombinationer i
    # samme kurv, og det gaar godt, saa laenge der kun er brudgraense i den.
    # Kommer anvendelse og ulykke med, er det forkert paa den tavse maade: det
    # stoerste moment ville komme fra 6.10b og den stoerste nedboejning fra den
    # karakteristiske, og de ville staa i den samme raekke som ét resultat.
    pr_situation = {}
    for r in all_results:
        pr_situation.setdefault(r.get('situation'), []).append(r)

    indhyldninger = {}
    for sit, raekke in pr_situation.items():
        env, tenv = _indhyl(elements, raekke)
        indhyldninger[sit] = {'envelope': env, 'timber_envelope': tenv}

    # De to foerste returvaerdier er fortsat BRUDGRAENSEN. Alt, der eftervises
    # for styrke, laeser dem, og de maa ikke en dag begynde at baere en
    # anvendelseskombination, fordi nogen tilfoejede en situation.
    if ULS_NOEGLE in indhyldninger:
        hoved = indhyldninger[ULS_NOEGLE]
    elif None in indhyldninger:
        hoved = indhyldninger[None]          # ingen situation sat — som foer
    else:
        env, tenv = _indhyl(elements, all_results)
        hoved = {'envelope': env, 'timber_envelope': tenv}

    return (hoved['envelope'], hoved['timber_envelope'], all_results,
            indhyldninger)


def udl_arrow_direction(ld, ca, sa):
    """
    Which way a uniform load acts, as a unit vector in global axes.

    Pulled out of plot_model because it is the one thing in that figure that
    can be wrong without looking wrong: every downward load used to be drawn
    as arrows rising into the underside of the member. The analysis applied it
    correctly the whole time, so nothing but the picture disagreed — and the
    picture is what an engineer checks the model against.

    (ca, sa) is the element's direction cosine. Returns (0, -1) for a load
    pressing down, and None when there is nothing to draw.
    """
    direction = ld.get('direction')
    is_combo  = ld.get('type') == 'combo_udl'

    if is_combo:
        mag = 1.0          # magnitude unknown until the combination is run
    elif direction in ('vertical', 'projected', 'horizontal', 'perpendicular'):
        # 'perpendicular' stod ikke med: den blev laest som wy (= 0) og aldrig
        # tegnet i rapportens modelfigur.
        mag = float(ld.get('value_kNm', 0) or 0)
    else:
        mag = float(ld.get('wy_kNm', 0) or 0)

    if abs(mag) < 1e-10 and not is_combo:
        return None

    s = math.copysign(1.0, mag) if mag else 1.0
    if direction in ('vertical', 'projected'):
        return (0.0, -s)
    if direction == 'horizontal':
        return (s, 0.0)
    # Legacy local wy: positive means downward on the member, which is the
    # member's own -y — (sa, -ca) once it is written in global axes.
    return (sa * s, -ca * s)


def plot_model(title, nodes, elements, supports, loads, ref_size):
    """
    Draw the static structural model: geometry, supports, releases, loads.
    Pure matplotlib — no OpenSeesPy required.
    Returns a base64 PNG string.
    """
    dict_nodes = {n['id']: n for n in nodes}

    # ── Palette ───────────────────────────────────────────────────────────────
    C_BEAM    = '#1C1C1E'
    C_TRUSS   = '#1C1C1E'
    C_NODE    = '#1C1C1E'
    C_SUPPORT = '#4B5563'
    C_LOAD    = '#DC2626'
    C_RELEASE = '#E74825'
    C_LABEL   = '#6E6E73'
    C_GRID    = '#E5E5EA'

    # Et element, hvis knude ikke findes, springes over i stedet for at rive
    # tegningen ned.
    #
    # plot_model tegner ogsaa den model, man er MIDT i at taste: forhaandsvis-
    # ningen kaldes ved hver aendring, og der er et oejeblik, hvor elementet
    # findes og knuden ikke goer endnu. Foer kastede den KeyError, og brugeren
    # fik en Python-traceback i staedet for sin skitse. I selve beregningen naar
    # den aldrig hertil: validate_model koerer nu foerst og siger med ord, hvad
    # der mangler.
    _ukendte = [el for el in elements
                if el.get('ni') not in dict_nodes or el.get('nj') not in dict_nodes]
    if _ukendte:
        elements = [el for el in elements
                    if el.get('ni') in dict_nodes and el.get('nj') in dict_nodes]

    def elem_geom(el):
        ni = dict_nodes[el['ni']]; nj = dict_nodes[el['nj']]
        xi, yi = ni['x'], ni['y']; xj, yj = nj['x'], nj['y']
        L  = math.hypot(xj - xi, yj - yi) or 1e-9
        ca = (xj - xi) / L; sa = (yj - yi) / L
        return xi, yi, xj, yj, L, ca, sa

    sz = ref_size * 0.055   # support symbol size

    fig, ax = plt.subplots(figsize=(13, 7))
    fig.patch.set_facecolor('white')
    ax.set_facecolor('white')

    # ── Elements ──────────────────────────────────────────────────────────────
    # Elementnumre samles pr. led. Et spær delt i fire elementer fik fire
    # numre langs sig, oven i lastpilene — og opdelingen er noget beregningen
    # finder på, ikke noget konstruktionen har. Nummerintervallet bliver
    # stående, så elementtabellen stadig kan slås op.
    member_labels = {}

    for el in elements:
        xi, yi, xj, yj, L, ca, sa = elem_geom(el)
        ls   = '-'  if el.get('type', 'beam') == 'beam' else '--'
        lw   = 2.8  if el.get('type', 'beam') == 'beam' else 1.8
        col  = C_BEAM if el.get('type', 'beam') == 'beam' else C_TRUSS
        ax.plot([xi, xj], [yi, yj], color=col, lw=lw, ls=ls,
                solid_capstyle='round', zorder=3)

        key = el['member_id'] if el.get('member_id') is not None else ('e', el['id'])
        entry = member_labels.setdefault(key, {'ids': [], 'mids': []})
        entry['ids'].append(el['id'])
        entry['mids'].append(((xi+xj)/2, (yi+yj)/2, -sa, ca))

        # Moment release symbols (open circles at element ends)
        rel = el.get('release', 'none')
        r_circ = sz * 0.22
        if rel in ('start', 'both'):
            cx = xi + ca * r_circ * 1.5
            cy = yi + sa * r_circ * 1.5
            circ = plt.Circle((cx, cy), r_circ, fc='white', ec=C_RELEASE, lw=1.5, zorder=6)
            ax.add_patch(circ)
        if rel in ('end', 'both'):
            cx = xj - ca * r_circ * 1.5
            cy = yj - sa * r_circ * 1.5
            circ = plt.Circle((cx, cy), r_circ, fc='white', ec=C_RELEASE, lw=1.5, zorder=6)
            ax.add_patch(circ)

    for entry in member_labels.values():
        ids = sorted(entry['ids'])
        txt = str(ids[0]) if len(ids) == 1 else \
              (f'{ids[0]}–{ids[-1]}' if ids[-1] - ids[0] == len(ids) - 1
               else ', '.join(str(i) for i in ids))
        # Numrene ligger på den modsatte side af leddet end lasten. Lasten
        # tegnes altid udad; ligger nummeret samme sted, står de i hinanden.
        mid = entry['mids'][len(entry['mids']) // 2]
        mx = sum(m[0] for m in entry['mids']) / len(entry['mids'])
        my = sum(m[1] for m in entry['mids']) / len(entry['mids'])
        ax.text(mx - mid[2]*sz*0.75, my - mid[3]*sz*0.75, txt,
                fontsize=7.5, color=C_LABEL, ha='center', va='center', zorder=5,
                bbox=dict(fc='white', ec='none', pad=0.5))

    # ── Interior member nodes (suppress dots/labels) ──────────────────────────
    # A node is interior if it connects exactly two elements of the same member
    # and is not a support.
    interior_nodes: set = set()
    if any(el.get('member_id') is not None for el in elements):
        from collections import defaultdict
        _node_mids   = defaultdict(set)   # node → {member_ids of connected elements}
        _node_n_elem = defaultdict(int)   # node → number of connected elements
        for el in elements:
            mid = el.get('member_id')
            _node_mids[el['ni']].add(mid)
            _node_mids[el['nj']].add(mid)
            _node_n_elem[el['ni']] += 1
            _node_n_elem[el['nj']] += 1
        _sup_nodes = {s['node_id'] for s in supports}
        for _nid, _mids in _node_mids.items():
            if (len(_mids) == 1 and None not in _mids
                    and _node_n_elem[_nid] == 2
                    and _nid not in _sup_nodes):
                interior_nodes.add(_nid)

    # ── Nodes ─────────────────────────────────────────────────────────────────
    for n in nodes:
        if n['id'] in interior_nodes:
            continue   # mid-member connection — no dot or label
        ax.plot(n['x'], n['y'], 'o', color=C_NODE, ms=5,
                markerfacecolor='white', markeredgewidth=1.8, zorder=7)
        ax.text(n['x'] + sz*0.35, n['y'] + sz*0.35,
                str(n['id']), fontsize=7.5, color=C_LABEL,
                ha='left', va='bottom', zorder=8)

    # ── Supports ──────────────────────────────────────────────────────────────
    for sup in supports:
        n  = dict_nodes[sup['node_id']]
        x, y = n['x'], n['y']
        ux = sup.get('ux', False); uy = sup.get('uy', False); rz = sup.get('rz', False)

        if ux and uy and rz:
            # Fixed — wall rectangle
            rect = plt.Rectangle((x - sz*0.55, y - sz), sz*1.1, sz,
                                  fc='#D1D5DB', ec=C_SUPPORT, lw=1.2, zorder=4)
            ax.add_patch(rect)
            for k in range(5):
                hx = x - sz*0.45 + k * sz*0.22
                ax.plot([hx, hx - sz*0.18], [y - sz, y - sz*1.3],
                        color=C_SUPPORT, lw=0.9, zorder=4)
        elif ux and uy:
            # Pin
            tri = plt.Polygon([[x, y], [x - sz*0.55, y - sz], [x + sz*0.55, y - sz]],
                               fc='white', ec=C_SUPPORT, lw=1.2, zorder=4)
            ax.add_patch(tri)
            ax.plot([x - sz*0.7, x + sz*0.7], [y - sz, y - sz],
                    color=C_SUPPORT, lw=1.5, zorder=4)
            for k in range(5):
                hx = x - sz*0.6 + k * sz*0.3
                ax.plot([hx, hx - sz*0.15], [y - sz, y - sz*1.25],
                        color=C_SUPPORT, lw=0.8, zorder=4)
        elif uy:
            # Roller
            circ = plt.Circle((x, y - sz*0.55), sz*0.28,
                               fc='white', ec=C_SUPPORT, lw=1.2, zorder=4)
            ax.add_patch(circ)
            ax.plot([x - sz*0.7, x + sz*0.7], [y - sz*0.9, y - sz*0.9],
                    color=C_SUPPORT, lw=1.5, zorder=4)
        elif ux:
            # Horizontal roller — rotated triangle
            tri = plt.Polygon([[x, y], [x - sz, y - sz*0.55], [x - sz, y + sz*0.55]],
                               fc='white', ec=C_SUPPORT, lw=1.2, zorder=4)
            ax.add_patch(tri)
            ax.plot([x - sz, x - sz], [y - sz*0.7, y + sz*0.7],
                    color=C_SUPPORT, lw=1.5, zorder=4)

    # ── Applied loads ──────────────────────────────────────────────────────────
    udl_by_elem = {}
    punkter = []
    for ld in loads:
        if ld.get('punkt_kN') is not None:
            punkter.append(ld)
        elif ld.get('type') in ('udl', 'combo_udl'):
            udl_by_elem[ld.get('elem_id')] = ld

    arr = sz * 1.5   # arrow length

    # One arrow points the way the load acts, and its tail is on the side the
    # load comes from. That was inverted for every uniform load: a downward
    # 2 kN/m was drawn as arrows rising into the underside of the beam, with
    # the label below. The analysis was right — only the picture was upside
    # down, which is worse, because the picture is what gets checked.
    label_groups = {}

    for eid, ld in udl_by_elem.items():
        el = next((e for e in elements if e['id'] == eid), None)
        if not el: continue
        xi, yi, xj, yj, L, ca, sa = elem_geom(el)
        is_combo = ld.get('type') == 'combo_udl'
        act = udl_arrow_direction(ld, ca, sa)
        if act is None:
            continue
        ax_, ay_ = act
        key = 'value_kNm' if ld.get('direction') is not None else 'wy_kNm'
        mag = 1.0 if is_combo else abs(float(ld.get(key, 0) or 0))

        n_arr = max(4, int(L / (ref_size * 0.12)) + 1)
        for k in range(n_arr + 1):
            t  = k / n_arr
            px = xi + t*(xj - xi); py = yi + t*(yj - yi)
            ax.annotate('', xy=(px, py),
                        xytext=(px - ax_*arr, py - ay_*arr),
                        arrowprops=dict(arrowstyle='->', color=C_LOAD, lw=1.0,
                                        mutation_scale=8), zorder=6)
        ax.plot([xi - ax_*arr, xj - ax_*arr], [yi - ay_*arr, yj - ay_*arr],
                color=C_LOAD, lw=1.2, zorder=5)

        lbl = 'w_Ed [komb.]' if is_combo else \
              f'{abs(mag):.2f}'.rstrip('0').rstrip('.').replace('.', ',') + ' kN/m'
        key = (el['member_id'] if el.get('member_id') is not None else ('e', eid), lbl, round(ax_, 3), round(ay_, 3))
        label_groups.setdefault(key, []).append(((xi+xj)/2, (yi+yj)/2))

    # One label per member. A span split into four elements carries the same
    # load four times, and printing it four times is how a figure starts
    # looking like a dump rather than a drawing.
    for (_, lbl, ax_, ay_), mids in label_groups.items():
        mx = sum(p[0] for p in mids) / len(mids)
        my = sum(p[1] for p in mids) / len(mids)
        ax.text(mx - ax_*arr*1.8, my - ay_*arr*1.8, lbl,
                fontsize=8, color=C_LOAD, ha='center', va='center',
                bbox=dict(fc='white', ec='none', pad=1), zorder=7)

    for ld in loads:
        if ld.get('type') != 'nodal': continue
        n = dict_nodes.get(ld.get('node_id'))
        if not n: continue
        Fx = float(ld.get('Fx_kN', 0)); Fy = float(ld.get('Fy_kN', 0))
        F  = math.hypot(Fx, Fy)
        if F < 1e-10: continue
        scale = arr / F
        ax.annotate('', xy=(n['x'], n['y']),
                    xytext=(n['x'] - Fx*scale, n['y'] - Fy*scale),
                    arrowprops=dict(arrowstyle='->', color=C_LOAD,
                                    lw=1.8, mutation_scale=13), zorder=8)
        ax.text(n['x'] - Fx*scale*1.3, n['y'] - Fy*scale*1.3,
                f'{F:.1f} kN', fontsize=7.5, color=C_LOAD,
                ha='center', va='center',
                bbox=dict(fc='white', ec='none', pad=1), zorder=9)

    # Punktlaster paa stangene: én pil, hvor de sidder.
    for ld in punkter:
        el = next((e for e in elements if e['id'] == ld.get('elem_id')), None)
        if not el: continue
        xi, yi, xj, yj, L, ca, sa = elem_geom(el)
        P = float(ld['punkt_kN'])
        act = udl_arrow_direction({**ld, 'value_kNm': P}, ca, sa)
        if act is None or L <= 0: continue
        t = min(max(float(ld.get('punkt_x') or 0.0) / L, 0.0), 1.0)
        px, py = xi + t * (xj - xi), yi + t * (yj - yi)
        ax_, ay_ = act
        ax.annotate('', xy=(px, py), xytext=(px - ax_ * arr * 1.6, py - ay_ * arr * 1.6),
                    arrowprops=dict(arrowstyle='->', color=C_LOAD, lw=1.8, mutation_scale=13), zorder=8)
        # Etiketten ved siden af pilens hale, saa den ikke ligger oven i en
        # linjelasts etiket, der staar midt over stangen.
        ax.text(px - ax_ * arr * 1.6 + abs(ay_) * arr * 0.25, py - ay_ * arr * 1.6 + abs(ax_) * arr * 0.25,
                f'{abs(P):.1f} kN'.replace('.', ','), fontsize=7.5, color=C_LOAD,
                ha='left', va='center', bbox=dict(fc='white', ec='none', pad=1), zorder=9)

    # ── Styling ───────────────────────────────────────────────────────────────
    # Samme afslutning som snitkraftkurverne. Den statiske model er figur 1 i
    # hvert eneste FEM-afsnit, og den stod med akser, gitter og en ramme om sig
    # mens de fire resultatfigurer var tegninger — to stilarter i samme afsnit.
    from fem_diagrams import _finish

    ax.autoscale()
    xl, yl = ax.get_xlim(), ax.get_ylim()
    only_beams = all(el.get('type', 'beam') == 'beam' for el in elements)
    legend = 'Bjælkeelementer' if only_beams else 'Bjælke- og truss-elementer'
    if any(el.get('release', 'none') != 'none' for el in elements):
        legend += ' · ○ momentudløsning'

    return _finish(fig, ax, list(xl), list(yl), 'Statisk model', legend)


def make_figures(title, nodes, elements, supports, loads,
                 ele_forces, node_disps, ref_size, ele_udl=None, scale=1.0,
                 ele_segs=None):
    """
    Deformeret form og snitkraftkurver: [deformation, M, V, N].

    Tegnes af fem_diagrams ud fra snitkræfterne — ikke af opsvis ud fra
    OpenSees' aktuelle model. To grunde, som begge kun ses i den færdige
    rapport: opsvis' figurer var 13x7 tommer med akser og gitter uanset
    konstruktionen, og de integrerede deres egen fordeling, så kurven kunne
    toppe et andet sted end tabellen skrev.

    *title* indgår ikke længere i figuren. Hver kurve siger selv hvad den er,
    og rapporten sætter sin egen figurtekst; overskriften stod tre steder.
    """
    from fem_diagrams import render_all
    return render_all(nodes, elements, supports, ele_forces,
                      ele_udl or {}, node_disps, ref_size, scale=scale,
                      ele_segs=ele_segs)


def summarise(nodes, elements, node_disps, node_reactions, ele_forces, supports, loads,
              ele_extremes=None, ele_segs=None):
    """Return structured summary dict including full element and node detail."""
    import math

    ele_extremes = ele_extremes or {}

    def _worst(eid, f):
        """Worst N, V, M along the element — falling back to its ends."""
        ext = ele_extremes.get(eid)
        if ext:
            return abs(ext['N_kN']), abs(ext['V_kN']), abs(ext['M_kNm'])
        return (max(abs(f[0]), abs(f[3])),
                max(abs(f[1]), abs(f[4])),
                max(abs(f[2]), abs(f[5])))

    # ── Max displacements ─────────────────────────────────────────────────────
    # Globale komposanter, i knuderne og langs staengerne. En bjaelke med ét
    # element pr. fag har kun understoetninger som knuder, saa nedhaenget
    # mellem dem taeller med. Det maales i global x og y -- flytningen
    # vinkelret paa stangen er VANDRET paa en soejle, og en portalrammes
    # sideflytning stod foer som lodret nedboejning.
    _u = stoerste_flytninger(nodes, elements, ele_forces, ele_segs, node_disps)

    # ── Max moment ────────────────────────────────────────────────────────────
    beam_eles = [el for el in elements if el.get('type', 'beam') == 'beam']
    if beam_eles:
        el_max_M = max(beam_eles,
                       key=lambda el: _worst(el['id'], ele_forces[el['id']])[2])
        max_M = _worst(el_max_M['id'], ele_forces[el_max_M['id']])[2]
    else:
        el_max_M = None
        max_M = 0.0

    # ── Max shear and axial force ─────────────────────────────────────────────
    # The headline used to be δ_x, δ_y and M alone, so the two actions the
    # member check fails on just as often had to be looked up in the element
    # table. V follows beam elements; N counts trusses too, and keeps its sign
    # because "-42 kN" and "42 kN" are different questions for a column.
    if beam_eles:
        el_max_V = max(beam_eles,
                       key=lambda el: _worst(el['id'], ele_forces[el['id']])[1])
        max_V = _worst(el_max_V['id'], ele_forces[el_max_V['id']])[1]
    else:
        el_max_V, max_V = None, 0.0

    def _axial(eid):
        ext = ele_extremes.get(eid)
        if ext:
            return ext['N_kN']
        f = ele_forces[eid]
        return -f[0]

    if elements:
        el_max_N = max(elements, key=lambda el: abs(_axial(el['id'])))
        max_N    = _axial(el_max_N['id'])
    else:
        el_max_N, max_N = None, 0.0

    # ── Reactions ─────────────────────────────────────────────────────────────
    sup_node_ids = {s['node_id'] for s in supports}
    reactions = {}
    for nid in sup_node_ids:
        R = node_reactions[nid]
        reactions[str(nid)] = {
            'Fx_kN':  round(R[0], 3),
            'Fy_kN':  round(R[1], 3),
            'Mz_kNm': round(R[2], 3),
        }

    # ── Full node displacement table ──────────────────────────────────────────
    node_disp_table = []
    for n in nodes:
        d = node_disps[n['id']]
        node_disp_table.append({
            'id':    n['id'],
            'x_m':  round(n['x'], 4),
            'y_m':  round(n['y'], 4),
            'ux_mm': round(d[0] * 1e3, 4),
            'uy_mm': round(d[1] * 1e3, 4),
            'rz_mrad': round(d[2] * 1e3, 4),
        })

    # ── Full element force table ──────────────────────────────────────────────
    dict_nodes = {n['id']: n for n in nodes}
    ele_force_table = []
    for el in elements:
        eid = el['id']
        f   = ele_forces[eid]
        ni  = dict_nodes[el['ni']]
        nj  = dict_nodes[el['nj']]
        L   = math.hypot(nj['x'] - ni['x'], nj['y'] - ni['y'])
        ele_force_table.append({
            'id':      eid,
            'ni':      el['ni'],
            'nj':      el['nj'],
            'type':    el.get('type', 'beam'),
            'release': el.get('release', 'none'),
            'L_m':     round(L, 3),
            'E_GPa':   el.get('E_GPa', 210),
            'A_cm2':   el.get('A_cm2', 0),
            'Iz_cm4':  el.get('Iz_cm4', 0),
            # Section reference — carried through so the member check generated
            # from this element inherits it instead of being picked again.
            'material': el.get('material'),
            'section':  el.get('section'),
            'grade':    el.get('grade'),
            'section_resolved': el.get('_section_resolved'),
            'section_error':    el.get('_section_error'),
            # End i (local) — already in kN / kN·m
            'N_i_kN':  round(f[0], 3),
            'V_i_kN':  round(f[1], 3),
            'M_i_kNm': round(f[2], 3),
            # End j (local)
            'N_j_kN':  round(f[3], 3),
            'V_j_kN':  round(f[4], 3),
            'M_j_kNm': round(f[5], 3),
            # Worst anywhere along the element, and where. On a member carrying
            # a distributed load this is the design action; the end values above
            # can be far smaller, and are zero on a simply supported span.
            'N_max_kN':   round(_worst(eid, f)[0], 3),
            'V_max_kN':   round(_worst(eid, f)[1], 3),
            'M_max_kNm':  round(_worst(eid, f)[2], 3),
            'x_M_max_m':  round(ele_extremes.get(eid, {}).get('x_M_m', 0.0), 3)
                          if ele_extremes.get(eid) else None,
        })

    # ── Applied loads summary ─────────────────────────────────────────────────
    loads_table = []
    for ld in loads:
        if ld['type'] == 'nodal':
            loads_table.append({
                'type':    'Nodal',
                'target':  f"Node {ld['node_id']}",
                'Fx_kN':   round(float(ld.get('Fx_kN',  0)), 3),
                'Fy_kN':   round(float(ld.get('Fy_kN',  0)), 3),
                'Mz_kNm':  round(float(ld.get('Mz_kNm', 0)), 3),
                'wy_kNm':  None,
                'wx_kNm':  None,
            })
        elif ld['type'] == 'udl':
            loads_table.append({
                'type':    'UDL',
                'target':  f"Elem {ld['elem_id']}",
                'Fx_kN':   None,
                'Fy_kN':   None,
                'Mz_kNm':  None,
                'wy_kNm':  round(float(ld.get('wy_kNm', 0)), 3),
                'wx_kNm':  round(float(ld.get('wx_kNm', 0)), 3),
            })

    return {
        # Headline figures
        **flytning_felter(_u),
        'max_moment_kNm': round(max_M, 3),
        'max_moment_ele': el_max_M['id'] if el_max_M else None,
        'max_shear_kN':   round(max_V, 3),
        'max_shear_ele':  el_max_V['id'] if el_max_V else None,
        'max_axial_kN':   round(max_N, 3),
        'max_axial_ele':  el_max_N['id'] if el_max_N else None,
        # Detailed tables
        'reactions':       reactions,
        'node_disp_table': node_disp_table,
        'ele_force_table': ele_force_table,
        'loads_table':     loads_table,
    }



_RETNING_TEKST = {
    'vertical':      'lodret',
    'projected':     'lodret, pr. vandret m',
    'horizontal':    'vandret',
    'perpendicular': 'vinkelret på stangen',
}


def _tal(v, d=2):
    return f"{float(v):.{d}f}".replace('.', ',')


def lasttabel(loads, elements, load_cases=None):
    """
    De paasatte laster, som de staar paa modellen, til rapportens tabel.

    Tabellen laeste foer kun wy/wx, men laster fra tegningen har en retning og
    en vaerdi -- saa stod alle linjelaster som 0,00 i rapporten. En last, der
    er delt ud paa en stangs elementer, samles igen til én linje pr. stang,
    naar den er ens paa dem alle.
    """
    navn = {int(t['nr']): (t.get('navn') or f"LT{t['nr']}")
            for t in (load_cases or []) if t.get('nr') is not None}
    el_by_id = {e['id']: e for e in elements}

    def tilfaelde(ld):
        lc = ld.get('lc')
        if lc is None:
            return '—'
        return navn.get(int(lc), f"LT{lc}")

    rows = []
    grupper = {}   # (member, lc, retning, vaerdi) -> row, for fulde konstante laster
    for ld in loads:
        t = ld.get('type')
        if t == 'nodal':
            dele = []
            for k, enh, lbl in (('Fx_kN', 'kN', 'F_x'), ('Fy_kN', 'kN', 'F_y'),
                                ('Mz_kNm', 'kNm', 'M')):
                v = float(ld.get(k) or 0.0)
                if abs(v) > 1e-12:
                    dele.append(f"{lbl} = {_tal(v)} {enh}")
            rows.append({'type': 'Knudelast', 'target': f"Knude {ld.get('node_id')}",
                         'lasttilfaelde': tilfaelde(ld), 'retning': '—',
                         'vaerdi': ', '.join(dele) or '0'})
            continue
        if t not in ('udl', 'combo_udl'):
            continue
        eid = ld.get('elem_id')
        el = el_by_id.get(eid, {})
        if ld.get('direction') is not None:
            retning = _RETNING_TEKST.get(ld['direction'], ld['direction'])
            w1 = float(ld.get('value_kNm') or 0.0)
            w2 = ld.get('value_end_kNm')
        else:
            # Gammel form: lokale komposanter.
            wy, wx = float(ld.get('wy_kNm') or 0.0), float(ld.get('wx_kNm') or 0.0)
            retning = 'lokal y' if abs(wx) < 1e-12 else 'lokal y / x'
            w1, w2 = wy, None
            if abs(wx) > 1e-12:
                rows.append({'type': 'Linjelast', 'target': f"Element {eid}",
                             'lasttilfaelde': tilfaelde(ld), 'retning': retning,
                             'vaerdi': f"w_y = {_tal(wy)}, w_x = {_tal(wx)} kN/m"})
                continue
        if ld.get('punkt_kN') is not None:
            rows.append({'type': 'Punktlast',
                         'target': f"Element {eid}" + (f" (stang {el.get('member_id')})" if el.get('member_id') is not None else ''),
                         'lasttilfaelde': tilfaelde(ld), 'retning': retning,
                         'vaerdi': f"P = {_tal(ld['punkt_kN'])} kN, x = {_tal(ld.get('punkt_x') or 0)} m"})
            continue
        delvis = ld.get('x1') is not None or ld.get('x2') is not None
        if w2 is not None and abs(float(w2) - w1) > 1e-9:
            vaerdi = f"{_tal(w1)} → {_tal(w2)} kN/m"
        else:
            vaerdi = f"{_tal(w1)} kN/m"
        if delvis:
            x1 = float(ld.get('x1') or 0.0)
            x2 = ld.get('x2')
            vaerdi += f", x = {_tal(x1)}–{_tal(x2) if x2 is not None else 'ende'} m"
        mid = el.get('member_id')
        if ld.get('egenvaegt'):
            retning = 'lodret (egenvægt)'
        if mid is not None and not delvis and '→' not in vaerdi:
            key = (mid, ld.get('lc'), retning, vaerdi)
            if key in grupper:
                grupper[key]['_elementer'].append(eid)
                continue
            row = {'type': 'Linjelast', 'target': f"Stang {mid}",
                   'lasttilfaelde': tilfaelde(ld), 'retning': retning,
                   'vaerdi': vaerdi, '_elementer': [eid]}
            grupper[key] = row
            rows.append(row)
            continue
        rows.append({'type': 'Linjelast',
                     'target': f"Element {eid}" + (f" (stang {mid})" if mid is not None else ''),
                     'lasttilfaelde': tilfaelde(ld), 'retning': retning,
                     'vaerdi': vaerdi})
    for r in rows:
        r.pop('_elementer', None)
    return rows


def flytninger_langs_stang(el, pl, segs, dict_nodes, node_disps):
    """
    Stangens flytning i GLOBALE komposanter: [(s, ux, uy)] i m, hvor s er
    afstanden fra i-enden.

    Knudeflytningerne giver korden; boejningslinjen giver nedhaenget imellem
    dem og laengdeslinjen straekningen. En gitterstang har kun korden.
    """
    import stanglaster as sl

    ni, nj = dict_nodes[el['ni']], dict_nodes[el['nj']]
    dx = float(nj['x']) - float(ni['x'])
    dy = float(nj['y']) - float(ni['y'])
    L = math.hypot(dx, dy)
    if L < 1e-12:
        return []
    ca, sa = dx / L, dy / L

    di = node_disps.get(el['ni'], (0.0, 0.0, 0.0))
    dj = node_disps.get(el['nj'], (0.0, 0.0, 0.0))
    if pl is None or el.get('type', 'beam') != 'beam':
        kurve = [(0.0, 0.0), (L, 0.0)]
        langs = [0.0, 0.0]
    else:
        E = float(el.get('E_GPa', 210.0)) * 1e6        # GPa  -> kN/m2
        I = float(el.get('Iz_cm4', 5000.0)) * 1e-8     # cm4  -> m4
        segs_y, segs_x = segs or ([], [])
        kurve = sl.boejningslinje(pl, L, segs_y, segs_x, E * I,
                                  GAv=sl.forskydningsstivhed(el))
        EA = E * float(el.get('A_cm2', 100.0)) * 1e-4
        langs = [u for _, u in sl.laengdeslinje(pl, L, segs_y, segs_x, EA)]

    ud = []
    for (x, wb), ua in zip(kurve, langs):
        t = x / L
        ux = float(di[0]) + (float(dj[0]) - float(di[0])) * t
        uy = float(di[1]) + (float(dj[1]) - float(di[1])) * t
        # Nedhaenget wb er i lokal y, (-sa, ca), og straekningen ua i lokal x.
        ud.append((x, ux - sa * wb + ca * ua, uy + ca * wb + sa * ua))
    return ud


def stoerste_flytninger(nodes, elements, ele_forces, ele_segs, node_disps):
    """
    Den stoerste vandrette og lodrette flytning i konstruktionen, i knuderne
    og langs staengerne:

        {'ux': {'v': m med fortegn, 'node': id|None, 'elem': id|None, 'x': m},
         'uy': {...}}

    'elem' er kun sat, naar stedet ligger inde i et fag.
    """
    dn = {n['id']: n for n in nodes}
    ud = {}
    for i, k in enumerate(('ux', 'uy')):
        n = max(nodes, key=lambda n: abs(node_disps[n['id']][i]))
        ud[k] = {'v': float(node_disps[n['id']][i]), 'node': n['id'],
                 'elem': None, 'x': 0.0}
    for el in elements:
        if el['id'] not in ele_forces or el['ni'] not in dn or el['nj'] not in dn:
            continue
        for x, *u in flytninger_langs_stang(el, ele_forces[el['id']],
                                            (ele_segs or {}).get(el['id']),
                                            dn, node_disps):
            for v, k in zip(u, ('ux', 'uy')):
                # Et slip, saa en knude ikke taber til sin egen stangende.
                if abs(v) > abs(ud[k]['v']) * (1 + 1e-9) + 1e-12:
                    ud[k] = {'v': v, 'node': ud[k]['node'],
                             'elem': el['id'], 'x': x}
    return ud


def flytning_felter(u):
    """stoerste_flytninger som de felter, brugerfladen og rapporten laeser."""
    ud = {}
    for k in ('ux', 'uy'):
        d = u[k]
        inde = d['elem'] is not None
        ud[f'max_{k}_mm'] = round(abs(d['v']) * 1e3, 3)
        ud[f'max_{k}_node'] = d['node']
        # Hvor den stoerste flytning ligger, naar den ligger inde i et fag.
        ud[f'max_{k}_elem'] = d['elem']
        ud[f'max_{k}_x_m'] = round(d['x'], 3) if inde else None
    return ud


SITUATION_TEKST = {
    'sls_karakteristisk': 'anvendelse, karakteristisk',
    'sls_hyppig':         'anvendelse, hyppig',
    'sls_kvasi':          'anvendelse, kvasipermanent',
    'uls':                'brudgrænse',
    'als_brand':          'ulykke, brand',
    'als_oevrig':         'ulykke, øvrig',
}


def flytning_pr_situation(nodes, elements, resultater):
    """
    Den stoerste vandrette og lodrette flytning i hver dimensionerings-
    situation, hver med navnet paa den kombination, den hoerer til. De to
    retninger kan komme fra hver sin kombination.
    """
    ud = {}
    for r in resultater:
        sit = r.get('situation') or 'uls'
        f = flytning_felter(stoerste_flytninger(
            nodes, elements, r['ele_forces'], r.get('ele_segs'),
            r['node_disps']))
        d = ud.setdefault(sit, {'situation': sit,
                                'situation_tekst': SITUATION_TEKST.get(sit, sit)})
        for k in ('ux', 'uy'):
            if f[f'max_{k}_mm'] > d.get(f'max_{k}_mm', -1.0):
                d.update({n: v for n, v in f.items() if n.startswith(f'max_{k}_')})
                d[f'{k}_kombination'] = r['name']
    return ud


def vaelg_flytning(pr_situation):
    """
    Den flytning, der skal staa som resultat: anvendelsens, naar den findes.

    En nedboejning vurderes i anvendelsesgraensetilstanden. Er der kun regnet
    brud, vises den stoerste derfra -- med det navn paa.
    """
    for sit in ('sls_karakteristisk', 'sls_hyppig', 'sls_kvasi', 'uls'):
        if sit in pr_situation:
            return pr_situation[sit]
    return next(iter(pr_situation.values()), None)


def nedboejning_langs_stang(el, pl, segs, dict_nodes, node_disps):
    """
    Bjaelkens boejningslinje i GLOBALE koordinater, som en liste af (x, y).

    Uden nedhaenget mellem knuderne er en bjaelke med ét element pr. fag flad
    -- alle dens knuder er understoetninger, og der er ingen knude midt i
    faget at aflaese. Det stod i brugerfladen som "max 0,0 mm" paa en fuldt
    belastet bjaelke.
    """
    ni, nj = dict_nodes[el['ni']], dict_nodes[el['nj']]
    xi, yi = float(ni['x']), float(ni['y'])
    dx, dy = float(nj['x']) - xi, float(nj['y']) - yi
    L = math.hypot(dx, dy)
    return [(xi + dx * s / L + ux, yi + dy * s / L + uy)
            for s, ux, uy in flytninger_langs_stang(el, pl, segs, dict_nodes,
                                                    node_disps)]


def stoerste_nedboejning(nodes, elements, ele_forces, ele_segs, node_disps):
    """
    (stoerste flytning i m, element-id, x i m) langs staengerne.

    Maalt vinkelret paa stangen, saa en skraa stav ikke faar sin nedboejning
    talt som en vandret flytning.
    """
    import stanglaster as sl

    dn = {n['id']: n for n in nodes}
    bedst = (0.0, None, 0.0)
    for el in elements:
        eid = el['id']
        if eid not in ele_forces or el.get('type', 'beam') != 'beam':
            continue
        ni, nj = dn.get(el['ni']), dn.get(el['nj'])
        if ni is None or nj is None:
            continue
        L = math.hypot(float(nj['x']) - float(ni['x']),
                       float(nj['y']) - float(ni['y']))
        if L < 1e-12:
            continue
        ca = (float(nj['x']) - float(ni['x'])) / L
        sa = (float(nj['y']) - float(ni['y'])) / L
        E = float(el.get('E_GPa', 210.0)) * 1e6
        I = float(el.get('Iz_cm4', 5000.0)) * 1e-8
        segs_y, segs_x = (ele_segs or {}).get(eid, ([], []))
        kurve = sl.boejningslinje(pl := ele_forces[eid], L, segs_y, segs_x,
                                  E * I, GAv=sl.forskydningsstivhed(el))
        di = node_disps.get(el['ni'], (0.0, 0.0, 0.0))
        dj = node_disps.get(el['nj'], (0.0, 0.0, 0.0))
        vi = -sa * float(di[0]) + ca * float(di[1])
        vj = -sa * float(dj[0]) + ca * float(dj[1])
        for x, wb in kurve:
            v = vi + (vj - vi) * (x / L) + wb
            if abs(v) > abs(bedst[0]):
                bedst = (v, eid, x)
    return bedst
