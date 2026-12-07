# Journal du projet

Dates réelles du stage (2026), reprises du journal de bord. Chiffres réels agrégés : aucun nom,
aucun identifiant. « Règle » = changement de définition ; « campagne » = modification des données,
toujours par Data Loader, après validation, avec retour arrière écrit avant chargement.

## Sprint 0-1 — Cadrage et socle (17.09 – 06.10)

| Date | Quoi |
|---|---|
| 17.09 | Atelier de priorisation avec la direction : fiches use cases, matrice valeur / effort, matrice de risques |
| 24.09 | Authentification API OAuth JWT Bearer (External Client App, certificat) : contourne le blocage MFA |
| 28.09 | Extraction de 11 objets vers SQLite ; complétude Salesforce ↔ SQLite vérifiée |
| 30.09 | Profiling (ydata-profiling) de toutes les tables, taux de remplissage par champ |
| 05.10 | Joignabilité analysée à 3 niveaux (compte, contacts, comptes liés) ; audit des adresses |
| 06.10 | Refactoring : définitions métier centralisées dans `config.py` |

## Sprint 2 — Mesurer juste (07.10 – 22.10)

| Date | Type | Quoi |
|---|---|---|
| 07.10 | Règle | Contrôles réécrits en **vues SQL**, validées une à une : elles deviennent la source de vérité |
| 07.10 | Campagne | Réassignation des échéances d'un collaborateur parti (175 tâches), premier fichier de retour arrière |
| 12.10 | Règle | Python et SQL alignés à l'identique : un comptage ne peut plus diverger entre les deux |
| 14.10 | — | **Pipeline orchestré**, idempotence prouvée, **baseline** à 13 règles ; Q16 et Q17 créées après inventaire de `Task.Status` |
| 15.10 | Règle | Q07 : les comptes **liés** (indépendant ↔ sa société) ne sont plus des doublons — 1 206 → 609 ; sauvegarde avant modification réécrite (elle ignorait une partie des doublons) |
| 19.10 | Règle | Q10 **retirée** : 44 % des propriétaires sont des comptes techniques, et le nouveau CRM n'attribue plus les comptes à une personne |
| 21.10 | Règle | Baseline finale (12 règles) ; Q02 exclut LAMal/LCA (numéros non obtenables, exclusion auditable) ; Q12 exclut les comptes en négociation ; bug du `>` strict sur la date de coupure corrigé ; chaque liste lit la vue de sa règle |
| 22.10 | Campagne | **Q17 2 351 → 0** (1 lot) · **Q05 290 → 0** · **Q16 347 → 207** (140 échéances réattribuées) |

## Sprint 3 — Nettoyer, modéliser, restituer (27.10 – 26.11)

| Date | Type | Quoi |
|---|---|---|
| 27.10 | Campagne | Q16 → 172 (35 échéances de partants supprimées) ; Q09 abandonnée (la compagnie se lit dans le nom de la police) |
| 27.10 | — | **Modèle en étoile** + Tableau, **réconciliation SQL ↔ Tableau : 6 indicateurs, 0 écart** ; dictionnaire de données ; Q18 créée (clients sans échéance) |
| 28.10 | — | 95 % des tâches classées par objet (40 objets = 85 % des tâches) : **un tiers du retard n'est pas du vrai travail** ; tableaux de bord « Pilotage des échéances » et « Liste d'actions » |
| 29.10 | — | Tableau de bord **Équipement client** : 12 familles de produits, matrice des ventes croisées |
| 02.11 | — | **Dédoublonnage splink validé à 98 %** ; Q07 révisée (une adresse e-mail partagée ne suffit plus) 615 → 264 ; **archivage automatique** découvert (58 % des tâches) |
| 09.11 | Campagne | **1 010 tâches sans objet clôturées** ; règle : un marqueur daté 2090+ n'est jamais clos ni compté comme échéance |
| 11.11 | Campagne | Voicemails et doublons de tâches traités ; 50 comptes « ne pas contacter » mis au bon statut ; tâches ouvertes 8 402 → 7 338 |
| 12.11 | Règle | **Qualification des comptes Actifs par preuves** : 79 % solides ; imports de comptes ignorés comme preuve |
| 16.11 | Campagne | **623 mineurs** → « Ne pas contacter » (+ 612 marqueurs) ; **172 liens enfant ↔ parent** ; **73 dates de naissance** reprises des leads |
| 19.11 | Campagne | **98 grappes de doublons fusionnées** (validation direction) ; règle de doublon Salesforce assouplie |
| 23.11 | Règle | Q07 : trois règles métier (étude partageant l'e-mail de ses clients, gérance, bébé → parent → cabinet) — **Q07 sous le seuil** |
| 25.11 | Campagne | 120 comptes « En négociation » → Actif ; **1 230 relances automatiques jamais traitées supprimées** ; tâches en retard 3 805 → 2 560 |
| 26.11 | Campagne | 98 mineurs supplémentaires → « Ne pas contacter » |

## Sprint 3 (suite) — Suivi des clients actifs (30.11 – 07.12)

| Date | Type | Quoi |
|---|---|---|
| 30.11 | Règle | Clôture en masse = **≥ 20 tâches dans la même minute** (« 100 par personne et par jour » écartait 25 000 vraies tâches) ; e-mails comptés comme contacts ; affinage des probables (13 sous-classes) |
| 30.11 | — | **Suivi des clients actifs** : statut, score, P1-P3 — **39,2 % de suivi assuré** |
| 03.12 | Règle | **Appels sans réponse** exclus des contacts (14 160 tâches), sauf NR suivi d'une échéance sous 2 jours (2 776) ; une tâche compte aussi pour le compte de son contact (WhoId, TaskRelation) ; Q18 révisée |
| 03.12 | Campagne | **117 échéances LAMal** reportées d'un an ; **364 clients rattachés** à la tâche de leur famille — **42,0 % de suivi assuré**, Q18 2 780 → 2 396 |
| 07.12 | — | **Charte qualité des données** pour le nouveau CRM ; projet republié en portfolio sur données fictives |