"""
decouper_a_statuer.py — Découpe le paquet « à statuer » de
qualification_actifs_<h>.xlsx en UN fichier par conseiller, à lui envoyer
par la messagerie interne. LECTURE SEULE (base et Excel), écrit des Excel.

    python scripts/decouper_a_statuer.py reports/qualification_actifs_<h>.xlsx
    python scripts/decouper_a_statuer.py reports/qualification_actifs_<h>.xlsx \
        reports/affinage_probables_<h>.xlsx
      (ajoute les « Actif probable » sans contact réel depuis 24 mois et les
       ex-clients recontactés de l'affinage — à générer depuis LA MÊME
       qualification)

Conseiller (règle du 18.11, le propriétaire du compte ne l'est pas
forcément) : département Pro → conseiller Pro ; département Med Pro →
conseiller Med Pro (aussi « Alpha Med ») ; sinon auteur de la dernière tâche ou du dernier
rendez-vous parmi les conseillers privés ; à défaut, le propriétaire du
compte s'il est un utilisateur actif (« à confirmer ») ; sinon direction.
« Alpha Privé-Med » suit la règle des privés.
Département lu dans Departement_ac__c, à défaut Departement__pc.

Paquet « à statuer » = onglets dormants, recents_sans_activite, a_verifier,
indices_sortie (comptes Actifs sans preuve d'activité suffisante).

Produit reports/a_statuer_<h>/ :
  a_statuer_<OwnerId>.xlsx   un par conseiller ACTIF : ses seuls clients,
                             les preuves, une colonne décision (liste
                             déroulante) et un commentaire libre
  a_statuer_direction.xlsx   clients sans conseiller sûr : conseiller
                             externe (à vérifier), inactif ou introuvable
  index.xlsx                 OwnerId → conseiller, nombre de comptes
                             (pour savoir à qui envoyer quel fichier)
  CONTROLE_tous_les_comptes.xlsx   POUR TOI, jamais envoyé : tous les
                             comptes avec conseiller retenu, mode
                             d'attribution, département, propriétaire et
                             fichier de destination ; croisements
                             conseiller × attribution, département × conseiller
Les noms de fichiers ne portent que l'Id Salesforce du conseiller, jamais
son nom ni celui d'un client. Tout le dossier : hors Git.

Décisions possibles : Actif (rien ne change), Résilié, Ne_pas_contacter,
À l'étranger. Le retour est consolidé par preparer_statut_a_statuer.py.
"""

import re
import sqlite3
import sys
import unicodedata
import warnings
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402
from qualifier_comptes_actifs import lire_activites  # noqa: E402

ONGLETS = {"dormants": "Dormant", "recents_sans_activite": "Récent sans activité",
           "a_verifier": "À vérifier", "indices_sortie": "Indice de sortie"}
AFFINAGE = {"suivi_sans_contact": "Probable sans contact depuis 24 mois",
            "ex_recontactes": "Ex-client recontacté"}
RE_FAMILLE = (r"\b(?:enfant|enfants|fils|fille|parent|parents|mere|pere|maman|papa|"
              r"conjoint|conjointe|epoux|epouse|mari|femme|concubin|concubine|"
              r"partenaire|compagnon|compagne|frere|soeur|famille|grand)\b")


def norm(t):
    if not isinstance(t, str):
        return ""
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


DECISIONS = ["Actif", "Résilié", "Ne_pas_contacter", "À l'étranger"]

# ── Qui est le VRAI conseiller ? (règle du 18.11 : le propriétaire du
# compte ne l'est pas forcément)
#   1. Société traitante « Alpha Pro »      → conseiller Pro
#   2. Société traitante « Alpha Med Pro »  → conseiller Med Pro
#   3. Autres (Alpha Privé, Beta…)           → auteur de la DERNIÈRE activité
#      (tâche ou rendez-vous) parmi les conseillers privés ci-dessous ;
#      le conseiller externe est renvoyé à la direction pour vérification ;
#      aucun → direction (à attribuer).
CONSEILLER_PRO = "005FAKE00000000001"
CONSEILLER_MED_PRO = "005FAKE00000000002"
CONSEILLERS_PRIVE = ["005FAKE00000000003", "005FAKE00000000004", "005FAKE00000000005"]
CONSEILLER_EXTERNE = "005FAKE00000000006"
COLONNES = ["Id", "Name", "classe", "attribution", "nb_polices_actives", "taches_ouvertes",
            "derniere_preuve", "source_derniere_preuve", "mois_depuis",
            "indice_sortie", "importe", "police_fin", "tache_terminee",
            "rendez_vous", "dossier_onedrive"]
LIBELLES = {"Name": "Client", "classe": "Pourquoi", "attribution": "Attribué par", "nb_polices_actives": "Polices actives",
            "taches_ouvertes": "Tâches ouvertes", "derniere_preuve": "Dernière activité",
            "source_derniere_preuve": "Type de la dernière activité",
            "mois_depuis": "Mois depuis", "indice_sortie": "Mot-clé de sortie trouvé",
            "importe": "Importé en", "police_fin": "Dernière fin de police",
            "tache_terminee": "Dernière tâche terminée", "rendez_vous": "Dernier rendez-vous",
            "dossier_onedrive": "Dossier OneDrive modifié le"}
SOURCES = {"tache_terminee": "tâche terminée", "dossier_onedrive": "dossier OneDrive",
           "rendez_vous": "rendez-vous", "creation_compte": "création du compte",
           "police_debut": "début de police", "police_fin": "fin de police",
           "opportunite": "opportunité", "devis": "devis", "lead_origine": "Lead"}
EXPLICATION = [
    "Ces clients sont au statut Actif, mais le CRM ne montre presque plus d'activité.",
    "Pour chacun, choisissez une décision dans la colonne « Décision » :",
    "  · Actif : c'est bien un client actif (rien ne change ; un suivi sera prévu)",
    "  · Résilié : n'est plus client",
    "  · Ne_pas_contacter : ne souhaite plus être contacté",
    "  · À l'étranger : a quitté la Suisse",
    "Le commentaire est libre (ex. « appelé le …, a changé de courtier »).",
    "Pourquoi : Dormant = rien depuis plus de 3 ans ; Récent sans activité = créé depuis",
    "moins de 2 ans, sans rien depuis ; À vérifier = rien depuis 2 à 3 ans ;",
    "Indice de sortie = une note ou une tâche parle de départ, décès, autre courtier… ;",
    "Probable sans contact depuis 24 mois = un suivi est prévu ou en retard, mais aucun",
    "appel, rendez-vous ni devis depuis 2 ans, et aucune police dans Salesforce ;",
    "Ex-client recontacté = toutes ses polices sont terminées, mais il a été contacté depuis.",
    "Merci de retourner le fichier complété. Données confidentielles : ne pas transférer.",
]
VERT = PatternFill("solid", fgColor="2E7D6B")
JAUNE = PatternFill("solid", fgColor="FFF2CC")


def ecrire(df, chemin, titre):
    out = df[COLONNES].rename(columns=LIBELLES).copy()
    out["Type de la dernière activité"] = out["Type de la dernière activité"].map(
        lambda v: SOURCES.get(v, v) if isinstance(v, str) else "(aucune)")
    out["Décision"] = ""
    out["Commentaire"] = ""
    with pd.ExcelWriter(chemin, engine="openpyxl") as w:
        pd.DataFrame({"Mode d'emploi": EXPLICATION}).to_excel(w, sheet_name="lisez_moi",
                                                             index=False)
        out.to_excel(w, sheet_name="a_statuer", index=False)
        ws = w.sheets["a_statuer"]
        for c in ws[1]:
            c.font = Font(name="Arial", bold=True, color="FFFFFF")
            c.fill = VERT
            c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[1].height = 32
        n = ws.max_row
        col_dec = out.columns.get_loc("Décision") + 1
        lettre = ws.cell(1, col_dec).column_letter
        dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"',
                            allow_blank=True, showDropDown=False)
        ws.add_data_validation(dv)
        if n > 1:
            dv.add(f"{lettre}2:{lettre}{n}")
            for r in range(2, n + 1):
                ws.cell(r, col_dec).fill = JAUNE
                ws.cell(r, col_dec + 1).fill = JAUNE
        for i, col in enumerate(out.columns, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = \
                {"Id": 20, "Client": 28, "Commentaire": 40}.get(col, 16)
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions
        w.sheets["lisez_moi"].column_dimensions["A"].width = 95
        w.sheets["lisez_moi"]["A1"].value = titre


def main():
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 1
    revue = Path(sys.argv[1])
    x = pd.read_excel(revue, sheet_name=list(ONGLETS), dtype={"Id": str})
    morceaux = [df.assign(classe=ONGLETS[k]) for k, df in x.items() if len(df)]
    if len(sys.argv) == 3:
        # Les lignes viennent de l'onglet probables de la qualification
        # (toutes les colonnes de preuves) ; l'affinage dit lesquelles.
        prob = pd.read_excel(revue, sheet_name="probables", dtype={"Id": str})
        af = pd.read_excel(sys.argv[2], sheet_name=list(AFFINAGE), dtype={"Id": str})
        for k, df in af.items():
            manquants = set(df["Id"]) - set(prob["Id"])
            if manquants:
                print(f"✖ {len(manquants)} compte(s) de l'onglet {k} absents des probables de "
                      f"{revue.name} : affinage et qualification de dates différentes ?")
                return 1
            if len(df):
                morceaux.append(prob[prob["Id"].isin(set(df["Id"]))]
                                .assign(classe=AFFINAGE[k]))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        paquet = pd.concat(morceaux, ignore_index=True)
    for c in ["derniere_preuve", "police_fin", "tache_terminee", "rendez_vous",
              "dossier_onedrive"]:
        if c not in paquet.columns:  # dossier_onedrive : absent sans inventaire OneDrive
            paquet[c] = None
        paquet[c] = pd.to_datetime(paquet[c], errors="coerce").dt.date

    conn = sqlite3.connect(RACINE / config.DB)
    a = pd.read_sql("SELECT Id, OwnerId, Statut_du_Compte__c AS statut, "
                    "Societe_traitante__c AS societe, Departement_ac__c AS dep_compte, "
                    "Departement__pc AS dep_personne, LastName, "
                    "COALESCE(NULLIF(TRIM(PersonMailingPostalCode), ''), BillingPostalCode) AS npa, "
                    "COALESCE(NULLIF(TRIM(PersonMailingStreet), ''), BillingStreet) AS rue "
                    "FROM staging_account", conn).set_index("Id")
    liens = pd.read_sql("SELECT Primary_Account__c AS x, Secondary_Account__c AS y, "
                        "Main_Relation__c AS rel FROM staging_accountpartner "
                        "WHERE Primary_Account__c IS NOT NULL AND Secondary_Account__c IS NOT NULL",
                        conn)
    u = pd.read_sql("SELECT Id, Name, IsActive FROM staging_user", conn).set_index("Id")
    t = lire_activites(conn, "staging_task",
                       ["OwnerId", "ActivityDate", "CompletedDateTime", "IsClosed"])
    e = lire_activites(conn, "staging_event", ["OwnerId", "ActivityDate"])
    conn.close()
    paquet["statut_du_jour"] = paquet["Id"].map(a["statut"])
    change = paquet["statut_du_jour"] != "Actif"
    if change.any():
        print(f"⚠ {int(change.sum())} compte(s) ne sont plus Actifs depuis la qualification : "
              f"écartés (relancer qualifier_comptes_actifs.py pour une liste à jour)")
    paquet = paquet[~change].copy()

    # Dernière activité (tâche ou rendez-vous, jusqu'à aujourd'hui) d'un
    # conseiller privé ou externe, par compte
    auj = pd.Timestamp(datetime.now().date())
    ferme = t["IsClosed"].astype(str).str.lower().isin(["1", "true", "1.0"])
    t["d"] = pd.to_datetime(t["CompletedDateTime"].where(ferme, t["ActivityDate"])
                            .astype("string").str[:10], format="%Y-%m-%d", errors="coerce")
    e["d"] = pd.to_datetime(e["ActivityDate"].astype("string").str[:10],
                            format="%Y-%m-%d", errors="coerce")
    act = pd.concat([t[["AccountId", "OwnerId", "d"]], e[["AccountId", "OwnerId", "d"]]])
    act = act[act["OwnerId"].isin(CONSEILLERS_PRIVE + [CONSEILLER_EXTERNE])
              & (act["d"] <= auj)].sort_values("d")
    dernier = act.drop_duplicates("AccountId", keep="last").set_index("AccountId")["OwnerId"]

    # Le département (Pro, Med Pro, Privé…) est dans Departement_ac__c ou
    # Departement__pc ; la société traitante ne vaut que « Alpha » ou
    # « Beta » (constaté le 25.11).
    dep = paquet["Id"].map(a["dep_compte"].where(a["dep_compte"].notna()
                                                 & (a["dep_compte"].astype(str).str.strip() != ""),
                                                 a["dep_personne"]))
    dep = dep.fillna("").astype(str).str.strip().str.lower()
    print("Département des comptes du paquet :")
    print(dep.replace("", "(vide)").value_counts().rename(None).to_string())
    paquet["conseiller_Id"] = None
    paquet["attribution"] = ""
    # « Alpha Med » et « Alpha Med Pro » → conseiller Med Pro ;
    # « Alpha Privé-Med » suit la règle des privés (décision du 25.11).
    med = dep.str.contains("med") & ~dep.str.contains("priv")
    pro = dep.str.contains(r"\bpro\b") & ~med
    paquet.loc[pro, ["conseiller_Id", "attribution"]] = [CONSEILLER_PRO, "Alpha Pro"]
    paquet.loc[med, ["conseiller_Id", "attribution"]] = [CONSEILLER_MED_PRO, "Alpha Med Pro"]
    reste = ~pro & ~med
    der = paquet["Id"].map(dernier)
    paquet.loc[reste & der.notna(), "conseiller_Id"] = der
    paquet.loc[reste & der.notna(), "attribution"] = "dernière activité"
    externe = paquet["conseiller_Id"].eq(CONSEILLER_EXTERNE)
    paquet.loc[externe, "attribution"] = "conseiller externe : à vérifier"
    # Repli (décision du 25.11) : sans activité d'un conseiller privé
    # (fréquent pour un dormant), le PROPRIÉTAIRE du compte s'il est un
    # utilisateur actif — à confirmer ; le conseiller externe va à la direction.
    proprio = paquet["Id"].map(a["OwnerId"])
    actifs_u = set(u.index[u["IsActive"].astype(str).str.lower().isin(["1", "true", "1.0"])])
    repli = reste & der.isna() & proprio.isin(actifs_u)
    paquet.loc[repli, "conseiller_Id"] = proprio[repli]
    paquet.loc[repli, "attribution"] = "propriétaire du compte (à confirmer)"
    # Repli 2 (règle du 30.11) : propriétaire INACTIF (ancien conseiller) →
    # le conseiller de la FAMILLE : dernière activité d'un conseiller privé
    # sur un membre (lien familial ou même nom + NPA + rue), à défaut son
    # propriétaire s'il est actif. À confirmer.
    fam = liens[liens["rel"].map(norm).str.contains(RE_FAMILLE, regex=True)]
    paires = pd.concat([fam.rename(columns={"x": "moi", "y": "autre"})[["moi", "autre"]],
                        fam.rename(columns={"y": "moi", "x": "autre"})[["moi", "autre"]]])
    cle = a["LastName"].map(norm) + "|" + a["npa"].map(norm) + "|" + a["rue"].map(norm)
    ok_cle = (a["LastName"].map(norm) != "") & (a["npa"].map(norm) != "") \
        & (a["rue"].map(norm) != "")
    foyer = pd.DataFrame({"autre": cle[ok_cle].index, "_c": cle[ok_cle].to_numpy()})
    moi = pd.DataFrame({"moi": paquet["Id"], "_c": paquet["Id"].map(cle.where(ok_cle))}) \
        .dropna()
    paires = pd.concat([paires, moi.merge(foyer, on="_c")[["moi", "autre"]]])
    paires = paires[(paires["moi"] != paires["autre"]) & paires["moi"].isin(set(paquet["Id"]))]
    paires["cons"] = paires["autre"].map(dernier)
    paires["prop"] = paires["autre"].map(a["OwnerId"])
    paires.loc[~paires["prop"].isin(actifs_u), "prop"] = None
    paires["choix"] = paires["cons"].fillna(paires["prop"])
    paires = paires[paires["choix"].notna() & (paires["choix"] != CONSEILLER_EXTERNE)]
    famille = paires.drop_duplicates("moi").set_index("moi")["choix"]
    fam_c = paquet["Id"].map(famille)
    par_fam = reste & der.isna() & ~repli & fam_c.notna()
    paquet.loc[par_fam, "conseiller_Id"] = fam_c[par_fam]
    paquet.loc[par_fam, "attribution"] = "conseiller de la famille (à confirmer)"
    paquet.loc[reste & der.isna() & ~repli & ~par_fam,
               "attribution"] = "aucun conseiller trouvé : à attribuer"
    est_actif = u["IsActive"].astype(str).str.lower().isin(["1", "true", "1.0"]).to_dict()
    inactif = ~paquet["conseiller_Id"].map(lambda i: bool(est_actif.get(i, False)))
    paquet.loc[paquet["conseiller_Id"].notna() & inactif & ~externe,
               "attribution"] = "conseiller inactif : à attribuer"
    actif = paquet["conseiller_Id"].notna() & ~inactif & ~externe
    paquet["OwnerId"] = paquet["conseiller_Id"]

    h = f"{datetime.now():%Y%m%d_%H%M}"
    dossier = RACINE / "reports" / f"a_statuer_{h}"
    dossier.mkdir(parents=True, exist_ok=True)
    index = []
    for owner, df in paquet[actif].groupby("OwnerId"):
        df = df.sort_values(["classe", "Name"])
        ecrire(df, dossier / f"a_statuer_{owner}.xlsx",
               f"Clients à statuer — {len(df)} compte(s) — {datetime.now():%d.%m.%Y}")
        index.append({"OwnerId": owner, "conseiller": u["Name"].get(owner, owner),
                      "fichier": f"a_statuer_{owner}.xlsx", "comptes": len(df),
                      **df["classe"].value_counts().to_dict()})
    orph = paquet[~actif].sort_values(["attribution", "classe", "Name"])
    if len(orph):
        ecrire(orph, dossier / "a_statuer_direction.xlsx",
               f"Clients à statuer sans conseiller sûr (externe, inactif ou introuvable) "
               f"— {len(orph)} compte(s) — voir la colonne « Attribué par »")
        index.append({"OwnerId": "(inactifs)", "conseiller": "DIRECTION",
                      "fichier": "a_statuer_direction.xlsx", "comptes": len(orph),
                      **orph["classe"].value_counts().to_dict()})
    idx = pd.DataFrame(index).fillna(0)
    idx.to_excel(dossier / "index.xlsx", index=False)

    # Fichier de CONTRÔLE (pour toi, jamais envoyé) : tous les comptes, avec
    # le conseiller retenu, la façon dont il a été trouvé et le fichier de
    # destination — pour vérifier la distribution avant l'envoi.
    paquet["departement"] = dep
    paquet["proprietaire_compte"] = proprio.map(u["Name"]).fillna(proprio)
    paquet["conseiller_retenu"] = paquet["conseiller_Id"].map(u["Name"])
    paquet["fichier_destination"] = [f"a_statuer_{o}.xlsx" if ok else "a_statuer_direction.xlsx"
                                     for o, ok in zip(paquet["conseiller_Id"], actif)]
    controle = paquet[["fichier_destination", "conseiller_retenu", "attribution",
                       "departement", "proprietaire_compte"] + COLONNES] \
        .sort_values(["fichier_destination", "classe", "Name"])
    with pd.ExcelWriter(dossier / "CONTROLE_tous_les_comptes.xlsx", engine="openpyxl") as w:
        controle.to_excel(w, sheet_name="tous", index=False)
        pd.crosstab(paquet["conseiller_retenu"].fillna("(direction)"),
                    paquet["attribution"], margins=True, margins_name="TOTAL") \
            .to_excel(w, sheet_name="conseiller_x_attribution")
        pd.crosstab(paquet["departement"].replace("", "(vide)"),
                    paquet["conseiller_retenu"].fillna("(direction)"), margins=True,
                    margins_name="TOTAL").to_excel(w, sheet_name="departement_x_conseiller")
        idx.to_excel(w, sheet_name="index", index=False)
        ws = w.sheets["tous"]
        ws.freeze_panes = "D2"
        ws.auto_filter.ref = ws.dimensions

    # Console : comptages seulement (aucun nom de client ni de conseiller)
    print(f"Paquet à statuer : {len(paquet)} comptes")
    print(paquet["classe"].value_counts().to_string())
    print(f"\nFichiers conseillers : {int((idx['conseiller'] != 'DIRECTION').sum())} ; "
          f"comptes par fichier : min {int(idx['comptes'].min())}, "
          f"max {int(idx['comptes'].max())}")
    print("\nAttribution :")
    print(paquet["attribution"].value_counts().to_string())
    print(f"Fichier direction : {len(orph)} comptes")
    if len(orph):
        anc = orph["Id"].map(a["OwnerId"])
        print("  par propriétaire du compte (Id ; actif ?) :")
        for o, n_ in anc.value_counts().head(8).items():
            print(f"    {o}  {'actif' if est_actif.get(o, False) else 'inactif'}  {n_:>4}")
        print("  par département : " + ", ".join(
            f"{k or '(vide)'} {v}" for k, v in dep[orph.index].value_counts().items()))
    print(f"\n→ {dossier}  (index.xlsx = à qui envoyer quel fichier ; "
          f"CONTROLE_tous_les_comptes.xlsx = pour toi, jamais envoyé ; tout est hors Git)")
    return 0


if __name__ == "__main__":
    sys.exit(main())