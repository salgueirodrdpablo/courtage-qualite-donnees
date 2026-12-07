"""
build_etoile.py — Construit le modèle en étoile à partir du staging et des
vues de règles. Lecture seule côté Salesforce ; dans la base, n'écrit QUE
des tables dim_*, fait_police et fait_tache, entièrement reconstruites à
chaque run.
fait_qualite (historique, en ajout) n'est jamais touchée.

    python scripts/build_etoile.py

                    dim_client
                        |
    dim_courtier --- fait_police --- dim_compagnie
                        |
                    dim_temps           dim_regle --- fait_qualite

Grain de fait_police : UNE POLICE (Contract__c), toutes les polices, sans
filtre. Les populations et les anomalies sont des DRAPEAUX, jamais des
filtres : un indicateur de qualité a besoin du dénominateur complet.

Règle du projet, tenue ici aussi : aucun drapeau d'anomalie n'est
recalculé. Chaque drapeau q01…q14 vient de la VUE de sa règle, lue dans
REGLES (quality_checks.py). Le modèle et le rapport qualité ne peuvent
donc pas diverger — et le contrôle 4 le vérifie quand même.

COMPAGNIE (décision du 27.10, campagne Q09 abandonnée). Deux niveaux :
  · fournisseur : la valeur EXACTE de Supplier__c (« Axa-Winterthur Vie »,
    « Helsana Argos »…), gardée dans fait_police ;
  · compagnie : le groupe, seul niveau que le nom de police permet
    d'atteindre (« Voiture - AXA »). C'est le grain de dim_compagnie.
data/correspondance_compagnies.csv (valeur;compagnie, versionné : aucune
donnée client) rattache chaque valeur de Supplier__c, chaque abréviation
(« GM », « SwissLife ») et chaque variante à son groupe. Une valeur
absente du fichier reste son propre groupe, et le script la signale.
Compagnie = groupe de Supplier__c s'il est rempli ; sinon le groupe lu
dans le NOM de la police, par rapprochement mot à mot avec toutes les
valeurs connues. Un nom sans groupe reconnu, ou qui en contient deux,
donne « À qualifier » — jamais une police écartée en silence.

ÉCHÉANCE : le renouvellement n'est pas tracé, Echeance_principale__c garde
l'année de signature. echeance_recalculee projette jour + mois sur
l'année de construction, ou la suivante si la date est passée. Les deux
dates sont gardées, avec echeance_estimee = 1 : une donnée reconstruite
doit rester identifiable comme telle.

DATES : fait_police porte chaque date deux fois — la clé AAAAMMJJ vers
dim_temps, et la date elle-même (texte ISO). La seconde sert Tableau :
TODAY() + 90 se calcule sur une date, pas sur une clé, et une même
dim_temps à relier cinq fois (une par rôle) est plus fragile qu'utile.

EXPORT TABLEAU (plan B si le pilote ODBC SQLite n'est pas installé) :
reports/modele/modele_etoile.xlsx, une feuille par table, réécrit à
chaque construction. reports/ est hors Git : noms de clients réels.
fait_qualite (l'historique des mesures) y est AJOUTÉE en lecture seule,
avec trois colonnes de commodité pour Tableau : date (jour de la mesure),
derniere_du_jour (le pipeline tourne parfois plusieurs fois par jour :
la courbe ne garde que la dernière mesure de chaque jour) et
derniere_mesure (le run le plus récent, pour le bandeau).

FAIT_TACHE (ajouté le 27.10) : une ligne par tâche OUVERTE
(v_tache_ouverte). Catégorie et priorité viennent de l'objet, par
data/correspondance_objets.csv (motif → catégorie → priorité, première
règle qui correspond, mots-clés sans tenir compte de la casse, des
accents ni de l'ordre). Drapeaux de simplification, chacun lisible seul :
  · doublon            même objet déjà ouvert sur le même compte (on garde
                       celle dont l'échéance est la plus proche) ; pour les
                       contrôles back-office (qualité, réception, retour de
                       signatures), seulement sur la MÊME police, le même
                       devis ou la même opportunité (une tâche par offre) ;
                       jamais pour un Congrès (une échéance par inscrit)
  · relance_redondante relance automatique alors qu'un autre suivi est
                       ouvert sur le compte
  · compte_disqualifie tâche sur un compte Disqualifié (décision du 28.10)
  · appel_manque_ancien appel manqué de plus de 30 jours (décision du 28.10)
  · a_clore            l'un des quatre drapeaux ci-dessus ; motif_cloture dit
                       lequel, dans cet ordre de priorité
  · NOTES (« ne pas contacter jusqu'au… », données fausses…) : échéances
                       volontaires, souvent lointaines (2050…) — normales
                       (décision du 11.11). Jamais à clore, ni à revoir, ni
                       à traiter. note_a_clore / note_a_revoir restent comme
                       simples informations (note sur un compte clos / actif)
  · a_revoir           tâche sur un compte Résilié ou Ne_pas_contacter,
                       OU tâche sans compte ; motif_revue
                       dit lequel. Le courtier tranche : à clore ou à garder
  · marqueur           échéance en 2090 ou après : marqueur volontaire
                       (décision du 09.11), ni à clore, ni à revoir, ni à
                       traiter
  · a_traiter          ni à clore ni à revoir ni marqueur : la liste de
                       travail
Rien n'est clos par ce script : ce sont des candidats, à valider.

ÉQUIPEMENT CLIENT (ajouté le 29.10) : chaque police reçoit une famille
(fait_police.famille), d'après Produit__c et data/correspondance_produits.csv
(même principe que les objets de tâches). Sur les polices ACTIVES hors
test, dim_client reçoit nb_polices_actives, nb_familles (sans « À
qualifier » ni « Non renseigné »), mono_police, tranche_equipement, un
drapeau a_<code> par famille, et segment_equipement : Équipé (au moins
une famille active), Équipé via un compte lié, Ancien client (polices
inactives), Produit non renseigné, Sans police (Q12). equipe = 1 pour le
premier : c'est la base des indicateurs d'équipement. fait_croisement : pour chaque client du
périmètre et chaque famille qu'il DÉTIENT, une ligne par AUTRE famille,
avec opportunite = 1 s'il ne la détient pas. Dans Tableau :
famille_detenue en lignes, famille_cible en colonnes, AVG(opportunite).

Le modèle n'est écrit que si les 4 contrôles passent :
  1. conservation des volumes (aucune police, aucun compte perdu)
  2. aucune clé orpheline dans fait_police ni dans fait_tache
  3. unicité des clés de dimension
  4. réconciliation : chaque drapeau compte exactement sa vue
"""

import re
import sqlite3
import sys
import unicodedata
from datetime import date
from pathlib import Path

import pandas as pd

import config
from quality_checks import REGLES

RACINE = Path(__file__).resolve().parent.parent
CORRESPONDANCE = RACINE / "data" / "correspondance_compagnies.csv"
CORRESPONDANCE_OBJETS = RACINE / "data" / "correspondance_objets.csv"
CORRESPONDANCE_PRODUITS = RACINE / "data" / "correspondance_produits.csv"
FAMILLE_A_QUALIFIER = "À qualifier"
FAMILLE_VIDE = "Non renseigné"
TRANCHES_EQUIPEMENT = {0: "0 famille", 1: "1 famille", 2: "2 familles",
                       3: "3 familles"}      # au-delà : « 4 familles et + »
NON_CLASSE = ("Non classé", "P?")
STATUTS_NOTE_A_CLORE = {"Ne_pas_contacter", "Résilié", "Disqualifiie"}
CATEGORIE_NOTE = "Note (pas une tâche)"
CATEGORIE_RELANCE = "Relance automatique"
CATEGORIE_APPEL_MANQUE = "Appel manqué"
# Contrôles back-office (contrôle qualité, contrôle réception police…) :
# une tâche PAR offre ou police validée — deux contrôles sur le même client
# sont normaux (décision du 09.11). Doublon seulement s'ils portent sur le
# MÊME enregistrement (WhatId).
CATEGORIE_CONTROLE = "Contrôle back-office"
STATUTS_A_REVOIR = {"Résilié", "Ne_pas_contacter"}
JOURS_APPEL_MANQUE = 30
# Échéance en 2090 ou après : MARQUEUR volontaire de l'entreprise (par
# exemple « ne pas contacter » gardé visible sur la fiche), pas une tâche à
# faire. Décision du 09.11 : jamais candidate à la clôture, hors de la
# liste de travail. 2090 et non 2099 : des marqueurs sont saisis en 2090.
ANNEE_MARQUEUR = 2090
PREFIXES_LIEN = {"001": "Compte", "a07": "Police", "006": "Opportunité",
                 "500": "Requête", "0Q0": "Devis", "003": "Contact"}

INCONNU = "-1"            # clé des membres « inconnu » (client, courtier)
A_QUALIFIER = "À qualifier"
GROUPE_TEST = "(test)"     # cible, dans le fichier de correspondance, des
                           # fournisseurs de test (« Swiss Assureur (SAMPLE) »)
STATUTS_EN_COURS = ("Active", "Contrôle Réception")   # + NULL, comme Q02/Q09

BASES_POLICE = {"v_police_evaluee", "staging_contract"}
BASES_COMPTE = {"v_compte_perimetre", "v_compte_reel",
                "v_compte_perimetre_hors_negociation",
                "v_compte_perimetre_suivi"}
BASES_TACHE_OUVERTE = {"v_tache_ouverte"}   # Q16 ; Q17 porte aussi sur des
                                            # tâches closes : pas de drapeau

# Mots qui ne distinguent pas une compagnie d'une autre
MOTS_GENERIQUES = {"sa", "ag", "s", "l", "d", "de", "du", "des", "la", "le",
                   "les", "et", "assurance", "assurances", "versicherung",
                   "versicherungen", "compagnie", "cie", "group", "groupe"}


# ═══════════════════════════════════════════════════════════════════════
#  Outils
# ═══════════════════════════════════════════════════════════════════════

def mots(texte):
    if texte is None or (isinstance(texte, float) and pd.isna(texte)):
        return frozenset()
    t = unicodedata.normalize("NFKD", str(texte))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return frozenset(m for m in re.split(r"[^a-z0-9]+", t)
                     if m and m not in MOTS_GENERIQUES)


def en_date(serie):
    """Texte Salesforce → date ; hors 1900-2100 → NaT (clé 0)."""
    d = pd.to_datetime(serie.astype("string").str[:10], errors="coerce")
    return d.where((d.dt.year >= 1900) & (d.dt.year <= 2100))


def cle_date(d):
    return d.dt.strftime("%Y%m%d").fillna("0").astype(int)


def echeance_recalculee(origine, ref):
    """Jour + mois de l'échéance d'origine sur l'année de ref, ou la
    suivante si déjà passée. Le 29 février devient le 28 les années non
    bissextiles, plutôt qu'un NaT silencieux."""
    def projeter(d, annee):
        if pd.isna(d):
            return pd.NaT
        jour = d.day
        if d.month == 2 and d.day == 29 and not (
                annee % 4 == 0 and (annee % 100 != 0 or annee % 400 == 0)):
            jour = 28
        return pd.Timestamp(annee, d.month, jour)
    ref = pd.Timestamp(ref)
    out = []
    for d in origine:
        c = projeter(d, ref.year)
        if pd.notna(c) and c < ref:
            c = projeter(d, ref.year + 1)
        out.append(c)
    return pd.Series(out, index=origine.index, dtype="datetime64[ns]")


def ids_vue(conn, vue, col="Id"):
    return set(pd.read_sql(f"SELECT {col} AS i FROM {vue}", conn)["i"])


def drapeau(serie_ids, ids):
    return serie_ids.isin(ids).astype(int)


# ═══════════════════════════════════════════════════════════════════════
#  Dimensions
# ═══════════════════════════════════════════════════════════════════════

def regles_par_grain():
    police = [r for r in REGLES if r.get("base") in BASES_POLICE]
    compte = [r for r in REGLES if r.get("base") in BASES_COMPTE
              or "v_compte_perimetre" in r.get("sql_base", "")]
    tache = [r for r in REGLES if r.get("base") in BASES_TACHE_OUVERTE]
    return police, compte, tache


def colonne_id(r):
    """Colonne d'identifiant de la vue d'une règle."""
    return "tache_id" if r.get("base") in BASES_TACHE_OUVERTE else "Id"


def lire_objets():
    """[(mots du motif, catégorie, priorité)] dans l'ordre du fichier."""
    if not CORRESPONDANCE_OBJETS.exists():
        return []
    o = pd.read_csv(CORRESPONDANCE_OBJETS, sep=";", dtype=str,
                    encoding="utf-8-sig", comment="#")
    o = o.dropna(subset=["motif", "categorie", "priorite"])
    o["ordre"] = pd.to_numeric(o["ordre"], errors="coerce")
    o = o.sort_values("ordre", kind="stable")
    return [(mots(m), c.strip(), p.strip())
            for m, c, p in zip(o["motif"], o["categorie"], o["priorite"])
            if mots(m)]


def classer(objet, regles):
    m = mots(objet)
    for motif, categorie, priorite in regles:
        if motif <= m:
            return categorie, priorite
    return NON_CLASSE


def lire_produits():
    """[(mots du motif, famille, code, univers)] dans l'ordre du fichier."""
    if not CORRESPONDANCE_PRODUITS.exists():
        return []
    o = pd.read_csv(CORRESPONDANCE_PRODUITS, sep=";", dtype=str,
                    encoding="utf-8-sig", comment="#").fillna("")
    o = o[o["motif"].str.strip() != ""]
    o["ordre"] = pd.to_numeric(o["ordre"], errors="coerce")
    o = o.sort_values("ordre", kind="stable")
    return [(mots(m), f.strip(), c.strip(), u.strip())
            for m, f, c, u in zip(o["motif"], o["famille"], o["code"],
                                  o["univers"]) if mots(m)]


def classer_produit(produit, regles):
    if produit is None or (isinstance(produit, float) and pd.isna(produit)) \
            or not str(produit).strip():
        return FAMILLE_VIDE, "", ""
    m = mots(produit)
    for motif, famille, code, univers in regles:
        if motif <= m:
            return famille, code, univers
    return FAMILLE_A_QUALIFIER, "", ""


def equipement(clients, fait, regles):
    """Ajoute l'équipement à dim_client ; renvoie fait_croisement."""
    actives = fait[(fait["en_cours"] == 1) & (fait["donnee_test"] == 0)
                   & (fait["client_cle"] != INCONNU)]
    reelles = actives[actives["code_famille"] != ""]
    clients["nb_polices_actives"] = clients["client_cle"].map(
        actives["client_cle"].value_counts()).fillna(0).astype(int)
    detenues = reelles.groupby("client_cle")["famille"].apply(set)
    clients["nb_familles"] = clients["client_cle"].map(
        detenues.map(len)).fillna(0).astype(int)
    clients["mono_police"] = (clients["nb_polices_actives"] == 1).astype(int)
    clients["tranche_equipement"] = clients["nb_familles"].map(
        lambda n: TRANCHES_EQUIPEMENT.get(n, "4 familles et +"))
    # Segment (décision du 29.10) : les indicateurs d'équipement portent sur
    # les clients ÉQUIPÉS ; les autres sont montrés à part, par cause.
    toutes = clients["client_cle"].map(
        fait.loc[fait["client_cle"] != INCONNU, "client_cle"].value_counts()
    ).fillna(0)
    q12 = clients["q12"] if "q12" in clients else 0
    segment = pd.Series("Équipé", index=clients.index)
    segment[clients["nb_familles"] == 0] = "Produit non renseigné"
    segment[(clients["nb_familles"] == 0)
            & (clients["nb_polices_actives"] == 0)] = "Ancien client (polices inactives)"
    segment[(toutes == 0)] = "Équipé via un compte lié"
    segment[(toutes == 0) & (q12 == 1)] = "Sans police (Q12)"
    segment[clients["client_cle"] == INCONNU] = "(aucun compte)"
    clients["segment_equipement"] = segment
    clients["equipe"] = (segment == "Équipé").astype(int)
    familles = {}                       # famille -> code, dans l'ordre du fichier
    for _, famille, code, _u in regles:
        if code and famille not in familles:
            familles[famille] = code
    for famille, code in familles.items():
        a = set(reelles.loc[reelles["famille"] == famille, "client_cle"])
        clients[f"a_{code}"] = clients["client_cle"].isin(a).astype(int)

    perim = set(clients.loc[clients["dans_perimetre"] == 1, "client_cle"])
    lignes = [(cl, fa, fb, int(fb not in tient))
              for cl, tient in detenues.items() if cl in perim
              for fa in tient for fb in familles if fb != fa]
    croisement = pd.DataFrame(lignes, columns=["client_cle", "famille_detenue",
                                               "famille_cible", "opportunite"])
    croisement.insert(0, "croisement_cle", range(1, len(croisement) + 1))
    return croisement, familles


def tranche_retard(retard, echeance, ref):
    if pd.isna(echeance):
        return "Sans date"
    if echeance >= ref:
        return "À venir"
    if retard <= 30:
        return "1–30 j"
    if retard <= 90:
        return "31–90 j"
    if retard <= 180:
        return "91–180 j"
    return "> 180 j"


def fait_taches(conn, clients, courtiers, polices, regles_tache, ref):
    t = pd.read_sql("""
        SELECT Id, Subject, ActivityDate, AccountId, WhatId, OwnerId,
               CreatedDate, CreatedById
        FROM v_tache_ouverte
    """, conn)
    ref = pd.Timestamp(ref)
    regles_objets = lire_objets()
    classes = t["Subject"].map(lambda o: classer(o, regles_objets))
    ech = en_date(t["ActivityDate"])
    retard = (ref - ech).dt.days.where(ech < ref, 0)
    retard = retard.where(ech.notna())
    statut = t["AccountId"].map(
        clients.set_index("client_cle")["statut"]).fillna("(aucun compte)")

    f = pd.DataFrame({
        "tache_cle": t["Id"],
        "objet": t["Subject"],
        "objet_normalise": t["Subject"].map(lambda o: " ".join(sorted(mots(o)))),
        "categorie": classes.str[0],
        "priorite": classes.str[1],
        "client_cle": t["AccountId"].where(
            t["AccountId"].isin(set(clients["client_cle"])), INCONNU),
        "courtier_cle": t["OwnerId"].where(
            t["OwnerId"].isin(set(courtiers["courtier_cle"])), INCONNU),
        "lien": t["WhatId"].str[:3].map(PREFIXES_LIEN)
                 .where(t["WhatId"].notna(), "Aucun").fillna("Autre"),
        "police_cle": t["WhatId"].where(t["WhatId"].isin(set(polices))),
        "echeance": ech.dt.strftime("%Y-%m-%d"),
        "echeance_cle": cle_date(ech),
        "date_creation": en_date(t["CreatedDate"]).dt.strftime("%Y-%m-%d"),
        "creee_par": t["CreatedById"],
        "retard_jours": retard,
        "en_retard": (ech < ref).astype(int),
        "tranche_retard": [tranche_retard(r, e, ref) for r, e in zip(retard, ech)],
        # Date de référence du calcul du retard : à afficher dans le
        # dashboard (« données au … »), un extrait de la veille ayant
        # un jour de retard en moins
        "donnees_au": ref.strftime("%Y-%m-%d"),
    })

    # ── Simplification : candidats, jamais une décision
    sur_compte = f["client_cle"] != INCONNU
    f["nb_ouvertes_compte"] = f.groupby("client_cle")["tache_cle"] \
        .transform("count").where(sur_compte, 1)
    # Contrôles back-office (contrôle qualité, contrôle réception, retour de
    # signatures…) : doublon seulement s'ils portent sur la MÊME police, le
    # même devis ou la même opportunité. Lié au compte, à un contact ou à
    # rien, un contrôle n'est jamais doublon : on ne sait pas à quelle offre
    # il se rapporte (constaté le 11.11 sur un « retour signatures »).
    controle = f["categorie"] == CATEGORIE_CONTROLE
    lien_precis = t["WhatId"].str[:3].isin(["a07", "006", "0Q0"]).fillna(False)
    cle_doublon = f["objet_normalise"].where(
        ~controle,
        f["objet_normalise"] + "|" + t["WhatId"].where(
            lien_precis, "sans offre:" + f["tache_cle"]))
    # Congrès : une échéance par collaborateur inscrit, à la même date —
    # jamais un doublon (règle du 11.11). « congres » = Congrès, congrès…
    congres = f["objet_normalise"].str.contains(r"\bcongres", regex=True, na=False)
    cle_doublon = cle_doublon.where(~congres, "congres:" + f["tache_cle"])
    ordre = f.assign(_e=ech.fillna(pd.Timestamp.max), _k=cle_doublon) \
        .sort_values(["client_cle", "_k", "_e", "date_creation"])
    rang = ordre.groupby(["client_cle", "_k"]).cumcount()
    f["doublon"] = ((rang.reindex(f.index) > 0) & sur_compte).astype(int)
    # La tâche GARDÉE de chaque groupe (première du tri) : la revue l'affiche
    # à côté du doublon, avec exactement la même règle que ci-dessus.
    gardee = ordre.groupby(["client_cle", "_k"])["tache_cle"].transform("first")
    f["doublon_de"] = gardee.reindex(f.index).where(f["doublon"] == 1)
    # Marqueur 2099 : calculé AVANT la relance redondante. Un marqueur
    # n'est pas un suivi : une relance dont le seul « autre suivi » est un
    # marqueur n'est pas redondante (constaté le 09.11 : 294 relances).
    f["marqueur"] = (ech.dt.year >= ANNEE_MARQUEUR).fillna(False).astype(int)
    autres_suivis = set(f.loc[(f["categorie"] != CATEGORIE_RELANCE)
                              & (f["marqueur"] == 0), "client_cle"])
    f["relance_redondante"] = ((f["categorie"] == CATEGORIE_RELANCE)
                               & f["client_cle"].isin(autres_suivis)
                               & sur_compte).astype(int)
    note = f["categorie"] == CATEGORIE_NOTE
    f["note_a_clore"] = (note & statut.isin(STATUTS_NOTE_A_CLORE)).astype(int)
    f["note_a_revoir"] = (note & ~statut.isin(STATUTS_NOTE_A_CLORE)).astype(int)
    f["compte_disqualifie"] = (statut == "Disqualifiie").astype(int)
    f["appel_manque_ancien"] = ((f["categorie"] == CATEGORIE_APPEL_MANQUE)
                                & (f["retard_jours"] > JOURS_APPEL_MANQUE)
                                ).astype(int)

    # Un seul motif par tâche, dans cet ordre : le total des motifs est
    # alors égal au nombre de tâches à clore, sans double compte.
    motifs_cloture = [
        ("compte_disqualifie", "Compte disqualifié"),
        ("relance_redondante", "Relance automatique redondante"),
        ("appel_manque_ancien", "Appel manqué de plus de 30 jours"),
        ("doublon", "Doublon"),
    ]
    f["motif_cloture"] = None
    for col, libelle in reversed(motifs_cloture):
        f.loc[f[col] == 1, "motif_cloture"] = libelle
    f.loc[f["marqueur"] == 1, "motif_cloture"] = None   # le marqueur l'emporte
    f["a_clore"] = f["motif_cloture"].notna().astype(int)

    sans_compte = ~sur_compte
    hors_suivi = statut.isin(STATUTS_A_REVOIR) & ~note
    f["motif_revue"] = None
    f.loc[sans_compte, "motif_revue"] = "Tâche sans compte"
    f.loc[hors_suivi, "motif_revue"] = "Compte résilié ou à ne pas contacter"
    f.loc[f["a_clore"] == 1, "motif_revue"] = None   # la clôture l'emporte
    f.loc[f["marqueur"] == 1, "motif_revue"] = None
    f["a_revoir"] = f["motif_revue"].notna().astype(int)
    f["a_traiter"] = ((f["a_clore"] == 0) & (f["a_revoir"] == 0)
                      & (f["marqueur"] == 0) & ~note).astype(int)

    for r in regles_tache:
        f[r["id"].lower()] = drapeau(f["tache_cle"],
                                     ids_vue(conn, r["vue"], "tache_id"))
    return f


def dim_client(conn, regles_compte):
    a = pd.read_sql("""
        SELECT Id, Name, IsPersonAccount, Statut_du_Compte__c,
               Correspondance__c, OwnerId, CreatedDate
        FROM staging_account
    """, conn)
    d = pd.DataFrame({
        "client_cle": a["Id"],
        "nom": a["Name"],
        "type_client": a["IsPersonAccount"].astype(str).str.lower()
                       .map({"1": "Particulier", "true": "Particulier",
                             "1.0": "Particulier"}).fillna("Entreprise"),
        "statut": a["Statut_du_Compte__c"].fillna("(sans statut)"),
        "canal": a["Correspondance__c"].fillna("(non renseigné)"),
        "courtier_cle": a["OwnerId"].fillna(INCONNU),
        "date_creation_cle": cle_date(en_date(a["CreatedDate"])),
        "compte_reel": drapeau(a["Id"], ids_vue(conn, "v_compte_reel")),
        "dans_perimetre": drapeau(a["Id"], ids_vue(conn, "v_compte_perimetre")),
    })
    for r in regles_compte:
        d[r["id"].lower()] = drapeau(d["client_cle"], ids_vue(conn, r["vue"]))
    inconnu = {c: 0 for c in d.columns}
    inconnu.update(client_cle=INCONNU, nom="(aucun compte)",
                   type_client="(inconnu)", statut="(inconnu)",
                   canal="(inconnu)", courtier_cle=INCONNU)
    return pd.concat([d, pd.DataFrame([inconnu])], ignore_index=True)


def dim_courtier(conn):
    u = pd.read_sql("SELECT Id, Name, IsActive FROM staging_user", conn)
    d = pd.DataFrame({
        "courtier_cle": u["Id"], "nom": u["Name"],
        "actif": u["IsActive"].astype(str).str.lower()
                 .isin(["1", "true", "1.0"]).astype(int)})
    return pd.concat([d, pd.DataFrame([{"courtier_cle": INCONNU,
                                        "nom": "(inconnu)", "actif": 0}])],
                     ignore_index=True)


def lire_correspondance():
    """{mots de la valeur: groupe}, depuis le fichier versionné."""
    if not CORRESPONDANCE.exists():
        return {}
    cor = pd.read_csv(CORRESPONDANCE, sep=";", dtype=str,
                      encoding="utf-8-sig", comment="#")
    cor = cor.dropna(subset=["valeur", "compagnie"])
    return {mots(v): g.strip() for v, g in zip(cor["valeur"],
                                                cor["compagnie"])}


def vers_groupe(valeur, correspondance):
    if valeur is None or (isinstance(valeur, float) and pd.isna(valeur)):
        return None
    return correspondance.get(mots(valeur), str(valeur).strip())


def referentiel_compagnies(conn, supplier, correspondance):
    """(mots, groupe) connus, du plus spécifique au plus court : valeurs
    de Supplier, compagnies des Price Books, valeurs et groupes du
    fichier de correspondance."""
    valeurs = set(supplier.dropna().unique())
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if "staging_commission_price_book" in tables:
        valeurs |= set(pd.read_sql(
            "SELECT DISTINCT Compagnie_d_assurance_Name__c AS c "
            "FROM staging_commission_price_book", conn)["c"].dropna())
    entrees = {mots(v): vers_groupe(v, correspondance) for v in valeurs}
    entrees.update(correspondance)
    for g in set(correspondance.values()):
        entrees.setdefault(mots(g), g)
    entrees.pop(frozenset(), None)
    return sorted(entrees.items(), key=lambda kv: -len(kv[0]))


def lire_compagnie(nom, referentiel):
    """Compagnie lue dans le nom : la plus spécifique dont tous les mots
    sont dans le nom. Deux compagnies différentes à même spécificité →
    ambigu, donc à qualifier."""
    m = mots(nom)
    if not m:
        return None
    trouve, taille = set(), None
    for cle_mots, compagnie in referentiel:
        if taille is not None and len(cle_mots) < taille:
            break
        if cle_mots <= m:
            trouve.add(compagnie)
            taille = len(cle_mots)
    return trouve.pop() if len(trouve) == 1 else None


# ═══════════════════════════════════════════════════════════════════════
#  Construction
# ═══════════════════════════════════════════════════════════════════════

def historique_qualite(conn):
    """fait_qualite telle quelle + colonnes de commodité. Lecture seule."""
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if "fait_qualite" not in tables:
        return None
    h = pd.read_sql("SELECT * FROM fait_qualite", conn)
    h["date"] = h["execution"].astype(str).str[:10]
    h["derniere_du_jour"] = (h["execution"] == h.groupby("date")["execution"]
                             .transform("max")).astype(int)
    h["derniere_mesure"] = (h["execution"] == h["execution"].max()).astype(int)
    return h


def exporter_pour_tableau(modele):
    """Un classeur, une feuille par table. Écrit à côté puis renommé : si
    Tableau tient l'ancien fichier ouvert, l'ancien reste intact et
    l'échec est signalé, sans faire tomber la construction."""
    dossier = RACINE / "reports" / "modele"
    dossier.mkdir(parents=True, exist_ok=True)
    final = dossier / "modele_etoile.xlsx"
    tmp = dossier / "modele_etoile.tmp.xlsx"
    try:
        with pd.ExcelWriter(tmp, engine="openpyxl") as w:
            for nom, df in modele.items():
                df.to_excel(w, sheet_name=nom, index=False)
        tmp.replace(final)
        return str(final)
    except OSError as e:
        return f"ÉCHEC ({e}) — fichier ouvert dans Tableau ou Excel ?"


def construire(conn, ref=None, exporter=True):
    ref = ref or date.today()
    regles_police, regles_compte, regles_tache = regles_par_grain()

    c = pd.read_sql("""
        SELECT Id, Name, Account__c, OwnerId, Status__c, Type_d_assurance__c,
               Produit__c, Supplier__c, Contrat_interne__c, StartDate__c,
               EndDate__c, Echeance_principale__c, CreatedDate
        FROM staging_contract
    """, conn)

    clients = dim_client(conn, regles_compte)
    courtiers = dim_courtier(conn)
    # Un propriétaire de compte absent de staging_user devient « inconnu »
    clients["courtier_cle"] = clients["courtier_cle"].where(
        clients["courtier_cle"].isin(set(courtiers["courtier_cle"])), INCONNU)
    # Nom du courtier recopié sur le client : dans Tableau, dim_courtier ne
    # peut être reliée qu'à un seul fait par source (les relations forment un
    # arbre). Sans cette colonne, un client SANS tâche (Q18) n'a pas de
    # courtier lisible dans la source Échéances.
    clients["courtier"] = clients["courtier_cle"].map(
        courtiers.set_index("courtier_cle")["nom"])
    clients["courtier_actif"] = clients["courtier_cle"].map(
        courtiers.set_index("courtier_cle")["actif"]).fillna(0).astype(int)

    # ── Compagnie : Supplier, sinon nom de police, sinon à qualifier
    correspondance = lire_correspondance()
    referentiel = referentiel_compagnies(conn, c["Supplier__c"], correspondance)
    par_supplier = c["Supplier__c"].map(lambda v: vers_groupe(v, correspondance))
    par_nom = c["Name"].map(lambda n: lire_compagnie(n, referentiel))
    compagnie = par_supplier.where(c["Supplier__c"].notna(), par_nom)
    non_rattaches = sorted(v for v in c["Supplier__c"].dropna().unique()
                           if mots(v) not in correspondance)
    source = pd.Series("Supplier", index=c.index)
    source[c["Supplier__c"].isna() & par_nom.notna()] = "Nom de police"
    source[compagnie.isna()] = A_QUALIFIER
    compagnie = compagnie.fillna(A_QUALIFIER)

    noms = sorted(set(compagnie) - {A_QUALIFIER})
    compagnies = pd.DataFrame({"compagnie_cle": range(1, len(noms) + 1),
                               "compagnie": noms})
    compagnies = pd.concat([pd.DataFrame([{"compagnie_cle": 0,
                                           "compagnie": A_QUALIFIER}]),
                            compagnies], ignore_index=True)
    vers_cle = dict(zip(compagnies["compagnie"], compagnies["compagnie_cle"]))

    # ── Dates
    debut, fin = en_date(c["StartDate__c"]), en_date(c["EndDate__c"])
    ech = en_date(c["Echeance_principale__c"])
    ech_calc = echeance_recalculee(ech, ref)
    creation = en_date(c["CreatedDate"])

    client_cle = c["Account__c"].where(
        c["Account__c"].isin(set(clients["client_cle"])), INCONNU)
    courtier_cle = c["OwnerId"].where(
        c["OwnerId"].isin(set(courtiers["courtier_cle"])), INCONNU)

    statut = c["Status__c"]
    fait = pd.DataFrame({
        "police_cle": c["Id"],
        "nom_police": c["Name"],
        "client_cle": client_cle,
        "courtier_cle": courtier_cle,
        "compagnie_cle": compagnie.map(vers_cle),
        "fournisseur": c["Supplier__c"],
        "source_compagnie": source,
        "statut": statut.fillna("(sans statut)"),
        "en_cours": (statut.isin(STATUTS_EN_COURS) | statut.isna()).astype(int),
        "type_assurance": c["Type_d_assurance__c"],
        "produit": c["Produit__c"],
        "interne": c["Contrat_interne__c"].astype(str).str.lower()
                   .isin(["1", "true", "1.0"]).astype(int),
        "police_evaluee": drapeau(c["Id"], ids_vue(conn, "v_police_evaluee")),
        # Donnée de test : gardée (contrôle des volumes), mais à exclure de
        # tout indicateur — décision du 27.10
        "donnee_test": (compagnie == GROUPE_TEST).astype(int),
        "date_debut_cle": cle_date(debut),
        "date_fin_cle": cle_date(fin),
        "echeance_origine_cle": cle_date(ech),
        "echeance_recalculee_cle": cle_date(ech_calc),
        "echeance_estimee": ech_calc.notna().astype(int),
        "date_creation_cle": cle_date(creation),
        "date_debut": debut.dt.strftime("%Y-%m-%d"),
        "date_fin": fin.dt.strftime("%Y-%m-%d"),
        "echeance_origine": ech.dt.strftime("%Y-%m-%d"),
        "echeance_recalculee": ech_calc.dt.strftime("%Y-%m-%d"),
        "date_creation": creation.dt.strftime("%Y-%m-%d"),
    })
    for r in regles_police:
        fait[r["id"].lower()] = drapeau(fait["police_cle"],
                                        ids_vue(conn, r["vue"]))

    # ── Famille d'équipement, d'après le produit
    regles_produit = lire_produits()
    classes = c["Produit__c"].map(lambda p: classer_produit(p, regles_produit))
    fait["famille"] = classes.str[0]
    fait["code_famille"] = classes.str[1]
    fait["univers"] = classes.str[2].replace("", "(non classé)")
    croisement, familles = equipement(clients, fait, regles_produit)

    # ── dim_temps : toutes les dates utilisées, années complètes
    toutes = pd.concat([debut, fin, ech, ech_calc, creation,
                        en_date(pd.read_sql("SELECT CreatedDate FROM "
                                            "staging_account", conn)
                                ["CreatedDate"]),
                        # Échéances des tâches ouvertes : sans elles, une
                        # tâche datée au-delà de la dernière date de police
                        # (marqueurs 2099) n'aurait pas sa date dans le
                        # calendrier.
                        en_date(pd.read_sql("SELECT ActivityDate FROM "
                                            "v_tache_ouverte", conn)
                                ["ActivityDate"])]).dropna()
    d0 = pd.Timestamp(min(toutes.min(), pd.Timestamp(ref)).year, 1, 1)
    d1 = pd.Timestamp(max(toutes.max(), pd.Timestamp(ref)).year + 1, 12, 31)
    jours = pd.DataFrame({"date": pd.date_range(d0, d1, freq="D")})
    temps = pd.DataFrame({
        "date_cle": cle_date(jours["date"]),
        "date": jours["date"].dt.strftime("%Y-%m-%d"),
        "annee": jours["date"].dt.year,
        "trimestre": "T" + jours["date"].dt.quarter.astype(str),
        "mois": jours["date"].dt.month,
        "annee_mois": jours["date"].dt.strftime("%Y-%m"),
        "semaine_iso": jours["date"].dt.isocalendar().week.astype(int),
    })
    temps = pd.concat([pd.DataFrame([{"date_cle": 0, "date": None,
                                      "annee": None, "trimestre": "(inconnue)",
                                      "mois": None, "annee_mois": "(inconnue)",
                                      "semaine_iso": None}]), temps],
                      ignore_index=True)

    regles = pd.DataFrame([{
        "regle_cle": r["id"], "libelle": r["libelle"],
        "criticite": r["criticite"], "seuil_pct": r.get("seuil_pct"),
        "seuil_abs": r.get("seuil_abs"), "vue": r["vue"],
        "grain": ("police" if r in regles_police else
                  "compte" if r in regles_compte else "tâche"),
    } for r in REGLES])

    taches = fait_taches(conn, clients, courtiers, fait["police_cle"],
                         regles_tache, ref)
    clients["nb_echeances_ouvertes"] = clients["client_cle"].map(
        taches[taches["client_cle"] != INCONNU]["client_cle"].value_counts()
    ).fillna(0).astype(int)

    modele = {"dim_temps": temps, "dim_client": clients,
              "dim_courtier": courtiers, "dim_compagnie": compagnies,
              "dim_regle": regles, "fait_police": fait, "fait_tache": taches,
              "fait_croisement": croisement}

    # ═══ Contrôles — rien n'est écrit si l'un échoue
    erreurs = []
    n_contract = conn.execute("SELECT COUNT(*) FROM staging_contract").fetchone()[0]
    n_account = conn.execute("SELECT COUNT(*) FROM staging_account").fetchone()[0]
    if len(fait) != n_contract:
        erreurs.append(f"volumes : fait_police {len(fait)} ≠ staging_contract "
                       f"{n_contract}")
    if len(clients) != n_account + 1:
        erreurs.append(f"volumes : dim_client {len(clients) - 1} ≠ "
                       f"staging_account {n_account}")
    for col, dim, cle in [("client_cle", clients, "client_cle"),
                          ("courtier_cle", courtiers, "courtier_cle"),
                          ("compagnie_cle", compagnies, "compagnie_cle")]:
        orph = int((~fait[col].isin(set(dim[cle]))).sum())
        if orph:
            erreurs.append(f"orphelines : {orph} {col} sans dimension")
    n_ouvertes = conn.execute("SELECT COUNT(*) FROM v_tache_ouverte").fetchone()[0]
    if len(taches) != n_ouvertes:
        erreurs.append(f"volumes : fait_tache {len(taches)} ≠ v_tache_ouverte "
                       f"{n_ouvertes}")
    for col, dim, cle in [("client_cle", clients, "client_cle"),
                          ("courtier_cle", courtiers, "courtier_cle")]:
        orph = int((~taches[col].isin(set(dim[cle]))).sum())
        if orph:
            erreurs.append(f"orphelines : {orph} {col} de fait_tache sans dimension")
    if (~taches["echeance_cle"].isin(set(temps["date_cle"]))).any():
        erreurs.append("orphelines : échéances de tâches hors dim_temps")
    for col in ["date_debut_cle", "date_fin_cle", "echeance_origine_cle",
                "echeance_recalculee_cle", "date_creation_cle"]:
        orph = int((~fait[col].isin(set(temps["date_cle"]))).sum())
        if orph:
            erreurs.append(f"orphelines : {orph} {col} hors dim_temps")
    for nom, df, cle in [("dim_temps", temps, "date_cle"),
                         ("dim_client", clients, "client_cle"),
                         ("dim_courtier", courtiers, "courtier_cle"),
                         ("dim_compagnie", compagnies, "compagnie_cle"),
                         ("dim_regle", regles, "regle_cle"),
                         ("fait_police", fait, "police_cle"),
                         ("fait_tache", taches, "tache_cle")]:
        dup = int(df[cle].duplicated().sum())
        if dup:
            erreurs.append(f"unicité : {dup} clé(s) en double dans {nom}")
    # Équipement : chaque famille détenue compte une fois, et le croisement
    # a exactement (familles détenues - 1) lignes par famille détenue
    somme_drapeaux = int(sum(clients[f"a_{c}"].sum() for c in familles.values()))
    if somme_drapeaux != int(clients["nb_familles"].sum()):
        erreurs.append(f"équipement : drapeaux {somme_drapeaux} ≠ "
                       f"nb_familles {int(clients['nb_familles'].sum())}")
    p = clients[clients["dans_perimetre"] == 1]
    attendu = int((p["nb_familles"] * (len(familles) - 1)).sum())
    if len(croisement) != attendu:
        erreurs.append(f"croisement : {len(croisement)} lignes ≠ {attendu}")
    if (~croisement["client_cle"].isin(set(clients["client_cle"]))).any():
        erreurs.append("orphelines : client_cle de fait_croisement")
    reconciliation = []
    for r, table in [(r, fait) for r in regles_police] + \
                    [(r, clients) for r in regles_compte] + \
                    [(r, taches) for r in regles_tache]:
        vue_n = conn.execute(
            f"SELECT COUNT(DISTINCT {colonne_id(r)}) FROM {r['vue']}").fetchone()[0]
        modele_n = int(table[r["id"].lower()].sum())
        reconciliation.append((r["id"], vue_n, modele_n))
        if vue_n != modele_n:
            erreurs.append(f"réconciliation {r['id']} : vue {vue_n} ≠ "
                           f"modèle {modele_n}")
    if erreurs:
        raise RuntimeError("modèle NON écrit — " + " ; ".join(erreurs))

    # ═══ Écriture : uniquement dim_*, fait_police et fait_tache
    for nom, df in modele.items():
        assert nom.startswith("dim_") or nom in ("fait_police", "fait_tache",
                                                 "fait_croisement"), nom
        df.to_sql(nom, conn, if_exists="replace", index=False)
    for t, col in [("fait_police", "client_cle"), ("fait_police", "courtier_cle"),
                   ("fait_police", "compagnie_cle"), ("dim_client", "client_cle"),
                   ("dim_temps", "date_cle"), ("fait_tache", "client_cle"),
                   ("fait_tache", "courtier_cle"),
                   ("fait_croisement", "client_cle")]:
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_{col} ON {t}({col})")
    conn.commit()
    a_exporter = dict(modele)
    qualite = historique_qualite(conn)
    if qualite is not None:
        a_exporter["fait_qualite"] = qualite
    export = exporter_pour_tableau(a_exporter) if exporter else None

    return {
        "tables": {n: len(df) for n, df in modele.items()},
        "source_compagnie": source.value_counts().to_dict(),
        "fournisseurs_non_rattaches": non_rattaches,
        # Groupes qui ne sont la cible d'aucune ligne du fichier : souvent
        # une compagnie de Price Book écrite autrement (« Allianz Suisse »)
        "groupes_hors_fichier": sorted(set(noms) - set(correspondance.values())),
        "compagnie_en_cours_a_qualifier": int(
            ((fait["compagnie_cle"] == 0) & (fait["en_cours"] == 1)).sum()),
        "reconciliation": reconciliation,
        "echeances_recalculees": int(fait["echeance_estimee"].sum()),
        "polices_test": int(fait["donnee_test"].sum()),
        "polices_test_evaluees": int((fait["donnee_test"]
                                      & fait["police_evaluee"]).sum()),
        "clients_inconnus": int((fait["client_cle"] == INCONNU).sum()),
        "export": export,
        "taches": {
            "ouvertes": len(taches),
            "en_retard": int(taches["en_retard"].sum()),
            "par_priorite": taches.groupby("priorite").agg(
                taches=("tache_cle", "size"),
                en_retard=("en_retard", "sum")).to_dict("index"),
            "non_classees": int((taches["categorie"] == NON_CLASSE[0]).sum()),
            "doublon": int(taches["doublon"].sum()),
            "relance_redondante": int(taches["relance_redondante"].sum()),
            "note_a_clore": int(taches["note_a_clore"].sum()),
            "note_a_revoir": int(taches["note_a_revoir"].sum()),
            "motifs_cloture": taches["motif_cloture"].value_counts().to_dict(),
            "motifs_revue": taches["motif_revue"].value_counts().to_dict(),
            "a_revoir": int(taches["a_revoir"].sum()),
            "a_traiter": int(taches["a_traiter"].sum()),
            "a_traiter_en_retard": int((taches["a_traiter"]
                                        & taches["en_retard"]).sum()),
            "a_clore": int(taches["a_clore"].sum()),
            "marqueurs": int(taches["marqueur"].sum()),
            "a_clore_en_retard": int((taches["a_clore"]
                                      & taches["en_retard"]).sum()),
        },
        "equipement": {
            "familles": len(familles),
            "par_famille": fait[(fait["en_cours"] == 1)
                                & (fait["donnee_test"] == 0)]
                           ["famille"].value_counts().to_dict(),
            "produits_a_qualifier": fait.loc[
                (fait["famille"] == FAMILLE_A_QUALIFIER) & (fait["en_cours"] == 1)
                & (fait["donnee_test"] == 0), "produit"].value_counts().to_dict(),
            "tranches": p["tranche_equipement"].value_counts().sort_index()
                        .to_dict(),
            "mono_police": int(p["mono_police"].sum()),
            "segments": p["segment_equipement"].value_counts().to_dict(),
            # Moyenne sur les clients ÉQUIPÉS (décision du 29.10)
            "familles_moyennes": round(float(
                p.loc[p["equipe"] == 1, "nb_familles"].mean()), 2)
                if p["equipe"].sum() else 0.0,
            "equipes": int(p["equipe"].sum()),
        },
        "objets_non_classes": taches.loc[
            taches["categorie"] == NON_CLASSE[0], "objet_normalise"]
            .value_counts(),
    }


def main():
    conn = sqlite3.connect(RACINE / config.DB)
    try:
        r = construire(conn)
    except RuntimeError as e:
        print(f"✖ {e}")
        return 1
    finally:
        conn.close()
    print("Modèle en étoile écrit :")
    for t, n in r["tables"].items():
        print(f"    {t:<16} {n:>7} lignes")
    print("\nCompagnie des polices, par source :")
    for s, n in r["source_compagnie"].items():
        print(f"    {s:<16} {n:>7}")
    print(f"    dont en cours à qualifier : {r['compagnie_en_cours_a_qualifier']}")
    if r["fournisseurs_non_rattaches"]:
        print(f"\n⚠ {len(r['fournisseurs_non_rattaches'])} valeur(s) de "
              f"Supplier__c absente(s) de correspondance_compagnies.csv, "
              f"gardée(s) comme groupe à part entière :")
        for v in r["fournisseurs_non_rattaches"]:
            print(f"    {v}")
    if r["groupes_hors_fichier"]:
        print(f"\n⚠ {len(r['groupes_hors_fichier'])} compagnie(s) de "
              f"dim_compagnie absente(s) du fichier comme groupe — doublon "
              f"possible d'un groupe existant :")
        print("    " + ", ".join(r["groupes_hors_fichier"]))
    print(f"\nPolices sans compte (client inconnu) : {r['clients_inconnus']}")
    print(f"Échéances recalculées : {r['echeances_recalculees']}")
    print(f"Polices de test : {r['polices_test']}, dont "
          f"{r['polices_test_evaluees']} dans le périmètre évalué"
          + ("  ⚠ elles pèsent dans les règles Q02/Q08/Q09"
             if r["polices_test_evaluees"] else ""))
    t = r["taches"]
    print(f"\nTâches ouvertes : {t['ouvertes']}, dont {t['en_retard']} en retard")
    print("    priorité   tâches   en retard")
    for p, v in sorted(t["par_priorite"].items()):
        print(f"    {p:<8} {v['taches']:>7}   {int(v['en_retard']):>7}")
    print(f"    non classées : {t['non_classees']}")
    print("Candidates à clore (à valider, rien n'est clos) :")
    for m, n in t["motifs_cloture"].items():
        print(f"    {m:<46} {n:>6}")
    print(f"    {'→ total à clore':<46} {t['a_clore']:>6}  "
          f"(dont {t['a_clore_en_retard']} en retard)")
    print(f"Marqueurs {ANNEE_MARQUEUR}+ (gardés, hors liste de travail) : "
          f"{t['marqueurs']}")
    print("À revoir par le courtier :")
    for m, n in t["motifs_revue"].items():
        print(f"    {m:<46} {n:>6}")
    print(f"    {'→ total à revoir':<46} {t['a_revoir']:>6}")
    print(f"À traiter : {t['a_traiter']} tâches, dont "
          f"{t['a_traiter_en_retard']} en retard")
    if len(r["objets_non_classes"]):
        sortie = RACINE / "reports" / "objets_non_classes.csv"
        sortie.parent.mkdir(exist_ok=True)
        try:
            r["objets_non_classes"].rename("taches").to_csv(
                sortie, sep=";", encoding="utf-8-sig")
            print(f"    {len(r['objets_non_classes'])} objets distincts non "
                  f"classés → {sortie} (peut contenir des noms : hors Git)")
        except PermissionError:
            print(f"    ⚠ {sortie} est ouvert (Excel ?) : non réécrit. "
                  f"Fermez-le et relancez pour l'actualiser.")
    e = r["equipement"]
    print(f"\nÉquipement — polices actives hors test, par famille :")
    for f_, n in e["par_famille"].items():
        print(f"    {f_:<34} {n:>6}")
    if e["produits_a_qualifier"]:
        print("    produits « À qualifier » (à ajouter au fichier ?) :")
        for p_, n in e["produits_a_qualifier"].items():
            print(f"        {str(p_):<30} {n:>5}")
    print(f"Clients équipés : {e['equipes']}, {e['familles_moyennes']} "
          f"famille(s) en moyenne ; {e['mono_police']} mono-police dans le "
          f"périmètre (doit égaler I5)")
    for t_, n in e["tranches"].items():
        print(f"    {t_:<34} {n:>6}")
    print("Segments :")
    for t_, n in e["segments"].items():
        print(f"    {t_:<34} {n:>6}")
    if r["export"]:
        print(f"Export Tableau : {r['export']}")
    print("\nRéconciliation drapeaux / vues :")
    for rid, v, m in r["reconciliation"]:
        print(f"    {rid}  vue {v:>6}  modèle {m:>6}  ✔")
    return 0


if __name__ == "__main__":
    sys.exit(main())