# -*- coding: utf-8 -*-
"""Dédoublonnage (script 05, section 0) : règles unitaires, puis effet visible dans l'API.
Les tests des règles n'ont besoin ni de la base ni de l'API."""
import copy
import csv
import importlib.util
import json
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def r05():
    spec = importlib.util.spec_from_file_location("reconciliation_05", DOSSIER / "05_reconciliation_semantique.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _serie(identifiant, libelle, unite="NUMBER", observations=(), tableau="T1", unit_mult=0):
    source = {"document_id": "DOC_ANNUAIRE_2023", "localisation": tableau}
    vide = {"statut": "NON_APPLICABLE", "niveaux": []}
    return {"id_unique": identifiant, "libelle": libelle, "libelles_source": [{"libelle": libelle, "source": source}], "unite": unite, "unit_mult": unit_mult,
            "niveau_resultat": "STATISTIQUE", "definition": "[MANQUANT]", "formule_math": "[MANQUANT]", "cibles": [], "tracabilite": [],
            "historique_conflits": [], "controles_coherence": [], "metadonnees_manquantes": [],
            "desagregation": {"geo": dict(vide), "genre": dict(vide), "age": dict(vide)},
            "series": [{"serie_code": "S_" + identifiant, "libelle": libelle, "source": source, "observations": [
                {"TIME_PERIOD": str(a), "REF_AREA": "BF", "SEX": "_T", "AGE": "_T", "VENTILATION": v, "OBS_VALUE": x, "OBS_STATUS": "A"} for a, v, x in observations]}]}


def _lancer(r05, tmp_path, indicateurs, decisions=None):
    ref = {"indicateurs": copy.deepcopy(indicateurs), "cadres_strategiques": []}
    chemin = tmp_path / "decisions.csv"
    if decisions:
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(r05.COLONNES_DEDOUBLONNAGE)
            for a, b, d in decisions:
                w.writerow([a, "", b, "", "", "", "", "", "", "", d, ""])
    bilan, alias = r05.dedoublonner(ref, chemin)
    return ref, bilan, alias, chemin


def test_regle_1_normalisation(r05):
    a = r05.decomposer_libelle("Evolution de la capacité de la bande passante internationale (en Gigabits par seconde)")
    b = r05.decomposer_libelle("Capacité de la bande passante internationale (Gbps)")
    assert a[0] == b[0] and a[2] == b[2] == {}


def test_regle_2_dimension_detectee(r05):
    racine, _, dims = r05.decomposer_libelle("Evolution de la capacité de la bande passante internationale disponible par opérateur (en Gigabits par seconde)")
    assert dims == {"OPERATEUR": "*"} and "operateur" not in racine
    assert r05.decomposer_libelle("Trafic on net (Evolution du trafic SMS de l’opérateur ONATEL SA (en millions))")[2] == {"OPERATEUR": "ONATEL_SA"}
    assert r05.decomposer_libelle("Durée moyenne de communication par carte SIM")[2] == {}      # dénominateur, pas une dimension


def test_doublon_exact_fusionne(r05, tmp_path):
    inds = [_serie("A", "Valeur totale des transactions (en milliard de FCFA)", "XOF", [(2022, "_T", 5), (2023, "_T", 7)], "T1"),
            _serie("B", "Valeur totale des transactions (En milliards de FCFA)", "XOF", [(2023, "_T", 7)], "T2")]
    ref, bilan, alias, _ = _lancer(r05, tmp_path, inds)
    assert len(ref["indicateurs"]) == 1 and len(alias) == 1
    garde = ref["indicateurs"][0]
    assert garde["identifiants_fusionnes"][0]["type_fusion"] == "DOUBLON_EXACT"
    assert len(garde["series"][0]["observations"]) == 2 and bilan["observations_redondantes"] == 1


def test_variante_desagregee_devient_une_dimension(r05, tmp_path):
    inds = [_serie("TOT", "Trafic on net (Evolution du trafic SMS total des opérateurs (en millions))", "SMS", [(2023, "_T", 30)], "T1"),
            _serie("ONA", "Trafic on net (Evolution du trafic SMS de l’opérateur ONATEL SA (en millions))", "SMS", [(2023, "_T", 10)], "T2"),
            _serie("ORA", "Trafic on net (Evolution du trafic SMS de l’opérateur ORANGE BURKINA FASO SA (en millions))", "SMS", [(2023, "_T", 20)], "T3")]
    ref, bilan, alias, _ = _lancer(r05, tmp_path, inds)
    assert [i["id_unique"] for i in ref["indicateurs"]] == ["TOT"] and alias == {"ONA": "TOT", "ORA": "TOT"}
    valeurs = {o["VENTILATION"]: o["OBS_VALUE"] for o in ref["indicateurs"][0]["series"][0]["observations"]}
    assert valeurs == {"_T": 30, "ONATEL_SA": 10, "ORANGE_BF": 20}
    assert bilan["dont_variantes_desagregees"] == 2 and bilan["apres"]["observations"] == 3


def test_regle_3_unites_differentes_jamais_fusionnees(r05, tmp_path):
    inds = [_serie("N", "Nombre de localités électrifiées", "NUMBER", [(2023, "_T", 1)], "T1"),
            _serie("T", "Taux d'électrification des localités", "PT", [(2023, "_T", 1)], "T2"),
            _serie("P1", "Taux de pénétration des services", "PT", [(2023, "_T", 1)], "T3"),
            _serie("P2", "Taux de pénétration des services", "PER_100_POP", [(2023, "_T", 1)], "T4")]
    ref, bilan, alias, chemin = _lancer(r05, tmp_path, inds)
    assert len(ref["indicateurs"]) == 4 and not alias
    lignes = list(csv.DictReader(open(chemin, encoding="utf-8-sig"), delimiter=";"))
    assert [(l["ID_conservé"], l["ID_comparé"], l["Classement"]) for l in lignes] == [("P1", "P2", "A_VALIDER")]
    assert "unités différentes" in lignes[0]["Motif"]


def test_mot_porteur_de_sens_bloque_la_fusion(r05, tmp_path):
    inds = [_serie("F", "Trafic départ vers International (Evolution du trafic voix de la téléphonie fixe (en millions de minutes))", "MIN", [(2023, "_T", 1)], "T1"),
            _serie("M", "Trafic départ vers International (Evolution du trafic voix de la téléphonie mobile ONATEL SA (en millions de minutes))", "MIN", [(2023, "_T", 2)], "T2")]
    ref, _, alias, _ = _lancer(r05, tmp_path, inds)
    assert len(ref["indicateurs"]) == 2 and not alias


def test_decisions_fusionner_et_distinct(r05, tmp_path):
    inds = [_serie("A", "Valeur totale des transactions (en milliard de FCFA)", "XOF", [(2023, "_T", 7)], "T1"),
            _serie("B", "Valeur totale des transactions (En milliards de FCFA)", "XOF", [(2022, "_T", 5)], "T2"),
            _serie("P1", "Taux de pénétration des services", "PT", [(2023, "_T", 1)], "T3"),
            _serie("P2", "Taux de pénétration des services", "PER_100_POP", [(2022, "_T", 1)], "T4")]
    ref, bilan, alias, _ = _lancer(r05, tmp_path, inds, [("A", "B", "DISTINCT"), ("P1", "P2", "FUSIONNER")])
    assert alias == {"P2": "P1"} and {i["id_unique"] for i in ref["indicateurs"]} == {"A", "B", "P1"}
    assert [i for i in ref["indicateurs"] if i["id_unique"] == "P1"][0]["identifiants_fusionnes"][0]["statut"] == "VALIDE"
    assert bilan["paires_tranchees_distinctes"] == 1 and bilan["paires_a_valider"] == 0


def test_conflit_de_valeur_trace(r05, tmp_path):
    inds = [_serie("A", "Nombre d'agences postales interconnectées", "NUMBER", [(2022, "_T", 5)], "T1"),
            _serie("B", "Nombre d’agences postales interconnectées", "NUMBER", [(2022, "_T", 6)], "T2")]
    ref, bilan, _, _ = _lancer(r05, tmp_path, inds)
    conflit = ref["indicateurs"][0]["historique_conflits"][0]
    assert bilan["conflits_de_valeur"] == 1 and {conflit["valeur_retenue"], conflit["valeur_ecartee"]} == {5, 6}


# ---------------------------------------------------------------------------------------- jeu de données et API
def test_referentiel_sans_doublon_de_libelle(r05):
    ref = json.loads((DOSSIER / "referentiel_reconcilie.json").read_text(encoding="utf-8"))
    bilan = ref["rapport_dedoublonnage"]
    assert bilan["apres"]["indicateurs"] == len(ref["indicateurs"]) == bilan["avant"]["indicateurs"] - bilan["identifiants_fusionnes"]
    anciens = [f["id_unique"] for i in ref["indicateurs"] for f in i.get("identifiants_fusionnes", [])]
    assert len(anciens) == len(set(anciens)) == bilan["identifiants_fusionnes"]
    assert not set(anciens) & {i["id_unique"] for i in ref["indicateurs"]}
    for i in ref["indicateurs"]:                                               # clé d'observation unique dans chaque série (règle SDMX)
        for s in i["series"]:
            cles = [r05._cle_obs(o) for o in s["observations"]]
            assert len(cles) == len(set(cles)), i["id_unique"]
        assert all(l["id_unique"] not in anciens and l["id_unique"] != i["id_unique"] for l in i.get("indicateurs_lies", []))


def test_ancien_identifiant_renvoie_l_indicateur_conserve(lire):
    code, fiche = lire("/indicateurs/BF_MTDPCE_TEL_105")
    assert code == 200 and fiche["id_unique"] == "BF_MTDPCE_INF_129" and fiche["identifiant_demande"] == "BF_MTDPCE_TEL_105"
    assert "BF_MTDPCE_TEL_105" in [f["id_unique"] for f in fiche["identifiants_fusionnes"]]
    code, message = lire("/sdmx/data/BF_MTDPCE_TEL_105")
    assert code == 200
    assert lire("/indicateurs", q="bande passante internationale")[1]["total"] >= 1


def test_bilan_du_dedoublonnage(lire):
    indicateurs = json.loads((DOSSIER / "referentiel_reconcilie.json").read_text(encoding="utf-8"))["indicateurs"]
    code, d = lire("/gouvernance/dedoublonnage")
    assert code == 200 and d["indicateurs"] == len(indicateurs) == lire("/indicateurs", limite=1)[1]["total"]
    assert d["identifiants_fusionnes"] == d["doublons_exacts"] + d["variantes_desagregees"] == sum(g["nb_identifiants_fusionnes"] for g in d["groupes"])
    assert not {x for g in d["groupes"] for x in g["anciens_identifiants"]} & {i["id_unique"] for i in indicateurs}


# ---------------------------------------------------------------------------------------- fiche méthodologique (modèle 1.7.0)
def _fiche(r05, libelle, unite="NUMBER", niveau="STATISTIQUE", cibles=()):
    ind = _serie("X", libelle, unite)
    ind["niveau_resultat"] = niveau
    ind["cibles"] = [{"cadre_id": "PAM", "noeud_code": "N", "type_valeur": t, "annee": a, "valeur": v} for t, a, v in cibles]
    return r05.deduire_fiche(ind)


def test_fiche_rapport_et_mesure_simple(r05):
    f, _ = _fiche(r05, "Durée moyenne de communication par carte SIM (abonnements)", "MIN")
    assert (f["numerateur"], f["denominateur"], f["type_agregation"]) == ("Durée moyenne de communication", "Carte SIM", "MOYENNE")
    f, _ = _fiche(r05, "Taux de pénétration de la téléphonie mobile (pour 100 habitants)", "PER_100_POP")
    assert f["denominateur_statut"] == "DEDUIT" and f["numerateur"] == "[MANQUANT]" and f["type_agregation"] == "STOCK" and f["sens_evolution"] == "CROISSANT"
    f, _ = _fiche(r05, "Nombre de pylônes construits", "NUMBER", "PRODUIT")
    assert f["numerateur_statut"] == "NON_APPLICABLE" and f["type_agregation"] == "SOMME" and f["sens_evolution"] == "CROISSANT"


def test_fiche_sens_decroissant_et_champs_sans_source(r05):
    f, _ = _fiche(r05, "Coût moyen réel de la minute d’appel (en FCFA)", "XOF")
    assert f["sens_evolution"] == "DECROISSANT" and f["sens_evolution_statut"] == "DEDUIT"
    assert f["decalage_publication"] == f["limites"] == "[MANQUANT]"
    f, _ = _fiche(r05, "Evolution du personnel du MTDPCE", "NUMBER")
    assert f["sens_evolution"] == "[MANQUANT]" and f["type_agregation"] == "STOCK" and f["niveau_resultat_propose"] == "INTRANT"


def test_fiche_niveau_propose_et_controles_de_redaction(r05):
    f, c = _fiche(r05, "Nombre de sessions du comité de pilotage tenues", "NUMBER", "PRODUIT")
    assert f["niveau_resultat_propose"] == "ACTIVITE" and not c
    _, c = _fiche(r05, "Augmenter le taux de couverture du territoire", "PT", "EFFET")
    assert [x["code"] for x in c] == ["LIBELLE_NON_NEUTRE"]
    _, c = _fiche(r05, "Nombre de plans de déblocage des fonds et de plans d'engagement sectoriel", "NUMBER", "PRODUIT")
    assert [x["code"] for x in c] == ["INDICATEUR_FOURRE_TOUT"]


def test_fiche_presente_et_score_coherent():
    ref = json.loads((DOSSIER / "referentiel_reconcilie.json").read_text(encoding="utf-8"))
    for i in ref["indicateurs"]:
        c = i["completude"]
        assert c["champs_renseignes"] + len(c["champs_manquants"]) == c["champs_total"] == 12
        assert 0 <= c["score"] <= 100 and i["type_agregation"] in ("SOMME", "MOYENNE", "STOCK", "[MANQUANT]")
        assert (i["type_agregation"] == "[MANQUANT]") == (i["type_agregation_statut"] == "MANQUANT")
        assert i["niveau_resultat"] in ("IMPACT", "EFFET", "PRODUIT", "ACTIVITE", "INTRANT", "STATISTIQUE")


def test_api_fiche_methodologique_et_score(lire):
    code, fiche = lire("/indicateurs/BF_MTDPCE_TEL_106")
    assert code == 200 and fiche["fiche_methodologique"]["denominateur"]["valeur"] == "Carte SIM"
    assert fiche["completude"]["score"] is not None and "limites" in fiche["completude"]["champs_manquants"]
    code, liste = lire("/indicateurs", limite=50)
    assert all(i["score_completude"] is not None for i in liste["resultats"])
    code, audit = lire("/gouvernance/audit", detail="false")
    assert code == 200 and audit["synthese"]["score_completude_moyen"] > 0
