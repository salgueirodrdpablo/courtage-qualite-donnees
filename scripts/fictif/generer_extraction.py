"""
generer_extraction.py — Remplace l'extraction Salesforce par des données FICTIVES.

    python scripts/run_pipeline.py --fictif          (utilisé par l'orchestrateur)
    python scripts/fictif/generer_extraction.py      (seul : écrit data/courtage.db)

Renvoie exactement ce que renvoie extract_salesforce.extraire_tout() : un
dictionnaire {objet: DataFrame} avec, pour chaque objet, TOUTES les colonnes
de extract_salesforce.OBJETS. Le reste du pipeline ne voit aucune différence.

Aucune donnée réelle : noms tirés de courtes listes, Id contenant « FAKE »,
sociétés « Alpha » / « Beta ». Graine fixe : deux exécutions produisent la
même base. Les défauts que le pipeline doit trouver sont injectés exprès :
    · doublons, champs manquants, e-mails et téléphones invalides
    · mineurs au statut Actif, fiches de test, décès
    · clients actifs sans police, polices sans numéro ou aux dates incohérentes
    · tâches « marqueurs » datées 2099 (fausses consignes « ne pas contacter »)
    · clôtures de tâches en masse (rafales de 25 dans la même minute)
    · chaînes d'appels sans réponse NR1 → NR5, deux tours = injoignable
    · NR suivi d'un rendez-vous fixé le lendemain (= vrai contact)
    · tâches posées sur la police (WhatId), sur un proche (WhoId),
      ou partagées (TaskRelation) ; newsletter envoyée en masse
    · opportunités en cours, en retard, oubliées ; résiliations annoncées
"""

import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import PREFIXE_COMPAGNIES  # noqa: E402
from extract_salesforce import OBJETS  # noqa: E402

DATE_REFERENCE = date.today()
GRAINE = 42
N_COMPTES = 3000

PRENOMS = ["Léa", "Noah", "Emma", "Luca", "Mia", "Elias", "Lina", "Gabriel", "Zoé", "Louis",
           "Chloé", "Nathan", "Sara", "Hugo", "Anna", "Léo", "Julie", "Tim", "Laura", "Matteo",
           "Inès", "David", "Nina", "Samuel", "Clara", "Yann", "Elena", "Marc", "Alice", "Rémy",
           "Jade", "Adam", "Lou", "Arthur", "Eva", "Jules", "Rose", "Simon", "Maëlle", "Thomas",
           "Lucie", "Noé", "Margaux", "Robin", "Jeanne", "Loïc", "Agathe", "Bastien", "Céline", "Fabio",
           "Sofia", "Kevin", "Ana", "Joël", "Romane", "Diego", "Mélanie", "Cyril", "Amélie", "Pascal"]
# ~600 noms de famille inventés (syllabes) : peu d'homonymes, comme dans la réalité
NOMS = [d + f for d in ["Ber", "Bon", "Cha", "Del", "Du", "Fa", "Ger", "Hen", "Ja", "Mau", "Mon",
                        "Per", "Pit", "Ros", "Schal", "Tin", "Vol", "Cou", "Gri", "Lam", "Mar",
                        "Nic", "Rob", "Sau"]
        for f in ["set", "vin", "puis", "croix", "bey", "vre", "ber", "choz", "quet", "ron",
                  "nier", "rin", "tet", "sier", "ler", "guely", "ery", "den", "llet", "bert",
                  "chet", "oud", "ard", "az", "ey"]]
METIERS = ["Atelier", "Cabinet", "Garage", "Boulangerie", "Fiduciaire", "Menuiserie",
           "Pharmacie", "Studio", "Cabinet dentaire", "Physio"]
VILLES = [(str(npa), f"Ville-{npa}") for npa in range(1000, 2900, 47)]   # ~40 localités fictives
COMPAGNIES = ["Allianz", "AXA", "Baloise", "Generali", "Helvetia", "Mobilière", "Swiss Life",
              "Vaudoise", "Zurich", "CSS", "Groupe Mutuel", "Helsana"]
# Noms de produits tels que data/correspondance_produits.csv les classe :
# chacune des familles d'équipement est représentée.
PRODUITS = [("LAMal", 20), ("LCA complémentaire", 13), ("Ménage RC privée", 16), ("Voiture", 11),
            ("Moto", 2), ("Protection juridique", 7), ("Vie 3A", 10), ("3A Bancaire", 3),
            ("Vie 3B", 5), ("Bâtiment", 3), ("Garantie de loyer", 2), ("Assurance voyage", 3),
            ("Assurance animaux", 1), ("Placement Whisky", 1), ("LPP", 2), ("RC Pro", 3)]
STATUTS = [("Actif", 58), ("En négociation", 8), ("Résilié", 13), ("Disqualifié", 8),
           ("Ne_pas_contacter", 5), ("À l'étranger", 2), ("", 2)]
DEPARTEMENTS = [("Alpha Privé", 40), ("Alpha Med", 14), ("Alpha Med Pro", 8), ("Alpha Pro", 10),
                ("Alpha Invest", 4), ("Beta Privé", 18), ("Beta Pro", 6)]
OBJETS_SUIVI = ["Suivi Général", "Suivi LAMal", "Bilan annuel", "Contrôle Qualité",
                "Suivi Invest", "Relance offre", "Contrôle réception"]


class Ids:
    """Id factices à 18 caractères : préfixe Salesforce + FAKE + compteur."""

    def __init__(self):
        self.n = {}

    def __call__(self, prefixe):
        self.n[prefixe] = self.n.get(prefixe, 0) + 1
        return f"{prefixe}FAKE{self.n[prefixe]:0{14 - len(prefixe)}d}"[:18].ljust(18, "0")


def dt(d):
    """Date-heure au format de l'API Salesforce (suffixe +0000)."""
    return None if d is None else d.strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def ds(d):
    return None if d is None else d.isoformat()


def generer(n_comptes=N_COMPTES, graine=GRAINE, ref=None):
    ref = ref or DATE_REFERENCE
    r = random.Random(graine)
    new = Ids()
    t0 = datetime.combine(ref, datetime.min.time())
    debut_reel = datetime(2023, 9, 1, 8)
    jours_dispo = (t0 - debut_reel).days

    def choix(ponderes):
        valeurs, poids = zip(*ponderes)
        return r.choices(valeurs, poids)[0]

    def echantillon(seq, k):
        seq = list(seq)
        return r.sample(seq, min(k, len(seq)))

    def moment(jours_min, jours_max):
        """Instant ouvré entre jours_min et jours_max jours avant la référence."""
        j = r.randint(jours_min, max(jours_min, jours_max))
        return t0 - timedelta(days=j) + timedelta(hours=r.randint(8, 17), minutes=r.randint(0, 59),
                                                   seconds=r.randint(0, 59))

    def d(n):
        return ref + timedelta(days=n)

    # ── Référentiels ────────────────────────────────────────────────────
    rt = [{"Id": new("012"), "Name": "Person Account", "DeveloperName": "PersonAccount",
           "SobjectType": "Account", "IsActive": True},
          {"Id": new("012"), "Name": "Business Account", "DeveloperName": "Business_Account",
           "SobjectType": "Account", "IsActive": True}]
    rt_personne, rt_entreprise = rt[0]["Id"], rt[1]["Id"]
    users = []
    for i, (role, actif) in enumerate([("Conseiller", True)] * 7 + [("Conseiller", False)] * 2
                                      + [("Téléphoniste", True), ("Direction", True),
                                         ("Utilisateur technique", True)], 1):
        nom_u = role if role == "Utilisateur technique" else f"{role} {i:02d}"
        users.append({"Id": new("005"), "Name": nom_u,
                      "Username": f"user{i:02d}@exemple-courtage.ch.fictif",
                      "Email": f"user{i:02d}@exemple-courtage.ch", "IsActive": actif, "_role": role})
    conseillers = [u["Id"] for u in users if u["_role"] == "Conseiller" and u["IsActive"]]
    inactifs = [u["Id"] for u in users if not u["IsActive"]]
    telephoniste = next(u["Id"] for u in users if u["_role"] == "Téléphoniste")

    comptes, contacts, partenaires, polices, opps, devis, leads = [], [], [], [], [], [], []
    taches, events, emails, email_rel, task_rel = [], [], [], [], []
    tarifs = []

    # compagnies d'assurance stockées comme comptes (référentiel, pas des clients)
    for nom in COMPAGNIES:
        n = len([c for c in comptes]) + 1
        comptes.append({"Id": f"{PREFIXE_COMPAGNIES}{n:0{18 - len(PREFIXE_COMPAGNIES)}d}",
                        "Name": nom, "IsPersonAccount": False, "RecordTypeId": rt_entreprise,
                        "CreatedDate": dt(debut_reel - timedelta(days=30)), "Type": "Compagnie"})
    for nom, _ in PRODUITS:
        tarifs.append({"Id": new("a0P"), "Name": f"{nom} {ref.year}", "Friendly_Name__c": nom,
                       "Produit_Name__c": nom, "Reference_Year__c": str(ref.year), "Active__c": True,
                       "CreatedDate": dt(debut_reel)})

    # ── Comptes ─────────────────────────────────────────────────────────
    def adresse():
        npa, ville = r.choice(VILLES)
        return f"Rue des Fictifs {r.randint(1, 99)}", npa, ville

    def compte(prenom, nom, naissance, statut, entreprise=False, departement=None, adr=None):
        rue, npa, ville = adr or adresse()
        cree = moment(3, jours_dispo)
        a = {"Id": new("001"), "IsPersonAccount": not entreprise,
             "RecordTypeId": rt_entreprise if entreprise else rt_personne,
             "FirstName": None if entreprise else prenom, "LastName": nom,
             "Name": nom if entreprise else f"{prenom} {nom}",
             "PersonBirthdate": ds(naissance), "Statut_du_Compte__c": statut or None,
             "Societe_traitante__c": None, "Departement__pc": None, "Departement_ac__c": None,
             "BillingStreet": rue, "BillingPostalCode": npa,
             "BillingCity": ville, "BillingCountry": "Suisse",
             "PersonEmail": None, "Phone": None, "PersonMobilePhone": None,
             "Correspondance__c": r.choice(["E-mail", "E-mail", "Courrier", None]),
             "OwnerId": r.choice(conseillers + inactifs[:1]), "Decede__pc": False,
             "CreatedDate": dt(cree), "LastModifiedDate": dt(cree + timedelta(days=r.randint(0, 90)))}
        if not entreprise:                                       # compte personne : adresse postale
            for champ in ("Street", "PostalCode", "City", "Country"):
                a["PersonMailing" + champ] = a.pop("Billing" + champ)
        dep = departement or choix(DEPARTEMENTS)
        a["Societe_traitante__c"] = dep.split()[0]
        a["Departement_ac__c" if entreprise else "Departement__pc"] = dep
        if r.random() < 0.85:
            base = (prenom or "info").lower().replace("é", "e").replace("ë", "e")
            a["PersonEmail"] = f"{base}.{nom.split()[0].lower()}{r.randint(1, 999)}@exemple.ch"
        if r.random() < 0.85:
            a["PersonMobilePhone"] = f"+41 7{r.randint(6, 9)} {r.randint(100, 999)} " \
                                     f"{r.randint(10, 99)} {r.randint(10, 99)}"
        comptes.append(a)
        contacts.append({"Id": new("003"), "AccountId": a["Id"], "FirstName": a["FirstName"],
                         "LastName": nom, "Birthdate": a["PersonBirthdate"], "Email": a["PersonEmail"],
                         "MobilePhone": a["PersonMobilePhone"], "OwnerId": a["OwnerId"],
                         "CreatedDate": a["CreatedDate"], "LastModifiedDate": a["CreatedDate"],
                         "_personne": not entreprise})
        return a

    def lien(principal, secondaire, relation):
        partenaires.append({"Id": new("a0L"), "Name": f"{relation}", "Primary_Account__c": principal["Id"],
                            "Secondary_Account__c": secondaire["Id"], "Main_Relation__c": relation,
                            "Primary_Account_Name__c": principal["Name"],
                            "Secondary_Account_Name__c": secondaire["Name"],
                            "CreatedDate": principal["CreatedDate"]})

    def naissance(age_min, age_max):
        return ref - timedelta(days=r.randint(age_min * 365, age_max * 365))

    while len(comptes) < n_comptes:
        nom, statut = r.choice(NOMS), choix(STATUTS)
        if r.random() < 0.06:
            compte(None, f"{r.choice(METIERS)} {nom} Sàrl", None, statut, entreprise=True,
                   departement=r.choice(["Alpha Pro", "Beta Pro"]))
            continue
        if r.random() < 0.35:                                    # foyer
            dep, adr = choix(DEPARTEMENTS), adresse()          # un foyer = une adresse
            chef = compte(r.choice(PRENOMS), nom, naissance(30, 70), statut, departement=dep, adr=adr)
            if r.random() < 0.8:
                p = compte(r.choice(PRENOMS), nom, naissance(28, 68), statut, departement=dep, adr=adr)
                lien(chef, p, r.choice(["Conjoint", "Concubin"]))
                lien(p, chef, r.choice(["Conjoint", "Concubin"]))
            for _ in range(r.choice([0, 0, 1, 2])):
                age = r.randint(0, 25)
                # quelques mineurs restent « Actif » : défaut à détecter (Q mineurs)
                st = statut if age >= 18 or r.random() < 0.15 else "Ne_pas_contacter"
                e = compte(r.choice(PRENOMS), nom, naissance(age, age) - timedelta(days=r.randint(0, 300)),
                           st, departement=dep, adr=adr)
                if r.random() < 0.8:                             # le lien manque parfois
                    lien(chef, e, "Enfant")
                    if r.random() < 0.7:                         # le lien retour aussi
                        lien(e, chef, "Parent")
        else:
            compte(r.choice(PRENOMS), nom, naissance(19, 85), statut)

    personnes = [c for c in comptes if c["IsPersonAccount"] and "FAKE" in c["Id"]]
    actifs = [c for c in personnes if c["Statut_du_Compte__c"] == "Actif"]
    for a in echantillon(personnes, 45):
        a["PersonBirthdate"] = None
    for a in echantillon(personnes, 30):
        a["PersonEmail"] = r.choice(["pas-un-email", "nom@@exemple.ch", "x@y"])
    for a in echantillon(personnes, 60):
        a["PersonEmail"] = a["PersonMobilePhone"] = None        # injoignables
    for a in echantillon(personnes, 15):
        a["Decede__pc"] = True
    for a in echantillon(personnes, 40):                         # doublons
        b = dict(a, Id=new("001"), CreatedDate=dt(moment(1, 300)))
        if r.random() < 0.4:
            b["FirstName"] = b["FirstName"][:-1] + "e"           # faute de frappe
            b["Name"] = f"{b['FirstName']} {b['LastName']}"
        comptes.append(b)
        contacts.append({"Id": new("003"), "AccountId": b["Id"], "FirstName": b["FirstName"],
                         "LastName": b["LastName"], "CreatedDate": b["CreatedDate"], "_personne": True})
    for _ in range(3):                                           # fiches de test
        t = compte("Test", "TEST", None, "Actif")
        t["Departement__pc"] = "Test"
        t["CreatedDate"] = dt(debut_reel - timedelta(days=200))

    contact_de = {}
    for c in contacts:
        contact_de.setdefault(c["AccountId"], c["Id"])
    compte_de_contact = {c["Id"]: c["AccountId"] for c in contacts}

    # ── Polices, opportunités, devis, leads ─────────────────────────────
    def police(a, active):
        debut = moment(30, jours_dispo + 2000).date()
        fin = debut + timedelta(days=365 * r.randint(1, 10))
        if active and fin <= ref:
            fin = ref + timedelta(days=r.randint(5, 900))
        produit = choix(PRODUITS)
        p = {"Id": new("a0C"), "Account__c": a["Id"], "Name": f"{produit} {a['LastName']}",
             "N_de_Police__c": f"{r.randint(10, 99)}.{r.randint(100, 999)}.{r.randint(100, 999)}",
             "Type_d_assurance__c": produit, "Produit__c": produit,
             "Status__c": "Active" if active else r.choice(["Résiliée", "Résiliée", "Clôturée"]),
             "StartDate__c": ds(debut), "EndDate__c": ds(fin), "Date_de_resiliation__c": None,
             "Supplier__c": r.choice(COMPAGNIES + ["axa", "Allianz Suisse", "La Mobilière"]),
             "Commission_Price_Book__c": r.choice(tarifs)["Id"], "OwnerId": a["OwnerId"],
             "CreatedDate": dt(max(datetime.combine(debut, datetime.min.time()), debut_reel)
                               + timedelta(hours=10)),
             "LastModifiedDate": dt(t0 - timedelta(days=r.randint(1, 300)))}
        if active and r.random() < 0.02:
            p["Date_de_resiliation__c"] = ds(ref - timedelta(days=r.randint(1, 60)))
        polices.append(p)

    for a in comptes:
        if "FAKE" not in a["Id"]:
            continue
        s = a["Statut_du_Compte__c"]
        if s in ("Actif", "Résilié", "Ne_pas_contacter", "À l'étranger") and \
                not (s == "Actif" and r.random() < 0.18):        # actif sans police saisie
            for _ in range(r.choice([1, 2, 2, 3, 3, 4, 5])):
                police(a, active=s == "Actif" and r.random() < 0.9)
    for p in echantillon(polices, 30):
        p["N_de_Police__c"] = None
    for p in echantillon(polices, 25):
        p["Status__c"] = None
    for p in echantillon(polices, 12):
        p["EndDate__c"] = ds(date.fromisoformat(p["StartDate__c"]) - timedelta(days=30))
    for p in echantillon(polices, 15):
        p["Supplier__c"] = None

    for a in comptes:
        if "FAKE" not in a["Id"] or a["Statut_du_Compte__c"] not in ("Actif", "En négociation") \
                or r.random() > (0.6 if a["Statut_du_Compte__c"] == "En négociation" else 0.15):
            continue
        cree = moment(10, min(jours_dispo, 3 * 365))
        cas = choix([("en_cours", 30), ("retard", 10), ("oubliee", 15), ("gagnee", 25), ("perdue", 20)])
        close = {"en_cours": d(r.randint(5, 120)), "retard": d(-r.randint(5, 150)),
                 "oubliee": d(-r.randint(200, 800))}.get(cas, cree.date() + timedelta(days=60))
        produit = choix(PRODUITS)
        o = {"Id": new("006"), "AccountId": a["Id"], "Name": f"{produit} - {cree.year} - Bilan",
             "Produit__c": produit, "Type": "Nouvelle affaire", "CloseDate": ds(close),
             "StageName": {"gagnee": "Signée", "perdue": "Non signée"}.get(cas, "Envoyée au client"),
             "OwnerId": a["OwnerId"], "CreatedDate": dt(cree), "LastModifiedDate": dt(cree)}
        opps.append(o)
        if r.random() < 0.5:
            devis.append({"Id": new("0Q0"), "AccountId": a["Id"], "OpportunityId": o["Id"],
                          "QuoteNumber": f"{len(devis) + 1:08d}", "Name": f"Offre {produit}",
                          "Status": {"gagnee": "Accepted", "perdue": "Denied"}.get(cas, "Presented"),
                          "OwnerId": a["OwnerId"], "CreatedDate": dt(cree + timedelta(days=3))})

    for a in echantillon(personnes, 400):
        cree = datetime.strptime(a["CreatedDate"][:19], "%Y-%m-%dT%H:%M:%S") - timedelta(days=r.randint(1, 30))
        leads.append({"Id": new("00Q"), "FirstName": a["FirstName"], "LastName": a["LastName"],
                      "Status": "Converted", "LeadSource": r.choice(["Recommandation", "Site web", "Salon"]),
                      "Departement__c": a["Departement__pc"], "ConvertedAccountId": a["Id"],
                      "ConvertedContactId": contact_de.get(a["Id"]), "Date_de_naissance__c": a["PersonBirthdate"],
                      "OwnerId": a["OwnerId"], "CreatedDate": dt(cree), "LastModifiedDate": dt(cree)})

    # ── Activités ───────────────────────────────────────────────────────
    def tache(compte_id, objet, echeance, fermee, owner=None, cree=None, **kw):
        cree = cree or datetime.combine(echeance, datetime.min.time()) - timedelta(
            days=r.randint(1, 60), hours=-r.randint(8, 17))
        cree = max(min(cree, t0 - timedelta(hours=2)), debut_reel)
        owner = owner or r.choice(conseillers)
        t = {"Id": new("00T"), "AccountId": compte_id, "WhoId": contact_de.get(compte_id), "WhatId": compte_id,
             "Subject": objet, "ActivityDate": ds(echeance), "IsClosed": fermee,
             "Status": "Completed" if fermee else r.choice(["Not Started", "Not Started", "Open"]),
             "Priority": "Normal", "Type": "Call", "TaskSubtype": "Task", "CompletedDateTime": None,
             "IsArchived": False, "CreatedById": owner, "OwnerId": owner,
             "CreatedDate": dt(cree), "LastModifiedDate": dt(cree)}
        if fermee:
            fin = datetime.combine(min(echeance, ref - timedelta(days=1)), datetime.min.time()) \
                + timedelta(hours=r.randint(8, 17), minutes=r.randint(0, 59))
            fin = max(fin, cree + timedelta(minutes=5))
            t["CompletedDateTime"] = t["LastModifiedDate"] = dt(fin)
        t.update(kw)
        taches.append(t)
        return t

    vrais_comptes = [c for c in comptes if "FAKE" in c["Id"] and c.get("Departement__pc") != "Test"]
    polices_de = {}
    for p in polices:
        polices_de.setdefault(p["Account__c"], []).append(p)

    for a in comptes:
        aid, s = a["Id"], a.get("Statut_du_Compte__c")
        if "FAKE" not in aid or a.get("Departement__pc") == "Test":
            continue
        anciennete = (t0 - datetime.strptime(a["CreatedDate"][:10], "%Y-%m-%d")).days
        for _ in range(r.randint(0, 6)):                          # historique de contacts
            tache(aid, r.choice(OBJETS_SUIVI), d(-r.randint(5, max(6, anciennete))), True)
        for _ in range(r.randint(0, 2)):
            debut = moment(5, max(6, anciennete))
            events.append({"Id": new("00U"), "AccountId": aid, "WhoId": contact_de.get(aid), "WhatId": aid,
                           "Subject": "Rendez-vous bilan", "Type_d_Entretien__c": "Bilan",
                           "StartDateTime": dt(debut), "EndDateTime": dt(debut + timedelta(hours=1)),
                           "ActivityDateTime": dt(debut), "ActivityDate": ds(debut.date()),
                           "DurationInMinutes": 60, "IsAllDayEvent": False, "OwnerId": a["OwnerId"],
                           "CreatedDate": dt(debut - timedelta(days=r.randint(2, 20))),
                           "LastModifiedDate": dt(debut)})
        if a["PersonEmail"] and r.random() < 0.3:
            m = {"Id": new("02s"), "RelatedToId": aid, "MessageDate": dt(moment(3, min(900, anciennete + 3))),
                 "Incoming": bool(r.randint(0, 1)), "Status": "3"}
            m["CreatedDate"] = m["MessageDate"]
            emails.append(m)
        if s != "Actif":
            if s == "Ne_pas_contacter" and r.random() < 0.6:
                tache(aid, "Ne pas contacter", date(2099, 12, 31), False, owner=telephoniste)
            continue
        cas = choix([("planifie", 42), ("retard", 25), ("sans", 22), ("marqueur", 4),
                     ("nr_inj", 2), ("nr_ok", 5)])
        if cas == "planifie":
            tache(aid, r.choice(["Suivi Général", "Suivi LAMal", "Bilan annuel"]), d(r.randint(1, 400)), False)
        elif cas == "retard":
            tache(aid, r.choice(OBJETS_SUIVI), d(-r.randint(1, 800)), False,
                  owner=r.choice(conseillers + inactifs))
        elif cas == "marqueur":
            tache(aid, r.choice(["Ne pas contacter", "Archive client"]), date(2099, 12, 31), False,
                  owner=telephoniste)
        elif cas == "nr_inj":
            n0 = -r.randint(150, 400)
            for _ in range(2):
                for k in range(1, 6):
                    n0 += r.randint(3, 15)
                    tache(aid, f"NR{k} - Suivi Général", d(n0), True, owner=telephoniste)
        elif cas == "nr_ok":
            n0 = -r.randint(20, 300)
            nr = tache(aid, "NR2 - Suivi Général", d(n0), True, owner=telephoniste)
            fin = datetime.strptime(nr["CompletedDateTime"][:19], "%Y-%m-%dT%H:%M:%S")
            tache(aid, "Fixer Bilan", d(n0 + 20), r.random() < 0.5, cree=fin + timedelta(hours=2))
        if r.random() < 0.04:
            tache(aid, r.choice(["Client décédé - clôturer", "Ne souhaite plus être suivi",
                                 "Parti à l'étranger"]), d(-r.randint(30, 600)), True)
        for p in polices_de.get(aid, []):                         # tâche posée sur la police
            if r.random() < 0.06:
                tache(None, "Contrôle Qualité police", d(r.randint(-200, 200)), False,
                      WhatId=p["Id"], WhoId=None)

    # tâches sans objet, que le modèle en étoile doit proposer de clore
    # (relance automatique redondante, appel manqué ancien, doublon,
    # tâche ouverte sur un compte disqualifié)
    tech = users[-1]["Id"]
    for a in echantillon([c for c in vrais_comptes if c.get("Statut_du_Compte__c") == "Actif"], 160):
        tache(a["Id"], "Client non suivi depuis 1 an", d(-r.randint(150, 220)), False, owner=tech)
    for a in echantillon(vrais_comptes, 70):
        tache(a["Id"], f"Voicemail from +41 7{r.randint(6, 9)} xxx xx xx", d(-r.randint(31, 300)), False,
              owner=telephoniste)
    for t in echantillon([t for t in taches if not t["IsClosed"] and t["AccountId"]
                          and t["ActivityDate"] and t["ActivityDate"] < "2090"], 60):
        tache(t["AccountId"], t["Subject"], date.fromisoformat(t["ActivityDate"]) + timedelta(days=r.randint(0, 20)),
              False)
    for a in echantillon([c for c in vrais_comptes if c.get("Statut_du_Compte__c") == "Disqualifié"], 25):
        tache(a["Id"], r.choice(["Relance offre", "Suivi Général"]), d(-r.randint(10, 400)), False)

    # tâches partagées avec un proche : WhoId de l'autre membre, ou TaskRelation
    for l in echantillon([l for l in partenaires if l["Main_Relation__c"] in ("Conjoint", "Concubin")], 150):
        a, b = l["Primary_Account__c"], l["Secondary_Account__c"]
        t = tache(a, "Suivi Général famille", d(r.randint(-60, 300)), False)
        if r.random() < 0.5:
            t["WhoId"] = contact_de.get(b)
        else:
            task_rel.append({"Id": new("0RT"), "TaskId": t["Id"], "RelationId": contact_de.get(b),
                             "IsWhat": False, "CreatedDate": t["CreatedDate"]})

    # clôtures en masse : vieilles relances fermées par rafales de 25 à la minute
    vrais = [c for c in comptes if "FAKE" in c["Id"]]
    for jours_avant in (46, 28):
        debut = t0 - timedelta(days=jours_avant) + timedelta(hours=14)
        for i in range(r.randint(300, 500)):
            t = tache(r.choice(vrais)["Id"], "Suivi Général", d(-r.randint(300, jours_dispo)), True)
            t["CompletedDateTime"] = t["LastModifiedDate"] = dt(
                debut + timedelta(minutes=i // 25, seconds=r.randint(0, 59)))
    for t in echantillon([t for t in taches if not t["IsClosed"]], 15):
        t["ActivityDate"] = None
    for t in echantillon([t for t in taches if not t["IsClosed"]], 40):
        t["Status"] = r.choice(["Non démarré", "In Progress"])     # valeurs désactivées (Q17)

    # newsletter : un envoi en masse, relié aux contacts par EmailMessageRelation
    envoi = t0 - timedelta(days=12) + timedelta(hours=9)
    for a in echantillon([c for c in vrais if c["PersonEmail"]], 400):
        m = {"Id": new("02s"), "RelatedToId": None, "MessageDate": dt(envoi), "Incoming": False,
             "Status": "3", "CreatedDate": dt(envoi)}
        emails.append(m)
        email_rel.append({"Id": new("0Rm"), "EmailMessageId": m["Id"], "RelationId": contact_de.get(a["Id"]),
                          "RelationType": "ToAddress", "CreatedDate": dt(envoi)})

    brut = {"Account": comptes, "Contact": contacts, "Opportunity": opps, "Contract__c": polices,
            "User": users, "RecordType": rt, "Quote": devis, "Event": events, "Task": taches,
            "Lead": leads, "AccountPartner__c": partenaires, "Commission_Price_Book__c": tarifs,
            "EmailMessage": emails, "EmailMessageRelation": email_rel, "TaskRelation": task_rel}
    donnees = {}
    for objet, champs in OBJETS.items():
        df = pd.DataFrame(brut[objet])
        donnees[objet] = df.reindex(columns=champs)               # mêmes colonnes que l'extraction
    return donnees


def extraire_tout(*_):
    """Même signature que extract_salesforce.extraire_tout()."""
    donnees = generer()
    for objet, df in donnees.items():
        print(f"{objet:<20} : {len(df):>6} lignes générées (fictif)")
    return donnees


if __name__ == "__main__":
    import sqlite3
    from config import DB
    from load import charger, creer_index
    racine = Path(__file__).resolve().parents[2]
    (racine / "data").mkdir(exist_ok=True)
    conn = sqlite3.connect(racine / DB)
    charger(extraire_tout(), conn)
    creer_index(conn)
    conn.close()
    print(f"\nBase fictive écrite dans {racine / DB}")