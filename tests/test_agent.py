# -*- coding: utf-8 -*-
"""Tests de l'agent 03_agent_gouvernemental.py : amorçage déterministe, données officielles, coupe-circuit.

Le modèle est simulé (voir conftest.FauxOllama) : on vérifie ce que le programme garantit quel que soit le modèle.
"""
import pytest

QUESTION_FIBRE = "Quelle est l'évolution de la longueur du réseau fibre optique ?"
INVENTION = "En 2016 : 1 200 Go, en 2017 : 1 500 Go, en 2018 : 1 800 Go. Données de la fiche BF_MTDPCE_ITC_999."


def valeurs_numeriques(blocs):
    return [v for b in blocs for s in b["series"] for v in s["observations"].values() if isinstance(v, (int, float))]


# ----- Fonctions pures ------------------------------------------------------------------
def test_mots_cles_sans_mots_vides_ni_accents(module_agent):
    mots = module_agent.extraire_mots_cles("Quelle est l'évolution du débit de connectivité de l'administration de 2016 à 2023 ?")
    assert mots == ["debit", "connectivite", "administration"]


def test_mots_cles_ignorent_identifiants_et_codes_de_domaine(module_agent):
    assert module_agent.extraire_mots_cles("Fiche de BF_MTDPCE_INF_002") == []
    assert "inf" not in module_agent.extraire_mots_cles("Quelles sont les alertes du domaine INF ?")


def test_controle_detecte_nombres_et_identifiants_inventes(module_agent):
    sources = ['{"id_unique": "BF_MTDPCE_INF_126", "observations": {"2016": 0.14, "2023": 12.66}}']
    conforme = module_agent.controler("BF_MTDPCE_INF_126 : 0,14 en 2016 puis 12,66 en 2023.", sources)
    assert conforme["nombres_non_sources"] == [] and conforme["identifiants_non_sources"] == []
    invente = module_agent.controler(INVENTION, sources)
    assert set(invente["nombres_non_sources"]) >= {1200, 1500, 1800}
    assert invente["identifiants_non_sources"] == ["BF_MTDPCE_ITC_999"]


def test_tableau_markdown_reprend_les_valeurs(module_agent):
    bloc = {"id_unique": "BF_X_INF_001", "libelle": "Essai", "cibles": [], "series": [{
        "id_unique": "BF_X_INF_001", "libelle": "Essai", "relation": None, "ref_area": "BF", "sex": "_T", "age": "_T",
        "ventilation": "_T", "unite": "KM", "source": "DOC — Tableau 1", "observations": {"2022": 10, "2023": 12.5}}]}
    texte = module_agent.tableaux_markdown(bloc)
    assert "| Série | 2022 | 2023 |" in texte and "| Ensemble (BF) | 10 | 12.5 |" in texte


# ----- Verrou 1 : amorçage déterministe -------------------------------------------------
def test_amorcage_interroge_l_api_avant_le_modele(agent):
    module, faux = agent("Commentaire sans chiffre.")
    del module.JOURNAL[:]
    mots, contexte, resultats, candidats, blocs = module.amorcer(QUESTION_FIBRE)
    assert faux.appels == [], "l'amorçage ne doit pas appeler le modèle"
    assert {"fibre", "optique"} <= set(mots)
    assert module.JOURNAL and all(a["outil"].startswith("amorçage") for a in module.JOURNAL)
    assert any("/indicateurs" in a["url"] and "mot_cle" in a["url"] for a in module.JOURNAL)
    assert blocs and "fibre" in blocs[0]["libelle"].lower()
    assert valeurs_numeriques(blocs), "la série réelle doit être lue par le programme"
    assert blocs[0]["id_unique"] in contexte


# ----- Données officielles indépendantes du modèle --------------------------------------
def test_reponse_sans_chiffre_du_modele_les_donnees_restent(agent):
    """Le modèle répond sans aucune valeur : les données lues par le programme restent affichées."""
    module, _ = agent("BF_MTDPCE_INF_120 [MANQUANT] KM")
    r = module.repondre(QUESTION_FIBRE)
    assert not r["bloque"]
    assert len(valeurs_numeriques(r["donnees_officielles"])) >= 5
    assert "DONNÉES OFFICIELLES" in r["reponse"] and "| Série |" in r["reponse"]
    assert all(s["source"] for b in r["donnees_officielles"] for s in b["series"])


def test_parametres_envoyes_au_modele(agent):
    module, faux = agent("Commentaire sans chiffre.")
    module.repondre(QUESTION_FIBRE)
    assert faux.appels
    for appel in faux.appels:
        assert appel["options"]["temperature"] == 0.0
        assert {o["function"]["name"] for o in appel["tools"]} == {
            "rechercher_indicateurs", "obtenir_fiche_indicateur", "obtenir_donnees_sdmx", "auditer_gouvernance",
            "calculer_performance"}
    assert "[CONTEXTE OFFICIEL]" in faux.appels[0]["messages"][-1]["content"]


# ----- Verrou 2 : coupe-circuit ---------------------------------------------------------
def test_commentaire_invente_retire_donnees_conservees(agent):
    module, faux = agent(INVENTION)                         # le modèle invente, y compris après la relance corrective
    r = module.repondre(QUESTION_FIBRE)
    assert len(faux.appels) == 2, "une seule relance corrective"
    assert "CONTRÔLE AUTOMATIQUE" in faux.appels[1]["messages"][-1]["content"]
    assert not r["bloque"] and r["commentaire_retire"] and r["motif"] == "NON_SOURCE"
    assert r["commentaire"] is None
    assert "1 200 Go" not in r["reponse"] and "1 500 Go" not in r["reponse"]
    assert valeurs_numeriques(r["donnees_officielles"])


def test_relance_corrective_acceptee_si_le_modele_se_corrige(agent):
    module, _ = agent(lambda messages, n: INVENTION if n == 1 else "Voir le tableau : la série progresse sur la période.")
    r = module.repondre(QUESTION_FIBRE)
    assert not r["bloque"] and not r["commentaire_retire"] and r["controle"]["conforme"]
    assert r["commentaire"].startswith("Voir le tableau")


def test_aucune_donnee_message_impose_et_rien_d_autre(agent):
    module, _ = agent(INVENTION)
    r = module.repondre("zzzqqq xyzabc")
    assert r["bloque"] and r["motif"] == "AUCUNE_DONNEE"
    assert r["reponse"] == module.MESSAGE_AUCUNE_DONNEE
    assert r["donnees_officielles"] == [] and r["commentaire"] is None
    assert r["appels"] and not any(a["donnees"] for a in r["appels"])


def test_modele_en_panne_les_donnees_restent(agent):
    def panne(messages, n):
        raise ConnectionError("connexion refusée")
    module, _ = agent(panne)
    r = module.repondre(QUESTION_FIBRE)
    assert not r["bloque"] and r["motif"] == "ERREUR" and r["commentaire"] is None
    assert valeurs_numeriques(r["donnees_officielles"])


# ----- Boucle d'outils ------------------------------------------------------------------
def test_outil_demande_par_le_modele_execute_et_journalise(agent):
    module, _ = agent("x")
    _, _, _, candidats, _ = module.amorcer(QUESTION_FIBRE)
    cible = candidats[-1][0]                                  # un indicateur réel, pas forcément lu à l'amorçage

    def scenario(messages, n):
        return [("obtenir_donnees_sdmx", {"id_unique": cible, "ref_area": "BF"})] if n == 1 else "Voir les tableaux."
    module, _ = agent(scenario)
    r = module.repondre(QUESTION_FIBRE)
    appels_modele = [a for a in r["appels"] if a["outil"] == "obtenir_donnees_sdmx"]
    assert appels_modele and cible in appels_modele[0]["url"]
    assert all({"outil", "methode", "url", "statut", "donnees"} <= set(a) for a in r["appels"])


def test_indicateur_sans_serie_directe_suit_le_lien(agent, lire):
    """Un indicateur de plan lié à une série : la série liée est restituée avec sa relation."""
    module, _ = agent("Voir le tableau.")
    _, corps = lire("/indicateurs", niveau_planification="OPERATIONNEL", limite=500)
    for ind in corps["resultats"]:
        if ind["nb_observations"] == 0 and lire(f"/indicateurs/{ind['id_unique']}")[1]["indicateurs_lies"]:
            r = module.repondre(f"Fiche de {ind['id_unique']}")
            bloc = next(b for b in r["donnees_officielles"] if b["id_unique"] == ind["id_unique"])
            if bloc["series"]:
                assert all(s["relation"] in ("IDENTIQUE", "PROCHE") and s["id_unique"] != ind["id_unique"] for s in bloc["series"])
                return
    pytest.skip("aucun indicateur opérationnel lié à une série dans cette base")


def test_audit_autonome(agent):
    module, _ = agent("Audit : voir les tableaux.")
    r = module.audit_autonome()
    assert not r["bloque"]
    assert any("/gouvernance/audit" in a["url"] for a in r["appels"])
    assert any(b["cibles"] for b in r["donnees_officielles"]), "l'audit doit restituer des cibles programmées"


def test_mode_donnees_seules_sans_appel_au_modele(agent):
    """commentaire=False (réglage du tableau de bord) : le modèle trie les candidats, il ne rédige aucun commentaire."""
    module, faux = agent("Commentaire qui ne doit pas apparaître.")
    r = module.repondre("Quel est le taux de pénétration de la téléphonie mobile ?", commentaire=False)
    assert faux.appels == [], "le modèle ne doit pas rédiger de commentaire"
    assert len(faux.appels_juge) == 1, "la question doit passer par le tri de pertinence du modèle"
    assert not r["bloque"] and r["donnees_officielles"] and r["commentaire"] is None
    assert any(a.get("donnees") for a in r["appels"])


# --- Tri de pertinence obligatoire par le modèle ------------------------------------------------
QUESTION_HORS_CHAMP = "Quelle est la réduction du coût moyen du transport conteneurisé ?"


def test_question_hors_champ_message_informatif_sans_serie(agent):
    """La recherche de mots trouve « coût moyen de la minute d'appel » ; le modèle l'écarte : aucune série affichée."""
    module, faux = agent("Commentaire.")
    faux.juge = lambda texte, candidats: []
    r = module.repondre(QUESTION_HORS_CHAMP, commentaire=False)
    assert faux.appels_juge and "transport conteneurisé" in faux.appels_juge[0]["messages"][-1]["content"]
    assert r["jugement"]["candidats"], "la recherche de mots doit avoir proposé des candidats"
    assert r["bloque"] and r["motif"] == "AUCUNE_DONNEE" and r["donnees_officielles"] == []
    assert r["reponse"] == module.MESSAGE_AUCUNE_DONNEE
    assert not any("/sdmx/data/" in a["url"] for a in r["appels"]), "aucune série ne doit être lue"
    r = module.repondre(QUESTION_HORS_CHAMP)              # même règle avec le commentaire activé
    assert r["bloque"] and r["donnees_officielles"] == [] and faux.appels == []


def test_seuls_les_indicateurs_retenus_par_le_modele_sont_affiches(agent):
    module, faux = agent("Commentaire.")
    faux.juge = lambda texte, candidats: candidats[:1] + ["BF_MTDPCE_ZZZ_999"]       # un retenu, un identifiant inventé
    r = module.repondre("Quel est le taux de pénétration de la téléphonie mobile ?", commentaire=False)
    assert not r["bloque"] and len(r["jugement"]["retenus"]) == 1
    assert [b["id_unique"] for b in r["donnees_officielles"]] == r["jugement"]["retenus"]


def test_modele_injoignable_aucune_serie(agent):
    module, faux = agent("Commentaire.")

    def panne(texte, candidats):
        raise ConnectionError("connexion refusée")
    faux.juge = panne
    r = module.repondre("Quel est le taux de pénétration de la téléphonie mobile ?", commentaire=False)
    assert r["bloque"] and r["motif"] == "MODELE_INDISPONIBLE" and r["donnees_officielles"] == []
    assert r["reponse"].startswith(module.MESSAGE_MODELE_INDISPONIBLE)


def test_reponse_du_modele_hors_format_rien_n_est_affiche(agent):
    module, faux = agent("Commentaire.")
    faux.juge = lambda texte, candidats: "Je pense que " + candidats[0] + " convient."
    r = module.repondre("Quel est le taux de pénétration de la téléphonie mobile ?", commentaire=False)
    assert r["bloque"] and r["donnees_officielles"] == []
