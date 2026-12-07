# Charte qualité des données (préparation d'une migration de CRM)

Livrable de gouvernance destiné aux collaborateurs. Chaque règle répond à un problème
**mesuré** pendant l'audit (version d'origine : page web interactive ; résumé ici).

## Les dix règles d'or

1. **Chercher avant de créer** (nom, date de naissance, e-mail, téléphone) — des centaines de doublons fusionnés à la main.
2. **Une personne, une fiche.**
3. **Jamais de client actif sans échéance à venir** — c'était le cas de moins d'un client actif sur deux.
4. **Fermer une échéance = créer la suivante.**
5. **Toute police est saisie dans le CRM** — plusieurs centaines n'existaient que dans les dossiers.
6. **Des listes de valeurs, pas du texte libre.**
7. **Une consigne est un champ, pas une fausse tâche** — plus d'un millier de tâches datées 2090-2099 signifiaient « ne pas contacter ».
8. **Date de naissance pour toute personne** — un mineur ne peut pas être « Actif ».
9. **Relier les familles**, dans les deux sens.
10. **Pas de modification en masse sans validation** (sauvegarde, retour arrière, 1 → 10 → reste).

## Nommage

| Élément | Format | Exemple (fictif) |
|---|---|---|
| Compte personne | Prénom et Nom dans leurs champs | Léa · Rochat |
| Enfant à naître | Prénom « À naître » + date prévue | À naître Rochat, 03.2027 |
| Entreprise | Raison sociale + forme juridique, n° IDE dans son champ | Atelier Rochat Sàrl · CHE-123.456.789 |
| Police | Compagnie - Produit - N° | Assureur A - RC / Ménage - 12.345.678 |
| Opportunité | Produit - Année d'effet - Motif | LAMal - 2027 - Changement de caisse |
| Échéance | Type normalisé - précision | Suivi annuel - LAMal 2027 |
| Appel sans réponse | Champ « Résultat d'appel » + n° de tentative, **pas dans l'objet** | Sans réponse · tentative 2 |
| Fichier client | Nom_Prénom_AAAAMMJJ_type | Rochat_Lea_20270115_offre-LAMal.pdf |

## Listes de valeurs proposées

- **Statut du compte** : Actif · En négociation · Résilié · Disqualifié · Ne pas contacter · À l'étranger
- **Type d'échéance** : Suivi annuel · Suivi LAMal · Bilan · Relance offre · Contrôle qualité · Administratif
- **Résultat d'appel** : Répondu · Sans réponse · Message laissé · Mauvais numéro · Rappel demandé
- **Consigne de contact** : Aucune · Ne pas contacter · Données à vérifier · Contact par écrit uniquement

## Indicateurs suivis

% de clients actifs avec échéance à venir · nombre de P1 en attente · taux de conformité
Q01-Q18 · doublons créés par mois · polices sans numéro.

## Rôles

Un **responsable des données** valide toute nouvelle valeur de liste et toute campagne en
masse ; chaque conseiller est responsable de la qualité de ses fiches.
