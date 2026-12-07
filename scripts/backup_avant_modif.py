"""
Exporte depuis Salesforce l'état complet des enregistrements à modifier.
Ces CSV permettent une restauration via Data Loader (opération Update).

RÈGLE ABSOLUE DE CE SCRIPT : l'ensemble sauvegardé doit être EXACTEMENT
l'ensemble modifié. Il lit donc les vues des règles — v_q07_doublons_resume,
v_q02_polices_sans_numero, v_q08_polices_sans_statut,
v_q17_statut_tache_desactive — et ne redérive aucune population lui-même.

Révision du 15.10.2026, après découverte d'un écart grave : les doublons
étaient recalculés ici avec LOWER(TRIM(Name)), c'est-à-dire le seul critère
« même nom exact », sans repliement des accents, sans normalisation de la
ponctuation, hors périmètre, et sans l'exclusion des comptes liés. Deux
conséquences, dont une irréversible :
  · les doublons détectés par la date de naissance (niveau 1) ou par
    l'adresse e-mail (niveau 2), dont les noms s'écrivent différemment,
    n'étaient PAS sauvegardés — ils auraient été fusionnés sans retour
    arrière possible ;
  · des compagnies partenaires, des comptes de test et des comptes liés
    entre eux gonflaient l'export sans raison.
Un filet de sécurité qui ne couvre pas la même surface que l'opération
qu'il protège ne protège rien.

Lancement :
    python scripts/backup_avant_modif.py
"""

import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import DB, Contexte
from salesforce_connexion import connexion

RACINE = Path(__file__).resolve().parent.parent

# Lots d'identifiants par requête SOQL. À baisser si une erreur de longueur
# de requête apparaît : la clause SELECT contient tous les champs
# réécrivables de l'objet, elle peut être longue.
TAILLE_LOT = 200

DOSSIER = RACINE / f"backups/salesforce_{datetime.now():%Y-%m-%d_%H%M}"
os.makedirs(DOSSIER, exist_ok=True)

sf = connexion()
conn = sqlite3.connect(RACINE / DB)
ctx = Contexte(conn, verbeux=False)

# Vues manquantes rencontrées en cours de route. Le script continue, mais
# il refuse de se terminer en annonçant une sauvegarde complète.
MANQUANTES = []

OBJETS_PRESENTS = {r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type IN ('view','table')")}


def champs_modifiables(objet):
    """Tous les champs réécrivables — base d'une restauration fidèle."""
    description = getattr(sf, objet).describe()
    return [c["name"] for c in description["fields"]
            if c["updateable"] or c["name"] == "Id"]


def ids_depuis(sql, vues_requises):
    """Identifiants à sauvegarder, ou None si une vue requise est absente.

    Une vue absente n'est PAS traitée comme une liste vide : elle produirait
    la ligne « aucun enregistrement », rassurante et fausse."""
    absentes = [v for v in vues_requises if v not in OBJETS_PRESENTS]
    if absentes:
        MANQUANTES.extend(absentes)
        return None
    return pd.read_sql(sql, conn)["Id"].tolist()


def sauvegarder(nom, objet, ids):
    if ids is None:
        print(f"  ✖ {nom:<36} VUE ABSENTE — rien sauvegardé")
        return

    ids = [i for i in ids if i]
    if not ids:
        print(f"    {nom:<36} aucun enregistrement")
        return

    champs = champs_modifiables(objet)
    morceaux = []
    for i in range(0, len(ids), TAILLE_LOT):
        lot = "','".join(ids[i:i + TAILLE_LOT])
        res = sf.query_all(
            f"SELECT {', '.join(champs)} FROM {objet} WHERE Id IN ('{lot}')")
        df = pd.DataFrame(res["records"])
        if "attributes" in df.columns:
            df = df.drop(columns=["attributes"])
        morceaux.append(df)

    resultat = pd.concat(morceaux, ignore_index=True)
    resultat.to_csv(DOSSIER / f"{nom}.csv", index=False, encoding="utf-8-sig")
    print(f"  ✔ {nom:<36} {len(resultat):>5} lignes, {len(champs)} champs")

    # Contrôle de complétude : Salesforce peut renvoyer moins de lignes que
    # demandé si un enregistrement a été supprimé depuis l'extraction.
    if len(resultat) != len(ids):
        manque = len(ids) - len(resultat)
        print(f"    ⚠ {manque} identifiant(s) demandé(s) sans réponse de "
              f"Salesforce — supprimés depuis l'extraction ?")


print(f"\nSauvegarde → {DOSSIER}\n" + "─" * 70)

# ── Comptes dont les coordonnées sont récupérables via un contact
sauvegarder("comptes_coordonnees_via_contact", "Account", ids_depuis(f"""
    SELECT DISTINCT a.Id FROM staging_account a
    JOIN staging_contact c ON c.AccountId = a.Id
    WHERE {ctx.INJOIGNABLE} AND {ctx.CONTACT_JOIGNABLE} AND {ctx.PERIMETRE}
""", []))

# ── Comptes dont les coordonnées sont récupérables via un compte lié
sauvegarder("comptes_coordonnees_via_compte_lie", "Account", ids_depuis(f"""
    SELECT DISTINCT a.Id FROM staging_account a
    WHERE {ctx.INJOIGNABLE}
      AND NOT EXISTS (SELECT 1 FROM staging_contact c
                      WHERE c.AccountId = a.Id AND {ctx.CONTACT_JOIGNABLE})
      AND {ctx.VIA_COMPTE_LIE}
      AND {ctx.PERIMETRE}
""", []))

# ── Comptes candidats à la fusion — LA VUE, et rien d'autre.
# Les quatre niveaux de certitude, le périmètre des comptes réels et
# l'exclusion des comptes liés entre eux viennent de v_q07_doublons_resume.
sauvegarder("comptes_doublons", "Account", ids_depuis("""
    SELECT Id FROM v_q07_doublons_resume
""", ["v_q07_doublons_resume"]))

# ── Contacts des comptes en doublon (re-parentés par la fusion)
sauvegarder("contacts_des_doublons", "Contact", ids_depuis("""
    SELECT c.Id FROM staging_contact c
    JOIN v_q07_doublons_resume d ON d.Id = c.AccountId
""", ["v_q07_doublons_resume"]))

# ── Polices sans statut
sauvegarder("polices_sans_statut", "Contract__c", ids_depuis("""
    SELECT Id FROM v_q08_polices_sans_statut
""", ["v_q08_polices_sans_statut"]))

sauvegarder("polices_sans_compagnie", "Contract__c", ids_depuis("""
    SELECT Id FROM v_q09_polices_sans_compagnie
""", ["v_q09_polices_sans_compagnie"]))

# ── Polices sans numéro de police
# La vue porte la définition arbitrée du périmètre de Q02. Ce script en
# avait une troisième, fondée sur Contrat_interne__c : supprimée.
sauvegarder("polices_sans_numero", "Contract__c", ids_depuis("""
    SELECT Id FROM v_q02_polices_sans_numero
""", ["v_q02_polices_sans_numero"]))

# ── Tâches dont le statut porte une valeur désactivée (campagne Q17)
# Tout l'objet, pas seulement le lot du jour : le protocole demande un
# export complet horodaté avant la première écriture.
sauvegarder("taches_statut_desactive", "Task", ids_depuis("""
    SELECT tache_id AS Id FROM v_q17_statut_tache_desactive
""", ["v_q17_statut_tache_desactive"]))

# ── Échéances ouvertes des partants (campagne Q16)
sauvegarder("taches_proprietaire_inactif", "Task", ids_depuis("""
    SELECT tache_id AS Id FROM v_q16_taches_proprietaire_inactif
""", ["v_q16_taches_proprietaire_inactif"]))

sauvegarder("comptes_sans_statut", "Account", ids_depuis("""
    SELECT Id FROM v_q05_comptes_sans_statut
""", ["v_q05_comptes_sans_statut"]))

conn.close()
print("─" * 70)

if MANQUANTES:
    uniques = sorted(set(MANQUANTES))
    print("\n✖ SAUVEGARDE INCOMPLÈTE")
    print(f"  Vues absentes : {', '.join(uniques)}")
    print("  N'engagez AUCUNE modification de masse sur les populations")
    print("  concernées : leur état actuel n'est sauvegardé nulle part.")
    print("  Lancez scripts/creer_vues.py, puis relancez cette sauvegarde.")
    sys.exit(1)

print(f"\n→ Sauvegarde complète dans {DOSSIER}\n")