"""
affiner_probables.py — Découpe les comptes « Actif probable » en sous-classes
pour ne revoir à la main que ceux qui le méritent vraiment.
LECTURE SEULE : lit l'Excel de qualification et courtage.db. Rien n'est modifié.

    python scripts/affiner_probables.py reports/qualification_actifs_<h>.xlsx

Constat de départ : un « Actif probable » n'a, par construction, AUCUNE
police active (sinon il serait « Actif confirmé »). La vraie question est
donc : pourquoi un compte Actif sans police ? Cinq réponses possibles,
testées dans cet ordre (une seule sous-classe par compte) :

  1 Doublon probable         Splink apparie la fiche à une autre fiche
                             réelle (zones 1 et 2 de staging_doublons_
                             probables) → fusionner d'abord, le statut suit
  2 Police sans statut       une police sans statut, non terminée : la
                             police existe sans doute → Actif, corriger la
                             police (pas le compte)
  3 Signé sans police        opportunité ou devis gagné, mais aucune police
                             enregistrée → Actif, police à saisir
  4 Assuré via la famille    un membre de la famille (lien familial ou même
                             nom + NPA + rue) a une police active : souvent
                             couvert sur le contrat familial → Actif
  5 Ex-client suivi          a eu des polices, toutes terminées, MAIS un
                             contact réel APRÈS la dernière fin, il y a
                             moins de 12 mois, et un suivi prévu (échéance
                             à venir) : on s'en occupe → Actif, hors paquet
                             (règle du 30.11) ; police à saisir s'il en a
  5b Ex-client recontacté    idem, mais contact plus ancien ou aucun suivi
                             prévu → à revoir
  6 Ex-client résilié        a eu des polices, toutes terminées, aucun
                             contact réel depuis → Résilié probable
  7 Prospect perdu           jamais de police ; opportunités / devis tous
                             perdus (Pas signé…), aucun en cours
                             → Disqualifiie probable
  8 Prospect en cours        jamais de police ; opportunité ou devis OUVERT
                             → En négociation
  9 Pas de contact réel depuis 24 mois, ni police (règle du 30.11) :
  9a Suivi planifié          une échéance À VENIR sur le compte : le suivi
                             décidera → hors paquet
  9b Suivi en retard         seulement des échéances EN RETARD : campagne
                             à part (gérée ensuite) → hors paquet
  9c Suivi sans contact      aucune échéance à lui (probable par la
                             famille, la création, le Lead ou OneDrive)
                             → à statuer par le conseiller
 10 Client sans police saisie  jamais de police, contact réel < 24 mois, aucune
                             opportunité ouverte ni perdue : on le suit
                             (ex. « Suivi LAMal » fait), donc client — sa police
                             n'est pas dans Salesforce (Q12) → Actif, police
                             à saisir ; contrôler par échantillon avec la
                             colonne dernier_objet_tache

« Contact réel » = tâche terminée (hors clôtures en masse et marqueurs),
rendez-vous passé, devis, opportunité, e-mail envoyé ou reçu (hors envois
en masse). Une échéance planifiée, une date de
création ou un fichier OneDrive n'en sont pas.

Produit reports/affinage_probables_<h>.xlsx (noms : hors Git, jamais
transmis) : synthese (sous-classe × conseiller), un onglet par sous-classe
avec une colonne « décision » préremplie et la raison.
Console : comptages seulement.
"""

import re
import sqlite3
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402
from qualifier_comptes_actifs import (ANNEE_MARQUEUR, clotures_en_masse,  # noqa: E402
                                      lire_activites)

MOIS_RECENT = 24          # même seuil que la classe « Actif probable »
ZONES_SPLINK = ("1", "2")  # zones de staging_doublons_probables retenues
MOIS_SUIVI = 12           # ex-client recontacté depuis moins de 12 mois + suivi prévu
CONTACTS = ["tache_terminee", "rendez_vous", "devis", "opportunite"]
RE_PERDU = r"\bpas sign|\bnon sign|perdu|lost|refus|annul|abandon|disqualif|rejet"
RE_GAGNE = r"gagn|won|sign|conclu|accept"
RE_FAMILLE = (r"\b(?:enfant|enfants|fils|fille|parent|parents|mere|pere|maman|papa|"
              r"conjoint|conjointe|epoux|epouse|mari|femme|concubin|concubine|"
              r"partenaire|compagnon|compagne|frere|soeur|famille|grand)\b")

SOUS_CLASSES = [
    ("Doublon probable", "doublons", "Fusionner"),
    ("Police sans statut", "police_sans_statut", "Actif"),
    ("Signé sans police", "signe_sans_police", "Actif"),
    ("Assuré via la famille", "via_famille", "Actif"),
    ("Ex-client suivi", "ex_suivis", "Actif (suivi en cours)"),
    ("Ex-client recontacté", "ex_recontactes", "À revoir"),
    ("Ex-client résilié", "ex_resilies", "Résilié"),
    ("Prospect perdu", "prospects_perdus", "Disqualifiie"),
    ("Prospect en cours", "prospects_en_cours", "En négociation"),
    ("Suivi planifié", "suivi_planifie", "Actif (suivi planifié)"),
    ("Suivi en retard", "suivi_en_retard", "Campagne suivis en retard"),
    ("Suivi sans contact", "suivi_sans_contact", "À statuer (conseiller)"),
    ("Client sans police saisie", "client_sans_police", "Actif (police à saisir)"),
]


def norm(t):
    if not isinstance(t, str):
        return ""
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def vide(s):
    return s.isna() | (s.astype("string").str.strip() == "")


def jour(s):
    s = s.astype("string").str.strip().str[:10]
    return pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")


def par_id(ids, serie):
    """serie (indexée par Id) alignée sur ids, robuste aux séries vides / de dates."""
    serie = serie[~serie.index.duplicated()]
    return pd.Series(serie.reindex(ids.to_numpy()).to_numpy(), index=ids.index)


def issue(valeur):
    """'perdu', 'gagne' ou 'ouvert' pour une étape d'opportunité / un statut de devis."""
    v = norm(valeur)
    if re.search(RE_PERDU, v):
        return "perdu"
    if re.search(RE_GAGNE, v):
        return "gagne"
    return "ouvert"


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    p = pd.read_excel(sys.argv[1], sheet_name="probables", dtype={"Id": str})
    if p.empty:
        print("Onglet probables vide.")
        return 0
    if "email" in p.columns:              # EmailMessage extrait (règle du 30.11)
        CONTACTS.append("email")
    for c in ["police_debut", "police_fin", "derniere_preuve"] + CONTACTS:
        p[c] = pd.to_datetime(p[c], errors="coerce") if c in p else pd.NaT
    auj = pd.Timestamp(date.today())
    ids = set(p["Id"])
    print(f"Actif probable : {len(p)} comptes")
    print(f"  dont avec police active : {int((p['nb_polices_actives'] > 0).sum())} "
          f"(attendu 0)")

    conn = sqlite3.connect(RACINE / config.DB)
    presentes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    q = lambda sql: pd.read_sql(sql, conn)  # noqa: E731
    a = q("""SELECT Id, LastName, Statut_du_Compte__c AS statut,
                    COALESCE(NULLIF(TRIM(PersonMailingPostalCode), ''), BillingPostalCode) AS npa,
                    COALESCE(NULLIF(TRIM(PersonMailingStreet), ''), BillingStreet) AS rue
             FROM staging_account""")
    reels = set(q("SELECT Id FROM v_compte_reel")["Id"])
    dc = q("SELECT client_cle, nb_polices_actives FROM dim_client") \
        .set_index("client_cle")["nb_polices_actives"]
    pol = q("SELECT Id, Account__c AS cpt, Status__c AS statut_police, EndDate__c, "
            "Date_de_resiliation__c FROM staging_contract WHERE Account__c IS NOT NULL")
    o = q("SELECT AccountId, StageName, CreatedDate FROM staging_opportunity") \
        if "staging_opportunity" in presentes else pd.DataFrame(columns=["AccountId", "StageName"])
    dv = q("SELECT AccountId, Status FROM staging_quote") \
        if "staging_quote" in presentes else pd.DataFrame(columns=["AccountId", "Status"])
    liens = q("""SELECT Primary_Account__c AS x, Secondary_Account__c AS y,
                        Main_Relation__c AS rel FROM staging_accountpartner
                 WHERE Primary_Account__c IS NOT NULL AND Secondary_Account__c IS NOT NULL""")
    if "staging_doublons_probables" in presentes:
        sp = q("SELECT id_l, id_r, match_probability, zone FROM staging_doublons_probables")
    else:
        sp = None
        print("⚠ staging_doublons_probables absente : sous-classe « Doublon probable » non "
              "calculée (lancer ml/dedoublonner_splink.py --modele … pour l'avoir)")
    t = lire_activites(conn, "staging_task",
                       ["Subject", "ActivityDate", "IsClosed", "CompletedDateTime"])
    conn.close()
    fini = t[t["IsClosed"].astype(str).str.strip().str.lower().isin(["1", "true", "1.0"])
             & t["AccountId"].isin(ids)].copy()
    masse, _ = clotures_en_masse(fini)
    fini = fini[~masse & (fini["ActivityDate"].astype(str).str[:4] < str(ANNEE_MARQUEUR))]
    fini = fini.sort_values("CompletedDateTime").drop_duplicates("AccountId", keep="last")
    p["dernier_objet_tache"] = par_id(p["Id"], fini.set_index("AccountId")["Subject"]) \
        .fillna("")
    statut_de = dict(zip(a["Id"], a["statut"]))
    actives_de = dc.to_dict()

    # ── Polices : en a-t-il jamais eu ? une sans statut, non terminée ?
    pol["fin"] = jour(pol["Date_de_resiliation__c"]).fillna(jour(pol["EndDate__c"]))
    pp = pol[pol["cpt"].isin(ids)]
    nb_polices = pp.groupby("cpt").size()
    sans_statut = pp[vide(pp["statut_police"]) & (pp["fin"].isna() | (pp["fin"] > auj))]
    p["polices_total"] = par_id(p["Id"], nb_polices).fillna(0).astype(int)
    p["polices_sans_statut"] = par_id(p["Id"], sans_statut.groupby("cpt").size()) \
        .fillna(0).astype(int)
    jamais_police = p["polices_total"].eq(0) & p["police_debut"].isna()

    # ── Opportunités et devis : perdus / gagnés / ouverts
    issues = pd.concat([
        o[o["AccountId"].isin(ids)].assign(i=o["StageName"].map(issue))[["AccountId", "i"]],
        dv[dv["AccountId"].isin(ids)].assign(i=dv["Status"].map(issue))[["AccountId", "i"]]])
    compte_i = issues.groupby(["AccountId", "i"]).size().unstack(fill_value=0) \
        .reindex(columns=["perdu", "gagne", "ouvert"], fill_value=0)
    for c in ["perdu", "gagne", "ouvert"]:
        p[f"opp_devis_{c}"] = par_id(p["Id"], compte_i[c]).fillna(0).astype(int)

    # ── Famille avec police active
    fam = liens[liens["rel"].map(norm).str.contains(RE_FAMILLE, regex=True)]
    autres = pd.concat([fam.rename(columns={"x": "moi", "y": "autre"})[["moi", "autre"]],
                        fam.rename(columns={"y": "moi", "x": "autre"})[["moi", "autre"]]])
    autres = autres[autres["autre"].map(lambda i: actives_de.get(i, 0) or 0) > 0]
    par_lien = set(autres["moi"])
    a["_cle"] = a["LastName"].map(norm) + "|" + a["npa"].map(norm) + "|" + a["rue"].map(norm)
    ok = (a["LastName"].map(norm) != "") & (a["npa"].map(norm) != "") \
        & (a["rue"].map(norm) != "")
    assures = ok & a["Id"].isin(reels) & (a["Id"].map(lambda i: actives_de.get(i, 0) or 0) > 0)
    foyers = set(a.loc[assures, "_cle"])
    cle_de = dict(zip(a["Id"], a["_cle"].where(ok)))
    par_foyer = {i for i in ids if cle_de.get(i) in foyers}
    p["famille_assuree"] = ["lien familial" if i in par_lien else
                            "même foyer" if i in par_foyer else "" for i in p["Id"]]

    # ── Splink : l'autre fiche de la paire
    p["doublon_de"] = ""
    p["doublon_statut"] = ""
    p["doublon_polices_actives"] = 0
    p["doublon_probabilite"] = pd.NA
    if sp is not None and len(sp):
        sp = sp[sp["zone"].astype(str).str[:1].isin(ZONES_SPLINK)
                & sp["id_l"].isin(reels) & sp["id_r"].isin(reels)]
        paires = pd.concat([sp.rename(columns={"id_l": "moi", "id_r": "autre"}),
                            sp.rename(columns={"id_r": "moi", "id_l": "autre"})])
        paires = paires[paires["moi"].isin(ids)] \
            .sort_values("match_probability", ascending=False).drop_duplicates("moi") \
            .set_index("moi")
        p["doublon_de"] = par_id(p["Id"], paires["autre"]).fillna("")
        p["doublon_probabilite"] = par_id(p["Id"], paires["match_probability"])
        p["doublon_statut"] = p["doublon_de"].map(statut_de).fillna("")
        p["doublon_polices_actives"] = p["doublon_de"].map(
            lambda i: actives_de.get(i, 0) or 0).fillna(0).astype(int)

    # ── Contact réel
    p["dernier_contact_reel"] = p[CONTACTS].max(axis=1)
    avec_c = p[CONTACTS].notna().any(axis=1)
    p["type_dernier_contact"] = ""
    p.loc[avec_c, "type_dernier_contact"] = p.loc[avec_c, CONTACTS].idxmax(axis=1)
    p["mois_depuis_contact"] = ((auj - p["dernier_contact_reel"]).dt.days / 30.44).round(1)
    recent = p["mois_depuis_contact"] <= MOIS_RECENT
    apres_fin = p["dernier_contact_reel"].notna() & p["police_fin"].notna() \
        & (p["dernier_contact_reel"] > p["police_fin"])

    # ── Sous-classes : de la moins prioritaire à la plus prioritaire
    # (chaque affectation écrase la précédente)
    p["sous_classe"] = "Client sans police saisie"
    p["raison"] = "contact réel < 24 mois, jamais de police, aucune opportunité ouverte ni perdue"
    vide_d = pd.Series(pd.NaT, index=p.index)
    a_venir = pd.to_datetime(p.get("prochaine_echeance", vide_d), errors="coerce").notna()
    en_retard = pd.to_datetime(p.get("echeance_en_retard", vide_d), errors="coerce").notna()
    regles = [
        (~recent, "Suivi sans contact",
         "aucun contact réel depuis 24 mois, aucune échéance : probable par la famille, "
         "la création, le Lead ou OneDrive"),
        (~recent & en_retard, "Suivi en retard",
         "aucun contact réel depuis 24 mois ; échéance(s) en retard seulement"),
        (~recent & a_venir, "Suivi planifié",
         "aucun contact réel depuis 24 mois ; échéance à venir"),
        (jamais_police & recent & (p["opp_devis_ouvert"] > 0), "Prospect en cours",
         "jamais de police ; opportunité / devis ouvert"),
        (jamais_police & (p["opp_devis_perdu"] > 0) & (p["opp_devis_ouvert"] == 0)
         & (p["opp_devis_gagne"] == 0), "Prospect perdu",
         "jamais de police ; opportunités / devis tous perdus"),
        (~jamais_police & ~apres_fin, "Ex-client résilié",
         "polices toutes terminées, aucun contact réel depuis la dernière fin"),
        (~jamais_police & apres_fin, "Ex-client recontacté",
         "polices toutes terminées, contact réel après la dernière fin, mais ancien "
         "ou sans suivi prévu"),
        (~jamais_police & apres_fin & (p["mois_depuis_contact"] <= MOIS_SUIVI)
         & pd.to_datetime(p.get("prochaine_echeance", pd.Series(pd.NaT, index=p.index)),
                          errors="coerce").notna(),
         "Ex-client suivi",
         "polices toutes terminées, contact réel < 12 mois et suivi prévu"),
        (p["famille_assuree"] != "", "Assuré via la famille",
         "un membre de la famille a une police active"),
        (p["opp_devis_gagne"] > 0, "Signé sans police",
         "opportunité ou devis gagné, aucune police active"),
        (p["polices_sans_statut"] > 0, "Police sans statut",
         "police sans statut, non terminée"),
        (p["doublon_de"] != "", "Doublon probable",
         "Splink apparie la fiche à une autre fiche réelle"),
    ]
    for masque, sc, raison in regles:
        p.loc[masque, "sous_classe"] = sc
        p.loc[masque, "raison"] = raison
    decision = {sc: d for sc, _, d in SOUS_CLASSES}
    p["décision (proposée, modifiable)"] = p["sous_classe"].map(decision)

    # ── Sortie
    cols = ["Id", "Name", "conseiller", "departement", "sous_classe", "raison",
            "décision (proposée, modifiable)", "source_derniere_preuve",
            "dernier_contact_reel", "type_dernier_contact", "dernier_objet_tache",
            "mois_depuis_contact", "polices_total",
            "polices_sans_statut", "police_debut", "police_fin", "opp_devis_gagne",
            "opp_devis_ouvert", "opp_devis_perdu", "famille_assuree", "doublon_de",
            "doublon_statut", "doublon_polices_actives", "doublon_probabilite",
            "taches_ouvertes", "prochaine_echeance", "echeance_en_retard",
            "suivi_famille"] + CONTACTS
    cols = [c for c in cols if c in p.columns]
    ordre = [sc for sc, _, _ in SOUS_CLASSES]
    synthese = pd.crosstab(p["conseiller"], p["sous_classe"], margins=True,
                           margins_name="TOTAL").reindex(
        columns=[c for c in ordre if c in set(p["sous_classe"])] + ["TOTAL"])
    sortie = RACINE / "reports" / f"affinage_probables_{datetime.now():%Y%m%d_%H%M}.xlsx"
    sortie.parent.mkdir(exist_ok=True)
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        synthese.to_excel(w, sheet_name="synthese")
        for sc, onglet, _ in SOUS_CLASSES:
            df = p.loc[p["sous_classe"] == sc, cols].sort_values(["conseiller", "Name"])
            for c_ in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[c_]):
                    df[c_] = df[c_].dt.date
            df.to_excel(w, sheet_name=onglet, index=False)
            w.sheets[onglet].freeze_panes = "C2"
            w.sheets[onglet].auto_filter.ref = w.sheets[onglet].dimensions

    # ── Console : comptages seulement
    n = p["sous_classe"].value_counts().reindex(ordre).fillna(0).astype(int)
    print("\nSous-classe → décision proposée :")
    print(pd.DataFrame({"comptes": n, "%": (100 * n / len(p)).round(1),
                        "décision": [decision[s] for s in ordre]}).to_string())
    revoir = n[["Ex-client recontacté", "Suivi sans contact"]].sum()
    print(f"\nÀ revoir à la main / par les conseillers : {int(revoir)} sur {len(p)} "
          f"(le reste a une décision proposée, à contrôler par échantillon)")
    cl = p[p["sous_classe"] == "Client sans police saisie"]
    if len(cl):
        print("Client sans police saisie, par type du dernier contact : " + ", ".join(
            f"{k} {v}" for k, v in cl["type_dernier_contact"].value_counts().items()))
    print(f"Jamais eu de police : {int(jamais_police.sum())} ; "
          f"ex-clients (polices toutes terminées) : {int((~jamais_police).sum())}")
    if sp is not None:
        print(f"Doublons Splink dont l'autre fiche a une police active : "
              f"{int(((p['doublon_de'] != '') & (p['doublon_polices_actives'] > 0)).sum())}")
    print(f"\n→ {sortie}  (noms de clients : hors Git, jamais transmis)")
    print(f"Données du {date.today():%d.%m.%Y}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())