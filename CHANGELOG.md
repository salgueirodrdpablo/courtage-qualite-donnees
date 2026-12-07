# Journal des règles

Évolution des règles métier pendant le projet. Chaque changement part d'un cas concret
trouvé en vérifiant une liste avec les utilisateurs.

| Date | Règle | Avant → après | Déclencheur |
|---|---|---|---|
| 10.2026 | Contrôles qualité | — → règles SQL historisées, seuils par criticité | audit initial |
| 23.11 | Clôtures en masse | jours de campagne connus → + rafales | tâches fermées par centaines comptées comme contacts |
| 25.11 | Seuil de masse | 100 / personne / jour → **20 dans la même minute** | le travail réel d'une téléphoniste était écarté |
| 25.11 | Fiches de test | — → exclues (département « Test ») | fiches de démonstration comptées comme clients |
| 26.11 | Indice de sortie | annonce = sortie → **sauf activité après l'annonce** | client « ne souhaite plus » mais suivi ensuite |
| 30.11 | Rattachement | AccountId → + objet lié (police, opportunité, devis) | client suivi via sa police vu « sans suivi » |
| 30.11 | E-mails | ignorés → contact, **hors envois en masse** | clients contactés par e-mail vus « sans contact » |
| 02.12 | Priorité | barème de base → + contact récent ↓, marqueur ↓, société, Med +100, Vie 3A | revue des P1 avec le métier |
| 02.12 | Score | plafond 100 → **sans plafond** | le plafond absorbait les retraits |
| 03.12 | Contrôles | non comptés → **comptent comme échéances** | client « sans suivi » avec un contrôle en retard |
| 03.12 | Appels sans réponse | contact → **non-contact, sauf NR suivi d'une échéance sous 2 jours** | dernier contact faussé par « Outbound unanswered » |
| 03.12 | Famille | AccountId seul → **+ WhoId et TaskRelation** | erreur de chargement : client déjà WhoId de la tâche |
| 03.12 | Injoignable | — → **2 tours de NR5** depuis le dernier contact | chaînes NR1→NR5 répétées sans fin |
| 07.12 | Gouvernance | — → charte qualité pour le nouveau CRM | préparation de la migration |
