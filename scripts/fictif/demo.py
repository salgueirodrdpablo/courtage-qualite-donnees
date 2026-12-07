"""
demo.py — Toute la chaîne sur données fictives, en une commande.

    python scripts/fictif/demo.py

1. pipeline complet (extraction fictive → staging → vues → 13 règles →
   listes de nettoyage → modèle en étoile)
2. qualification des comptes « Actif », puis affinage des probables
3. suivi des clients actifs (statut, score, P1/P2/P3)
4. calendrier de la campagne de suivi (sans fichier Data Loader : il faut
   --attendu pour en écrire un)
5. polices à saisir (Q12 réparti en catégories)
6. dédoublonnage splink, avec précision et rappel mesurés sur la vérité connue

Chaque script écrit ses fichiers dans reports/ (hors Git) et n'affiche que
des comptages.
"""

import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
S = RACINE / "scripts"


def lancer(*args):
    print(f"\n{'═' * 72}\n▶ {' '.join(str(a) for a in args)}\n{'═' * 72}", flush=True)
    r = subprocess.run([sys.executable, *map(str, args)], cwd=RACINE)
    if r.returncode:
        sys.exit(f"Échec : {args[0]}")


def dernier(motif):
    return max((RACINE / "reports").glob(motif), key=lambda p: p.stat().st_mtime)


if __name__ == "__main__":
    (RACINE / "data").mkdir(exist_ok=True)
    lancer(S / "run_pipeline.py", "--fictif")
    lancer(S / "qualifier_comptes_actifs.py")
    qualif = dernier("qualification_actifs_*.xlsx")
    lancer(S / "affiner_probables.py", qualif)
    lancer(S / "suivre_clients_actifs.py", qualif)
    lancer(S / "planifier_suivis.py", dernier("suivi_clients_2*.xlsx"))
    lancer(S / "lister_polices_a_saisir.py", qualif)
    lancer(S / "ml" / "generer_comptes_fictifs.py")
    lancer(S / "ml" / "dedoublonner_splink.py", "--fictif")
    print("\nTerminé. Résultats dans reports/ ; Tableau : tableau/*.twb "
          "(sources dans reports/modele/).")
