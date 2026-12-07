"""
Extraction des objets Salesforce vers des DataFrames pandas.
La connexion vient de salesforce_connexion.py, le chargement de load.py.
"""

import sqlite3
import pandas as pd
from load import charger, creer_index
from config import DB


def extraire(sf, objet, champs):
    """Extrait un objet Salesforce et retourne un DataFrame pandas."""
    requete = f"SELECT {', '.join(champs)} FROM {objet}"
    resultat = sf.query_all(requete)

    df = pd.DataFrame(resultat["records"])
    if "attributes" in df.columns:
        df = df.drop(columns=["attributes"])

    print(f"{objet:<20} : {len(df):>6} lignes extraites")
    return df


# Configuration centralisée : un seul endroit à modifier
OBJETS = {
    "Account": ["Id", "Statut_du_Compte__c", "Titulaire_du_Compte__c", "Type", "Statut__c", "Etat_civil__pc", "PersonTitle", "Salutation", "Name", "FirstName", "LastName", "RecordTypeId", "IsPersonAccount", "PersonBirthdate", "Contact__c", "AccountSource", "Lead_Source__c", "PersonLeadSource", "Description", "Notes_complementaires__c", "Pays__c", "BillingCountry", "Canton__c", "BillingPostalCode", "BillingCity", "BillingStreet", "ShippingCountry", "ShippingPostalCode", "ShippingCity", "ShippingStreet", "PersonMailingCountry", "PersonMailingPostalCode", "PersonMailingCity", "PersonMailingStreet", "PersonOtherCountry", "PersonOtherPostalCode", "PersonOtherCity", "PersonOtherStreet", "Commentaires_Adresses__c", "PersonEmail", "Adresse_e_mail_secondaire__c", "Business_Email__c", "Phone", "PersonHomePhone", "PersonMobilePhone", "Telephone_Mobile_2__c", "Nationality__pc", "Nationality_2__pc", "Permis_de_sejour__pc", "Correspondance__c", "OwnerId", "Nom_Apporteur_d_affaire_Pro__c", "Nom_Apporteur_d_affaires__pc", "Nom_Recommandeur__pc", "Recommandation__c", "Societe_traitante__c", "Societe_traitante__pc", "Departement__pc", "Departement_ac__c", "LPP_existante__pc", "LPP_Nom_de_la_caisse__pc", "Nom_Medecin_de_Famille__c", "Invest__c", "Montant_deja_investi__c", "Cabinet__c", "Employeur__pc", "Epargne_actuelle__c", "Diplome_Universitaire__pc", "Niveau_de_formation__pc", "Profession__pc", "Industry", "Domaine__c", "Specialite__c", "Loisirs_longtext__pc", "Sport_a_risque__pc", "Societes_indesirables__pc", "Commission__c", "Commission_Active__c", "Controles_Qualites_Realises__c", "Date_debut_assistanat__c", "Date_debut_assistanat__pc", "Dossier_jour__c", "Decede__pc", "User__c", "ParentId", "Rating", "CreatedDate", "LastModifiedDate"],

    "Contact": ["Id", "AccountId", "FirstName", "LastName", "Birthdate", "MailingCountry", "MailingPostalCode", "MailingCity", "MailingStreet", "OtherCountry", "OtherPostalCode", "OtherCity", "OtherStreet", "Email", "Phone", "HomePhone", "MobilePhone", "Societe_traitante__c", "Departement__c", "Diplome_Universitaire__c", "Decede__c", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "Opportunity": ["Id", "AccountId", "Police__c", "Name", "Type", "Produit__c", "Departement_Beneficiaire_Police__c", "LeadSource", "Description", "Amount", "CloseDate", "StageName", "ForecastCategoryName", "Probability", "ROI_Analysis_Completed__c", "Commission_Split_Type__c", "SyncedQuoteId", "Discovery_Completed__c", "CampaignId", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "Contract__c": ["Id", "Account__c", "Name", "N_de_Contrat__c", "N_de_Police__c", "Type_d_assurance__c", "Produit__c", "Status__c", "StartDate__c", "EndDate__c", "Echeance_principale__c", "Date_de_resiliation__c", "Notes_complementaires__c", "Departement_Beneficiaire_Commission__c", "Apporteur_d_affaires__c", "Supplier__c", "Commission_Price_Book__c", "Modele__c", "Contrat_interne__c", "N_de_Matricule__c", "N_de_Plaque__c", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "User": ["Id", "Name", "Username", "Email", "IsActive"],

    "RecordType": ["Id", "Name", "DeveloperName", "SobjectType", "IsActive"],

    "Quote": ["Id", "QuoteNumber", "Name", "AccountId", "Nom_du_produit__c", "Commission_Price_Book__c", "Montant_total__c", "OpportunityId", "Status", "TotalPrice", "GrandTotal", "ExpirationDate", "Description", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "Event": ["Id", "RecordTypeId", "Type_d_Entretien__c", "Statut_de_l_Entretien__c", "Type", "EventSubtype", "AccountId", "Departement_traitant__c", "WhatId", "WhoId", "Subject", "IsAllDayEvent", "ActivityDateTime", "ActivityDate", "StartDateTime", "EndDateTime", "EndDate", "DurationInMinutes", "Location", "Location__c", "Description", "ReminderDateTime", "IsReminderSet", "WhoCount", "WhatCount", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "Task": ["Id", "RecordTypeId", "Type", "TaskSubtype", "Departement_traitant__c", "AccountId", "WhatId", "WhoId", "Subject", "ActivityDate", "Location__c", "Status", "Priority", "IsHighPriority", "Commentaire__c", "Description", "CallDurationInSeconds", "CallType", "CallDisposition", "IsReminderSet", "WhoCount", "WhatCount", "CompletedDateTime", "IsClosed", "IsArchived", "CreatedById", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "Lead": ["Id", "Departement__c", "FirstName", "LastName", "Company", "Title", "Country", "PostalCode", "City", "Street", "Email", "Phone", "MobilePhone", "Status", "Echeance__c", "Date_debut_assistanat_1__c", "Date_e_debut_d_assistanat__c", "Nom_Recommandeur__c", "LeadSource", "Rating", "Produit__c", "ConvertedAccountId", "ConvertedContactId", "ConvertedOpportunityId", "Is_apporteur_d_affaire_Linked__c", "Nom_Apporteur_d_affaires__c", "Date_d_appel_comm__c", "Qualification_appel__c", "Horaire_dappel__c", "Apporteur_d_affaires__c", "Profession__c", "Specialite__c", "Date_de_naissance__c", "Contact__c", "Import_Code__c", "Statut_du_Compte__c", "Adresse_e_mail_Entreprise__c", "Responsable__c", "Statut__c", "Correspondance__c", "Societe_traitante__c", "Recommandation__c", "Telephone_Mobile_2__c", "Deja_Client__c", "Commentaires__c", "Conseiller_concerne__c", "Type_de_RDV__c", "Lieu_du_RDV__c", "OwnerId", "CreatedDate", "LastModifiedDate"],

    "AccountPartner__c": ["Id", "Name", "Primary_Account__c", "Secondary_Account__c", "Main_Relation__c", "Lien_avec_medecin__c", "Primary_Account_Name__c", "Secondary_Account_Name__c", "CreatedDate", "LastModifiedDate"],

    "Commission_Price_Book__c": ["Id", "Name", "Friendly_Name__c", "Compagnie_d_assurance_Name__c", "Compagnie_d_assurance_Id__c", "Produit_Name__c", "Produit_Id__c", "Product__c", "Account__c", "Reference_Year__c", "Active__c", "Automation_Status__c", "Product_Check__c", "CreatedDate", "LastModifiedDate"],

    "EmailMessage": ["Id", "RelatedToId", "ActivityId", "MessageDate", "Incoming", "Status", "CreatedDate"],

    "EmailMessageRelation": ["Id", "EmailMessageId", "RelationId", "RelationType", "CreatedDate"],

    "TaskRelation": ["Id", "TaskId", "RelationId", "IsWhat", "CreatedDate"]

}


def extraire_tout(sf):
    """Extrait tous les objets de OBJETS et retourne un dictionnaire de DataFrames."""
    donnees = {}
    for objet, champs in OBJETS.items():
        try:
            donnees[objet] = extraire(sf, objet, champs)
        except Exception as erreur:
            print(f"{objet:<20} : ÉCHEC - {erreur}")
    return donnees


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from salesforce_connexion import connexion
    sf = connexion()
    donnees = extraire_tout(sf)

    conn = sqlite3.connect(DB)
    charger(donnees, conn)
    creer_index(conn)
    conn.close()

    print(f"\nBase écrite dans {DB}")