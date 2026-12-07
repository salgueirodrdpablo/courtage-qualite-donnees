"""
dedoublonner_splink.py — Dédoublonnage PROBABILISTE des comptes (Splink,
modèle de Fellegi-Sunter). Tout tourne en local (DuckDB) : aucune donnée
ne quitte le poste.

LECTURE SEULE côté Salesforce et côté données sources : le script lit
courtage.db, écrit deux tables de résultats et des fichiers de revue.
Il ne FUSIONNE RIEN. Une fusion reste une décision humaine, manuelle.

    python scripts/ml/dedoublonner_splink.py                 vraie base
    python scripts/ml/dedoublonner_splink.py --fictif        base fictive
    python scripts/ml/dedoublonner_splink.py --evaluer reports/splink/revue_….xlsx

Étapes (voir le cours du 02.11 dans Notion) :
    1. Préparation : normalisation, fausses valeurs remplacées par vide
    2. Réglage : comparaisons (niveaux) et règles de blocage
    3. Entraînement : λ par règles sûres, u par tirage, m par EM
    4. Prédiction, puis grappes au seuil de 0,99
    5. Évaluation : comparaison avec Q07, échantillon à juger, graphiques

Produit :
    courtage.db  staging_doublons_probables   une ligne par paire, sans nom
                 staging_doublons_grappes     Id → grappe (seuil 0,99)
    models/splink_comptes.json                paramètres appris (m, u, λ) :
                                              des probabilités, aucune donnée
    reports/splink/  revue_doublons_<h>.xlsx  NOMS DE CLIENTS : hors Git
                     parametres.html, poids.html   graphiques du modèle
                     cascade_<h>.html         explication de paires : NOMS

Zones de décision (à ajuster après la revue d'un échantillon) :
    ≥ 0,99   1. Quasi certain     liste « à fusionner », après contrôle
    0,80 …   2. À vérifier        revue humaine
    0,20 …   3. Peu probable      gardé pour l'échantillon d'évaluation
"""

import argparse
import re
import sqlite3
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "scripts"))

SEUIL_CERTAIN = 0.99
SEUIL_VERIFIER = 0.80
SEUIL_MIN = 0.20
GRAINE = 42

# Mots qui ne distinguent personne : particules et formes juridiques
MOTS_IGNORES = {"de", "du", "des", "la", "le", "les", "di", "da", "dos", "del",
                "della", "von", "van", "der", "den", "et", "y", "sa", "sarl",
                "ag", "gmbh", "sas", "ltd", "cie", "co"}
FAUSSES_NAISSANCES = {"1900-01-01", "1901-01-01", "1970-01-01"}


# ═══════════════════════════════════════════════════════════════════════
#  1. Préparation
# ═══════════════════════════════════════════════════════════════════════

def sans_accents(t):
    t = unicodedata.normalize("NFKD", str(t))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def mots_du_nom(nom):
    if nom is None or pd.isna(nom):
        return []
    mots = re.split(r"[^a-z0-9]+", sans_accents(nom))
    return sorted({m for m in mots if m and m not in MOTS_IGNORES})


def naissance_valide(v):
    """Date AAAA-MM-JJ plausible, sinon vide (fausse valeur ou erreur)."""
    if v is None or pd.isna(v):
        return None
    v = str(v).strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) or v in FAUSSES_NAISSANCES:
        return None
    if not 1900 < int(v[:4]) <= date.today().year:
        return None
    return v


def telephone_normalise(v):
    """+41 79 123 45 67, 0791234567, 0041… → 41791234567 ; sinon vide."""
    if v is None or pd.isna(v):
        return None
    c = re.sub(r"\D", "", str(v))
    if c.startswith("00"):
        c = c[2:]
    elif c.startswith("0"):
        c = "41" + c[1:]
    if len(c) < 9 or len(set(c[2:])) <= 1:      # trop court, ou 0000000
        return None
    return c


def mail_normalise(v):
    if v is None or pd.isna(v):
        return None
    v = str(v).strip().lower()
    return v if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v) else None


def preparer(conn):
    # Prénom et nom en champs séparés (FirstName / LastName des comptes
    # personnes) s'ils sont extraits : ils permettent de distinguer
    # « même prénom, autre nom » (mariage) de « même nom, autre prénom »
    # (famille). Sans eux, le modèle se rabat sur le nom complet.
    vues = {r[1] for r in conn.execute("PRAGMA table_info(v_compte_reel)")}
    separes = {"FirstName", "LastName"} <= vues
    champs_nom = "FirstName, LastName," if separes else \
        "NULL AS FirstName, NULL AS LastName,"
    a = pd.read_sql(f"""
        SELECT Id, Name, IsPersonAccount, PersonBirthdate, {champs_nom}
               PersonEmail, Business_Email__c, Adresse_e_mail_secondaire__c,
               BillingPostalCode, PersonMailingPostalCode,
               PersonMobilePhone, Phone, Telephone_Mobile_2__c, PersonHomePhone
        FROM v_compte_reel
    """, conn)

    def premier(df, colonnes, f):
        res = pd.Series([None] * len(df), index=df.index, dtype=object)
        for c in colonnes:
            v = df[c].map(f)
            res = res.where(res.notna(), v)
        return res

    mots = a["Name"].map(mots_du_nom)
    d = pd.DataFrame({
        "unique_id": a["Id"],
        "nom_mots": mots,
        "nom_tri": mots.map(lambda m: " ".join(m) if m else None),
        "type_compte": a["IsPersonAccount"].astype(str).str.lower()
                       .isin(["1", "true", "1.0"]).map({True: "Personne",
                                                        False: "Entreprise"}),
        "naissance": a["PersonBirthdate"].map(naissance_valide),
        "mail": premier(a, ["PersonEmail", "Business_Email__c",
                            "Adresse_e_mail_secondaire__c"], mail_normalise),
        "tel": premier(a, ["PersonMobilePhone", "Phone",
                           "Telephone_Mobile_2__c", "PersonHomePhone"],
                       telephone_normalise),
        "npa": premier(a, ["BillingPostalCode", "PersonMailingPostalCode"],
                       lambda v: str(v).strip()[:4]
                       if v is not None and not pd.isna(v)
                       and re.fullmatch(r"\d{4}", str(v).strip()[:4]) else None),
    })
    def joint(v):
        m = mots_du_nom(v)
        return " ".join(m) if m else None
    personne = d["type_compte"] == "Personne"
    d["prenom"] = a["FirstName"].map(joint).where(personne, None)
    d["nom_famille"] = a["LastName"].map(joint).where(personne, None)
    # Prénom vide et tout le nom dans LastName : structure inconnue
    d.loc[d["prenom"].isna(), "nom_famille"] = None
    d["prenom_mots"] = d["prenom"].map(
        lambda p: p.split() if isinstance(p, str) and p else None)
    d["mail_utilisateur"] = d["mail"].map(
        lambda m: m.split("@")[0] if m else None)
    d["nom_tri"] = d["nom_tri"].where(d["nom_mots"].map(len) > 0, None)
    d["nom_mots"] = d["nom_mots"].map(lambda m: m if m else None)
    return d, a[["Id", "Name"]]


# ═══════════════════════════════════════════════════════════════════════
#  2. Réglage : comparaisons et blocage
# ═══════════════════════════════════════════════════════════════════════

# Connaissance métier injectée dans le modèle : la part des VRAIS doublons
# dont l'e-mail, le téléphone ou le NPA DIFFÈRE (changement d'adresse, de
# numéro, déménagement). Fixée plutôt qu'apprise : quand les données ne
# contiennent presque aucun cas, l'EM pousse cette probabilité vers 0, ce
# qui rendrait une simple adresse différente éliminatoire — et peut faire
# échouer l'entraînement (valeur trop petite pour être représentée).
CHANGE_DE_VIE = {
    "mail": dict(m_probability=0.10, fix_m_probability=True,
                 label_for_charts="différent"),
    "tel":  dict(m_probability=0.15, fix_m_probability=True,
                 label_for_charts="différent"),
    "npa":  dict(m_probability=0.15, fix_m_probability=True,
                 label_for_charts="différent (déménagement ?)"),
}


# « Même nom, prénom sans rapport » (« Jean » / « Marie ») : fixé, pas
# appris. Deux raisons, constatées le 02.11 :
#   · appris, ce poids sort POSITIF (+10,4 sur les vraies données) : les
#     couples non reliés dans AccountPartner__c partagent nom, e-mail et
#     NPA, et l'EM les prend pour des doublons ;
#   · le modèle suppose les champs indépendants. Or un couple partage son
#     e-mail et son NPA PARCE QU'il est une famille : ces indices comptent
#     alors deux fois. Le poids de ce niveau doit compenser.
# m = 0,001 % rend ce niveau fortement négatif : une telle paire ne peut
# devenir « quasi certaine » que si d'autres indices très forts concordent
# (même date de naissance ET même e-mail, par exemple). Au pire, elle
# passe en revue humaine — jamais en fusion automatique.
FAMILLE = dict(m_probability=1e-5, fix_m_probability=True)


def bloc(*colonnes, prediction=False):
    """block_on, en écartant les comptes liés dans AccountPartner__c, de
    deux façons différentes (constaté le 02.11 sur les vraies données) :

    · ENTRAÎNEMENT : tout le FOYER est écarté (A lié à B, B lié à C : A,
      B et C ne sont jamais comparés). Si des familles entrent dans
      l'apprentissage, l'EM apprend que des parents « se ressemblent comme
      des doublons » (« même nom, autre prénom » à +10,7).

    · PRÉDICTION : seuls les liens DIRECTS sont écartés, comme dans Q07.
      Un client saisi deux fois, chaque fiche liée à son conjoint, a ses
      deux fiches dans le même foyer SANS lien direct entre elles : c'est
      un vrai doublon, qu'une exclusion par foyer cacherait (40 comptes
      que Q07 trouvait et que Splink ne comparait jamais).
    """
    from splink import block_on
    from splink.blocking_rule_library import And, CustomRule
    if prediction:
        return And(block_on(*colonnes), CustomRule(
            "NOT list_contains(coalesce(l.liens, ['-']), r.unique_id)"))
    return And(block_on(*colonnes), CustomRule("l.foyer <> r.foyer"))


def reglages():
    import splink.comparison_level_library as cll
    import splink.comparison_library as cl
    from splink import SettingsCreator

    # Identité : du plus sûr au moins sûr. Les niveaux « prénom / nom »
    # ne s'appliquent que si les deux fiches ont des champs séparés ; sinon
    # on compare le nom complet (mots triés, l'ordre ne compte pas).
    meme_prenom = cll.ExactMatchLevel("prenom")
    nom = cl.CustomComparison(output_column_name="identite", comparison_levels=[
        cll.NullLevel("nom_tri"),
        cll.ExactMatchLevel("nom_tri", term_frequency_adjustments=True)
           .configure(label_for_charts="nom complet identique"),
        cll.And(meme_prenom, cll.JaroWinklerLevel("nom_famille", 0.92))
           .configure(label_for_charts="même prénom, nom très proche"),
        cll.JaroWinklerLevel("nom_tri", 0.95)
           .configure(label_for_charts="nom complet très proche"),
        # Même nom, prénom VARIANTE : un mot du prénom en commun, ou très
        # ressemblant (« Claire » / « Marie Claire », « Jean » / « Jean Marc »,
        # « Hanspeter » / « Hans Peter »). Avec la même naissance, c'est
        # presque toujours la même personne (constaté le 02.11).
        cll.CustomLevel("""
            nom_famille_l = nom_famille_r
            AND (len(list_intersect(prenom_mots_l, prenom_mots_r)) >= 1
                 OR jaro_winkler_similarity(prenom_l, prenom_r) >= 0.80)
        """, label_for_charts="même nom, prénom variante"),
        # Même nom, prénom SANS RAPPORT (« Jean » / « Marie ») : une famille.
        # Si une seule des deux fiches a prénom et nom séparés, on cherche
        # son prénom et son nom parmi les mots du nom complet de l'autre.
        # m FIXÉ, pas appris : voir FAMILLE plus haut.
        cll.CustomLevel("""
            (nom_famille_l = nom_famille_r)
         OR (prenom_l IS NULL AND prenom_r IS NOT NULL
             AND list_contains(nom_mots_l, nom_famille_r)
             AND NOT list_contains(nom_mots_l, prenom_r))
         OR (prenom_r IS NULL AND prenom_l IS NOT NULL
             AND list_contains(nom_mots_r, nom_famille_l)
             AND NOT list_contains(nom_mots_r, prenom_l))
        """, label_for_charts="même nom, AUTRE prénom (famille ?)")
           .configure(**FAMILLE),
        cll.CustomLevel("""
            (prenom_l = prenom_r AND nom_famille_l <> nom_famille_r)
         OR (prenom_l IS NULL AND prenom_r IS NOT NULL
             AND list_contains(nom_mots_l, prenom_r)
             AND NOT list_contains(nom_mots_l, nom_famille_r))
         OR (prenom_r IS NULL AND prenom_l IS NOT NULL
             AND list_contains(nom_mots_r, prenom_l)
             AND NOT list_contains(nom_mots_r, nom_famille_l))
        """, label_for_charts="même prénom, autre nom (mariage ?)"),
        cll.ArrayIntersectLevel("nom_mots", min_intersection=2)
           .configure(label_for_charts="2 mots communs ou plus"),
        cll.ArrayIntersectLevel("nom_mots", min_intersection=1)
           .configure(label_for_charts="1 mot commun"),
        cll.ElseLevel().configure(label_for_charts="différent"),
    ])
    naissance = cl.CustomComparison(output_column_name="naissance",
                                    comparison_levels=[
        cll.NullLevel("naissance"),
        cll.ExactMatchLevel("naissance", term_frequency_adjustments=True),
        cll.DamerauLevenshteinLevel("naissance", 1)
           .configure(label_for_charts="un chiffre ou une inversion"),
        # Deux dates connues ET franchement différentes : la revue du 02.11
        # montre que c'est le cas typique des parents (même nom, même
        # e-mail, même téléphone, autre date). Appris, ce poids restait
        # faible (−2,6) ; fixé, il devient un vrai indice contre.
        cll.ElseLevel().configure(m_probability=0.02, fix_m_probability=True,
                                  label_for_charts="différente"),
    ])
    mail = cl.CustomComparison(output_column_name="mail", comparison_levels=[
        cll.NullLevel("mail"),
        cll.ExactMatchLevel("mail", term_frequency_adjustments=True),
        cll.ExactMatchLevel("mail_utilisateur")
           .configure(label_for_charts="même partie avant @"),
        cll.ElseLevel().configure(**CHANGE_DE_VIE["mail"]),
    ])
    tel = cl.CustomComparison(output_column_name="tel", comparison_levels=[
        cll.NullLevel("tel"),
        cll.ExactMatchLevel("tel", term_frequency_adjustments=True),
        cll.DamerauLevenshteinLevel("tel", 1)
           .configure(label_for_charts="un chiffre de différence"),
        cll.ElseLevel().configure(**CHANGE_DE_VIE["tel"]),
    ])
    npa = cl.CustomComparison(output_column_name="npa", comparison_levels=[
        cll.NullLevel("npa"),
        cll.ExactMatchLevel("npa", term_frequency_adjustments=True),
        cll.ElseLevel().configure(**CHANGE_DE_VIE["npa"]),
    ])
    # Une même personne saisie une fois en compte personne et une fois en
    # compte entreprise : rare mais possible (2 %, fixé pour la même raison)
    type_compte = cl.CustomComparison(output_column_name="type_compte",
                                      comparison_levels=[
        cll.ExactMatchLevel("type_compte"),
        cll.ElseLevel().configure(m_probability=0.02, fix_m_probability=True,
                                  label_for_charts="personne / entreprise"),
    ])

    blocage = [
        bloc("naissance", prediction=True),
        bloc("mail", prediction=True),
        bloc("tel", prediction=True),
        bloc("nom_tri", prediction=True),
        bloc("substr(nom_tri, 1, 4)", "npa", prediction=True),
    ]
    return SettingsCreator(
        link_type="dedupe_only",
        unique_id_column_name="unique_id",
        comparisons=[nom, naissance, mail, tel, npa, type_compte],
        blocking_rules_to_generate_predictions=blocage,
        retain_matching_columns=True,
        retain_intermediate_calculation_columns=True,
    )


# ═══════════════════════════════════════════════════════════════════════
#  3. Entraînement
# ═══════════════════════════════════════════════════════════════════════

def entrainer(linker):
    # λ : part des paires qui sont des doublons, estimée par des règles
    # quasi certaines, dont on suppose qu'elles trouvent 70 % des doublons
    linker.training.estimate_probability_two_random_records_match(
        [bloc("nom_tri", "naissance"), bloc("nom_tri", "mail"),
         bloc("nom_tri", "tel")], recall=0.7)
    # u : par tirage de paires au hasard (presque toutes différentes)
    linker.training.estimate_u_using_random_sampling(max_pairs=2e6,
                                                      seed=GRAINE)
    # m : par EM, deux sessions. Un champ qui sert à bloquer une session
    # n'y est pas appris : chaque session apprend les champs de l'autre.
    linker.training.estimate_parameters_using_expectation_maximisation(
        bloc("naissance"), record_sample_proportion=1.0)
    linker.training.estimate_parameters_using_expectation_maximisation(
        bloc("nom_tri"), record_sample_proportion=1.0)


# ═══════════════════════════════════════════════════════════════════════
#  4–5. Prédiction, grappes, évaluation
# ═══════════════════════════════════════════════════════════════════════

def zone(r):
    """Zone de décision d'une paire : le score du modèle, PLUS deux règles
    métier tirées de la revue du 02.11 (100 paires jugées à la main) :

    · Personne ↔ entreprise : jamais un doublon à fusionner, mais presque
      toujours un indépendant et SA société, non reliés dans le CRM
      (5 erreurs sur 6 en zone « quasi certain »). → zone à part : un
      LIEN AccountPartner__c à créer, pas une fusion.
    · « Quasi certain » exige le MÊME PRÉNOM (ou, entre entreprises, le
      même nom complet). Dans la revue : 23 doublons sur 23 paires avec le
      même prénom, contre 7 sur 17 sans. Sans le même prénom, les indices
      partagés (e-mail, téléphone, NPA) sont souvent ceux d'une famille.
    """
    p = r["match_probability"]
    if r["type_compte_l"] != r["type_compte_r"]:
        return "4. Lien manquant (personne ↔ entreprise)"
    identite_sure = (
        (isinstance(r["prenom_l"], str) and r["prenom_l"] == r["prenom_r"])
        or (r["type_compte_l"] == "Entreprise"
            and r["nom_tri_l"] == r["nom_tri_r"]))
    if p >= SEUIL_CERTAIN and identite_sure:
        return "1. Quasi certain"
    if p >= SEUIL_VERIFIER:
        return "2. À vérifier"
    return "3. Peu probable"


def foyers(conn, ids):
    """Id → identifiant de foyer : composantes connexes du graphe des
    comptes liés. Un compte sans lien est son propre foyer."""
    parent = {i: i for i in ids}

    def racine(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b in paires_liees(conn):
        if a in parent and b in parent:
            parent[racine(a)] = racine(b)
    return {i: racine(i) for i in ids}


def paires_liees(conn):
    try:
        l = pd.read_sql("SELECT compte_a, compte_b FROM v_comptes_lies", conn)
    except Exception:
        return set()
    return {tuple(sorted(p)) for p in zip(l["compte_a"], l["compte_b"])}


def comptes_q07(conn):
    try:
        return set(pd.read_sql("SELECT Id FROM v_q07_doublons_resume",
                               conn)["Id"])
    except Exception:
        return None


def echantillon(paires, n_par_zone=(40, 40, 20)):
    morceaux = []
    for z, n in zip(sorted(paires["zone"].unique()), n_par_zone):
        p = paires[paires["zone"] == z]
        morceaux.append(p.sample(min(n, len(p)), random_state=GRAINE))
    return pd.concat(morceaux) if morceaux else paires.head(0)


def evaluer_verite(conn, paires, n_comptes):
    """Uniquement sur la base FICTIVE : précision et rappel réels."""
    v = pd.read_sql("SELECT Id, personne FROM verite_personne", conn) \
        .set_index("Id")["personne"]
    p = paires.assign(vrai=paires["id_l"].map(v) == paires["id_r"].map(v))
    grp = v.value_counts()
    vrais_total = int((grp * (grp - 1) / 2).sum())
    print("\n── Vérité (données fictives uniquement) ──────────────────────")
    print(f"    vraies paires de doublons dans la base : {vrais_total}")
    print("    seuil   annoncées   justes   précision   rappel")
    for s in [0.5, 0.8, 0.9, 0.99, 0.999]:
        a = p[(p["match_probability"] >= s) & (p["lies"] == 0)]
        j = int(a["vrai"].sum())
        print(f"    {s:<6} {len(a):>10} {j:>8}   {j / max(len(a), 1):>8.1%}"
              f"   {j / max(vrais_total, 1):>6.1%}")
    print("    par zone :")
    for z, g in p.groupby("zone"):
        print(f"    {z:<42} {len(g):>5} paires, précision {g['vrai'].mean():.0%}")
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fictif", action="store_true",
                    help="travailler sur data/fictif/courtage_fictif.db")
    ap.add_argument("--evaluer", metavar="REVUE.xlsx",
                    help="calculer la précision à partir d'une revue jugée")
    ap.add_argument("--modele", metavar="MODELE.json",
                    help="prédire avec un modèle déjà entraîné et VALIDÉ, "
                         "sans réentraîner (résultats reproductibles)")
    ap.add_argument("--juges", metavar="REVUE.xlsx", nargs="*", default=[],
                    help="revues déjà jugées : leurs paires sont exclues du "
                         "nouvel échantillon, et leur précision est "
                         "recalculée avec les nouvelles zones")
    args = ap.parse_args()

    if args.evaluer:
        return evaluer_revue(Path(args.evaluer))

    import logging

    from splink import Linker
    from splink.backends.duckdb import DuckDBAPI

    if args.fictif:
        chemin_db = RACINE / "data" / "fictif" / "courtage_fictif.db"
    else:
        import config
        chemin_db = RACINE / config.DB
    conn = sqlite3.connect(chemin_db)
    debut = datetime.now()

    # 1. Préparation
    donnees, noms = preparer(conn)
    donnees["foyer"] = donnees["unique_id"].map(
        foyers(conn, list(donnees["unique_id"])))
    directs = {}
    for a_, b_ in paires_liees(conn):
        directs.setdefault(a_, []).append(b_)
        directs.setdefault(b_, []).append(a_)
    donnees["liens"] = donnees["unique_id"].map(directs)
    taille = donnees.groupby("foyer").size()
    print(f"Comptes réels : {len(donnees)} — dont {int(taille[taille > 1].sum())} "
          f"dans {int((taille > 1).sum())} foyers liés")
    for c in ["nom_tri", "naissance", "mail", "tel", "npa"]:
        print(f"    {c:<10} rempli à {donnees[c].notna().mean():>6.1%}")

    # 2–3. Réglage et entraînement
    db_api = DuckDBAPI()
    sdf = db_api.register(donnees, table_name="comptes")
    if args.modele:
        # Modèle figé : mêmes paramètres que lors de la validation. Seules
        # les fréquences des valeurs (noms, e-mails…) sont recalculées sur
        # les données du jour.
        linker = Linker(sdf, str(RACINE / args.modele) if not
                        Path(args.modele).is_absolute() else args.modele,
                        log_level=logging.WARNING)
        print(f"Modèle figé : {args.modele} (pas de réentraînement)")
    else:
        linker = Linker(sdf, reglages(), log_level=logging.WARNING)
    print("\nPaires comparées par règle de blocage :")
    from splink.blocking_analysis import count_comparisons_from_blocking_rules
    cum = count_comparisons_from_blocking_rules(
        sdf, blocking_rules=reglages().blocking_rules_to_generate_predictions,
        link_type="dedupe_only", unique_id_column_name="unique_id",
        record_sample_proportion=1.0)
    for r in cum:
        print(f"    {r['blocking_rule'][:45]:<45} +{r['marginal_comparison_count']:>7}")
    print(f"    {'total':<45} {cum[-1]['cumulative_comparison_count']:>8}"
          f"  (sur {cum[-1]['total_possible_comparison_count']:,} possibles)")

    modeles = RACINE / "models"
    modeles.mkdir(exist_ok=True)
    if args.modele:
        nom_modele = Path(args.modele).name
    else:
        entrainer(linker)
        nom_modele = "splink_comptes_fictif.json" if args.fictif \
            else "splink_comptes.json"
        linker.misc.save_model_to_json(str(modeles / nom_modele),
                                       overwrite=True)

    print("\nPoids appris (log2 m/u) — doivent être plausibles :")
    poids = linker.visualisations.match_weights_chart()
    for cmp in linker._settings_obj.comparisons:
        for niv in cmp.comparison_levels:
            if niv.is_null_level:
                continue
            print(f"    {cmp.output_column_name:<10} "
                  f"{niv.label_for_charts[:38]:<38} {niv._log2_bayes_factor:>+7.1f}")

    # Garde-fou : « même nom, autre prénom » doit peser CONTRE le doublon.
    # Un poids positif veut dire que l'EM a pris des familles pour des
    # doublons (couples non reliés dans AccountPartner__c).
    for cmp in linker._settings_obj.comparisons:
        for niv in cmp.comparison_levels:
            if "AUTRE prénom" in (niv.label_for_charts or "") \
                    and niv._log2_bayes_factor > 0:
                print(f"\n⚠ « même nom, autre prénom » pèse "
                      f"{niv._log2_bayes_factor:+.1f} : des familles sont "
                      f"prises pour des doublons. Résultats à lire avec "
                      f"prudence — me signaler ce chiffre.")

    # 4. Prédiction et grappes
    pred = linker.inference.predict(threshold_match_probability=SEUIL_MIN)
    grappes = linker.clustering.cluster_pairwise_predictions_at_threshold(
        pred, threshold_match_probability=SEUIL_CERTAIN)
    paires = pred.as_pandas_dataframe()
    gr = grappes.as_pandas_dataframe()[["unique_id", "cluster_id"]]

    lies = paires_liees(conn)
    paires = paires.rename(columns={"unique_id_l": "id_l", "unique_id_r": "id_r"})
    paires["lies"] = [int(tuple(sorted(p)) in lies)
                      for p in zip(paires["id_l"], paires["id_r"])]
    paires["zone"] = paires.apply(zone, axis=1)
    # Même foyer sans lien direct : doublon possible (une fiche en trop,
    # liée au même conjoint) — ou parent et enfant. À juger.
    foyer_de = donnees.set_index("unique_id")["foyer"]
    paires["meme_foyer"] = (paires["id_l"].map(foyer_de)
                            == paires["id_r"].map(foyer_de)).astype(int)

    # 5. Évaluation et sorties
    print(f"\nPaires au-dessus de {SEUIL_MIN} : {len(paires)}")
    print(pd.crosstab(paires["zone"], paires["meme_foyer"].map(
        {0: "hors foyer", 1: "même foyer, sans lien direct"})).to_string())
    retenues = paires[paires["zone"].str[:1].isin(["1", "2"])]
    comptes_splink = set(retenues["id_l"]) | set(retenues["id_r"])
    q07 = comptes_q07(conn)
    if q07 is not None:
        print("\nComparaison avec Q07 (comptes, seuil 0,80, hors comptes liés) :")
        print(f"    Q07 (règles)                   {len(q07):>6}")
        print(f"    Splink                         {len(comptes_splink):>6}")
        print(f"    dans les deux                  {len(q07 & comptes_splink):>6}")
        print(f"    Q07 seulement (à regarder)     {len(q07 - comptes_splink):>6}")
        print(f"    Splink seulement (nouveaux)    {len(comptes_splink - q07):>6}")
    tailles = gr.groupby("cluster_id").size()
    print(f"\nGrappes au seuil {SEUIL_CERTAIN} : "
          f"{int((tailles == 2).sum())} paires, "
          f"{int((tailles == 3).sum())} triplons, "
          f"{int((tailles > 3).sum())} groupes de 4 ou plus")

    if args.fictif and "verite_personne" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}:
        evaluer_verite(conn, paires, len(donnees))

    # Tables : identifiants et scores seulement, pas de noms
    gamma = [c for c in paires.columns if c.startswith("gamma_")]
    paires[["id_l", "id_r", "match_probability", "match_weight", "zone",
            "lies", "meme_foyer"] + gamma].to_sql(
                "staging_doublons_probables", conn,
                                    if_exists="replace", index=False)
    gr.merge(tailles.rename("taille").reset_index(), on="cluster_id") \
      .rename(columns={"unique_id": "Id", "cluster_id": "grappe"}) \
      .query("taille > 1") \
      .to_sql("staging_doublons_grappes", conn, if_exists="replace",
              index=False)
    conn.commit()

    # Fichiers de revue : NOMS DE CLIENTS, dans reports/ (hors Git)
    dossier = RACINE / "reports" / "splink"
    dossier.mkdir(parents=True, exist_ok=True)
    h = f"{datetime.now():%Y%m%d_%H%M}"
    linker.visualisations.m_u_parameters_chart().save(
        str(dossier / "parametres.html"))
    poids.save(str(dossier / "poids.html"))

    nom_de = noms.set_index("Id")["Name"]
    # Libellé du niveau atteint par chaque paire, pour la revue
    libelles = {}
    for cmp in linker._settings_obj.comparisons:
        libelles[cmp.output_column_name] = {
            niv.comparison_vector_value: niv.label_for_charts
            for niv in cmp.comparison_levels}
    colonnes = ["prenom", "nom_famille", "nom_tri", "naissance", "mail", "tel", "npa", "type_compte"]

    def lisible(df):
        out = df[["zone", "match_probability", "id_l", "id_r"]].copy()
        out["match_probability"] = out["match_probability"].round(4)
        out.insert(4, "nom_l", df["id_l"].map(nom_de))
        out.insert(5, "nom_r", df["id_r"].map(nom_de))
        out.insert(6, "meme_foyer", df["meme_foyer"])
        out.insert(7, "niveau_identite",
                   df["gamma_identite"].map(libelles.get("identite", {})))
        for c in colonnes:
            if f"{c}_l" in df:
                out[f"{c}_l"] = df[f"{c}_l"]
                out[f"{c}_r"] = df[f"{c}_r"]
        return out

    # Paires déjà jugées : réutilisées pour mesurer l'effet des réglages,
    # et EXCLUES du nouvel échantillon. Un réglage se juge sur des paires
    # que l'on n'a pas regardées pour le faire (validation).
    deja = pd.DataFrame()
    for f in args.juges:
        j = pd.read_excel(f, sheet_name="a_juger")
        col = [c for c in j.columns if c.startswith("verdict")][0]
        j["v"] = j[col].astype(str).str.strip().str.upper().str[:1]
        deja = pd.concat([deja, j[["id_l", "id_r", "v"]]])
    cle = lambda df: [tuple(sorted(x)) for x in zip(df["id_l"], df["id_r"])]
    if len(deja):
        verdict = dict(zip(cle(deja), deja["v"]))
        paires["_cle"] = cle(paires)
        anciens = paires[paires["_cle"].isin(verdict)].copy()
        anciens["v"] = anciens["_cle"].map(verdict)
        anciens = anciens[anciens["v"].isin(["D", "N"])]
        print(f"\nPaires déjà jugées, avec les zones ACTUELLES "
              f"({len(anciens)} retrouvées — mesure de réglage, optimiste "
              f"car ces paires ont servi à régler) :")
        for z, g in anciens.groupby("zone"):
            d = int((g["v"] == "D").sum())
            print(f"    {z:<42} {len(g):>4} jugées, {d:>3} doublons "
                  f"({d / len(g):.0%})")
        paires = paires[~paires["_cle"].isin(verdict)].drop(columns="_cle")

    a_juger = lisible(echantillon(
        paires[paires["zone"].str[:1].isin(["1", "2", "3"])]))
    a_juger["verdict (D / N / ?)"] = ""
    revue = dossier / f"revue_doublons_{h}.xlsx"
    with pd.ExcelWriter(revue, engine="openpyxl") as w:
        a_juger.to_excel(w, sheet_name="a_juger", index=False)
        lisible(retenues.sort_values("match_probability", ascending=False)) \
            .to_excel(w, sheet_name="paires_retenues", index=False)
        lisible(paires[paires["zone"].str[:1] == "4"]
                .sort_values("match_probability", ascending=False)) \
            .to_excel(w, sheet_name="liens_manquants", index=False)

    # Cascade : comment le score des 10 paires « à vérifier » est construit
    verif = paires[(paires["zone"] == "2. À vérifier") & (paires["lies"] == 0)]
    if len(verif):
        echant = verif.sample(min(10, len(verif)), random_state=GRAINE)
        recs = pred.as_pandas_dataframe().merge(
            echant[["id_l", "id_r"]].rename(columns={
                "id_l": "unique_id_l", "id_r": "unique_id_r"}))
        linker.visualisations.waterfall_chart(
            recs.to_dict(orient="records")).save(
            str(dossier / f"cascade_{h}.html"))

    duree = (datetime.now() - debut).total_seconds()
    print(f"\nTerminé en {duree:.0f} s. Rien n'a été fusionné.")
    print(f"→ modèle : {modeles / nom_modele}")
    print(f"→ revue  : {revue}  (noms de clients : hors Git, jamais transmis)")
    print(f"→ graphiques : {dossier}")
    conn.close()
    return 0


def evaluer_revue(fichier):
    """Précision par zone, d'après les verdicts saisis dans « a_juger »."""
    r = pd.read_excel(fichier, sheet_name="a_juger")
    col = [c for c in r.columns if c.startswith("verdict")][0]
    v = r[col].astype(str).str.strip().str.upper().str[:1]
    r = r.assign(v=v)
    jugees = r[r["v"].isin(["D", "N"])]
    print(f"Paires jugées : {len(jugees)} sur {len(r)} "
          f"(incertaines : {int((r['v'] == '?').sum())})")
    print("    zone                 jugées   doublons   précision")
    for z, g in jugees.groupby("zone"):
        d = int((g["v"] == "D").sum())
        print(f"    {z:<20} {len(g):>7} {d:>10}   {d / len(g):>8.0%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())