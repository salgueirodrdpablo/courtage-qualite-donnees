# Règles métier

Toutes les valeurs sont dans les constantes en tête de `scripts/qualifier_comptes_actifs.py` et `scripts/suivre_clients_actifs.py`. Chaque règle a été décidée avec
les utilisateurs métier, souvent après avoir trouvé un cas qui contredisait la règle
précédente (voir `CHANGELOG.md`).

## 1. Qu'est-ce qu'un « vrai » contact ?

| Compte comme contact | Ne compte pas |
|---|---|
| Tâche terminée (hors masse) | Tâche fermée dans une **rafale de ≥ 20 dans la même minute** (nettoyage) |
| Rendez-vous passé | Appel sans réponse : `NR1`…`NR5`, `NRX`, « répondeur », « unanswered »… |
| E-mail (hors envoi en masse) | E-mail envoyé dans une rafale de ≥ 20 dans la même minute (newsletter) |
| Devis ou opportunité créés | |
| **NR suivi, sous 2 jours, d'une vraie échéance ou d'un rendez-vous créé** | |

> Pourquoi la minute et pas « 100 par personne et par jour » ? La première règle écartait
> le travail réel d'une téléphoniste qui ferme ses suivis un par un. Une rafale à la minute
> est une signature de traitement en masse, pas d'un humain.

## 2. Rattachement d'une activité à un compte

Une activité compte pour un client si elle lui est reliée par **l'un** des chemins :
`AccountId` · `WhatId` → police / opportunité / devis · `WhoId` → contact d'un autre compte
(famille) · `TaskRelation` (activité partagée). Les marqueurs (tâche ouverte datée ≥ 2090)
ne sont jamais des échéances.

## 3. Qualification des comptes « Actif »

Une seule classe par compte, dans cet ordre : Fiche de test → Décédé → Mineur →
Actif confirmé (police active) → Indice de sortie (mot-clé de sortie, sans contact réel
**après** la tâche qui le porte) → Actif probable (preuve < 24 mois, ou suivi ouvert sur le
compte ou sa famille) → Récent sans activité → À vérifier (24-36 mois) → Dormant (> 36 mois).
Les « probables » sont ensuite affinés en sous-classes (doublon, assuré via la famille,
ex-client suivi, prospect en cours, client sans police saisie…) avec une décision proposée.

## 4. Statut de suivi

| Statut | Condition |
|---|---|
| Planifié | une échéance à venir, tous rattachements confondus |
| Couvert par la famille | pas d'échéance propre, mais un membre lié en a une |
| En retard | seulement des échéances passées (les contrôles comptent) |
| Sans suivi | aucune échéance |
| Statut à vérifier | marqueur 2090+ : probablement un « ne pas contacter » mal statué |
| Injoignable | 2 tours complets de NR (2 × NR5) depuis le dernier contact réel |
| Consigne | champ « Consigne de contact » = Ne pas contacter |

`% suivi assuré` = (Planifié + Couvert par la famille) / clients suivis.

## 5. Barème de priorité (En retard et Sans suivi)

| Signal | Points |
|---|---|
| Affaire en cours (opportunité ou devis ouvert) | +40 (+10 si clôture dépassée) |
| Résiliation annoncée | +40 |
| Opportunité / devis oublié (> 6 / > 12 mois) | +5 |
| Police à échéance < 90 jours | +10 |
| Client confirmé · par police active (max 4) | +20 · +5 |
| Sans contact > 24 / 12-24 / 6-12 mois | +25 / +15 / +5 |
| Sans contact > 1 an | +20 |
| Retard > 1 an | +10 |
| Contact < 3 mois / 3-6 mois | −25 / −10 |
| Marqueur 2090+ | −40 |
| Société Alpha / Beta | +20 / −20 |
| Département Med ou Med Pro | +100 |
| Privé ou autre département | −20 |
| Vie 3A créée < 3 ans | +20 |
| Med < 35 ans sans Vie 3A | +10 |

Score sans plafond, minimum 0. **P1** si score ≥ 70, ou forcée pour une affaire en cours /
une résiliation annoncée (sauf contact < 3 mois ou marqueur), ou pour tout client Med / Med Pro
(sauf marqueur). **P2** : 40-69. **P3** : < 40.
