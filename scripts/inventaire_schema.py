"""
inventaire_schema.py — Liste les tables staging de la base, leurs colonnes
et le taux de remplissage de chaque colonne. LECTURE SEULE.
N'affiche AUCUNE valeur : seulement des noms de colonnes et des comptages.

    python scripts/inventaire_schema.py

Sert à cadrer l'analyse « comptes réellement actifs » : savoir quels champs
existent (naissance, opportunités, historique d'activités…) et s'ils sont
remplis. Écrit aussi reports/inventaire_schema.csv.
"""

import sqlite3
import sys
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402


def main():
    conn = sqlite3.connect(RACINE / config.DB)
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name LIKE 'staging%' ORDER BY name")]
    lignes = []
    for t in tables:
        n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        print(f"\n{t} — {n} lignes, {len(cols)} colonnes")
        for c in cols:
            rempli = conn.execute(
                f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" IS NOT NULL '
                f"AND TRIM(CAST(\"{c}\" AS TEXT)) <> ''").fetchone()[0]
            pct = 100 * rempli / n if n else 0
            print(f"  {c:<45} {pct:5.1f} %")
            lignes.append({"table": t, "lignes": n, "colonne": c,
                           "remplies": rempli, "pct": round(pct, 1)})
    conn.close()
    sortie = RACINE / "reports" / "inventaire_schema.csv"
    sortie.parent.mkdir(exist_ok=True)
    pd.DataFrame(lignes).to_csv(sortie, index=False, encoding="utf-8")
    print(f"\n→ {sortie}")
    return 0


if __name__ == "__main__":
    sys.exit(main())