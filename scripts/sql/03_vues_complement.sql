-- =====================================================================
--  Vues complémentaires : Q16, Q17
--  Dépend de 00_vues.sql (v_compte_reel). À lancer après lui.
--
--  Rejoué par quality_checks.recreer_vues() après chaque chargement :
--  load.py fait un DROP TABLE, ce qui casse toute vue qui s'appuie
--  dessus jusqu'à sa recréation.
-- =====================================================================

-- ── Ménage · Q13 retirée du référentiel le 12.10.2026 ────────────────
-- Supplier__c est alimenté par un Flow, donc normalisé à la source : la
-- règle mesurait un risque qui ne se matérialise pas ici. Le DROP reste
-- dans ce fichier pour effacer la vue des bases déjà créées — sans lui,
-- v_q13_variantes_compagnie survivrait indéfiniment dans courtage.db.
DROP VIEW IF EXISTS v_q13_variantes_compagnie;

-- ── Q10 retirée du référentiel le 19.10.2026 ─────────────────────────
-- Décision du point PO : la propriété d'un enregistrement n'est plus une
-- notion métier. Le nouveau CRM n'attribuera plus un compte ni une police
-- à une personne unique. Les DROP restent à demeure pour effacer les vues
-- des bases déjà créées.
DROP VIEW IF EXISTS v_q10_resume;
DROP VIEW IF EXISTS v_q10_proprietaire_inactif;

-- ---------------------------------------------------------------------------
-- Tâches ouvertes — DÉFINITION CANONIQUE des statuts de clôture
-- ---------------------------------------------------------------------------
-- Paramétrage de Task.Status vérifié dans Salesforce le 14.10.2026 :
--   actives     : Not Started, Open, Completed
--   désactivées : Terminé, In Progress, Non démarré
--
-- ⚠️ « Terminé » est un LIBELLÉ d'interface, désactivé et porté par zéro
-- enregistrement. Un filtre Status != 'Terminé' n'exclut donc rien : c'est
-- ce qui a fait transférer 175 tâches au lieu des seules tâches ouvertes
-- lors de la réassignation du 07.10.
--
-- NOT IN volontaire plutôt qu'une liste de statuts ouverts : tout statut
-- nouveau ou inconnu est alors compté comme OUVERT, donc visible, plutôt
-- qu'ignoré en silence. Une valeur de liste de choix ajoutée demain
-- apparaîtra dans les anomalies au lieu de disparaître des comptages.
--
-- Cette liste est la seule définition de la clôture dans tout le projet.
-- config.py (STATUTS_TACHE_CLOTUREE) doit rester identique.
DROP VIEW IF EXISTS v_tache_ouverte;
CREATE VIEW v_tache_ouverte AS
SELECT t.*
FROM staging_task t
WHERE TRIM(COALESCE(t.Status, '')) NOT IN ('Completed', 'Terminé', 'Terminée', 'Closed');

-- ---------------------------------------------------------------------------
-- Q16 : échéances ouvertes détenues par un utilisateur inactif
-- ---------------------------------------------------------------------------
-- Population de référence : v_tache_ouverte, et non staging_task. Rapporté
-- à l'ensemble des tâches dont l'immense majorité est close, le taux serait
-- rassurant et sans signification ; rapporté aux tâches ouvertes, il dit
-- quelle part du travail en cours n'a plus de responsable.
--
-- Pas de filtre de périmètre : une échéance ouverte sans responsable est
-- une anomalie en soi, quel que soit l'état du compte rattaché.
-- cree_le permet de distinguer le résidu historique du flux récent.
DROP VIEW IF EXISTS v_q16_taches_proprietaire_inactif;
CREATE VIEW v_q16_taches_proprietaire_inactif AS
SELECT t.Id                         AS tache_id,
       t.Subject                    AS objet,
       TRIM(COALESCE(t.Status, '')) AS statut,
       t.ActivityDate               AS echeance,
       substr(t.CreatedDate, 1, 10) AS cree_le,
       t.OwnerId                    AS proprietaire_id,
       u.Name                       AS proprietaire,
       t.AccountId                  AS compte_id,
       t.WhatId                     AS enregistrement_lie
FROM v_tache_ouverte t
JOIN staging_user u ON u.Id = t.OwnerId
WHERE COALESCE(u.IsActive, 1) = 0;

-- Vue de travail pour l'arbitrage : un propriétaire par ligne.
-- C'est elle qui tranche entre « un cas isolé » et « défaut de processus
-- de sortie », donc la formulation de la recommandation à la direction.
DROP VIEW IF EXISTS v_q16_resume;
CREATE VIEW v_q16_resume AS
SELECT proprietaire,
       COUNT(*) AS taches_ouvertes,
       MIN(CASE WHEN TRIM(COALESCE(echeance, '')) != '' THEN echeance END)
                AS echeance_la_plus_ancienne,
       SUM(CASE WHEN TRIM(COALESCE(echeance, '')) != ''
                 AND echeance < date('now') THEN 1 ELSE 0 END)
                AS deja_depassees,
       SUM(CASE WHEN TRIM(COALESCE(echeance, '')) = '' THEN 1 ELSE 0 END)
                AS sans_echeance
FROM v_q16_taches_proprietaire_inactif
GROUP BY proprietaire
ORDER BY taches_ouvertes DESC;

-- ---------------------------------------------------------------------------
-- Q17 : tâches portant une valeur de statut désactivée
-- ---------------------------------------------------------------------------
-- Une valeur désactivée reste portée par les enregistrements existants et
-- reste écrivable par l'API et par un Flow. Ce n'est donc PAS un défaut de
-- paramétrage mais une donnée périmée : seule une reprise la corrige.
-- C'est ce qui distingue cette règle de Q06, retirée le 07.10 parce
-- qu'elle décrivait une liste de choix mal paramétrée.
--
-- Porte sur staging_task et non sur v_tache_ouverte : « Terminé » est une
-- valeur désactivée ET close, elle doit rester comptée ici.
--
-- La liste ci-dessous est la DÉFINITION CANONIQUE ; config.py
-- (STATUTS_TACHE_DESACTIVES) doit rester identique.
DROP VIEW IF EXISTS v_q17_statut_tache_desactive;
CREATE VIEW v_q17_statut_tache_desactive AS
SELECT t.Id                         AS tache_id,
       TRIM(COALESCE(t.Status, '')) AS statut,
       CASE TRIM(COALESCE(t.Status, ''))
            WHEN 'Non démarré' THEN 'Not Started'
            WHEN 'Terminé'     THEN 'Completed'
            WHEN 'In Progress' THEN 'Open'
            ELSE '(inconnu)'
       END                          AS valeur_cible,
       substr(t.CreatedDate, 1, 10) AS cree_le,
       t.Subject                    AS objet,
       t.OwnerId                    AS proprietaire_id,
       t.AccountId                  AS compte_id
FROM staging_task t
WHERE TRIM(COALESCE(t.Status, '')) IN ('Non démarré', 'In Progress', 'Terminé');

-- Résidu historique ou flux encore actif ? C'est la question qui décide
-- si une reprise en masse tient ou se re-dégrade toute seule.
DROP VIEW IF EXISTS v_q17_resume;
CREATE VIEW v_q17_resume AS
SELECT statut,
       valeur_cible,
       substr(cree_le, 1, 7) AS mois_creation,
       COUNT(*)              AS taches
FROM v_q17_statut_tache_desactive
GROUP BY statut, valeur_cible, mois_creation
ORDER BY statut, mois_creation;

-- ---------------------------------------------------------------------------
-- Q18 : rattachement des échéances aux comptes (révision du 03.12.2026)
-- ---------------------------------------------------------------------------
-- Une échéance ouverte compte pour un compte si elle lui est rattachée par :
--   · AccountId (comme avant) ;
--   · la police, l'opportunité ou le devis posé en WhatId (AccountId vide pour
--     un objet personnalisé comme Contract__c) ;
--   · son contact principal (WhoId) appartenant à ce compte ;
--   · un contact AJOUTÉ à la tâche (activités partagées, TaskRelation, IsWhat
--     faux) — ex. les 364 rattachements famille du 03.12.
-- Marqueurs : 2090 ou après (seuil du projet ; 2099 avant le 03.12).
-- Les contrôles et les échéances en retard comptent (inchangé).
-- Périmètre du suivi : le périmètre de travail, sauf la consigne Ne_pas_contacter.
DROP VIEW IF EXISTS v_compte_perimetre_suivi;
CREATE VIEW v_compte_perimetre_suivi AS
SELECT a.*
FROM v_compte_perimetre a
WHERE a.Statut_du_Compte__c <> 'Ne_pas_contacter';

DROP VIEW IF EXISTS v_q18_echeance_compte;
CREATE VIEW v_q18_echeance_compte AS
WITH ech AS (
    SELECT t.Id AS TaskId, t.AccountId, t.WhatId, t.WhoId
    FROM v_tache_ouverte vt
    JOIN staging_task t ON t.Id = vt.Id
    WHERE t.ActivityDate IS NULL OR substr(t.ActivityDate, 1, 4) < '2090'
)
SELECT TaskId, AccountId, 'compte' AS via
FROM ech WHERE AccountId IS NOT NULL AND TRIM(AccountId) <> ''
UNION
SELECT e.TaskId, c.Account__c, 'police'
FROM ech e JOIN staging_contract c ON c.Id = e.WhatId
WHERE c.Account__c IS NOT NULL
UNION
SELECT e.TaskId, o.AccountId, 'opportunité'
FROM ech e JOIN staging_opportunity o ON o.Id = e.WhatId
WHERE o.AccountId IS NOT NULL
UNION
SELECT e.TaskId, q.AccountId, 'devis'
FROM ech e JOIN staging_quote q ON q.Id = e.WhatId
WHERE q.AccountId IS NOT NULL
UNION
SELECT e.TaskId, ct.AccountId, 'contact (WhoId)'
FROM ech e JOIN staging_contact ct ON ct.Id = e.WhoId
WHERE ct.AccountId IS NOT NULL
UNION
SELECT e.TaskId, ct.AccountId, 'contact ajouté (TaskRelation)'
FROM ech e
JOIN staging_taskrelation tr
  ON tr.TaskId = e.TaskId AND tr.IsWhat IN (0, '0', 'false', 'False')
JOIN staging_contact ct ON ct.Id = tr.RelationId
WHERE ct.AccountId IS NOT NULL;

DROP VIEW IF EXISTS v_q18_clients_sans_echeance;
CREATE VIEW v_q18_clients_sans_echeance AS
SELECT a.Id, a.Name, substr(a.CreatedDate, 1, 10) AS creation,
       a.Statut_du_Compte__c AS statut
FROM v_compte_perimetre_suivi a
WHERE NOT EXISTS (SELECT 1 FROM v_q18_echeance_compte e WHERE e.AccountId = a.Id);