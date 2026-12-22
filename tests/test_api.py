# -*- coding: utf-8 -*-
"""Tests de l'API 02_api_referentiel.py (lecture seule, base réelle)."""
import re

import pytest
import requests

MOTIF_ID = re.compile(r"^BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}$")
CHAMPS_SDMX_MINIMAUX = ["id_unique", "libelle", "definition", "formule_math", "unit_measure", "freq", "desagregation",
                        "source_officielle"]          # règle 3 du projet


def tous_les_indicateurs(lire):
    resultats, decalage = [], 0
    while True:
        code, corps = lire("/indicateurs", limite=500, decalage=decalage)
        assert code == 200
        resultats += corps["resultats"]
        decalage += 500
        if decalage >= corps["total"]:
            return resultats


@pytest.fixture(scope="module")
def indicateurs(lire):
    return tous_les_indicateurs(lire)


@pytest.fixture(scope="module")
def avec_serie(indicateurs):
    return next(i for i in indicateurs if i["nb_observations"] > 0)


# ----- GET /indicateurs -----------------------------------------------------------------
def test_liste_non_vide_et_identifiants_conformes(indicateurs):
    assert len(indicateurs) > 0
    assert len({i["id_unique"] for i in indicateurs}) == len(indicateurs), "id_unique en double"
    assert all(MOTIF_ID.match(i["id_unique"]) for i in indicateurs)


def test_pagination(lire):
    _, page1 = lire("/indicateurs", limite=5, decalage=0)
    _, page2 = lire("/indicateurs", limite=5, decalage=5)
    assert len(page1["resultats"]) == 5 and page1["limite"] == 5
    assert not {i["id_unique"] for i in page1["resultats"]} & {i["id_unique"] for i in page2["resultats"]}


def test_limite_hors_bornes_refusee(lire):
    assert lire("/indicateurs", limite=501)[0] == 422
    assert lire("/indicateurs", limite=0)[0] == 422


def test_filtre_domaine(lire):
    code, corps = lire("/indicateurs", domaine="INF", limite=500)
    assert code == 200 and corps["total"] > 0
    assert {i["domaine"] for i in corps["resultats"]} == {"INF"}


def test_filtre_niveau_planification(lire):
    code, corps = lire("/indicateurs", niveau_planification="OPERATIONNEL", limite=500)
    assert code == 200 and corps["total"] > 0
    # niveau principal, ou niveau porté par un ancrage direct ou hérité (modèle 1.5.0)
    assert all(i["niveau_planification"] == "OPERATIONNEL" or "OPERATIONNEL" in i["niveaux_planification"] for i in corps["resultats"])
    code, hors = lire("/indicateurs", niveau_planification="HORS_PLANIFICATION", limite=500)
    assert code == 200 and {i["niveau_planification"] for i in hors["resultats"]} <= {"HORS_PLANIFICATION"}
    assert lire("/indicateurs", niveau_planification="MANQUANT", limite=1)[1]["total"] == hors["total"]      # ancien nom du filtre
    assert lire("/indicateurs", niveau_planification="INCONNU")[0] == 422


def test_filtre_agence(lire):
    code, corps = lire("/indicateurs", agence="MTDPCE", limite=500)
    assert code == 200 and corps["total"] > 0
    assert all(i["id_unique"].split("_")[1] == "MTDPCE" for i in corps["resultats"])


def test_mot_cle_sans_casse_ni_accents(lire):
    _, sans_accent = lire("/indicateurs", mot_cle="reseau fibre optique", limite=500)
    _, avec_accent = lire("/indicateurs", mot_cle="RÉSEAU Fibre OPTIQUE", limite=500)
    assert sans_accent["total"] > 0
    assert sans_accent["total"] == avec_accent["total"]


def test_mot_cle_inconnu_retourne_zero(lire):
    code, corps = lire("/indicateurs", mot_cle="zzzqqqxyz")
    assert code == 200 and corps["total"] == 0 and corps["resultats"] == []


# ----- GET /indicateurs/{id_unique} -----------------------------------------------------
def test_fiche_champs_sdmx_minimaux(lire, indicateurs):
    for ind in indicateurs[:: max(1, len(indicateurs) // 25)]:           # échantillon réparti sur le référentiel
        code, fiche = lire(f"/indicateurs/{ind['id_unique']}")
        assert code == 200
        for champ in CHAMPS_SDMX_MINIMAUX:
            assert champ in fiche, f"{champ} absent de la fiche {ind['id_unique']}"
        for champ in ("definition", "formule_math", "unit_measure", "freq", "source_officielle"):
            assert fiche[champ]["valeur"] not in (None, ""), f"{champ} vide : attendu une valeur ou [MANQUANT]"
    # Fiche internationale (API 1.9.0) : présente si et seulement si l'indicateur correspond à un indicateur international
    code, page = lire("/indicateurs", correspondance_internationale="true", limite=500)
    assert code == 200 and page["total"] >= 1
    for ind in page["resultats"]:
        assert ind["indicateur_international"] and ind["libelle_international"]
        fiche = lire(f"/indicateurs/{ind['id_unique']}")[1]
        inter = fiche["fiche_internationale"]
        assert inter["code"] == ind["indicateur_international"] and inter["libelle"] == ind["libelle_international"]
        assert inter["libelle"] != fiche["libelle"] and inter["source_url"].startswith("https://unstats.un.org/")
        assert any(o["indicateur_odd"] == inter["code"] for o in fiche["correspondance_odd"])
    sans = lire("/indicateurs", correspondance_internationale="false", limite=1)[1]
    assert sans["total"] + page["total"] == len(indicateurs) and sans["resultats"][0]["indicateur_international"] is None
    assert lire(f"/indicateurs/{sans['resultats'][0]['id_unique']}")[1]["fiche_internationale"] is None
    trouves = lire("/indicateurs", mot_cle="population utilisant internet")[1]["resultats"]     # recherche sur la dénomination internationale
    assert {i["id_unique"] for i in trouves} >= {i["id_unique"] for i in page["resultats"] if i["indicateur_international"] == "17.8.1"}


def test_fiche_inconnue_404(lire):
    assert lire("/indicateurs/BF_MTDPCE_INF_999")[0] == 404


def test_fiche_identifiant_mal_forme_refuse(lire):
    assert lire("/indicateurs/n-importe-quoi")[0] in (404, 422)


# ----- GET /sdmx/data/{id_unique} -------------------------------------------------------
def observations(message):
    return [(cle, periode, obs) for cle, serie in message["data"]["dataSets"][0]["series"].items()
            for periode, obs in serie["observations"].items()]


def test_sdmx_structure_du_message(lire, avec_serie):
    code, message = lire(f"/sdmx/data/{avec_serie['id_unique']}")
    assert code == 200
    structure = message["data"]["structures"][0]
    dimensions = structure["dimensions"]["series"]
    assert [d["id"] for d in structure["dimensions"]["observation"]] == ["TIME_PERIOD"]
    assert {"REF_AREA", "FREQ"} <= {d["id"] for d in dimensions}
    periodes = structure["dimensions"]["observation"][0]["values"]
    for cle, periode, obs in observations(message):
        indices = [int(x) for x in cle.split(":")]
        assert len(indices) == len(dimensions)
        assert all(0 <= x < len(d["values"]) for x, d in zip(indices, dimensions))
        assert 0 <= int(periode) < len(periodes)
        assert obs[0] is None or isinstance(obs[0], (int, float))


def test_sdmx_nombre_d_observations_coherent_avec_la_liste(lire, avec_serie):
    _, message = lire(f"/sdmx/data/{avec_serie['id_unique']}")
    assert len(observations(message)) == avec_serie["nb_observations"]


def test_sdmx_filtre_periode(lire, avec_serie):
    _, complet = lire(f"/sdmx/data/{avec_serie['id_unique']}")
    periode = complet["data"]["structures"][0]["dimensions"]["observation"][0]["values"][0]["id"]
    code, filtre = lire(f"/sdmx/data/{avec_serie['id_unique']}", time_period=periode)
    assert code == 200
    assert [v["id"] for v in filtre["data"]["structures"][0]["dimensions"]["observation"][0]["values"]] == [periode]
    assert 0 < len(observations(filtre)) <= len(observations(complet))


def test_sdmx_bascule_sur_la_serie_liee(lire, indicateurs):
    """Un indicateur de plan sans série directe mais lié à une série : données héritées, signalées, sauf en mode strict."""
    for ind in (i for i in indicateurs if i["nb_observations"] == 0):
        code, message = lire(f"/sdmx/data/{ind['id_unique']}")
        if code == 200:
            assert message.get("serie_heritee_de", {}).get("id_unique") not in (None, ind["id_unique"])
            _, strict = lire(f"/sdmx/data/{ind['id_unique']}", strict="true")
            assert "serie_heritee_de" not in strict
            return
        assert code == 404
    pytest.skip("aucun indicateur de plan lié à une série dans cette base")


def test_sdmx_inconnu_404(lire):
    assert lire("/sdmx/data/BF_MTDPCE_INF_999")[0] == 404


# ----- GET /gouvernance/audit -----------------------------------------------------------
def test_audit_synthese_coherente(lire, indicateurs):
    code, audit = lire("/gouvernance/audit")
    assert code == 200
    assert audit["synthese"]["nb_indicateurs"] == len(indicateurs)
    assert audit["synthese"]["nb_alertes"] == len(audit["alertes"])
    assert sum(d["nb_indicateurs"] for d in audit["metadonnees_manquantes"]) == len(indicateurs)


def test_audit_filtre_domaine(lire):
    code, audit = lire("/gouvernance/audit", domaine="INF", detail="false")
    assert code == 200
    assert [d["domaine"] for d in audit["metadonnees_manquantes"]] == ["INF"]
    assert all(a["id_unique"].split("_")[2] == "INF" for a in audit["alertes"])


# ----- Lecture seule --------------------------------------------------------------------
@pytest.mark.parametrize("methode", ["post", "put", "delete"])
def test_api_en_lecture_seule(api, methode):
    assert getattr(requests, methode)(api + "/indicateurs", timeout=10).status_code == 405


def test_perimetre_mtdpce_seul(indicateurs):
    """La base ne contient que le périmètre du référentiel : tout identifiant commence par BF_MTDPCE_."""
    hors = [i["id_unique"] for i in indicateurs if not i["id_unique"].startswith("BF_MTDPCE_")]
    assert not hors, f"indicateurs hors périmètre MTDPCE : {hors[:5]}"


def test_niveau_planification_present_sur_chaque_indicateur(indicateurs):
    assert all(i["niveau_planification"] in ("EXPLORATOIRE", "STRATEGIQUE", "OPERATIONNEL", "HORS_PLANIFICATION") for i in indicateurs)


def test_indicateurs_du_pnd_au_niveau_strategique(lire, indicateurs):
    """Tout indicateur écrit dans le PND porte le niveau STRATEGIQUE ; la valeur NATIONAL-PND n'existe pas."""
    assert not [i["id_unique"] for i in indicateurs if i["niveau_planification"] == "NATIONAL-PND"]
    assert lire("/indicateurs", niveau_planification="NATIONAL-PND")[0] == 422
    for i in (x for x in indicateurs if x["domaine"] == "PND"):
        fiche = lire(f"/indicateurs/{i['id_unique']}")[1]
        if any(a["cadre_id"] == "PND_2026_2030" and a["type_contribution"] == "DIRECTE" for a in fiche["ancrages"]):
            assert fiche["niveau_planification"]["valeur"] == "STRATEGIQUE", i["id_unique"]


def test_chaine_de_rattachement(lire):
    code, fiche = lire("/indicateurs/BF_MTDPCE_INF_002")
    assert code == 200 and fiche["chaine_rattachement"]
    chaine = fiche["chaine_rattachement"][0]
    assert [m["niveau"] for m in chaine["maillons"]] == ["PROGRAMME", "ACTION", "ACTIVITE"]
    assert chaine["maillons"][0]["objectif"] and chaine["maillons"][-1]["resultat_attendu"]
    cadres = [p["cadre_id"] for p in chaine["prolongements"]]
    assert "PND_2026_2030" in cadres and "ODD" in cadres
    pnd = next(p for p in chaine["prolongements"] if p["cadre_id"] == "PND_2026_2030")
    assert pnd["maillons"][-1]["niveau"] == "EFFET_ATTENDU" and pnd["deduit"] is True
    serie = next(i for i in lire("/indicateurs", niveau_planification="HORS_PLANIFICATION", limite=1)[1]["resultats"])
    assert lire(f"/indicateurs/{serie['id_unique']}")[1]["chaine_rattachement"] == []


# --- Modèle 1.5.0 : référentiel unique, ancrages multiples ----------------------------------
def test_hors_planification_sans_ancrage_de_plan(indicateurs):
    """Une série HORS_PLANIFICATION ne porte aucun niveau ; un indicateur classé en porte au moins un."""
    for i in indicateurs:
        if i["niveau_planification"] == "HORS_PLANIFICATION":
            assert i["niveaux_planification"] == [], i["id_unique"]
        else:
            assert i["niveau_planification"] in i["niveaux_planification"], i["id_unique"]


def test_ancrages_de_la_fiche(lire, indicateurs):
    multi = next(i for i in indicateurs if len(i["niveaux_planification"]) > 1)
    code, fiche = lire(f"/indicateurs/{multi['id_unique']}")
    assert code == 200 and fiche["ancrages"]
    roles = {"TRACEUR_PND", "CONTRIBUTION_PND", "CONTRIBUTION_SECTORIELLE", "SUIVI_OPERATIONNEL", "CORRESPONDANCE_ODD"}
    for a in fiche["ancrages"]:
        assert a["role"] in roles and a["type_contribution"] in ("DIRECTE", "INDIRECTE", "HERITEE")
        assert a["echelon"] in ("INTERNATIONAL", "NATIONAL", "SECTORIEL", "MINISTERIEL")
        assert (a["niveau_planification"] is None) == (a["cadre_id"] == "ODD")
    assert {n["niveau"] for n in fiche["niveaux_planification"]} == set(multi["niveaux_planification"])
    assert fiche["responsable_collecte"]["statut"] in ("SOURCE_DIRECTE", "DEDUIT", "MANQUANT")


def test_organisations_et_anciens_sigles(lire):
    code, corps = lire("/organisations", sigle="MDENP")
    assert code == 200 and [o["code"] for o in corps["organisations"]] == ["MTDPCE"]
    sigles = {g["sigle"]: g for g in corps["organisations"][0]["sigles"]}
    assert sigles["MDENP"]["etat"] == "ANCIEN" and sigles["MTDPCE"]["etat"] == "ACTUEL"
    assert sigles["MDENP"]["source"]["document_id"].startswith("DOC_")
    code, tout = lire("/organisations")
    assert code == 200 and tout["total"] >= 10


def test_taux_execution_seulement_si_comparable(lire):
    code, corps = lire("/gouvernance/execution")
    assert code == 200 and corps["total"] == len(corps["lignes"])
    for l in corps["lignes"]:
        if l["comparable"]:
            assert l["relation"] == "IDENTIQUE" and l["unite_cible"] == l["unite_observation"] and l["taux_execution_pct"] is not None
        else:
            assert l["taux_execution_pct"] is None
