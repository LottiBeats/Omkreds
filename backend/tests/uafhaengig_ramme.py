"""
uafhaengig_ramme.py — en facitløser, der intet deler med programmet.

Hver stang deles i mindst 60 ElasticTimoshenkoBeam-elementer i OpenSees, med en
knude ved hver lastgrænse og punktlast. Laster, tværsnit og snitkræfter regnes
her for sig; der importeres intet fra backend. Flytninger mellem knuderne er
derfor rigtige knudeflytninger og ikke en integreret kurve.
"""
import math

import openseespy.opensees as ops  # importeres kun, når testen har fundet pakken

# Tabelværdier og håndregnede forskydningsarealer: (E, G [kN/m²], A, I, Av [m])
SNIT = {
    'IPE300': (210e6, 81e6, 53.81e-4, 8356e-8, 0.0071 * 0.2893),
    'IPE200': (210e6, 81e6, 28.48e-4, 1943e-8, 0.0056 * 0.1915),
    'HEA200': (210e6, 81e6, 53.83e-4, 3692e-8, 0.0065 * 0.1800),
    '140x400': (12.5e6, 0.65e6, 0.056, 0.14 * 0.4**3 / 12, 0.056 * 5 / 6),   # GL28c
    '100x300': (7.4e6 / 0.67, 7.4e6 / 0.67 / 16, 0.03, 0.1 * 0.3**3 / 12, 0.025),  # C24
}
KVALITET = {'140x400': ('timber', 'GL28c'), '100x300': ('timber', 'C24')}


def _global_last(l, w, c, s):
    """Intensitet pr. m stang i global x og y."""
    r = l['direction']
    if r == 'vertical':
        return 0.0, -w
    if r == 'projected':
        return 0.0, -w * abs(c)
    if r == 'horizontal':
        return w, 0.0
    return w * s, -w * c                 # vinkelret: mod lokal −y = (s, −c)


def loes(knuder, staenger, foedder, laster, n=60):
    """
    knuder {id: (x, y)}, staenger {id: (a, b, snit, charnier, gitter)},
    foedder {id: (ux, uy, rz)}, laster [{stang, ...}] eller {knude, Fx, Fy, Mz}.

    Returnerer (flytning pr. knude, reaktion pr. fod,
                {stang: [(s, ux, uy, N, V, M)]} i begge ender af hver del).
    """
    ops.wipe(); ops.model('basic', '-ndm', 2, '-ndf', 3)
    for k, (x, y) in knuder.items():
        ops.node(k, x, y)
    for k, f in foedder.items():
        ops.fix(k, *[int(v) for v in f])
    ops.geomTransf('Linear', 1); ops.timeSeries('Linear', 1); ops.pattern('Plain', 1, 1)
    ny, eid, dele = 1000, 0, {}
    roterer = set()
    for sid, (a, b, snit, charnier, gitter) in staenger.items():
        (xa, ya), (xb, yb) = knuder[a], knuder[b]
        L = math.hypot(xb - xa, yb - ya); c, s = (xb - xa) / L, (yb - ya) / L
        E, G, A, I, Av = SNIT[snit]
        if gitter:
            eid += 1
            ops.uniaxialMaterial('Elastic', eid, E)
            ops.element('Truss', eid, a, b, A, eid)
            dele[sid] = [(eid, a, b, 0.0, L, c, s)]
            continue
        egne = [l for l in laster if l.get('stang') == sid]
        snitpkt = {L * i / n for i in range(n + 1)}
        for l in egne:
            snitpkt |= {l['a']} if 'P' in l else {l['x1'], l['x2']}
        pkt = []
        for p in sorted(snitpkt):
            if not pkt or p - pkt[-1] > 1e-7:
                pkt.append(p)
        ids = []
        for i, p in enumerate(pkt):
            ende = a if i == 0 else b if i == len(pkt) - 1 else None
            fri = (i == 0 and charnier in ('start', 'both')) or (
                i == len(pkt) - 1 and charnier in ('end', 'both'))
            if ende and not fri:
                ids.append(ende); roterer.add(ende)
                continue
            ny += 1
            x, y = (knuder[ende] if ende else (xa + c * p, ya + s * p))
            ops.node(ny, x, y)
            if ende:
                ops.equalDOF(ende, ny, 1, 2)
            ids.append(ny)
        dele[sid] = []
        for i in range(len(pkt) - 1):
            eid += 1; p0, p1 = pkt[i], pkt[i + 1]
            ops.element('ElasticTimoshenkoBeam', eid, ids[i], ids[i + 1], E, G, A, I, Av, 1)
            gx = gy = 0.0
            for l in egne:
                if 'P' in l:
                    continue
                m = (p0 + p1) / 2
                if l['x1'] < m < l['x2']:
                    w = l['w1'] + (l['w2'] - l['w1']) * (m - l['x1']) / (l['x2'] - l['x1'])
                    dx, dy = _global_last(l, w, c, s); gx += dx; gy += dy
            if gx or gy:
                ops.eleLoad('-ele', eid, '-type', '-beamUniform', -s * gx + c * gy, c * gx + s * gy)
            dele[sid].append((eid, ids[i], ids[i + 1], p0, p1, c, s))
        for l in egne:
            if 'P' in l:
                k = ids[min(range(len(pkt)), key=lambda i: abs(pkt[i] - l['a']))]
                fx, fy = _global_last(l, l['P'], c, s)
                ops.load(k, fx, fy, 0.0)
    for l in laster:
        if 'knude' in l:
            ops.load(l['knude'], l['Fx'], l['Fy'], l['Mz'])
    for k in knuder:
        if k not in roterer and k not in foedder:
            ops.fix(k, 0, 0, 1)
    ops.system('UmfPack'); ops.numberer('RCM'); ops.constraints('Transformation')
    ops.integrator('LoadControl', 1.0); ops.algorithm('Linear'); ops.analysis('Static')
    assert ops.analyze(1) == 0
    ops.reactions()
    # Momentet i en charnierende bæres ikke af foden, så reaktionen er fodens egen.
    u = {k: ops.nodeDisp(k) for k in knuder}
    r = {k: ops.nodeReaction(k) for k in foedder}
    ud = {}
    for sid, ds in dele.items():
        ud[sid] = []
        for e, i, j, p0, p1, c, s in ds:
            f = ops.eleForce(e)
            for k, p, fort, g in ((i, p0, 1, f[:3]), (j, p1, -1, f[-3:])):
                if len(f) == 4:
                    g = (f[0], f[1], 0.0) if fort == 1 else (f[2], f[3], 0.0)
                N = -fort * (c * g[0] + s * g[1]); V = fort * (-s * g[0] + c * g[1])
                d = ops.nodeDisp(k)
                ud[sid].append((p, d[0], d[1], N, V, -fort * g[2]))
    return u, r, ud
