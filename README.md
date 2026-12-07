# Qualité des données CRM — courtage en assurance

> Stage de data analyst · septembre – décembre 2026 · courtier en assurance suisse (deux sociétés, ~9 000 comptes, ~200 000 tâches et rendez-vous)
> Code réel du stage, republié **avec l'accord de l'employeur** et rejouable sur une **base 100 % fictive** au schéma Salesforce identique.

**En une phrase :** j'ai audité, mesuré et nettoyé un CRM Salesforce avant sa migration, puis construit l'outil qui dit chaque matin **quels clients appeler en premier** — sans qu'aucun script n'écrive jamais dans le CRM.

## Résultats en chiffres (données réelles, agrégées)

| Sujet | Avant | Après | Comment |
|---|---|---|---|
| Tâches au statut désactivé (Q17) | 2 351 | **0** | 1 lot Data Loader de 2 350 tâches, correspondances arbitrées avec le métier |
| Comptes sans statut (Q05) | 290 | **0** | campagne + paramétrage corrigé à la source (le stock ne se reforme plus) |
| Doublons de comptes (Q07) | 1 206 | **sous le seuil** | règles corrigées, puis **modèle probabiliste splink validé à 98 %** ; 98 grappes fusionnées |
| Échéances détenues par des partants (Q16) | 347 | **172** | 140 réattribuées, 35 supprimées, reste transféré au nouveau CRM |
| Retard affiché des tâches | ≈ 4 980 | **2 560** | 1 010 tâches sans objet closes, 1 230 relances automatiques jamais traitées retirées : *un tiers du retard n'était pas du vrai travail* |
| Mineurs au statut « Actif » | 629 | **0** (puis suivis chaque semaine) | 721 comptes passés en « Ne pas contacter », 172 liens enfant ↔ parent créés, 73 dates de naissance reprises des leads |
| Clients actifs avec un suivi assuré | 39,2 % | **42,0 %** | en une semaine : 117 échéances LAMal reportées, 364 clients rattachés à la tâche de leur famille |
| Clients actifs sans aucune échéance (Q18) | 2 780 | **2 396** | même semaine |
| Comptes « Actif » réellement actifs | inconnu | **79 % prouvés** | qualification par preuves d'activité ; 506 dossiers remis à la direction avec une décision proposée |

Et des constats qui ont changé des décisions :
- **58 % des tâches et 69 % des rendez-vous sont archivés automatiquement** par Salesforce, invisibles d'une requête standard → exigence écrite pour la reprise de données du nouveau CRM.
- **44 % des propriétaires d'enregistrements sont des comptes techniques** → la règle « propriétaire inactif » (14 742 anomalies) a été retirée : un compteur que personne ne peut ramener à zéro n'aide personne.
- **La date de résiliation n'est remplie que sur 0,7 % des polices** → deux tableaux de bord (portefeuille, renouvellements) abandonnés plutôt que livrés faux.
- **Équipement client** : 2,33 familles de produits par client équipé, 34 % de mono-police ; la protection juridique manque à ~70 % des clients ménage / santé → **~1 400 ventes croisées ciblées**.

## Aperçu (tableaux de bord sur la base fictive)

**Santé des données** — score, règles en alerte et évolution de chaque règle depuis la baseline (historique simulé)
![Santé des données](docs/img/sante_donnees.png)

**Pilotage des échéances** — matrice priorité × retard, tâches à clore sans perte, charge et couverture par conseiller
![Pilotage des échéances](docs/img/pilotage_echeances.png)

**Équipement client** — familles de produits détenues et matrice des ventes croisées
![Équipement client](docs/img/equipement_client.png)

## Ce que j'ai construit

### 1. Un pipeline fiable, prouvé et rejouable
`run_pipeline.py` — Salesforce (OAuth JWT, lecture seule) → SQLite → vues → règles → listes → modèle en étoile.
- jusqu'à **15 objets** Salesforce (premier run complet : 186 281 lignes en 79 s) ; 8 étapes, dont 3 bloquantes ;
- **réconciliation ligne à ligne** extraction ↔ chargement, et **test d'idempotence** (lignes *et* colonnes, 3 passes) ;
- une **règle non évaluée n'alimente jamais l'historique** : un point de courbe amputé ferait croire à une amélioration ;
- **baseline** posée sur les définitions finales ; tout changement de règle est séparé d'un effet du nettoyage (re-mesure sur la même extraction).

### 2. Des contrôles qualité qui comptent juste
13 règles SQL (`sql/`, `quality_checks.py`) classées bloquant → mineur, avec seuil, population de référence et historique.
- chaque **liste de travail lit la vue de sa règle** et **refuse de s'écrire** si son compte diffère (`clean_list.py`) ;
- les **exclusions sont auditables** : « 913 mesurées + 1 198 écartées = 2 111 » se vérifie dans une vue ;
- **pièges silencieux trouvés et documentés** : `DATE()` qui renvoie NULL sur `+0000`, `LOWER()` qui ignore les majuscules accentuées, un `>` qui excluait toute la première journée du CRM, un statut « Terminé » porté par zéro tâche, une liste de choix basculée du français à l'anglais en mai 2026.

### 3. Dédoublonnage probabiliste (machine learning)
`ml/dedoublonner_splink.py` — modèle de Fellegi-Sunter avec **splink** (DuckDB, en local).
- développé sur une base fictive **avec vérité connue** (fautes, mariages, couples, homonymes, adresse de représentant partagée) ;
- sur les vraies données : poids aberrants diagnostiqués (foyers), revue humaine de 100 paires, règles ajoutées, puis **validation sur 93 paires jamais vues : 98 % de précision** dans la zone « quasi certain » ;
- **rien n'est fusionné par le code** : `preparer_fusions.py` produit la liste, avec les champs à reporter sur la fiche gardée.

| Base fictive · seuil | Annoncées | Justes | Précision | Rappel |
|---|---|---|---|---|
| 0,5 | 315 | 292 | 92,7 % | 93,0 % |
| 0,9 | 245 | 237 | 96,7 % | 75,5 % |
| 0,999 | 212 | 211 | 99,5 % | 67,2 % |

### 4. « Ce client est-il vraiment actif ? »
`qualifier_comptes_actifs.py`, `affiner_probables.py` — pour chaque compte, la **dernière preuve réelle** d'activité : police, tâche, rendez-vous, e-mail, devis, opportunité, lead.
- un **vrai contact** n'est pas une tâche fermée : les **clôtures en masse** (≥ 20 dans la même minute), les **appels sans réponse** (NR1…NR5) et les **e-mails de masse** sont exclus — sauf un NR suivi d'un rendez-vous fixé sous 2 jours ;
- une activité compte pour le client par **4 chemins** (compte, police/opportunité, contact d'un proche, activité partagée) ;
- 9 classes, puis 13 sous-classes avec une **décision proposée** : seuls ~130 comptes sur 2 000 restent à revoir à la main.

### 5. Prioriser le suivi des clients
`suivre_clients_actifs.py`, `planifier_suivis.py` — statut de suivi (planifié, en retard, couvert par la famille, injoignable…), **score explicable** (chaque ligne liste ses motifs) et priorité **P1 / P2 / P3** ; calendrier de rappels à capacité fixe, jours fériés exclus.
Choix argumenté : **Tableau plutôt que des rapports Salesforce**, qui ne savent gérer ni la famille, ni les clôtures en masse, ni le score.

### 6. Des modifications sûres, toujours réversibles
Aucun script n'écrit dans Salesforce. Chaque campagne (`preparer_*.py`) produit un CSV Data Loader, **un fichier de retour arrière écrit avant le chargement**, refuse de tourner si le volume diffère de celui validé (`--attendu`), et se charge **par lots 1 → 10 → reste** après validation écrite de la direction. Une quinzaine de campagnes menées ainsi, sans perte de donnée.

### 7. Restitution et gouvernance
- **5 tableaux de bord Tableau** : Santé des données (score, évolution par règle), Pilotage des échéances (matrice priorité × retard, liste d'actions), Équipement client (matrice des ventes croisées), Polices, Suivi des clients actifs ; **réconciliation SQL ↔ Tableau : 6 indicateurs, zéro écart** ;
- **modèle en étoile** (`build_etoile.py`) : dimensions client, courtier, compagnie, temps, règle ; faits police, tâche, croisement client × famille ; écrit seulement si 4 contrôles passent ;
- **dictionnaire de données**, journal de décisions, points PO, **[charte qualité](docs/charte_qualite.md)** pour le nouveau CRM (règles d'or, nommage, listes de valeurs).

## Méthode

Sprints Scrum (cadrage avec matrices valeur/effort et risques, reviews), décisions métier tracées et datées ([journal](CHANGELOG.md)), données personnelles jamais en console ni dans un outil d'IA, revue croisée du code avant passation. Détails : [règles métier](docs/regles_metier.md) · [architecture](docs/architecture.md) · [procédure de chargement](docs/procedure_chargement.md).

## Lancer la démo (données fictives)

```powershell
python -m venv venv
venv\Scripts\Activate.ps1          # macOS/Linux : source venv/bin/activate
pip install -r requirements.txt
python scripts\fictif\demo.py      # toute la chaîne, ~1 min
python -m pytest                   # 8 tests
```

`run_pipeline.py --fictif` remplace l'extraction par `fictif/generer_extraction.py`, qui produit les **15 objets avec exactement les colonnes de l'extraction réelle** et y injecte les défauts rencontrés (doublons, mineurs actifs, marqueurs 2090+, rafales de clôture, chaînes NR, tâches de famille). Pour que la courbe « Santé des données » ait une histoire, `fictif/generer_historique.py` ajoute dix mesures antérieures **simulées** (marquées comme telles) qui suivent le déroulé réel du stage. Résultats dans `reports/` ; Tableau lit `reports/modele/`.

<details><summary>Extrait de console (base fictive)</summary>

```
▶ [6] Contrôles qualité
    ALERTE  Q07   292 — Doublons de comptes
    ALERTE  Q12   171 — Comptes sans police, ni sur eux ni sur un compte lié
    ALERTE  Q18   621 — Clients du périmètre sans aucune échéance ouverte
▶ [8] Modèle en étoile
    candidates à clore 284 ; équipement : 2.28 familles par client équipé
Statut de suivi × priorité      P1   P2   P3     —
Planifié                         0    0    0   800
En retard                      137   42  293     0
Sans suivi                      58   19  108     0
Injoignable (2 tours de NR)      0    0    0    11
```
</details>

## Stack

Python (pandas, splink, openpyxl, simple-salesforce, ydata-profiling) · SQLite / SQL · Salesforce (SOQL, OAuth JWT, Data Loader) · Tableau · Git · Notion · Scrum

---
Pablo Salgueiro · [LinkedIn](https://www.linkedin.com/in/pablo-salgueiro-181230282/) · licence MIT