"""
Définitions partagées par tous les scripts d'analyse.
Modifier ici — et nulle part ailleurs — les champs et filtres métier.

Convention d'alias, valable pour toutes les expressions :
    a.  = staging_account (le compte analysé)
    x.  = staging_account (un compte lié)
    c.  = staging_contact
    k.  = staging_contract
    t.  = staging_task
    u.  = staging_user
Une requête qui utilise ces expressions doit aliaser ses tables ainsi.

Révision du 12.10.2026 : périmètre aligné sur les vues de 00_vues.sql,
statuts comparés en casse exacte (LOWER ne traite pas les majuscules
accentuées), canal de correspondance sorti du périmètre, joignabilité
d'un compte lié alignée sur v_q01_injoignables.

Révision du 14.10.2026 : ajout des statuts de tâche (Q16 et Q17). Le
paramétrage de la liste de choix Task.Status a été vérifié directement
dans Salesforce — voir le commentaire du bloc TÂCHES.
"""

import sqlite3

DB = "data/courtage.db"

# ══════════════════════════════════════════════════════════
# CHAMPS DE CONTACT
# ══════════════════════════════════════════════════════════
CHAMPS_MAIL = ["PersonEmail", "Adresse_e_mail_secondaire__c", "Business_Email__c"]
CHAMPS_TEL  = ["Phone", "PersonHomePhone", "PersonMobilePhone", "Telephone_Mobile_2__c"]

CHAMPS_MAIL_CONTACT = ["Email"]
CHAMPS_TEL_CONTACT  = ["Phone", "MobilePhone", "HomePhone"]

# Blocs d'adresse : (rue, NPA, ville, pays)
BLOCS_ADRESSE = {
    "Billing":       ("BillingStreet", "BillingPostalCode", "BillingCity", "BillingCountry"),
    "Shipping":      ("ShippingStreet", "ShippingPostalCode", "ShippingCity", "ShippingCountry"),
    "PersonMailing": ("PersonMailingStreet", "PersonMailingPostalCode",
                      "PersonMailingCity", "PersonMailingCountry"),
    "PersonOther":   ("PersonOtherStreet", "PersonOtherPostalCode",
                      "PersonOtherCity", "PersonOtherCountry"),
}

# ══════════════════════════════════════════════════════════
# FILTRES MÉTIER — validés avec le métier
# ══════════════════════════════════════════════════════════

# ⚠️ CASSE EXACTE OBLIGATOIRE, telle qu'écrite dans la liste de choix
# Salesforce. On ne passe PAS par LOWER() : SQLite ne met en minuscules
# que l'ASCII, donc LOWER('À l'étranger') garde son À majuscule et la
# comparaison échoue en silence. C'est ce qui faisait perdre 26 comptes.
# afficher_statuts() signale toute valeur listée ici absente de la base.
STATUTS_ACTIFS = ["Actif", "En négociation", "À l'étranger"]
STATUTS_NE_PAS_CONTACTER = ["Ne_pas_contacter"]

# Jeux d'essai à écarter. « INACTI » couvre INACTIF et INACTIVE.
# Comparés via UPPER() : ces motifs sont purement ASCII, donc sans risque.
MOTS_EXCLUS = ["SAMPLE", "TEST", "INACTI"]

# Les comptes dont l'Id commence par ce préfixe sont les COMPAGNIES
# D'ASSURANCE PARTENAIRES, stockées comme des comptes. Ce ne sont pas des
# clients : elles n'entrent dans aucun contrôle de qualité client. Elles
# constituent en revanche le référentiel des compagnies, utile pour
# normaliser Supplier__c (texte libre).
PREFIXE_COMPAGNIES = "001CIE0000"

# Avant cette date, la base ne contenait que des comptes de test.
# Les premiers comptes réels arrivent le 01.09.2023.
# ATTENTION : CreatedDate est une date-HEURE Salesforce, de la forme
# 2023-09-01T07:16:31.000+0000. Le suffixe « +0000 » (sans deux-points)
# n'est pas reconnu par les fonctions de date de SQLite : DATE() renvoie
# NULL sans erreur et toute comparaison devient fausse. D'où substr().
DATE_PREMIER_COMPTE_REEL = "2023-09-01"

# Canal de correspondance qui rend la joignabilité par téléphone ou e-mail
# pertinente. Toute AUTRE valeur renseignée signifie le courrier : le
# client est alors joignable même sans téléphone ni mail.
# Valeurs réellement présentes dans Correspondance__c — à mettre à jour si
# la liste de choix change :
#   SELECT COALESCE(NULLIF(TRIM(Correspondance__c),''),'(vide)') AS canal,
#          COUNT(*) FROM staging_account GROUP BY canal ORDER BY 2 DESC;
CANAUX_JOIGNABILITE = ["E-mail"]

# Statuts de police. Deux notions distinctes, à ne pas confondre :
#   ACTIVE   = la police produit ses effets (comptage de portefeuille)
#   EN_COURS = la police n'est ni résiliée ni clôturée, statut vide inclus
#              (périmètre des contrôles de complétude)
STATUTS_POLICE_ACTIVE   = ["Active", "Actif"]
STATUTS_POLICE_EN_COURS = ["Active", "Actif", "Contrôle Réception"]

# ──────────────────────────────────────────────────────────
# TÂCHES (objet Task) — règles Q16 et Q17
# ──────────────────────────────────────────────────────────
# Le statut est stocké en VALEUR API, jamais en libellé d'interface.
#
# Paramétrage de la liste de choix vérifié dans Salesforce le 14.10.2026 :
#   Valeurs ACTIVES     : Not Started, Open, Completed
#   Valeurs DÉSACTIVÉES : Terminé, In Progress, Non démarré
#
# Volumes constatés sur 74 042 tâches le 14.10.2026 :
#   Completed 65 828 | Not Started 5 048 | Non démarré 2 249
#   Open 809 | In Progress 108 | Terminé 0
#
# ⚠️ PIÈGE : « Terminé » est un libellé d'interface, désactivé et porté par
# zéro enregistrement. Un filtre Status != 'Terminé' n'exclut donc RIEN.
# C'est ce qui a fait transférer 175 tâches au lieu des seules tâches
# ouvertes lors de la réassignation du 07.10. Même signature que les
# pièges DATE() et LOWER() : aucune erreur levée, un résultat faux.
#
# « Non démarré » et « In Progress » sont désactivées mais encore portées
# par 2 357 tâches. Une valeur désactivée reste sur les enregistrements et
# reste écrivable par l'API et par un Flow : c'est de la donnée périmée,
# pas un défaut de paramétrage. Mesuré par Q17.
STATUTS_TACHE_CLOTUREE = [
    "Completed",    # seule valeur de clôture active
    "Terminé",      # désactivée, 0 enregistrement — conservée par sécurité
    "Terminée",
    "Closed",
]

# Valeurs désactivées encore présentes dans les données — population de Q17.
# N'ÉVOLUE QU'APRÈS vérification du paramétrage dans Salesforce.
STATUTS_TACHE_DESACTIVES = [
    "Non démarré",   # équivalent actif : Not Started
    "In Progress",   # équivalent actif : Open
    "Terminé",       # équivalent actif : Completed
]

# Statuts ouverts connus — sert uniquement à détecter les valeurs fantômes.
# Q16 ne s'appuie PAS sur cette liste : tout statut hors de
# STATUTS_TACHE_CLOTUREE est considéré comme ouvert, afin qu'une valeur
# nouvelle produise un faux positif visible plutôt qu'un oubli silencieux.
STATUTS_TACHE_OUVERTE_CONNUS = [
    "Not Started",
    "Open",
    "Non démarré",   # désactivée, mais sémantiquement ouverte
    "In Progress",   # désactivée, mais sémantiquement ouverte
]

# La hiérarchie de comptes (ParentId) est vide dans cette organisation :
# vérifié le 07.10.2026, zéro compte avec un parent. Le champ reste dans
# l'extraction — on ne retire jamais un champ de relation — mais les
# clauses de hiérarchie sont désactivées pour ne pas payer leur coût.
UTILISER_HIERARCHIE = False


# ══════════════════════════════════════════════════════════
# CONSTRUCTION DES EXPRESSIONS SQL
# ══════════════════════════════════════════════════════════
def litteral(valeur):
    """Échappe une valeur pour SQL : l'apostrophe se double."""
    return "'" + valeur.replace("'", "''") + "'"


def liste_sql(valeurs):
    """Liste SQL échappée, prête pour un IN (...)."""
    return ", ".join(litteral(v) for v in valeurs)


def au_moins_un(colonnes, prefixe="a."):
    """Au moins un des champs est renseigné."""
    if not colonnes:
        return "0"
    return " OR ".join(f"TRIM(COALESCE({prefixe}{c},'')) != ''" for c in colonnes)


def jour(champ, prefixe="a."):
    """Jour d'une date-heure Salesforce, sous forme 'AAAA-MM-JJ'.
    substr() et non DATE() : voir le commentaire de DATE_PREMIER_COMPTE_REEL."""
    return f"substr({prefixe}{champ}, 1, 10)"


class Contexte:
    """
    Expressions SQL construites à partir des colonnes réellement présentes
    en base. Instancier une fois par script, après ouverture de la connexion.
    """

    def __init__(self, conn, verbeux=True):
        self.conn = conn
        self.colonnes_account = self._colonnes("staging_account")
        self.colonnes_contact = self._colonnes("staging_contact")
        self.colonnes_task    = self._colonnes("staging_task")
        self.tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}

        self.mail_ok = [c for c in CHAMPS_MAIL if c in self.colonnes_account]
        self.tel_ok  = [c for c in CHAMPS_TEL  if c in self.colonnes_account]
        self.blocs_ok = {n: c for n, c in BLOCS_ADRESSE.items()
                         if all(x in self.colonnes_account for x in c)}
        self.a_partner = "staging_accountpartner" in self.tables
        self.a_hierarchie = (UTILISER_HIERARCHIE
                             and "ParentId" in self.colonnes_account)

        # Tâches : Status est requis pour Q16 et Q17, staging_user pour Q16.
        self.a_taches = "Status" in self.colonnes_task
        self.a_users  = "staging_user" in self.tables
        # Champs calculés Salesforce, ajoutés à l'extraction le 14.10.2026.
        # Absents tant que la ré-extraction n'a pas eu lieu : les contrôles
        # qui en dépendent doivent alors ressortir en NON ÉVALUÉE.
        self.a_isclosed   = "IsClosed" in self.colonnes_task
        self.a_isarchived = "IsArchived" in self.colonnes_task

        manquants = [c for c in CHAMPS_MAIL + CHAMPS_TEL
                     if c not in self.colonnes_account]

        if verbeux:
            if manquants:
                print(f"\n⚠️  Champs absents de l'extraction : {', '.join(manquants)}")
                print("   → ajoutez-les à OBJETS dans extract_salesforce.py\n")
            if not self.a_partner:
                print("⚠️  staging_accountpartner absent — liens partenaires désactivés\n")
            if not self.a_taches:
                print("⚠️  staging_task.Status absent — contrôles Q16/Q17 désactivés\n")
            elif not self.a_users:
                print("⚠️  staging_user absent — contrôle Q16 désactivé\n")
            print(f"Mails analysés      : {', '.join(self.mail_ok)}")
            print(f"Téléphones analysés : {', '.join(self.tel_ok)}")
            print(f"Blocs d'adresse     : {', '.join(self.blocs_ok) or 'aucun'}")
            print(f"Comptes liés        : "
                  f"{'AccountPartner__c' if self.a_partner else 'aucun'}"
                  f"{' + hiérarchie' if self.a_hierarchie else ''}")
            print(f"Périmètre           : "
                  f"{len(STATUTS_ACTIFS + STATUTS_NE_PAS_CONTACTER)} statuts, "
                  f"hors compagnies ({PREFIXE_COMPAGNIES}%), créés depuis le "
                  f"{DATE_PREMIER_COMPTE_REEL}, vivants")
            if self.a_taches:
                print(f"Tâches              : clôture = "
                      f"{len(STATUTS_TACHE_CLOTUREE)} valeurs, "
                      f"{len(STATUTS_TACHE_DESACTIVES)} valeurs désactivées suivies"
                      f"{', IsClosed disponible' if self.a_isclosed else ''}"
                      f"{', IsArchived disponible' if self.a_isarchived else ''}")

        self._construire()

    def _colonnes(self, table):
        try:
            return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            return set()

    def _construire(self):
        # ── Joignabilité du compte lui-même
        self.A_MAIL = au_moins_un(self.mail_ok)
        self.A_TEL  = au_moins_un(self.tel_ok)
        # Parenthésé : sans les parenthèses extérieures, un enchaînement
        # avec OR inverserait la logique par précédence d'opérateurs.
        self.INJOIGNABLE = f"(NOT ({self.A_TEL}) AND NOT ({self.A_MAIL}))"

        # ── Joignabilité via les contacts rattachés
        tel_c  = au_moins_un(CHAMPS_TEL_CONTACT, "c.")
        mail_c = au_moins_un(CHAMPS_MAIL_CONTACT, "c.")
        self.CONTACT_JOIGNABLE = f"(({tel_c}) OR ({mail_c}))"

        # ── Canal de correspondance
        # Appartient à la règle de joignabilité, pas au périmètre : un client
        # qui a demandé le courrier n'est pas « injoignable » faute d'e-mail.
        liste_canaux = ", ".join(litteral(c) for c in CANAUX_JOIGNABILITE)

        self.CANAL_JOIGNABILITE = (
            f"(TRIM(COALESCE(a.Correspondance__c,'')) = '' "
            f"OR TRIM(a.Correspondance__c) IN ({liste_canaux}))")

        self.PAR_COURRIER = "UPPER(COALESCE(a.Correspondance__c,'')) LIKE '%COURRIER%'"
        self.PAS_COURRIER = f"NOT ({self.PAR_COURRIER})"

        # ── Joignabilité d'un compte lié (alias x)
        a_mail_x = au_moins_un(self.mail_ok, "x.")
        a_tel_x  = au_moins_un(self.tel_ok, "x.")
        tel_cx   = au_moins_un(CHAMPS_TEL_CONTACT, "cx.")
        mail_cx  = au_moins_un(CHAMPS_MAIL_CONTACT, "cx.")

        # Même règle que v_q01_injoignables : un canal renseigné et différent
        # de E-mail signifie le courrier, donc le compte lié est une piste
        # même sans téléphone ni mail. Présuppose une adresse — garanti
        canal_postal_x = (f"(TRIM(COALESCE(x.Correspondance__c,'')) != '' "
                          f"AND TRIM(x.Correspondance__c) NOT IN ({liste_canaux}))")

        self.LIE_EXPLOITABLE = f"""(
            (({a_tel_x}) OR ({a_mail_x}))
            OR {canal_postal_x}
            OR EXISTS (SELECT 1 FROM staging_contact cx
                       WHERE cx.AccountId = x.Id AND (({tel_cx}) OR ({mail_cx})))
        )"""

        clause_partner = """
             OR EXISTS (SELECT 1 FROM staging_accountpartner p
                        WHERE (p.Primary_Account__c   = a.Id AND p.Secondary_Account__c = x.Id)
                           OR (p.Secondary_Account__c = a.Id AND p.Primary_Account__c   = x.Id))
        """ if self.a_partner else ""

        hierarchie = ("""
                x.Id = a.ParentId
             OR x.ParentId = a.Id
             OR (TRIM(COALESCE(a.ParentId,'')) != '' AND x.ParentId = a.ParentId)
        """ if self.a_hierarchie else " 0 ")

        self.LIAISON = f"({hierarchie} {clause_partner})"

        self.VIA_COMPTE_LIE = f"""EXISTS (
            SELECT 1 FROM staging_account x
            WHERE x.Id != a.Id AND {self.LIAISON} AND {self.LIE_EXPLOITABLE}
        )"""

        self.INJOIGNABLE_TOTAL = f"""(
            {self.INJOIGNABLE}
            AND NOT EXISTS (SELECT 1 FROM staging_contact c
                            WHERE c.AccountId = a.Id AND {self.CONTACT_JOIGNABLE})
            AND NOT {self.VIA_COMPTE_LIE}
        )"""

        # ── Briques du périmètre
        self.HORS_COMPAGNIES = (
            f"a.Id NOT LIKE {litteral(PREFIXE_COMPAGNIES + '%')}")

        self.NOM_PROPRE = "(" + " AND ".join(
            f"UPPER(COALESCE(a.Name,'')) NOT LIKE '%{m}%'" for m in MOTS_EXCLUS) + ")"

        # COALESCE et non « = 0 » seul : Decede__pc est un champ de
        # compte-personne, potentiellement nul sur les comptes entreprise.
        # Un « = 0 » strict les exclurait tous en silence.
        self.VIVANT = "(COALESCE(a.Decede__pc, 0) = 0)"

        self.APRES_COUPURE = (
            f"{jour('CreatedDate')} >= {litteral(DATE_PREMIER_COMPTE_REEL)}"
            if "CreatedDate" in self.colonnes_account else "1")

        # Comptes réels : ni compagnie, ni jeu d'essai, ni antérieurs à la
        # mise en service, ni décédés. Aucun filtre de statut — c'est la
        # population de référence du contrôle « comptes sans statut ».
        # Équivalent SQL : v_compte_reel.
        self.COMPTE_REEL = (f"({self.HORS_COMPAGNIES} AND {self.NOM_PROPRE} "
                            f"AND {self.APRES_COUPURE} AND {self.VIVANT})")

        self.SANS_STATUT = "(TRIM(COALESCE(a.Statut_du_Compte__c,'')) = '')"

        # ── Filtres de statut
        self.STATUT_STANDARD = self.filtre_statut(STATUTS_ACTIFS)
        self.STATUT_ETENDU = self.filtre_statut(
            STATUTS_ACTIFS + STATUTS_NE_PAS_CONTACTER)

        # ── Le périmètre de travail — équivalent SQL : v_compte_perimetre
        self.PERIMETRE = f"({self.COMPTE_REEL} AND {self.STATUT_ETENDU})"

        # ── Polices
        self.POLICE_ACTIVE   = self.police_active()
        self.POLICE_EN_COURS = self.police_en_cours()

        self.POLICE_PROPRE = """EXISTS (
            SELECT 1 FROM staging_contract k WHERE k.Account__c = a.Id
        )"""
        self.POLICE_VIA_LIE = f"""EXISTS (
            SELECT 1 FROM staging_account x
            WHERE x.Id != a.Id AND {self.LIAISON}
              AND EXISTS (SELECT 1 FROM staging_contract k2 WHERE k2.Account__c = x.Id)
        )"""
        self.SANS_AUCUNE_POLICE = (
            f"(NOT {self.POLICE_PROPRE} AND NOT {self.POLICE_VIA_LIE})")

        # ── Tâches (alias t)
        # Équivalents SQL : v_q16_taches_proprietaire_inactif (TACHE_OUVERTE)
        #                   v_q17_statut_tache_desactive (STATUT_TACHE_PERIME)
        # La définition canonique de ces listes est dans 03_vues_complement.sql :
        # si tu modifies l'une, modifie l'autre.
        if self.a_taches:
            self.TACHE_CLOTUREE = (
                f"(TRIM(COALESCE(t.Status,'')) "
                f"IN ({liste_sql(STATUTS_TACHE_CLOTUREE)}))")
            # Volontairement une NÉGATION de la liste des statuts clos, et non
            # une liste de statuts ouverts : une valeur nouvelle ou inconnue
            # est alors comptée comme ouverte, donc visible, plutôt qu'ignorée.
            self.TACHE_OUVERTE = (
                f"(TRIM(COALESCE(t.Status,'')) "
                f"NOT IN ({liste_sql(STATUTS_TACHE_CLOTUREE)}))")
            self.STATUT_TACHE_PERIME = (
                f"(TRIM(COALESCE(t.Status,'')) "
                f"IN ({liste_sql(STATUTS_TACHE_DESACTIVES)}))")
        else:
            self.TACHE_CLOTUREE = "0"
            self.TACHE_OUVERTE = "0"
            self.STATUT_TACHE_PERIME = "0"

        # Contrôle indépendant de la liste ci-dessus : IsClosed est calculé
        # par Salesforce depuis le TYPE de statut, pas depuis son libellé.
        self.TACHE_CLOSE_SF = ("(COALESCE(t.IsClosed, 0) = 1)"
                               if self.a_isclosed else None)

        # Une tâche archivée n'est plus modifiable dans Salesforce : une
        # anomalie qui la concerne ne peut pas être corrigée, donc aucune
        # alerte ne doit la compter.
        self.TACHE_ARCHIVEE = ("(COALESCE(t.IsArchived, 0) = 1)"
                               if self.a_isarchived else None)
        self.TACHE_CORRIGEABLE = ("(COALESCE(t.IsArchived, 0) = 0)"
                                  if self.a_isarchived else "1")

        # Propriétaire parti (alias u = staging_user). COALESCE à 1 : un
        # utilisateur absent de l'extraction est présumé actif, pour ne pas
        # transformer un défaut d'extraction en anomalie métier.
        self.PROPRIETAIRE_INACTIF = ("(COALESCE(u.IsActive, 1) = 0)"
                                     if self.a_users else "0")

        # ── Adresses
        self.ADRESSE_COMPTE = self.a_une_adresse("a.")
        adresse_lie = self.a_une_adresse("x.")

        champs_adr_contact = ["MailingStreet", "MailingPostalCode", "MailingCity"]
        if all(c in self.colonnes_contact for c in champs_adr_contact):
            self.ADRESSE_CONTACT = """EXISTS (
                SELECT 1 FROM staging_contact ca
                WHERE ca.AccountId = a.Id
                  AND TRIM(COALESCE(ca.MailingStreet,'')) != ''
                  AND TRIM(COALESCE(ca.MailingPostalCode,'')) != ''
                  AND TRIM(COALESCE(ca.MailingCity,'')) != ''
            )"""
        else:
            self.ADRESSE_CONTACT = "0"

        self.ADRESSE_COMPTE_LIE = f"""EXISTS (
            SELECT 1 FROM staging_account x
            WHERE x.Id != a.Id AND {self.LIAISON} AND {adresse_lie}
        )"""

        self.SANS_AUCUNE_ADRESSE = f"""(
            NOT {self.ADRESSE_COMPTE}
            AND NOT {self.ADRESSE_CONTACT}
            AND NOT {self.ADRESSE_COMPTE_LIE}
        )"""

    # ── Helpers publics
    def filtre_statut(self, statuts, alias="a", inclure_vide=False):
        """Filtre sur Statut_du_Compte__c, en CASSE EXACTE.
        Pas de LOWER() : il ne traite pas les majuscules accentuées.
        inclure_vide=False par défaut : les comptes sans statut sont hors
        périmètre et relèvent de leur propre contrôle (Q05)."""
        liste = ", ".join(litteral(s) for s in statuts)
        cond = f"TRIM(COALESCE({alias}.Statut_du_Compte__c,'')) IN ({liste})"
        if inclure_vide:
            cond += f" OR TRIM(COALESCE({alias}.Statut_du_Compte__c,'')) = ''"
        return f"({cond})"

    def police_active(self, alias="k"):
        """La police produit ses effets."""
        liste = ", ".join(litteral(s) for s in STATUTS_POLICE_ACTIVE)
        return f"(TRIM(COALESCE({alias}.Status__c,'')) IN ({liste}))"

    def police_en_cours(self, alias="k"):
        """La police n'est ni résiliée ni clôturée. Statut vide inclus :
        une police sans statut est traitée comme potentiellement en cours,
        sinon les contrôles de complétude passeraient à côté."""
        liste = ", ".join(litteral(s) for s in STATUTS_POLICE_EN_COURS)
        return (f"(TRIM(COALESCE({alias}.Status__c,'')) IN ({liste}) "
                f"OR TRIM(COALESCE({alias}.Status__c,'')) = '')")

    def tache_ouverte(self, alias="t"):
        """Tâche non clôturée. Négation de la liste des statuts clos :
        tout statut inconnu est traité comme ouvert, donc visible."""
        liste = ", ".join(litteral(s) for s in STATUTS_TACHE_CLOTUREE)
        return f"(TRIM(COALESCE({alias}.Status,'')) NOT IN ({liste}))"

    def bloc_complet(self, champs, prefixe="a."):
        rue, npa, ville, _ = champs
        return (f"(TRIM(COALESCE({prefixe}{rue},'')) != '' "
                f"AND TRIM(COALESCE({prefixe}{npa},'')) != '' "
                f"AND TRIM(COALESCE({prefixe}{ville},'')) != '')")

    def bloc_partiel_global(self, prefixe="a."):
        """Au moins un champ d'adresse renseigné, dans n'importe quel bloc."""
        if not self.blocs_ok:
            return "0"
        return "(" + " OR ".join(
            au_moins_un(list(champs), prefixe) for champs in self.blocs_ok.values()
        ) + ")"

    def adresse_complete_globale(self, prefixe="a."):
        """Au moins un bloc d'adresse complet."""
        return self.a_une_adresse(prefixe)

    def a_une_adresse(self, prefixe="a."):
        if not self.blocs_ok:
            return "0"
        return "(" + " OR ".join(
            self.bloc_complet(c, prefixe) for c in self.blocs_ok.values()) + ")"

    def afficher_statuts(self):
        """Contrôle : quelles valeurs existent, lesquelles sont retenues.
        Signale les valeurs listées dans config mais ABSENTES de la base —
        une faute de casse se verrait immédiatement ici."""
        import pandas as pd
        print("\nValeurs de Statut_du_Compte__c présentes en base :")
        df = pd.read_sql("""
            SELECT COALESCE(NULLIF(TRIM(Statut_du_Compte__c),''),'(vide)') AS statut,
                   COUNT(*) AS n
            FROM staging_account GROUP BY statut ORDER BY n DESC
        """, self.conn)
        retenus = STATUTS_ACTIFS + STATUTS_NE_PAS_CONTACTER
        presents = set(df["statut"])
        for _, r in df.iterrows():
            ok = r["statut"] in retenus
            print(f"   {'✓' if ok else ' '} {r['statut']:<34} {r['n']:>6}")
        print("   (✓ = dans le périmètre de travail ; les comptes sans statut")
        print("    en sont exclus et relèvent du contrôle Q05)")

        fantomes = [s for s in retenus if s not in presents]
        if fantomes:
            print(f"\n   ⚠️  Valeurs listées dans config.py mais ABSENTES de la "
                  f"base : {', '.join(fantomes)}")
            print("       Faute de casse ou d'orthographe probable — le filtre")
            print("       les ignore en silence et le périmètre est faux.")

    def afficher_statuts_police(self):
        """Même contrôle sur Status__c des polices."""
        import pandas as pd
        print("\nValeurs de Status__c (polices) présentes en base :")
        df = pd.read_sql("""
            SELECT COALESCE(NULLIF(TRIM(Status__c),''),'(vide)') AS statut,
                   COUNT(*) AS n
            FROM staging_contract GROUP BY statut ORDER BY n DESC
        """, self.conn)
        for _, r in df.iterrows():
            marques = []
            if r["statut"] in STATUTS_POLICE_ACTIVE:
                marques.append("active")
            if r["statut"] in STATUTS_POLICE_EN_COURS or r["statut"] == "(vide)":
                marques.append("en cours")
            print(f"   {r['statut']:<34} {r['n']:>6}   {', '.join(marques)}")

    def afficher_statuts_tache(self):
        """Même contrôle sur Status des tâches.
        Signale deux choses distinctes : les valeurs inconnues de config.py
        (comptées comme ouvertes par défaut) et les valeurs désactivées
        encore portées par des enregistrements (population de Q17)."""
        import pandas as pd
        if not self.a_taches:
            print("\n⚠️  staging_task.Status absent — contrôle impossible")
            return None

        print("\nValeurs de Status (tâches) présentes en base :")
        df = pd.read_sql("""
            SELECT COALESCE(NULLIF(TRIM(Status),''),'(vide)') AS statut,
                   COUNT(*) AS n
            FROM staging_task GROUP BY statut ORDER BY n DESC
        """, self.conn)

        connus = set(STATUTS_TACHE_CLOTUREE) | set(STATUTS_TACHE_OUVERTE_CONNUS)
        for _, r in df.iterrows():
            marques = []
            if r["statut"] in STATUTS_TACHE_CLOTUREE:
                marques.append("clôturée")
            elif r["statut"] != "(vide)":
                marques.append("ouverte")
            if r["statut"] in STATUTS_TACHE_DESACTIVES:
                marques.append("DÉSACTIVÉE → Q17")
            if r["statut"] not in connus and r["statut"] != "(vide)":
                marques.append("INCONNUE de config.py")
            print(f"   {r['statut']:<34} {r['n']:>6}   {', '.join(marques)}")

        inconnus = [s for s in df["statut"]
                    if s not in connus and s != "(vide)"]
        if inconnus:
            print(f"\n   ⚠️  Statuts absents de config.py : {', '.join(inconnus)}")
            print("       Comptés comme OUVERTS par défaut. Vérifier le")
            print("       paramétrage de la liste de choix dans Salesforce.")

        perimes = [s for s in df["statut"] if s in STATUTS_TACHE_DESACTIVES]
        if perimes:
            print(f"\n   ⚠️  Valeurs désactivées encore portées par des "
                  f"enregistrements : {', '.join(perimes)}")
            print("       Candidates à une reprise de données (Q17). Vérifier")
            print("       d'abord avec v_q17_resume qu'il n'en est plus créé.")

        if "(vide)" in set(df["statut"]):
            print("\n   ⚠️  Des tâches ont un statut vide.")
        return df

    def afficher_canaux(self):
        """Valeurs réelles de Correspondance__c — toute valeur renseignée
        et différente de CANAUX_JOIGNABILITE est traitée comme du courrier."""
        import pandas as pd
        print("\nValeurs de Correspondance__c présentes en base :")
        df = pd.read_sql("""
            SELECT COALESCE(NULLIF(TRIM(Correspondance__c),''),'(vide)') AS canal,
                   COUNT(*) AS n
            FROM staging_account GROUP BY canal ORDER BY n DESC
        """, self.conn)
        for _, r in df.iterrows():
            if r["canal"] == "(vide)":
                note = "joignabilité évaluée"
            elif r["canal"] in CANAUX_JOIGNABILITE:
                note = "joignabilité évaluée"
            else:
                note = "traité comme courrier"
            print(f"   {r['canal']:<34} {r['n']:>6}   {note}")