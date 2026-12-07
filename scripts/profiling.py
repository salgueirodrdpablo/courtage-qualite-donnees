"""
Génère les rapports de profiling ydata-profiling pour chaque table.
Attention : les HTML contiennent des échantillons de données réelles
→ reports/ doit rester dans le .gitignore.
"""

import sqlite3
import pandas as pd
from ydata_profiling import ProfileReport
from config import DB

TABLES = [
    "staging_account", "staging_contact", "staging_lead",
    "staging_opportunity", "staging_quote", "staging_contract",
    "staging_task", "staging_event", "staging_accountpartner",
]

conn = sqlite3.connect(DB)
existantes = {r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")}

for table in TABLES:
    if table not in existantes:
        print(f"{table:<30} table absente — ignorée")
        continue

    df = pd.read_sql(f"SELECT * FROM {table}", conn)
    if df.empty:
        print(f"{table:<30} table vide — ignorée")
        continue

    # Salesforce renvoie parfois des chaînes vides au lieu de NULL
    df = df.replace("", pd.NA)

    print(f"{table:<30} profiling de {len(df)} lignes...")
    profile = ProfileReport(df, title=f"Profiling — {table}", minimal=True)
    sortie = f"reports/profiling_{table}.html"
    profile.to_file(sortie)
    print(f"{'':<30} → {sortie}")

conn.close()
print("\nProfiling terminé.")