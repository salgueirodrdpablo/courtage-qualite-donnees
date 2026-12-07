-- =========================================================================
-- controle_indicateurs.sql — Valeur SQL de référence de chaque indicateur
-- affiché dans Tableau. Lecture seule. À rejouer dans DB Browser à chaque
-- fois qu'un indicateur ou le modèle change, et à reporter dans le
-- tableau de réconciliation (Notion, semaine 7).
--
-- Règle : un indicateur dont la valeur Tableau diffère de sa valeur ici,
-- sans explication, ne va dans aucun dashboard.
--
-- Définitions communes, à reproduire À L'IDENTIQUE dans Tableau :
--   · « police active »   : en_cours = 1 ET donnee_test = 0
--   · « périmètre »       : dim_client.dans_perimetre = 1
--   · « aujourd'hui »     : date('now', 'localtime') — SANS 'localtime',
--     SQLite compte en UTC et décale d'un jour entre minuit et 1-2 h,
--     alors que TODAY() de Tableau suit l'heure du poste.
-- =========================================================================


-- I1 · Nombre de polices --------------------------------------------------
-- Toutes, puis hors données de test. Tableau : COUNTD([police_cle]).
SELECT 'I1 polices (toutes)'      AS indicateur, COUNT(*) AS valeur FROM fait_police
UNION ALL
SELECT 'I1 polices (hors test)',  COUNT(*) FROM fait_police WHERE donnee_test = 0;


-- I2 · Clients dans le périmètre ------------------------------------------
-- Tableau : SUM([dans_perimetre]) sur dim_client. Le membre « (aucun
-- compte) » a dans_perimetre = 0 : il ne compte pas.
SELECT 'I2 clients périmètre' AS indicateur, SUM(dans_perimetre) AS valeur
FROM dim_client;


-- I3 · Taux de clients injoignables ---------------------------------------
-- Doit être ÉGAL au taux de Q01 du dernier run dans fait_qualite : même
-- vue, même dénominateur. Un écart ici veut dire que Tableau ne filtre pas
-- le même périmètre. Tableau : SUM([q01]) / SUM([dans_perimetre]).
SELECT 'I3 injoignables'        AS indicateur,
       SUM(q01)                 AS numerateur,
       SUM(dans_perimetre)      AS denominateur,
       ROUND(100.0 * SUM(q01) / SUM(dans_perimetre), 2) AS taux_pct
FROM dim_client;


-- I4 · Polices actives à échoir sous 90 jours -----------------------------
-- Sur l'échéance RECALCULÉE (donnée estimée). Bornes incluses des deux
-- côtés. Tableau :
--   [echeance_recalculee] >= TODAY() AND [echeance_recalculee] <= TODAY()+90
-- sur les polices actives. Une échéance recalculée n'est jamais dans le
-- passé, par construction — sauf si le modèle date d'avant aujourd'hui :
-- d'où la première ligne, qui doit valoir 0 juste après le pipeline.
SELECT 'I4 échéances déjà passées (doit être 0)' AS indicateur, COUNT(*) AS valeur
FROM fait_police
WHERE en_cours = 1 AND donnee_test = 0
  AND echeance_recalculee < date('now', 'localtime')
UNION ALL
SELECT 'I4 à échoir sous 90 j', COUNT(*)
FROM fait_police
WHERE en_cours = 1 AND donnee_test = 0
  AND echeance_recalculee BETWEEN date('now', 'localtime')
                              AND date('now', 'localtime', '+90 days');


-- I5 · Clients mono-police -------------------------------------------------
-- Clients du périmètre ayant EXACTEMENT une police active. Cible de vente
-- croisée. Tableau : LOD
--   {FIXED [client_cle] : SUM(IF [en_cours]=1 AND [donnee_test]=0
--                             THEN 1 END)} = 1
-- filtré sur dans_perimetre = 1. Les clients sans aucune police active
-- (0) ne sont pas mono-police.
SELECT 'I5 clients mono-police' AS indicateur, COUNT(*) AS valeur
FROM (
    SELECT c.client_cle
    FROM dim_client c
    JOIN fait_police f ON f.client_cle = c.client_cle
    WHERE c.dans_perimetre = 1
      AND f.en_cours = 1 AND f.donnee_test = 0
    GROUP BY c.client_cle
    HAVING COUNT(*) = 1
);


-- Contrôles de forme, à faire AVANT les indicateurs ----------------------
-- Si l'un est non nul, le problème est dans le modèle, pas dans Tableau.
SELECT 'clés client en double'   AS controle, COUNT(*) - COUNT(DISTINCT client_cle)  AS valeur FROM dim_client
UNION ALL
SELECT 'polices en double',      COUNT(*) - COUNT(DISTINCT police_cle) FROM fait_police
UNION ALL
SELECT 'polices sans client',    COUNT(*) FROM fait_police f
       WHERE NOT EXISTS (SELECT 1 FROM dim_client c WHERE c.client_cle = f.client_cle);


-- =========================================================================
-- Échéances (tâches ouvertes) — ajouté le 27.10
-- Référence indépendante de fait_tache : calculée sur la vue source.
-- =========================================================================

-- I6 · Tâches ouvertes et en retard ---------------------------------------
-- Tableau : COUNTD([tache_cle]) ; SUM([en_retard]).
SELECT 'I6 tâches ouvertes'  AS indicateur, COUNT(*) AS valeur FROM v_tache_ouverte
UNION ALL
SELECT 'I6 tâches en retard', COUNT(*) FROM v_tache_ouverte
WHERE ActivityDate < date('now', 'localtime');


-- I7 · Clients suivis sans aucune échéance ouverte (Q18) ------------------
-- Tableau : SUM([q18]) / SUM(IF [dans_perimetre]=1 AND [statut]<>'Ne_pas_contacter' THEN 1 END)
SELECT 'I7 clients sans échéance (Q18)' AS indicateur,
       COUNT(*) AS valeur,
       (SELECT COUNT(*) FROM v_compte_perimetre_suivi) AS clients_suivis
FROM v_compte_perimetre_suivi a
WHERE NOT EXISTS (SELECT 1 FROM v_tache_ouverte t
                  WHERE t.AccountId = a.Id
                    AND (t.ActivityDate IS NULL
                         OR substr(t.ActivityDate, 1, 4) < '2090'));
-- (depuis le 09.11 : une tâche datée en 2090 ou après est un marqueur, pas
-- une échéance — même règle que v_q18_clients_sans_echeance)


-- I8 · Relances automatiques redondantes ---------------------------------
-- Tableau : SUM([relance_redondante]). La requête compare l'objet EXACT ;
-- le modèle compare par catégorie : un écart de quelques unités vient
-- d'une variante d'écriture de la relance, à regarder si elle apparaît.
SELECT 'I8 relances redondantes' AS indicateur, COUNT(*) AS valeur
FROM v_tache_ouverte r
WHERE r.Subject = 'CLIENT NON SUIVI DEPUIS 1 AN'
  AND EXISTS (SELECT 1 FROM v_tache_ouverte t
              WHERE t.AccountId = r.AccountId AND t.Id <> r.Id
                AND t.Subject <> 'CLIENT NON SUIVI DEPUIS 1 AN');


-- =========================================================================
-- Équipement client — ajouté le 29.10
-- Calculé sur fait_police.famille, indépendamment des drapeaux a_<code>.
-- =========================================================================

-- I9 · Répartition des clients du périmètre par nombre de familles --------
-- Tableau : COUNTD([client_cle]) par [tranche_equipement], dim_client
-- filtré sur dans_perimetre = 1. « À qualifier » et « Non renseigné » ne
-- sont pas des familles.
SELECT 'I9 ' || CASE WHEN n >= 4 THEN '4 familles et +' ELSE n || ' famille(s)' END
         AS indicateur,
       COUNT(*) AS clients
FROM (
    SELECT c.client_cle,
           COUNT(DISTINCT CASE WHEN f.famille NOT IN ('À qualifier', 'Non renseigné')
                               THEN f.famille END) AS n
    FROM dim_client c
    LEFT JOIN fait_police f
           ON f.client_cle = c.client_cle AND f.en_cours = 1 AND f.donnee_test = 0
    WHERE c.dans_perimetre = 1
    GROUP BY c.client_cle
)
GROUP BY 1 ORDER BY 1;


-- I10 · Taux d'équipement par famille -------------------------------------
-- Part des clients du périmètre qui détiennent au moins une police active
-- de la famille. Tableau : SUM([a_<code>]) / SUM([dans_perimetre]).
SELECT 'I10 ' || f.famille AS indicateur,
       COUNT(DISTINCT f.client_cle) AS clients,
       ROUND(100.0 * COUNT(DISTINCT f.client_cle) /
             (SELECT SUM(dans_perimetre) FROM dim_client), 2) AS taux_pct
FROM fait_police f
JOIN dim_client c ON c.client_cle = f.client_cle AND c.dans_perimetre = 1
WHERE f.en_cours = 1 AND f.donnee_test = 0
  AND f.famille NOT IN ('À qualifier', 'Non renseigné')
GROUP BY f.famille
ORDER BY clients DESC;