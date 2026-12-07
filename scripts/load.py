"""
Chargement des DataFrames en base SQLite et création des index.
"""

import sqlite3
import logging

INDEX = [
    ("staging_account", "Id"),
    ("staging_account", "ParentId"),
    ("staging_account", "OwnerId"),
    ("staging_contact", "AccountId"),
    ("staging_contract", "Account__c"),
    ("staging_contract", "OwnerId"),
    ("staging_contract", "Commission_Price_Book__c"),
    ("staging_opportunity", "AccountId"),
    ("staging_task", "AccountId"),
    ("staging_event", "AccountId"),
    ("staging_accountpartner", "Primary_Account__c"),
    ("staging_accountpartner", "Secondary_Account__c"),
    ("staging_user", "Id"),
    ("staging_commission_price_book", "Id"),
]


def nom_table(objet):
    return "staging_" + objet.lower().replace("__c", "")


def charger(donnees, conn):
    """Charge chaque DataFrame dans sa table de staging (remplacement complet)."""
    for objet, df in donnees.items():
        table = nom_table(objet)
        df.to_sql(table, conn, if_exists="replace", index=False)
        logging.info("%-30s : %6d lignes chargées", table, len(df))
    conn.commit()


def creer_index(conn, verbeux=False):
    """Recrée les index — indispensable après chaque chargement."""
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    poses = 0
    for table, colonne in INDEX:
        if table not in tables:
            if verbeux:
                print(f"  {table:<34} table absente")
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if colonne not in cols:
            if verbeux:
                print(f"  {table}.{colonne:<24} colonne absente")
            continue
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_{colonne} "
                     f"ON {table}({colonne})")
        poses += 1
        if verbeux:
            print(f"  {table}.{colonne:<24} OK")
    conn.execute("ANALYZE")
    conn.commit()
    logging.info("%d index créés", poses)
    return poses


if __name__ == "__main__":
    from config import DB
    conn = sqlite3.connect(DB)
    creer_index(conn, verbeux=True)
    conn.close()
    print("\nIndex créés.")