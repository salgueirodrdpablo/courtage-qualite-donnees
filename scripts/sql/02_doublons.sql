-- =====================================================================
--  Q07 · Doublons de comptes
--
--  Principe : quatre niveaux de certitude plutôt qu'une liste unique.
--  L'administration traite les certains sans réfléchir, et n'arbitre que
--  les probables. Une liste non hiérarchisée ne se traite jamais.
--
--  Périmètre : v_compte_reel et NON v_compte_perimetre. Un doublon a
--  souvent un exemplaire Actif et un exemplaire Résilié ou sans statut :
--  filtrer sur le statut ferait disparaître la moitié de chaque paire.
--
--  EXCLUSION MÉTIER (15.10.2026) : les comptes liés entre eux via
--  AccountPartner__c ne sont PAS des doublons. Un indépendant et
--  l'entreprise à son nom portent le même nom, souvent la même adresse
--  e-mail et le même NPA — ce sont deux comptes volontairement distincts
--  et explicitement reliés dans le CRM. Les fusionner serait une erreur
--  irréversible.
--  C'est aussi une mise en cohérence : config.py traite déjà les comptes
--  liés comme une seule entité pour la joignabilité (Q01) et pour la
--  détention de polices (Q12). Q07 était la seule règle à les voir comme
--  deux comptes indépendants.
--  Dépend de v_comptes_lies, définie dans 00_vues.sql.
--
--  EXCLUSIONS MÉTIER (23.11.2026) : les quatre niveaux écartent les paires
--  de calc_q07_exclusion = comptes liés + Étude Exemple & Associés (nom
--  différent) + Régie Exemple (sauf nom ET adresse identiques) + mineur lié à
--  un parent lui-même lié à son entreprise. Détail par règle :
--  v_q07_exclusion_resume_regles.
--
--  NORMALISATION (révisée le 15.10.2026) : le repliement des accents se
--  faisait par vingt-huit REPLACE imbriqués dans une seule expression.
--  Cette forme atteint la limite de profondeur de l'analyseur SQLite :
--  selon la version compilée, elle passe ou renvoie « parser stack
--  overflow », sans rien indiquer d'autre. Elle est donc remplacée par
--  une suite d'UPDATE sur une table matérialisée : chaque instruction est
--  triviale à analyser, l'ajout d'un caractère est une ligne, et le
--  résultat est identique.
--
--  PERFORMANCE : le nom normalisé est matérialisé une fois par exécution
--  dans calc_compte_cle, avec ses index. Sans cela, l'exclusion des
--  comptes liés — une sous-requête corrélée par ligne — le recalculerait
--  des millions de fois. v_compte_cle reste disponible, en vue sur cette
--  table, pour que rien en aval ne change.
-- =====================================================================

-- ── Attributs de rapprochement, sans normalisation ───────────────────
DROP VIEW IF EXISTS v_compte_norm;
CREATE VIEW v_compte_norm AS
SELECT
    a.Id,
    a.Name,
    COALESCE(a.IsPersonAccount, 0)        AS est_personne,
    a.Statut_du_Compte__c                 AS statut,
    substr(a.CreatedDate, 1, 10)          AS creation,
    NULLIF(TRIM(a.PersonBirthdate), '')   AS naissance,

    LOWER(TRIM(COALESCE(
        NULLIF(TRIM(a.PersonEmail), ''),
        NULLIF(TRIM(a.Business_Email__c), ''),
        NULLIF(TRIM(a.Adresse_e_mail_secondaire__c), '')
    )))                                   AS mail,

    COALESCE(
        NULLIF(TRIM(a.BillingPostalCode), ''),
        NULLIF(TRIM(a.PersonMailingPostalCode), '')
    )                                     AS npa,

    (SELECT COUNT(*) FROM staging_contract c
      WHERE c.Account__c = a.Id)          AS nb_polices,
    (SELECT COUNT(*) FROM staging_contact ct
      WHERE ct.AccountId = a.Id)          AS nb_contacts,
    CASE WHEN COALESCE(
             a.Phone, a.Telephone_Mobile_2__c, a.PersonHomePhone,
             a.PersonMobilePhone, a.Adresse_e_mail_secondaire__c,
             a.Business_Email__c, a.PersonEmail
         ) IS NOT NULL THEN 1 ELSE 0 END  AS joignable
FROM v_compte_reel a;


-- ── Clé de rapprochement, matérialisée puis normalisée pas à pas ──────
DROP TABLE IF EXISTS calc_compte_cle;
CREATE TABLE calc_compte_cle AS
SELECT n.*, TRIM(COALESCE(n.Name, '')) AS nom_norm
FROM v_compte_norm n;

-- Repliement des accents, minuscules ET majuscules. LOWER() de SQLite ne
-- touche pas aux caractères accentués : sans ces lignes, « Müller » et
-- « Muller » ne se rapprochent jamais — alors que c'est précisément une
-- des causes de doublon. Ajouter un caractère = ajouter une ligne.
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'é', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'É', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'è', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'È', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ê', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ê', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ë', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ë', 'e');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'à', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'À', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'â', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Â', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ä', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ä', 'a');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'î', 'i');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Î', 'i');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ï', 'i');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ï', 'i');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ô', 'o');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ô', 'o');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ö', 'o');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ö', 'o');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ù', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ù', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'û', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Û', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ü', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ü', 'u');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'ç', 'c');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, 'Ç', 'c');

-- Minuscules, puis ponctuation en espaces, puis espaces multiples réduits.
UPDATE calc_compte_cle SET nom_norm = LOWER(nom_norm);
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '-', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '.', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '''', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, ',', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '    ', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '   ', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '  ', ' ');
UPDATE calc_compte_cle SET nom_norm = REPLACE(nom_norm, '  ', ' ');
UPDATE calc_compte_cle SET nom_norm = TRIM(nom_norm);

CREATE INDEX ix_calc_cle_nom      ON calc_compte_cle(nom_norm);
CREATE INDEX ix_calc_cle_nom_nais ON calc_compte_cle(nom_norm, naissance);
CREATE INDEX ix_calc_cle_nom_npa  ON calc_compte_cle(nom_norm, npa);
CREATE INDEX ix_calc_cle_mail     ON calc_compte_cle(mail);
CREATE INDEX ix_calc_cle_id       ON calc_compte_cle(Id);

-- ── Mots du nom (révisé le 02.11.2026) ────────────────────────────────
-- Un mot par ligne, sans doublon, sans les particules et formes
-- juridiques qui ne distinguent personne (« de », « von », « SA »…).
-- Sert au niveau 2 : une adresse e-mail partagée ne prouve un doublon que
-- si les NOMS concordent. Voir le niveau 2 plus bas.
DROP TABLE IF EXISTS calc_compte_mot;
CREATE TABLE calc_compte_mot AS
WITH RECURSIVE decoupe(Id, mot, reste) AS (
    SELECT Id, '', nom_norm || ' ' FROM calc_compte_cle WHERE nom_norm <> ''
    UNION ALL
    SELECT Id,
           substr(reste, 1, instr(reste, ' ') - 1),
           substr(reste, instr(reste, ' ') + 1)
    FROM decoupe WHERE reste <> ''
)
SELECT DISTINCT Id, mot FROM decoupe
WHERE mot <> ''
  AND mot NOT IN ('de', 'du', 'des', 'la', 'le', 'les', 'di', 'da', 'dos',
                  'del', 'della', 'von', 'van', 'der', 'den', 'et', 'y',
                  'sa', 'sarl', 'ag', 'gmbh', 'sas', 'ltd', 'cie', 'co');
CREATE INDEX ix_calc_mot_id  ON calc_compte_mot(Id);
CREATE INDEX ix_calc_mot_mot ON calc_compte_mot(mot, Id);

ALTER TABLE calc_compte_cle ADD COLUMN nb_mots INTEGER;
UPDATE calc_compte_cle SET nb_mots =
    (SELECT COUNT(*) FROM calc_compte_mot w WHERE w.Id = calc_compte_cle.Id);

-- Paires de comptes qui partagent une adresse e-mail, avec la
-- concordance de leurs noms. Matérialisée : peu de lignes, et lue deux
-- fois (niveau 2 et liste des foyers).
--   noms_concordants = 1 si les noms ont au moins MIN(2, mots de A, mots
--   de B) mots en commun : « Jean Dupont » / « Dupont Jean » oui ;
--   « Jean Dupont » / « Jean-Pierre Dupont » oui ; « Dupont » / « Jean
--   Dupont » oui ; « Marie Dupont » / « Jean Dupont » NON (un seul mot
--   commun, le nom de famille : c'est le cas typique du couple).
DROP TABLE IF EXISTS calc_paire_mail;
CREATE TABLE calc_paire_mail AS
SELECT a.Id AS id_a, b.Id AS id_b, a.mail,
       (SELECT COUNT(*) FROM calc_compte_mot wa
          JOIN calc_compte_mot wb ON wb.mot = wa.mot AND wb.Id = b.Id
         WHERE wa.Id = a.Id)                           AS mots_communs,
       a.nb_mots AS mots_a, b.nb_mots AS mots_b,
       (a.naissance IS NOT NULL AND a.naissance = b.naissance) AS meme_naissance,
       EXISTS (SELECT 1 FROM v_comptes_lies l
                WHERE l.compte_a = a.Id AND l.compte_b = b.Id) AS lies
FROM calc_compte_cle a
JOIN calc_compte_cle b ON b.mail = a.mail AND b.Id <> a.Id
WHERE a.mail IS NOT NULL AND a.mail <> '';
ALTER TABLE calc_paire_mail ADD COLUMN noms_concordants INTEGER;
UPDATE calc_paire_mail SET noms_concordants =
    (mots_a > 0 AND mots_b > 0
     AND mots_communs >= MIN(2, mots_a, mots_b));
CREATE INDEX ix_calc_paire_mail ON calc_paire_mail(id_a);

-- Compatibilité : tout ce qui lisait v_compte_cle continue de marcher.
DROP VIEW IF EXISTS v_compte_cle;
CREATE VIEW v_compte_cle AS SELECT * FROM calc_compte_cle;


-- ── Paires qui ne sont JAMAIS des doublons (règles métier du 23.11.2026) ─
-- calc_q07_exclusion = comptes liés (v_comptes_lies) + trois règles :
--   R1 « Étude Exemple & Associés » : un compte dont la civilité (champ
--      Salutation, extrait depuis le 23.11) est cette étude partage l'e-mail et
--      l'adresse de l'étude avec d'autres clients. Pas un doublon si le
--      NOM est différent.
--   R2 « Régie Exemple » : les comptes dont le nom commence par Régie Exemple
--      (gérance) partagent e-mail et adresse. Pas un doublon, SAUF nom
--      TOTALEMENT identique ET adresse EXACTEMENT identique (rue, NPA,
--      localité).
--   R3 Bébé → parent → cabinet : un mineur (y compris à naître) lié à un
--      parent, lui-même lié à son cabinet ou son entreprise, n'est ni un
--      doublon ni un lien manquant de ce compte professionnel.
-- Les paires sont stockées dans les deux sens. Le motif sert au contrôle
-- (v_q07_exclusion_resume_regles).
DROP TABLE IF EXISTS calc_q07_exclusion;
CREATE TABLE calc_q07_exclusion (compte_a TEXT, compte_b TEXT, motif TEXT);

INSERT INTO calc_q07_exclusion
SELECT compte_a, compte_b, 'comptes liés' FROM v_comptes_lies;

-- Attributs utiles aux règles
DROP TABLE IF EXISTS calc_q07_attr;
CREATE TABLE calc_q07_attr AS
SELECT c.Id, c.nom_norm, c.mail, c.npa, c.naissance, c.est_personne,
       TRIM(COALESCE(a.Name, '')) AS nom_exact,
       LOWER(TRIM(COALESCE(NULLIF(TRIM(a.BillingStreet), ''), a.PersonMailingStreet, '')))
         || '|' || LOWER(TRIM(COALESCE(NULLIF(TRIM(a.BillingPostalCode), ''),
                                        a.PersonMailingPostalCode, '')))
         || '|' || LOWER(TRIM(COALESCE(NULLIF(TRIM(a.BillingCity), ''),
                                        a.PersonMailingCity, ''))) AS adresse_exacte,
       CASE WHEN LOWER(COALESCE(a.Salutation, '')) LIKE '%etude%exemple%'
            THEN 1 ELSE 0 END AS etude_ex,
       CASE WHEN c.nom_norm LIKE 'regie exemple%' THEN 1 ELSE 0 END AS regie
FROM calc_compte_cle c
JOIN staging_account a ON a.Id = c.Id;
CREATE INDEX ix_q07_attr_id   ON calc_q07_attr(Id);
CREATE INDEX ix_q07_attr_mail ON calc_q07_attr(mail);
CREATE INDEX ix_q07_attr_npa  ON calc_q07_attr(npa);
CREATE INDEX ix_q07_attr_nom  ON calc_q07_attr(nom_norm);

-- R1 — Étude Exemple & Associés, noms différents
INSERT INTO calc_q07_exclusion
SELECT x.Id, y.Id, 'R1 Étude Exemple & Associés, nom différent'
FROM calc_q07_attr x
JOIN calc_q07_attr y ON y.Id <> x.Id
 AND (y.mail = x.mail OR y.npa = x.npa)
WHERE x.etude_ex = 1 AND x.nom_norm <> y.nom_norm;
INSERT INTO calc_q07_exclusion
SELECT compte_b, compte_a, motif FROM calc_q07_exclusion
WHERE motif LIKE 'R1%';

-- R2 — Régie Exemple, sauf nom totalement identique ET adresse exactement identique
INSERT INTO calc_q07_exclusion
SELECT x.Id, y.Id, 'R2 Régie Exemple'
FROM calc_q07_attr x
JOIN calc_q07_attr y ON y.Id <> x.Id
 AND (y.mail = x.mail OR y.npa = x.npa OR y.nom_norm = x.nom_norm)
WHERE x.regie = 1
  AND NOT (x.nom_exact = y.nom_exact AND x.adresse_exacte = y.adresse_exacte
           AND x.adresse_exacte <> '||');
INSERT INTO calc_q07_exclusion
SELECT compte_b, compte_a, motif FROM calc_q07_exclusion
WHERE motif = 'R2 Régie Exemple';

-- R3 — mineur (ou à naître) → parent → compte professionnel
INSERT INTO calc_q07_exclusion
SELECT DISTINCT m.Id, e.Id, 'R3 mineur → parent → entreprise'
FROM calc_q07_attr m
JOIN v_comptes_lies l1 ON l1.compte_a = m.Id
JOIN v_comptes_lies l2 ON l2.compte_a = l1.compte_b AND l2.compte_b <> m.Id
JOIN calc_q07_attr e ON e.Id = l2.compte_b AND e.est_personne IN (0, '0', 'false', 'False')
WHERE m.est_personne IN (1, '1', 'true', 'True')
  AND m.naissance IS NOT NULL
  AND substr(m.naissance, 1, 10) > date('now', '-18 years');
INSERT INTO calc_q07_exclusion
SELECT compte_b, compte_a, motif FROM calc_q07_exclusion
WHERE motif LIKE 'R3%';

CREATE INDEX ix_q07_excl ON calc_q07_exclusion(compte_a, compte_b);

DROP VIEW IF EXISTS v_q07_exclusion_resume_regles;
CREATE VIEW v_q07_exclusion_resume_regles AS
SELECT motif, COUNT(*) / 2 AS paires
FROM calc_q07_exclusion GROUP BY motif ORDER BY paires DESC;


-- ── Les groupes de doublons, par niveau de certitude ─────────────────
-- Un compte peut apparaître à plusieurs niveaux : c'est voulu, ça montre
-- la force des indices. Le comptage se fait sur la vue de résumé.
--
-- Lecture de la clause EXISTS, identique aux quatre niveaux : un compte
-- n'est retenu que s'il partage sa clé avec AU MOINS UN autre compte qui
-- ne lui est PAS lié. Si tous ses homologues du groupe lui sont liés, il
-- sort de la liste. Cette formulation traite correctement les groupes de
-- plus de deux comptes, là où un simple « écarter les paires liées »
-- laisserait passer un vrai doublon caché dans un groupe de trois.

DROP VIEW IF EXISTS v_q07_doublons;
CREATE VIEW v_q07_doublons AS

-- Niveau 1 — même nom et même date de naissance. Aucun doute.
SELECT '1. Certain — nom + date de naissance' AS niveau,
       n.nom_norm || ' | ' || n.naissance     AS cle,
       n.Id, n.Name, n.statut, n.creation, n.naissance, n.mail, n.npa,
       n.est_personne, n.nb_polices, n.nb_contacts, n.joignable
FROM calc_compte_cle n
JOIN (
    SELECT nom_norm, naissance
    FROM calc_compte_cle
    WHERE est_personne = 1 AND nom_norm <> '' AND naissance IS NOT NULL
    GROUP BY nom_norm, naissance HAVING COUNT(*) > 1
) g ON g.nom_norm = n.nom_norm AND g.naissance = n.naissance
WHERE EXISTS (
    SELECT 1 FROM calc_compte_cle m
    WHERE m.nom_norm = n.nom_norm AND m.naissance = n.naissance
      AND m.est_personne = 1 AND m.Id <> n.Id
      AND NOT EXISTS (SELECT 1 FROM calc_q07_exclusion l
                      WHERE l.compte_a = n.Id AND l.compte_b = m.Id)
)

UNION ALL

-- Niveau 2 — même adresse e-mail ET identité concordante (révisé le
-- 02.11.2026). Une adresse partagée n'est PAS une preuve à elle seule :
-- couples, parents et enfants, employés d'une même entreprise, clients
-- d'une même fiduciaire partagent une boîte. Elle ne compte que si les
-- noms concordent (voir calc_paire_mail) OU si la date de naissance est
-- la même — ce second cas rattrape le changement de nom (mariage).
-- Les adresses partagées entre noms différents sortent de Q07 et vont
-- dans v_q07_mail_partage : foyers ou groupes probables, pas doublons.
SELECT '2. Certain — même e-mail, nom ou naissance concordants', n.mail,
       n.Id, n.Name, n.statut, n.creation, n.naissance, n.mail, n.npa,
       n.est_personne, n.nb_polices, n.nb_contacts, n.joignable
FROM calc_compte_cle n
WHERE EXISTS (
    SELECT 1 FROM calc_paire_mail p
    WHERE p.id_a = n.Id AND p.lies = 0
      AND (p.noms_concordants = 1 OR p.meme_naissance = 1)
      AND NOT EXISTS (SELECT 1 FROM calc_q07_exclusion l
                      WHERE l.compte_a = p.id_a AND l.compte_b = p.id_b)
)

UNION ALL

-- Niveau 3 — même nom et même code postal. Très probable.
SELECT '3. Probable — nom + NPA', n.nom_norm || ' | ' || n.npa,
       n.Id, n.Name, n.statut, n.creation, n.naissance, n.mail, n.npa,
       n.est_personne, n.nb_polices, n.nb_contacts, n.joignable
FROM calc_compte_cle n
JOIN (
    SELECT nom_norm, npa FROM calc_compte_cle
    WHERE nom_norm <> '' AND npa IS NOT NULL
    GROUP BY nom_norm, npa HAVING COUNT(*) > 1
) g ON g.nom_norm = n.nom_norm AND g.npa = n.npa
WHERE EXISTS (
    SELECT 1 FROM calc_compte_cle m
    WHERE m.nom_norm = n.nom_norm AND m.npa = n.npa AND m.Id <> n.Id
      AND NOT EXISTS (SELECT 1 FROM calc_q07_exclusion l
                      WHERE l.compte_a = n.Id AND l.compte_b = m.Id)
)

UNION ALL

-- Niveau 4 — même nom seulement. À vérifier à l'œil : les homonymes
-- existent. Noms courts écartés pour limiter le bruit.
SELECT '4. À vérifier — nom seul', n.nom_norm,
       n.Id, n.Name, n.statut, n.creation, n.naissance, n.mail, n.npa,
       n.est_personne, n.nb_polices, n.nb_contacts, n.joignable
FROM calc_compte_cle n
JOIN (
    SELECT nom_norm FROM calc_compte_cle
    WHERE nom_norm <> '' AND length(nom_norm) > 5
    GROUP BY nom_norm HAVING COUNT(*) > 1
) g ON g.nom_norm = n.nom_norm
WHERE EXISTS (
    SELECT 1 FROM calc_compte_cle m
    WHERE m.nom_norm = n.nom_norm AND m.Id <> n.Id
      AND NOT EXISTS (SELECT 1 FROM calc_q07_exclusion l
                      WHERE l.compte_a = n.Id AND l.compte_b = m.Id)
);


-- ── Résumé : un compte, son niveau d'indice le plus fort ─────────────
-- C'est cette vue qui donne le compteur de Q07 et qui sert à l'arbitrage.
DROP VIEW IF EXISTS v_q07_doublons_resume;
CREATE VIEW v_q07_doublons_resume AS
SELECT Id, Name,
       MIN(niveau)      AS niveau,
       MIN(cle)         AS cle,
       MAX(statut)      AS statut,
       MAX(creation)    AS creation,
       MAX(nb_polices)  AS nb_polices,
       MAX(nb_contacts) AS nb_contacts,
       MAX(joignable)   AS joignable
FROM v_q07_doublons
GROUP BY Id;


-- ── Contrôle de l'exclusion ──────────────────────────────────────────
-- Les paires de comptes LIÉS entre eux qui se seraient rapprochées sans
-- l'exclusion, avec le critère qui les rapprochait. Ce ne sont pas des
-- doublons, mais c'est le chiffre qui justifie la baisse du compteur, et
-- il sera redemandé en restitution finale.
-- Les motifs ne sont PAS exclusifs : une paire de même nom au même NPA
-- apparaît sous deux motifs. C'est voulu — on veut savoir par quels
-- critères chaque paire se rapprochait.
DROP VIEW IF EXISTS v_q07_paires_liees_meme_nom;
DROP VIEW IF EXISTS v_q07_paires_liees_exclues;
CREATE VIEW v_q07_paires_liees_exclues AS
SELECT 'e-mail identique'      AS motif,
       a.Id   AS compte_a_id, a.Name AS compte_a_nom,
       b.Id   AS compte_b_id, b.Name AS compte_b_nom,
       a.mail AS valeur_commune
FROM v_comptes_lies l
JOIN calc_compte_cle a ON a.Id = l.compte_a
JOIN calc_compte_cle b ON b.Id = l.compte_b
WHERE a.Id < b.Id
  AND a.mail IS NOT NULL AND a.mail <> '' AND a.mail = b.mail

UNION ALL

SELECT 'nom identique',
       a.Id, a.Name, b.Id, b.Name, a.nom_norm
FROM v_comptes_lies l
JOIN calc_compte_cle a ON a.Id = l.compte_a
JOIN calc_compte_cle b ON b.Id = l.compte_b
WHERE a.Id < b.Id
  AND a.nom_norm <> '' AND a.nom_norm = b.nom_norm

UNION ALL

SELECT 'nom + NPA identiques',
       a.Id, a.Name, b.Id, b.Name, a.nom_norm || ' | ' || a.npa
FROM v_comptes_lies l
JOIN calc_compte_cle a ON a.Id = l.compte_a
JOIN calc_compte_cle b ON b.Id = l.compte_b
WHERE a.Id < b.Id
  AND a.nom_norm <> '' AND a.nom_norm = b.nom_norm
  AND a.npa IS NOT NULL AND a.npa = b.npa;

-- Le tableau à montrer : combien de paires écartées, par critère.
DROP VIEW IF EXISTS v_q07_exclusion_resume;
CREATE VIEW v_q07_exclusion_resume AS
SELECT motif, COUNT(*) AS paires
FROM v_q07_paires_liees_exclues
GROUP BY motif
ORDER BY paires DESC;

-- ── Adresses e-mail partagées entre noms différents (02.11.2026) ─────
-- Sorties de Q07 par la révision du niveau 2. Ce ne sont pas des
-- doublons mais des FOYERS ou GROUPES probables : à rapprocher de
-- AccountPartner__c (lies = 0 : liaison absente du CRM) et de
-- l'équipement au niveau du foyer. Une ligne par paire.
DROP VIEW IF EXISTS v_q07_mail_partage;
CREATE VIEW v_q07_mail_partage AS
SELECT a.Id AS compte_a_id, a.Name AS compte_a_nom,
       b.Id AS compte_b_id, b.Name AS compte_b_nom,
       p.mail, p.mots_communs, p.lies
FROM calc_paire_mail p
JOIN calc_compte_cle a ON a.Id = p.id_a
JOIN calc_compte_cle b ON b.Id = p.id_b
WHERE p.id_a < p.id_b
  AND p.noms_concordants = 0 AND p.meme_naissance = 0;