"""
top_problemes.py — Traduit le rapport qualité en page de direction.

Produit :
    reports/problemes_prioritaires_<date>.xlsx   (à présenter)
    reports/problemes_prioritaires_<date>.md     (à coller dans Notion)

Les chiffres ne sont jamais saisis à la main : ils viennent du même
référentiel que quality_checks.py, donc de tes vues. Relancer ce script
après chaque exécution met la page à jour.

⚠️ COROLLAIRE, à tenir sans exception : aucun nombre ne doit figurer dans
les textes du dictionnaire TRADUCTION. Un volume écrit en dur y survivrait
aux campagnes de correction et finirait par contredire la colonne
« Combien » juste à côté de lui, dans le document même censé prouver que
les chiffres sont recalculés. Les textes disent la nature du problème, la
mesure vient des vues.

La colonne « Famille » est le tri qui compte pour la suite :
    A — corrigeable techniquement, sans décision à prendre
    B — demande un arbitrage de la direction
    C — l'information n'existe pas, il faut aller la chercher
    D — confié à un tiers, suivi par la mesure
C'est elle qui dira en Sprint Review pourquoi certains compteurs ne
baisseront pas : les uns ne peuvent pas baisser par un travail
technique, les autres ne nous appartiennent plus.

Lancement :
    python scripts/top_problemes.py
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

import config
from quality_checks import RACINE, couverture, executer

FAMILLE_A = "A — corrigeable techniquement"
FAMILLE_B = "B — demande un arbitrage"
FAMILLE_C = "C — information à aller chercher"
FAMILLE_D = "D — confié à un tiers, suivi par la mesure"

PRIORITE_PAR_CRITICITE = {
    "BLOQUANT": "Haute",
    "CONFORMITE": "Haute",
    "MAJEUR": "Moyenne",
    "MINEUR": "Basse",
}

# ─────────────────────────────────────────────────────────────────────────
#  La traduction technique → métier. C'est le cœur du livrable, et la
#  partie à relire avant toute présentation : les formulations sont des
#  propositions, le métier c'est toi qui le connais.
#
#  Rappel : aucun nombre ici. Voir le docstring du module.
# ─────────────────────────────────────────────────────────────────────────
TRADUCTION = {
    "Q01": dict(
        probleme="Des clients actifs qu'on ne peut joindre par aucun canal — "
                 "ni directement, ni par un contact, ni par un proche",
        unite="comptes",
        consequence="Portefeuille non travaillable : ni relance commerciale, "
                    "ni information obligatoire",
        qui="Courtiers — reprise de contact par un autre moyen",
        famille=FAMILLE_C),
    "Q02": dict(
        probleme="Des polices en cours sans numéro de police, hors LAMal "
                 "et LCA dont le numéro n'est pas obtenable auprès de "
                 "l'assureur",        
        unite="polices",
        consequence="Référence contractuelle introuvable en cas de sinistre "
                    "ou de question du client",
        qui="Liste transmise au métier, traitement au cas par cas",
        famille=FAMILLE_D),
    "Q03": dict(
        probleme="Des polices qui n'indiquent pas à quel client elles "
                 "appartiennent",
        unite="polices",
        consequence="Contrats invisibles dans le portefeuille du courtier",
        qui="Administration — identification par le numéro de police",
        famille=FAMILLE_C),
    "Q05": dict(
        probleme="Des comptes sans statut",
        unite="comptes",
        consequence="Impossible de savoir qui est client, prospect ou perdu ; "
                    "ces comptes échappent à tous les autres contrôles",
        qui="Direction, puis administrateur au cas par cas",
        famille=FAMILLE_D),
    "Q07": dict(
        probleme="Des clients présents en double dans la base",
        unite="comptes",
        consequence="Double contact du même client, portefeuille surévalué, "
                    "historique éclaté entre deux fiches",
        qui="Équipe migration du nouveau CRM",
        famille=FAMILLE_D),
    "Q08": dict(
        probleme="Des polices sans statut",
        unite="polices",
        consequence="Impossible de distinguer un contrat en cours d'un "
                    "contrat résilié",
        qui="Administration — une date de résiliation renseignée donne le statut",
        famille=FAMILLE_A),
    "Q09": dict(
        probleme="Des polices en cours sans compagnie d'assurance",
        unite="polices",
        consequence="Aucune vision de la répartition du portefeuille par "
                    "compagnie. Le champ étant alimenté par une "
                    "automatisation, un vide signale que celle-ci ne s'est "
                    "pas déclenchée ou n'était pas active",
        qui="Administrateur Salesforce — vérifier la couverture du Flow, "
            "puis reprise ponctuelle",
        famille=FAMILLE_B),
    "Q11": dict(
        probleme="Des entreprises clientes sans aucune personne de contact",
        unite="comptes",
        consequence="Aucun interlocuteur identifié chez le client",
        qui="Courtiers",
        famille=FAMILLE_C),
    "Q12": dict(
        probleme="Des clients du périmètre sans aucun contrat, hors "
                 "dossiers en cours de négociation",
        unite="comptes",
        consequence="Soit des contrats jamais saisis, soit un statut de "
                    "compte qui n'est plus à jour. Les prospects en "
                    "négociation sont écartés : ne pas encore avoir de "
                    "police est l'état normal de leur dossier",
        qui="Courtiers — qualification à faire",
        famille=FAMILLE_C),
    "Q14": dict(
        probleme="Des polices dont les dates se contredisent",
        unite="polices",
        consequence="Dates non fiables, calculs d'échéance faussés",
        qui="Administration",
        famille=FAMILLE_A),
    "Q16": dict(
        probleme="Des échéances encore ouvertes sont attribuées à des "
                 "collaborateurs partis",
        unite="échéances",
        consequence="Personne ne les traite : relances clients, "
                    "renouvellements et rappels d'échéance passent à la "
                    "trappe sans que rien ne remonte. Le nombre de personnes "
                    "concernées montre qu'il s'agit d'un processus de sortie "
                    "manquant, et pas d'un cas isolé",
        qui="Réattribution en masse pendant la phase de nettoyage",
        famille=FAMILLE_A),
    "Q17": dict(
        probleme="Des échéances portent un statut qui n'existe plus dans le CRM",
        unite="échéances",
        consequence="Tout comptage par statut est faussé : les mêmes "
                    "situations se répartissent sur cinq libellés au lieu de "
                    "trois, et les échéances non démarrées sont sous-comptées "
                    "dans n'importe quel tableau de bord",
        qui="Administrateur Salesforce — reprise en masse vers les valeurs "
            "actives, correspondances arbitrées au point PO",
        famille=FAMILLE_A),
}


def nombre(n):
    """Séparateur de milliers suisse."""
    return f"{int(n):,}".replace(",", "’")


def cellule(valeur):
    """Échappe une valeur pour une cellule de tableau Markdown : une barre
    verticale dans un texte métier casserait silencieusement la colonne."""
    return str(valeur).replace("|", "\\|")


def construire(synthese):
    alertes = synthese[synthese["Verdict"] == "ALERTE"].copy()
    alertes["_ord"] = alertes["Criticité"].map(
        {"BLOQUANT": 0, "CONFORMITE": 1, "MAJEUR": 2, "MINEUR": 3}).fillna(9)
    alertes = alertes.sort_values(["_ord", "Anomalies"],
                                  ascending=[True, False])

    lignes, inconnues = [], []
    for _, r in alertes.iterrows():
        t = TRADUCTION.get(r["Règle"])
        if not t:
            inconnues.append(r["Règle"])
            continue
        part = "" if pd.isna(r["% population"]) else f" ({r['% population']} %)"
        lignes.append({
            "Problème": t["probleme"],
            "Combien": f"{nombre(r['Anomalies'])} {t['unite']}{part}",
            "Conséquence concrète": t["consequence"],
            "Qui peut corriger": t["qui"],
            "Priorité": PRIORITE_PAR_CRITICITE.get(r["Criticité"], "Moyenne"),
            "Famille": t["famille"],
            "Règle": r["Règle"],
        })

    if inconnues:
        print(f"  ⚠ Règles sans traduction métier : {', '.join(inconnues)}")
        print("    Ajoutez-les au dictionnaire TRADUCTION — une règle en")
        print("    alerte absente de la page de direction est un angle mort.")

    return pd.DataFrame(lignes)


def ecrire_markdown(page, synthese, couv, horodatage, chemin):
    cols = ["Problème", "Combien", "Conséquence concrète",
            "Qui peut corriger", "Priorité"]

    md = [f"# Les {len(page)} problèmes de données à traiter en priorité", "",
          f"*Contrôles automatisés du {horodatage:%d.%m.%Y}. "
          f"Chiffres recalculés à chaque exécution — ne pas les retaper.*", "",
          "| " + " | ".join(cols) + " |",
          "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, r in page.iterrows():
        md.append("| " + " | ".join(cellule(r[c]) for c in cols) + " |")

    # ── Ce qui se traite tout seul, ce qui attend une décision
    md += ["", "## Qui doit agir, et sur quoi", ""]
    for fam in [FAMILLE_A, FAMILLE_B, FAMILLE_C, FAMILLE_D]:
        lot = page[page["Famille"] == fam]
        if not len(lot):
            continue
        md.append(f"**{fam}** — {len(lot)} problème(s) :")
        for _, r in lot.iterrows():
            md.append(f"- {r['Problème']} ({r['Combien']})")
        md.append("")

    # Guardé : sans problème de famille C, ce paragraphe parlerait dans le vide.
    if len(page[page["Famille"] == FAMILLE_C]):
        md += ["Les problèmes de la famille **C** ne baisseront pas par un "
               "travail technique : l'information n'existe nulle part dans le "
               "CRM. La liste de travail est le livrable, la reprise de "
               "contact revient aux équipes.", ""]

    # ── Ce qui est conforme : ça rend le reste crédible
    ok = synthese[synthese["Verdict"] == "OK"]
    if len(ok):
        md += ["## Ce qui est conforme", "",
               f"{len(ok)} contrôle(s) sur {len(synthese)} ne remontent aucune "
               f"anomalie au-delà du seuil : "
               + ", ".join(f"{r['Règle']} ({r['Libellé'].lower()})"
                           for _, r in ok.iterrows()) + ".", ""]

    # ── Couverture : le chiffre qui désarme la question piège
    if couv is not None:
        c = couv.iloc[0]
        md += ["## Périmètre de mesure", "",
                              "Les contrôles sur les échéances portent sur les tâches "
                                "présentes dans le CRM, sans filtre de périmètre : une "
                                "échéance ouverte sans responsable reste une anomalie quel "
                                "que soit l'état du compte rattaché. Salesforce archive "
                                "automatiquement les tâches closes de plus d'un an, qui "
                                "sortent alors des extractions — les compteurs portent donc "
                                "sur l'année écoulée.", "",
                                "**Quatre exclusions propres à une règle**, qui ne retirent "
                                "pas le compte du périmètre pour autant :", "",
                                "- un client qui a demandé le courrier n'est pas compté "
                                "comme injoignable ;",
                                "- un indépendant et l'entreprise à son nom ne sont pas "
                                "comptés comme doublons : même nom, mais deux comptes "
                                "volontairement distincts et liés dans le CRM ;",
                                "- un dossier en cours de négociation n'est pas compté "
                                "comme client sans contrat ;",
                                "- les polices LAMal et LCA ne sont pas comptées comme "
                                "polices sans numéro, la compagnie ne pouvant pas obtenir "
                                "ces numéros auprès des assureurs.", "",]

    # ── Non évaluées : annoncer les trous rend le reste crédible
    non_eval = synthese[synthese["Verdict"] == "NON ÉVALUÉE"]
    if len(non_eval):
        md += ["## Contrôles non encore mesurés", ""]
        for _, r in non_eval.iterrows():
            md.append(f"- **{r['Règle']}** — {r['Libellé']} : {r['Commentaire']}")
        md.append("")

    chemin.write_text("\n".join(md), encoding="utf-8")


def main():
    horodatage = datetime.now()
    conn = sqlite3.connect(RACINE / config.DB)

    synthese, _ = executer(conn)
    if synthese.empty:
        print("Aucune règle exécutée — lancez d'abord quality_checks.py.")
        conn.close()
        return 1

    non_eval = (synthese["Verdict"] == "NON ÉVALUÉE").sum()
    if non_eval:
        print(f"⚠ {non_eval} règle(s) non évaluée(s). La page sera produite, "
              f"mais ne la présentez pas en l'état : un diagnostic à trous "
              f"invite à douter du reste.")

    couv = couverture(conn)
    page = construire(synthese)
    conn.close()

    if page.empty:
        print("Aucune règle en alerte — rien à présenter.")
        return 0

    dossier = RACINE / "reports"
    dossier.mkdir(exist_ok=True)
    base = f"problemes_prioritaires_{horodatage:%Y%m%d}"

    xlsx = dossier / f"{base}.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        page.drop(columns=["Famille", "Règle"]).to_excel(
            w, sheet_name="direction", index=False)
        page.to_excel(w, sheet_name="avec_familles", index=False)
        synthese.to_excel(w, sheet_name="detail_controles", index=False)
        if couv is not None:
            couv.to_excel(w, sheet_name="couverture", index=False)

    md = dossier / f"{base}.md"
    ecrire_markdown(page, synthese, couv, horodatage, md)

    print(f"\n{len(page)} problèmes retenus :\n")
    for _, r in page.iterrows():
        print(f"  [{r['Priorité']:<7}] {r['Règle']}  {r['Problème'][:58]:<60} "
              f"{r['Combien']}")

    print("\nRépartition par famille :")
    for fam, n in page["Famille"].value_counts().sort_index().items():
        print(f"  {fam:<34} {n}")

    print(f"\nÀ présenter          : {xlsx}")
    print(f"À coller dans Notion : {md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())