"""
Contrôles métier exploratoires : cohérence, intégrité, cycle de vie.
Lecture seule — produit un diagnostic à l'écran.
"""

import sqlite3
import pandas as pd
from config import DB, Contexte, CHAMPS_TEL, CHAMPS_MAIL

conn = sqlite3.connect(DB)
ctx = Contexte(conn, verbeux=False)
pd.set_option("display.width", None)


def titre(t):
    print(f"\n{'=' * 72}\n{t}\n{'=' * 72}")


def sql(q):
    return pd.read_sql(q, conn)


def doublons(q):
    """Comptages seulement : ni nom, ni téléphone, ni e-mail, ni n° de police
    en console (une console se copie, se colle, finit dans un prompt)."""
    d = sql(q)
    return (f"    {len(d)} valeurs en double, {int(d['n'].sum()) if len(d) else 0} "
            f"enregistrements concernés (détail : requête dans DB Browser)")


def compte(label, requete):
    try:
        n = sql(requete).iloc[0, 0]
        print(f"  {label:<62} {n:>7}")
        return n
    except Exception as e:
        print(f"  {label:<62}   ERREUR : {e}")
        return None


# ══════════════════════════════════════════════════════════════
titre("0. VIABILITÉ DE LA MESURE DE RÉTENTION — CRITIQUE")
# ══════════════════════════════════════════════════════════════
print("\nStatuts des contrats :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Status__c),''),'(vide)') AS statut, COUNT(*) AS n
    FROM staging_contract GROUP BY statut ORDER BY n DESC
""").to_string(index=False))

print("\nRésiliations réellement saisies :")
compte("Contrats avec une date de résiliation", """
    SELECT COUNT(*) FROM staging_contract
    WHERE Date_de_resiliation__c IS NOT NULL AND TRIM(Date_de_resiliation__c) != ''""")
compte("Contrats au total", "SELECT COUNT(*) FROM staging_contract")

print("\nRépartition des résiliations par année :")
print(sql("""
    SELECT SUBSTR(Date_de_resiliation__c,1,4) AS annee, COUNT(*) AS n
    FROM staging_contract
    WHERE Date_de_resiliation__c IS NOT NULL AND TRIM(Date_de_resiliation__c) != ''
    GROUP BY annee ORDER BY annee DESC
""").to_string(index=False))

print("\nÂge des contrats :")
print(sql("""
    SELECT SUBSTR(StartDate__c,1,4) AS annee_signature, COUNT(*) AS n
    FROM staging_contract GROUP BY annee_signature ORDER BY annee_signature DESC
""").to_string(index=False))

print("\nFraîcheur des échéances principales (confirme le non-renouvellement) :")
print(sql("""
    SELECT SUBSTR(Echeance_principale__c,1,4) AS annee_echeance, COUNT(*) AS n
    FROM staging_contract GROUP BY annee_echeance ORDER BY annee_echeance DESC
""").to_string(index=False))


# ══════════════════════════════════════════════════════════════
titre("0 bis. STATUT DU COMPTE — viabilité de l'analyse de churn")
# ══════════════════════════════════════════════════════════════
print("\nRépartition des statuts de compte :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Statut_du_Compte__c),''),'(vide)') AS statut,
           COUNT(*) AS n,
           ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM staging_account), 1) AS pct
    FROM staging_account GROUP BY statut ORDER BY n DESC
""").to_string(index=False))

print("\nStatut professionnel (variable de segmentation) :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Statut__c),''),'(non renseigné)') AS statut_pro,
           COUNT(*) AS n
    FROM staging_account GROUP BY statut_pro ORDER BY n DESC
""").to_string(index=False))

print("\nStatut professionnel × nombre moyen de polices (potentiel cross-selling) :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(a.Statut__c),''),'(non renseigné)') AS statut_pro,
           COUNT(DISTINCT a.Id) AS nb_comptes,
           COUNT(k.Id) AS nb_polices,
           ROUND(COUNT(k.Id) * 1.0 / COUNT(DISTINCT a.Id), 2) AS polices_par_compte
    FROM staging_account a
    LEFT JOIN staging_contract k ON k.Account__c = a.Id
    WHERE a.IsPersonAccount = 1
    GROUP BY statut_pro ORDER BY nb_comptes DESC
""").to_string(index=False))

print(f"\nCohérence statut du compte × polices détenues :")
print(sql(f"""
    SELECT COALESCE(NULLIF(TRIM(a.Statut_du_Compte__c),''),'(vide)') AS statut_compte,
           COUNT(DISTINCT a.Id) AS nb_comptes,
           COUNT(k.Id) AS nb_polices,
           SUM(CASE WHEN {ctx.POLICE_ACTIVE} THEN 1 ELSE 0 END) AS polices_actives
    FROM staging_account a
    LEFT JOIN staging_contract k ON k.Account__c = a.Id
    GROUP BY statut_compte ORDER BY nb_comptes DESC
""").to_string(index=False))

print("\nANOMALIES À SURVEILLER :")
compte("Comptes DISQUALIFIÉS ayant pourtant des polices", """
    SELECT COUNT(DISTINCT a.Id) FROM staging_account a
    JOIN staging_contract k ON k.Account__c = a.Id
    WHERE LOWER(COALESCE(a.Statut_du_Compte__c,'')) LIKE '%disqualifi%'""")
compte("Comptes RÉSILIÉS avec des polices encore actives", f"""
    SELECT COUNT(DISTINCT a.Id) FROM staging_account a
    JOIN staging_contract k ON k.Account__c = a.Id
    WHERE a.Statut_du_Compte__c = 'Résilié'
      AND {ctx.POLICE_ACTIVE}""")
compte("Comptes RÉSILIÉS n'ayant jamais eu de police", """
    SELECT COUNT(*) FROM staging_account a
    WHERE a.Statut_du_Compte__c = 'Résilié'
      AND NOT EXISTS (SELECT 1 FROM staging_contract k WHERE k.Account__c = a.Id)""")

print("\nDATATION DU DÉPART — peut-on reconstituer la date de résiliation ?")
compte("Comptes résiliés au total", """
    SELECT COUNT(*) FROM staging_account
    WHERE Statut_du_Compte__c = 'Résilié'""")
compte("...dont au moins une police porte une date de résiliation", """
    SELECT COUNT(DISTINCT a.Id) FROM staging_account a
    JOIN staging_contract k ON k.Account__c = a.Id
    WHERE a.Statut_du_Compte__c = 'Résilié'
      AND TRIM(COALESCE(k.Date_de_resiliation__c,'')) != ''""")

print("\nRépartition des départs dans le temps :")
print(sql("""
    SELECT SUBSTR(k.Date_de_resiliation__c,1,4) AS annee,
           COUNT(DISTINCT a.Id) AS nb_clients_partis
    FROM staging_account a
    JOIN staging_contract k ON k.Account__c = a.Id
    WHERE a.Statut_du_Compte__c = 'Résilié'
      AND TRIM(COALESCE(k.Date_de_resiliation__c,'')) != ''
    GROUP BY annee ORDER BY annee DESC
""").to_string(index=False))

print("\nTUNNEL DE CONVERSION :")
print(sql("""
    SELECT SUBSTR(CreatedDate,1,4) AS annee_creation,
           COUNT(*) AS comptes_crees,
           SUM(CASE WHEN LOWER(COALESCE(Statut_du_Compte__c,'')) LIKE '%disqualifi%'
               THEN 1 ELSE 0 END) AS disqualifies
    FROM staging_account GROUP BY annee_creation ORDER BY annee_creation DESC
""").to_string(index=False))


# ══════════════════════════════════════════════════════════════
titre("1. ÉCHÉANCES RECALCULÉES SUR L'ANNIVERSAIRE ANNUEL")
# ══════════════════════════════════════════════════════════════
print("Projection jour+mois de Echeance_principale__c sur l'année courante.\n")
print(sql("""
    WITH base AS (
        SELECT Id, SUBSTR(Echeance_principale__c, 6, 5) AS jour_mois
        FROM staging_contract
        WHERE Echeance_principale__c IS NOT NULL
          AND TRIM(Echeance_principale__c) != ''
    ),
    projete AS (
        SELECT *,
            CASE
              WHEN STRFTIME('%Y','now') || '-' || jour_mois >= DATE('now')
              THEN STRFTIME('%Y','now') || '-' || jour_mois
              ELSE CAST(CAST(STRFTIME('%Y','now') AS INT) + 1 AS TEXT) || '-' || jour_mois
            END AS prochaine_echeance
        FROM base
    )
    SELECT
        SUM(CASE WHEN prochaine_echeance <= DATE('now','+30 days') THEN 1 ELSE 0 END) AS dans_30j,
        SUM(CASE WHEN prochaine_echeance <= DATE('now','+60 days') THEN 1 ELSE 0 END) AS dans_60j,
        SUM(CASE WHEN prochaine_echeance <= DATE('now','+90 days') THEN 1 ELSE 0 END) AS dans_90j,
        COUNT(*) AS total_avec_echeance
    FROM projete
""").to_string(index=False))

compte("Polices SANS échéance principale (relance impossible)", """
    SELECT COUNT(*) FROM staging_contract
    WHERE Echeance_principale__c IS NULL OR TRIM(Echeance_principale__c) = ''""")


# ══════════════════════════════════════════════════════════════
titre("2. CONTACTABILITÉ — matrice par nature de compte")
# ══════════════════════════════════════════════════════════════
def contactabilite(label, filtre):
    print(f"\n--- {label}")
    print(sql(f"""
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN ({ctx.A_TEL}) AND ({ctx.A_MAIL}) THEN 1 ELSE 0 END) AS tel_et_mail,
            SUM(CASE WHEN ({ctx.A_TEL}) AND NOT ({ctx.A_MAIL}) THEN 1 ELSE 0 END) AS tel_seul,
            SUM(CASE WHEN NOT ({ctx.A_TEL}) AND ({ctx.A_MAIL}) THEN 1 ELSE 0 END) AS mail_seul,
            SUM(CASE WHEN {ctx.INJOIGNABLE} THEN 1 ELSE 0 END) AS injoignable
        FROM staging_account a WHERE {filtre}
    """).to_string(index=False))


contactabilite("Comptes-personnes", "a.IsPersonAccount = 1")
contactabilite("Comptes entreprise", "a.IsPersonAccount = 0 OR a.IsPersonAccount IS NULL")
contactabilite("Périmètre de travail (actifs, hors courrier/décédés/SAMPLE)", ctx.PERIMETRE)

print("\n--- Contacts (B2B)")
print(sql("""
    SELECT COUNT(*) AS total,
      SUM(CASE WHEN (TRIM(COALESCE(Phone,''))!='' OR TRIM(COALESCE(MobilePhone,''))!=''
                     OR TRIM(COALESCE(HomePhone,''))!='')
               AND TRIM(COALESCE(Email,''))!='' THEN 1 ELSE 0 END) AS tel_et_mail,
      SUM(CASE WHEN TRIM(COALESCE(Phone,''))='' AND TRIM(COALESCE(MobilePhone,''))=''
                AND TRIM(COALESCE(HomePhone,''))='' AND TRIM(COALESCE(Email,''))=''
               THEN 1 ELSE 0 END) AS injoignable
    FROM staging_contact
""").to_string(index=False))

print("\nRedondances et formats :")
compte("Person : mobile identique au domicile", """
    SELECT COUNT(*) FROM staging_account
    WHERE REPLACE(REPLACE(COALESCE(PersonMobilePhone,''),' ',''),'+41','0') =
          REPLACE(REPLACE(COALESCE(PersonHomePhone,''),' ',''),'+41','0')
      AND TRIM(COALESCE(PersonMobilePhone,'')) != ''""")
compte("E-mails sans @ ou sans point", """
    SELECT COUNT(*) FROM staging_account
    WHERE TRIM(COALESCE(PersonEmail,'')) != ''
      AND (PersonEmail NOT LIKE '%@%' OR PersonEmail NOT LIKE '%.%')""")


# ══════════════════════════════════════════════════════════════
titre("3. SOCIÉTÉ TRAITANTE ET DÉPARTEMENTS")
# ══════════════════════════════════════════════════════════════
print("\nRépartition par société traitante :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Societe_traitante__c),''),'(vide)') AS societe,
           COUNT(*) AS n
    FROM staging_account GROUP BY societe ORDER BY n DESC
""").to_string(index=False))

print("\nCroisement société × département :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Societe_traitante__c),''),'(vide)') AS societe,
           COALESCE(NULLIF(TRIM(Departement_ac__c),''),'(vide)') AS departement,
           COUNT(*) AS n
    FROM staging_account
    GROUP BY societe, departement ORDER BY societe, n DESC
""").to_string(index=False))

compte("Comptes sans société traitante", """
    SELECT COUNT(*) FROM staging_account
    WHERE TRIM(COALESCE(Societe_traitante__c,'')) = ''""")
compte("Incohérence Societe_traitante__c vs __pc (person accounts)", """
    SELECT COUNT(*) FROM staging_account WHERE IsPersonAccount = 1
      AND TRIM(COALESCE(Societe_traitante__c,'')) != ''
      AND TRIM(COALESCE(Societe_traitante__pc,'')) != ''
      AND TRIM(Societe_traitante__c) != TRIM(Societe_traitante__pc)""")


# ══════════════════════════════════════════════════════════════
titre("4. INTÉGRITÉ RELATIONNELLE — orphelins réels")
# ══════════════════════════════════════════════════════════════
compte("Contacts sans compte", """
    SELECT COUNT(*) FROM staging_contact
    WHERE AccountId IS NULL OR TRIM(AccountId) = ''""")
compte("Contacts pointant vers un compte INEXISTANT", """
    SELECT COUNT(*) FROM staging_contact c
    WHERE TRIM(COALESCE(c.AccountId,'')) != ''
      AND NOT EXISTS (SELECT 1 FROM staging_account a WHERE a.Id = c.AccountId)""")
compte("Polices sans compte", """
    SELECT COUNT(*) FROM staging_contract
    WHERE Account__c IS NULL OR TRIM(Account__c) = ''""")
compte("Polices pointant vers un compte INEXISTANT", """
    SELECT COUNT(*) FROM staging_contract k
    WHERE TRIM(COALESCE(k.Account__c,'')) != ''
      AND NOT EXISTS (SELECT 1 FROM staging_account a WHERE a.Id = k.Account__c)""")
compte("Opportunités sans compte", """
    SELECT COUNT(*) FROM staging_opportunity
    WHERE AccountId IS NULL OR TRIM(AccountId) = ''""")
compte("Comptes entreprise sans Contact__c renseigné", """
    SELECT COUNT(*) FROM staging_account
    WHERE (IsPersonAccount = 0 OR IsPersonAccount IS NULL)
      AND TRIM(COALESCE(Contact__c,'')) = ''""")
compte("Comptes entreprise sans AUCUN contact rattaché", """
    SELECT COUNT(*) FROM staging_account a
    WHERE (a.IsPersonAccount = 0 OR a.IsPersonAccount IS NULL)
      AND NOT EXISTS (SELECT 1 FROM staging_contact c WHERE c.AccountId = a.Id)""")
compte("Comptes sans aucune police (directe)", """
    SELECT COUNT(*) FROM staging_account a
    WHERE NOT EXISTS (SELECT 1 FROM staging_contract k WHERE k.Account__c = a.Id)""")
compte("Comptes sans police NI sur un compte lié", f"""
    SELECT COUNT(*) FROM staging_account a WHERE {ctx.SANS_AUCUNE_POLICE}""")


# ══════════════════════════════════════════════════════════════
titre("5. COHÉRENCE DES POLICES")
# ══════════════════════════════════════════════════════════════
compte("Fin antérieure au début", """
    SELECT COUNT(*) FROM staging_contract
    WHERE EndDate__c IS NOT NULL AND StartDate__c IS NOT NULL
      AND EndDate__c < StartDate__c""")
compte("Date de résiliation mais statut non résilié", """
    SELECT COUNT(*) FROM staging_contract
    WHERE TRIM(COALESCE(Date_de_resiliation__c,'')) != ''
      AND LOWER(COALESCE(Status__c,'')) NOT LIKE '%sili%'
      AND LOWER(COALESCE(Status__c,'')) NOT LIKE '%sili%'""")
compte("Statut résilié mais aucune date de résiliation", """
    SELECT COUNT(*) FROM staging_contract
    WHERE (LOWER(COALESCE(Status__c,'')) LIKE '%sili%'
           OR LOWER(COALESCE(Status__c,'')) LIKE '%sili%')
      AND TRIM(COALESCE(Date_de_resiliation__c,'')) = ''""")
compte("Polices sans compagnie (Supplier__c vide)", """
    SELECT COUNT(*) FROM staging_contract
    WHERE TRIM(COALESCE(Supplier__c,'')) = ''""")
compte("Polices sans n° de police", """
    SELECT COUNT(*) FROM staging_contract
    WHERE TRIM(COALESCE(N_de_Police__c,'')) = ''""")

print("\nDoublons de n° de police :")
print(doublons("""
    SELECT N_de_Police__c, COUNT(*) AS n FROM staging_contract
    WHERE TRIM(COALESCE(N_de_Police__c,'')) != ''
    GROUP BY LOWER(TRIM(N_de_Police__c)) HAVING COUNT(*) > 1
"""))

print("\nCompagnies :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Supplier__c),''),'(vide)') AS compagnie, COUNT(*) AS n
    FROM staging_contract GROUP BY LOWER(TRIM(Supplier__c)) ORDER BY n DESC LIMIT 40
""").to_string(index=False))


# ══════════════════════════════════════════════════════════════
titre("6. PORTEFEUILLE ET COURTIERS")
# ══════════════════════════════════════════════════════════════
print("\nPolices détenues par utilisateur (inactifs en premier) :")
print(sql("""
    SELECT u.Name AS courtier, u.IsActive AS actif, COUNT(*) AS nb_polices
    FROM staging_contract k
    LEFT JOIN staging_user u ON u.Id = k.OwnerId
    GROUP BY u.Name, u.IsActive
    ORDER BY u.IsActive, nb_polices DESC
""").to_string(index=False))

compte("Comptes détenus par un utilisateur inactif", """
    SELECT COUNT(*) FROM staging_account a
    JOIN staging_user u ON u.Id = a.OwnerId WHERE u.IsActive = 0""")


# ══════════════════════════════════════════════════════════════
titre("7. PERSONNES DÉCÉDÉES")
# ══════════════════════════════════════════════════════════════
compte("Comptes marqués décédés", """
    SELECT COUNT(*) FROM staging_account WHERE Decede__pc = 1""")
print("\nPolices rattachées à une personne décédée, par statut :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(k.Status__c),''),'(vide)') AS statut, COUNT(*) AS n
    FROM staging_contract k
    JOIN staging_account a ON a.Id = k.Account__c
    WHERE a.Decede__pc = 1
    GROUP BY statut ORDER BY n DESC
""").to_string(index=False))

print("\nDates de naissance aberrantes :")
compte("Naissance dans le futur", """
    SELECT COUNT(*) FROM staging_account
    WHERE PersonBirthdate IS NOT NULL AND PersonBirthdate > DATE('now')""")
compte("Âge supérieur à 110 ans", """
    SELECT COUNT(*) FROM staging_account
    WHERE PersonBirthdate IS NOT NULL AND PersonBirthdate < DATE('now','-110 years')""")
compte("Comptes-personnes sans date de naissance", """
    SELECT COUNT(*) FROM staging_account
    WHERE IsPersonAccount = 1 AND PersonBirthdate IS NULL""")


# ══════════════════════════════════════════════════════════════
titre("8. PIPELINE COMMERCIAL")
# ══════════════════════════════════════════════════════════════
print("\nOpportunités par étape :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(StageName),''),'(vide)') AS etape, COUNT(*) AS n
    FROM staging_opportunity GROUP BY etape ORDER BY n DESC
""").to_string(index=False))

compte("Opportunités ouvertes dont la date de clôture est dépassée", """
    SELECT COUNT(*) FROM staging_opportunity
    WHERE CloseDate < DATE('now')
      AND LOWER(COALESCE(StageName,'')) NOT LIKE '%gagn%'
      AND LOWER(COALESCE(StageName,'')) NOT LIKE '%perdu%'
      AND LOWER(COALESCE(StageName,'')) NOT LIKE '%closed%'""")
compte("Opportunités sans montant", """
    SELECT COUNT(*) FROM staging_opportunity WHERE Amount IS NULL""")

print("\nLeads par statut :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(Status),''),'(vide)') AS statut, COUNT(*) AS n
    FROM staging_lead GROUP BY statut ORDER BY n DESC
""").to_string(index=False))

print("\nOrigine de la piste (Lead) :")
print(sql("""
    SELECT COALESCE(NULLIF(TRIM(LeadSource),''),'(vide)') AS origine, COUNT(*) AS n
    FROM staging_lead GROUP BY origine ORDER BY n DESC LIMIT 15
""").to_string(index=False))
compte("Comptes avec Recommandation__c renseigné", """
    SELECT COUNT(*) FROM staging_account
    WHERE TRIM(COALESCE(Recommandation__c,'')) != ''""")
compte("Comptes avec AccountSource renseigné", """
    SELECT COUNT(*) FROM staging_account
    WHERE TRIM(COALESCE(AccountSource,'')) != ''""")


# ══════════════════════════════════════════════════════════════
titre("9. DOUBLONS")
# ══════════════════════════════════════════════════════════════
print("\nPersonnes : même nom + même date de naissance")
print(doublons("""
    SELECT Name, PersonBirthdate, COUNT(*) AS n
    FROM staging_account WHERE IsPersonAccount = 1 AND PersonBirthdate IS NOT NULL
    GROUP BY LOWER(TRIM(Name)), PersonBirthdate HAVING COUNT(*) > 1
"""))

print("\nEntreprises : même nom normalisé")
print(doublons("""
    SELECT Name, COUNT(*) AS n
    FROM staging_account
    WHERE (IsPersonAccount = 0 OR IsPersonAccount IS NULL)
      AND TRIM(COALESCE(Name,'')) != ''
    GROUP BY LOWER(TRIM(Name)) HAVING COUNT(*) > 1
"""))

print("\nTéléphones normalisés en double")
print(doublons("""
    WITH tels AS (
        SELECT REPLACE(REPLACE(REPLACE(REPLACE(
                 COALESCE(NULLIF(TRIM(PersonMobilePhone),''),
                          NULLIF(TRIM(Phone),''), ''),' ',''),'+41','0'),'0041','0'),'-','') AS tel
        FROM staging_account
    )
    SELECT tel, COUNT(*) AS n FROM tels
    WHERE tel != '' GROUP BY tel HAVING COUNT(*) > 1
"""))

print("\nE-mails en double")
print(doublons("""
    SELECT LOWER(TRIM(PersonEmail)) AS email, COUNT(*) AS n
    FROM staging_account
    WHERE TRIM(COALESCE(PersonEmail,'')) != ''
    GROUP BY LOWER(TRIM(PersonEmail)) HAVING COUNT(*) > 1
"""))

conn.close()
print("\n\nContrôles terminés.")