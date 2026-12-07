-- =====================================================================
--  Définitions métier validées le 07.10.2026
--  Source de vérité des contrôles qualité. Aucune règle n'est réécrite
--  ailleurs : les comptages et les dashboards lisent ces vues.
--
--  À RELANCER après chaque chargement : charger() fait un DROP TABLE,
--  et une vue sur une table absente échoue jusqu'à son retour.
-- =====================================================================

-- ── Périmètre ────────────────────────────────────────────────────────
-- Comptes réels : hors compagnies partenaires, hors jeux d'essai,
-- créés après la mise en service, personnes vivantes.
-- La date de coupure : avant le 01.09.2023, seuls des comptes de test.
-- Le préfixe d'Id : les compagnies d'assurance, stockées comme comptes.
-- substr() et non DATE() : les dates-heures Salesforce finissent par
-- +0000, que les fonctions de date de SQLite ne reconnaissent pas.

DROP VIEW IF EXISTS v_compte_reel;
CREATE VIEW v_compte_reel AS
SELECT a.*
FROM staging_account a
WHERE a.Id NOT LIKE '001CIE0000%'
  AND a.Name NOT LIKE '%SAMPLE%'
  AND a.Name NOT LIKE '%test%'
  AND a.Name NOT LIKE '%inacti%'
  AND substr(a.CreatedDate, 1, 10) >= '2023-09-01'
  AND COALESCE(a.Decede__pc, 0) = 0;

-- Périmètre de travail : les comptes réels dont le statut nous concerne.
DROP VIEW IF EXISTS v_compte_perimetre;
CREATE VIEW v_compte_perimetre AS
SELECT a.*
FROM v_compte_reel a
WHERE a.Statut_du_Compte__c IN (
          'Actif',
          'Ne_pas_contacter',
          'À l''étranger',
          'En négociation'
      );

-- Polices évaluables par les contrôles qui joignent le compte.
DROP VIEW IF EXISTS v_police_evaluee;
CREATE VIEW v_police_evaluee AS
SELECT c.*
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c;


-- ── Q01 · Comptes sans aucun moyen de contact, à 3 niveaux ───────────
DROP VIEW IF EXISTS v_q01_injoignables;
CREATE VIEW v_q01_injoignables AS
SELECT a.Id, a.Name, substr(a.CreatedDate, 1, 10) AS creation,
       a.Statut_du_Compte__c AS statut
FROM v_compte_perimetre a
WHERE (a.Correspondance__c IS NULL OR a.Correspondance__c = 'E-mail')
  AND COALESCE(
          a.Phone, a.Telephone_Mobile_2__c, a.PersonHomePhone,
          a.PersonMobilePhone, a.Adresse_e_mail_secondaire__c,
          a.Business_Email__c, a.PersonEmail
      ) IS NULL
  -- Aucun contact rattaché joignable
  AND NOT EXISTS (
      SELECT 1 FROM staging_contact c
      WHERE c.AccountId = a.Id
        AND COALESCE(c.Phone, c.HomePhone, c.MobilePhone, c.Email) IS NOT NULL
  )
  -- Aucun compte lié joignable — le compte courant est le principal
  AND NOT EXISTS (
      SELECT 1 FROM staging_accountpartner ap
      JOIN staging_account a2 ON a2.Id = ap.Secondary_Account__c
      WHERE ap.Primary_Account__c = a.Id
        AND ( (a2.Correspondance__c IS NOT NULL
               AND a2.Correspondance__c <> 'E-mail')
              OR COALESCE(a2.Phone, a2.Telephone_Mobile_2__c,
                          a2.PersonHomePhone, a2.PersonMobilePhone,
                          a2.Adresse_e_mail_secondaire__c,
                          a2.Business_Email__c, a2.PersonEmail) IS NOT NULL )
  )
  -- Aucun compte lié joignable — le compte courant est le secondaire
  AND NOT EXISTS (
      SELECT 1 FROM staging_accountpartner ap
      JOIN staging_account a2 ON a2.Id = ap.Primary_Account__c
      WHERE ap.Secondary_Account__c = a.Id
        AND ( (a2.Correspondance__c IS NOT NULL
               AND a2.Correspondance__c <> 'E-mail')
              OR COALESCE(a2.Phone, a2.Telephone_Mobile_2__c,
                          a2.PersonHomePhone, a2.PersonMobilePhone,
                          a2.Adresse_e_mail_secondaire__c,
                          a2.Business_Email__c, a2.PersonEmail) IS NOT NULL )
  );


-- ── Q02 · Polices en cours sans numéro de police ─────────────────────
--  Définition arrêtée au point PO du 21.10.2026. Le compteur vit dans
--  v_q02_exclusion_resume, jamais ici : un nombre écrit dans un
--  commentaire survit aux données et finit par mentir.
--
--  PÉRIMÈTRE. Toutes les polices concernées, internes comprises.
--
--  EXCLUSION LAMal / LCA. La compagnie ne peut pas obtenir ces numéros
--  auprès des assureurs. Ce ne sont donc pas des anomalies corrigeables,
--  et les compter dans une règle à cible zéro la condamne au rouge
--  perpétuel. Elles sont écartées de la MESURE, pas de la base : elles
--  restent listées par v_q02_numero_non_obtenable et dénombrées par
--  v_q02_exclusion_resume. Une exclusion qu'on ne peut plus compter
--  n'est pas une exclusion, c'est un oubli.
--
--  LIKE et non = : le produit est au milieu du libellé. LIKE ignore la
--  casse sur l'ASCII, donc « lamal » et « LAMAL » sont pris aussi.
--
--  COALESCE(Name,'') : une police sans libellé reste DANS la règle.
--  Sans le COALESCE, NULL NOT LIKE '…' vaut NULL, donc faux, et la
--  police disparaîtrait silencieusement de la mesure.
--
--  IS NULL et non TRIM(COALESCE(...)) = '' : on conserve strictement la
--  définition qui a produit le 917 annoncé au métier. Le cas de la
--  chaîne vide n'est pas supposé, il est mesuré par
--  v_q02_controle_chaine_vide.

DROP VIEW IF EXISTS v_q02_controle_chaine_vide;
DROP VIEW IF EXISTS v_q02_exclusion_resume;
DROP VIEW IF EXISTS v_q02_numero_non_obtenable;
DROP VIEW IF EXISTS v_q02_polices_sans_numero;

CREATE VIEW v_q02_polices_sans_numero AS
SELECT c.Id,
       c.Name,
       c.Status__c           AS statut_police,
       a.Name                AS compte,
       a.Statut_du_Compte__c AS statut_compte
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c
WHERE c.N_de_Police__c IS NULL
  AND (c.Status__c = 'Active'
       OR c.Status__c = 'Contrôle Réception'
       OR c.Status__c IS NULL)
  AND COALESCE(c.Name, '') NOT LIKE '%LAMal%'
  AND COALESCE(c.Name, '') NOT LIKE '%LCA%';

-- Les écartées, pour mémoire : même population, filtre inversé.
-- produit : LAMal l'emporte si le libellé porte les deux motifs.
CREATE VIEW v_q02_numero_non_obtenable AS
SELECT c.Id,
       c.Name,
       c.Status__c           AS statut_police,
       a.Name                AS compte,
       CASE WHEN COALESCE(c.Name, '') LIKE '%LAMal%' THEN 'LAMal'
            ELSE 'LCA' END   AS produit
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c
WHERE c.N_de_Police__c IS NULL
  AND (c.Status__c = 'Active'
       OR c.Status__c = 'Contrôle Réception'
       OR c.Status__c IS NULL)
  AND (COALESCE(c.Name, '') LIKE '%LAMal%'
       OR COALESCE(c.Name, '') LIKE '%LCA%');

-- Le total doit toujours égaler mesurees + non_obtenables. Si l'égalité
-- se rompt un jour, c'est qu'un libellé échappe aux deux filtres.
CREATE VIEW v_q02_exclusion_resume AS
SELECT (SELECT COUNT(*) FROM v_q02_polices_sans_numero)  AS mesurees,
       (SELECT COUNT(*) FROM v_q02_numero_non_obtenable) AS non_obtenables,
       (SELECT COUNT(*) FROM v_q02_polices_sans_numero)
     + (SELECT COUNT(*) FROM v_q02_numero_non_obtenable) AS total_sans_numero;

-- Contrôle : IS NULL ne voit pas une chaîne vide. Si cette vue renvoie
-- des lignes, Q02 sous-compte depuis le 07.10 et la définition du vide
-- doit passer à TRIM(COALESCE(N_de_Police__c,'')) = ''.
CREATE VIEW v_q02_controle_chaine_vide AS
SELECT c.Id,
       c.Name,
       c.Status__c AS statut_police
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c
WHERE c.N_de_Police__c IS NOT NULL
  AND TRIM(c.N_de_Police__c) = ''
  AND (c.Status__c = 'Active'
       OR c.Status__c = 'Contrôle Réception'
       OR c.Status__c IS NULL);


-- ── Q03 · Polices sans compte rattaché ───────────────────────────────
-- Pas de filtre de périmètre : sans compte, il n'y a rien à filtrer.
-- Vérifié le 07.10 : aucun cas de compte supprimé sous ses polices.
DROP VIEW IF EXISTS v_q03_polices_sans_compte;
CREATE VIEW v_q03_polices_sans_compte AS
SELECT c.Id, c.Name, c.N_de_Police__c, c.Status__c, c.Supplier__c
FROM staging_contract c
LEFT JOIN staging_account a ON a.Id = c.Account__c
WHERE a.Id IS NULL;


-- ── Q05 · Comptes réels sans statut ──────────────────────────────────
-- Sur v_compte_reel et non v_compte_perimetre : par définition, un compte
-- sans statut ne peut pas passer le filtre de statut.
DROP VIEW IF EXISTS v_q05_comptes_sans_statut;
CREATE VIEW v_q05_comptes_sans_statut AS
SELECT a.Id, a.Name, substr(a.CreatedDate, 1, 10) AS creation
FROM v_compte_reel a
WHERE a.Statut_du_Compte__c IS NULL;


-- ── Q08 · Polices sans statut ────────────────────────────────────────
DROP VIEW IF EXISTS v_q08_polices_sans_statut;
CREATE VIEW v_q08_polices_sans_statut AS
SELECT c.Id, c.Name, a.Name AS compte, a.Statut_du_Compte__c AS statut_compte
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c
WHERE c.Status__c IS NULL;


-- ── Q09 · Polices actives sans compagnie ─────────────────────────────
DROP VIEW IF EXISTS v_q09_polices_sans_compagnie;
CREATE VIEW v_q09_polices_sans_compagnie AS
SELECT c.Id, c.Name, a.Name AS compte, a.Statut_du_Compte__c AS statut_compte
FROM staging_contract c
JOIN v_compte_perimetre a ON a.Id = c.Account__c
WHERE c.Supplier__c IS NULL
  AND (c.Status__c = 'Active'
       OR c.Status__c = 'Contrôle Réception'
       OR c.Status__c IS NULL);


-- ── Q11 · Comptes entreprise sans aucun contact ──────────────────────
DROP VIEW IF EXISTS v_q11_entreprises_sans_contact;
CREATE VIEW v_q11_entreprises_sans_contact AS
SELECT a.Id, a.Name, a.Statut_du_Compte__c AS statut
FROM v_compte_perimetre a
WHERE COALESCE(a.IsPersonAccount, 0) = 0
  AND NOT EXISTS (
      SELECT 1 FROM staging_contact ct WHERE ct.AccountId = a.Id
  );


-- ── Q12 · Comptes sans police, ni sur eux ni sur un compte lié ───────
--  EXCLUSION PROPRE À LA RÈGLE, décidée le 21.10.2026 : les comptes au
--  statut « En négociation ». Un prospect en cours de négociation n'a
--  pas encore de police, et c'est l'état normal de son dossier, pas un
--  défaut de donnée. Les compter revenait à mesurer le pipeline
--  commercial comme une anomalie.
--
--  TROISIÈME exclusion propre à une règle, et non une modification du
--  périmètre. La distinction est essentielle : un compte en négociation
--  reste dans le périmètre, donc toujours compté par Q01 s'il est
--  injoignable, par Q07 s'il est en doublon, par Q11 s'il n'a aucun
--  contact. Il ne sort que de Q12.
--
--  Rendue nécessaire par le changement de paramétrage du 21.10 : un
--  compte créé depuis une opportunité reçoit automatiquement le statut
--  En négociation. L'afflux de comptes neufs sans police devient donc
--  continu, et sans cette exclusion Q12 montait indéfiniment sans
--  qu'une seule donnée ne se dégrade.

-- Population de référence de Q12, et NON un périmètre.
-- Le nom est long à dessein : « hors_negociation » ne peut pas être pris
-- pour le périmètre par un lecteur pressé, alors qu'un nom court le
-- pourrait — et le périmètre, lui, contient bien les comptes en
-- négociation.
-- <> et non COALESCE(...) <> : v_compte_perimetre ne retient que quatre
-- statuts explicites, le champ ne peut pas y être nul. Casse exacte,
-- sans LOWER() — qui ne traite pas les majuscules accentuées.
DROP VIEW IF EXISTS v_q12_negociation_ecartes;
DROP VIEW IF EXISTS v_q12_comptes_sans_police;
DROP VIEW IF EXISTS v_compte_perimetre_hors_negociation;

CREATE VIEW v_compte_perimetre_hors_negociation AS
SELECT a.*
FROM v_compte_perimetre a
WHERE a.Statut_du_Compte__c <> 'En négociation';

-- La règle lit la population de référence : l'exclusion est écrite une
-- fois, et le numérateur comme le dénominateur en héritent.
CREATE VIEW v_q12_comptes_sans_police AS
SELECT a.Id, a.Name, substr(a.CreatedDate, 1, 10) AS creation,
       a.Statut_du_Compte__c AS statut
FROM v_compte_perimetre_hors_negociation a
WHERE NOT EXISTS (
          SELECT 1 FROM staging_contract c WHERE c.Account__c = a.Id
      )
  AND NOT EXISTS (
          SELECT 1 FROM staging_accountpartner ap
          JOIN staging_contract c ON c.Account__c = ap.Secondary_Account__c
          WHERE ap.Primary_Account__c = a.Id
      )
  AND NOT EXISTS (
          SELECT 1 FROM staging_accountpartner ap
          JOIN staging_contract c ON c.Account__c = ap.Primary_Account__c
          WHERE ap.Secondary_Account__c = a.Id
      );

-- Les écartés, pour mémoire. Une exclusion qu'on ne peut plus compter
-- n'est pas une exclusion, c'est un oubli : cette vue dit combien de
-- dossiers en négociation attendent leur première police — information
-- commerciale utile, et non anomalie.
-- Seul autre endroit où la chaîne apparaît : c'est le complément exact
-- de la vue ci-dessus, les deux doivent rester cohérents.
CREATE VIEW v_q12_negociation_ecartes AS
SELECT a.Id, a.Name, substr(a.CreatedDate, 1, 10) AS creation
FROM v_compte_perimetre a
WHERE a.Statut_du_Compte__c = 'En négociation'
  AND NOT EXISTS (
          SELECT 1 FROM staging_contract c WHERE c.Account__c = a.Id
      )
  AND NOT EXISTS (
          SELECT 1 FROM staging_accountpartner ap
          JOIN staging_contract c ON c.Account__c = ap.Secondary_Account__c
          WHERE ap.Primary_Account__c = a.Id
      )
  AND NOT EXISTS (
          SELECT 1 FROM staging_accountpartner ap
          JOIN staging_contract c ON c.Account__c = ap.Primary_Account__c
          WHERE ap.Secondary_Account__c = a.Id
      );


-- ── Q14 · Polices aux dates incohérentes ─────────────────────────────
-- Les deux conditions sont comptées ensemble, le métier ne les distingue
-- pas. Elles restent séparables par la colonne incoherence.
DROP VIEW IF EXISTS v_q14_dates_incoherentes;
CREATE VIEW v_q14_dates_incoherentes AS
SELECT c.Id, c.Name, c.Account__c,
       c.StartDate__c, c.EndDate__c, c.Echeance_principale__c,
       CASE WHEN c.StartDate__c > c.EndDate__c
                 AND c.StartDate__c > c.Echeance_principale__c THEN 'Les deux'
            WHEN c.StartDate__c > c.EndDate__c THEN 'Début après fin'
            ELSE 'Début après échéance' END AS incoherence
FROM staging_contract c
WHERE c.Account__c IS NOT NULL
  AND (c.StartDate__c > c.EndDate__c
       OR c.StartDate__c > c.Echeance_principale__c);

-- ── Comptes liés entre eux via AccountPartner__c ─────────────────────
-- Un indépendant et l'entreprise à son nom sont DEUX comptes volontairement
-- distincts, reliés par un partenariat. Ils portent le même nom, donc tout
-- rapprochement par nom les voit comme un doublon — ils n'en sont pas un.
-- Vue symétrique : la paire est trouvée dans les deux sens.
DROP VIEW IF EXISTS v_comptes_lies;
CREATE VIEW v_comptes_lies AS
SELECT p.Primary_Account__c   AS compte_a,
       p.Secondary_Account__c AS compte_b
FROM staging_accountpartner p
WHERE TRIM(COALESCE(p.Primary_Account__c, ''))   != ''
  AND TRIM(COALESCE(p.Secondary_Account__c, '')) != ''
UNION
SELECT p.Secondary_Account__c AS compte_a,
       p.Primary_Account__c   AS compte_b
FROM staging_accountpartner p
WHERE TRIM(COALESCE(p.Primary_Account__c, ''))   != ''
  AND TRIM(COALESCE(p.Secondary_Account__c, '')) != '';