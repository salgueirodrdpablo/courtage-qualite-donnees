"""
quality_checks.py — Référentiel de contrôles qualité des données CRM.

Ce script ne contient AUCUNE logique métier : il compte des vues définies
dans scripts/sql/. C'est volontaire — les vues ont été validées requête par
requête dans DB Browser, et une seule définition ne peut pas diverger
d'elle-même. Pour changer une règle, on change la vue.

LECTURE SEULE côté Salesforce : ce script ne se connecte même pas à l'API.
Il lit data/courtage.db et n'y écrit qu'une table, fait_qualite, en mode
append — c'est l'historique, il DOIT s'accumuler.

Un point dans fait_qualite n'est écrit que sur un référentiel COMPLET et des
données fraîchement extraites. Deux garde-fous automatiques :
  --sans-historique  → vérification, rien n'est historisé
  --regle Qxx        → exécution partielle, l'historisation est refusée
                       d'office (un point de courbe amputé est indétectable
                       une fois dans la table)

Lancement :
    python scripts/quality_checks.py
    python scripts/quality_checks.py --recreer-vues
    python scripts/quality_checks.py --regle Q01 Q07
    python scripts/quality_checks.py --sans-excel --sans-historique
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

import config

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_SQL = RACINE / "scripts" / "sql"
FICHIERS_VUES = ["00_vues.sql", "02_doublons.sql", "03_vues_complement.sql"]

ORDRE_CRITICITE = ["BLOQUANT", "CONFORMITE", "MAJEUR", "MINEUR"]
MAX_LIGNES_PAR_ONGLET = 10_000

# ─────────────────────────────────────────────────────────────────────────
#  LE RÉFÉRENTIEL — 12 règles
#
#  vue       : la vue qui renvoie les lignes EN ANOMALIE
#  base      : vue ou table servant de population de référence
#  seuil_pct : alerte si le pourcentage dépasse ce seuil
#  seuil_abs : alerte si le nombre dépasse ce seuil (prioritaire sur pct)
#
#  Retirées — les identifiants ne sont JAMAIS réutilisés ni renumérotés,
#  l'historique de fait_qualite compare les règles par identifiant :
#    Q04 (07.10) zéro anomalie, hypothèse vérifiée et fausse
#    Q06 (07.10) paramétrage de liste de choix, pas dérive de données
#    Q15 (07.10) sans objet pour cette entreprise
#    Q13 (12.10) Supplier__c est alimenté par un Flow, donc normalisé
#    Q10 (19.10) décision du point PO : la propriété d'un enregistrement
#                cesse d'être une notion métier. Compteur inactionnable.
#  Ajoutées le 14.10 : Q16 et Q17. La prochaine règle sera Q18.
#  Ajoutée le 27.10 : Q18. La prochaine règle sera Q19.
# ─────────────────────────────────────────────────────────────────────────
REGLES = [
    # ── BLOQUANT
    dict(id="Q01", criticite="BLOQUANT", seuil_pct=2.0,
         libelle="Comptes sans aucun moyen de contact (3 niveaux)",
         vue="v_q01_injoignables", base="v_compte_perimetre"),
    dict(id="Q02", criticite="BLOQUANT", seuil_abs=0,
         libelle="Polices en cours sans numéro de police, hors LaMal et LCA",
         vue="v_q02_polices_sans_numero", base="v_police_evaluee"),
    dict(id="Q03", criticite="BLOQUANT", seuil_abs=0,
         libelle="Polices sans compte rattaché",
         vue="v_q03_polices_sans_compte", base="staging_contract"),

    # ── CONFORMITE
    dict(id="Q05", criticite="CONFORMITE", seuil_pct=1.0,
         libelle="Comptes sans statut",
         vue="v_q05_comptes_sans_statut", base="v_compte_reel"),

    # ── MAJEUR
    dict(id="Q07", criticite="MAJEUR", seuil_pct=0.5,
         libelle="Doublons de comptes",
         vue="v_q07_doublons_resume", base="v_compte_reel"),
    dict(id="Q08", criticite="MAJEUR", seuil_pct=1.0,
         libelle="Polices sans statut",
         vue="v_q08_polices_sans_statut", base="v_police_evaluee"),
    dict(id="Q09", criticite="MAJEUR", seuil_pct=1.0,
         libelle="Polices en cours sans compagnie",
         vue="v_q09_polices_sans_compagnie", base="v_police_evaluee"),
    dict(id="Q11", criticite="MAJEUR", seuil_pct=2.0,
         libelle="Entreprises sans aucun contact rattaché",
         vue="v_q11_entreprises_sans_contact",
         sql_base="SELECT COUNT(*) FROM v_compte_perimetre "
                  "WHERE COALESCE(IsPersonAccount, 0) = 0"),
    dict(id="Q12", criticite="MAJEUR", seuil_pct=5.0,
         libelle="Comptes sans police, ni sur eux ni sur un compte lié "
                 "(hors comptes en négociation)",
         vue="v_q12_comptes_sans_police",
         base="v_compte_perimetre_hors_negociation"),
    # Population de référence = les tâches OUVERTES, pas toutes les tâches.
    # Rapporté aux 74 000 tâches dont 89 % sont closes, le pourcentage
    # serait rassurant et faux. Rapporté aux tâches ouvertes, il dit ce
    # qu'on veut savoir : quelle part du travail en cours est orpheline.
    dict(id="Q16", criticite="MAJEUR", seuil_abs=0,
         libelle="Échéances ouvertes détenues par un utilisateur inactif",
         vue="v_q16_taches_proprietaire_inactif", base="v_tache_ouverte"),
    dict(id="Q18", criticite="MAJEUR", seuil_pct=5.0,
        libelle="Clients du périmètre sans aucune échéance ouverte "
                "(hors Ne_pas_contacter)",
        vue="v_q18_clients_sans_echeance", base="v_compte_perimetre_suivi"),
    dict(id="Q17", criticite="MAJEUR", seuil_abs=0,
         libelle="Tâches portant une valeur de statut désactivée",
         vue="v_q17_statut_tache_desactive", base="staging_task"),

    # ── MINEUR
    dict(id="Q14", criticite="MINEUR", seuil_abs=0,
         libelle="Polices aux dates incohérentes",
         vue="v_q14_dates_incoherentes", base="staging_contract"),
]


# ═══════════════════════════════════════════════════════════════════════
#  Outils
# ═══════════════════════════════════════════════════════════════════════

def objets_existants(conn):
    """Vues et tables présentes en base."""
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('view','table')")}


def recreer_vues(conn):
    """Rejoue les fichiers SQL de définition des vues.
    À faire après chaque chargement : charger() fait un DROP TABLE, et une
    vue qui pointe sur une table absente échoue jusqu'à son retour."""
    for nom in FICHIERS_VUES:
        chemin = DOSSIER_SQL / nom
        if not chemin.exists():
            print(f"  ⚠ {nom} introuvable — ignoré")
            continue
        conn.executescript(chemin.read_text(encoding="utf-8"))
        print(f"  ✔ {nom}")
    conn.commit()


def seuil_texte(r):
    if "seuil_abs" in r:
        return f"> {r['seuil_abs']}"
    return f"> {r['seuil_pct']} %"


# ═══════════════════════════════════════════════════════════════════════
#  Exécution
# ═══════════════════════════════════════════════════════════════════════

def executer(conn, filtre_ids=None):
    presents = objets_existants(conn)
    lignes, details = [], {}

    for r in REGLES:
        if filtre_ids and r["id"] not in filtre_ids:
            continue

        base_commune = dict(
            Règle=r["id"], Libellé=r["libelle"], Criticité=r["criticite"],
            Seuil=seuil_texte(r))

        # Garde-fou : une vue absente ne passe pas pour « 0 anomalie ».
        # C'est la leçon du champ mal orthographié de la semaine 3 — un
        # verdict OK rassurant et faux est pire que pas de contrôle.
        if r["vue"] not in presents:
            lignes.append({**base_commune, "Anomalies": None, "Population": None,
                           "% population": None, "Verdict": "NON ÉVALUÉE",
                           "Commentaire": f"vue absente : {r['vue']}"})
            continue

        # Même garde-fou sur la population de référence : une base absente
        # donnerait un pourcentage nul, donc un verdict OK imméritée.
        if "sql_base" not in r and r["base"] not in presents:
            lignes.append({**base_commune, "Anomalies": None, "Population": None,
                           "% population": None, "Verdict": "NON ÉVALUÉE",
                           "Commentaire": f"population absente : {r['base']}"})
            continue

        try:
            anomalies = pd.read_sql(f"SELECT * FROM {r['vue']}", conn)
            if "sql_base" in r:
                base = pd.read_sql(r["sql_base"], conn).iloc[0, 0] or 0
            else:
                base = pd.read_sql(
                    f"SELECT COUNT(*) FROM {r['base']}", conn).iloc[0, 0] or 0
        except Exception as e:
            lignes.append({**base_commune, "Anomalies": None, "Population": None,
                           "% population": None, "Verdict": "NON ÉVALUÉE",
                           "Commentaire": f"erreur SQL : {e}"})
            continue

        nb = len(anomalies)
        pct = round(100 * nb / base, 2) if base else None

        if "seuil_abs" in r:
            depasse = nb > r["seuil_abs"]
        else:
            depasse = pct is not None and pct > r["seuil_pct"]

        lignes.append({**base_commune, "Anomalies": nb, "Population": int(base),
                       "% population": pct,
                       "Verdict": "ALERTE" if depasse else "OK",
                       "Commentaire": ""})

        if nb:
            details[r["id"]] = anomalies

    if not lignes:
        return pd.DataFrame(), {}

    synthese = pd.DataFrame(lignes)
    synthese["_ord"] = synthese["Criticité"].map(
        {c: i for i, c in enumerate(ORDRE_CRITICITE)})
    synthese = (synthese.sort_values(["_ord", "Règle"])
                        .drop(columns="_ord").reset_index(drop=True))
    return synthese, details


def couverture(conn):
    """Combien de polices les contrôles évaluent réellement, et pourquoi
    les autres sont écartées. C'est le chiffre qui rend les compteurs
    incontestables en réunion."""
    presents = objets_existants(conn)
    if "v_police_evaluee" not in presents:
        return None
    return pd.read_sql("""
        SELECT
            (SELECT COUNT(*) FROM staging_contract)  AS polices_en_base,
            (SELECT COUNT(*) FROM v_police_evaluee)  AS polices_evaluees,
            (SELECT COUNT(*) FROM staging_contract)
              - (SELECT COUNT(*) FROM v_police_evaluee) AS ecartees
    """, conn)


# ═══════════════════════════════════════════════════════════════════════
#  Sorties
# ═══════════════════════════════════════════════════════════════════════

def ecrire_excel(synthese, details, couv, horodatage):
    dossier = RACINE / "reports"
    dossier.mkdir(exist_ok=True)
    chemin = dossier / f"qualite_{horodatage:%Y%m%d_%H%M}.xlsx"

    with pd.ExcelWriter(chemin, engine="openpyxl") as writer:
        synthese.to_excel(writer, sheet_name="synthese", index=False)
        if couv is not None:
            couv.to_excel(writer, sheet_name="couverture", index=False)
        for rid, df in details.items():
            df.head(MAX_LIGNES_PAR_ONGLET).to_excel(
                writer, sheet_name=rid, index=False)
            if len(df) > MAX_LIGNES_PAR_ONGLET:
                print(f"  ⚠ {rid} : {len(df)} lignes, onglet limité à "
                      f"{MAX_LIGNES_PAR_ONGLET}")
    return chemin


def historiser(synthese, conn, horodatage):
    """Append volontaire : seule table du projet dans ce mode. C'est la
    courbe d'évolution, elle alimente le dashboard de la semaine 8 et
    l'avant/après de la restitution finale. Ne jamais la passer en replace.

    L'appelant est responsable de ne pas historiser une exécution partielle
    ou de vérification — voir main()."""
    h = synthese.copy()
    h["execution"] = horodatage.strftime("%Y-%m-%d %H:%M")
    h.to_sql("fait_qualite", conn, if_exists="append", index=False)
    conn.commit()

    csv = RACINE / "reports" / "historique_qualite.csv"
    h.to_csv(csv, mode="a", header=not csv.exists(),
             index=False, sep=";", encoding="utf-8-sig")
    return csv


def afficher(synthese, couv):
    largeur = max(len(l) for l in synthese["Libellé"]) + 2
    courant = None
    for _, r in synthese.iterrows():
        if r["Criticité"] != courant:
            courant = r["Criticité"]
            print(f"\n── {courant} " + "─" * 46)
        marque = {"OK": "[OK]    ", "ALERTE": "[ALERTE]",
                  "NON ÉVALUÉE": "[  ?   ]"}[r["Verdict"]]
        chiffre = "      —" if pd.isna(r["Anomalies"]) else f"{int(r['Anomalies']):>7}"
        part = "" if pd.isna(r["% population"]) else f"  ({r['% population']} %)"
        print(f"{marque} {r['Règle']}  {r['Libellé']:<{largeur}}{chiffre}{part}")
        if r["Commentaire"]:
            print(f"          ↳ {r['Commentaire']}")

    if couv is not None:
        c = couv.iloc[0]
        print(f"\nCouverture : {int(c['polices_evaluees'])} polices évaluées "
              f"sur {int(c['polices_en_base'])} en base "
              f"({int(c['ecartees'])} écartées — sans compte rattaché ou "
              f"compte hors périmètre)")


# ═══════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(description="Contrôles qualité des données CRM")
    ap.add_argument("--regle", nargs="+", metavar="Qxx",
                    help="n'exécuter que ces règles — désactive "
                         "automatiquement l'historisation")
    ap.add_argument("--recreer-vues", action="store_true",
                    help="rejouer les fichiers SQL de définition des vues")
    ap.add_argument("--sans-excel", action="store_true",
                    help="ne pas produire le rapport Excel")
    ap.add_argument("--sans-historique", action="store_true",
                    help="n'écrit pas dans fait_qualite — pour les "
                         "exécutions de vérification, qui ne doivent pas "
                         "polluer la courbe d'évolution")
    args = ap.parse_args()

    horodatage = datetime.now()
    conn = sqlite3.connect(RACINE / config.DB)

    if args.recreer_vues:
        print("Recréation des vues :")
        recreer_vues(conn)

    print(f"\nContrôles qualité — {horodatage:%d.%m.%Y %H:%M}")
    synthese, details = executer(conn, filtre_ids=args.regle)

    if synthese.empty:
        print("Aucune règle exécutée — vérifiez l'argument --regle.")
        conn.close()
        return 1

    couv = couverture(conn)
    afficher(synthese, couv)

    alertes = (synthese["Verdict"] == "ALERTE").sum()
    non_eval = (synthese["Verdict"] == "NON ÉVALUÉE").sum()
    bloquantes = ((synthese["Verdict"] == "ALERTE") &
                  (synthese["Criticité"] == "BLOQUANT")).sum()

    print(f"\n{len(synthese)} règle(s) exécutée(s) sur {len(REGLES)} — "
          f"{alertes} en alerte, dont {bloquantes} bloquante(s)."
          f" {non_eval} non évaluée(s).")
    if non_eval:
        print("⚠ Ne produisez pas la page de direction tant qu'une règle "
              "n'est pas évaluée : un diagnostic à trous invite à douter "
              "du reste.")

    # ── Rapport Excel
    if args.sans_excel:
        print("\nRapport    : aucun (--sans-excel)")
    else:
        chemin = ecrire_excel(synthese, details, couv, horodatage)
        print(f"\nRapport    : {chemin}")

    # ── Historisation : seulement un référentiel complet, sur des données
    # fraîches. Un point de courbe amputé ou recalculé sur une extraction
    # périmée est indétectable une fois dans la table — d'où ces refus.
    if args.sans_historique:
        print("Historique : rien écrit (--sans-historique)")
    elif args.regle:
        print("Historique : rien écrit — exécution partielle "
              f"({len(synthese)} règle(s) sur {len(REGLES)}). Un point de "
              "courbe doit porter sur le référentiel complet.")
    elif non_eval:
        print(f"Historique : rien écrit — {non_eval} règle(s) non évaluée(s). "
              "Un point de courbe incomplet ferait apparaître une fausse "
              "amélioration. Corrigez les vues manquantes, puis relancez.")
    else:
        csv = historiser(synthese, conn, horodatage)
        print(f"Historique : {csv}")

    conn.close()
    # Code 0 même en alerte : une alerte qualité est un résultat, pas une
    # panne. run_pipeline.py doit continuer.
    return 0


if __name__ == "__main__":
    sys.exit(main())