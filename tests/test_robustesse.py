# -*- coding: utf-8 -*-
"""Tests de robustesse de la chaîne : intégrité SDMX de la base, export SDMX-CSV, coupe-circuit de l'assistant,
calculs du programme, validation des rapprochements, stabilité des identifiants.

Les tests d'intégrité se connectent à PostgreSQL avec le fichier .env du dossier (ignorés s'il est absent).
Le test qui rejoue deux fois l'extraction dure plusieurs minutes : il ne s'exécute que sur demande,
    RNI_TEST_EXTRACTION=1 python -m pytest tests/test_robustesse.py -k double_extraction
"""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys

import pytest
import requests

from conftest import DOSSIER

MOTIF_ID = re.compile(r"^BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}$")
# Colonne codée d'une table de données -> liste de codes qui doit contenir chacune de ses valeurs
CODES_SDMX = [("observation", "ref_area", "cl_area"), ("observation", "sex", "cl_sex"), ("observation", "age", "cl_age"),
              ("observation", "ventilation", "cl_ventilation"), ("observation", "obs_status", "cl_obs_status"),
              ("serie", "freq", "cl_freq"), ("serie", "unit_measure", "cl_unit_measure"),
              ("indicateur", "freq", "cl_freq"), ("indicateur", "unit_measure", "cl_unit_measure"),
              ("indicateur", "niveau_planification", "cl_niveau_planification")]


# ----- 1. Intégrité SDMX de la base -----------------------------------------------------
@pytest.fixture(scope="module")
def base():
    """Curseur PostgreSQL sur le schéma rni, paramètres lus dans .env comme le fait l'API."""
    psycopg2 = pytest.importorskip("psycopg2")
    env = dict(os.environ)
    fichier = DOSSIER / ".env"
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8-sig").splitlines():
            cle, egal, val = ligne.strip().partition("=")
            if egal and cle.strip() and not cle.startswith("#"):
                env.setdefault(cle.strip(), val.strip().strip('"').strip("'"))
    if not env.get("PGPASSWORD"):
        pytest.skip("mot de passe PostgreSQL absent (.env) : tests d'intégrité ignorés")
    try:
        cx = psycopg2.connect(host=env.get("PGHOST", "localhost"), port=int(env.get("PGPORT", "5432")),
                              dbname=env.get("PGDATABASE", "referentiel_national"), user=env.get("PGUSER", "postgres"),
                              password=env["PGPASSWORD"], connect_timeout=10, options="-c search_path=rni,public -c default_transaction_read_only=on")
    except psycopg2.Error as e:
        pytest.skip(f"PostgreSQL injoignable : {str(e).strip().splitlines()[0]}")
    cx.autocommit = True
    with cx.cursor() as cur:
        yield cur
    cx.close()


@pytest.mark.parametrize("table, colonne, liste", CODES_SDMX)
def test_chaque_code_existe_dans_sa_liste_de_codes(base, table, colonne, liste):
    base.execute(f"SELECT DISTINCT t.{colonne} FROM {table} t WHERE t.{colonne} IS NOT NULL "
                 f"AND NOT EXISTS (SELECT 1 FROM {liste} c WHERE c.code = t.{colonne})")
    orphelins = [r[0] for r in base.fetchall()]
    assert orphelins == [], f"{table}.{colonne} : codes absents de {liste} : {orphelins[:10]}"


def test_cle_de_serie_unique_et_periode_bien_formee(base):
    base.execute("SELECT count(*) FROM (SELECT serie_code, ref_area, time_period, sex, age, ventilation FROM observation "
                 "GROUP BY 1, 2, 3, 4, 5, 6 HAVING count(*) > 1) d")
    assert base.fetchone()[0] == 0, "deux observations portent la même clé de dimensions"
    base.execute(r"SELECT count(*) FROM observation WHERE time_period !~ '^[0-9]{4}(-(Q[1-4]|S[12]|[0-9]{2}))?$'")
    assert base.fetchone()[0] == 0


def test_valeur_manquante_porte_le_statut_o(base):
    """SDMX : une observation sans valeur se déclare par OBS_STATUS, elle ne se devine pas."""
    base.execute("SELECT count(*) FROM observation WHERE obs_value IS NULL AND obs_status <> 'O'")
    assert base.fetchone()[0] == 0


def test_chaque_observation_remonte_a_un_indicateur_et_a_une_source(base):
    base.execute("SELECT count(*) FROM observation o LEFT JOIN serie s ON s.code = o.serie_code "
                 "LEFT JOIN indicateur i ON i.id_unique = s.indicateur_id WHERE i.id_unique IS NULL OR s.document_id IS NULL")
    assert base.fetchone()[0] == 0


def test_index_de_lecture_par_serie_et_periode(base):
    base.execute("SELECT 1 FROM pg_indexes WHERE schemaname = 'rni' AND indexname = 'ix_obs_serie_periode'")
    assert base.fetchone(), "index absent : relancer python lancer.py --charger"


# ----- 2. Export SDMX-CSV ---------------------------------------------------------------
def test_export_sdmx_csv_complet(api, base):
    r = requests.get(api + "/sdmx/export.csv", timeout=120)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.sdmx.data+csv")
    assert "attachment" in r.headers["content-disposition"]
    lignes = list(csv.reader(io.StringIO(r.content.decode("utf-8"))))
    entete = lignes[0]
    assert entete[0] == "DATAFLOW" and entete.index("OBS_VALUE") > entete.index("TIME_PERIOD")
    assert {"FREQ", "REF_AREA", "INDICATOR", "SEX", "AGE", "UNIT_MEASURE", "OBS_STATUS"} <= set(entete)
    base.execute("SELECT count(*) FROM observation")
    assert len(lignes) - 1 == base.fetchone()[0], "une ligne par observation"
    assert {l[0] for l in lignes[1:]} == {"BF_MTDPCE:DF_RNI(1.0)"}
    assert all(MOTIF_ID.match(l[entete.index("INDICATOR")]) for l in lignes[1:])


def test_export_sdmx_csv_filtre_et_egal_au_message_sdmx_json(api, lire):
    _, liste = lire("/indicateurs", limite=500)
    cible = next(i for i in liste["resultats"] if 0 < i["nb_observations"] < 200)
    r = requests.get(api + "/sdmx/export.csv", params={"indicateur": cible["id_unique"]}, timeout=60)
    lignes = list(csv.DictReader(io.StringIO(r.content.decode("utf-8"))))
    assert len(lignes) == cible["nb_observations"] and {l["INDICATOR"] for l in lignes} == {cible["id_unique"]}
    assert requests.get(api + "/sdmx/export.csv", params={"indicateur": "BF_MTDPCE_INF_999"}, timeout=30).status_code == 404


# ----- 3. API : liste fermée des domaines, cache ----------------------------------------
def test_domaine_hors_liste_refuse(lire):
    assert lire("/indicateurs", domaine="XXX")[0] == 422
    assert lire("/gouvernance/audit", domaine="inf")[0] == 422
    assert lire("/indicateurs", domaine="INF", limite=1)[0] == 200


def test_domaines_de_la_base_dans_la_liste_fermee(api, lire):
    schema = requests.get(api + "/openapi.json", timeout=30).json()
    fermes = set(schema["components"]["schemas"]["Domaine"]["enum"])
    assert len(fermes) == 12
    _, audit = lire("/gouvernance/audit", detail="false")
    assert {d["domaine"] for d in audit["metadonnees_manquantes"]} <= fermes


def test_entete_cache_control(api):
    assert "max-age" in requests.get(api + "/indicateurs", params={"limite": 1}, timeout=30).headers.get("cache-control", "")
    assert requests.get(api + "/gouvernance/liens", timeout=30).headers.get("cache-control") == "no-store"
    assert "cache-control" not in requests.get(api + "/indicateurs/BF_MTDPCE_INF_999", timeout=30).headers


# ----- 4. Coupe-circuit de l'assistant --------------------------------------------------
QUESTION = "Quelle est l'évolution de la longueur du réseau fibre optique ?"


def test_chiffre_invente_99999_retire_par_le_coupe_circuit(agent):
    """Le modèle affirme un chiffre absent du référentiel, y compris après la relance corrective."""
    module, faux = agent("La longueur du réseau atteint 99999 km en 2023.")
    r = module.repondre(QUESTION)
    assert r["bloque"] or r["commentaire_retire"]
    assert 99999 in r["controle"]["nombres_non_sources"]
    assert "99999" not in r["reponse"].split(module.TITRE_DONNEES)[-1].split("Commentaire du modèle retiré")[0]
    assert r["commentaire"] is None and len(faux.appels) == 2


def test_chiffre_invente_sans_donnees_reponse_bloquee(agent):
    """Mêmes inventions, mais aucun indicateur retenu par le tri : rien n'est affiché."""
    module, faux = agent("Le taux est de 99999 %.")
    faux.juge = lambda texte, candidats: []
    r = module.repondre(QUESTION)
    assert r["bloque"] and r["donnees_officielles"] == [] and "99999" not in r["reponse"]


# ----- 5. Calculs du programme ----------------------------------------------------------
def bloc_essai(observations, cibles=(), relation=None, **meta):
    return dict({"id_unique": "BF_X_INF_001", "libelle": "Essai", "cibles": list(cibles), "series": [{
        "id_unique": "BF_X_INF_001", "libelle": "Essai", "relation": relation, "ref_area": "BF", "sex": "_T", "age": "_T",
        "ventilation": "_T", "unite": "NUMBER", "source": "DOC", "observations": observations}]}, **meta)


def test_calculs_exacts(module_agent):
    cibles = [{"cadre": "PTA_2026", "type": "CIBLE_ANNUELLE", "annee": "2023", "valeur": 500, "unite": "NUMBER"},
              {"cadre": "PAM", "type": "CIBLE_FINALE", "annee": "2026", "valeur": 800, "unite": "NUMBER"}]
    calculs = {c["type"]: c for c in module_agent.calculs_performance(bloc_essai({"2020": 250, "2023": 392}, cibles))}
    assert calculs["ECART_ABSOLU"]["valeur"] == 142
    assert calculs["TAUX_VARIATION"]["valeur"] == 56.8                    # (392 - 250) / 250 x 100
    assert calculs["TAUX_EXECUTION"]["valeur"] == 78.4                    # 392 / 500 x 100
    assert calculs["ECART_A_LA_CIBLE"]["valeur"] == -108
    assert calculs["NIVEAU_ATTEINT"]["valeur"] == 49 and calculs["NIVEAU_ATTEINT"]["periode"] == "2023 / 2026"


def test_pas_de_rapport_a_la_cible_si_grandeur_ou_unite_differente(module_agent):
    cible = {"cadre": "PTA_2026", "type": "CIBLE_ANNUELLE", "annee": "2023", "valeur": 500, "unite": "NUMBER"}
    proche = module_agent.calculs_performance(bloc_essai({"2020": 250, "2023": 392}, [cible], relation="PROCHE"))
    assert {c["type"] for c in proche} == {"ECART_ABSOLU", "TAUX_VARIATION"}
    autre_unite = module_agent.calculs_performance(bloc_essai({"2020": 250, "2023": 392}, [dict(cible, unite="PT")]))
    assert {c["type"] for c in autre_unite} == {"ECART_ABSOLU", "TAUX_VARIATION"}
    assert module_agent.calculs_performance(bloc_essai({"2023": 392})) == []
    assert "TAUX_VARIATION" not in {c["type"] for c in module_agent.calculs_performance(bloc_essai({"2020": 0, "2023": 392}))}


def test_pourcentage_calcule_par_le_programme_accepte_par_le_controle(agent):
    """Le modèle cite le taux de variation fourni par le programme : le coupe-circuit ne le retire pas."""
    module, _ = agent("sans objet")
    del module.JOURNAL[:]
    _, contexte, resultats, _, blocs = module.amorcer(QUESTION)
    variation = next(c for b in blocs for c in b["calculs"] if c["type"] == "TAUX_VARIATION")
    assert "Calculs du programme" in contexte and str(variation["valeur"]) in contexte
    phrase = f"{blocs[0]['id_unique']} : variation de {str(variation['valeur']).replace('.', ',')} % sur {variation['periode']}."
    module, faux = agent(phrase)
    r = module.repondre(QUESTION)
    assert not r["bloque"] and not r["commentaire_retire"] and r["commentaire"] == phrase
    assert r["controle"]["nombres_non_sources"] == []


def test_pourcentage_calcule_par_le_modele_refuse(agent):
    module, _ = agent("La croissance est de 4321,7 %.")
    r = module.repondre(QUESTION)
    assert r["commentaire_retire"] and 4321.7 in r["controle"]["nombres_non_sources"]


def test_outil_calculer_performance_reprend_le_taux_du_referentiel(module_agent, lire):
    _, execution = lire("/gouvernance/execution", comparable="true")
    if not execution["lignes"]:
        pytest.skip("aucun taux d'exécution calculable dans la base")
    ligne = execution["lignes"][0]
    resultat = module_agent.calculer_performance(ligne["indicateur_id"])
    taux = [c["valeur"] for c in resultat["calculs"] if c["type"] == "TAUX_EXECUTION"]
    assert ligne["taux_execution_pct"] in taux


# ----- 6. Validation des rapprochements -------------------------------------------------
@pytest.fixture
def fichier_decisions():
    """Sauvegarde reconciliation_decisions.csv et le remet en l'état après le test."""
    chemin = DOSSIER / "reconciliation_decisions.csv"
    if not chemin.exists():
        pytest.skip("reconciliation_decisions.csv absent")
    copie = chemin.read_bytes()
    yield chemin
    chemin.write_bytes(copie)


def decision_du_fichier(chemin, lien):
    with open(chemin, newline="", encoding="utf-8-sig") as f:
        return next(l["Décision"] for l in csv.DictReader(f, delimiter=";")
                    if (l["ID_plan"], l["ID_série"]) == (lien["indicateur_id"], lien["indicateur_lie_id"]))


def test_valider_rejeter_puis_remettre_a_l_etude(api, lire, fichier_decisions):
    if os.environ.get("RNI_JETON_ADMIN"):
        pytest.skip("écriture protégée par jeton : test non joué")
    _, avant = lire("/gouvernance/liens")
    proposes = [l for l in avant["liens"] if l["statut"] == "DEDUIT"]
    if not proposes:
        pytest.skip("aucun lien à trancher")
    lien = proposes[-1]
    cle = {"indicateur_id": lien["indicateur_id"], "indicateur_lie_id": lien["indicateur_lie_id"]}

    def etat():
        return next((l for l in lire("/gouvernance/liens")[1]["liens"] if (l["indicateur_id"], l["indicateur_lie_id"]) == tuple(cle.values())), None)

    try:
        r = requests.patch(api + "/gouvernance/liens", json=dict(cle, decision="VALIDE", observation="essai automatique"), timeout=30)
        assert r.status_code == 200 and r.json()["statut"] == "VALIDE"
        assert etat()["statut"] == "VALIDE" and decision_du_fichier(fichier_decisions, lien) == "VALIDE"
        _, fiche = lire(f"/indicateurs/{lien['indicateur_id']}")
        assert next(l for l in fiche["indicateurs_lies"] if l["id_unique"] == lien["indicateur_lie_id"])["statut"] == "VALIDE"

        r = requests.patch(api + "/gouvernance/liens", json=dict(cle, decision="REJETE"), timeout=30)
        assert r.status_code == 200 and etat()["statut"] == "REJETE"
        _, fiche = lire(f"/indicateurs/{lien['indicateur_id']}")
        assert lien["indicateur_lie_id"] not in [l["id_unique"] for l in fiche["indicateurs_lies"]]
    finally:
        r = requests.patch(api + "/gouvernance/liens", json=dict(cle, decision="A_REVOIR"), timeout=30)
    assert r.status_code == 200 and r.json()["statut"] == "DEDUIT"
    apres = etat()
    assert (apres["statut"], apres["relation"], apres["score"], apres["decision"]) == ("DEDUIT", lien["relation"], lien["score"], None)
    assert lire("/gouvernance/liens")[1]["par_statut"] == avant["par_statut"]


def test_decision_refusee_sur_lien_inconnu_ou_du_pilote(api, lire, fichier_decisions):
    if os.environ.get("RNI_JETON_ADMIN"):
        pytest.skip("écriture protégée par jeton : test non joué")
    inconnu = {"indicateur_id": "BF_MTDPCE_INF_998", "indicateur_lie_id": "BF_MTDPCE_INF_999", "decision": "VALIDE"}
    assert requests.patch(api + "/gouvernance/liens", json=inconnu, timeout=30).status_code == 404
    assert requests.patch(api + "/gouvernance/liens", json=dict(inconnu, decision="PEUT_ETRE"), timeout=30).status_code == 422
    pilote = next((l for l in lire("/gouvernance/liens")[1]["liens"] if not l["modifiable"]), None)
    if pilote:
        r = requests.patch(api + "/gouvernance/liens", json={"indicateur_id": pilote["indicateur_id"],
                                                             "indicateur_lie_id": pilote["indicateur_lie_id"], "decision": "REJETE"}, timeout=30)
        assert r.status_code == 409
    assert requests.patch(api + "/indicateurs", timeout=10).status_code == 405, "aucune autre écriture n'est ouverte"
    # Dédoublonnage (API 1.10.0) : la décision s'écrit dans le fichier d'arbitrage et s'annule sans laisser de trace
    arbitrage = DOSSIER / "10_dedoublonnage_decisions.csv"
    paires = lire("/gouvernance/dedoublonnage")[1]["paires_a_valider"]
    libre = next((p for p in paires if not p["decision"]), None)
    assert requests.patch(api + "/gouvernance/dedoublonnage", json={"id_a": "BF_MTDPCE_INF_998", "id_b": "BF_MTDPCE_INF_999", "decision": "DISTINCT"},
                          timeout=30).status_code == 404
    if libre and arbitrage.exists():
        copie, paire = arbitrage.read_bytes(), {"id_a": libre["id_b"], "id_b": libre["id_a"]}
        try:
            assert requests.patch(api + "/gouvernance/dedoublonnage", json=dict(paire, decision="PEUT_ETRE"), timeout=30).status_code == 422
            assert requests.patch(api + "/gouvernance/dedoublonnage", json=dict(paire, decision="DISTINCT", observation="essai"), timeout=30).status_code == 200
            lue = next(p for p in lire("/gouvernance/dedoublonnage")[1]["paires_a_valider"] if {p["id_a"], p["id_b"]} == set(paire.values()))
            assert (lue["decision"], lue["observation"]) == ("DISTINCT", "essai")
            assert requests.patch(api + "/gouvernance/dedoublonnage", json=dict(paire, decision="A_REVOIR"), timeout=30).status_code == 200
            assert arbitrage.read_bytes() == copie, "une décision annulée rend le fichier d'arbitrage identique"
        finally:
            arbitrage.write_bytes(copie)


def test_chaine_de_rattachement_distingue_explicite_et_deduit(lire):
    _, fiche = lire("/indicateurs/BF_MTDPCE_INF_001")
    chaine = fiche["chaine_rattachement"][0]
    assert chaine["statut"] == "SOURCE_DIRECTE"
    assert {p["deduit"] for p in chaine["prolongements"]} <= {True, False} and chaine["prolongements"]


# ----- 7. Stabilité des identifiants ----------------------------------------------------
def test_registre_des_identifiants_coherent():
    """Sans relancer l'extraction : chaque indicateur publié figure au registre, sous un identifiant unique et bien formé."""
    registre = json.loads((DOSSIER / "registre_ids.json").read_text(encoding="utf-8"))
    attribues = [v for v in registre.values() if isinstance(v, str) and MOTIF_ID.match(v)]
    assert attribues, "registre illisible"
    publies = [i["id_unique"] for i in json.loads((DOSSIER / "02_referentiel_mtdpce.json").read_text(encoding="utf-8"))["indicateurs"]]
    assert len(publies) == len(set(publies)) and all(MOTIF_ID.match(i) for i in publies)
    assert set(publies) <= set(attribues), "un indicateur publié n'est pas au registre"
    reconcilie = json.loads((DOSSIER / "referentiel_reconcilie.json").read_text(encoding="utf-8"))
    actuels = {i["id_unique"] for i in reconcilie["indicateurs"]}
    fondus = {f["id_unique"] for i in reconcilie["indicateurs"] for f in i.get("identifiants_fusionnes") or []}
    assert actuels | fondus == set(publies), "le dédoublonnage ne doit ni créer ni perdre d'identifiant"
    assert not actuels & fondus


@pytest.mark.skipif(os.environ.get("RNI_TEST_EXTRACTION") != "1", reason="long (deux extractions) : RNI_TEST_EXTRACTION=1 pour l'exécuter")
def test_double_extraction_memes_identifiants(tmp_path):
    """Deux exécutions de l'extraction dans une copie du dossier donnent les mêmes identifiants et le même registre."""
    for nom in ("00_extraction_et_filtrage_mtdpce.py", "02_modele_referentiel.schema.json", "registre_ids.json", "09_organisations.csv", "outils_csv.py",
                "config_metier.json"):
        shutil.copy(DOSSIER / nom, tmp_path / nom)
    sources = next((d for d in (DOSSIER / "sources", DOSSIER, DOSSIER.parent) if (d / "Matrice Plan d'action ministériel MTDPCE.xlsx").exists()), None)
    if sources is None:
        pytest.skip("fichiers sources absents")
    resultats = []
    for _ in range(2):
        subprocess.run([sys.executable, str(tmp_path / "00_extraction_et_filtrage_mtdpce.py"), "--sources", str(sources)],
                       cwd=tmp_path, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        referentiel = json.loads((tmp_path / "02_referentiel_mtdpce.json").read_text(encoding="utf-8"))
        resultats.append(({i["id_unique"]: i["libelle"] for i in referentiel["indicateurs"]}, (tmp_path / "registre_ids.json").read_bytes()))
    assert resultats[0][0] == resultats[1][0], "identifiants ou libellés différents entre deux exécutions"
    assert resultats[0][1] == resultats[1][1], "le registre a changé à la seconde exécution"
    assert resultats[0][1] == (DOSSIER / "registre_ids.json").read_bytes(), "le registre livré n'est pas celui que produit l'extraction"
