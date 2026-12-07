# Qualité des données CRM — courtage en assurance

Code de mon stage de data analyst (2026) chez un courtier en assurance suisse, **republié
avec l'accord de l'employeur**. Le code est celui utilisé en production ; il tourne ici sur
une **base 100 % fictive** générée à l'identique du schéma Salesforce réel (aucune donnée,
aucun identifiant ni nom réel ; sociétés renommées « Alpha » / « Beta »).

## Le problème

Un CRM Salesforce alimenté depuis 2023, avant une migration vers un nouveau CRM :
doublons, polices sans compagnie ni numéro, clients « actifs » qui ne l'étaient plus, et
surtout **moins d'un client actif sur deux avec une prochaine échéance** — des milliers de
tâches en retard impossibles à prioriser.

## Ce que fait le projet

| Brique | Scripts | En bref |
|---|---|---|
| Pipeline | `run_pipeline.py`, `extract_salesforce.py`, `load.py` | Salesforce (lecture seule) → SQLite, 8 étapes, réconciliation, test d'idempotence |
| Contrôles qualité | `quality_checks.py`, `sql/` | 13 règles SQL (bloquant → mineur), seuils, historique pour la courbe Tableau |
| Listes de travail | `clean_list.py` | une liste par anomalie, **vérifiée contre le compte de sa règle** avant écriture |
| Modèle en étoile | `build_etoile.py` | dimensions client / compagnie / temps, faits police / tâche, équipement par famille de produits |
| Dédoublonnage ML | `ml/dedoublonner_splink.py` | modèle probabiliste **splink**, comparé aux règles SQL, précision/rappel mesurés sur données fictives |
| Clients actifs | `qualifier_comptes_actifs.py`, `affiner_probables.py` | « actif » vraiment ? 9 classes à partir des preuves d'activité réelles |
| Suivi & priorité | `suivre_clients_actifs.py`, `planifier_suivis.py` | statut de suivi, score explicable, P1/P2/P3, calendrier de rappels |
| Campagnes | `preparer_*.py` | CSV Data Loader **+ fichier de retour arrière**, garde-fou `--attendu` |
| Tableau | `tableau/*.twb` | qualité, polices, équipement, échéances |

```mermaid
flowchart LR
    SF[(Salesforce)] -.-> ST[(SQLite)]
    FX[Base fictive] --> ST --> QC[13 règles] --> TB[Tableau]
    ST --> QA[Qualification] --> SU[Suivi P1-P3] --> PL[Plan + CSV Data Loader]
    ST --> ML[splink]
```

## Lancer la démo (Windows / PowerShell)

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts\fictif\demo.py        # toute la chaîne sur données fictives (~1 min)
python -m pytest                     # 7 tests
```

Avec Salesforce : variables `SF_*` dans `.env`, puis `python scripts\run_pipeline.py`.

## Résultats sur la base fictive

```
▶ [6] Contrôles qualité
    ALERTE  Q07   292 — Doublons de comptes
    ALERTE  Q12   163 — Comptes sans police, ni sur eux ni sur un compte lié
    ALERTE  Q16    93 — Échéances ouvertes détenues par un utilisateur inactif
    ALERTE  Q18   701 — Clients du périmètre sans aucune échéance ouverte

Statut de suivi × priorité          P1   P2   P3     —
Planifié                             0    0    0   802
En retard                          107   26  276     0
Couvert par la famille               0    0    0    86
Sans suivi                          61   20  163     0
Injoignable (2 tours de NR)          0    0    0     7
```

Dédoublonnage splink, mesuré contre la vérité connue (310 doublons injectés) :

| Seuil | Paires annoncées | Justes | Précision | Rappel |
|---|---|---|---|---|
| 0,5 | 315 | 292 | 92,7 % | 93,0 % |
| 0,9 | 245 | 237 | 96,7 % | 75,5 % |
| 0,999 | 212 | 211 | 99,5 % | 67,2 % |

La console n'affiche **que des comptages** : aucun nom ne sort dans un terminal, un log ou un prompt.

## Choix qui comptent

- **Lecture seule, toujours.** Aucun script n'écrit dans Salesforce. Les corrections sortent en CSV,
  chargées à la main après sauvegarde, avec un fichier de retour arrière écrit *avant*, par lots 1 → 10 → reste
  ([procédure](docs/procedure_chargement.md)).
- **Règles itérées avec le métier.** Ex. : « 100 tâches fermées par personne et par jour = nettoyage »
  écartait le vrai travail d'une téléphoniste → remplacé par « ≥ 20 dans la même minute »
  ([règles métier](docs/regles_metier.md), [journal](CHANGELOG.md)).
- **Un vrai contact n'est pas une tâche fermée.** Appels sans réponse (NR1…NR5), clôtures en masse et
  e-mails de masse sont exclus ; un NR suivi d'un rendez-vous dans les 2 jours compte.
- **Explicabilité.** Chaque score liste ses motifs (`Med / Med Pro +100 · sans contact > 24 mois +25 · …`).
- **Pièges silencieux documentés** : `DATE()` et le suffixe `+0000`, `LOWER()` et les majuscules accentuées,
  statuts de liste désactivés ([architecture](docs/architecture.md)).
- **Gouvernance** : [charte qualité](docs/charte_qualite.md) pour le nouveau CRM.

## Impact pendant le stage (chiffres agrégés)

Suivi assuré des clients actifs **39 % → 42 %** en une semaine de campagnes ciblées ; clients actifs
sans échéance **2 780 → ~2 400** ; listes priorisées et charte qualité remises à la direction.

## Stack

Python (pandas, splink, openpyxl), SQLite / SQL, Salesforce (SOQL, Data Loader), Tableau, Git, Notion.

---
Pablo Salgueiro · [LinkedIn](https://www.linkedin.com/in/pablo-salgueiro-181230282/) · licence MIT
