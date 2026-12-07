"""
trouver_texte_libre.py — Où se trouve réellement le texte libre ?

Scanne la base LOCALE. Aucun appel Salesforce, aucune donnée en sortie :
uniquement des noms de colonnes, des comptages et des longueurs.

POURQUOI
Les trois mécanismes de notes de Salesforce — ContentNote, l'objet Note
classique, et les ContentDocument de type SNOTE — renvoient zéro
enregistrement dans cette organisation (vérifié le 19.10.2026). Le texte
libre saisi par les courtiers est donc ailleurs : très probablement dans
les champs des tâches et des événements, c'est-à-dire l'historique
d'activité. Ce script le prouve au lieu de le supposer.

DEUX PARTIES
  1. Inventaire : quelles colonnes contiennent du texte, en quel volume.
  2. Pistes : combien de lignes mentionnent une résiliation, un décès, un
     déménagement, un numéro de téléphone ou une adresse e-mail.

La recherche de thèmes est faite en Python, sur du texte replié sans
accents : « RÉSILIÉ », « Résiliation » et « resilie » sont trouvés
ensemble. En SQL, LOWER() ne touche pas aux accents.

Le texte transite en mémoire, colonne par colonne. Rien n'est écrit.

Lancement :
    python scripts/trouver_texte_libre.py
"""

import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

import pandas as pd

import config

RACINE = Path(__file__).resolve().parent.parent

# Une colonne est retenue comme « texte libre » si elle contient au moins
# une valeur de cette longueur. En dessous, c'est un code, un statut ou un
# identifiant, pas une phrase.
LONGUEUR_MINIMALE = 40

# Les colonnes les plus volumineuses passées au crible des thèmes.
NB_COLONNES_ANALYSEES = 10

THEMES = {
    "résiliation":  ["resili", "annulation", "annule le", "plus client",
                     "sorti du portefeuille", "parti chez", "resiliation"],
    "décès":        ["decede", "deces", "succession", "heritier", "veuve",
                     "veuf"],
    "déménagement": ["demenag", "nouvelle adresse", "change d adresse",
                     "a demenage"],
    "sinistre":     ["sinistre", "degat", "accident"],
}

RE_TEL = re.compile(
    r"(?:(?:\+|00)41|0)\s*\(?\d{2}\)?[\s.\-/]*\d{3}[\s.\-/]*\d{2}[\s.\-/]*\d{2}")
RE_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]{2,}")
RE_BALISE = re.compile(r"<[^>]+>")


def normaliser(serie):
    """Minuscules sans accents, balises retirées — en Python, où Unicode
    est correctement géré."""
    def un(t):
        if not isinstance(t, str):
            return ""
        t = RE_BALISE.sub(" ", t)
        t = unicodedata.normalize("NFD", t)
        t = "".join(c for c in t if unicodedata.category(c) != "Mn")
        return t.lower()
    return serie.map(un)


def main():
    conn = sqlite3.connect(RACINE / config.DB)

    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name LIKE 'staging_%' ORDER BY name")]
    if not tables:
        print("✖ aucune table staging_ dans la base")
        return 1

    print(f"Scan de {len(tables)} tables\n")
    lignes = []

    for table in tables:
        total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if not total:
            continue
        colonnes = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        for col in colonnes:
            # Un identifiant n'est jamais du texte libre.
            if col == "Id" or col.endswith("Id") or col.endswith("__pc"):
                continue
            try:
                r = conn.execute(f"""
                    SELECT COUNT(*),
                           AVG(LENGTH(TRIM("{col}"))),
                           MAX(LENGTH(TRIM("{col}")))
                    FROM {table}
                    WHERE TRIM(COALESCE("{col}",'')) != ''
                """).fetchone()
            except sqlite3.Error:
                continue
            remplies, moyenne, maximum = r[0], r[1] or 0, r[2] or 0
            if remplies and maximum >= LONGUEUR_MINIMALE:
                lignes.append({
                    "table": table, "colonne": col,
                    "lignes_remplies": remplies,
                    "sur_total": total,
                    "taux_%": round(100 * remplies / total, 1),
                    "longueur_moyenne": round(moyenne),
                    "longueur_max": maximum,
                    "volume_caracteres": int(remplies * moyenne),
                })

    if not lignes:
        print("Aucune colonne de texte libre trouvée. "
              f"Seuil : au moins une valeur de {LONGUEUR_MINIMALE} caractères.")
        conn.close()
        return 0

    inventaire = pd.DataFrame(lignes).sort_values(
        "volume_caracteres", ascending=False).reset_index(drop=True)

    print("── OÙ EST LE TEXTE LIBRE ───────────────────────────────────────")
    print(inventaire.to_string(index=False))

    # ── Partie 2 : les pistes, sur les colonnes les plus volumineuses
    print(f"\n── PISTES DANS LES {NB_COLONNES_ANALYSEES} PLUS GROSSES "
          f"COLONNES ────────────")
    print("   (recherche sur texte replié sans accents ; aucun extrait affiché)\n")

    resultats = []
    for _, r in inventaire.head(NB_COLONNES_ANALYSEES).iterrows():
        table, col = r["table"], r["colonne"]
        serie = pd.read_sql(
            f'SELECT "{col}" AS t FROM {table} '
            f'WHERE TRIM(COALESCE("{col}",\'\')) != \'\'', conn)["t"]
        brut = serie.fillna("").astype(str)
        norm = normaliser(brut)

        ligne = {"table": table, "colonne": col, "lignes": len(norm)}
        for theme, motifs in THEMES.items():
            masque = False
            for m in motifs:
                masque = (norm.str.contains(m, regex=False)
                          if masque is False else
                          masque | norm.str.contains(m, regex=False))
            ligne[theme] = int(masque.sum()) if masque is not False else 0
        ligne["téléphone"] = int(brut.str.contains(RE_TEL, regex=True).sum())
        ligne["e-mail"] = int(brut.str.contains(RE_MAIL, regex=True).sum())
        resultats.append(ligne)
        print(f"   {table}.{col} analysé ({len(norm)} lignes)")

    conn.close()

    pistes = pd.DataFrame(resultats)
    print()
    print(pistes.to_string(index=False))

    print("\n── LECTURE ─────────────────────────────────────────────────────")
    print("Une colonne avec un gros volume ET des mentions de résiliation ou")
    print("de coordonnées est une source de réparation : l'information que")
    print("tes règles classent en « famille C — information manquante »")
    print("existe peut-être là, en texte libre.")
    print("\nColle cette sortie telle quelle : elle ne contient aucun extrait")
    print("de texte, seulement des comptages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())