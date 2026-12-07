"""
qualifier_comptes_actifs.py — Les comptes « Actif » le sont-ils vraiment ?
Rassemble, pour chaque compte Actif réel, toutes les preuves d'activité et
propose une classe. LECTURE SEULE : lit courtage.db (pipeline du jour),
écrit un fichier Excel de revue. Rien n'est modifié.

    python scripts/qualifier_comptes_actifs.py

Preuves lues (dernière date de chaque) :
  polices        police active (dim_client.nb_polices_actives), dernier
                 début, dernière fin ou résiliation passée
  tâches         dernière tâche TERMINÉE (archivées comprises), hors
                 marqueurs 2090+ et hors clôtures en masse : jours de
                 campagne connus, ou rafales de 20 tâches et plus
                 fermées dans la même minute (règle du 26.11)
  (une tâche qui trace un appel SANS RÉPONSE — « outbound unanswered »,
   NR1…NR5, « sans réponse », « répondeur » — ne compte pas : règle du 03.12 ;
   SAUF un NR suivi, dans les 2 jours, d'une nouvelle échéance ou d'un
   entretien qui n'est pas une non-réponse : l'appel a abouti)
  événements     dernier rendez-vous passé
  e-mails        dernier e-mail envoyé ou reçu (EmailMessage), hors envois
                 en masse (20 sortants ou plus dans la même minute)
  opportunités   dernière création ou date de clôture passée
  devis          dernier devis
  dossier client dernière modification du dossier OneDrive rapproché
  compte         date de création, SAUF pour les comptes importés (mois
                 de plus de 1 000 créations) ; Lead d'origine
Signaux directs : Decede__pc ; date de naissance (mineur) ; mots-clés de
sortie dans Notes_complementaires__c et dans les objets des tâches.

Classes, dans cet ordre de priorité (une seule par compte) :
  0 Fiche de test       Departement__pc ou Departement_ac__c = « test » (sans
                        tenir compte des majuscules) : hors qualification,
                        hors paquet « à statuer » (onglet fiches_test)
  1 Décédé              case Décédé cochée
  2 Mineur              moins de 18 ans → Ne_pas_contacter + lien parent
  3 Actif confirmé      au moins une police active
  4 Indice de sortie    mot-clé de sortie, sans police active, et aucun
                        contact réel APRÈS la tâche qui le porte (un
                        indice des notes, non daté, compte toujours)
  5 Actif probable      dernière preuve < 24 mois, OU suivi ouvert sur le
                        compte OU sur un membre de sa famille (lien familial
                        ou même nom + adresse) : échéance
                        dans les 5 ans ou EN RETARD (hors contrôles et
                        marqueurs)
  5b Récent sans activité compte créé < 24 mois, et c'est sa SEULE preuve
  6 À vérifier          dernière preuve entre 24 et 36 mois
  7 Dormant             dernière preuve > 36 mois, ou aucune
Seuils dans les constantes ci-dessous.

Mineurs : parents CANDIDATS = compte personne majeur, au moins 16 ans de
plus, même nom de famille ET même NPA + rue. Lien déjà existant dans
AccountPartner signalé. À confirmer à la main.

Produit reports/qualification_actifs_<h>.xlsx (noms : hors Git, jamais
transmis) : synthese (classe × conseiller), un onglet par classe avec les
preuves et une colonne verdict, mineurs avec parents candidats.
Console : comptages seulement.
"""

import re
import sqlite3
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402

MOIS_PROBABLE = 24
MOIS_DORMANT = 36
# Suivi OUVERT : une échéance ouverte (hors contrôles et marqueurs) à venir
# dans ANS_SUIVI ans, ou en retard, prouve qu'on compte revoir le client —
# il n'est ni dormant ni à vérifier (règles du 25.11).
ANS_SUIVI = 5
MOTS_FAMILLE = (r"\b(?:enfant|enfants|fils|fille|parent|parents|mere|pere|maman|papa|"
                r"conjoint|conjointe|epoux|epouse|mari|femme|concubin|concubine|"
                r"partenaire|compagnon|compagne|frere|soeur|famille|grand)\b")
AGE_MAJORITE = 18
ECART_PARENT = 16
ANNEE_MARQUEUR = 2090
# Clôtures en masse : une tâche fermée en masse n'est pas un contact client.
#  · jours de campagne connus : toute tâche terminée ce jour-là est écartée ;
#  · ailleurs (règle du 26.11, v11) : une RAFALE = SEUIL_MINUTE tâches ou
#    plus fermées dans la MÊME minute (Data Loader, action de masse d'une
#    vue de liste). Personne ne ferme 20 tâches en une minute à la main.
#    Le volume du jour ne compte pas : une téléphoniste ferme 100 à 400
#    suivis par jour, un par un — c'est du vrai travail (constaté le 26.11 :
#    la règle « 100 par personne et par jour » écartait 25 000 tâches).
JOURS_CAMPAGNE = {"2026-10-22", "2026-11-09", "2026-11-11"}
SEUIL_MINUTE = 20
# Imports de comptes : un mois où plus de MIN_IMPORT comptes ont été créés
# est un import (constaté le 12.11 : 2023-09 = 3 732, mise en service ;
# 2025-05 = 2 624). La date de création d'un compte importé est la date
# de l'import, pas l'arrivée du client : ce n'est PAS une preuve.
MIN_IMPORT = 1000
MOTS_SORTIE = ["decede", "deces", "demenage", "parti a l etranger",
               "parti en", "quitte la suisse", "retour au pays",
               "ne plus contacter", "ne pas contacter", "plus client",
               "ancien client", "resilie tout", "a tout resilie",
               "chez un autre courtier", "autre courtier", "concurrent",
               "ne souhaite plus", "plus interesse"]

CLASSES = ["Fiche de test", "Décédé", "Mineur", "Actif confirmé", "Indice de sortie",
           "Actif probable", "Récent sans activité", "À vérifier", "Dormant"]
ONGLETS = {"Fiche de test": "fiches_test", "Décédé": "decedes", "Mineur": "mineurs",
           "Actif confirmé": "confirmes", "Indice de sortie": "indices_sortie",
           "Actif probable": "probables", "Récent sans activité": "recents_sans_activite",
           "À vérifier": "a_verifier",
           "Dormant": "dormants"}
A_STATUER = {"Dormant", "Récent sans activité", "À vérifier", "Indice de sortie"}


def norm(t):
    if not isinstance(t, str):
        return ""
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def vrai(serie):
    return serie.astype(str).str.strip().str.lower().isin(["1", "true", "1.0"])


def jour(serie):
    """Texte → date (jour), hors 1900-2100 → NaT. ISO (AAAA-MM-JJ) d'abord ;
    le reste (ex. 03.04.2025) est lu jour en premier, jamais à l'américaine."""
    s = serie.astype("string").str.strip().str[:10]
    d = pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
    reste = d.isna() & s.notna() & (s != "")
    if reste.any():
        d.loc[reste] = pd.to_datetime(s[reste], format="mixed", dayfirst=True,
                                      errors="coerce")
    return d.where((d.dt.year >= 1900) & (d.dt.year <= 2100))


def clotures_en_masse(fini):
    """fini : tâches fermées avec CompletedDateTime. Renvoie (masque des
    tâches à écarter, tableau par jour : tâches en rafale, minutes en rafale)."""
    ts = fini["CompletedDateTime"].astype("string").str.strip()
    j = ts.str[:10]
    m = ts.str[:16].where(ts.str.len() >= 16)          # AAAA-MM-JJTHH:MM
    # on compte les TÂCHES, pas les lignes : une tâche dupliquée pour le compte
    # de son contact (_via « contact lié ») ne compte qu'une fois
    orig = ~fini["_via"].str.startswith("contact lié") if "_via" in fini.columns \
        else pd.Series(True, index=fini.index)
    n = m.map(m[orig].value_counts()).fillna(0)
    rafale = (n >= SEUIL_MINUTE) & m.notna()
    masque = rafale | j.isin(JOURS_CAMPAGNE)
    detail = pd.DataFrame({"_j": j[rafale & orig], "_m": m[rafale & orig]}).groupby("_j").agg(
        taches=("_m", "size"), minutes=("_m", "nunique"))
    return masque.fillna(False).astype(bool), detail


def derniere(df, cle, col, aujourd_hui, passe_seulement=True):
    d = df.assign(_d=jour(df[col]))
    if passe_seulement:
        d = d[d["_d"] <= aujourd_hui]
    return d.dropna(subset=[cle, "_d"]).groupby(cle)["_d"].max()


# Une tâche ou un rendez-vous posé sur une police (Contract__c, objet
# personnalisé) n'a PAS d'AccountId : Salesforce ne le remplit que pour un
# compte, un contact ou un objet standard. Constaté le 30.11 (« Suivi
# Invest » sur la police) : on rattache via WhatId → police → Account__c
# (et opportunité / devis par sécurité).
PARENTS = [("staging_contract", "Account__c"), ("staging_opportunity", "AccountId"),
           ("staging_quote", "AccountId")]


def lire_activites(conn, table, colonnes):
    """Lit table (staging_task / staging_event) avec AccountId complété par
    l'objet lié (WhatId) quand il est vide. Colonne _via : compte / objet lié /
    contact lié.
    Règle du 03.12 : une activité dont le CONTACT (WhoId) appartient à un autre
    compte que AccountId (ex. tâche posée sur le compte d'un membre de la
    famille, client en contact) compte AUSSI pour ce compte : une ligne de plus,
    _via = « contact lié (WhoId) »."""
    cols_t = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    sel = list(dict.fromkeys(["AccountId"] + colonnes
                             + [c_ for c_ in ("WhatId", "WhoId") if c_ in cols_t]))
    df = pd.read_sql(f"SELECT {', '.join(sel)} FROM {table}", conn)
    df["_via"] = "compte"
    if "WhatId" in df.columns:
        parent = {}
        for tab, cle in PARENTS:
            cols_p = {r[1] for r in conn.execute(f"PRAGMA table_info({tab})")}
            if {"Id", cle} <= cols_p:
                m = pd.read_sql(f"SELECT Id, {cle} AS cpt FROM {tab} WHERE {cle} IS NOT NULL",
                                conn)
                parent.update(zip(m["Id"], m["cpt"]))
        vide = df["AccountId"].isna() | (df["AccountId"].astype(str).str.strip() == "")
        via = df["WhatId"].map(parent)
        ok = vide & via.notna()
        df.loc[ok, "AccountId"] = via[ok]
        df.loc[ok, "_via"] = "objet lié"
    cols_c = {r[1] for r in conn.execute("PRAGMA table_info(staging_contact)")}
    compte_du_contact = {}
    if {"Id", "AccountId"} <= cols_c:
        ct = pd.read_sql("SELECT Id, AccountId FROM staging_contact WHERE AccountId IS NOT NULL",
                         conn)
        compte_du_contact = dict(zip(ct["Id"], ct["AccountId"]))
    if "WhoId" in df.columns and compte_du_contact:
        cpt_contact = df["WhoId"].map(compte_du_contact)
        autre = cpt_contact.notna() & (cpt_contact != df["AccountId"])
        if autre.any():
            sup = df[autre].copy()
            sup["AccountId"] = cpt_contact[autre]
            sup["_via"] = "contact lié (WhoId)"
            df = pd.concat([df, sup], ignore_index=True)
    # Contacts AJOUTÉS à une tâche (activités partagées, TaskRelation, IsWhat
    # faux) : la tâche compte aussi pour leur compte — ex. rattachements
    # famille du 03.12. Seulement si TaskRelation est extrait.
    cols_tr = {r[1] for r in conn.execute("PRAGMA table_info(staging_taskrelation)")}
    if table == "staging_task" and "Id" in df.columns and compte_du_contact \
            and {"TaskId", "RelationId"} <= cols_tr:
        tr = pd.read_sql("SELECT TaskId, RelationId" + (", IsWhat" if "IsWhat" in cols_tr else "")
                         + " FROM staging_taskrelation", conn)
        if "IsWhat" in tr.columns:
            tr = tr[~vrai(tr["IsWhat"])]
        tr["cpt"] = tr["RelationId"].map(compte_du_contact)
        tr = tr.dropna(subset=["cpt"])
        base = df[df["_via"] != "contact lié (WhoId)"].drop_duplicates("Id")
        sup = base.merge(tr[["TaskId", "cpt"]], left_on="Id", right_on="TaskId")
        sup = sup[sup["cpt"] != sup["AccountId"]]
        deja = set(zip(df["Id"], df["AccountId"]))
        sup = sup[[(i, c_) not in deja for i, c_ in zip(sup["Id"], sup["cpt"])]]
        if len(sup):
            sup = sup.drop(columns=["AccountId", "TaskId"]).rename(columns={"cpt": "AccountId"})
            sup["_via"] = "contact lié (TaskRelation)"
            df = pd.concat([df, sup[df.columns]], ignore_index=True)
    for c_ in ("WhatId", "WhoId"):
        if c_ in df.columns and c_ not in colonnes:
            df = df.drop(columns=c_)
    return df


def emails_par_compte(conn, presentes, auj):
    """Dernier e-mail (EmailMessage) par compte, hors envois en masse.
    Compte retrouvé par RelatedToId (compte, ou police / opportunité / devis)
    puis, à défaut, par EmailMessageRelation → contact → compte.
    Envoi en masse = SEUIL_MINUTE e-mails SORTANTS ou plus dans la même
    minute (newsletter, mailing) ; un e-mail reçu compte toujours.
    Renvoie (série date par compte, nb écartés en masse) ou (None, 0)."""
    if "staging_emailmessage" not in presentes:
        return None, 0
    cols = {r[1] for r in conn.execute("PRAGMA table_info(staging_emailmessage)")}
    date_col = "MessageDate" if "MessageDate" in cols else "CreatedDate"
    sel = ["Id", "RelatedToId", date_col] + (["Incoming"] if "Incoming" in cols else [])
    em = pd.read_sql(f"SELECT {', '.join(sel)} FROM staging_emailmessage", conn) \
        .rename(columns={date_col: "d"})
    # Envois en masse : calculés sur TOUS les e-mails, avant rattachement
    ts = em["d"].astype("string").str.strip()
    minute = ts.str[:16].where(ts.str.len() >= 16)
    entrant = vrai(em["Incoming"]) if "Incoming" in em else pd.Series(False, index=em.index)
    sortant = ~entrant & minute.notna()
    par_min = em[sortant].groupby(minute[sortant])["Id"].nunique()
    en_masse = set(em.loc[sortant & minute.map(par_min).fillna(0).ge(SEUIL_MINUTE), "Id"])
    comptes = set(pd.read_sql("SELECT Id FROM staging_account", conn)["Id"])
    parent = {}
    for tab, cle in PARENTS:
        cols_p = {r[1] for r in conn.execute(f"PRAGMA table_info({tab})")}
        if {"Id", cle} <= cols_p:
            m = pd.read_sql(f"SELECT Id, {cle} AS cpt FROM {tab} WHERE {cle} IS NOT NULL", conn)
            parent.update(zip(m["Id"], m["cpt"]))
    em["cpt"] = em["RelatedToId"].where(em["RelatedToId"].isin(comptes),
                                       em["RelatedToId"].map(parent))
    if "staging_emailmessagerelation" in presentes:
        rel = pd.read_sql("SELECT EmailMessageId, RelationId FROM staging_emailmessagerelation "
                          "WHERE RelationId IS NOT NULL", conn)
        ct = pd.read_sql("SELECT Id, AccountId FROM staging_contact "
                         "WHERE AccountId IS NOT NULL", conn)
        rel["cpt"] = rel["RelationId"].where(rel["RelationId"].isin(comptes),
                                             rel["RelationId"].map(dict(zip(ct["Id"],
                                                                            ct["AccountId"]))))
        rel = rel.dropna(subset=["cpt"])[["EmailMessageId", "cpt"]].drop_duplicates()
        sans = em[em["cpt"].isna()].drop(columns="cpt") \
            .merge(rel, left_on="Id", right_on="EmailMessageId")
        em = pd.concat([em[em["cpt"].notna()], sans[em.columns]], ignore_index=True)
    em = em.dropna(subset=["cpt"])
    garde = em[~em["Id"].isin(en_masse)]
    return derniere(garde, "cpt", "d", auj), len(en_masse)


CHAMPS_APPEL = ["CallDisposition", "CallType", "TaskSubtype"]
RE_NR = r"\bnr ?\d{1,2}\b|\bnrx\b|\bnrp\b"
RE_SANS_REPONSE = (r"\bunanswered\b|\bno answer\b|" + RE_NR + r"|non repondu|"
                   r"pas repondu|sans reponse|ne repond pas|repondeur")
JOURS_SUITE_NR = 2   # une échéance créée dans les 2 jours après un NR = appel répondu


def sans_reponse(df):
    """Vrai pour une tâche qui trace un appel sans réponse : objet (ou
    disposition d'appel si extraite) du type « Outbound unanswered », « NR3 »,
    « NR 5 », « sans réponse », « répondeur »."""
    m = df["Subject"].map(norm).str.contains(RE_SANS_REPONSE, regex=True, na=False)
    for c_ in ["CallDisposition"]:
        if c_ in df.columns:
            m |= df[c_].map(norm).str.contains(RE_SANS_REPONSE, regex=True, na=False)
    return m


def tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def main():
    conn = sqlite3.connect(RACINE / config.DB)
    presentes = tables(conn)
    auj = pd.Timestamp(datetime.now().date())

    a = pd.read_sql("""SELECT a.Id, a.Name, a.LastName, a.IsPersonAccount,
                              a.PersonBirthdate, a.Decede__pc,
                              a.Notes_complementaires__c AS notes,
                              a.PersonMailingPostalCode AS npa,
                              a.PersonMailingStreet AS rue,
                              a.OwnerId, a.CreatedDate, a.Statut_du_Compte__c AS statut,
                              a.Departement__pc AS dep_pc,
                              a.Departement_ac__c AS dep_ac
                       FROM staging_account a""", conn)
    reels = set(pd.read_sql("SELECT Id FROM v_compte_reel", conn)["Id"])
    users = pd.read_sql("SELECT Id, Name FROM staging_user", conn) \
        .set_index("Id")["Name"]
    actifs = a[(a["statut"] == "Actif") & a["Id"].isin(reels)].copy()
    print(f"Comptes Actifs réels : {len(actifs)}")

    # ── Polices
    dc = pd.read_sql("SELECT client_cle, nb_polices_actives FROM dim_client", conn) \
        .set_index("client_cle")["nb_polices_actives"]
    c = pd.read_sql("""SELECT Account__c AS cpt, StartDate__c, EndDate__c,
                              Date_de_resiliation__c FROM staging_contract""", conn)
    c["fin"] = jour(c["Date_de_resiliation__c"]).fillna(jour(c["EndDate__c"]))
    preuves = {
        "police_debut": derniere(c, "cpt", "StartDate__c", auj),
        "police_fin": c[c["fin"] <= auj].groupby("cpt")["fin"].max(),
    }

    # ── Tâches terminées (hors marqueurs, hors campagnes)
    cols_tache = {r[1] for r in conn.execute("PRAGMA table_info(staging_task)")}
    t = lire_activites(conn, "staging_task",
                       ["Id", "Subject", "ActivityDate", "IsClosed", "CompletedDateTime"]
                       + (["CreatedDate"] if "CreatedDate" in cols_tache else [])
                       + [c_ for c_ in CHAMPS_APPEL if c_ in cols_tache])
    print(f"\nTâches rattachées au compte via la police / l'objet lié (AccountId vide) : "
          f"{int((t['_via'] == 'objet lié').sum())} ; comptées aussi pour le compte de leur "
          f"contact (WhoId d'un autre compte) : {int((t['_via'] == 'contact lié (WhoId)').sum())}"
          f" ; via TaskRelation : {int((t['_via'] == 'contact lié (TaskRelation)').sum())}")
    fini = t[vrai(t["IsClosed"])].copy()
    fini["_j"] = fini["CompletedDateTime"].astype(str).str[:10]
    en_masse, detail = clotures_en_masse(fini)
    par_jour = fini.groupby("_j").size()
    sans_heure = int((fini["CompletedDateTime"].astype("string").str.strip()
                      .str.len().fillna(0) < 16).sum())
    print(f"\nClôtures en masse (rafales : {SEUIL_MINUTE} tâches ou plus fermées dans la "
          f"même minute) :")
    for j in sorted(JOURS_CAMPAGNE):
        print(f"  {j}  {int(par_jour.get(j, 0)):>6}   jour de campagne connu (tout écarté)")
    for j, r_ in detail.iterrows():
        if j not in JOURS_CAMPAGNE:
            print(f"  {j}  {int(r_['taches']):>6}   en rafale sur {int(r_['minutes'])} "
                  f"minute(s) (sur {int(par_jour.get(j, 0))} ce jour-là)")
    print(f"Tâches terminées écartées comme clôtures en masse : {int(en_masse.sum())} "
          f"(sans heure de clôture, jamais écartées sauf jour connu : {sans_heure})")
    # Règle du 03.12 : un appel SANS RÉPONSE n'est pas un contact (outbound
    # unanswered ; NR1…NR5 = n-ième non-réponse, qu'il ait donné lieu à une
    # nouvelle échéance NRY ou non)
    sans_rep = sans_reponse(fini)
    # … SAUF un NR suivi d'une nouvelle échéance / d'un entretien qui n'est pas
    # lui-même une non-réponse (Bilan, Suivi X…) créé dans les JOURS_SUITE_NR
    # jours : l'appel a abouti (règle du 03.12)
    nr = fini[sans_rep & fini["Subject"].map(norm).str.contains(RE_NR, regex=True, na=False)]
    repondu = pd.Series(False, index=fini.index)
    if len(nr) and "CreatedDate" in t.columns:
        suites = [t.loc[~sans_reponse(t), ["AccountId", "CreatedDate"]]]
        cols_ev = {r[1] for r in conn.execute("PRAGMA table_info(staging_event)")} \
            if "staging_event" in presentes else set()
        if {"CreatedDate", "Subject"} <= cols_ev:
            ev = lire_activites(conn, "staging_event", ["Subject", "CreatedDate"])
            suites.append(ev.loc[~sans_reponse(ev), ["AccountId", "CreatedDate"]])
        suites = pd.concat(suites).assign(_c=lambda d: pd.to_datetime(
            d["CreatedDate"].astype("string").str[:19], errors="coerce")).dropna(subset=["_c"])
        x_ = nr[["AccountId"]].assign(_f=pd.to_datetime(
            nr["CompletedDateTime"].astype("string").str[:19], errors="coerce")) \
            .reset_index().merge(suites[["AccountId", "_c"]], on="AccountId")
        ok_ = (x_["_c"] >= x_["_f"]) & (x_["_c"] <= x_["_f"] + pd.Timedelta(days=JOURS_SUITE_NR))
        repondu.loc[x_.loc[ok_, "index"].unique()] = True
    print(f"Appels sans réponse (NR…, unanswered, répondeur) : {int((sans_rep & ~en_masse).sum())}"
          f" ; dont NR suivis d'une nouvelle échéance (répondus, comptés comme contact) : "
          f"{int((repondu & ~en_masse).sum())}")
    sans_rep = sans_rep & ~repondu
    fini = fini[~en_masse & ~sans_rep
                & (fini["ActivityDate"].astype(str).str[:4] < str(ANNEE_MARQUEUR))]
    preuves["tache_terminee"] = derniere(fini, "AccountId", "CompletedDateTime", auj)
    ouvertes = t[~vrai(t["IsClosed"])]
    # Contrôles back-office (qualité, réception, retour de signatures…) :
    # normaux sur un compte, ce ne sont PAS des suivis client (règle du
    # 16.11). Comptés à part, exclus de taches_ouvertes.
    # Marqueurs (échéance au 01.01.2090 ou après) : consignes, pas des
    # suivis. Exclus de taches_ouvertes, comptés à part (marqueurs_ouverts).
    controle = ouvertes["Subject"].map(norm).str.contains(r"\bcontrole", regex=True, na=False)
    marqueur = ouvertes["ActivityDate"].astype(str).str[:4] >= str(ANNEE_MARQUEUR)
    nb_ouvertes = ouvertes[~controle & ~marqueur].groupby("AccountId").size()
    nb_controles = ouvertes[controle & ~marqueur].groupby("AccountId").size()
    nb_marqueurs = ouvertes[marqueur].groupby("AccountId").size()
    d_ouv = pd.to_datetime(ouvertes["ActivityDate"].astype("string").str[:10],
                           format="%Y-%m-%d", errors="coerce")
    # Suivi ouvert : échéance à venir (≤ 5 ans) OU en retard (un « Suivi
    # annuel » non fait reste un suivi prévu — règle du 25.11)
    suivi = ~controle & ~marqueur & d_ouv.notna() \
        & (d_ouv <= auj + pd.DateOffset(years=ANS_SUIVI))
    futur = suivi & (d_ouv >= auj)
    retard = suivi & (d_ouv < auj)
    prochaine = d_ouv[futur].groupby(ouvertes.loc[futur, "AccountId"]).min()
    en_retard = d_ouv[retard].groupby(ouvertes.loc[retard, "AccountId"]).min()

    # ── Événements, opportunités, devis
    if "staging_event" in presentes:
        e = lire_activites(conn, "staging_event", ["ActivityDate"])
        preuves["rendez_vous"] = derniere(e, "AccountId", "ActivityDate", auj)
    if "staging_opportunity" in presentes:
        o = pd.read_sql("SELECT AccountId, CreatedDate, CloseDate FROM staging_opportunity",
                        conn)
        preuves["opportunite"] = pd.concat(
            [derniere(o, "AccountId", "CreatedDate", auj),
             derniere(o, "AccountId", "CloseDate", auj)]).groupby(level=0).max()
    if "staging_quote" in presentes:
        q = pd.read_sql("SELECT AccountId, CreatedDate FROM staging_quote", conn)
        preuves["devis"] = derniere(q, "AccountId", "CreatedDate", auj)
    if "staging_dossier_client" in presentes:
        d = pd.read_sql("SELECT compte_id, derniere_modif FROM staging_dossier_client",
                        conn)
        preuves["dossier_onedrive"] = derniere(d, "compte_id", "derniere_modif", auj)
    der_mail, mails_masse = emails_par_compte(conn, presentes, auj)
    if der_mail is not None:
        preuves["email"] = der_mail
        print(f"E-mails (EmailMessage) : comptes avec au moins un e-mail : {len(der_mail)} ; "
              f"e-mails sortants écartés comme envois en masse : {mails_masse}")
    else:
        print("E-mails : staging_emailmessage absente (EmailMessage pas encore extrait)")
    if "staging_lead" in presentes:
        lead = pd.read_sql("SELECT ConvertedAccountId, CreatedDate FROM staging_lead "
                           "WHERE ConvertedAccountId IS NOT NULL", conn)
        preuves["lead_origine"] = derniere(lead, "ConvertedAccountId", "CreatedDate", auj)
    liens = pd.read_sql("""SELECT Primary_Account__c AS x, Secondary_Account__c AS y,
                                  Main_Relation__c AS rel
                           FROM staging_accountpartner
                           WHERE Primary_Account__c IS NOT NULL
                             AND Secondary_Account__c IS NOT NULL""", conn)
    conn.close()

    # ── Assemblage
    f = actifs
    f["conseiller"] = f["OwnerId"].map(users.to_dict()).fillna(f["OwnerId"])
    mois_crea = a["CreatedDate"].astype(str).str[:7]
    par_mois = mois_crea.value_counts()
    imports = set(par_mois[par_mois > MIN_IMPORT].index)
    print("\nMois d'import de comptes (création ≠ arrivée du client) :")
    for m in sorted(imports):
        print(f"  {m}  {int(par_mois[m]):>6} comptes créés")
    f["importe"] = f["CreatedDate"].astype(str).str[:7].where(
        f["CreatedDate"].astype(str).str[:7].isin(imports))
    f["creation_compte"] = jour(f["CreatedDate"]).where(f["importe"].isna())
    f["nb_polices_actives"] = pd.to_numeric(dc.reindex(f["Id"]).to_numpy(),
                                            errors="coerce")
    f["nb_polices_actives"] = f["nb_polices_actives"].fillna(0).astype(int)
    for nom, s in preuves.items():
        f[nom] = pd.to_datetime(s.reindex(f["Id"]).to_numpy())
    cols_preuve = ["creation_compte"] + list(preuves)
    f["derniere_preuve"] = f[cols_preuve].max(axis=1)
    avec = f["derniere_preuve"].notna()
    f["source_derniere_preuve"] = None
    if avec.any():   # idxmax refuse une ligne entièrement vide
        f.loc[avec, "source_derniere_preuve"] = f.loc[avec, cols_preuve].idxmax(axis=1)
    f["mois_depuis"] = ((auj - f["derniere_preuve"]).dt.days / 30.44).round(1)
    f["taches_ouvertes"] = pd.Series(nb_ouvertes.reindex(f["Id"]).to_numpy(),
                                     index=f.index).fillna(0).astype(int)
    f["controles_ouverts"] = pd.Series(nb_controles.reindex(f["Id"]).to_numpy(),
                                       index=f.index).fillna(0).astype(int)
    f["marqueurs_ouverts"] = pd.Series(nb_marqueurs.reindex(f["Id"]).to_numpy(),
                                       index=f.index).fillna(0).astype(int)
    f["prochaine_echeance"] = pd.Series(prochaine.reindex(f["Id"]).to_numpy(),
                                        index=f.index)
    f["echeance_en_retard"] = pd.Series(en_retard.reindex(f["Id"]).to_numpy(),
                                        index=f.index)

    naiss = jour(f["PersonBirthdate"])
    f["age"] = ((auj - naiss).dt.days / 365.25).round(1)
    personne = vrai(f["IsPersonAccount"])

    # Mots-clés de sortie : notes du compte + objets de toutes ses tâches
    motif = "|".join(r"\b" + re.escape(m) for m in MOTS_SORTIE)
    notes_n = f["notes"].map(norm)
    obj = t.assign(_o=t["Subject"].map(norm))
    obj = obj[obj["_o"].str.contains(motif, regex=True, na=False)]
    mot_tache = obj.groupby("AccountId")["_o"].first()
    f["indice_sortie"] = notes_n.str.extract(f"({motif})", expand=False) \
        .fillna(f["Id"].map(mot_tache.to_dict()).astype("string")
                .str.extract(f"({motif})", expand=False))
    # Règle du 30.11 : un indice trouvé dans une TÂCHE est daté par la
    # CRÉATION de la tâche (moment où « ne souhaite plus »… a été écrit ; à
    # défaut son échéance si < 2090). S'il y a eu un contact réel APRÈS (tâche faite,
    # rendez-vous, e-mail, devis, opportunité), le client est resté : l'indice
    # est dépassé et le compte est classé normalement. Un indice venu des
    # notes du compte n'a pas de date : il reste.
    ech = obj["ActivityDate"].where(obj["ActivityDate"].astype(str).str[:4]
                                    < str(ANNEE_MARQUEUR))
    obj["_d"] = jour(obj["CreatedDate"]).fillna(jour(ech)) if "CreatedDate" in obj \
        else jour(ech)
    date_indice = obj.groupby("AccountId")["_d"].max()
    f["date_indice"] = pd.Series(date_indice.reindex(f["Id"]).to_numpy(), index=f.index)
    contacts = [c for c in ["tache_terminee", "rendez_vous", "email", "devis", "opportunite"]
                if c in f.columns]
    f["contact_apres_indice"] = f[contacts].max(axis=1)
    depasse = f["indice_sortie"].notna() & notes_n.str.contains(motif, regex=True).eq(False) \
        & f["date_indice"].notna() & (f["contact_apres_indice"] > f["date_indice"])
    f.loc[~depasse, "contact_apres_indice"] = pd.NaT
    f["indice_depasse"] = depasse

    # ── Classe (priorité décroissante)
    f["classe"] = "Dormant"
    f.loc[f["mois_depuis"] <= MOIS_DORMANT, "classe"] = "À vérifier"
    f.loc[f["mois_depuis"] <= MOIS_PROBABLE, "classe"] = "Actif probable"
    # Seule preuve = la création du compte : récent, mais rien ne s'est passé
    seule_creation = f["source_derniere_preuve"].eq("creation_compte") \
        & f[list(preuves)].isna().all(axis=1)
    f.loc[seule_creation & (f["mois_depuis"] <= MOIS_PROBABLE),
          "classe"] = "Récent sans activité"
    # Suivi planifié dans les 5 ans : pas dormant, pas « à vérifier », pas
    # « récent sans activité » — Actif probable (preuve : échéance planifiée)
    planifie = (f["prochaine_echeance"].notna() | f["echeance_en_retard"].notna()) \
        & f["classe"].isin(["Dormant", "À vérifier", "Récent sans activité"])
    f.loc[planifie, "classe"] = "Actif probable"
    f.loc[planifie, "source_derniere_preuve"] = np.where(
        f.loc[planifie, "prochaine_echeance"].notna(), "echeance_planifiee",
        "echeance_en_retard")
    # Suivi porté par la FAMILLE (règle du 25.11) : le suivi est souvent
    # planifié sur un seul membre du foyer. Un compte sans suivi propre dont
    # un membre de la famille (lien familial AccountPartner, ou même nom +
    # même adresse) a un suivi ouvert n'est pas dormant.
    a_suivi = set(ouvertes.loc[suivi, "AccountId"].dropna())
    fam = liens[liens["rel"].map(norm).str.contains(MOTS_FAMILLE, regex=True, na=False)]
    paires = pd.concat([fam[["x", "y"]].rename(columns={"x": "moi", "y": "autre"}),
                        fam[["y", "x"]].rename(columns={"y": "moi", "x": "autre"})])
    par_lien = set(paires.loc[paires["autre"].isin(a_suivi), "moi"])
    cle_foyer = a["LastName"].map(norm) + "|" + a["npa"].map(norm) + "|" + a["rue"].map(norm)
    foyer_ok = (a["LastName"].map(norm) != "") & (a["npa"].map(norm) != "") \
        & (a["rue"].map(norm) != "")
    foyers_suivis = set(cle_foyer[foyer_ok & a["Id"].isin(a_suivi)])
    cle_de = dict(zip(a["Id"], cle_foyer.where(foyer_ok)))
    par_foyer = {i for i in f["Id"] if cle_de.get(i) in foyers_suivis}
    f["suivi_famille"] = np.where(f["Id"].isin(par_lien), "lien familial",
                                  np.where(f["Id"].isin(par_foyer), "même foyer", ""))
    famille = (f["suivi_famille"] != "") \
        & f["classe"].isin(["Dormant", "À vérifier", "Récent sans activité"])
    f.loc[famille, "classe"] = "Actif probable"
    f.loc[famille, "source_derniere_preuve"] = "suivi_famille"
    f.loc[f["indice_sortie"].notna() & ~f["indice_depasse"] & (f["nb_polices_actives"] == 0),
          "classe"] = "Indice de sortie"
    f.loc[f["nb_polices_actives"] > 0, "classe"] = "Actif confirmé"
    f.loc[personne & (f["age"] < AGE_MAJORITE), "classe"] = "Mineur"
    f.loc[vrai(f["Decede__pc"]), "classe"] = "Décédé"
    f["departement"] = f["dep_ac"].fillna("").astype(str).str.strip() \
        .where(f["dep_ac"].fillna("").astype(str).str.strip() != "",
               f["dep_pc"].fillna("").astype(str).str.strip())
    test = (f["dep_pc"].map(norm) == "test") | (f["dep_ac"].map(norm) == "test")
    f["_classe_sans_test"] = f["classe"]
    f.loc[test, "classe"] = "Fiche de test"

    # ── Parents candidats des mineurs
    mineurs = f[f["classe"] == "Mineur"].copy()
    tous = a[vrai(a["IsPersonAccount"]) & a["Id"].isin(reels)].copy()
    tous["age"] = ((auj - jour(tous["PersonBirthdate"])).dt.days / 365.25)
    tous["_cle"] = tous["LastName"].map(norm) + "|" + tous["npa"].map(norm) \
        + "|" + tous["rue"].map(norm)
    mineurs["_cle"] = mineurs["LastName"].map(norm) + "|" + mineurs["npa"].map(norm) \
        + "|" + mineurs["rue"].map(norm)
    paires = mineurs[["Id", "_cle", "age"]].merge(
        tous[["Id", "_cle", "age", "Name", "statut"]], on="_cle", suffixes=("", "_p"))
    paires = paires[(paires["Id"] != paires["Id_p"])
                    & (paires["age_p"] >= AGE_MAJORITE)
                    & (paires["age_p"] - paires["age"] >= ECART_PARENT)
                    & ~paires["_cle"].str.startswith("|")
                    & ~paires["_cle"].str.contains(r"\|\|")]
    deja = {tuple(sorted(x)) for x in zip(liens["x"], liens["y"])}
    paires["lien_existant"] = [tuple(sorted(p)) in deja
                               for p in zip(paires["Id"], paires["Id_p"])]
    parents = paires.groupby("Id").agg(
        parents_candidats=("Id_p", lambda s: ", ".join(s)),
        noms_parents=("Name", lambda s: ", ".join(s)),
        lien_deja_present=("lien_existant", "any"))
    mineurs = mineurs.join(parents, on="Id")

    # ── Sorties
    base = ["Id", "Name", "conseiller", "departement", "classe", "importe", "age", "nb_polices_actives",
            "taches_ouvertes", "controles_ouverts", "marqueurs_ouverts", "prochaine_echeance", "echeance_en_retard", "suivi_famille",
            "derniere_preuve", "source_derniere_preuve",
            "mois_depuis", "indice_sortie", "date_indice", "indice_depasse",
            "contact_apres_indice"] + cols_preuve
    synthese = pd.crosstab(f["conseiller"], f["classe"], margins=True,
                           margins_name="TOTAL").reindex(
        columns=[c for c in CLASSES if c in set(f["classe"])] + ["TOTAL"])
    sortie = RACINE / "reports" / f"qualification_actifs_{datetime.now():%Y%m%d_%H%M}.xlsx"
    sortie.parent.mkdir(exist_ok=True)
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        synthese.to_excel(w, sheet_name="synthese")
        for cl in CLASSES:
            df = mineurs if cl == "Mineur" else f[f["classe"] == cl]
            cols = base + (["parents_candidats", "noms_parents", "lien_deja_present"]
                           if cl == "Mineur" else [])
            df = df[cols].sort_values(["conseiller", "Name"]) \
                .assign(**{"verdict (ok / autre classe)": ""})
            for c_ in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[c_]):
                    df[c_] = df[c_].dt.date
            df.to_excel(w, sheet_name=ONGLETS[cl], index=False)
            w.sheets[ONGLETS[cl]].freeze_panes = "A2"
            w.sheets[ONGLETS[cl]].auto_filter.ref = w.sheets[ONGLETS[cl]].dimensions

    # ── Console : comptages seulement
    n = f["classe"].value_counts().reindex(CLASSES).fillna(0).astype(int)
    print("\nClasse proposée :")
    print(pd.DataFrame({"comptes": n,
                        "%": (100 * n / max(len(f), 1)).round(1)}).to_string())
    print("\nSource de la dernière preuve (hors décédés et mineurs) :")
    r = f[~f["classe"].isin(["Fiche de test", "Décédé", "Mineur"])]
    print(r["source_derniere_preuve"].fillna("(aucune)").value_counts().to_string())
    imp = f["importe"].notna()
    print(f"\nComptes importés : {int(imp.sum())} ; dont sans AUCUNE preuve "
          f"depuis l'import : {int((imp & f['derniere_preuve'].isna()).sum())} "
          f"(classés Dormant)")
    print(f"Sans date de naissance (personnes) : "
          f"{int((personne & naiss.isna()).sum())} — un mineur peut s'y cacher")
    lien = mineurs["lien_deja_present"].eq(True)
    cand = mineurs["parents_candidats"].notna()
    print(f"Mineurs : {len(mineurs)} — lien parent déjà présent : {int(lien.sum())}, "
          f"parent candidat à lier : {int((cand & ~lien).sum())}, "
          f"aucun parent trouvé : {int((~cand).sum())}")
    print(f"Mineurs avec police active : {int((mineurs['nb_polices_actives'] > 0).sum())}")
    print(f"Reclassés Actif probable grâce à un suivi ouvert : {int(planifie.sum())} "
          f"(planifié ≤ {ANS_SUIVI} ans : "
          f"{int((planifie & f['prochaine_echeance'].notna()).sum())}, seulement en retard : "
          f"{int((planifie & f['prochaine_echeance'].isna()).sum())})")
    print(f"Reclassés Actif probable grâce au suivi d'un membre de la famille : "
          f"{int(famille.sum())}")
    print(f"Sans tâche ouverte (hors contrôles et marqueurs 2090+) parmi confirmés + probables : "
          f"{int(((f['classe'].isin(['Actif confirmé', 'Actif probable'])) & (f['taches_ouvertes'] == 0)).sum())}")
    print(f"Indices de sortie dépassés (contact réel APRÈS l'indice, classés normalement) : "
          f"{int((f['indice_depasse'] & (f['nb_polices_actives'] == 0)).sum())}")
    print(f"Fiches de test (département « test ») écartées : {int(test.sum())} "
          f"(dont auraient été dans le paquet à statuer : "
          f"{int((test & f['_classe_sans_test'].isin(A_STATUER)).sum())})")
    print(f"\n→ {sortie}  (noms de clients : hors Git, jamais transmis)")
    return 0


if __name__ == "__main__":
    sys.exit(main())