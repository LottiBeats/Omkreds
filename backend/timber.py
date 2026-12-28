"""
timber.py - Timber beam module (EN 1995-1-1)
Unit-aware with forallpeople. No manual conversions.

Closed-form and FEM/imported-action workflow:
- default: calculate M_Ed and V_Ed from wL^2/8 and wL/2
- optional: pass beam_results with imported M_Ed / V_Ed / delta values
"""

import forallpeople as si
si.environment('structural', top_level=True)
_cm = 10 * mm   # cm not in structural env — needed for cm³/cm⁴ display

JA, NEJ = "ja", "nej"

VARIGHED_DK = {
    "permanent": "permanent", "long": "lang", "medium": "middel",
    "short": "kort", "instant": "øjeblikkelig",
}


def _u(qty, unit=None, label="", dec=2):
    """
    Format a quantity in the unit the document should show it in.

    forallpeople chooses the unit itself, and not the same one from row to row:
    a 0.9 kN/m line load prints as "900.000 N/m" two rows above an f_m,d in
    MPa. In a statisk dokumentation the unit is part of the sentence, so it is
    chosen here rather than left to whatever the magnitude happens to be.
    """
    if unit is None:
        return str(qty)
    try:
        return f"{float(qty / unit):.{dec}f} {label}"
    except Exception:
        return str(qty)

from calc_core import S, T, N, TBL, CALC_ROW, MH, CheckContext, FIG
from timber_grades import (get_timber_grade, E_0_mean, K_DEF, gamma_M_dk,
                           BETA_N_MM_MIN, K_FI_BRAND, K_CR)

KMOD = {
    (1, "permanent"): 0.60, (1, "long"): 0.70, (1, "medium"): 0.80,
    (1, "short"): 0.90,     (1, "instant"): 1.10,
    (2, "permanent"): 0.60, (2, "long"): 0.70, (2, "medium"): 0.80,
    (2, "short"): 0.90,     (2, "instant"): 1.10,
    (3, "permanent"): 0.50, (3, "long"): 0.55, (3, "medium"): 0.65,
    (3, "short"): 0.70,     (3, "instant"): 0.90,
}


def timber_beam(
    label,
    span,
    g_k,
    q_k,
    b,
    h,
    timber_grade=None,
    f_mk=None,
    f_vk=None,
    E_0_05=None,
    G_0_05=None,
    service_class=1,
    load_duration="medium",
    load_duration_V=None,   # forskydningens varighed, når den har sin egen kombination
    gamma_M=None,           # None: DK NA efter materialet (1,35 / 1,30)
    K_FI=1.0,
    design_situation="persistent",   # "persistent" | "accidental"
    accidental_type="fire",          # "fire" | "other" — kun ved ulykke
    # Anvendelsesgrænsetilstand, EN 1995-1-1 §7.2
    check_deflection=True,
    psi_1=0.2,              # ψ₁ for den variable last (DK NA tabel A1.1)
    psi_2=0.0,              # ψ₂ for den variable last (DK NA tabel A1.1)
    w_c=None,               # opbygget pilhøjde
    limit_inst=400,         # w_inst ≤ L/limit_inst
    limit_net_fin=300,      # w_net,fin ≤ L/limit_net_fin
    beam_results=None,
    # Naar snitkraefterne er importeret fra en LASTKOMBINATION, er bjaelken
    # stadig et simpelt understoettet fag med en jaevnt fordelt last -- det er
    # netop saadan M_Ed = w*L^2/8 blev dannet. Saa gaelder 5wL^4/384EI ogsaa,
    # og nedboejningen kan eftervises.
    #
    # Fra en RAMMEBEREGNING gaelder den ikke: formen er ukendt. Derfor er det
    # et flag kalderen saetter og ikke noget, der gaettes af, om g_k er nul.
    udl_deflection=False,
    fire_design=None,
    l_ef=None,
    compression_edge_restrained=False,
    torsional_restraint_at_supports=True,
    support_length=None,
    bearing_force=None,
    f_c_90_k=None,
    k_c_90=None,
    support_material="solid_timber",
    load_near_support=False,
    end_distance=None,
    figure_path=None,
    figure_caption="",
):
    grade_key = None
    grade_data = None
    if timber_grade is not None:
        grade_key, grade_data = get_timber_grade(timber_grade)

    if f_mk is None and grade_data is not None:
        f_mk = grade_data["f_mk"]
    if f_mk is None:
        f_mk = 24 * MPa
    if f_vk is None and grade_data is not None:
        f_vk = grade_data["f_vk"]
    if f_vk is None:
        f_vk = 4.0 * MPa
    if E_0_05 is None and grade_data is not None:
        E_0_05 = grade_data["E_0_05"]
    if E_0_05 is None:
        E_0_05 = 7_400 * MPa
    if G_0_05 is None and grade_data is not None:
        G_0_05 = grade_data["G_0_05"]
    if G_0_05 is None:
        G_0_05 = E_0_05 / 16     # EN 1995-1-1 default assumption
    if f_c_90_k is None and grade_data is not None:
        f_c_90_k = grade_data["f_c_90_k"]
    if f_c_90_k is None:
        f_c_90_k = 2.5 * MPa
    if support_material == "solid_timber" and grade_data is not None:
        support_material = grade_data["support_material"]
    _mattype = grade_data["material_type"] if grade_data is not None else "solid_timber"
    _gamma_auto = gamma_M is None
    if gamma_M is None:
        gamma_M = gamma_M_dk(_mattype)

    # DS/EN 1990 DK NA:2024, anneks F punkt (10): "Ved undersoegelser af
    # ulykkesdimensioneringstilfaelde og seismiske dimensioneringstilfaelde
    # anvendes partialkoefficienten gamma_M = 1,0, medmindre andet er anfoert i
    # DS/EN 1992-DS/EN 1999 serien."
    #
    # load_combo regner E_d for ulykken rigtigt -- alle laster med 1,0 -- men
    # materialesiden fulgte ikke med. Foeres et ALS-resultat ind i en
    # eftervisning, blev der stadig regnet med gamma_M = 1,3.
    if design_situation == "accidental":
        _gamma_M_normal = gamma_M
        gamma_M = 1.0
        # EN 1995-1-1 tabel 3.1: en ulykkeslast er OEJEBLIKKELIG. Uden dette
        # blev k_mod taget fra den normale kombinations varighed, saa
        # baereevnen var for lav i den ene situation hvor traeet faktisk maa
        # regnes staerkere. Brand er undtagelsen og haandteres for sig: der
        # bruges k_mod,fi = 1,0 sammen med det reducerede tvaersnit
        # (EN 1995-1-2 pkt. 2.3), ikke den oejeblikkelige vaerdi.
        _varighed_normal = load_duration
        load_duration = "instant"

    # k_mod kan ikke vælges her endnu. I den lukkede form afhænger den af
    # hvilken lastkombination der viser sig at være dimensionsgivende, og det
    # afgøres længere nede. Med importerede snitkræfter er varigheden allerede
    # bestemt af den kombination, de kom fra.
    kmod = KMOD.get((service_class, load_duration), 0.80)
    cc = CheckContext()
    blocks = []

    _b_mm = int(round(b / mm))
    _h_mm = int(round(h / mm))
    blocks.append(MH(f"Træbjælke — {_b_mm}×{_h_mm} mm",
                     f"{label}  |  EN 1995-1-1", material="timber"))

    # ── Design parameters ─────────────────────────────────────────────────────
    blocks.append(S("Beregningsforudsætninger"))
    # The grade descriptions are written as headings ("Konstruktionstræ C24");
    # here the phrase sits mid-sentence.
    _materiale = grade_data["description"] if grade_data is not None else "Konstruktionstræ C24"
    _materiale = _materiale[:1].lower() + _materiale[1:]
    _varighed  = VARIGHED_DK.get(load_duration, load_duration)
    if beam_results is None:
        blocks.append(T(
            f"Simpelt understøttet bjælke i {_materiale}, spænd {_u(span, m, 'm')}. "
            f"Anvendelsesklasse {service_class}. Lasterne kombineres efter "
            f"DS/EN 1990 DK NA tabel A1.2(B+C), og den dimensionsgivende "
            f"kombination findes på w/k_mod — se nedenfor. γ_M = {gamma_M:.2f}."
        ))
    else:
        # The statisk system and the loads belong to the analysis the actions
        # came from. Repeating "simply supported, g_k = …" here described a
        # beam that was not the one being checked.
        blocks.append(T(
            f"Bjælke i {_materiale}, {_b_mm}×{_h_mm} mm. Snitkræfterne er hentet "
            f"fra rammeberegningen — statisk system og laster fremgår dér. "
            f"Anvendelsesklasse {service_class}, lastvarighed: {_varighed}. "
            f"k_mod = {kmod:.2f}, γ_M = {gamma_M:.2f}."
        ))

    if design_situation == "accidental":
        blocks.append(N(
            f"Ulykkesdimensioneringstilfælde. To ting ændrer sig på "
            f"materialesiden: γ_M sættes til 1,0 i stedet for "
            f"{_gamma_M_normal:.2f} (DS/EN 1990 DK NA:2024, anneks F punkt 10), "
            f"og lastvarigheden er øjeblikkelig i stedet for "
            f"{VARIGHED_DK.get(_varighed_normal, _varighed_normal)}, så k_mod "
            f"bliver {KMOD.get((service_class, 'instant'), 1.10):.2f} "
            f"(EN 1995-1-1 tabel 3.1). Lasterne er allerede reduceret med ψ i "
            f"lastkombinationen."))

    _params = [CALC_ROW("L", "spænd", _u(span, m, "m"))]
    if beam_results is None:
        # Only the closed-form path uses these; with imported actions they are
        # not what the check is run on.
        _params += [
            CALC_ROW("g_k", "karakteristisk egenlast",   _u(g_k, kN / m, "kN/m")),
            CALC_ROW("q_k", "karakteristisk variabel last", _u(q_k, kN / m, "kN/m")),
        ]
    _params += [
        CALC_ROW("b",        "bredde",                          _u(b, mm, "mm", 0)),
        CALC_ROW("h",        "højde",                           _u(h, mm, "mm", 0)),
        CALC_ROW("Styrkeklasse", "",                            grade_key if grade_key is not None else "manuelt indtastet"),
        CALC_ROW("f_m,k",    "kar. bøjningsstyrke",             _u(f_mk, MPa, "MPa", 1)),
        CALC_ROW("f_v,k",    "kar. forskydningsstyrke",         _u(f_vk, MPa, "MPa", 1)),
        CALC_ROW("E_0,05",   "5 %-fraktil elasticitetsmodul",   _u(E_0_05, MPa, "MPa", 0)),
        CALC_ROW("G_0,05",   "5 %-fraktil forskydningsmodul",   _u(G_0_05, MPa, "MPa", 0)),
        CALC_ROW("f_c,90,k", "kar. trykstyrke vinkelret på fibrene", _u(f_c_90_k, MPa, "MPa", 1)),
        CALC_ROW("γ_M",      ("partialkoefficient, DS/EN 1995-1-1 DK NA"
                              if _gamma_auto else "partialkoefficient"),
                 f"{gamma_M:.2f}"),
    ]
    if beam_results is not None:
        # Med importerede snitkraefter er varigheden bestemt af den kombination,
        # de kom fra, saa k_mod er kendt her.
        _params.insert(-1, CALC_ROW("k_mod", "modifikationsfaktor (tab. 3.1)",
                                    f"{kmod:.2f}"))
    blocks.extend(_params)

    # ── Loading ───────────────────────────────────────────────────────────────
    # w_Ed saettes kun i den lukkede form. Brandafsnittet nedenfor bruger den
    # til at udlede eta_fi, og skal kunne se at den ikke er der.
    w_Ed = None
    if beam_results is None:
        blocks.append(S("Laster — brudgrænsetilstand"))

        # DS/EN 1990 DK NA:2019 tabel A1.2(B+C):
        #   6.10a  1,2·K_FI·G_k                    (kun permanent last)
        #   6.10b  1,0·K_FI·G_k + 1,5·K_FI·Q_k
        #
        # Og så EN 1995-1-1 §2.2.3: for træ er den dimensionsgivende
        # kombination IKKE den med den største E_d, men den med det største
        # E_d/k_mod. 6.10a har kun permanent last og dermed k_mod = 0,60, hvor
        # 6.10b typisk er kortvarig med k_mod = 0,90. På et tungt tag med let
        # sne vinder 6.10a, selv om lasten er mindre.
        #
        # Modulet regnede før 1,35·g + 1,5·q med den varighed brugeren valgte:
        # en faktor der ikke findes i DK NA, ganget på én kombination der ikke
        # nødvendigvis er den dimensionsgivende. På 2,5 / 0,2 kN/m gav det et
        # snit 18 % under det rigtige — i den forkerte retning.
        if design_situation == "accidental":
            # 6.11a/b, DK NA tabel A1.3: ingen partialkoefficienter og intet
            # K_FI -- alt regnes med 1,0 -- og den variable last reduceres med
            # ψ₁ ved brand og ψ₂ ved øvrig ulykke. Uden dette regnede den
            # lukkede form videre på 6.10a/6.10b, altså den vedvarende
            # situations laster med ulykkens materialefaktorer. To situationer
            # blandet i én eftervisning.
            _psi = psi_1 if accidental_type == "fire" else psi_2
            _navn = "6.11a/b — brand" if accidental_type == "fire" \
                    else "6.11a/b — øvrig ulykke"
            _sym = "ψ₁" if accidental_type == "fire" else "ψ₂"
            _kandidater = [
                (_navn, f"= g_k + {_sym}·q_k", g_k + _psi * q_k, "instant"),
            ]
        else:
            _kandidater = [
                ("6.10a", "= 1,2·K_FI·g_k", 1.2 * K_FI * g_k, "permanent"),
                ("6.10b", "= 1,0·K_FI·g_k + 1,5·K_FI·q_k",
                 1.0 * K_FI * g_k + 1.5 * K_FI * q_k, load_duration),
            ]

        _vurderet = []
        for navn, formel, w, dur in _kandidater:
            k = KMOD.get((service_class, dur), 0.80)
            _vurderet.append({"navn": navn, "formel": formel, "w": w,
                              "dur": dur, "kmod": k, "styrende": w / k})

        _gov = max(_vurderet, key=lambda c: c["styrende"])
        w_Ed = _gov["w"]
        kmod = _gov["kmod"]
        load_duration = _gov["dur"]

        M_Ed = (w_Ed * span**2) / 8
        V_Ed = (w_Ed * span) / 2

        # k_mod og w/k_mod hører til i formelkolonnen: resultatkolonnen er
        # 36 mm bred, og tre tal i den vælter ned over tre linjer.
        for c in _vurderet:
            blocks.append(CALC_ROW(
                c["navn"],
                f"{c['formel']}   →   k_mod = {c['kmod']:.2f}"
                f"   →   w/k_mod = {float(c['w'] / (kN / m)) / c['kmod']:.3f}",
                _u(c["w"], kN / m, "kN/m")))

        if len(_vurderet) > 1:
            blocks.append(N(
                f"Dimensionsgivende: {_gov['navn']} med lastvarighed "
                f"{VARIGHED_DK.get(_gov['dur'], _gov['dur'])} og k_mod = "
                f"{_gov['kmod']:.2f}. For træ afgøres det af det største "
                "w/k_mod og ikke af den største last (EN 1995-1-1 §2.2.3), "
                "fordi k_mod følger lastens varighed."))
        else:
            blocks.append(N(
                f"Ulykkessituationen har én kombination, {_gov['navn']}, med "
                f"lastvarighed {VARIGHED_DK.get(_gov['dur'], _gov['dur'])} og "
                f"k_mod = {_gov['kmod']:.2f}. Der er ikke to at vælge imellem "
                "som i brudgrænsetilstanden."))

        blocks.extend([
            CALC_ROW("w_Ed", f"= {_gov['navn']}",      _u(w_Ed, kN / m, "kN/m")),
            CALC_ROW("M_Ed", "= w_Ed·L²/8",            _u(M_Ed, kN * m, "kNm")),
            CALC_ROW("V_Ed", "= w_Ed·L/2",             _u(V_Ed, kN, "kN")),
        ])
        blocks.append(N("Snitkræfter beregnet i lukket form: simpelt understøttet "
                        "bjælke med jævnt fordelt last over hele spændet."))

    else:
        blocks.append(S("Snitkræfter fra rammeberegningen"))
        source    = beam_results.get("source", "Beam analysis")
        case_name = beam_results.get("case_name", "")
        if case_name:
            blocks.append(T(f"Moment og forskydning er hentet fra {source}: {case_name}."))
        else:
            blocks.append(T(f"Moment og forskydning er hentet fra {source}."))

        M_Ed = beam_results["M_Ed"]
        V_Ed = beam_results["V_Ed"]

        blocks.extend([
            CALC_ROW("M_Ed", "dimensionsgivende moment (importeret)",     _u(M_Ed, kN * m, "kNm")),
            CALC_ROW("V_Ed", "dimensionsgivende forskydning (importeret)", _u(V_Ed, kN, "kN")),
        ])

        delta_max = beam_results.get("delta_max")
        if delta_max is not None:
            blocks.append(CALC_ROW("δ_max", "største nedbøjning (importeret)", _u(delta_max, mm, "mm", 1)))

        x_M = beam_results.get("x_M_Ed")
        x_V = beam_results.get("x_V_Ed")
        loc_parts = []
        if x_M is not None:
            loc_parts.append(f"|M| er størst ved x = {_u(x_M, m, 'm')}")
        if x_V is not None:
            loc_parts.append(f"|V| er størst ved x = {_u(x_V, m, 'm')}")
        if loc_parts:
            blocks.append(N(" ; ".join(loc_parts)))

    if figure_path:
        blocks.append(S("Snitkraftkurver"))
        blocks.append(FIG(figure_path, figure_caption or "Moment, forskydning og deformation fra rammeberegningen."))

    # ── Bending resistance ────────────────────────────────────────────────────
    blocks.append(S("Bøjning — EN 1995-1-1 pkt. 6.1.6"))

    # W_y, A, f_m,d og f_v,d kommer fra udnyttelse.kapaciteter_af, saa
    # udnyttelseskurven langs stangen regner med praecis de samme tal som
    # denne eftervisning. Stod formlerne to steder, kunne de kun holdes sammen
    # af en test, der laeste trykte, afrundede tal -- og den kunne ikke komme
    # taettere end 0,3 %.
    from udnyttelse import kapaciteter_af
    _kap = kapaciteter_af(b, h, f_mk, f_vk, kmod, gamma_M)

    W_y    = _kap['W_y']
    f_md   = _kap['f_md']
    sigma_md = M_Ed / W_y

    blocks.extend([
        CALC_ROW("W_y",    "= b·h²/6",            f"{float(W_y / _cm**3):.1f} cm³"),
        CALC_ROW("f_m,d",  "= k_mod·f_m,k / γ_M", _u(f_md, MPa, "MPa")),
        CALC_ROW("σ_m,d",  "= M_Ed / W_y",         _u(sigma_md, MPa, "MPa")),
    ])
    blocks.append(cc.check("Bøjning: σ_m,d / f_m,d", sigma_md, f_md))

    # ── Lateral buckling (kipning) ────────────────────────────────────────────
    blocks.append(S("Kipning — EN 1995-1-1 pkt. 6.3.3"))

    if compression_edge_restrained and torsional_restraint_at_supports:
        k_crit = 1.0
        blocks.append(N(
            "Trykzonen er fastholdt i hele bjælkens længde, og vridning er "
            "forhindret ved understøtningerne. k_crit = 1,0 — kipning kan ses bort fra."
        ))
    else:
        if l_ef is None:
            l_ef = 0.9 * span + 2 * h
            blocks.append(N(
                "Ingen effektiv kiplængde er angivet. Der regnes med "
                "l_ef = 0,9·L + 2h for en simpelt understøttet bjælke med jævnt "
                "fordelt last (EN 1995-1-1 tabel 6.1)."
            ))
        else:
            blocks.append(N(f"Effektiv kiplængde: l_ef = {_u(l_ef, m, 'm')}."))

        # Section constants for a solid rectangular cross-section
        # I_z  = h·b³/12  (2nd moment of area about weak axis)
        # I_T  = h·b³/3   (Saint-Venant torsion constant, h >> b approximation
        #                   — consistent with the EN 1995-1-1 derivation of the 0.78 formula)
        I_z_ltb = h * b**3 / 12
        I_T_ltb = h * b**3 / 3

        from math import pi as _pi
        M_crit       = _pi * (E_0_05 * I_z_ltb * G_0_05 * I_T_ltb) ** 0.5 / l_ef
        sigma_m_crit = M_crit / W_y          # W_y = b·h²/6 already computed above
        lambda_rel_m = float(f_mk / sigma_m_crit) ** 0.5

        blocks.extend([
            CALC_ROW("l_ef",      "effektiv kiplængde",                       _u(l_ef, m, "m")),
            CALC_ROW("I_z",       "= h·b³/12  [inertimoment om svag akse]",  f"{float(I_z_ltb / _cm**4):.2f} cm⁴"),
            CALC_ROW("I_T",       "= h·b³/3   [vridningskonstant, rektangel]", f"{float(I_T_ltb / _cm**4):.2f} cm⁴"),
            CALC_ROW("M_crit",    "= π·√(E_0,05·I_z·G_0,05·I_T) / l_ef",   _u(M_crit, kN * m, "kNm")),
            CALC_ROW("σ_m,crit",  "= M_crit / W_y",                          _u(sigma_m_crit, MPa, "MPa", 1)),
            CALC_ROW("λ_rel,m",   "= √(f_m,k / σ_m,crit)",                f"{lambda_rel_m:.3f}"),
        ])

        if lambda_rel_m <= 0.75:
            k_crit = 1.0
            blocks.append(CALC_ROW("k_crit", "= 1.0  (λ_rel,m ≤ 0.75)", f"{k_crit:.3f}"))
        elif lambda_rel_m <= 1.4:
            k_crit = 1.56 - 0.75 * lambda_rel_m
            blocks.append(CALC_ROW("k_crit", "= 1.56 − 0.75·λ_rel,m", f"{k_crit:.3f}"))
        else:
            k_crit = 1.0 / lambda_rel_m**2
            blocks.append(CALC_ROW("k_crit", "= 1 / λ_rel,m²", f"{k_crit:.3f}"))

    blocks.append(cc.check("Kipning: σ_m,d / (k_crit·f_m,d)", sigma_md, k_crit * f_md))

    # ── Shear resistance ──────────────────────────────────────────────────────
    blocks.append(S("Forskydning — EN 1995-1-1 pkt. 6.1.7"))

    A_v   = _kap['A_v']
    # Forskydning og moment kan komme fra hver sin kombination og dermed have
    # hver sin lastvarighed (EN 1995-1-1 §2.2.3).
    kmod_V = kmod
    if load_duration_V and beam_results is not None and design_situation != "accidental":
        kmod_V = KMOD.get((service_class, load_duration_V), kmod)
    f_vd  = kapaciteter_af(b, h, f_mk, f_vk, kmod_V, gamma_M)['f_vd']
    tau_d = (1.5 * V_Ed) / A_v

    blocks.extend([
        CALC_ROW("k_cr",  "revnefaktor, §6.1.7(2)", f"{_kap['k_cr']:.2f}"),
        CALC_ROW("b_ef",  "= k_cr·b",               _u(_kap['k_cr'] * b, mm, "mm", 1)),
        *([CALC_ROW("k_mod", "for forskydningens kombination ("
                    f"{VARIGHED_DK.get(load_duration_V, load_duration_V)} varighed)",
                    f"{kmod_V:.2f}")] if kmod_V != kmod else []),
        CALC_ROW("f_v,d", "= k_mod·f_v,k / γ_M",    _u(f_vd, MPa, "MPa")),
        CALC_ROW("τ_d",   "= 1,5·V_Ed / (b_ef·h)",  _u(tau_d, MPa, "MPa")),
    ])
    blocks.append(cc.check("Forskydning: τ_d / f_v,d", tau_d, f_vd))

    # ── Vederlag — tryk vinkelret på fibrene ─────────────────────────────────
    # EN 1995-1-1 §6.1.5 (A1:2008): σ_c,90,d ≤ k_c,90·f_c,90,d med
    # σ_c,90,d = F_c,90,d / A_ef. A_ef regnes med en effektiv længde, der er
    # 30 mm længere end vederlaget ind mod faget, og op til 30 mm mod enden,
    # hvis træet går så langt ud over understøtningen.
    if support_length is not None:
        blocks.append(S("Vederlag — EN 1995-1-1 §6.1.5"))

        if bearing_force is None:
            bearing_force = V_Ed
            _kraft_txt = "reaktionen, lig med V_Ed ved en simpelt understøttet bjælke"
        else:
            _kraft_txt = "angivet vederlagskraft"

        _a = end_distance if end_distance is not None else 0 * mm
        _mod_ende = min(float(_a / mm), 30.0) * mm
        l_ef = support_length + 30 * mm + _mod_ende

        _mat_dk = {"glulam": "limtræ", "solid_timber": "konstruktionstræ"}.get(
            support_material, support_material)
        if k_c_90 is not None:
            _kc_txt = "angivet"
        elif load_near_support:
            k_c_90 = 1.0
            _kc_txt = "last tæt ved understøtningen"
        elif float(support_length / mm) > 400:
            k_c_90 = 1.0
            _kc_txt = "vederlag over 400 mm"
        else:
            # Diskret understøtning med l₁ ≥ 2h -- en bjælkeende på en væg
            # eller en søjle.
            k_c_90 = 1.75 if support_material == "glulam" else 1.5
            _kc_txt = f"punktvis understøttet {_mat_dk}, l ≤ 400 mm"

        f_c_90_d     = kmod_V * f_c_90_k / gamma_M
        A_ef         = b * l_ef
        sigma_c_90_d = bearing_force / A_ef

        blocks.extend([
            CALC_ROW("F_c,90,d",  _kraft_txt,                        _u(bearing_force, kN, "kN")),
            CALC_ROW("l",         "vederlagslængde",                 _u(support_length, mm, "mm", 0)),
            CALC_ROW("a",         "træets udhæng forbi understøtningen", _u(_a, mm, "mm", 0)),
            CALC_ROW("l_ef",      "= l + 30 mm + min(a; 30 mm)",     _u(l_ef, mm, "mm", 0)),
            CALC_ROW("A_ef",      "= b·l_ef",                        f"{float(A_ef / _cm**2):.1f} cm²"),
            CALC_ROW("σ_c,90,d",  "= F_c,90,d / A_ef",               _u(sigma_c_90_d, MPa, "MPa")),
            CALC_ROW("f_c,90,d",  "= k_mod·f_c,90,k / γ_M",          _u(f_c_90_d, MPa, "MPa")),
            CALC_ROW("k_c,90",    _kc_txt,                           f"{k_c_90:.2f}"),
        ])
        blocks.append(cc.check("Vederlag: σ_c,90,d / (k_c,90·f_c,90,d)",
                               sigma_c_90_d, k_c_90 * f_c_90_d))

    # ── Nedbøjning ────────────────────────────────────────────────────────────
    # EN 1995-1-1 §7.2 med krybningen efter §2.2.3(5). Den er tit
    # dimensionsgivende for en træbjælke, og den manglede helt indtil nu.
    if check_deflection and (beam_results is None or udl_deflection):
        blocks.append(S("Nedbøjning — EN 1995-1-1 §7.2"))

        E_mean, _forhold, _kilde = E_0_mean(grade_key) if grade_key else (
            E_0_05 / 0.67, 0.67, "EN 338 §5, nåletræ (antaget)")
        k_def = K_DEF.get(service_class, 0.80)
        I_y = b * h**3 / 12

        # Karakteristisk kombination: lasterne står som de er, uden
        # partialkoefficienter (EN 1990 §6.5.3).
        w_inst_G = 5 * g_k * span**4 / (384 * E_mean * I_y)
        w_inst_Q = 5 * q_k * span**4 / (384 * E_mean * I_y)
        w_inst   = w_inst_G + w_inst_Q

        # §2.2.3(5): den permanente del kryber fuldt, den variable kun med sin
        # kvasi-permanente andel.
        w_fin_G = w_inst_G * (1 + k_def)
        w_fin_Q = w_inst_Q * (1 + psi_2 * k_def)
        w_fin   = w_fin_G + w_fin_Q
        _w_c    = w_c if w_c is not None else 0 * mm
        w_net   = w_fin - _w_c

        blocks.append(T(
            f"Nedbøjningen regnes med middelværdien af elasticitetsmodulet, "
            f"ikke 5 %-fraktilen. E_0,mean er udledt af {_kilde} og bliver "
            f"{_u(E_mean, MPa, 'MPa', 0)}."))
        blocks.extend([
            CALC_ROW("E_0,mean", f"= E_0,05 / {_forhold:.2f}", _u(E_mean, MPa, "MPa", 0)),
            CALC_ROW("I_y",      "= b·h³/12", f"{float(I_y / _cm**4):.0f} cm⁴"),
            CALC_ROW("k_def",    f"anvendelsesklasse {service_class} (tabel 3.2)",
                     f"{k_def:.2f}"),
            CALC_ROW("ψ₂",       "for den variable last (DK NA tabel A1.1)",
                     f"{psi_2:.2f}"),
        ])
        blocks.append(S("Øjeblikkelig nedbøjning"))
        blocks.extend([
            CALC_ROW("w_inst,G", "= 5·g_k·L⁴ / (384·E_0,mean·I_y)", _u(w_inst_G, mm, "mm", 1)),
            CALC_ROW("w_inst,Q", "= 5·q_k·L⁴ / (384·E_0,mean·I_y)", _u(w_inst_Q, mm, "mm", 1)),
            CALC_ROW("w_inst",   "= w_inst,G + w_inst,Q",           _u(w_inst, mm, "mm", 1)),
        ])
        blocks.append(S("Slutnedbøjning med krybning — §2.2.3(5)"))
        blocks.extend([
            CALC_ROW("w_fin,G",   "= w_inst,G·(1 + k_def)",         _u(w_fin_G, mm, "mm", 1)),
            CALC_ROW("w_fin,Q",   "= w_inst,Q·(1 + ψ₂·k_def)",      _u(w_fin_Q, mm, "mm", 1)),
            CALC_ROW("w_fin",     "= w_fin,G + w_fin,Q",            _u(w_fin, mm, "mm", 1)),
        ])
        if w_c is not None:
            blocks.append(CALC_ROW("w_c", "opbygget pilhøjde", _u(_w_c, mm, "mm", 1)))
        blocks.append(CALC_ROW("w_net,fin", "= w_fin − w_c", _u(w_net, mm, "mm", 1)))

        gr_inst = span / limit_inst
        gr_net  = span / limit_net_fin
        blocks.extend([
            CALC_ROW(f"L/{limit_inst}", "grænse for w_inst",     _u(gr_inst, mm, "mm", 1)),
            CALC_ROW(f"L/{limit_net_fin}", "grænse for w_net,fin", _u(gr_net, mm, "mm", 1)),
        ])
        blocks.append(cc.check(f"Nedbøjning: w_inst / (L/{limit_inst})", w_inst, gr_inst))
        blocks.append(cc.check(f"Nedbøjning: w_net,fin / (L/{limit_net_fin})", w_net, gr_net))
        blocks.append(N(
            "Grænserne er et valg. EN 1995-1-1 tabel 7.2 angiver L/300 til "
            "L/500 for w_inst og L/250 til L/350 for w_net,fin for en bjælke "
            "på to understøtninger; skærp eller lemp efter det nationale "
            "anneks og aftalen med bygherren."))

    elif check_deflection and beam_results is not None:
        blocks.append(S("Nedbøjning — EN 1995-1-1 §7.2"))
        _d = beam_results.get("delta_max")
        if _d is not None:
            blocks.append(CALC_ROW("δ_max", "øjeblikkelig, fra rammeberegningen",
                                   _u(_d, mm, "mm", 1)))
        blocks.append(N(
            "Snitkræfterne er importeret fra en rammeberegning, hvor formen af "
            "nedbøjningen ikke er givet af et enkelt fag, og krybningen efter "
            "§2.2.3(5) kræver desuden at den permanente og den variable del "
            "holdes hver for sig. w_fin og w_net,fin er derfor ikke eftervist "
            "her. Kommer lasten fra en lastkombination i stedet, følger "
            "opdelingen med, og nedbøjningen eftervises."))

    # ── Fire design ───────────────────────────────────────────────────────────
    if fire_design:
        blocks.append(S("Brand — EN 1995-1-2"))

        t_fire         = fire_design["t_fire"]
        beta_n         = fire_design.get("beta_n") or BETA_N_MM_MIN.get(_mattype, 0.8) * mm
        k_fi           = fire_design.get("k_fi") or K_FI_BRAND.get(_mattype, 1.25)
        d0             = fire_design.get("d0", 7 * mm)
        k0             = fire_design.get("k0", 1.0)
        gamma_M_fi     = fire_design.get("gamma_M_fi", 1.0)
        kmod_fi        = fire_design.get("kmod_fi", 1.0)
        exposed_sides  = int(fire_design.get("exposed_sides", 2))
        exposed_bottom = bool(fire_design.get("exposed_bottom", True))
        exposed_top    = bool(fire_design.get("exposed_top", False))

        M_Ed_fi = fire_design.get("M_Ed")
        V_Ed_fi = fire_design.get("V_Ed")
        eta_fi  = fire_design.get("eta_fi")

        if eta_fi is not None:
            if M_Ed_fi is None:
                M_Ed_fi = eta_fi * M_Ed
            if V_Ed_fi is None:
                V_Ed_fi = eta_fi * V_Ed

        if eta_fi is None and M_Ed_fi is None and w_Ed is not None:
            # η_fi er forholdet mellem lastvirkningen i brand og i
            # brudgrænsetilstanden (EN 1995-1-2 §2.4.2). Brandkombinationen er
            # G + A_d + ψ₁·Q₁ (DK NA tabel A1.3), og A_d er nul her: branden
            # virker gennem det reducerede tværsnit, ikke som en ydre last.
            # Så η_fi = (g_k + ψ₁·q_k) / w_Ed, og det kan udledes frem for at
            # blive tastet.
            _w_fi   = g_k + psi_1 * q_k
            eta_fi  = float(_w_fi / w_Ed)
            M_Ed_fi = eta_fi * M_Ed
            V_Ed_fi = eta_fi * V_Ed
            blocks.append(N(
                f"η_fi er udledt af lasterne: (g_k + ψ₁·q_k) / w_Ed = "
                f"({_u(g_k, kN / m, 'kN/m')} + {psi_1:.2f}·{_u(q_k, kN / m, 'kN/m')}) / "
                f"{_u(w_Ed, kN / m, 'kN/m')} = {eta_fi:.3f}. Brandkombinationen er "
                f"G + A_d + ψ₁·Q₁ (DK NA tabel A1.3), og A_d er nul: branden "
                f"virker gennem det reducerede tværsnit, ikke som en ydre last."))

        if eta_fi is None and M_Ed_fi is None:
            # Kommer snitkræfterne udefra, er der ingen opdeling i permanent og
            # variabel at udlede η_fi af. Før stoppede beregningen her med en
            # fejlmeddelelse, hvilket er en blindgyde for den der bare vil have
            # sit brandafsnit. Regn i stedet med den fulde last og sig det.
            eta_fi  = 1.0
            M_Ed_fi = M_Ed
            V_Ed_fi = V_Ed
            blocks.append(N(
                "η_fi kan ikke udledes her: snitkræfterne er hentet udefra, så "
                "opdelingen i permanent og variabel last følger ikke med. Der "
                "regnes med den fulde last i brandsituationen (η_fi = 1,0), "
                "hvilket er på den sikre side. Brandkombinationen "
                "G + A_d + ψ₁·Q₁ (DK NA tabel A1.3) giver typisk 0,5 til 0,7 — "
                "angiv η_fi, hvis den er regnet."))

        if M_Ed_fi is None or V_Ed_fi is None:
            raise ValueError("fire_design kræver M_Ed og V_Ed, eller eta_fi at udlede dem af.")

        blocks.append(T(
            f"Reduceret tværsnitsmetode. Brandvarighed = {t_fire}. "
            f"Brandpåvirkede sider = {exposed_sides}, underside = "
            f"{JA if exposed_bottom else NEJ}, overside = "
            f"{JA if exposed_top else NEJ}."
        ))
        blocks.extend([
            CALC_ROW("t_fi",      "brandvarighed",                          str(t_fire)),
            CALC_ROW("β_n",       "nominel indbrændingshastighed",          _u(beta_n, mm, "mm", 2)),
            CALC_ROW("d_0",       "nulstyrkelag",                           _u(d0, mm, "mm", 0)),
            CALC_ROW("M_Ed,fi",   "dimensionsgivende moment ved brand",     _u(M_Ed_fi, kN * m, "kNm")),
            CALC_ROW("V_Ed,fi",   "dimensionsgivende forskydning ved brand", _u(V_Ed_fi, kN, "kN")),
            CALC_ROW("k_mod,fi",  "k_mod ved brand",                        f"{kmod_fi:.2f}"),
            CALC_ROW("γ_M,fi",    "partialkoefficient ved brand",           f"{gamma_M_fi:.2f}"),
        ])

        d_char_n = beta_n * t_fire + k0 * d0
        b_fi     = b - exposed_sides * d_char_n
        h_fi     = h - int(exposed_bottom) * d_char_n - int(exposed_top) * d_char_n

        # Bliver der ingenting tilbage, er der ikke en eftervisning at lave.
        # Uden dette gav et 45 mm spaer paa to sider i 30 minutter b_fi =
        # -11 mm, et negativt modstandsmoment og et forhold paa -0,971, der
        # blev trykt som OK.
        if float(b_fi / mm) <= 0 or float(h_fi / mm) <= 0:
            blocks.append(N(
                f"Tværsnittet brænder igennem: d_char,n = "
                f"{_u(d_char_n, mm, 'mm', 1)} på hver brandpåvirket side giver "
                f"b_fi = {_u(b_fi, mm, 'mm', 1)} og h_fi = {_u(h_fi, mm, 'mm', 1)}. "
                f"Der er intet resttværsnit at eftervise. Enten skal "
                f"tværsnittet være større, eller også skal brændbarheden "
                f"begrænses af en beklædning — et spær bag et gipsloft er "
                f"ikke brandpåvirket på undersiden."))
            blocks.append(cc.check_bool(
                "Brand: resttværsnit", False,
                fail_text="tværsnittet er brændt igennem"))
            return blocks
        A_fi     = b_fi * h_fi
        W_y_fi   = (b_fi * h_fi**2) / 6
        # f_20 = k_fi·f_k: styrken ved brand regnes med 20 %-fraktilen
        # (EN 1995-1-2 lign. 2.1 og tabel 2.1).
        f_md_fi  = kmod_fi * k_fi * f_mk / gamma_M_fi
        f_vd_fi  = kmod_fi * k_fi * f_vk / gamma_M_fi
        sigma_m_d_fi = M_Ed_fi / W_y_fi
        tau_d_fi     = (1.5 * V_Ed_fi) / (K_CR * A_fi)

        blocks.extend([
            CALC_ROW("d_char,n",   "= β_n·t_fi + k_0·d_0",           _u(d_char_n, mm, "mm", 1)),
            CALC_ROW("b_fi",       "= b − sider·d_char,n",           _u(b_fi, mm, "mm", 1)),
            CALC_ROW("h_fi",       "= h − (under+over)·d_char,n",    _u(h_fi, mm, "mm", 1)),
            CALC_ROW("A_fi",       "= b_fi·h_fi",                     f"{float(A_fi / _cm**2):.1f} cm²"),
            CALC_ROW("W_y,fi",     "= b_fi·h_fi²/6",                  f"{float(W_y_fi / _cm**3):.1f} cm³"),
            CALC_ROW("k_fi",       "20 %-fraktil, EN 1995-1-2 tabel 2.1", f"{k_fi:.2f}"),
            CALC_ROW("f_m,d,fi",   "= k_mod,fi·k_fi·f_m,k / γ_M,fi", _u(f_md_fi, MPa, "MPa")),
            CALC_ROW("f_v,d,fi",   "= k_mod,fi·k_fi·f_v,k / γ_M,fi", _u(f_vd_fi, MPa, "MPa")),
            CALC_ROW("σ_m,d,fi",   "= M_Ed,fi / W_y,fi",              _u(sigma_m_d_fi, MPa, "MPa")),
            CALC_ROW("τ_d,fi",     "= 1,5·V_Ed,fi / (k_cr·A_fi)",     _u(tau_d_fi, MPa, "MPa")),
        ])

        blocks.append(N(
            "Reduceret tværsnitsmetode (EN 1995-1-2 pkt. 4.2.2). Snitkræfterne "
            "stammer fra brandlastkombinationen. Er η_fi angivet, skaleres "
            "snitkræfterne ved normal temperatur til M_Ed,fi og V_Ed,fi."
        ))
        blocks.append(cc.check("Brand bøjning: σ_m,d,fi / f_m,d,fi", sigma_m_d_fi, f_md_fi))
        blocks.append(cc.check("Brand forskydning: τ_d,fi / f_v,d,fi", tau_d_fi, f_vd_fi))

    return blocks
