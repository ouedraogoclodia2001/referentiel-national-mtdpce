# -*- coding: utf-8 -*-
"""
Outils communs des tests automatiques du Référentiel national d'indicateurs.

Lancement (depuis le dossier des scripts) :
  python lancer.py --tests        lance l'API si besoin, puis pytest
  python -m pytest tests -q       si l'API tourne déjà

Les tests lisent la base réelle à travers l'API (lecture seule). Le modèle de langage est remplacé par un faux
client Ollama programmable : aucun modèle n'est nécessaire, et les réponses « inventées » sont reproductibles.
tests/test_modele_reel.py interroge le vrai modèle et ne s'exécute que sur demande (voir ce fichier).
"""
import importlib.util
import json
import re
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

DOSSIER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DOSSIER))            # les scripts chargés par les tests importent outils_csv, leur voisin
API_URL = os.environ.get("RNI_API_URL", "http://127.0.0.1:8000")


def _api_repond():
    try:
        return requests.get(API_URL + "/indicateurs", params={"limite": 1}, timeout=5).status_code == 200
    except requests.RequestException:
        return False


@pytest.fixture(scope="session")
def api():
    """URL de l'API. Si elle ne tourne pas, 02_api_referentiel.py est lancé le temps des tests."""
    if _api_repond():
        yield API_URL
        return
    processus = subprocess.Popen([sys.executable, str(DOSSIER / "02_api_referentiel.py")], cwd=DOSSIER,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fin = time.time() + 40
    while time.time() < fin and processus.poll() is None and not _api_repond():
        time.sleep(0.5)
    if not _api_repond():
        processus.kill()
        pytest.skip(f"API injoignable sur {API_URL} : vérifier PostgreSQL et le fichier .env (python lancer.py).")
    yield API_URL
    processus.terminate()


@pytest.fixture(scope="session")
def lire(api):
    """lire(chemin, **params) -> (code HTTP, corps JSON)."""
    def _lire(chemin, **params):
        r = requests.get(api + chemin, params=params, timeout=60)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    return _lire


@pytest.fixture(scope="session")
def module_agent(api):
    spec = importlib.util.spec_from_file_location("agent_gouvernemental", DOSSIER / "03_agent_gouvernemental.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.API_URL = api
    module.VERBEUX = False
    return module


class FauxOllama:
    """Remplace la bibliothèque ollama. `scenario(messages, n)` retourne le message de l'assistant au n-ième appel :
    un texte, ou une liste d'appels d'outils [(nom, arguments), ...], ou lève une exception."""

    def __init__(self, scenario):
        self.scenario = scenario
        self.appels = []                 # arguments reçus par chat(), pour vérification (hors tri de pertinence)
        self.appels_juge = []            # appels du tri de pertinence (format="json")
        self.juge = None                 # juge(texte du message, identifiants candidats) -> identifiants retenus, ou texte brut

    def Client(self, host=None):
        return self

    def chat(self, **kwargs):
        if kwargs.get("format") == "json":               # tri de pertinence : par défaut, tous les candidats sont retenus
            self.appels_juge.append(kwargs)
            texte = kwargs["messages"][-1]["content"]
            candidats = re.findall(r"^- (BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}) \|", texte, re.M)
            sortie = self.juge(texte, candidats) if self.juge else candidats
            contenu = sortie if isinstance(sortie, str) else json.dumps({"pertinents": sortie, "motif": "test"})
            return {"message": {"role": "assistant", "content": contenu}}
        self.appels.append(kwargs)
        sortie = self.scenario(kwargs["messages"], len(self.appels))
        if isinstance(sortie, list):
            return {"message": {"role": "assistant", "content": "",
                                "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in sortie]}}
        return {"message": {"role": "assistant", "content": sortie}}


@pytest.fixture
def agent(module_agent, monkeypatch):
    """agent(scenario) installe un faux Ollama et retourne (module de l'agent, faux client)."""
    def installer(scenario):
        faux = FauxOllama(scenario if callable(scenario) else (lambda messages, n: scenario))
        monkeypatch.setattr(module_agent, "ollama", faux)
        return module_agent, faux
    return installer
