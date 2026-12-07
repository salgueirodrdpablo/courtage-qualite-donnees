import os
from dotenv import load_dotenv
from simple_salesforce import Salesforce

load_dotenv()

def connexion():
    """Établit une connexion à Salesforce et retourne l'objet Salesforce."""
    return Salesforce(
        username=os.environ["SF_USERNAME"],
        consumer_key=os.environ["SF_CONSUMER_KEY"],
        privatekey_file="server.key",
    )