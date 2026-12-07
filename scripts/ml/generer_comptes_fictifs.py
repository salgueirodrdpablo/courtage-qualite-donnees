"""
generer_comptes_fictifs.py — Base SQLite de comptes FICTIFS pour développer
et tester le dédoublonnage, sans aucune donnée client.

    python scripts/ml/generer_comptes_fictifs.py

Produit data/fictif/courtage_fictif.db avec les mêmes tables et colonnes
que la vraie base, pour ce dont le dédoublonnage a besoin :
    staging_account, staging_contract, staging_contact, v_compte_reel,
    v_comptes_lies, et les vues de Q07 (02_doublons.sql rejoué dessus).

Elle contient AUSSI une table que la vraie base n'a pas : verite_personne
(Id du compte → identifiant de la personne réelle). C'est la « vérité » qui
permet de mesurer la précision et le rappel réels du modèle — possible
uniquement sur des données fictives.

Pièges placés volontairement, ceux de nos données :
    · doublons avec faute de frappe, ordre Nom/Prénom inversé, champs
      manquants, téléphone écrit autrement, déménagement (NPA différent)
    · changement de nom (mariage) : même naissance, même e-mail
    · couples : même e-mail familial, même nom, même NPA — PAS des doublons
    · une adresse de représentant partagée par 40 comptes — PAS des doublons
    · homonymes : même nom, autre naissance, autre NPA — PAS des doublons
    · fausse date de naissance 01.01.1900
    · indépendant + entreprise à son nom, liés dans AccountPartner
"""

import random
import sqlite3
import unicodedata
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
SORTIE = RACINE / "data" / "fictif" / "courtage_fictif.db"
SQL_Q07 = RACINE / "scripts" / "sql" / "02_doublons.sql"

PRENOMS_F = ["Anne", "Marie", "Sophie", "Julie", "Laura", "Claire", "Nathalie",
             "Sandra", "Chantal", "Isabelle", "Monique", "Céline", "Valérie",
             "Sarah", "Elena", "Giulia", "Ursula", "Petra", "Andrea", "Nicole",
             "Martine", "Françoise", "Léa", "Chloé", "Emma", "Zoé", "Inès"]
PRENOMS_H = ["Jean", "Pierre", "Marc", "Luc", "Nicolas", "Thomas", "David",
             "Daniel", "Patrick", "Christophe", "Philippe", "Olivier", "Michel",
             "Stéphane", "Laurent", "Hans", "Peter", "Urs", "Marco", "Luca",
             "Paolo", "Yves", "Didier", "Hugo", "Louis", "Noah", "Samuel"]
NOMS = ["Müller", "Meier", "Schmid", "Keller", "Weber", "Huber", "Schneider",
        "Meyer", "Steiner", "Fischer", "Gerber", "Brunner", "Baumann", "Frei",
        "Zimmermann", "Moser", "Widmer", "Wyss", "Graf", "Roth", "Favre",
        "Rochat", "Bonvin", "Fontana", "Rossi", "Bianchi", "Dupont", "Martin",
        "Bernard", "Perret", "Jaquet", "Monnier", "Girard", "Pittet", "Blanc",
        "Chevalley", "Rey", "Cuendet", "Mottier", "Rapin", "Zbinden", "Aebi",
        "Bühler", "Jaccard", "Pasche", "Golay", "Berset", "Clerc", "Dubois",
        "de Weck", "von Arx", "Sutter", "Tschanz", "Python", "Ducrest"]
# Noms composés à partir de racines : sans cela, 55 noms × 27 prénoms
# produiraient bien plus d'homonymes qu'une vraie clientèle.
NOMS += [a + b for a in ["Ber", "Gil", "Mar", "Rot", "Wal", "Lin", "Hof",
                         "Kal", "Mor", "Zur", "Bal", "Fel", "Don", "Rich"]
         for b in ["mann", "ler", "ger", "et", "ard", "iger", "in", "ey",
                   "oud", "ini"]]
PRENOMS_F += ["Aline", "Brigitte", "Carla", "Denise", "Eva", "Fabienne",
              "Gisèle", "Hélène", "Irène", "Jeanne", "Karin", "Lucie",
              "Mélanie", "Noémie", "Odile", "Pauline", "Rachel", "Sylvie",
              "Tania", "Vanessa", "Yvonne", "Agnès", "Béatrice", "Corinne"]
PRENOMS_H += ["Alain", "Bernard", "Cédric", "Denis", "Éric", "Fabien",
              "Gilles", "Henri", "Igor", "Jacques", "Kevin", "Lionel",
              "Mathieu", "Nathan", "Oscar", "Pascal", "Raphaël", "Sébastien",
              "Thierry", "Vincent", "Xavier", "Yann", "Bruno", "Claude"]
DOMAINES = ["bluewin.ch", "gmail.com", "hispeed.ch", "sunrise.ch", "outlook.com"]
NPAS = [str(n) for n in range(1000, 1990, 7)]


def ascii(t):
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def telephone(r):
    num = f"7{r.randint(6, 9)}{r.randint(1000000, 9999999)}"
    return num


def ecrire_tel(num, r):
    """Le même numéro, écrit de l'une des façons rencontrées dans un CRM."""
    forme = r.choice(["0", "+41", "0041", "+41 ", "0 "])
    if forme == "0":
        return "0" + num
    if forme == "+41":
        return "+41" + num
    if forme == "0041":
        return "0041" + num
    if forme == "+41 ":
        return f"+41 {num[:2]} {num[2:5]} {num[5:7]} {num[7:]}"
    return f"0{num[:2]} {num[2:5]} {num[5:7]} {num[7:]}"


def faute(nom, r):
    """Une faute de frappe : une lettre remplacée, supprimée ou doublée."""
    if len(nom) < 4:
        return nom
    i = r.randint(1, len(nom) - 2)
    choix = r.choice(["remplace", "supprime", "double"])
    if choix == "remplace":
        return nom[:i] + r.choice("aeioudtnrs") + nom[i + 1:]
    if choix == "supprime":
        return nom[:i] + nom[i + 1:]
    return nom[:i] + nom[i] + nom[i:]


def generer(seed=42):
    r = random.Random(seed)
    comptes, verite, lies = [], [], []
    compteur = [0]

    def nouvel_id():
        compteur[0] += 1
        return f"001F{compteur[0]:011d}"

    def compte(personne, nom_affiche, est_personne=1, naissance=None,
               mail=None, tel=None, npa=None, prenom=None, nom=None):
        i = nouvel_id()
        # Comptes personnes : Prénom et Nom aussi en champs séparés, comme
        # FirstName / LastName dans Salesforce. 5 % mal saisis : tout le
        # nom dans LastName, prénom vide (ça arrive dans un vrai CRM).
        if est_personne and prenom and r.random() < 0.05:
            prenom, nom = None, nom_affiche
        comptes.append({
            "Id": i, "Name": nom_affiche, "IsPersonAccount": est_personne,
            "FirstName": prenom if est_personne else None,
            "LastName": nom if est_personne else None,
            "Statut_du_Compte__c": r.choice(["Actif"] * 8 + ["Résilié", None]),
            "CreatedDate": f"20{r.randint(23, 26)}-{r.randint(1, 12):02d}-01",
            "PersonBirthdate": naissance if est_personne else None,
            "PersonEmail": mail if est_personne else None,
            "Business_Email__c": None if est_personne else mail,
            "Adresse_e_mail_secondaire__c": None,
            "BillingPostalCode": npa, "PersonMailingPostalCode": None,
            "Phone": tel if r.random() < 0.4 else None,
            "PersonMobilePhone": tel if est_personne else None,
            "Telephone_Mobile_2__c": None, "PersonHomePhone": None,
        })
        verite.append({"Id": i, "personne": personne})
        return i

    def personne_aleatoire(k, femme=None):
        femme = r.random() < 0.5 if femme is None else femme
        p = {"id": f"P{k:05d}", "femme": femme,
             "prenom": r.choice(PRENOMS_F if femme else PRENOMS_H),
             "nom": r.choice(NOMS),
             "naissance": f"{r.randint(1940, 2004)}-{r.randint(1, 12):02d}-"
                          f"{r.randint(1, 28):02d}",
             "npa": r.choice(NPAS), "tel": telephone(r)}
        p["mail"] = (f"{ascii(p['prenom'])}.{ascii(p['nom']).replace(' ', '')}"
                     f"{r.randint(1, 99) if r.random() < 0.3 else ''}"
                     f"@{r.choice(DOMAINES)}")
        return p

    def nom_affiche(p, inverse=None):
        inverse = r.random() < 0.3 if inverse is None else inverse
        return f"{p['nom']} {p['prenom']}" if inverse else f"{p['prenom']} {p['nom']}"

    def fiche(p, nom=None, garder=0.75):
        """Une fiche de p, avec des champs manquants au hasard."""
        return compte(p["id"], nom or nom_affiche(p),
                      prenom=p["prenom"], nom=p["nom"],
                      naissance=p["naissance"] if r.random() < 0.7 else None,
                      mail=p["mail"] if r.random() < garder else None,
                      tel=ecrire_tel(p["tel"], r) if r.random() < garder else None,
                      npa=p["npa"] if r.random() < 0.9 else None)

    personnes = [personne_aleatoire(k) for k in range(2500)]
    for p in personnes:
        fiche(p)

    # ── Vrais doublons (250) : une seconde fiche de la même personne
    for p in r.sample(personnes, 250):
        piege = r.choice(["faute", "inverse", "manquants", "tel", "demenage",
                          "prenom_compose"])
        nom = nom_affiche(p)
        famille = p["nom"]
        prenom = p["prenom"]
        if piege == "prenom_compose":      # « Claire » → « Marie Claire »
            prenom = f"{r.choice(PRENOMS_F if p['femme'] else PRENOMS_H)} {p['prenom']}"
            nom = f"{prenom} {p['nom']}"
        if piege == "faute":
            famille = faute(p["nom"], r)
            nom = nom_affiche({**p, "nom": famille})
        elif piege == "inverse":
            nom = nom_affiche(p, inverse=not nom.startswith(p["prenom"]))
        q = dict(p)
        if piege == "demenage":
            q["npa"] = r.choice(NPAS)
        compte(p["id"], nom, prenom=prenom, nom=famille,
                   naissance=p["naissance"] if r.random() < 0.6 else None,
                   mail=None if piege == "manquants" else
                   (p["mail"] if r.random() < 0.6 else None),
                   tel=None if piege == "manquants" else
                   (ecrire_tel(p["tel"], r) if r.random() < 0.6 else None),
                   npa=q["npa"])

    # ── Changement de nom (40) : nouveau nom, même naissance et e-mail
    for p in r.sample([x for x in personnes if x["femme"]], 40):
        nouveau = r.choice(NOMS)
        compte(p["id"], f"{p['prenom']} {nouveau}",
               prenom=p["prenom"], nom=nouveau,
               naissance=p["naissance"], mail=p["mail"],
               tel=ecrire_tel(p["tel"], r), npa=p["npa"])

    # ── Couples (300) : même nom, même e-mail familial, même NPA
    for k in range(300):
        a = personne_aleatoire(10000 + k, femme=False)
        b = personne_aleatoire(20000 + k, femme=True)
        b["nom"], b["npa"] = a["nom"], a["npa"]
        commun = f"famille.{ascii(a['nom']).replace(' ', '')}{k}@{r.choice(DOMAINES)}"
        for p in (a, b):
            compte(p["id"], nom_affiche(p, inverse=False),
                   prenom=p["prenom"], nom=p["nom"],
                   naissance=p["naissance"] if r.random() < 0.7 else None,
                   mail=commun, tel=ecrire_tel(p["tel"], r)
                   if r.random() < 0.6 else None, npa=p["npa"])

    # ── Représentant (40 comptes) : même adresse, personnes différentes
    for k in range(40):
        p = personne_aleatoire(30000 + k)
        compte(p["id"], nom_affiche(p), prenom=p["prenom"], nom=p["nom"],
               naissance=p["naissance"] if r.random() < 0.7 else None,
               mail="gestion@representant-fictif.ch", npa=p["npa"])

    # ── Homonymes (40 paires) : même nom, autre naissance, autre NPA
    for k in range(40):
        a = personne_aleatoire(40000 + k)
        b = personne_aleatoire(50000 + k, femme=a["femme"])
        b["prenom"], b["nom"] = a["prenom"], a["nom"]
        for p in (a, b):
            compte(p["id"], nom_affiche(p, inverse=False),
                   prenom=p["prenom"], nom=p["nom"],
                   naissance=p["naissance"], mail=p["mail"]
                   if r.random() < 0.5 else None, npa=p["npa"])

    # ── Fausse date de naissance (30 comptes sans lien entre eux)
    for k in range(30):
        p = personne_aleatoire(60000 + k)
        compte(p["id"], nom_affiche(p), prenom=p["prenom"], nom=p["nom"],
               naissance="1900-01-01",
               mail=p["mail"] if r.random() < 0.5 else None, npa=p["npa"])

    # ── Indépendant + entreprise à son nom, liés (30) : PAS des doublons
    for k in range(30):
        p = personne_aleatoire(70000 + k)
        a = compte(p["id"], nom_affiche(p, inverse=False),
                   prenom=p["prenom"], nom=p["nom"],
                   naissance=p["naissance"], mail=p["mail"], npa=p["npa"])
        b = compte(p["id"] + "-E", f"{p['prenom']} {p['nom']} Sàrl",
                   est_personne=0, mail=p["mail"], npa=p["npa"])
        lies += [(a, b), (b, a)]

    # ── Client saisi deux fois, chaque fiche liée au même conjoint (20) :
    # les deux fiches sont dans le même FOYER sans lien direct entre
    # elles. Ce SONT des doublons.
    for k in range(20):
        p = personne_aleatoire(80000 + k, femme=False)
        c = personne_aleatoire(90000 + k, femme=True)
        c["nom"] = p["nom"]
        conj = compte(c["id"], nom_affiche(c, inverse=False),
                      prenom=c["prenom"], nom=c["nom"],
                      naissance=c["naissance"], mail=c["mail"], npa=p["npa"])
        for _ in range(2):
            f = compte(p["id"], nom_affiche(p), prenom=p["prenom"],
                       nom=p["nom"], naissance=p["naissance"]
                       if r.random() < 0.8 else None,
                       mail=p["mail"] if r.random() < 0.7 else None,
                       npa=p["npa"])
            lies += [(f, conj), (conj, f)]

    # ── Entreprises seules (150)
    for k in range(150):
        nom = f"{r.choice(['Garage', 'Boulangerie', 'Fiduciaire', 'Menuiserie', 'Cabinet'])} {r.choice(NOMS)} {r.choice(['SA', 'Sàrl', 'AG', ''])}".strip()
        compte(f"E{k:05d}", nom, est_personne=0,
               mail=f"info@{ascii(nom.split()[1])}{k}.ch", npa=r.choice(NPAS))

    r.shuffle(comptes)
    return comptes, verite, lies


def main():
    import pandas as pd
    comptes, verite, lies = generer()
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    if SORTIE.exists():
        SORTIE.unlink()
    conn = sqlite3.connect(SORTIE)
    # toutes les colonnes de l'extraction réelle : 02_doublons.sql évolue
    # (Salutation, PersonMailing* ajoutés le 23.11) sans casser ce générateur
    import sys
    sys.path.insert(0, str(RACINE / "scripts"))
    from extract_salesforce import OBJETS
    df = pd.DataFrame(comptes)
    for c in OBJETS["Account"]:
        if c not in df.columns:
            df[c] = None
    df.to_sql("staging_account", conn, index=False)
    pd.DataFrame(verite).to_sql("verite_personne", conn, index=False)
    pd.DataFrame(lies, columns=["compte_a", "compte_b"]).to_sql(
        "calc_comptes_lies", conn, index=False)
    conn.executescript("""
        CREATE TABLE staging_contract(Account__c);
        CREATE TABLE staging_contact(AccountId);
        CREATE VIEW v_compte_reel AS SELECT * FROM staging_account;
        CREATE VIEW v_comptes_lies AS SELECT * FROM calc_comptes_lies;
    """)
    if SQL_Q07.exists():
        conn.executescript(SQL_Q07.read_text(encoding="utf-8"))
    conn.commit()
    n_pers = len({v["personne"] for v in verite})
    print(f"{len(comptes)} comptes fictifs, {n_pers} personnes réelles "
          f"→ {len(comptes) - n_pers} fiches en trop (vrais doublons)")
    if SQL_Q07.exists():
        q07 = conn.execute("SELECT COUNT(*) FROM v_q07_doublons_resume").fetchone()[0]
        print(f"Q07 (règles) sur ces données : {q07} comptes")
    conn.close()
    print(f"→ {SORTIE}")


if __name__ == "__main__":
    main()