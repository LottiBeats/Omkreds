"""
Steel profile catalogue — geometry + section properties.

Columns read from steel_profiles.csv:
  designation, family, h_mm, b_mm, tw_mm, tf_mm,
  Wply_cm3   (plastic section modulus, strong axis)
  Iy_cm4     (second moment of area, strong axis)
  weight_kg_per_m, source

All property values come from Euronorm tables.
"""

from __future__ import annotations

import csv
import math
from functools import lru_cache
from pathlib import Path


DEFAULT_CSV = Path(__file__).resolve().parent / "steel_profiles.csv"

# Udrundingsradius r [mm] mellem krop og flange, Euronorm 19-57 (IPE) og
# 53-62 (HE). CSV-filen har den ikke, og uden den bliver c/t for flange og
# krop for store: HEA200 i S355 blev klasse 3, hvor den er klasse 2.
ROOT_RADIUS_MM = {
    'IPE': {80: 5, 100: 7, 120: 7, 140: 7, 160: 9, 180: 9, 200: 12, 220: 12,
            240: 15, 270: 15, 300: 15, 330: 18, 360: 18, 400: 21, 450: 21,
            500: 21, 550: 24, 600: 24},
    'HE':  {100: 12, 120: 12, 140: 12, 160: 15, 180: 15, 200: 18, 220: 18,
            240: 21, 260: 24, 280: 24, 300: 27, 320: 27, 340: 27, 360: 27,
            400: 27, 450: 27, 500: 27, 550: 27, 600: 27, 650: 27, 700: 27,
            800: 30, 900: 30, 1000: 30},
}


def root_radius_mm(designation: str) -> float | None:
    import re
    m = re.match(r'^(IPE|HE[ABM])\s*(\d+)', designation.strip().upper())
    if not m:
        return None
    fam = 'IPE' if m.group(1) == 'IPE' else 'HE'
    return ROOT_RADIUS_MM[fam].get(int(m.group(2)))


@lru_cache(maxsize=None)
def load_steel_profiles(csv_path: str | None = None):
    path = Path(csv_path) if csv_path else DEFAULT_CSV
    db = {}
    with open(path, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            key = row['designation'].strip().upper().replace(' ', '')
            db[key] = {
                'designation':     row['designation'].strip(),
                'family':          row['family'].strip(),
                'h_mm':            float(row['h_mm']),
                'b_mm':            float(row['b_mm']),
                'tw_mm':           float(row['tw_mm']),
                'tf_mm':           float(row['tf_mm']),
                'Wply_cm3':        float(row.get('Wply_cm3') or 0) or _estimate_Wply(
                                       float(row['h_mm']), float(row['b_mm']),
                                       float(row['tw_mm']), float(row['tf_mm'])),
                'Iy_cm4':          float(row.get('Iy_cm4') or 0) or _estimate_Iy(
                                       float(row['h_mm']), float(row['b_mm']),
                                       float(row['tw_mm']), float(row['tf_mm'])),
                'weight_kg_per_m': float(row.get('weight_kg_per_m') or 0),
                'source':          row.get('source', '').strip(),
                'r_mm':            root_radius_mm(row['designation']),
            }
    return db


def _estimate_Wply(h_mm, b_mm, tw_mm, tf_mm) -> float:
    """Approximate W_pl,y [cm³] from idealised I-section (ignores fillets)."""
    hw = max(h_mm - 2.0 * tf_mm, 0.0)
    Wply_mm3 = b_mm * tf_mm * (h_mm - tf_mm) + tw_mm * hw**2 / 4.0
    return Wply_mm3 / 1e3   # mm³ → cm³


def _estimate_Iy(h_mm, b_mm, tw_mm, tf_mm) -> float:
    """Approximate I_y [cm⁴] from idealised I-section rectangles (ignores fillets)."""
    h  = h_mm  / 10.0   # mm → cm
    b  = b_mm  / 10.0
    tw = tw_mm / 10.0
    tf = tf_mm / 10.0
    hw = max(h - 2.0 * tf, 0.0)
    iy_flanges = 2.0 * ((b * tf**3) / 12.0 + b * tf * (hw / 2.0 + tf / 2.0)**2)
    iy_web     = (tw * hw**3) / 12.0
    return iy_flanges + iy_web


def get_steel_profile(designation: str, csv_path: str | None = None):
    key = designation.strip().upper().replace(' ', '')
    db = load_steel_profiles(csv_path)
    if key not in db:
        raise KeyError(
            f"stålprofilet {designation} findes ikke i profilkataloget "
            "(fx IPE300, HEA200, HEB240)"
        )
    return db[key]


def all_section_names(family: str | None = None) -> list[str]:
    """Return list of all designation strings, optionally filtered by family."""
    db = load_steel_profiles()
    return [
        v['designation'] for v in db.values()
        if family is None or v['family'].upper() == family.upper()
    ]


def estimate_i_major_m4_from_i_dims(h_mm: float, b_mm: float, tw_mm: float, tf_mm: float) -> float:
    """Approximate strong-axis second moment of area [m⁴] from idealised I-section rectangles."""
    return _estimate_Iy(h_mm, b_mm, tw_mm, tf_mm) * 1e-8   # cm⁴ → m⁴


# ── Tværsnitsdata til en søjleeftervisning ───────────────────────────────────
# Kataloget (steel_profiles.csv) har h, b, t_w, t_f, W_pl,y, I_y og vægten. Det
# har hverken A eller I_z, og en søjles bæreevne afhænger netop af den svage
# akse. De to udledes her.
#
# ADVARSEL: section_resolver.resolve_steel() sætter Iz_cm4 = Iy_cm4. Det er
# ikke en fejl der — i den plane ramme er "Iz" bøjningsinertien om den akse
# der bøjes om, altså den stærke. Genbruges det tal som svag akse, bliver en
# søjle regnet fire til seks gange for stiv. Brug denne funktion i stedet.

STEEL_DENSITY_KG_M3 = 7850.0


def steel_area_cm2(p: dict) -> tuple[float, str]:
    """
    (A [cm²], hvordan den er fremkommet) for et profil fra kataloget.

        A = 2·b·t_f + (h − 2·t_f)·t_w + (4 − π)·r²

    Vægten bruges kun for profiler uden kendt udrundingsradius (vinkelstål).
    Tabellernes vægt er afrundet, så den giver et mindre nøjagtigt areal.
    """
    h, b, tw, tf = p['h_mm'], p['b_mm'], p['tw_mm'], p['tf_mm']
    r = p.get('r_mm')
    if r:
        return ((2 * b * tf + (h - 2 * tf) * tw + (4 - math.pi) * r * r) / 100.0,
                "af tværsnitsmålene med udrundinger")
    weight = p.get('weight_kg_per_m') or 0.0
    if weight > 0:
        return (weight / STEEL_DENSITY_KG_M3 * 1e4,
                "af vægten (m/ρ, ρ = 7850 kg/m³)")
    return ((2 * b * tf + max(h - 2 * tf, 0.0) * tw) / 100.0,
            "af tværsnitsmålene")


def column_properties(designation: str) -> dict:
    """
    A og I_z til en I- eller H-profil, plus hvordan de er fremkommet.

    A regnes af målene med udrundinger, se steel_area_cm2. HEB120 giver
    3401 mm², som er den værdi, gennemregnede eksempler bruger.

    I_z regnes også af målene:

        I_z = 2·(t_f·b³/12) + (h − 2·t_f)·t_w³/12

    Udrundingerne mellem krop og flange er ikke med, så resultatet ligger et
    par promille UNDER katalogværdien. For en søjle er det den sikre side:
    mindre I_z giver mindre i_z, større slankhed og dermed lavere bæreevne.
    """
    p = get_steel_profile(designation)
    h, b, tw, tf = p['h_mm'], p['b_mm'], p['tw_mm'], p['tf_mm']

    A_cm2, A_source = steel_area_cm2(p)

    Iz_mm4 = 2 * (tf * b ** 3 / 12.0) + (h - 2 * tf) * tw ** 3 / 12.0

    r = p.get('r_mm') or 0.0
    return {
        **p,
        'r_mm':     r,
        # W_el af katalogets I_y (som har udrundingerne med) og af I_z.
        'Wely_cm3': p['Iy_cm4'] / (h / 2 / 10.0),
        'Welz_cm3': (Iz_mm4 / 1e4) / (b / 2 / 10.0),
        'A_cm2':    A_cm2,
        'Iz_cm4':   Iz_mm4 / 1e4,
        'A_source': A_source,
        'Iz_source': ("af tværsnitsmålene uden udrundinger — ligger lidt under "
                      "katalogværdien og dermed på den sikre side"),
    }
