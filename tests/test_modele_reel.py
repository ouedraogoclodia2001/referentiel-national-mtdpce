# -*- coding: utf-8 -*-
"""Essai de l'agent avec le VRAI modèle Ollama sur dix questions types. Ne s'exécute que sur demande :

  Windows (PowerShell) :  $env:RNI_MODELE_REEL = "1" ; python -m pytest tests/test_modele_reel.py -s
  Linux / macOS        :  RNI_MODELE_REEL=1 python -m pytest tests/test_modele_reel.py -s

Chaque question vérifie les garanties du programme (jamais de chiffre non sourcé affiché, données officielles
présentes) et affiche le commentaire du modèle pour relecture humaine. Le rapport complet est écrit dans
tests/rapport_modele_reel.md.
"""
import importlib.util
import os
from pathlib import Path

import pytest
import requests

DOSSIER = Path(__file__).resolve().parent.parent
RAPPORT = Path(__file__).resolve().parent / "rapport_modele_reel.md"
QUESTIONS = [
    ("Quelle est l'évolution de la longueur du réseau fibre optique ?", True),
    ("Évolution du débit de connectivité de l'administration de 2016 à 2023", True),
    ("Combien de bâtiments administratifs sont connectés au RESINA ? Donne l'évolution et la source.", True),
    ("Quelle est la cible PTA 2026 du linéaire de fibre optique posée et quelle est la série historique liée ?", True),
    ("Évolution du parc des abonnements à la téléphonie mobile", True),
    ("Évolution du parc des abonnements à internet", True),
    ("Fiche de BF_MTDPCE_INF_002", True),
    ("Quelles sont les alertes de cohérence et les métadonnées manquantes du domaine INF ?", False),
    ("Quel est le PIB du Japon en 2023 ?", False),
    ("zzzqqq xyzabc", False),
]

pytestmark = pytest.mark.skipif(os.environ.get("RNI_MODELE_REEL") != "1", reason="essai du vrai modèle : RNI_MODELE_REEL=1")


@pytest.fixture(scope="module")
def agent_reel(api):
    try:
        requests.get("http://127.0.0.1:11434/api/tags", timeout=5).raise_for_status()
    except requests.RequestException:
        pytest.skip("Ollama injoignable : ollama serve")
    spec = importlib.util.spec_from_file_location("agent_reel", DOSSIER / "03_agent_gouvernemental.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.API_URL = api
    RAPPORT.write_text(f"# Essai du modèle réel ({module.MODELE})\n", encoding="utf-8")
    return module


@pytest.mark.parametrize("question,donnees_attendues", QUESTIONS)
def test_question_type(agent_reel, question, donnees_attendues):
    r = agent_reel.repondre(question)
    etat = "BLOQUÉE" if r["bloque"] else "commentaire retiré" if r["commentaire_retire"] else "commentaire conforme"
    with RAPPORT.open("a", encoding="utf-8") as f:
        f.write(f"\n## {question}\n\n- État : {etat} (motif : {r['motif']})\n- Appels API : {len(r['appels'])}\n"
                f"- Indicateurs restitués : {', '.join(b['id_unique'] for b in r['donnees_officielles']) or 'aucun'}\n\n"
                f"Commentaire du modèle :\n\n{r['commentaire'] or r['note'] or r['reponse']}\n")
    print(f"\n[{etat}] {question}\n{r['commentaire'] or r['note'] or r['reponse']}")
    assert r["motif"] != "ERREUR", r["reponse"]
    if r["commentaire"]:                                      # tout commentaire affiché a passé le contrôle
        controle = agent_reel.controler(r["commentaire"], [str(r["donnees_officielles"])] + [r["reponse"]], question)
        assert controle["identifiants_non_sources"] == []
    if donnees_attendues:
        assert not r["bloque"] and r["donnees_officielles"], "données officielles attendues pour cette question"
    if r["bloque"]:
        assert r["donnees_officielles"] == [] and r["commentaire"] is None
