"""
clean_list.py — Génère les listes de travail pour le nettoyage.
Sortie : reports/nettoyage_listes_AAAAMMJJ_HHMM.xlsx

Lecture seule : aucune écriture dans Salesforce ni dans la base.

─────────────────────────────────────────────────────────────────────────
RÈGLE DU FICHIER, posée le 21.10.2026 après un défaut en production.

    AUCUNE LISTE NE REDÉRIVE UNE RÈGLE. ELLE LIT SA VUE.

Le 21.10, le même pipeline a mesuré Q02 à 913 et exporté 2 595 lignes
dans la feuille polices_sans_numero. La feuille portait sa propre
définition : ni périmètre, ni filtre de statut, ni exclusion LAMal/LCA.
Or c'est la LISTE qui part au métier, pas le rapport. Un courtier qui
reçoit 2 595 lignes et lit 917 dans la synthèse perd confiance dans les
deux chiffres.

Le même jour, entreprises_sans_contact a sorti 417 lignes quand Q11 en
mesurait 418. Un compte d'écart, aucun message d'erreur : la vue compare
la date de coupure avec >= '2023-09-01', le fragment ctx.PERIMETRE de
config.py avec un > strict sur la même date. Un écart de 1 est plus
dangereux qu'un facteur 3 : il ressemble à un arrondi.

Trois conséquences, appliquées ici :

  1. Toute feuille qui correspond à une règle part de la VUE de la règle
     et y joint les colonnes de travail. La population est celle de la
     mesure, par construction.

  2. Le périmètre ne s'écrit plus en SQL dans ce fichier.
     v_compte_perimetre et v_compte_reel exposent a.* : on lit la vue au
     lieu de recopier sa condition. Il n'existe qu'un périmètre, et il
     est dans 00_vues.sql.

  3. Le rapprochement de noms ne se fait plus avec LOWER(TRIM(Name)),
     qui ne replie pas les accents — « ANDRÉ » et « André » ne se
     rapprochaient pas, et la feuille sortait 0 ligne, ce qui pouvait
     tout aussi bien signifier « aucun jumeau » que « aucun jumeau
     trouvable ». Elle lit maintenant nom_norm de calc_compte_cle, la
     clé normalisée de Q07, et le drapeau joignable de la même table.

Les feuilles qui ne correspondent PAS à une règle — récupération via un
contact, via un compte lié, jumeau joignable — gardent leur propre
logique métier : elles répondent à une autre question que la règle et
travaillent volontairement sur une population plus large. Mais même
celles-là prennent leur périmètre et leurs clés dans les vues.

Un contrôle final compare chaque feuille de règle au compte de sa vue.
S'il diverge, le script REFUSE d'écrire le fichier et sort en code 1 :
mieux vaut pas de liste qu'une liste qui contredit la mesure.
─────────────────────────────────────────────────────────────────────────
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import DB, Contexte

RACINE = Path(__file__).resolve().parent.parent

# Feuille de règle → vue qui définit sa population. Le contrôle final
# vérifie l'égalité stricte des deux comptes. Une feuille absente de ce
# dictionnaire est une analyse, pas une règle : elle n'est pas contrôlée.
LISTES_DE_REGLE = {
    "injoignables":              "v_q01_injoignables",
    "polices_sans_numero":       "v_q02_polices_sans_numero",
    "comptes_sans_statut":       "v_q05_comptes_sans_statut",
    "polices_sans_statut":       "v_q08_polices_sans_statut",
    "entreprises_sans_contact":  "v_q11_entreprises_sans_contact",
    "comptes_sans_police":       "v_q12_comptes_sans_police",
}

conn = sqlite3.connect(RACINE / DB)
ctx = Contexte(conn)
ctx.afficher_statuts()
ctx.afficher_statuts_police()

feuilles = {}
provenance = []


def sql(q):
    return pd.read_sql(q, conn)


def ajouter(nom, df, source, commentaire=""):
    """source : la vue lue, ou la logique propre à la feuille. Elle est
    écrite dans la feuille _source du classeur, pour que le destinataire
    sache de quelle définition vient sa liste."""
    feuilles[nom] = df
    provenance.append({
        "feuille": nom,
        "source": source,
        "regle": LISTES_DE_REGLE.get(nom, "—"),
        "lignes": len(df),
    })
    print(f"  {nom:<34} {len(df):>6} lignes   {commentaire}")


print("\nGénération des listes\n" + "─" * 72)


# ══════════════════════════════════════════════════════════
# 1. COMPTES SANS AUCUNE PISTE DE CONTACT  — règle Q01
# ══════════════════════════════════════════════════════════
# La vue porte les trois niveaux : compte, contact rattaché, compte lié.
# Et l'exclusion du canal courrier, qui n'est pas une injoignabilité.
#
# Lit la vue, et non ctx.INJOIGNABLE_TOTAL. Les deux divergent : config
# considère joignable un compte lié qui a un CONTACT joignable, la vue
# ne regarde que les champs du compte lié lui-même. Les deux donnaient
# 880 le 21.10, par coïncidence de données.
ajouter("injoignables", sql(f"""
    SELECT a.Id, a.Name,
        CASE WHEN a.IsPersonAccount=1 THEN 'Person' ELSE 'Business' END AS nature,
        a.Statut_du_Compte__c AS statut,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        a.Correspondance__c AS canal_prefere,
        a.PersonMailingCity AS ville, a.PersonMailingPostalCode AS npa,
        a.PersonMailingStreet AS rue,
        a.BillingCity AS ville_fact, a.BillingStreet AS rue_fact,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id
            AND {ctx.POLICE_ACTIVE}) AS nb_polices_actives,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id
            AND {ctx.POLICE_EN_COURS}) AS nb_polices_en_cours,
        (SELECT COUNT(*) FROM staging_contact c WHERE c.AccountId=a.Id) AS nb_contacts,
        (SELECT COUNT(*) FROM staging_task t WHERE t.AccountId=a.Id) AS nb_taches,
        (SELECT COUNT(*) FROM staging_event e WHERE e.AccountId=a.Id) AS nb_events,
        a.OwnerId, a.CreatedDate, a.LastModifiedDate
    FROM v_q01_injoignables v
    JOIN staging_account a ON a.Id = v.Id
    ORDER BY nb_polices_actives DESC, nb_polices DESC
"""), "v_q01_injoignables", "← canal e-mail ou non renseigné")


# ══════════════════════════════════════════════════════════
# 2. RÉCUPÉRABLES VIA LEUR CONTACT  — analyse, pas une règle
# ══════════════════════════════════════════════════════════
# Population volontairement PLUS LARGE que Q01 : les comptes
# injoignables au niveau du compte seul, y compris ceux que Q01 ne
# compte pas justement parce qu'un contact les sauve. C'est l'objet de
# la feuille : trouver où remonter des coordonnées.
# Périmètre lu dans la vue, pas réécrit.
ajouter("injoignables_via_contact", sql(f"""
    SELECT a.Id AS compte_id, a.Name AS compte,
           a.Statut_du_Compte__c AS statut,
           a.Societe_traitante__c AS societe,
           a.Departement_ac__c AS departement,
           c.Id AS contact_id,
           c.FirstName || ' ' || c.LastName AS contact,
           c.Email, c.Phone, c.MobilePhone, c.HomePhone,
           (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices
    FROM v_compte_perimetre a
    JOIN staging_contact c ON c.AccountId = a.Id
    WHERE {ctx.INJOIGNABLE} AND {ctx.CONTACT_JOIGNABLE}
      AND {ctx.CANAL_JOIGNABILITE}
    ORDER BY nb_polices DESC
"""), "v_compte_perimetre + logique propre", "← coordonnées à remonter")


# ══════════════════════════════════════════════════════════
# 3. RÉCUPÉRABLES VIA UN COMPTE LIÉ  — analyse, pas une règle
# ══════════════════════════════════════════════════════════
# Une ligne par PAIRE, donc plus de lignes que de comptes : un compte
# ayant trois proches joignables apparaît trois fois. Ce n'est pas un
# doublon, c'est le choix de la feuille — le courtier veut voir toutes
# les pistes.
# Le compte lié x reste pris dans staging_account : on veut ses
# coordonnées même s'il est hors périmètre de mesure.
cols_partner = ("p.Main_Relation__c AS relation, "
                "p.Lien_avec_medecin__c AS lien_medecin,") if ctx.a_partner else ""
jointure_partner = """
    LEFT JOIN staging_accountpartner p
           ON (p.Primary_Account__c   = a.Id AND p.Secondary_Account__c = x.Id)
           OR (p.Secondary_Account__c = a.Id AND p.Primary_Account__c   = x.Id)
""" if ctx.a_partner else ""

ajouter("injoignables_via_compte_lie", sql(f"""
    SELECT DISTINCT
           a.Id AS compte_id, a.Name AS compte,
           a.Statut_du_Compte__c AS statut,
           a.Societe_traitante__c AS societe,
           a.Departement_ac__c AS departement,
           {cols_partner}
           x.Id AS compte_lie_id, x.Name AS compte_lie,
           x.PersonMobilePhone, x.Phone, x.PersonEmail,
           (SELECT c2.Email FROM staging_contact c2
            WHERE c2.AccountId = x.Id AND TRIM(COALESCE(c2.Email,''))!=''
            LIMIT 1) AS email_contact_du_lie,
           (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices
    FROM v_compte_perimetre a
    JOIN staging_account x ON x.Id != a.Id AND {ctx.LIAISON}
    {jointure_partner}
    WHERE {ctx.INJOIGNABLE}
      AND NOT EXISTS (SELECT 1 FROM staging_contact c
                      WHERE c.AccountId = a.Id AND {ctx.CONTACT_JOIGNABLE})
      AND {ctx.LIE_EXPLOITABLE}
      AND {ctx.CANAL_JOIGNABILITE}
    ORDER BY nb_polices DESC, a.Name
"""), "v_compte_perimetre + logique propre", "← joignables via un proche")


# ══════════════════════════════════════════════════════════
# 4. DOUBLON JOIGNABLE EXISTANT ?  — analyse, pas une règle
# ══════════════════════════════════════════════════════════
# Réécrite le 21.10. L'ancienne version rapprochait sur
# LOWER(TRIM(a.Name)), et LOWER() de SQLite ne replie pas les accents :
# « ANDRÉ » et « André » ne se rapprochaient jamais. Le défaut produisait
# des FAUX NÉGATIFS, donc un résultat rassurant — la feuille sortait
# 0 ligne, ce qui pouvait tout aussi bien dire « aucun jumeau » que
# « aucun jumeau trouvable ».
#
# Elle lit maintenant calc_compte_cle, la table matérialisée de Q07 :
#   nom_norm  — accents repliés, minuscules, ponctuation en espaces
#   joignable — COALESCE sur les sept mêmes champs que config.INJOIGNABLE
#   naissance — date de naissance nettoyée
# Il n'y a donc plus de clé de rapprochement propre à ce fichier.
#
# calc_compte_cle est construite sur v_compte_reel : les compagnies, les
# jeux d'essai et les décédés en sont déjà sortis. Le périmètre de
# travail s'obtient en joignant v_compte_perimetre, et non en recopiant
# sa liste de statuts.
#
# Même exclusion que Q07 : un indépendant et l'entreprise à son nom
# portent le même nom sans être un doublon.
ajouter("injoignables_doublon_possible", sql("""
    WITH injoignables AS (
        SELECT n.Id, n.Name, n.nom_norm, n.naissance
        FROM calc_compte_cle n
        JOIN v_compte_perimetre p ON p.Id = n.Id
        WHERE n.joignable = 0 AND n.nom_norm <> ''
    ),
    joignables AS (
        SELECT n.Id, n.Name, n.nom_norm, n.naissance
        FROM calc_compte_cle n
        WHERE n.joignable = 1 AND n.nom_norm <> ''
    )
    SELECT i.Id AS id_injoignable, i.Name AS nom,
           j.Id AS id_jumeau_joignable, j.Name AS nom_jumeau,
           a.PersonMobilePhone, a.Phone, a.PersonEmail,
           CASE WHEN i.naissance IS NOT NULL AND i.naissance = j.naissance
                THEN 'Nom + date naissance' ELSE 'Nom seul' END
                AS niveau_correspondance
    FROM injoignables i
    JOIN joignables j ON j.nom_norm = i.nom_norm AND j.Id != i.Id
    JOIN staging_account a ON a.Id = j.Id
    WHERE NOT EXISTS (SELECT 1 FROM v_comptes_lies l
                      WHERE l.compte_a = i.Id AND l.compte_b = j.Id)
    ORDER BY niveau_correspondance, nom
"""), "calc_compte_cle (clé normalisée de Q07) + v_compte_perimetre",
   "← candidats à la fusion")


# ══════════════════════════════════════════════════════════
# 5. COMPTES ENTREPRISE SANS CONTACT  — règle Q11
# ══════════════════════════════════════════════════════════
ajouter("entreprises_sans_contact", sql("""
    SELECT a.Id, a.Name,
        a.Statut_du_Compte__c AS statut,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        a.Contact__c AS champ_contact_lookup,
        a.Phone, a.Adresse_e_mail_secondaire__c AS email,
        a.BillingCity AS ville, a.Industry AS secteur,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices,
        a.OwnerId, a.CreatedDate
    FROM v_q11_entreprises_sans_contact v
    JOIN staging_account a ON a.Id = v.Id
    ORDER BY nb_polices DESC, a.CreatedDate DESC
"""), "v_q11_entreprises_sans_contact", "← périmètre de travail")


# ══════════════════════════════════════════════════════════
# 6. POLICES SANS STATUT  — règle Q08
# ══════════════════════════════════════════════════════════
ajouter("polices_sans_statut", sql("""
    SELECT k.Id, k.Name, k.N_de_Police__c, k.N_de_Contrat__c,
        k.Account__c AS compte_id, a.Name AS compte,
        a.Statut_du_Compte__c AS statut_compte,
        k.Type_d_assurance__c AS type_assurance,
        k.Produit__c AS produit, k.Supplier__c AS compagnie,
        k.StartDate__c AS debut, k.EndDate__c AS fin,
        k.Echeance_principale__c AS echeance,
        k.Date_de_resiliation__c AS resiliation,
        k.OwnerId, k.CreatedDate, k.LastModifiedDate
    FROM v_q08_polices_sans_statut v
    JOIN staging_contract k ON k.Id = v.Id
    LEFT JOIN staging_account a ON a.Id = k.Account__c
    ORDER BY k.CreatedDate DESC
"""), "v_q08_polices_sans_statut", "← resiliation renseignée = indice")


# ══════════════════════════════════════════════════════════
# 7. COMPTES SANS POLICE (ni propre, ni via compte lié)  — règle Q12
# ══════════════════════════════════════════════════════════
# La vue écarte les comptes « En négociation » depuis le 21.10 : un
# prospect en cours de négociation n'a pas encore de police, et c'est
# l'état normal de son dossier. Les écartés sont dans la feuille
# suivante.
ajouter("comptes_sans_police", sql("""
    SELECT a.Id, a.Name,
        CASE WHEN a.IsPersonAccount=1 THEN 'Person' ELSE 'Business' END AS nature,
        a.Statut_du_Compte__c AS statut,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        a.AccountSource AS origine,
        (SELECT COUNT(*) FROM staging_opportunity o WHERE o.AccountId=a.Id) AS nb_opportunites,
        (SELECT COUNT(*) FROM staging_opportunity o WHERE o.AccountId=a.Id
            AND UPPER(COALESCE(o.StageName,'')) LIKE '%GAGN%') AS opp_gagnees,
        (SELECT COUNT(*) FROM staging_task t WHERE t.AccountId=a.Id) AS nb_taches,
        (SELECT COUNT(*) FROM staging_event e WHERE e.AccountId=a.Id) AS nb_events,
        a.OwnerId, a.CreatedDate, a.LastModifiedDate
    FROM v_q12_comptes_sans_police v
    JOIN staging_account a ON a.Id = v.Id
    ORDER BY opp_gagnees DESC, nb_opportunites DESC
"""), "v_q12_comptes_sans_police", "← ni police propre, ni via compte lié")


# ══════════════════════════════════════════════════════════
# 7b. DOSSIERS EN NÉGOCIATION SANS POLICE — hors mesure
# ══════════════════════════════════════════════════════════
# Écartés de Q12, pas de la base. Ce n'est pas une anomalie : c'est le
# pipeline commercial. Utile aux courtiers, et nécessaire pour que
# l'exclusion reste comptable.
ajouter("negociation_sans_police", sql("""
    SELECT a.Id, a.Name, v.creation,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        (SELECT COUNT(*) FROM staging_opportunity o WHERE o.AccountId=a.Id) AS nb_opportunites,
        a.CreatedDate
    FROM v_q12_negociation_ecartes v
    JOIN staging_account a ON a.Id = v.Id
    ORDER BY a.CreatedDate DESC
"""), "v_q12_negociation_ecartes", "← hors mesure : pipeline commercial")


# ══════════════════════════════════════════════════════════
# 8. POLICES SANS NUMÉRO  — règle Q02
# ══════════════════════════════════════════════════════════
# Lit la vue. Donc : polices en cours (Active, Contrôle Réception ou
# sans statut), rattachées à un compte du périmètre, LAMal et LCA
# exclues. C'est la liste transmise au métier et elle doit afficher le
# même nombre que le rapport.
ajouter("polices_sans_numero", sql("""
    SELECT k.Id, k.Name,
        k.N_de_Police__c AS num_police,
        k.N_de_Contrat__c AS num_contrat,
        k.N_de_Matricule__c AS matricule,
        k.N_de_Plaque__c AS plaque,
        k.Account__c AS compte_id, a.Name AS compte,
        a.Statut_du_Compte__c AS statut_compte,
        k.Status__c AS statut_police,
        k.Type_d_assurance__c AS type_assurance,
        k.Produit__c AS produit, k.Supplier__c AS compagnie,
        k.StartDate__c AS debut,
        k.OwnerId, k.CreatedDate
    FROM v_q02_polices_sans_numero v
    JOIN staging_contract k ON k.Id = v.Id
    LEFT JOIN staging_account a ON a.Id = k.Account__c
    ORDER BY
        CASE WHEN TRIM(COALESCE(k.N_de_Contrat__c,'')) != '' THEN 0 ELSE 1 END,
        k.CreatedDate DESC
"""), "v_q02_polices_sans_numero", "← mesuré par Q02")


# ══════════════════════════════════════════════════════════
# 8b. POLICES SANS NUMÉRO NON OBTENABLE — LAMal et LCA
# ══════════════════════════════════════════════════════════
# Écartées de la MESURE, pas de la base. Le PO a indiqué que la
# compagnie ne peut pas obtenir ces numéros auprès des assureurs. Si
# cette feuille disparaissait, l'exclusion deviendrait un oubli :
# personne ne saurait plus combien de cas ont été mis de côté, ni
# pourquoi.
ajouter("polices_sans_numero_ecartees", sql("""
    SELECT k.Id, k.Name, v.produit,
        k.Account__c AS compte_id, a.Name AS compte,
        k.Status__c AS statut_police,
        k.Type_d_assurance__c AS type_assurance,
        k.Supplier__c AS compagnie,
        k.StartDate__c AS debut, k.CreatedDate
    FROM v_q02_numero_non_obtenable v
    JOIN staging_contract k ON k.Id = v.Id
    LEFT JOIN staging_account a ON a.Id = k.Account__c
    ORDER BY v.produit, k.CreatedDate DESC
"""), "v_q02_numero_non_obtenable", "← hors mesure : numéro non obtenable")


# ══════════════════════════════════════════════════════════
# 9. COMPTES SANS STATUT  — règle Q05
# ══════════════════════════════════════════════════════════
# Décision du point PO : dossier remis au directeur, repris par un
# administratif au cas par cas. La liste est donc un livrable.
# Sur v_compte_reel via la vue, et non sur le périmètre : un compte sans
# statut ne peut pas passer un filtre de statut.
ajouter("comptes_sans_statut", sql(f"""
    SELECT a.Id, a.Name,
        CASE WHEN a.IsPersonAccount=1 THEN 'Person' ELSE 'Business' END AS nature,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        a.AccountSource AS origine,
        a.Correspondance__c AS canal_prefere,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id
            AND {ctx.POLICE_EN_COURS}) AS nb_polices_en_cours,
        (SELECT COUNT(*) FROM staging_contact c WHERE c.AccountId=a.Id) AS nb_contacts,
        a.OwnerId, a.CreatedDate, a.LastModifiedDate
    FROM v_q05_comptes_sans_statut v
    JOIN staging_account a ON a.Id = v.Id
    ORDER BY nb_polices_en_cours DESC, nb_polices DESC, a.CreatedDate DESC
"""), "v_q05_comptes_sans_statut", "← dossier direction, cas par cas")


# ══════════════════════════════════════════════════════════
# 10. VALEURS MANQUANTES — champs ciblés
# ══════════════════════════════════════════════════════════
cibles = []


def mesurer(objet, champ, table, condition="1=1", perimetre=""):
    r = sql(f"""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN TRIM(COALESCE({champ},'')) = '' THEN 1 ELSE 0 END) AS vides
        FROM {table} WHERE ({condition})
    """).iloc[0]
    total, vides = int(r["total"]), int(r["vides"] or 0)
    cibles.append({
        "objet": objet, "champ": champ,
        "perimetre": perimetre or "tous les enregistrements",
        "total": total, "remplies": total - vides, "vides": vides,
        "taux_remplissage_%": round((total - vides) / total * 100, 1) if total else 0,
    })


# Les populations viennent des vues : sinon les compagnies partenaires
# et les comptes de test d'avant la mise en service écrasent les taux.
mesurer("Account", "a.Statut_du_Compte__c", "v_compte_reel a",
        perimetre="comptes réels")
mesurer("Contract__c", "Echeance_principale__c", "v_police_evaluee",
        perimetre="polices du périmètre")
mesurer("Contract__c", "EndDate__c", "v_police_evaluee",
        perimetre="polices du périmètre")

# Condition corrigée le 21.10. Elle s'écrivait :
#     UPPER(COALESCE(Status__c,'')) LIKE '%RESILI%'
#     OR UPPER(COALESCE(Status__c,'')) LIKE '%RÉSILI%'
# UPPER() de SQLite ne traite que l'ASCII : UPPER('Résiliée') vaut
# 'RéSILIéE'. Le premier motif échoue sur le é, le second parce que LIKE
# ne rapproche pas É et é hors ASCII. Les DEUX motifs ne trouvaient rien
# et le taux était calculé sur une population vide — un pourcentage
# faux, sans erreur. Troisième occurrence du piège de casse.
# 'sili' est purement ASCII : LIKE l'y rapproche sans tenir compte de la
# casse, et le motif traverse Résilié, résiliée, RESILIE et RÉSILIÉE.
mesurer("Contract__c", "Date_de_resiliation__c", "staging_contract",
        condition="COALESCE(Status__c,'') LIKE '%sili%'",
        perimetre="polices au statut Résiliée uniquement")

r = sql(f"""
    SELECT
        SUM(CASE WHEN {ctx.PAR_COURRIER} THEN 1 ELSE 0 END) AS total_courrier,
        SUM(CASE WHEN {ctx.PAR_COURRIER} AND {ctx.SANS_AUCUNE_ADRESSE}
            THEN 1 ELSE 0 END) AS sans_adresse
    FROM v_compte_reel a
""").iloc[0]
total_courrier = int(r["total_courrier"] or 0)
sans_adresse = int(r["sans_adresse"] or 0)
cibles.append({
    "objet": "Account",
    "champ": "Adresse (tous blocs, compte + contact + comptes liés)",
    "perimetre": "comptes réels avec Correspondance = Courrier",
    "total": total_courrier,
    "remplies": total_courrier - sans_adresse,
    "vides": sans_adresse,
    "taux_remplissage_%": round((total_courrier - sans_adresse) / total_courrier * 100, 1)
                          if total_courrier else 0,
})

manquantes = pd.DataFrame(cibles)
print()
print(manquantes.to_string(index=False))
ajouter("valeurs_manquantes", manquantes, "vues de périmètre", "← champs ciblés")

# Vérifié le 07.10 : zéro. Le print n'apparaît que si le chiffre remonte.
if sans_adresse:
    print(f"\n  ⭐ {sans_adresse} comptes à contacter par courrier n'ont aucune adresse")


# ══════════════════════════════════════════════════════════
# CONTRÔLE : chaque feuille de règle vaut le compte de sa vue
# ══════════════════════════════════════════════════════════
# Les feuilles lisent les vues, donc l'égalité est vraie par
# construction. Ce contrôle existe pour le jour où quelqu'un
# réintroduira un filtre « juste pour cette liste ». Il coûte une
# requête par règle et il aurait détecté le 2 595 contre 913.
print("\nContrôle des listes de règle\n" + "─" * 72)
ecarts = []
for feuille, vue in LISTES_DE_REGLE.items():
    if feuille not in feuilles:
        ecarts.append(f"{feuille:<28} feuille absente du classeur")
        continue
    attendu = conn.execute(f"SELECT COUNT(*) FROM {vue}").fetchone()[0]
    obtenu = len(feuilles[feuille])
    if obtenu == attendu:
        print(f"  ✔ {feuille:<28} {obtenu:>6} = {vue}")
    else:
        print(f"  ✖ {feuille:<28} {obtenu:>6} ≠ {attendu} ({vue})")
        ecarts.append(f"{feuille:<28} liste {obtenu}, règle {attendu} ({vue})")

if ecarts:
    conn.close()
    print("\n" + "═" * 72)
    print("FICHIER NON ÉCRIT — une liste contredit sa règle")
    print("═" * 72)
    for e in ecarts:
        print(f"  {e}")
    print("\nLa liste part au métier, le rapport reste interne : une liste")
    print("qui contredit la mesure est pire que pas de liste. Corriger la")
    print("feuille pour qu'elle lise sa vue, puis relancer.")
    sys.exit(1)


# ══════════════════════════════════════════════════════════
# ÉCRITURE
# ══════════════════════════════════════════════════════════
# Nom horodaté : le 21.10, personne ne savait plus laquelle des versions
# de nettoyage_listes.xlsx avait été transmise au métier. Un fichier
# écrasé à chaque exécution ne peut pas servir de pièce justificative.
horodatage = datetime.now().strftime("%Y%m%d_%H%M")
sortie = RACINE / "reports" / f"nettoyage_listes_{horodatage}.xlsx"

# Première feuille du classeur : d'où vient chaque liste. Le
# destinataire peut vérifier lui-même qu'une liste correspond bien au
# chiffre annoncé.
source = pd.DataFrame(provenance)[["feuille", "lignes", "regle", "source"]]

with pd.ExcelWriter(sortie, engine="openpyxl") as writer:
    source.to_excel(writer, sheet_name="_source", index=False)
    for nom, df in feuilles.items():
        df.to_excel(writer, sheet_name=nom[:31], index=False)

conn.close()
print("─" * 72)
print(f"→ {sortie}  ({len(feuilles) + 1} feuilles)\n")