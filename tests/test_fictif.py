"""Le pipeline tourne de bout en bout sur la base fictive, sans Salesforce."""
import re
import sqlite3
from datetime import date

import pandas as pd
import pytest

import creer_vues
import quality_checks
from extract_salesforce import OBJETS
from fictif.generer_extraction import generer
from load import charger, creer_index
from run_pipeline import empreinte

REF = date(2026, 12, 7)


@pytest.fixture(scope="module")
def donnees():
    return generer(n_comptes=800, graine=1, ref=REF)


@pytest.fixture(scope="module")
def conn(donnees):
    c = sqlite3.connect(":memory:")
    charger(donnees, c)
    creer_index(c)
    assert creer_vues.creer(c, verbeux=False)
    yield c
    c.close()


def test_memes_colonnes_que_lextraction(donnees):
    for objet, champs in OBJETS.items():
        assert list(donnees[objet].columns) == champs, objet


def test_generation_reproductible():
    a, b = generer(200, graine=3, ref=REF), generer(200, graine=3, ref=REF)
    for objet in a:
        pd.testing.assert_frame_equal(a[objet], b[objet])


def test_aucun_identifiant_reel(donnees):
    ids = pd.concat([df["Id"] for df in donnees.values()]).dropna()
    assert ids.str.contains("FAKE|CIE").all()
    assert not ids.str.match(r"^00[15]Vj|^0017R").any()


def test_toutes_les_regles_sont_evaluees(conn):
    synthese, _ = quality_checks.executer(conn)
    assert len(synthese) == len(quality_checks.REGLES)
    assert (synthese["Verdict"] != "NON ÉVALUÉE").all(), \
        synthese.loc[synthese["Verdict"] == "NON ÉVALUÉE", "Règle"].tolist()


def test_les_defauts_injectes_sont_trouves(conn):
    synthese, _ = quality_checks.executer(conn)
    alertes = set(synthese.loc[synthese["Verdict"] == "ALERTE", "Règle"])
    assert {"Q07", "Q12", "Q16", "Q17", "Q18"} <= alertes


def test_chargement_idempotent(donnees):
    c = sqlite3.connect(":memory:")
    empreintes = []
    for _ in range(2):
        charger(donnees, c)
        creer_index(c)
        empreintes.append(empreinte(c))
    assert empreintes[0] == empreintes[1]


def test_marqueurs_et_rafales_presents(donnees):
    t = donnees["Task"]
    assert (t["ActivityDate"].fillna("").str[:4] >= "2090").sum() > 0
    minute = t["CompletedDateTime"].dropna().str[:16]
    assert minute.value_counts().max() >= 20
    assert t["Subject"].fillna("").map(lambda s: bool(re.match(r"NR\d", s))).sum() > 0


def test_historique_simule_idempotent(conn):
    from datetime import datetime
    from fictif.generer_historique import JOURS, MARQUE, completer
    synthese, _ = quality_checks.executer(conn)
    quand = datetime(2026, 12, 7, 12, 0)
    for _ in range(2):                      # rejouer ne duplique pas
        completer(conn, synthese, quand)
    h = pd.read_sql("SELECT execution, Commentaire FROM fait_qualite", conn)
    simules = h[h["Commentaire"] == MARQUE]
    assert simules["execution"].nunique() == len(JOURS)
    assert len(simules) == len(JOURS) * len(synthese)