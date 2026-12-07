"""
preparer_fusions.py — Prépare la FUSION des doublons quasi certains et la
CRÉATION des liens manquants proposés par dedoublonner_splink.py.
NE MODIFIE RIEN, ni dans Salesforce ni dans la base.

    python scripts/ml/preparer_fusions.py
    python scripts/ml/preparer_fusions.py --fictif

À lancer juste après :
    python scripts/run_pipeline.py
    python scripts/ml/dedoublonner_splink.py --modele models/splink_comptes_valide_20261102.json

Une fusion Salesforce n'a PAS de vrai retour arrière : la fiche absorbée
part à la corbeille, et ses polices, contacts et tâches sont rattachés à
la fiche gardée. Restaurer la fiche ne leur rend pas leurs liens. D'où :
  · la sauvegarde complète AVANT toute fusion (fiches + Id des
    enregistrements rattachés, pour savoir à qui ils appartenaient) ;
  · la validation écrite de la direction (une fusion supprime une fiche) ;
  · des lots de 1, puis 10, puis le reste.

Pour chaque grappe (2 ou 3 fiches d'une même personne), la fiche à
GARDER est choisie dans cet ordre :
  1. le plus de polices ;
  2. le meilleur statut (Actif, puis À l'étranger, En négociation, autres) ;
  3. le plus d'enregistrements rattachés (tâches ouvertes, contacts,
     opportunités) ;
  4. la fiche la mieux remplie ;
  5. la plus ancienne.
La colonne raison_choix dit quel critère a décidé.

Mises « à confirmer » plutôt qu'« à fusionner » :
  · société traitante différente : peut-être un client des DEUX sociétés,
    avec une fiche par société voulue ;
  · grappe de plus de 3 fiches (Salesforce fusionne 3 fiches au plus).

Produit :
  reports/fusions/fusions_<h>.xlsx          NOMS DE CLIENTS : hors Git
      mode_operatoire, a_fusionner (avec lots), a_confirmer, liens_a_creer
      colonne a_reporter_sur_garde : champs vides sur la fiche gardée et
      remplis sur une fiche absorbée (à recopier, sinon perdus)
      --precedent fusions_<h>.xlsx : colonne depuis_precedent (NOUVELLE /
      déjà listée) et nombre de grappes disparues
  backups/fusions_<h>/                      sauvegarde avant fusion
      comptes.csv           toutes les colonnes des fiches concernées
      rattachements.csv     Id de chaque police, contact, tâche,
                            opportunité, rendez-vous, et sa fiche d'origine
"""

import argparse
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "scripts"))

RANG_STATUT = {"Actif": 0, "À l'étranger": 1, "En négociation": 2}
TAILLE_MAX_FUSION = 3

# Champs comparés entre les fiches d'une grappe : une valeur différente
# des deux côtés est un CONFLIT, à arbitrer dans l'écran de fusion.
CHAMPS_CONFLIT = {
    "orthographe du nom": ["Name"],
    "naissance": ["PersonBirthdate"],
    "e-mail": ["PersonEmail", "Business_Email__c"],
    "mobile": ["PersonMobilePhone"],
    "NPA": ["PersonMailingPostalCode", "BillingPostalCode"],
    "rue": ["PersonMailingStreet", "BillingStreet"],
    "société traitante": ["Societe_traitante__pc", "Societe_traitante__c"],
    "département": ["Departement__pc", "Departement_ac__c"],
    "conseiller": ["OwnerId"],
    "statut": ["Statut_du_Compte__c"],
}
CHAMPS_REMPLISSAGE = ["PersonBirthdate", "PersonEmail", "PersonMobilePhone",
                      "Phone", "PersonMailingStreet", "PersonMailingPostalCode",
                      "PersonMailingCity", "BillingStreet", "BillingPostalCode",
                      "Profession__pc", "PersonTitle", "Correspondance__c",
                      "Societe_traitante__pc", "Departement__pc"]

# Libellés des champs à REPORTER : vides sur la fiche gardée, remplis sur
# une fiche absorbée (info perdue si on ne la recopie pas — demande du 12.11)
LIBELLE_CHAMP = {"PersonBirthdate": "naissance", "PersonEmail": "e-mail",
                 "PersonMobilePhone": "mobile", "Phone": "téléphone",
                 "PersonMailingStreet": "rue", "PersonMailingPostalCode": "NPA",
                 "PersonMailingCity": "localité", "BillingStreet": "rue (entreprise)",
                 "BillingPostalCode": "NPA (entreprise)", "Profession__pc": "profession",
                 "PersonTitle": "titre", "Correspondance__c": "correspondance",
                 "Societe_traitante__pc": "société traitante",
                 "Departement__pc": "département",
                 "Adresse_e_mail_secondaire__c": "e-mail secondaire",
                 "Business_Email__c": "e-mail pro", "PersonHomePhone": "téléphone privé",
                 "Telephone_Mobile_2__c": "mobile 2", "Etat_civil__pc": "état civil",
                 "Nationality__pc": "nationalité", "Permis_de_sejour__pc": "permis",
                 "Employeur__pc": "employeur", "Notes_complementaires__c": "notes"}

# (table, colonne qui pointe vers le compte, libellé)
RATTACHEMENTS = [("staging_contract", "Account__c", "police"),
                 ("staging_contact", "AccountId", "contact"),
                 ("staging_task", "AccountId", "tâche"),
                 ("staging_event", "AccountId", "rendez-vous"),
                 ("staging_opportunity", "AccountId", "opportunité")]


def tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}


def colonnes(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def grappes(paires):
    """Composantes connexes des paires : Id → numéro de grappe."""
    parent = {}

    def racine(i):
        parent.setdefault(i, i)
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b in zip(paires["id_l"], paires["id_r"]):
        parent[racine(a)] = racine(b)
    racines = sorted({racine(i) for i in parent})
    numero = {r: k + 1 for k, r in enumerate(racines)}
    return {i: numero[racine(i)] for i in parent}


def valeur(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def norme(champ, v):
    v = valeur(v)
    if v is None:
        return None
    if champ == "mobile":
        c = re.sub(r"\D", "", v)
        c = c[2:] if c.startswith("00") else ("41" + c[1:] if c.startswith("0") else c)
        return c
    if champ == "naissance":
        return v[:10]
    if champ == "orthographe du nom":       # l'ordre des mots ne compte pas
        import unicodedata
        t = "".join(c for c in unicodedata.normalize("NFKD", v)
                    if not unicodedata.combining(c)).lower()
        return " ".join(sorted(re.split(r"[^a-z0-9]+", t)))
    return v.lower()


def cle_nom(v):
    t = "".join(c for c in unicodedata.normalize("NFKD", str(v))
                if not unicodedata.combining(c)).lower()
    mots = [w for w in re.split(r"[^a-z0-9]+", t) if w
            and not w.startswith("inacti")
            and w not in ("doublon", "ne", "pas", "utiliser", "ancien",
                          "sa", "sarl", "ag", "gmbh", "sas", "ltd", "cie")]
    return " ".join(sorted(mots))


def trouver_neutralises(comptes, reels):
    """Paires (fiche réelle, fiche « inactif ») d'un même client."""
    a = comptes.assign(
        k=comptes["Name"].map(cle_nom),
        n=comptes.get("PersonBirthdate", pd.Series(index=comptes.index,
                                                    dtype=object)).map(valeur),
        mel=comptes.get("PersonEmail", pd.Series(index=comptes.index,
                                                 dtype=object))
            .map(lambda v: valeur(v).lower() if valeur(v) else None))
    inactifs = a[a["Name"].str.contains("inacti", case=False, na=False)
                 & ~a["Id"].isin(reels)]
    vrais = a[a["Id"].isin(reels) & (a["k"] != "")]
    lignes = []
    for cle_vrai, col in (("n", "n"), ("mel", "mel")):
        j = inactifs.dropna(subset=[col]).merge(
            vrais.dropna(subset=[col])[["Id", "k", col]],
            on=["k", col], suffixes=("_inactif", "_vrai"))
        lignes += list(zip(j["Id_vrai"], j["Id_inactif"]))
    return pd.DataFrame(sorted(set(lignes)), columns=["id_l", "id_r"])


def trouver_revelees(liens, comptes, conn, t):
    """(personne proposée, son doublon déjà lié à l'entreprise, entreprise)."""
    cols = ["id_l", "id_r", "entreprise"]
    if not len(liens) or "staging_accountpartner" not in t:
        return pd.DataFrame(columns=cols)
    ap = pd.read_sql("""SELECT Primary_Account__c AS a, Secondary_Account__c AS b
                        FROM staging_accountpartner
                        WHERE Primary_Account__c IS NOT NULL
                          AND Secondary_Account__c IS NOT NULL""", conn)
    lies = {}
    for a_, b_ in zip(ap["a"], ap["b"]):
        lies.setdefault(a_, set()).add(b_)
        lies.setdefault(b_, set()).add(a_)
    c = comptes.set_index("Id")
    personne = c["IsPersonAccount"].astype(str).str.lower().isin(["1", "true", "1.0"])
    nais = c["PersonBirthdate"].map(valeur) if "PersonBirthdate" in c else \
        pd.Series(None, index=c.index)
    lignes = []
    for a_, b_ in zip(liens["id_l"], liens["id_r"]):
        p, e = (a_, b_) if personne.get(a_, False) else (b_, a_)
        if p not in c.index:
            continue
        for q in lies.get(e, set()):
            if q == p or q not in c.index or not personne.get(q, False):
                continue
            meme_nom = cle_nom(c.loc[q, "Name"]) == cle_nom(c.loc[p, "Name"])
            n_p, n_q = nais.get(p), nais.get(q)
            naiss_ok = (pd.isna(n_p) or pd.isna(n_q)
                        or str(n_p)[:10] == str(n_q)[:10])
            if meme_nom and naiss_ok:
                lignes.append((p, q, e))
    return pd.DataFrame(sorted(set(lignes)), columns=cols)


def premier(ligne, champs):
    for c in champs:
        if c in ligne and valeur(ligne[c]) is not None:
            return ligne[c]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fictif", action="store_true")
    ap.add_argument("--precedent", metavar="fusions_<h>.xlsx",
                    help="liste précédente : marque les grappes nouvelles et "
                         "compte celles qui ont disparu")
    args = ap.parse_args()
    if args.fictif:
        chemin = RACINE / "data" / "fictif" / "courtage_fictif.db"
    else:
        import config
        chemin = RACINE / config.DB
    conn = sqlite3.connect(chemin)
    t = tables(conn)
    if "staging_doublons_probables" not in t:
        print("✖ staging_doublons_probables absente : lancez d'abord "
              "dedoublonner_splink.py.")
        return 1

    paires = pd.read_sql("SELECT * FROM staging_doublons_probables", conn)
    comptes = pd.read_sql("SELECT * FROM staging_account", conn)
    reels = set(pd.read_sql("SELECT Id FROM v_compte_reel", conn)["Id"])

    # Garde-fou : une fiche disparue depuis le calcul (déjà fusionnée,
    # supprimée) invalide sa paire — mieux vaut relancer que deviner.
    toutes = set(paires["id_l"]) | set(paires["id_r"])
    disparues = toutes - reels
    if disparues:
        print(f"⚠ {len(disparues)} fiche(s) des paires ne sont plus des "
              f"comptes réels : paires ignorées. Relancez le pipeline puis "
              f"dedoublonner_splink.py si ce nombre est élevé.")
        paires = paires[~paires["id_l"].isin(disparues)
                        & ~paires["id_r"].isin(disparues)]

    certaines = paires[paires["zone"].str.startswith("1")][
        ["id_l", "id_r", "match_probability"]].assign(source="modèle")

    # Doublons signalés à la main dans AccountPartner__c (relation
    # « doublon de compte créé ») : liés, donc invisibles pour le modèle
    # et pour Q07 — constaté le 09.11. Après leur fusion, le lien de la
    # fiche vers elle-même qui reste est à supprimer (voir mode opératoire).
    signales = pd.DataFrame(columns=["id_l", "id_r"])
    if "staging_accountpartner" in t:
        signales = pd.read_sql("""
            SELECT Primary_Account__c AS id_l, Secondary_Account__c AS id_r
            FROM staging_accountpartner
            WHERE LOWER(Main_Relation__c) LIKE 'doub%'
        """, conn)
        signales = signales[signales["id_l"].isin(reels)
                            & signales["id_r"].isin(reels)]
        cle_ = lambda a, b: tuple(sorted((a, b)))
        deja = {cle_(a, b) for a, b in zip(certaines["id_l"], certaines["id_r"])}
        # Masque booléen en Series : sur une table vide, une liste vide
        # sélectionnerait des COLONNES (aucune) au lieu de lignes.
        signales = signales[pd.Series(
            [cle_(a, b) not in deja
             for a, b in zip(signales["id_l"], signales["id_r"])],
            index=signales.index, dtype=bool)]
        signales = signales.assign(_c=[cle_(a, b) for a, b in
                                       zip(signales["id_l"], signales["id_r"])]) \
            .drop_duplicates("_c").drop(columns="_c")
        certaines = pd.concat([certaines, signales.assign(
            match_probability=float("nan"), source="signalé dans AccountPartner")])

    # Doublons neutralisés à la main : fiche rebaptisée « inactif… »
    # (exclue de v_compte_reel, donc invisible pour le modèle) alors qu'une
    # fiche réelle du même client existe — même nom (sans « inactif ») ET
    # même naissance ou même e-mail. Constaté le 09.11 : 3 cas sur 327
    # fiches « inactif », les autres sont des clients partis.
    neutralises = trouver_neutralises(comptes, reels)
    if len(neutralises):
        certaines = pd.concat([certaines, neutralises.assign(
            match_probability=float("nan"), source="neutralisé à la main")])
    liens = paires[paires["zone"].str.startswith("4")]

    # Doublons RÉVÉLÉS par un lien proposé (constaté le 09.11) : on propose
    # de lier la personne P à l'entreprise E, alors que E est déjà liée à
    # une autre fiche Q de la même personne (même nom, naissance
    # compatible). Le bon geste n'est pas de lier P, mais de fusionner P et
    # Q : après la fusion, le lien de Q vers E suit la fiche gardée.
    revelees = trouver_revelees(liens, comptes, conn, t)
    if len(revelees):
        cle_ = lambda a, b: tuple(sorted((a, b)))
        deja = {cle_(a, b) for a, b in zip(certaines["id_l"], certaines["id_r"])}
        nouvelles = revelees[[cle_(a, b) not in deja for a, b in
                              zip(revelees["id_l"], revelees["id_r"])]] \
            if len(revelees) else revelees
        certaines = pd.concat([certaines, nouvelles[["id_l", "id_r"]].assign(
            match_probability=float("nan"),
            source="révélé par un lien d'entreprise")])
        retirer = set(zip(revelees["id_l"], revelees["entreprise"]))
        liens = liens[pd.Series(
            [(a, b) not in retirer and (b, a) not in retirer
             for a, b in zip(liens["id_l"], liens["id_r"])],
            index=liens.index, dtype=bool)]

    # Relations AccountPartner__c entre deux fiches, quel que soit le sens.
    # Le modèle exclut déjà les liens directs (v_comptes_lies, complète) ;
    # ce contrôle couvre les paires ajoutées par d'autres sources
    # (neutralisées, révélées par un lien), que le modèle n'a pas vues.
    relation_entre = {}
    if "staging_accountpartner" in t:
        ap_tout = pd.read_sql("""SELECT Primary_Account__c AS a,
                                        Secondary_Account__c AS b,
                                        Main_Relation__c AS rel
                                 FROM staging_accountpartner
                            WHERE Primary_Account__c IS NOT NULL
                              AND Secondary_Account__c IS NOT NULL""", conn)
        for a_, b_, rel in zip(ap_tout["a"], ap_tout["b"], ap_tout["rel"]):
            relation_entre.setdefault(tuple(sorted((a_, b_))), set()).add(
                str(rel) if rel is not None else "(vide)")

    # ── Mesures par fiche
    fiche = comptes.set_index("Id")
    ids = sorted(set(certaines["id_l"]) | set(certaines["id_r"]))
    m = pd.DataFrame(index=ids)
    for table, col, lib in RATTACHEMENTS:
        if table in t and col in colonnes(conn, table):
            n = pd.read_sql(f"SELECT {col} AS Id, COUNT(*) AS n FROM {table} "
                            f"GROUP BY {col}", conn).set_index("Id")["n"]
            m[lib] = m.index.map(n).fillna(0).astype(int)
        else:
            m[lib] = 0
    if "v_tache_ouverte" in t:
        n = pd.read_sql("SELECT AccountId AS Id, COUNT(*) AS n FROM v_tache_ouverte "
                        "GROUP BY AccountId", conn).set_index("Id")["n"]
        m["taches_ouvertes"] = m.index.map(n).fillna(0).astype(int)
    else:
        m["taches_ouvertes"] = 0
    rempl = [c for c in CHAMPS_REMPLISSAGE if c in fiche.columns]
    m["remplissage"] = [int(fiche.loc[i, rempl].map(valeur).notna().sum()) for i in ids]
    m["statut"] = [valeur(fiche.loc[i].get("Statut_du_Compte__c")) or "(vide)"
                   for i in ids]
    m["rang_statut"] = m["statut"].map(lambda s: RANG_STATUT.get(s, 3))
    m["creation"] = [str(fiche.loc[i].get("CreatedDate") or "9999")[:10] for i in ids]
    m["nom"] = [fiche.loc[i, "Name"] for i in ids]
    m["autres"] = m["taches_ouvertes"] + m["contact"] + m["opportunité"]

    conseillers = {}
    if "staging_user" in t:
        conseillers = pd.read_sql("SELECT Id, Name FROM staging_user", conn) \
            .set_index("Id")["Name"].to_dict()

    # ── Grappes et choix de la fiche à garder
    num = grappes(certaines)
    proba, source_de = {}, {}
    for _, r in certaines.iterrows():
        g = num[r["id_l"]]
        if pd.notna(r["match_probability"]):
            proba[g] = min(proba.get(g, 1), r["match_probability"])
        source_de.setdefault(g, set()).add(r["source"])
    criteres = [("polices", "police", False), ("statut", "rang_statut", True),
                ("rattachements", "autres", False),
                ("remplissage", "remplissage", False), ("ancienneté", "creation", True)]

    lignes = []
    for g in sorted(set(num.values())):
        membres = [i for i in ids if num.get(i) == g]
        sous = m.loc[membres].sort_values(
            [c for _, c, _ in criteres],
            ascending=[asc for _, _, asc in criteres])
        # Neutralisé à la main : on garde TOUJOURS la fiche réelle, et son
        # statut — le Ne_pas_contacter de la copie « inactif » n'était
        # qu'une façon de la neutraliser, pas une volonté du client.
        neutralise = [i for i in membres if i not in reels]
        if neutralise:
            sous = pd.concat([sous.drop(index=neutralise), sous.loc[neutralise]])
        garder, autres = sous.index[0], list(sous.index[1:])
        raison = "fiche réelle (l'autre est « inactif »)" if neutralise \
            else "égalité complète"
        for lib, c, _ in ([] if neutralise else criteres):
            if sous[c].nunique() > 1 and sous[c].iloc[0] != sous[c].iloc[1]:
                raison = lib
                break
        conflits = []
        for lib, champs in CHAMPS_CONFLIT.items():
            vals = {norme(lib, premier(fiche.loc[i], champs)) for i in membres}
            vals.discard(None)
            if len(vals) > 1:
                conflits.append(lib)
        statuts = set(m.loc[membres, "statut"])
        socs = {norme("x", premier(fiche.loc[i], CHAMPS_CONFLIT["société traitante"]))
                for i in membres} - {None}
        a_confirmer = []
        if len(socs) > 1:
            a_confirmer.append("sociétés traitantes différentes : client des deux sociétés ?")
        if len(membres) > TAILLE_MAX_FUSION:
            a_confirmer.append(f"{len(membres)} fiches : plus que Salesforce ne fusionne en une fois")
        rels = set()
        for x_ in membres:
            for y_ in membres:
                if x_ < y_:
                    rels |= relation_entre.get((x_, y_), set())
        rels = {r_ for r_ in rels if not r_.lower().startswith("doub")}
        if rels:
            a_confirmer.append("déjà liées dans AccountPartner (" + ", ".join(
                sorted(rels)) + ") : deux personnes, pas un doublon ?")
        lignes.append({
            "grappe": g,
            "nb_fiches": len(membres),
            "garder_Id": garder,
            "garder_nom": m.loc[garder, "nom"],
            "garder_statut": m.loc[garder, "statut"],
            "garder_polices": int(m.loc[garder, "police"]),
            "absorber_Ids": " ; ".join(autres),
            "absorber_noms": " ; ".join(str(m.loc[i, "nom"]) for i in autres),
            "absorber_polices": " ; ".join(str(int(m.loc[i, "police"])) for i in autres),
            "rattachements_a_deplacer": int(sum(m.loc[i, ["police", "contact", "tâche",
                                                         "rendez-vous", "opportunité"]].sum()
                                                for i in autres)),
            "raison_choix": raison,
            "conflits_a_arbitrer": " ; ".join(conflits),
            "a_reporter_sur_garde": " ; ".join(
                lib for c, lib in LIBELLE_CHAMP.items() if c in fiche.columns
                and valeur(fiche.loc[garder, c]) is None
                and any(valeur(fiche.loc[i, c]) is not None for i in autres)),
            "statut_final": m.loc[garder, "statut"] if neutralise
                            else "Ne_pas_contacter" if "Ne_pas_contacter" in statuts
                            else m.loc[garder, "statut"],
            "conseillers": " ; ".join(sorted({conseillers.get(
                fiche.loc[i].get("OwnerId"), str(fiche.loc[i].get("OwnerId")))
                for i in membres})),
            "probabilite_min": round(proba[g], 4) if g in proba else "",
            "source": " + ".join(sorted(source_de[g])),
            "a_confirmer": " ; ".join(a_confirmer),
        })
    tout = pd.DataFrame(lignes)
    a_fusionner = tout[tout["a_confirmer"] == ""].copy() if len(tout) else tout
    a_confirmer = tout[tout["a_confirmer"] != ""].copy() if len(tout) else tout

    # Lots : d'abord les cas les plus simples (2 fiches, sans conflit,
    # peu de rattachements à déplacer)
    if len(a_fusionner):
        a_fusionner = a_fusionner.assign(
            _c=a_fusionner["conflits_a_arbitrer"].str.count(";")
               + (a_fusionner["conflits_a_arbitrer"] != "")) \
            .sort_values(["nb_fiches", "_c", "rattachements_a_deplacer", "grappe"]) \
            .drop(columns="_c").reset_index(drop=True)
        a_fusionner.insert(0, "lot", ["1 (une fusion)" if k == 0 else
                                      "2 (dix fusions)" if k <= 10 else
                                      "3 (le reste)" for k in range(len(a_fusionner))])

    # ── Liens manquants (personne ↔ entreprise)
    # Liens déjà présents dans AccountPartner__c (dans un sens ou l'autre) :
    # retirés. Garde-fou : le modèle les exclut déjà (v_comptes_lies), ce
    # contrôle protège d'une extraction de liens plus récente que le calcul.
    deja_lies = 0
    if len(liens) and "staging_accountpartner" in t:
        ex = pd.read_sql("""SELECT Primary_Account__c AS a,
                                   Secondary_Account__c AS b
                            FROM staging_accountpartner
                            WHERE Primary_Account__c IS NOT NULL
                              AND Secondary_Account__c IS NOT NULL""", conn)
        existants = {tuple(sorted(x)) for x in zip(ex["a"], ex["b"])}
        garde = pd.Series([tuple(sorted(x)) not in existants
                           for x in zip(liens["id_l"], liens["id_r"])],
                          index=liens.index, dtype=bool)
        deja_lies = int((~garde).sum())
        liens = liens[garde]
    if len(liens):
        type_de = comptes.set_index("Id")["IsPersonAccount"].astype(str) \
            .str.lower().isin(["1", "true", "1.0"])
        # Liens existants de chaque fiche (constaté le 09.11 : des
        # propositions concernent des comptes DÉJÀ liés — à une autre
        # entreprise, à une autre personne, ou indirectement via le foyer).
        lies_a = {}
        if "staging_accountpartner" in t:
            ap_ = pd.read_sql("""SELECT Primary_Account__c AS a,
                                        Secondary_Account__c AS b,
                                        Main_Relation__c AS rel
                                 FROM staging_accountpartner
                            WHERE Primary_Account__c IS NOT NULL
                              AND Secondary_Account__c IS NOT NULL""", conn)
            for a_, b_ in zip(ap_["a"], ap_["b"]):
                lies_a.setdefault(a_, set()).add(b_)
                lies_a.setdefault(b_, set()).add(a_)

        def autres(i, personne):
            return [x for x in lies_a.get(i, set())
                    if type_de.get(x, False) == personne]

        def lecture(p, e, ents, pers):
            # deux sauts : personne → X → entreprise (conjoint, associé…)
            via = {x for x in lies_a.get(p, set())} & {x for x in lies_a.get(e, set())}
            if via:
                return "déjà reliés via un tiers (conjoint, associé…) : lien direct utile ?"
            nom_e = cle_nom(fiche.loc[e, "Name"])
            for x in ents:
                if cle_nom(fiche.loc[x, "Name"]) == nom_e if x in fiche.index else False:
                    return ("personne déjà liée à une entreprise de MÊME NOM : "
                            "doublon d'entreprise à fusionner, pas un lien")
            if ents:
                return "personne déjà liée à une autre entreprise : en a-t-elle deux ?"
            if pers:
                return "entreprise déjà liée à une autre personne : associé, conjoint ?"
            return ""

        lp = []
        for _, r in liens.sort_values("match_probability", ascending=False).iterrows():
            p, e = (r["id_l"], r["id_r"]) if type_de.get(r["id_l"], False) \
                else (r["id_r"], r["id_l"])
            ents, pers = autres(p, False), autres(e, True)
            lp.append({"personne_Id": p, "personne_nom": fiche.loc[p, "Name"],
                       "entreprise_Id": e, "entreprise_nom": fiche.loc[e, "Name"],
                       "probabilite": round(r["match_probability"], 4),
                       "personne_deja_liee_a_entreprises": len(ents),
                       "entreprise_deja_liee_a_personnes": len(pers),
                       "a_savoir": lecture(p, e, ents, pers),
                       "verdict (lien / non / fusion)": ""})
        liens_df = pd.DataFrame(lp)
    else:
        liens_df = pd.DataFrame()

    # ── Sauvegarde AVANT fusion
    h = f"{datetime.now():%Y%m%d_%H%M}"
    sauvegarde = RACINE / "backups" / f"fusions_{h}"
    sauvegarde.mkdir(parents=True, exist_ok=True)
    concernes = set(ids)
    comptes[comptes["Id"].isin(concernes)].to_csv(
        sauvegarde / "comptes.csv", index=False, encoding="utf-8")
    rat = []
    for table, col, lib in RATTACHEMENTS:
        if table in t and {"Id", col} <= colonnes(conn, table):
            r = pd.read_sql(f"SELECT Id, {col} AS compte_origine FROM {table}", conn)
            rat.append(r[r["compte_origine"].isin(concernes)].assign(objet=lib))
    rat = pd.concat(rat) if rat else pd.DataFrame(columns=["Id", "compte_origine", "objet"])
    rat.to_csv(sauvegarde / "rattachements.csv", index=False, encoding="utf-8")

    # ── Fichier de travail
    mode = pd.DataFrame({"Étape": [
        "0. Validation écrite de la direction sur la liste a_fusionner "
        "(une fusion supprime une fiche).",
        "1. Pipeline du jour, puis dedoublonner_splink.py --modele …, puis ce "
        "script : la liste doit dater du jour même.",
        f"2. Sauvegarde : {sauvegarde.relative_to(RACINE)} (fiches complètes et "
        "rattachements). Vérifier qu'elle existe avant de commencer.",
        "3. Lot 1 (une fusion) : ouvrir les fiches dans Salesforce, vérifier que "
        "c'est la même personne, fusionner en gardant garder_Id comme fiche "
        "principale. Dans l'écran de fusion, choisir pour chaque champ de "
        "conflits_a_arbitrer la valeur juste (la plus récente, en cas de doute "
        "demander au conseiller).",
        "3b. a_reporter_sur_garde : ces informations n'existent QUE sur une "
        "fiche absorbée. Dans l'écran de fusion, choisir la valeur de la fiche "
        "absorbée pour ces champs (ou la recopier avant), sinon elle est perdue.",
        "4. Si statut_final = Ne_pas_contacter : le statut de la fiche gardée "
        "DOIT être Ne_pas_contacter après fusion.",
        "5. Contrôler la fiche gardée : polices, contacts, tâches bien présents ; "
        "noter la fusion dans la colonne fait (date, initiales).",
        "6. Pipeline le lendemain : la fiche absorbée ne doit plus apparaître, "
        "Q07 doit baisser d'autant. Puis lot 2 (dix), puis le reste.",
        "7. a_confirmer : à trancher avec la direction avant toute fusion.",
        "7b. Paires de source « signalé dans AccountPartner » : après la "
        "fusion, la fiche gardée garde un lien vers elle-même (relation "
        "« doublon… ») — le supprimer (il ne sert plus à rien).",
        "8. liens_a_creer : juger chaque ligne (lien / non). Les liens validés "
        "seront créés par un import AccountPartner__c (ajout, sans "
        "suppression), préparé séparément.",
    ]})
    # Comparaison avec une liste précédente
    disparues = None
    if args.precedent:
        ids_de = lambda df: [set([r["garder_Id"]] + str(r["absorber_Ids"]).split(" ; "))  # noqa: E731
                             for _, r in df.iterrows()]
        avant = pd.concat([pd.read_excel(args.precedent, sheet_name=f, dtype=str)
                           for f in ("a_fusionner", "a_confirmer")])
        avant_ids = ids_de(avant)
        connus = set().union(*avant_ids) if avant_ids else set()
        maintenant = set().union(*ids_de(tout)) if len(tout) else set()
        for df in (a_fusionner, a_confirmer):
            if len(df):
                df["depuis_precedent"] = ["déjà listée" if g & connus else "NOUVELLE"
                                          for g in ids_de(df)]
        disparues = sum(1 for g in avant_ids if not g & maintenant)

    sortie = RACINE / "reports" / "fusions" / f"fusions_{h}.xlsx"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    if len(a_fusionner):
        a_fusionner["fait (date, initiales)"] = ""
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        mode.to_excel(w, sheet_name="mode_operatoire", index=False)
        a_fusionner.to_excel(w, sheet_name="a_fusionner", index=False)
        a_confirmer.to_excel(w, sheet_name="a_confirmer", index=False)
        liens_df.to_excel(w, sheet_name="liens_a_creer", index=False)
        w.sheets["mode_operatoire"].column_dimensions["A"].width = 130
        for nom in ("a_fusionner", "a_confirmer", "liens_a_creer"):
            w.sheets[nom].freeze_panes = "A2"

    # ── Console : comptages seulement
    print(f"Paires quasi certaines : {len(certaines)} → {len(tout)} grappes "
          f"({int((tout['nb_fiches'] == 2).sum()) if len(tout) else 0} paires, "
          f"{int((tout['nb_fiches'] == 3).sum()) if len(tout) else 0} triplons, "
          f"{int((tout['nb_fiches'] > 3).sum()) if len(tout) else 0} plus grandes)")
    print(f"    dont signalées dans AccountPartner {len(signales):>4}")
    print(f"    dont neutralisées à la main       {len(neutralises):>4}")
    print(f"    dont révélées par un lien d'entreprise {len(revelees):>4} "
          f"(proposition de lien remplacée par une fusion)")
    print(f"    à fusionner                  {len(a_fusionner):>4}  "
          f"({len(tout) and int(len(ids) - len(tout))} fiches en trop au total)")
    if len(a_fusionner):
        print("        par lot :", a_fusionner["lot"].value_counts().sort_index().to_dict())
        print(f"        sans aucun conflit       {int((a_fusionner['conflits_a_arbitrer'] == '').sum()):>4}")
        print("        fiche gardée choisie par :",
              a_fusionner["raison_choix"].value_counts().to_dict())
        print(f"        statut final Ne_pas_contacter {int((a_fusionner['statut_final'] == 'Ne_pas_contacter').sum())}")
        print(f"        polices à rattacher autrement {int(sum(int(x) for s in a_fusionner['absorber_polices'] for x in s.split(' ; ')))}")
        print(f"        avec des infos à reporter sur la fiche gardée "
              f"{int((a_fusionner['a_reporter_sur_garde'] != '').sum()):>4}")
    print(f"    à confirmer                  {len(a_confirmer):>4}")
    if disparues is not None:
        for nom, df in (("à fusionner", a_fusionner), ("à confirmer", a_confirmer)):
            if len(df):
                print(f"    {nom} : nouvelles depuis la liste précédente "
                      f"{int((df['depuis_precedent'] == 'NOUVELLE').sum())}")
        print(f"    grappes de la liste précédente disparues (fusionnées, "
              f"neutralisées, ou plus détectées) : {disparues}")
    print(f"    liens personne ↔ entreprise  {len(liens_df):>4}  "
          f"(+ {deja_lies} déjà présents dans AccountPartner, retirés)")
    if len(liens_df):
        print("        situation :", liens_df["a_savoir"].replace(
            "", "aucun lien existant").str.split(" :").str[0]
            .value_counts().to_dict())
    if "staging_accountpartner" in t:
        print(f"    (colonnes de staging_accountpartner, pour l'import des liens : "
              f"{sorted(colonnes(conn, 'staging_accountpartner'))})")
    print(f"\n→ travail    : {sortie}  (noms de clients : hors Git)")
    print(f"→ sauvegarde : {sauvegarde}  ({len(concernes)} fiches, "
          f"{len(rat)} rattachements)")
    print("Rien n'a été modifié.")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())