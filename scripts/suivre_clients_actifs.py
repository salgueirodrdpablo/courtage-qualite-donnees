"""
suivre_clients_actifs.py — Suivi des clients actifs : chaque client Actif
(confirmé ou probable) a-t-il un suivi à venir ? Sinon, lequel traiter
d'abord ? LECTURE SEULE : lit l'Excel de qualification et courtage.db.

    python scripts/suivre_clients_actifs.py reports/qualification_actifs_<h>.xlsx
    python scripts/suivre_clients_actifs.py reports/qualification_actifs_<h>.xlsx --rattacher 412
    python scripts/suivre_clients_actifs.py reports/qualification_actifs_<h>.xlsx --lamal 812
        → prépare le report des échéances LAMal en retard au même jour un an plus
          tard (onglet lamal_en_retard ; 812 = nombre attendu)
        → (--rattacher) prépare en plus les fichiers Data Loader du rattachement famille
          (412 = nombre attendu de rattachements, affiché par le 1er passage)

Population : onglets « confirmes » et « probables » de la qualification
(mineurs, décédés, fiches test, dormants… déjà exclus).

1. Statut de suivi (un seul par client) :
   Planifié               tâche ouverte à venir (≤ 5 ans, contrôles compris,
                          règle du 03.12 ; hors
                          marqueurs 2090+) OU rendez-vous à venir
   En retard              seulement des tâches ouvertes en retard
   Couvert par la famille aucune échéance à lui, mais un membre de la famille
                          (lien familial ou même nom + NPA + rue) a une
                          échéance à venir → rattacher le client à cette
                          tâche (TaskRelation, voir plus bas)
   (famille en retard)    aucune échéance à lui, la famille n'a qu'une
                          échéance en retard → classé « En retard » (objet
                          préfixé « (famille) ») et rattaché à cette tâche
   Sans suivi             rien
   Consigne : ne pas contacter   marqueur ouvert (2090+) dont l'objet dit « ne
                          pas contacter » : jamais dans la liste à appeler
   Injoignable (2 tours de NR)   au moins 2 NR5 terminés depuis le dernier
                          contact réel : 2 tours NR1→NR5 sans réponse (un NR5
                          suivi d'un nouveau NR1 = 2e tour, toléré ; pas un
                          3e) → hors liste à appeler, onglet « injoignables »
                          (colonne nr_en_cours = un 3e tour a été lancé)
   Statut à vérifier (marqueur 2090+)   en retard ou sans suivi, avec un
                          autre marqueur 2090+ ouvert : sans doute un client à
                          ne pas contacter mal statué → hors liste à appeler,
                          onglet « marqueurs » (règle du 03.12)

2. Priorité (En retard et Sans suivi), score (min 0, sans plafond), détaillé dans la
   colonne « motifs » — constantes POIDS ci-dessous, à ajuster :
   · affaire en cours : opportunité ou devis ouvert          +40
     (+10 si la date de clôture prévue est dépassée)
     — une opportunité dont la clôture prévue est dépassée de plus de 6
       mois, ou un devis ouvert créé il y a plus de 12 mois, est
       « oubliée » : fiche à clôturer, pas une affaire en cours      +5
   · résiliation annoncée : date de résiliation d'une police
     dans les 90 derniers jours ou à venir                    +40
   · police qui arrive à échéance dans les 90 jours          +10
   · client confirmé (police active)                          +20
     + 5 par police active (max 4)                            +20
   · dernier contact réel > 24 mois ou jamais                 +25
                          12-24 mois                          +15
                          6-12 mois                            +5
   · retard de plus d'un an                                   +10
   · contact réel récent (règle du 02.12) : < 3 mois           -25
                                            3-6 mois           -10
   · marqueur 2090+ ouvert (hors « ne pas contacter ») :
     client sans doute à ne pas contacter, statut à vérifier  -40
   Règles du 02.12 (2) :
   · société traitante Alpha +20 · Beta -20
   · département Med / Med Pro (« med » sans « priv ») +100 et P1 DIRECT
     (sauf marqueur 2090+) · Privé ou autre département -20
   · dernier contact réel > 1 an (ou jamais), en plus des points ci-dessus +20
   · police Vie 3A (3e pilier + « vie ») créée il y a moins de 3 ans  +20
   · Med de moins de 35 ans sans aucune police Vie 3A               +10
   P1 ≥ 70, ou TOUJOURS P1 s'il y a une affaire en cours ou une résiliation
   annoncée (ne pas perdre une affaire ni un client) — sauf contact réel de
   moins de 3 mois ou marqueur 2090+ · P2 40-69 · P3 < 40 (score min 0). Tri : priorité, score, puis le contact
   le plus ancien d'abord.

« Contact réel » = tâche faite (hors clôtures en masse), rendez-vous passé,
e-mail, devis, opportunité (colonnes de la qualification).

Produit :
  reports/suivi_clients_<h>.xlsx          (noms de clients : hors Git, jamais transmis)
     lisez_moi, synthese, a_traiter (En retard + Sans suivi, triés),
     famille (rattachements proposés), planifies
  reports/modele/suivi_clients.xlsx       une ligne par client, SANS nom
                                          (Id, conseiller, statut, priorité…) → Tableau
  reports/modele/historique_suivi.xlsx    un point par jour et par statut /
                                          priorité / département → courbe Tableau
  avec --rattacher N :
  reports/imports/rattachement_famille_<h>/taskrelation_lot1_1.csv, _lot2_10, _lot3_reste
     Insert sur TaskRelation : TaskId, RelationId (contact personne du
     client). Exige « Allow Users to Relate Multiple Contacts to Tasks and
     Events » (Shared Activities) dans Salesforce ; campagne en masse →
     validation de la direction ; lots 1 → 10 → reste.
Console : comptages seulement.
"""

import argparse
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402
from qualifier_comptes_actifs import (ANNEE_MARQUEUR, ANS_SUIVI, MOTS_FAMILLE,  # noqa: E402
                                      RE_NR, clotures_en_masse, jour, lire_activites,
                                      norm, vrai)
from affiner_probables import issue  # noqa: E402

ONGLETS = ["confirmes", "probables"]
CONTACTS = ["tache_terminee", "rendez_vous", "email", "devis", "opportunite"]
JOURS_ECHEANCE_POLICE = 90
JOURS_RESILIATION = 90
MOIS_OUBLIEE = 6
POIDS = {"affaire": 40, "affaire_retard": 10, "oubliee": 5, "resiliation": 40, "fin_police": 10,
         "confirme": 20, "par_police": 5, "max_polices": 4,
         "contact_24": 25, "contact_12": 15, "contact_6": 5, "retard_1an": 10,
         # règles du 02.12 : contact récent et marqueur font DESCENDRE
         "contact_3": -25, "contact_3_6": -10, "marqueur": -40,
         # règles du 02.12 (2) : société, département, 3e pilier
         "alpha": 20, "beta": -20, "med": 100, "non_med": -20, "contact_1an": 20,
         "vie3a_recente": 20, "med_jeune_sans_3a": 10}
ANS_3A_RECENTE = 3
AGE_JEUNE = 35
MOIS_CONTACT_RECENT = 3     # contact réel < 3 mois : n'impose plus la P1
SEUIL_P1, SEUIL_P2 = 70, 40
STATUT_MARQUEUR = "Statut à vérifier (marqueur 2090+)"
STATUT_INJOIGNABLE = "Injoignable (2 tours de NR)"
TOURS_NR = 2      # 2 tours NR1→NR5 tolérés ; au-delà : injoignable (règle du 03.12)
STATUTS = ["Planifié", "En retard", "Couvert par la famille", "Sans suivi",
           STATUT_MARQUEUR, STATUT_INJOIGNABLE, "Consigne : ne pas contacter"]


def par_id(ids, serie):
    serie = serie[~serie.index.duplicated()]
    return pd.Series(serie.reindex(ids.to_numpy()).to_numpy(), index=ids.index)


RE_3A = r"\b3 ?a\b|pilier 3|3e pilier|3eme pilier|troisieme pilier"
TYPES_TEXTE = ("TEXT", "VARCHAR", "")


def polices_vie_3a(conn):
    """Polices « Vie 3A ». Si Produit__c existe : Produit__c = « Vie 3A »
    (vérifié le 03.12 : 2 456 polices ; « 3A Bancaire » exclu). Sinon, repli :
    un champ texte parle du 3e pilier ET un champ texte contient « vie ».
    Renvoie (cpt, date de création ou de début), colonnes utilisées."""
    info = list(conn.execute("PRAGMA table_info(staging_contract)"))
    noms = [r[1] for r in info]
    if "Produit__c" in noms:
        date_col = next((c_ for c_ in ["CreatedDate", "StartDate__c"] if c_ in noms), None)
        df = pd.read_sql("SELECT Account__c AS cpt, Produit__c AS p"
                         + (f", {date_col} AS d" if date_col else "")
                         + " FROM staging_contract WHERE Account__c IS NOT NULL", conn)
        garde = df["p"].map(norm) == "vie 3a"
        out = df.loc[garde, ["cpt"]].assign(d=jour(df.loc[garde, "d"]) if date_col else pd.NaT)
        return out, ["Produit__c = Vie 3A"]
    texte = [r[1] for r in info if (r[2] or "").upper() in TYPES_TEXTE
             and r[1] not in ("Id", "Account__c") and not r[1].endswith("Id")]
    date_col = next((c_ for c_ in ["CreatedDate", "StartDate__c"] if c_ in [r[1] for r in info]),
                    None)
    df = pd.read_sql("SELECT Account__c AS cpt" + (f", {date_col} AS d" if date_col else "")
                     + "".join(f', "{c_}"' for c_ in texte)
                     + " FROM staging_contract WHERE Account__c IS NOT NULL", conn)
    n = df[texte].fillna("").astype(str).apply(lambda s_: s_.map(norm))
    m3a = n.apply(lambda s_: s_.str.contains(RE_3A, regex=True))
    vie = n.apply(lambda s_: s_.str.contains(r"\bvie\b", regex=True)).any(axis=1)
    garde = m3a.any(axis=1) & vie
    cols = [c_ for c_ in texte if m3a.loc[garde, c_].any()]
    out = df.loc[garde, ["cpt"]].assign(d=jour(df.loc[garde, "d"]) if date_col else pd.NaT)
    return out, cols


def lots(df):
    df = df.reset_index(drop=True)
    return [("lot1_1", df.iloc[:1]), ("lot2_10", df.iloc[1:11]), ("lot3_reste", df.iloc[11:])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("qualification")
    ap.add_argument("--rattacher", type=int, metavar="N",
                    help="prépare les fichiers TaskRelation (N = nombre attendu)")
    ap.add_argument("--deja", nargs="+", metavar="SUCCESS.csv",
                    help="fichiers success Data Loader de rattachements déjà chargés : "
                         "ces liens (TaskId, RelationId) sont exclus")
    ap.add_argument("--lamal", type=int, metavar="N",
                    help="prépare le report des échéances LAMal en retard (N = nombre attendu)")
    args = ap.parse_args()

    x = pd.read_excel(args.qualification, sheet_name=ONGLETS, dtype={"Id": str})
    c = pd.concat([x[o] for o in ONGLETS if len(x[o])], ignore_index=True)
    for col in CONTACTS:
        c[col] = pd.to_datetime(c[col], errors="coerce") if col in c else pd.NaT
    ids = set(c["Id"])
    auj = pd.Timestamp(date.today())
    print(f"Clients actifs suivis : {len(c)} (confirmés {len(x['confirmes'])}, "
          f"probables {len(x['probables'])})")

    conn = sqlite3.connect(RACINE / config.DB)
    presentes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    t = lire_activites(conn, "staging_task", ["Id", "Subject", "ActivityDate", "IsClosed",
                                              "OwnerId", "CompletedDateTime"])
    e = lire_activites(conn, "staging_event", ["ActivityDate", "Subject"]) \
        if "staging_event" in presentes else pd.DataFrame(columns=["AccountId", "ActivityDate"])
    a = pd.read_sql("""SELECT Id, LastName, IsPersonAccount, PersonBirthdate,
                    Societe_traitante__c AS societe,
                    COALESCE(NULLIF(TRIM(PersonMailingPostalCode), ''), BillingPostalCode) AS npa,
                    COALESCE(NULLIF(TRIM(PersonMailingStreet), ''), BillingStreet) AS rue
                    FROM staging_account""", conn).set_index("Id")
    users = pd.read_sql("SELECT Id, Name FROM staging_user", conn).set_index("Id")["Name"]
    pol = pd.read_sql("SELECT Account__c AS cpt, EndDate__c, Date_de_resiliation__c "
                      "FROM staging_contract WHERE Account__c IS NOT NULL", conn)
    vie3a, cols_3a = polices_vie_3a(conn)
    o = pd.read_sql("SELECT AccountId, StageName, CloseDate FROM staging_opportunity", conn) \
        if "staging_opportunity" in presentes else pd.DataFrame(
            columns=["AccountId", "StageName", "CloseDate"])
    q_cols = {r[1] for r in conn.execute("PRAGMA table_info(staging_quote)")}
    dv = pd.read_sql("SELECT AccountId, Status" + (", CreatedDate" if "CreatedDate" in q_cols
                                                   else "") + " FROM staging_quote", conn) \
        if "staging_quote" in presentes else pd.DataFrame(columns=["AccountId", "Status"])
    liens = pd.read_sql("""SELECT Primary_Account__c AS x, Secondary_Account__c AS y,
                           Main_Relation__c AS rel FROM staging_accountpartner
                           WHERE Primary_Account__c IS NOT NULL
                             AND Secondary_Account__c IS NOT NULL""", conn)
    ct_cols = {r[1] for r in conn.execute("PRAGMA table_info(staging_contact)")}
    ct = pd.read_sql("SELECT Id, AccountId" + (", IsPersonAccount" if "IsPersonAccount"
                                               in ct_cols else "")
                     + " FROM staging_contact WHERE AccountId IS NOT NULL", conn)
    conn.close()

    # ── Échéances ouvertes (mêmes règles que la qualification)
    ouv = t[~vrai(t["IsClosed"])].copy()
    ouv_tout = ouv.copy()
    ouv["_d"] = jour(ouv["ActivityDate"])
    npc = set(ouv.loc[(ouv["_d"].dt.year >= ANNEE_MARQUEUR)
                      & ouv["Subject"].map(norm).str.contains(r"ne pas contacter", na=False),
                      "AccountId"])
    # tout autre marqueur 2090+ ouvert : sans doute un client à ne pas contacter
    # mal statué → fait descendre la priorité (règle du 02.12)
    marqueur = set(ouv.loc[ouv["_d"].dt.year >= ANNEE_MARQUEUR, "AccountId"]) - npc
    objets_m = ouv[(ouv["_d"].dt.year >= ANNEE_MARQUEUR) & ouv["AccountId"].isin(marqueur)] \
        .groupby("AccountId")["Subject"].agg(lambda s_: " | ".join(sorted(set(s_.dropna()))))
    c["objets_marqueurs"] = par_id(c["Id"], objets_m)
    # Règle du 03.12 : les CONTRÔLES comptent comme échéances (un contrôle =
    # un contact avec le client, après lequel le collaborateur pose le suivi
    # suivant). Avant : exclus, ce qui classait « Sans suivi » des clients
    # qui avaient pourtant un contrôle en retard.
    ouv = ouv[ouv["_d"].notna() & (ouv["_d"].dt.year < ANNEE_MARQUEUR)
              & (ouv["_d"] <= auj + pd.DateOffset(years=ANS_SUIVI))]
    futur = ouv[ouv["_d"] >= auj].sort_values("_d")
    retard = ouv[ouv["_d"] < auj].sort_values("_d")
    e = e.assign(_d=jour(e["ActivityDate"]))
    rdv = e[(e["_d"] >= auj)].sort_values("_d")

    prochaine_t = futur.drop_duplicates("AccountId").set_index("AccountId")
    prochain_rdv = rdv.drop_duplicates("AccountId").set_index("AccountId")["_d"]
    c["prochaine_tache"] = par_id(c["Id"], prochaine_t["_d"])
    c["objet_prochaine_tache"] = par_id(c["Id"], prochaine_t["Subject"])
    c["proprietaire_prochaine_tache"] = par_id(c["Id"], prochaine_t["OwnerId"]).map(users)
    c["prochain_rendez_vous"] = par_id(c["Id"], prochain_rdv)
    c["nb_echeances_en_retard"] = par_id(c["Id"], retard.groupby("AccountId").size()) \
        .fillna(0).astype(int)
    r1 = retard.drop_duplicates("AccountId").set_index("AccountId")
    c["plus_ancien_retard"] = par_id(c["Id"], r1["_d"])
    c["objet_plus_ancien_retard"] = par_id(c["Id"], r1["Subject"])
    c["jours_de_retard"] = (auj - c["plus_ancien_retard"]).dt.days
    # tâche à redater (planifier_suivis.py) : la PLUS RÉCENTE des échéances
    # en retard du client — c'est en général le suivi en cours
    r_der = retard.drop_duplicates("AccountId", keep="last").set_index("AccountId")
    c["tache_a_redater"] = par_id(c["Id"], r_der["Id"])

    planifie = c["prochaine_tache"].notna() | c["prochain_rendez_vous"].notna()
    en_retard = ~planifie & c["plus_ancien_retard"].notna()
    c["statut_suivi"] = "Sans suivi"
    c.loc[en_retard, "statut_suivi"] = "En retard"
    c.loc[planifie, "statut_suivi"] = "Planifié"
    c.loc[c["Id"].isin(npc), "statut_suivi"] = "Consigne : ne pas contacter"

    # ── Famille : pour les « Sans suivi », un membre a-t-il une échéance à venir ?
    fam = liens[liens["rel"].map(norm).str.contains(MOTS_FAMILLE, regex=True)]
    paires = pd.concat([fam.rename(columns={"x": "moi", "y": "autre"})[["moi", "autre"]],
                        fam.rename(columns={"y": "moi", "x": "autre"})[["moi", "autre"]]]) \
        .assign(lien="lien familial")
    cle = a["LastName"].map(norm) + "|" + a["npa"].map(norm) + "|" + a["rue"].map(norm)
    ok = (a["LastName"].map(norm) != "") & (a["npa"].map(norm) != "") & (a["rue"].map(norm) != "")
    foyer = pd.DataFrame({"autre": cle[ok].index, "_c": cle[ok].to_numpy()})
    sans = c.loc[c["statut_suivi"] == "Sans suivi", "Id"]
    moi = pd.DataFrame({"moi": sans, "_c": sans.map(cle.where(ok))}).dropna()
    paires = pd.concat([paires, moi.merge(foyer, on="_c")[["moi", "autre"]]
                        .assign(lien="même foyer")])
    paires = paires[(paires["moi"] != paires["autre"]) & paires["moi"].isin(set(sans))]
    # Règle du 30.11 : la famille est TOUJOURS liée. Échéance à venir d'un
    # membre → « Couvert par la famille » ; sinon son échéance en retard →
    # le client est « En retard » (via la famille). Dans les deux cas, il
    # est rattaché à cette tâche.
    taches_fam = pd.concat([futur.assign(_rang=0), retard.assign(_rang=1)])
    cand = paires.merge(taches_fam[["AccountId", "Id", "_d", "Subject", "_rang"]]
                        .rename(columns={"AccountId": "autre", "Id": "TaskId"}), on="autre")
    # à venir : la plus proche ; en retard : la plus RÉCENTE (même tâche que
    # celle que le membre de la famille redatera lui-même)
    cand["_ord"] = cand["_d"].where(cand["_rang"] == 0, pd.Timestamp("2200-01-01")
                                    - (cand["_d"] - pd.Timestamp("1900-01-01")))
    cand = cand.sort_values(["_rang", "_ord"]).drop_duplicates("moi").set_index("moi")
    lie = c["Id"].isin(cand.index) & (c["statut_suivi"] == "Sans suivi")
    rang = par_id(c["Id"], cand["_rang"])
    couvert = lie & (rang == 0)
    via_retard = lie & (rang == 1)
    c.loc[couvert, "statut_suivi"] = "Couvert par la famille"
    c.loc[via_retard, "statut_suivi"] = "En retard"
    c.loc[via_retard, "plus_ancien_retard"] = par_id(c["Id"], cand["_d"])[via_retard]
    c.loc[via_retard, "objet_plus_ancien_retard"] = \
        "(famille) " + par_id(c["Id"], cand["Subject"])[via_retard].astype(str)
    c.loc[via_retard, "tache_a_redater"] = par_id(c["Id"], cand["TaskId"])[via_retard]
    c["jours_de_retard"] = (auj - c["plus_ancien_retard"]).dt.days
    c["famille_compte_Id"] = par_id(c["Id"], cand["autre"])
    c["famille_lien"] = par_id(c["Id"], cand["lien"])
    c["famille_TaskId"] = par_id(c["Id"], cand["TaskId"])
    c["famille_echeance"] = par_id(c["Id"], cand["_d"])
    c["famille_objet"] = par_id(c["Id"], cand["Subject"])
    # contact personne du client (RelationId du rattachement)
    if "IsPersonAccount" in ct.columns:
        ct = ct[vrai(ct["IsPersonAccount"])]
    unique = ct.groupby("AccountId")["Id"].agg(lambda s: s.iloc[0] if len(s) == 1 else None)
    c["contact_personne_Id"] = par_id(c["Id"], unique)

    # ── Signaux de priorité
    pol["fin"] = jour(pol["EndDate__c"])
    pol["resil"] = jour(pol["Date_de_resiliation__c"])
    pp = pol[pol["cpt"].isin(ids)]
    resil = pp[pp["resil"] >= auj - pd.Timedelta(days=JOURS_RESILIATION)]
    fin90 = pp[(pp["fin"] >= auj) & (pp["fin"] <= auj + pd.Timedelta(days=JOURS_ECHEANCE_POLICE))]
    c["resiliation_annoncee"] = par_id(c["Id"], resil.groupby("cpt")["resil"].max())
    c["polices_fin_90j"] = par_id(c["Id"], fin90.groupby("cpt").size()).fillna(0).astype(int)
    oo = o[o["AccountId"].isin(ids)].assign(i=o["StageName"].map(issue))
    oo = oo[oo["i"] == "ouvert"].assign(_c=jour(oo["CloseDate"]))
    dd = dv[dv["AccountId"].isin(ids)].assign(i=dv["Status"].map(issue))
    dd = dd[dd["i"] == "ouvert"]
    # Opportunité « oubliée » : encore ouverte, mais date de clôture prévue
    # dépassée de plus de MOIS_OUBLIEE mois → pas une affaire en cours, une
    # fiche à clôturer (règle du 30.11). Idem devis ouvert créé il y a plus
    # de 12 mois.
    limite = auj - pd.DateOffset(months=MOIS_OUBLIEE)
    oubliee = oo["_c"] < limite
    vivante = oo[~oubliee]
    if "CreatedDate" in dd.columns:
        d_vieux = jour(dd["CreatedDate"]) < auj - pd.DateOffset(months=12)
    else:
        d_vieux = pd.Series(False, index=dd.index)
    c["opportunites_ouvertes"] = par_id(c["Id"], vivante.groupby("AccountId").size()) \
        .fillna(0).astype(int)
    c["opportunites_cloture_depassee"] = par_id(
        c["Id"], vivante[vivante["_c"] < auj].groupby("AccountId").size()).fillna(0).astype(int)
    c["opportunites_oubliees"] = par_id(c["Id"], oo[oubliee].groupby("AccountId").size()) \
        .fillna(0).astype(int)
    c["devis_ouverts"] = par_id(c["Id"], dd[~d_vieux].groupby("AccountId").size()) \
        .fillna(0).astype(int)
    c["devis_oublies"] = par_id(c["Id"], dd[d_vieux].groupby("AccountId").size()) \
        .fillna(0).astype(int)
    c["dernier_contact"] = c[CONTACTS].max(axis=1)
    avec = c[CONTACTS].notna().any(axis=1)
    c["type_dernier_contact"] = ""
    c.loc[avec, "type_dernier_contact"] = c.loc[avec, CONTACTS].idxmax(axis=1)
    c["mois_sans_contact"] = ((auj - c["dernier_contact"]).dt.days / 30.44).round(1)

    # ── Score
    P = POIDS
    affaire = (c["opportunites_ouvertes"] + c["devis_ouverts"]) > 0
    societe = par_id(c["Id"], a["societe"]).map(norm)
    dep = c["departement"].map(norm)
    # Med = département contenant « med » SANS « priv » (convention du 25.11 :
    # Alpha Med, Alpha Med Pro ; « Alpha Privé-Med » compte comme Privé)
    est_med = dep.str.contains(r"\bmed\b", regex=True) & ~dep.str.contains("priv")
    naiss = jour(par_id(c["Id"], a["PersonBirthdate"]))
    age = (auj - naiss).dt.days / 365.25
    comp = {
        "affaire en cours": affaire * P["affaire"],
        "affaire en retard": (c["opportunites_cloture_depassee"] > 0) * P["affaire_retard"],
        "opportunité / devis oublié": ((c["opportunites_oubliees"] + c["devis_oublies"]) > 0)
        * P["oubliee"],
        "résiliation annoncée": c["resiliation_annoncee"].notna() * P["resiliation"],
        "police à échéance < 90 j": (c["polices_fin_90j"] > 0) * P["fin_police"],
        "client confirmé": (c["nb_polices_actives"].fillna(0) > 0) * P["confirme"],
        "polices actives": c["nb_polices_actives"].fillna(0).clip(upper=P["max_polices"])
        * P["par_police"],
        "sans contact > 24 mois": (c["mois_sans_contact"].isna()
                                   | (c["mois_sans_contact"] > 24)) * P["contact_24"],
        "sans contact 12-24 mois": c["mois_sans_contact"].between(12, 24, inclusive="right")
        * P["contact_12"],
        "sans contact 6-12 mois": c["mois_sans_contact"].between(6, 12, inclusive="right")
        * P["contact_6"],
        "retard > 1 an": (c["jours_de_retard"] > 365) * P["retard_1an"],
        "contact < 3 mois": (c["mois_sans_contact"] <= 3) * P["contact_3"],
        "contact 3-6 mois": c["mois_sans_contact"].between(3, 6, inclusive="right")
        * P["contact_3_6"],
        "marqueur 2090+ (statut à vérifier)": c["Id"].isin(marqueur) * P["marqueur"],
        "Alpha": (societe == "alpha") * P["alpha"],
        "Beta": (societe == "beta") * P["beta"],
        "Med / Med Pro": est_med * P["med"],
        "Privé ou autre département": ~est_med * P["non_med"],
        "sans contact > 1 an": (c["mois_sans_contact"].isna() | (c["mois_sans_contact"] > 12))
        * P["contact_1an"],
        "Vie 3A créée < 3 ans": c["Id"].isin(set(vie3a.loc[
            vie3a["d"] >= auj - pd.DateOffset(years=ANS_3A_RECENTE), "cpt"])) * P["vie3a_recente"],
        "Med < 35 ans sans 3A": (est_med & (age < AGE_JEUNE) & ~c["Id"].isin(set(vie3a["cpt"])))
        * P["med_jeune_sans_3a"],
    }
    comp = pd.DataFrame(comp).astype(int)
    # plafond de 100 sur les points positifs, PUIS les retraits : un retrait
    # n'est jamais « absorbé » par le plafond
    # plus de plafond à 100 depuis la règle Med (+100) : le score continue
    # d'ordonner les clients à l'intérieur de la P1
    c["score"] = comp.sum(axis=1).clip(lower=0)
    c["motifs"] = comp.apply(lambda r: " · ".join(f"{k} {v:+d}" for k, v in r.items() if v),
                             axis=1)
    c["priorite"] = "P3"
    c.loc[c["score"] >= SEUIL_P2, "priorite"] = "P2"
    # affaire / résiliation → toujours P1, SAUF contact réel < 3 mois (on s'en
    # occupe déjà) ou marqueur 2090+ (client probablement à ne pas contacter)
    force = (affaire | c["resiliation_annoncee"].notna()) \
        & ~(c["mois_sans_contact"] <= MOIS_CONTACT_RECENT) & ~c["Id"].isin(marqueur)
    c.loc[(c["score"] >= SEUIL_P1) | force, "priorite"] = "P1"
    # Med / Med Pro → P1 direct (règle du 02.12), sauf marqueur 2090+
    c.loc[est_med & ~c["Id"].isin(marqueur), "priorite"] = "P1"
    # règle du 03.12 : marqueur 2090+ → hors liste à appeler, statut à vérifier
    c.loc[c["Id"].isin(marqueur) & c["statut_suivi"].isin(["En retard", "Sans suivi"]),
          "statut_suivi"] = STATUT_MARQUEUR
    # règle du 03.12 : INJOIGNABLE = au moins TOURS_NR NR5 terminés depuis le
    # dernier contact réel (un NR5 suivi d'un nouveau NR1 = 2e tour, toléré ;
    # pas un 3e). Hors liste à appeler, même si un 3e tour est planifié.
    fermees = t[vrai(t["IsClosed"]) & t["AccountId"].isin(ids)].copy()
    if len(fermees):
        masse_, _ = clotures_en_masse(fermees)
        fermees = fermees[~masse_]
    nr5 = fermees[fermees["Subject"].map(norm).str.contains(r"\bnr ?5\b", regex=True, na=False)]
    nr5 = nr5.assign(_f=jour(nr5["CompletedDateTime"]))
    nr5 = nr5.drop_duplicates(["AccountId", "Id"])
    nr5["_dc"] = nr5["AccountId"].map(c.set_index("Id")["dernier_contact"])
    nr5 = nr5[nr5["_dc"].isna() | (nr5["_f"] > nr5["_dc"])]
    c["nr5_depuis_dernier_contact"] = par_id(c["Id"], nr5.groupby("AccountId").size()) \
        .fillna(0).astype(int)
    nr_ouverts = ouv_tout[ouv_tout["Subject"].map(norm).str.contains(RE_NR, regex=True,
                                                                       na=False)]
    c["nr_en_cours"] = c["Id"].isin(set(nr_ouverts["AccountId"]))
    injoignable = (c["nr5_depuis_dernier_contact"] >= TOURS_NR) & ~c["statut_suivi"].isin(
        [STATUT_MARQUEUR, "Consigne : ne pas contacter"])
    c.loc[injoignable, "statut_suivi"] = STATUT_INJOIGNABLE
    c.loc[c["statut_suivi"].isin(["Planifié", "Couvert par la famille", STATUT_MARQUEUR,
                                  STATUT_INJOIGNABLE, "Consigne : ne pas contacter"]),
          "priorite"] = "—"

    # ── Campagne du 03.12 : échéances LAMal en retard → même jour, un an plus
    # tard (et encore +1 an tant que la date reste passée : toujours dans le
    # futur). Tous les clients suivis, sauf consigne « ne pas contacter ».
    def annee_suivante(d):
        n = d
        while n <= auj:
            n = n + pd.DateOffset(years=1)       # 29.02 → 28.02 si besoin
        return n
    lam = t[~vrai(t["IsClosed"]) & t["AccountId"].isin(ids)].copy()
    lam["_d"] = jour(lam["ActivityDate"])
    lam = lam[lam["Subject"].map(norm).str.contains(r"\blamal\b", regex=True, na=False)
              & (lam["_d"] < auj) & (lam["_d"].dt.year < ANNEE_MARQUEUR)]
    statut_de = c.set_index("Id")["statut_suivi"]
    lam = lam[lam["AccountId"].map(statut_de) != "Consigne : ne pas contacter"]
    lam = lam.drop_duplicates("Id")      # une tâche liée à 2 clients (WhoId) : une fois
    lam["nouvelle_echeance"] = lam["_d"].map(annee_suivante)
    lam["ans_ajoutes"] = lam["nouvelle_echeance"].dt.year - lam["_d"].dt.year
    lamal = pd.DataFrame({
        "compte_Id": lam["AccountId"], "Name": lam["AccountId"].map(c.set_index("Id")["Name"]),
        "departement": lam["AccountId"].map(c.set_index("Id")["departement"]),
        "statut_suivi": lam["AccountId"].map(statut_de),
        "TaskId": lam["Id"], "objet": lam["Subject"], "echeance_actuelle": lam["_d"],
        "nouvelle_echeance": lam["nouvelle_echeance"], "ans_ajoutes": lam["ans_ajoutes"],
        "proprietaire": lam["OwnerId"].map(users)}).sort_values(["Name", "echeance_actuelle"])
    lamal["autres_lamal_du_client"] = lamal.groupby("compte_Id")["TaskId"].transform("size") - 1

    # ── Sorties
    cols = ["Id", "Name", "conseiller", "departement", "classe", "statut_suivi", "priorite",
            "score", "motifs", "dernier_contact", "type_dernier_contact", "mois_sans_contact",
            "plus_ancien_retard", "jours_de_retard", "objet_plus_ancien_retard",
            "nb_echeances_en_retard", "prochaine_tache", "objet_prochaine_tache",
            "proprietaire_prochaine_tache", "prochain_rendez_vous", "nb_polices_actives",
            "opportunites_ouvertes", "opportunites_cloture_depassee", "devis_ouverts",
            "opportunites_oubliees", "devis_oublies",
            "resiliation_annoncee", "polices_fin_90j", "famille_lien", "famille_echeance",
            "tache_a_redater"]
    cols_fam = ["Id", "Name", "conseiller", "classe", "famille_lien", "famille_compte_Id",
                "famille_echeance", "famille_objet", "famille_TaskId", "contact_personne_Id"]
    ordre_p = {"P1": 0, "P2": 1, "P3": 2, "—": 3}
    a_traiter = c[c["statut_suivi"].isin(["En retard", "Sans suivi"])] \
        .assign(_p=lambda d: d["priorite"].map(ordre_p)) \
        .sort_values(["_p", "score", "dernier_contact"], ascending=[True, False, True],
                     na_position="first")
    h = f"{datetime.now():%Y%m%d_%H%M}"
    sortie = RACINE / "reports" / f"suivi_clients_{h}.xlsx"
    lisez = [l.rstrip() for l in
             __doc__[__doc__.index("Population"):__doc__.index("Produit :")].splitlines()]
    synthese = pd.crosstab(c["statut_suivi"], c["priorite"], margins=True, margins_name="TOTAL") \
        .reindex(STATUTS + ["TOTAL"]).fillna(0).astype(int)
    par_cons = pd.crosstab(a_traiter["conseiller"], a_traiter["priorite"], margins=True,
                           margins_name="TOTAL")

    def dates(df):
        df = df.copy()
        for k in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[k]):
                df[k] = df[k].dt.date
        return df

    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        pd.DataFrame({"Règles": lisez}).to_excel(w, sheet_name="lisez_moi", index=False)
        w.sheets["lisez_moi"].column_dimensions["A"].width = 100
        synthese.to_excel(w, sheet_name="synthese")
        par_cons.to_excel(w, sheet_name="synthese", startrow=len(synthese) + 3)
        for nom, df, cc in [("a_traiter", a_traiter, cols),
                            ("famille", c[lie], cols_fam + ["statut_suivi"]),
                            ("injoignables", c[c["statut_suivi"] == STATUT_INJOIGNABLE],
                             cols + ["nr5_depuis_dernier_contact", "nr_en_cours"]),
                            ("marqueurs", c[c["statut_suivi"] == STATUT_MARQUEUR],
                             cols + ["objets_marqueurs"]),
                            ("planifies", c[c["statut_suivi"] == "Planifié"], cols),
                            ("lamal_en_retard", lamal, list(lamal.columns))]:
            dates(df[cc]).to_excel(w, sheet_name=nom, index=False)
            w.sheets[nom].freeze_panes = "C2"
            w.sheets[nom].auto_filter.ref = w.sheets[nom].dimensions

    # Tableau : sans nom de client
    modele = RACINE / "reports" / "modele"
    modele.mkdir(parents=True, exist_ok=True)
    tab = dates(c[[k for k in cols if k not in ("Name", "objet_plus_ancien_retard",
                                                "objet_prochaine_tache")]])
    tab.insert(0, "date_mesure", date.today())
    # Excel plutôt que CSV : Tableau lit les types tels quels (pas de souci
    # de séparateur, de décimales ni d'encodage sous Windows en français).
    tab.to_excel(modele / "suivi_clients.xlsx", sheet_name="suivi", index=False)
    # même contenu en CSV (virgule, UTF-8) pour un classeur déjà branché dessus
    tab.to_csv(modele / "suivi_clients.csv", index=False, encoding="utf-8-sig")
    hist_f = modele / "historique_suivi.xlsx"
    point = c.groupby(["statut_suivi", "priorite", "departement"], dropna=False).size() \
        .rename("clients").reset_index()
    point["departement"] = point["departement"].fillna("(vide)").replace("", "(vide)")
    point.insert(0, "date_mesure", pd.Timestamp(date.today()))
    ancien = None
    if hist_f.exists():
        ancien = pd.read_excel(hist_f, sheet_name="historique")
    elif (modele / "historique_suivi.csv").exists():      # reprise du CSV
        ancien = pd.read_csv(modele / "historique_suivi.csv")
    if ancien is not None and len(ancien):
        ancien["date_mesure"] = pd.to_datetime(ancien["date_mesure"], errors="coerce")
        ancien = ancien[ancien["date_mesure"] != pd.Timestamp(date.today())]
        # rejouer le même jour vide « ancien » : on ne concatène pas un tableau
        # vide (FutureWarning de pandas sur les colonnes tout-NA)
        if len(ancien):
            point = pd.concat([ancien, point], ignore_index=True)
    point["clients"] = pd.to_numeric(point["clients"], errors="coerce").fillna(0).astype(int)
    point["date_mesure"] = point["date_mesure"].dt.date
    point.to_excel(hist_f, sheet_name="historique", index=False)
    point.to_csv(modele / "historique_suivi.csv", index=False, encoding="utf-8-sig")

    # ── Console : comptages seulement
    print("\nStatut de suivi × priorité :")
    print(synthese.to_string())
    pr = a_traiter["priorite"].value_counts()
    print(f"\nÀ traiter (en retard + sans suivi) : {len(a_traiter)} — P1 {pr.get('P1', 0)}, "
          f"P2 {pr.get('P2', 0)}, P3 {pr.get('P3', 0)}")
    print(f"Polices Vie 3A trouvées : {len(vie3a)} sur {vie3a['cpt'].nunique()} comptes "
          f"(colonnes : {', '.join(cols_3a) or 'aucune'}) — à vérifier")
    print("Signaux parmi eux : " + ", ".join(
        f"{k} {int((comp.loc[a_traiter.index, k] != 0).sum())}" for k in comp.columns))
    inj_ = c["statut_suivi"] == STATUT_INJOIGNABLE
    print(f"Injoignables ({TOURS_NR} tours de NR ou plus depuis le dernier contact, hors liste "
          f"à appeler) : {int(inj_.sum())} ; dont un nouveau tour NR en cours : "
          f"{int((inj_ & c['nr_en_cours']).sum())}")
    print(f"Liés à une tâche de la famille : {int(lie.sum())} — échéance à venir (couverts) "
          f"{int(couvert.sum())}, en retard (classés En retard) {int(via_retard.sum())} ; "
          f"lien familial {int((c.loc[lie, 'famille_lien'] == 'lien familial').sum())}, même "
          f"foyer {int((c.loc[lie, 'famille_lien'] == 'même foyer').sum())} ; contact personne "
          f"trouvé : {int(c.loc[lie, 'contact_personne_Id'].notna().sum())}")
    deja = set()
    for f_ in args.deja or []:
        d_ = pd.read_csv(f_, dtype=str)
        d_.columns = [k.strip().upper() for k in d_.columns]
        if {"TASKID", "RELATIONID"} <= set(d_.columns):
            deja |= set(zip(d_["TASKID"].str[:15], d_["RELATIONID"].str[:15]))
    paire = pd.Series(list(zip(c["famille_TaskId"].astype(str).str[:15],
                               c["contact_personne_Id"].astype(str).str[:15])), index=c.index)
    deja_lie = paire.isin(deja)
    n_ratt = int((lie & c["contact_personne_Id"].notna()
                  & ~c["statut_suivi"].isin([STATUT_MARQUEUR, STATUT_INJOIGNABLE])
                  & ~deja_lie).sum())
    if deja:
        print(f"Liens déjà chargés (fichiers --deja) : {len(deja)} ; exclus : "
              f"{int((lie & deja_lie).sum())}")
    print(f"→ Rattachements prêts (contact personne trouvé, hors statut à vérifier) : {n_ratt}"
          f"  ← nombre à passer à --rattacher")

    print(f"\nÉchéances LAMal en retard : {len(lamal)} tâches sur {lamal['compte_Id'].nunique()} "
          f"clients (onglet lamal_en_retard) ; report d'un an : "
          f"{int((lamal['ans_ajoutes'] == 1).sum())}, de 2 ans ou plus (encore passée après "
          f"+1 an) : {int((lamal['ans_ajoutes'] >= 2).sum())} ; clients avec plusieurs LAMal "
          f"en retard : {int(lamal.loc[lamal['autres_lamal_du_client'] > 0, 'compte_Id'].nunique())}")
    if args.lamal is not None:
        if len(lamal) != args.lamal:
            print(f"✖ REPORT LAMAL NON PRODUIT : {len(lamal)} tâches, {args.lamal} attendues")
            return 1
        (RACINE / "backups").mkdir(exist_ok=True)
        rb = RACINE / "backups" / f"rollback_lamal_{h}.csv"
        pd.DataFrame({"Id": lamal["TaskId"],
                      "ActivityDate": lamal["echeance_actuelle"].dt.strftime("%Y-%m-%d")}) \
            .to_csv(rb, index=False, encoding="utf-8")
        dossier = RACINE / "reports" / "imports" / f"report_lamal_{h}"
        dossier.mkdir(parents=True, exist_ok=True)
        up = pd.DataFrame({"Id": lamal["TaskId"],
                           "ActivityDate": lamal["nouvelle_echeance"].dt.strftime("%Y-%m-%d")})
        for nom, part in lots(up):
            part.to_csv(dossier / f"lamal_{nom}.csv", index=False, encoding="utf-8")
            print(f"lamal {len(part):>5} lignes : {dossier / ('lamal_' + nom + '.csv')}")
        print(f"Retour arrière (écrit avant chargement) : {rb}")
        print("Data Loader : UPDATE sur Task (Id, ActivityDate). Lots 1 → 10 → reste. "
              "Campagne en masse : validation de la direction.")

    if args.rattacher is not None:
        r = c[lie & c["contact_personne_Id"].notna()
              & ~c["statut_suivi"].isin([STATUT_MARQUEUR, STATUT_INJOIGNABLE]) & ~deja_lie]
        if len(r) != args.rattacher:
            print(f"\n✖ RATTACHEMENT NON PRODUIT : {len(r)} rattachements, "
                  f"{args.rattacher} attendus")
            return 1
        dossier = RACINE / "reports" / "imports" / f"rattachement_famille_{h}"
        dossier.mkdir(parents=True, exist_ok=True)
        tr = pd.DataFrame({"TaskId": r["famille_TaskId"].to_numpy(),
                           "RelationId": r["contact_personne_Id"].to_numpy()})
        for nom, part in lots(tr):
            part.to_csv(dossier / f"taskrelation_{nom}.csv", index=False, encoding="utf-8")
            print(f"taskrelation {len(part):>4} lignes : {dossier / ('taskrelation_' + nom + '.csv')}")
        print("Data Loader : INSERT sur TaskRelation (TaskId, RelationId). Retour arrière : "
              "DELETE des Id du fichier success. Validation de la direction exigée.")

    print(f"\n→ {sortie}  (noms de clients : hors Git, jamais transmis)")
    print(f"→ {modele / 'suivi_clients.xlsx'} et historique_suivi.xlsx, + les mêmes en .csv "
          f"(sans nom) pour Tableau")
    print(f"Données du {date.today():%d.%m.%Y}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())