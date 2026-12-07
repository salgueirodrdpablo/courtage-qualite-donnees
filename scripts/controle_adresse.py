"""
Analyse de complétude des adresses sur les comptes.
Sortie : console + reports/adresses_manquantes.xlsx

Toutes les requêtes aliasent staging_account en « a » et utilisent les
expressions préfixées de config.py — plus de double jeu avec et sans alias.
Le périmètre COMPTE_REEL est appliqué partout : les compagnies d'assurance
partenaires et les comptes de test n'ont aucune raison d'avoir une adresse
client, et les laisser faussait tous les taux.
"""

import sqlite3
import pandas as pd
from config import DB, Contexte

conn = sqlite3.connect(DB)
ctx = Contexte(conn, verbeux=False)
pd.set_option("display.width", None)
pd.set_option("display.max_rows", None)

BLOCS = ctx.blocs_ok
if not BLOCS:
    print("Aucun bloc d'adresse complet dans l'extraction — arrêt.")
    raise SystemExit(1)

COMPLET = ctx.adresse_complete_globale("a.")   # au moins un bloc complet
PARTIEL = ctx.bloc_partiel_global("a.")        # au moins un champ rempli
REEL    = ctx.COMPTE_REEL

feuilles = {}
sql = lambda q: pd.read_sql(q, conn)


def rempli(champ, prefixe="a."):
    return f"TRIM(COALESCE({prefixe}{champ},'')) != ''"


def bloc_partiel(champs, prefixe="a."):
    au_moins_un = " OR ".join(rempli(c, prefixe) for c in champs)
    return f"(({au_moins_un}) AND NOT {ctx.bloc_complet(champs, prefixe)})"


# ══════════════════════════════════════════════════════════
print("=" * 78)
print("1. SYNTHÈSE GLOBALE — comptes réels")
print("=" * 78)
print(sql(f"""
    SELECT
        COUNT(*) AS total_comptes,
        SUM(CASE WHEN {COMPLET} THEN 1 ELSE 0 END) AS avec_adresse_complete,
        SUM(CASE WHEN NOT {COMPLET} AND {PARTIEL} THEN 1 ELSE 0 END)
            AS adresse_partielle,
        SUM(CASE WHEN NOT {PARTIEL} THEN 1 ELSE 0 END) AS aucune_adresse
    FROM staging_account a
    WHERE {REEL}
""").to_string(index=False))


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("2. PAR RECORD TYPE")
print("=" * 78)

par_type = sql(f"""
    SELECT
        COALESCE(rt.Name, '(inconnu)') AS record_type,
        CASE WHEN a.IsPersonAccount = 1 THEN 'Person' ELSE 'Business' END AS nature,
        COUNT(*) AS total,
        SUM(CASE WHEN {ctx.ADRESSE_COMPTE} THEN 1 ELSE 0 END) AS complete,
        SUM(CASE WHEN NOT {ctx.ADRESSE_COMPTE} AND {PARTIEL} THEN 1 ELSE 0 END)
            AS partielle,
        SUM(CASE WHEN NOT {PARTIEL} THEN 1 ELSE 0 END) AS aucune
    FROM staging_account a
    LEFT JOIN staging_recordtype rt ON rt.Id = a.RecordTypeId
    WHERE {REEL}
    GROUP BY record_type, nature
    ORDER BY aucune DESC
""")
print(par_type.to_string(index=False))
feuilles["par_record_type"] = par_type


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("3. DÉTAIL PAR BLOC D'ADRESSE")
print("=" * 78)

lignes = []
for nom, champs in BLOCS.items():
    df = sql(f"""
        SELECT
            CASE WHEN a.IsPersonAccount = 1 THEN 'Person' ELSE 'Business' END AS nature,
            COUNT(*) AS total,
            SUM(CASE WHEN {ctx.bloc_complet(champs, 'a.')} THEN 1 ELSE 0 END) AS complet,
            SUM(CASE WHEN {bloc_partiel(champs)} THEN 1 ELSE 0 END) AS partiel,
            SUM(CASE WHEN {rempli(champs[0])} THEN 1 ELSE 0 END) AS a_rue,
            SUM(CASE WHEN {rempli(champs[1])} THEN 1 ELSE 0 END) AS a_npa,
            SUM(CASE WHEN {rempli(champs[2])} THEN 1 ELSE 0 END) AS a_ville,
            SUM(CASE WHEN {rempli(champs[3])} THEN 1 ELSE 0 END) AS a_pays
        FROM staging_account a
        WHERE {REEL}
        GROUP BY nature
    """)
    df.insert(0, "bloc", nom)
    lignes.append(df)

detail = pd.concat(lignes, ignore_index=True)
print(detail.to_string(index=False))
feuilles["detail_par_bloc"] = detail


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("4. QUEL BLOC PORTE L'ADRESSE UTILISABLE ?")
print("=" * 78)

cas = " ".join(f"WHEN {ctx.bloc_complet(champs, 'a.')} THEN '{nom}'"
               for nom, champs in BLOCS.items())
porteur = sql(f"""
    SELECT
        CASE {cas} ELSE '(aucun bloc complet)' END AS bloc_porteur,
        CASE WHEN a.IsPersonAccount = 1 THEN 'Person' ELSE 'Business' END AS nature,
        COUNT(*) AS nb
    FROM staging_account a
    WHERE {REEL}
    GROUP BY bloc_porteur, nature ORDER BY nb DESC
""")
print(porteur.to_string(index=False))
print(f"\n(Ordre de priorité : {' > '.join(BLOCS)})")
feuilles["bloc_porteur"] = porteur


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("5. QUALITÉ DES NPA SUISSES")
print("=" * 78)

for nom, champs in BLOCS.items():
    npa, pays = champs[1], champs[3]
    r = sql(f"""
        SELECT
            SUM(CASE WHEN {rempli(npa)} THEN 1 ELSE 0 END) AS renseignes,
            SUM(CASE WHEN {rempli(npa)}
                 AND (LENGTH(TRIM(a.{npa})) != 4 OR TRIM(a.{npa}) GLOB '*[^0-9]*')
                THEN 1 ELSE 0 END) AS non_conformes
        FROM staging_account a
        WHERE {REEL}
          AND (TRIM(COALESCE(a.{pays},'')) = ''
               OR UPPER(TRIM(a.{pays})) IN ('CH','SUISSE','SWITZERLAND','SCHWEIZ'))
    """).iloc[0]
    print(f"  {nom:<16} {int(r['renseignes'] or 0):>6} NPA  →  "
          f"{int(r['non_conformes'] or 0):>5} non conformes (≠ 4 chiffres)")


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("6. COMPTES SANS ADRESSE — même via contact ou compte lié")
print("=" * 78)

liste = sql(f"""
    SELECT a.Id, a.Name,
        CASE WHEN a.IsPersonAccount=1 THEN 'Person' ELSE 'Business' END AS nature,
        COALESCE(rt.Name, '(inconnu)') AS record_type,
        a.Statut_du_Compte__c AS statut,
        a.Societe_traitante__c AS societe,
        a.Departement_ac__c AS departement,
        a.Correspondance__c AS canal_prefere,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id
            AND {ctx.POLICE_ACTIVE}) AS nb_polices_actives,
        a.OwnerId, a.CreatedDate, a.LastModifiedDate
    FROM staging_account a
    LEFT JOIN staging_recordtype rt ON rt.Id = a.RecordTypeId
    WHERE {ctx.SANS_AUCUNE_ADRESSE} AND {REEL}
    ORDER BY nb_polices_actives DESC, nb_polices DESC
""")
print(f"{len(liste)} comptes réels sans aucune adresse exploitable")
print(f"  dont {len(liste[liste['nb_polices_actives'] > 0])} avec des polices actives "
      "← les plus critiques")
feuilles["sans_adresse"] = liste

courrier = sql(f"""
    SELECT a.Id, a.Name, a.Correspondance__c AS canal,
        a.Statut_du_Compte__c AS statut,
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id
            AND {ctx.POLICE_ACTIVE}) AS nb_polices_actives
    FROM staging_account a
    WHERE {ctx.PAR_COURRIER} AND {ctx.SANS_AUCUNE_ADRESSE} AND {REEL}
    ORDER BY nb_polices_actives DESC
""")
# Vérifié le 07.10 : zéro. Le message n'apparaît que si le chiffre remonte.
if len(courrier):
    print(f"\n  ⭐ {len(courrier)} comptes dont le canal déclaré est le COURRIER "
          "mais sans adresse — contradiction interne")
    feuilles["courrier_sans_adresse"] = courrier
else:
    print("\n  Aucun compte « par courrier » sans adresse — contrôle conforme.")


# ══════════════════════════════════════════════════════════
print("\n" + "=" * 78)
print("7. ADRESSES PARTIELLES — récupérables à peu de frais")
print("=" * 78)

partielles = sql(f"""
    SELECT a.Id, a.Name,
        CASE WHEN a.IsPersonAccount=1 THEN 'Person' ELSE 'Business' END AS nature,
        a.Statut_du_Compte__c AS statut,
        {", ".join(f"a.{c}" for champs in BLOCS.values() for c in champs)},
        (SELECT COUNT(*) FROM staging_contract k WHERE k.Account__c=a.Id) AS nb_polices
    FROM staging_account a
    WHERE NOT {ctx.ADRESSE_COMPTE} AND {PARTIEL} AND {REEL}
    ORDER BY nb_polices DESC
""")
print(f"{len(partielles)} comptes avec une adresse incomplète")
feuilles["adresses_partielles"] = partielles


# ══════════════════════════════════════════════════════════
sortie = "reports/adresses_manquantes.xlsx"
with pd.ExcelWriter(sortie, engine="openpyxl") as writer:
    for nom, df in feuilles.items():
        df.to_excel(writer, sheet_name=nom[:31], index=False)

conn.close()
print(f"\n→ {sortie}")