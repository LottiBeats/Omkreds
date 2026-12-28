"""
nedboejning.py — nedbøjningen i et spænd, adskilt fra konstruktionens flytning.

Hvorfor
-------
En grænse som L/400 handler om, hvor meget et spænd bøjer. FEM-resultatet er
flytninger, og de indeholder også rammens sideflytning og det, leddet flytter
sig med de søjler og bjælker, det hviler på. Holdt mod L/400 af et enkelt
element gav det tre fejl på én gang: en delt bjælke fik en for streng grænse,
en portalrammes sideflytning stod som søjlens nedbøjning, og den største
permanente og den største variable nedbøjning blev lagt sammen, selv om de lå
hvert sit sted.

Hvad
----
Elementer, der ligger i forlængelse af hinanden, samles til én streng, uanset
hvor de er delt, hvilken vej de er tegnet, og hvilket led de hører til.
Strengens spænd er stykkerne mellem to holdepunkter, og et holdepunkt er en
understøtning eller en knude, hvor en anden stang er sat på:

    mellem to holdepunkter   w måles fra den rette linje mellem dem
    ud til en fri ende       w måles fra holdepunktet (udkraget)

Alle par af holdepunkter regnes med. En gitterdragers flange er holdt i hvert
knudepunkt, og hvert felt for sig bøjer næsten ikke; det er draget over hele
længden, der gør. Det spænd, hvor w/L er størst, er det dimensionsgivende.

Et punkt på en streng har den samme afstand til korden, uanset hvor mange
elementer der er, så resultatet afhænger ikke af inddelingen.

Hvad den ikke ser
-----------------
Flytning af hele strengen: sideflytning af en ramme, kippen i en sadeltagsramme,
spidsen af en udkraget gitterdrager (dens flange er holdt i begge ender af
draget selv). De står i rapporten som δ_x og δ_y og skal vurderes for sig.
"""
from __future__ import annotations

import math

import numpy as np

# Elementer i forlængelse af hinanden: sinus til vinklen mellem dem. Delte
# skrå stænger er skåret i en knude afrundet til 0,1 mm, så inden for det samme
# led må de knække lidt mere.
_KNAEK = 2e-3
_KNAEK_LED = 2e-2


def _retning(el, fra, dn):
    """Enhedsvektoren langs elementet, væk fra knuden `fra`."""
    til = el['nj'] if el['ni'] == fra else el['ni']
    dx = float(dn[til]['x']) - float(dn[fra]['x'])
    dy = float(dn[til]['y']) - float(dn[fra]['y'])
    L = math.hypot(dx, dy)
    return (dx / L, dy / L) if L > 1e-12 else None


def strenge(nodes, elements):
    """
    Elementerne samlet i rette strenge: [[(element, knude_ind, knude_ud), …]].
    """
    dn = {n['id']: n for n in nodes}
    ved = {}
    for el in elements:
        for n in (el['ni'], el['nj']):
            ved.setdefault(n, []).append(el)
    brugt = set()

    def _videre(el, knude):
        """Næste element i samme retning efter `knude`, eller None."""
        ind = _retning(el, el['nj'] if el['ni'] == knude else el['ni'], dn)
        bedst = None
        for k in ved[knude]:
            if k['id'] in brugt or k['id'] == el['id']:
                continue
            ud = _retning(k, knude, dn)
            if ind is None or ud is None or ind[0] * ud[0] + ind[1] * ud[1] <= 0:
                continue
            sinus = abs(ind[0] * ud[1] - ind[1] * ud[0])
            samme = el.get('member_id') is not None and k.get('member_id') == el.get('member_id')
            if sinus <= (_KNAEK_LED if samme else _KNAEK) and (bedst is None or sinus < bedst[0]):
                bedst = (sinus, k)
        return bedst[1] if bedst else None

    ud = []
    for el in elements:
        if el['id'] in brugt or _retning(el, el['ni'], dn) is None:
            continue
        brugt.add(el['id'])
        streng = [(el, el['ni'], el['nj'])]
        for bagud in (False, True):
            while True:
                e, a, b = streng[0] if bagud else streng[-1]
                knude = a if bagud else b
                n = _videre(e, knude)
                if n is None:
                    break
                brugt.add(n['id'])
                anden = n['nj'] if n['ni'] == knude else n['ni']
                if bagud:
                    streng.insert(0, (n, anden, knude))
                else:
                    streng.append((n, knude, anden))
        ud.append(streng)
    return ud


class Spaend:
    """
    Modellens strenge med holdepunkter. Bygges én gang og bruges på flere
    beregninger af den samme model.
    """

    def __init__(self, nodes, elements, supports, equal_dofs=None):
        self.dn = {n['id']: n for n in nodes}
        bundet = {int(q[k]) for q in (equal_dofs or []) for k in ('r_node', 'c_node')}
        sup = {s['node_id']: s for s in supports}
        ved = {}
        for el in elements:
            for n in (el['ni'], el['nj']):
                ved.setdefault(n, set()).add(el['id'])
        self.strenge = []
        for streng in strenge(nodes, elements):
            a, b = self.dn[streng[0][1]], self.dn[streng[-1][2]]
            dx, dy = float(b['x']) - float(a['x']), float(b['y']) - float(a['y'])
            L = math.hypot(dx, dy)
            if L < 1e-9:
                continue
            c, s = dx / L, dy / L
            egne = {e['id'] for e, _, _ in streng}
            knuder = [streng[0][1]] + [k for _, _, k in streng]
            holdt = []
            for i, k in enumerate(knuder):
                su = sup.get(k, {})
                # En understøtning holder strengen, hvis den virker på tværs.
                paa_tvaers = ((su.get('uy') and abs(c) > 0.1)
                              or (su.get('ux') and abs(s) > 0.1))
                if paa_tvaers or k in bundet or ved[k] - egne:
                    holdt.append(i)
            self.strenge.append({'dele': streng, 'c': c, 's': s, 'holdt': holdt,
                                 'a': a, 'n': len(knuder)})

    def tvaers(self, r):
        """
        Flytningen på tværs af hver streng for ét resultat fra solve(): en
        liste med ét array pr. streng, aflæst de samme steder hver gang.
        """
        from general_frame_fem import flytninger_langs_stang
        ud = []
        for st in self.strenge:
            v = []
            for el, ind, _ in st['dele']:
                k = flytninger_langs_stang(
                    el, r['ele_forces'].get(el['id']),
                    (r.get('ele_segs') or {}).get(el['id']), self.dn, r['node_disps'])
                if ind != el['ni']:
                    k = k[::-1]
                v += [-st['s'] * ux + st['c'] * uy for _, ux, uy in k]
            ud.append(np.array(v, dtype=float))
        return ud

    def _steder(self, r):
        """(s langs strengen, element pr. punkt, x i elementet, knudernes indeks)."""
        from general_frame_fem import flytninger_langs_stang
        ud = []
        for st in self.strenge:
            s, els, xs, idx = [], [], [], [0]
            for el, ind, _ in st['dele']:
                k = flytninger_langs_stang(
                    el, r['ele_forces'].get(el['id']), None, self.dn, {})
                vendt = ind != el['ni']
                ni, nj = self.dn[el['ni']], self.dn[el['nj']]
                Le = math.hypot(float(nj['x']) - float(ni['x']), float(nj['y']) - float(ni['y']))
                n0 = self.dn[ind]
                s0 = ((float(n0['x']) - float(st['a']['x'])) * st['c']
                      + (float(n0['y']) - float(st['a']['y'])) * st['s'])
                for x, _, _ in (k[::-1] if vendt else k):
                    s.append(s0 + (Le - x if vendt else x))
                    els.append(el)
                    xs.append(x)
                idx.append(len(s) - 1)
            ud.append((np.array(s), els, xs, idx))
        return ud

    def stykker(self, r):
        """
        Alle spænd: (streng, i0, i1, L, referencen), hvor referencen trækker
        korden (eller holdepunktets flytning) fra et array langs strengen.
        """
        ud = []
        for q, (st, (s, els, xs, idx)) in enumerate(zip(self.strenge, self._steder(r))):
            h = st['holdt']
            par = [(a, b, 'korde') for n, a in enumerate(h) for b in h[n + 1:]]
            for ende in (0, st['n'] - 1):
                if h and ende not in h:
                    par += [(min(a, ende), max(a, ende), 'fri0' if ende == 0 else 'fri1')
                            for a in h]
            for a, b, art in par:
                i0, i1 = idx[a], idx[b] + 1
                L = float(s[i1 - 1] - s[i0])
                if L > 1e-9:
                    ud.append((q, i0, i1, L, art, s, els, xs))
        return ud


def _over_korden(v, s, art):
    if art == 'fri0':
        return v - v[-1]
    if art == 'fri1':
        return v - v[0]
    return v - (v[0] + (v[-1] - v[0]) * (s - s[0]) / (s[-1] - s[0]))


def vaerste_nedboejning(sp: Spaend, rG, poster, k_def_af=lambda el: 0.0):
    """
    Den dimensionsgivende nedbøjning, regnet punkt for punkt.

        w_inst = w_G + w_Q
        w_fin  = w_G·(1 + k_def) + w_Q + k_def·Σψ₂,ᵢ·w_Qi

    rG       resultatet af de permanente laster (eller hele kombinationen)
    poster   [{'navn', 'psi_2', 'res', 'res_kryb'}] — de variable. res_kryb er
             Σψ₂,ᵢ·Q_i; mangler den, bruges ψ₂·res. Løfter en variabel last,
             er den permanente alene værst, så den regnes altid med.
    k_def_af krybefaktoren for et element

    Returnerer {'inst': …, 'fin': …}, hver med w, wG, wQ og wQP (Σψ₂,ᵢ·w_Qi)
    [m, positiv i den retning, w går], L [m], elem_id, x_m, navn, psi_2, k_def, udkraget.
    None, hvis modellen intet spænd har.
    """
    vG = sp.tvaers(rG)
    alle = [('G alene', 0.0, None, None)]
    for p in poster:
        p2, v = float(p.get('psi_2') or 0.0), sp.tvaers(p['res'])
        alle.append((p['navn'], p2, v, sp.tvaers(p['res_kryb']) if p.get('res_kryb')
                     else [p2 * a for a in v]))
    bedst = {}
    for q, i0, i1, L, art, s, els, xs in sp.stykker(rG):
        sn = s[i0:i1]
        wG = _over_korden(vG[q][i0:i1], sn, art)
        k = np.array([k_def_af(e) for e in els[i0:i1]])
        for navn, p2, vQ, vK in alle:
            wQ, wK = [_over_korden(v[q][i0:i1], sn, art) if v is not None
                      else np.zeros_like(wG) for v in (vQ, vK)]
            for hvad, w in (('inst', wG + wQ),
                            ('fin', wG * (1 + k) + wQ + k * wK)):
                j = int(np.argmax(np.abs(w)))
                forhold = abs(float(w[j])) / L
                hidtil = bedst.get(hvad)
                # Et slip, så afrunding ikke vælger mellem to lige store.
                if hidtil and forhold <= hidtil['forhold'] * (1 + 1e-6) + 1e-15:
                    continue
                f = -1.0 if w[j] < 0 else 1.0
                bedst[hvad] = {
                    'forhold': forhold, 'w': abs(float(w[j])),
                    'wG': f * float(wG[j]) + 0.0, 'wQ': f * float(wQ[j]) + 0.0,
                    'wQP': f * float(wK[j]) + 0.0,
                    'L': L, 'elem_id': els[i0 + j]['id'], 'element': els[i0 + j],
                    'x_m': float(xs[i0 + j]), 'navn': navn, 'psi_2': p2,
                    'k_def': float(k[j]), 'udkraget': art != 'korde'}
    return bedst or None
