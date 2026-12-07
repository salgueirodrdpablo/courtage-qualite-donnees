# Architecture

```mermaid
flowchart LR
    SF[(Salesforce<br/>lecture seule)] -->|SOQL · extract_salesforce| ST
    FX[fictif/generer_extraction<br/>données fictives] -.->|--fictif| ST
    ST[(staging_* SQLite)] --> V[Vues SQL<br/>sql/00·02·03]
    V --> QC[quality_checks<br/>13 règles] --> FQ[(fait_qualite<br/>historique)]
    V --> CL[clean_list<br/>listes de travail]
    V --> ET[build_etoile<br/>modèle en étoile] --> TB[Tableau .twb]
    ST --> QA[qualifier_comptes_actifs] --> AP[affiner_probables] --> DS[decouper_a_statuer]
    QA --> SU[suivre_clients_actifs<br/>statut · score · P1-P3] --> PL[planifier_suivis]
    SU --> TB
    ST --> ML[ml/dedoublonner_splink]
    PL --> DL[CSV Data Loader<br/>+ rollback] -->|à la main, 1 → 10 → reste| SF
```

## Orchestrateur (`run_pipeline.py`)

| Étape | Rôle | Si elle échoue |
|---|---|---|
| 1 | Extraction Salesforce (ou fictive) | **bloquante** |
| 2 | Chargement en staging | **bloquante** |
| 3 | Index | avertissement |
| 4 | Vues métier (rejouées à chaque chargement) | avertissement |
| 5 | Réconciliation source / cible, ligne pour ligne | **bloquante** |
| 6 | Règles qualité + historisation | continue |
| 7 | Listes de nettoyage (contrôlées contre leur règle) | avertissement |
| 8 | Modèle en étoile | avertissement |

Principes :
- une **alerte qualité est un résultat**, pas une panne : le pipeline finit en succès ;
- une règle **non évaluée n'alimente pas l'historique** : un point de courbe amputé ferait croire à une amélioration ;
- `--test-idempotence` charge trois fois la même extraction et compare lignes **et** colonnes de chaque table ;
- la console et les logs ne contiennent **que des volumes**, jamais le contenu d'une ligne.

## Pièges SQLite / Salesforce documentés dans le code

- `DATE()` renvoie NULL sur `2023-09-01T07:16:31.000+0000` (suffixe `+0000`) → `substr()` partout.
- `LOWER()` ne traite que l'ASCII : `LOWER('À l''étranger')` garde son « À » → comparaison en casse exacte.
- `Status != 'Terminé'` n'exclut rien : « Terminé » est un libellé désactivé, porté par zéro tâche.
- Une valeur de liste désactivée reste sur les enregistrements → mesurée par Q17.
