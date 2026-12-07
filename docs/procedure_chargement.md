# Procédure de chargement sûre (Data Loader)

Le pipeline ne modifie jamais le CRM. Toute correction suit ces étapes :

1. **Validation écrite** de la direction pour toute campagne en masse (volume annoncé).
2. **Garde-fou de volume** : `python scripts/planifier_suivis.py <suivi.xlsx> --attendu creer=N redater=N`
   s'arrête sans rien écrire si les volumes diffèrent de ceux validés.
3. **Sauvegarde** de l'objet concerné (export complet).
4. **Fichier de retour arrière écrit AVANT** le chargement (`rollback_*.csv` : Id + anciennes valeurs).
   Pour une création : garder le fichier *success* de Data Loader (Id créés) → suppression possible.
5. **Chargement en lots : 1, puis 10, puis le reste.** Contrôle visuel dans le CRM après chaque lot.
6. **Journal** : une ligne dans `CHANGELOG.md` (date, objet, champ, lignes, décision, retour arrière).

Règles complémentaires : clôturer plutôt que supprimer ; une suppression exige une
confirmation écrite et jamais de *Hard Delete* ; on n'écrase jamais un `WhoId` pour partager
une tâche, on ajoute une `TaskRelation`.
