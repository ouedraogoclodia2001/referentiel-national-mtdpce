#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
03_agent_gouvernemental.py — Agent décisionnel local du Référentiel national d'indicateurs.

100 % hors ligne : modèle Ollama local (qwen2.5:7b) + API locale 02_api_referentiel.py. Aucun appel Internet.

Prérequis :
  - API lancée : python 02_api_referentiel.py              (http://127.0.0.1:8000)
  - Ollama lancé : ollama serve ; modèle : ollama pull qwen2.5:7b
  - pip install ollama requests

Usage :
  python 03_agent_gouvernemental.py                 # menu : [1] audit autonome, [2] questions libres
  python 03_agent_gouvernemental.py --modele llama3.1:8b
  python 03_agent_gouvernemental.py --question "Combien de bâtiments sont connectés au RESINA ?"

Utilisation comme module (tableau de bord 04) :
  repondre(question, historique=None) -> dict
    reponse            : texte complet (tableaux des données officielles + commentaire du modèle) ;
    donnees_officielles: séries et cibles réelles, extraites de l'API par le programme (liste de blocs) ;
    commentaire        : texte du modèle seul (None s'il a été retiré) ;
    appels             : journal des requêtes HTTP envoyées à l'API (outil, méthode, URL, statut) ;
    controle           : chiffres et identifiants du commentaire introuvables dans les résultats de l'API ;
    bloque, motif (AUCUNE_DONNEE | MODELE_INDISPONIBLE | NON_SOURCE | ERREUR | None), commentaire_retire, mots_cles ;
    jugement           : tri de pertinence du modèle (candidats soumis, identifiants retenus, motif).

Principe : LES CHIFFRES NE PASSENT PAS PAR LE MODÈLE.
  1. AMORÇAGE DÉTERMINISTE. Avant tout appel au modèle, le script extrait les mots-clés de la question,
     exécute lui-même rechercher_indicateurs(mot_cle=...), classe les indicateurs trouvés par pertinence du
     libellé, puis lit la série SDMX complète (avec bascule sur l'indicateur lié) et les cibles des meilleurs.
     Ces appels sont journalisés.
  1 bis. TRI DE PERTINENCE PAR LE MODÈLE (obligatoire pour toute question libre). La recherche par mots-clés ne fait que
     proposer des candidats ; le modèle reçoit la question et leurs libellés et désigne ceux qui répondent réellement à la
     question (réponse JSON, identifiants vérifiés par le programme). Aucun retenu -> MESSAGE_AUCUNE_DONNEE, aucune série.
     Modèle injoignable -> MESSAGE_MODELE_INDISPONIBLE, aucune série. Le modèle ne voit ni ne produit aucun chiffre ici.
  2. RESTITUTION PAR LE PROGRAMME. Les séries et les cibles lues sont retournées telles quelles dans
     "donnees_officielles" et mises en tableaux dans "reponse". Le modèle ne rédige qu'un commentaire.
  2 bis. CALCULS PAR LE PROGRAMME. Taux d'exécution, écart à la cible, écart absolu et taux de variation sont calculés
     en Python (calculs_performance, outil calculer_performance) et remis au modèle dans le contexte officiel : il les
     cite sans les recalculer, et le contrôle les reconnaît comme des valeurs sourcées.
  3. COUPE-CIRCUIT.
       a. aucun appel HTTP n'a retourné de données (HTTP 200 non vide) -> MESSAGE_AUCUNE_DONNEE, rien d'autre ;
       b. le commentaire cite un nombre ou un id_unique absent des résultats de l'API, après une relance
          corrective -> le commentaire est retiré, les données officielles restent affichées
          (BLOCAGE_STRICT = False : le commentaire est gardé avec un avertissement).
  Température 0.0 et graine fixe sur tous les appels ollama.chat.
"""
import argparse
import json
import os
import re
import sys
import unicodedata

import requests

try:
    import ollama
except ImportError:                                   # signalé à l'exécution, pas à l'import
    ollama = None

# ----------------------------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------------------------
API_URL = "http://127.0.0.1:8000"
OLLAMA_HOST = "http://127.0.0.1:11434"
MODELE = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
MAX_TOURS = 10               # nombre maximal d'allers-retours modèle <-> outils par question
MAX_CARS_OUTIL = 6000        # taille maximale d'un résultat d'outil transmis au modèle
MAX_OBSERVATIONS = 80        # observations transmises au modèle par indicateur
NUM_CTX = 8192
MANQUANT = "[MANQUANT]"

OPTIONS_OLLAMA = {"temperature": 0.0, "seed": 0, "num_ctx": NUM_CTX}   # aucune créativité numérique

# Double verrou
MESSAGE_AUCUNE_DONNEE = ("Le référentiel ne contient pas d'indicateur qui réponde à cette question. Il couvre les indicateurs du MTDPCE : "
                         "communications électroniques, économie numérique, postes et pilotage du ministère.")
MESSAGE_MODELE_INDISPONIBLE = "La question n'a pas pu être analysée : le modèle d'analyse ne répond pas."
JUGE_MAX_CANDIDATS = 12      # indicateurs soumis au modèle pour le tri de pertinence
BLOCAGE_STRICT = True        # True : une réponse citant un chiffre ou un ID non sourcé est bloquée
AMORCAGE_MAX_MOTS = 5        # mots-clés retenus par question
AMORCAGE_MAX_REQUETES = 10   # recherches automatiques par question
AMORCAGE_MAX_CANDIDATS = 12  # indicateurs trouvés par la recherche, soumis au tri de pertinence du modèle
AMORCAGE_DONNEES = 3         # candidats dont les données (série et cibles) sont lues d'office
MAX_SERIES_CONTEXTE = 12     # lignes de série par tableau transmises au modèle (l'utilisateur reçoit tout)
MAX_CARS_AMORCAGE = 3500     # taille maximale de chaque bloc de données injecté

MOTS_VIDES = set("""
a ai as au aux avec avez avons ce ces cet cette chez comme comment combien dans de des donc dont du elle elles en entre
est et etait ete etre eu il ils je la le les leur leurs lui ma mais me mes moi mon ne nos notre nous on ont ou par pas
plus pour pourquoi qu quand que quel quelle quelles quels qui quoi sa sans se ses si son sont sur ta te tes toi ton tous
tout toute toutes tres tu un une vers vos votre vous y depuis jusqu jusque pendant selon ainsi aussi alors
affiche afficher analyse analyser bilan compare comparer croise croiser decris decrire dis dire donne donner donnez
explique expliquer fais faire fournis fournir indique indiquer liste lister montre montrer peux peut pouvez presente
presenter resume resumer trouve trouver veux voudrais souhaite merci bonjour svp
actuel actuelle annee annees annuel annuelle chiffre chiffres cible cibles derniere dernier donnee donnees ecart etat
evolution evolue historique indicateur indicateurs information informations niveau nombre periode point programme
programmee programmees realise realisee reference resultat resultats serie series situation source sources taux
tendance total valeur valeurs burkina faso mtdpce ministere pta pnd pam sdmx
toujours jamais fiche domaine lie liee lies liees alerte alertes coherence qualite metadonnee metadonnees manquant
manquante manquants manquantes gouvernance audit completude officiel officielle
""".split())
DOMAINES = {"INF", "NUM", "SEC", "POS", "GOV", "TEL", "DIF", "MON", "SYN", "PND", "ITC", "CSM"}
MOTIF_GOUVERNANCE = r"alerte|coheren|qualit|metadonn|manquant|gouvernance|completude"

JOURNAL = []                 # requêtes API de la question en cours
VERBEUX = False              # True en terminal : affiche chaque appel d'outil
_DERNIER = {}                # dernier résultat brut d'outil (pour les données officielles)
_DERNIER_BLOC = {}           # bloc de données construit par l'outil calculer_performance
_JUGEMENT = {}               # tri de pertinence de la question en cours

PROMPT_SYSTEME = """Tu es l'agent décisionnel du Référentiel national d'indicateurs du Burkina Faso (MTDPCE).

SOUVERAINETÉ STATISTIQUE
- Ta seule source est le référentiel national, interrogé par tes outils. Tu n'utilises aucune autre source,
  aucune connaissance générale, aucune estimation.

ZÉRO HALLUCINATION
- Chaque chiffre, année, libellé et identifiant de ta réponse doit figurer dans un résultat d'outil de cette
  conversation. Tu ne calcules pas de valeur qui n'y figure pas, sauf un écart simple entre deux valeurs citées.
- Les taux d'exécution, les écarts à la cible et les taux de variation sont calculés par le programme : ils figurent
  sous « Calculs du programme » dans le contexte officiel et dans le résultat de l'outil calculer_performance. Tu les
  cites tels quels, avec leur période. Tu ne calcules aucun autre pourcentage ; un calcul absent s'écrit [MANQUANT].
- Si une information est absente des résultats, tu écris exactement [MANQUANT]. Tu ne la remplaces jamais.
- Tu signales toute métadonnée [MANQUANT] rencontrée (définition, formule, unité, source officielle).

CITATION OBLIGATOIRE
- Pour chaque valeur : l'ID de l'indicateur (ex. BF_MTDPCE_INF_002), l'année, l'unité et la source
  (document et localisation fournis par l'outil, ex. DOC_PTA_2026, DOC_ANNUAIRE_2023 — Tableau 2.4.03).
- Si une série vient d'un indicateur lié, tu cites les deux ID et la relation (IDENTIQUE ou PROCHE).
  Une relation PROCHE n'est pas la même grandeur : tu le dis.

CONTEXTE OFFICIEL
- Chaque question arrive précédée d'un bloc [CONTEXTE OFFICIEL] : ce sont des résultats réels de l'API, obtenus
  automatiquement. Les seuls identifiants valides sont ceux de ce bloc et de tes résultats d'outils.
- Si ni le contexte ni tes outils ne donnent l'information, ta réponse est [MANQUANT]. Tu n'inventes ni série,
  ni identifiant, ni source.

MÉTHODE
1. rechercher_indicateurs pour trouver les id_unique (ne devine jamais un identifiant).
2. obtenir_fiche_indicateur pour les cibles (PTA, PAM, PND), la traçabilité, les conflits arbitrés et
   les indicateurs liés.
3. obtenir_donnees_sdmx pour les valeurs observées. Si l'indicateur n'a pas de série directe, l'outil
   interroge lui-même les indicateurs liés : utilise ces données en citant le lien.
4. calculer_performance pour un taux d'exécution, un écart à la cible ou un taux de variation.
5. auditer_gouvernance pour la qualité des données d'un domaine.
Tu appelles les outils autant de fois que nécessaire avant de répondre. Tu réponds en français,
de façon brève et structurée, sans phrase d'introduction.

RÔLE
- Les tableaux de données du contexte officiel sont affichés à l'utilisateur par le programme. Tu ne les
  recopies pas : tu rédiges le commentaire qui répond à la question, en citant les valeurs clés avec leur
  année, leur unité, l'identifiant et la source."""

MISSION_AUDIT = """Mission : audit décisionnel de la connectivité et des infrastructures numériques du MTDPCE.
Croise les cibles du PTA 2026 avec les séries historiques.

Étapes obligatoires, avec tes outils :
1. rechercher_indicateurs(domaine="INF", niveau_planification="OPERATIONNEL", agence="MTDPCE", mot_cle="fibre optique"),
   puis la même recherche avec mot_cle="RESINA".
2. Pour chacun des 3 premiers indicateurs trouvés au total : obtenir_fiche_indicateur, relever les cibles du cadre
   PTA_2026 (et PAM_2026_2028 à défaut), les conflits arbitrés et les indicateurs liés.
3. Pour chacun de ces indicateurs : obtenir_donnees_sdmx(id_unique, ref_area="BF") pour la série historique.
4. auditer_gouvernance(domaine="INF").

Livrable :
A. Tableau : ID | libellé | dernière valeur observée (année, ID de la série, source) | cible PTA 2026 (source) | écart.
B. Tendance historique de chaque série (première et dernière valeur).
C. Qualité : alertes, conflits arbitrés, métadonnées [MANQUANT].
D. Trois recommandations, chacune appuyée sur un chiffre cité ci-dessus."""


# ----------------------------------------------------------------------------------------
# ACCÈS À L'API LOCALE (journalisé)
# ----------------------------------------------------------------------------------------
def _api(outil, chemin, params=None):
    """GET sur l'API locale. Retourne (code HTTP, JSON) et journalise la requête."""
    params = {k: v for k, v in (params or {}).items() if v not in (None, "", "null", "None")}
    try:
        r = requests.get(API_URL + chemin, params=params, timeout=60)
    except requests.RequestException as e:
        JOURNAL.append({"outil": outil, "methode": "GET", "url": API_URL + chemin, "statut": None,
                        "erreur": type(e).__name__, "donnees": False})
        return None, {"detail": f"API injoignable sur {API_URL} ({type(e).__name__})"}
    try:
        corps = r.json()
    except ValueError:
        corps = {"detail": r.text[:300]}
    # « donnees » : HTTP 200 avec un contenu non vide (une recherche à 0 résultat ne compte pas)
    donnees = r.status_code == 200 and bool(corps) and not (isinstance(corps, dict) and corps.get("total") == 0)
    JOURNAL.append({"outil": outil, "methode": "GET", "url": r.url, "statut": r.status_code, "octets": len(r.content),
                    "donnees": donnees})
    if VERBEUX:
        print(f"    -> GET {r.url}  [HTTP {r.status_code}]")
    return r.status_code, corps


def _erreur(code, corps):
    detail = corps.get("detail") if isinstance(corps, dict) else corps
    return {"erreur": f"HTTP {code}", "detail": detail}


def _observations(message):
    """Décode un message SDMX-JSON 2.0 en lignes plates."""
    structure = message["data"]["structures"][0]
    dims = structure["dimensions"]["series"]
    temps = structure["dimensions"]["observation"][0]["values"]
    att_series = structure["attributes"]["series"]
    att_obs = structure["attributes"]["observation"]

    def code(v):
        return v.get("id", v.get("value"))

    lignes = []
    for cle, serie in message["data"]["dataSets"][0]["series"].items():
        base = {d["id"]: code(d["values"][int(i)]) for d, i in zip(dims, cle.split(":"))}
        for att, i in zip(att_series, serie.get("attributes", [])):
            base[att["id"]] = None if i is None else (code(att["values"][i]) if "values" in att else i)
        for i_t, obs in serie["observations"].items():
            ligne = dict(base, TIME_PERIOD=temps[int(i_t)]["id"], OBS_VALUE=obs[0])
            for att, v in zip(att_obs, obs[1:]):
                ligne[att["id"]] = code(att["values"][v]) if ("values" in att and v is not None) else v
            lignes.append(ligne)
    return lignes


def _serie_compacte(id_unique, message, limite=MAX_OBSERVATIONS):
    """Résumé d'un message SDMX pour le modèle : séries, source, observations (les plus récentes d'abord limitées)."""
    lignes = sorted(_observations(message), key=lambda l: (l["SERIES"], l["REF_AREA"], l["VENTILATION"], l["TIME_PERIOD"]))
    series = {}
    for l in lignes:
        cle = (l["SERIES"], l["REF_AREA"], l["SEX"], l["AGE"], l["VENTILATION"])
        s = series.setdefault(cle, {
            "serie": l["SERIES"], "REF_AREA": l["REF_AREA"], "SEX": l["SEX"], "AGE": l["AGE"],
            "VENTILATION": l["VENTILATION"], "unite": l.get("UNIT_MEASURE"), "source": l.get("SOURCE_DETAIL"),
            "observations": {}})
        s["observations"][l["TIME_PERIOD"]] = l["OBS_VALUE"] if l["OBS_VALUE"] is not None else MANQUANT
    sortie = {"id_unique": id_unique, "nb_observations": len(lignes), "series": list(series.values())}
    transmis = 0
    for n, s in enumerate(sortie["series"]):
        transmis += len(s["observations"])
        if limite and transmis > limite:
            sortie["series"] = sortie["series"][:n + 1]
            sortie["avertissement"] = (f"Résultat limité à {n + 1} séries sur {len(series)} : "
                                       "préciser ref_area ou time_period.")
            break
    return sortie


# ----------------------------------------------------------------------------------------
# LES 4 OUTILS
# ----------------------------------------------------------------------------------------
def rechercher_indicateurs(domaine=None, niveau_planification=None, mot_cle=None, agence=None, _outil="rechercher_indicateurs"):
    """Recherche multicritère d'indicateurs (GET /indicateurs). Filtres combinés par ET."""
    domaine = str(domaine or "").strip().upper() or None
    if domaine and domaine not in DOMAINES:
        return {"erreur": f"domaine inconnu : {domaine}", "domaines_valides": sorted(DOMAINES)}
    code, corps = _api(_outil, "/indicateurs", {
        "domaine": domaine, "niveau_planification": niveau_planification, "mot_cle": mot_cle,
        "agence": agence, "limite": 20})
    if code != 200:
        return _erreur(code, corps)
    return {"total": corps["total"], "transmis": len(corps["resultats"]), "indicateurs": [
        {"id_unique": r["id_unique"], "libelle": r["libelle"], "domaine": r["domaine"],
         "niveau_planification": r["niveau_planification"], "unite": r["unit_measure"],
         "structure_responsable": r["structure_responsable"], "nb_observations": r["nb_observations"]}
        for r in corps["resultats"]]}


def obtenir_fiche_indicateur(id_unique, _outil="obtenir_fiche_indicateur"):
    """Fiche complète d'un indicateur (GET /indicateurs/{id_unique})."""
    code, f = _api(_outil, f"/indicateurs/{str(id_unique).strip()}")
    if code != 200:
        return _erreur(code, f)
    return {
        "id_unique": f["id_unique"], "libelle": f["libelle"], "agence": f["agence"], "domaine": f["domaine"],
        "niveau_resultat": f["niveau_resultat"],
        "niveau_planification": f["niveau_planification"]["valeur"],
        "definition": f["definition"]["valeur"], "formule_math": f["formule_math"]["valeur"],
        "unite": f["unit_measure"]["valeur"], "periodicite": f["freq"]["valeur"],
        "source_officielle": f["source_officielle"]["valeur"], "structure_responsable": f["structure_responsable"],
        "metadonnees_manquantes": f["metadonnees_manquantes"],
        "cibles": [{"cadre": c["cadre_id"], "type": c["type_valeur"], "annee": c["time_period"] or MANQUANT,
                    "valeur": c["valeur"] if c["valeur"] is not None else (c["valeur_texte"] or MANQUANT),
                    "unite": c["unit_measure"], "source": f"{c['source']['document_id']} — {c['source']['localisation']}"}
                   for c in f["cibles"]],
        "tracabilite": sorted({(t["cadre_id"], t["noeud_code"], t["noeud_aligne"] or "", t["noeud_aligne_niveau_2"] or "")
                               for t in f["tracabilite"]}),
        "conflits_arbitres": [{"champ": c.get("champ"), "cle": c.get("cle"), "valeur_retenue": c.get("valeur_retenue"),
                               "document_retenu": (c.get("source_retenue") or {}).get("document_id"),
                               "valeur_ecartee": c.get("valeur_ecartee"),
                               "document_ecarte": (c.get("source_ecartee") or {}).get("document_id")}
                              for c in f["conflits_arbitres"]],
        "indicateurs_lies": [{"id_unique": l["id_unique"], "libelle": l["libelle"], "relation": l["relation"],
                              "statut": l.get("statut"), "score": l.get("score"), "commentaire": l.get("commentaire")}
                             for l in f["indicateurs_lies"]],
        "series_directes": [{"serie": s["code"], "nb_observations": s["nb_observations"],
                             "periode": f"{s['periode_debut']}-{s['periode_fin']}"} for s in f["series"]],
        "alertes": f["alertes"],
        "sens_evolution": ((f.get("fiche_methodologique") or {}).get("sens_evolution") or {}).get("valeur") or MANQUANT,
        "type_agregation": ((f.get("fiche_methodologique") or {}).get("type_agregation") or {}).get("valeur") or MANQUANT,
    }


def obtenir_donnees_sdmx(id_unique, ref_area=None, time_period=None, _outil="obtenir_donnees_sdmx", _complet=False):
    """Observations SDMX d'un indicateur (GET /sdmx/data/{id_unique}).

    Sans série directe, les données viennent de l'indicateur lié : soit l'API bascule elle-même
    (champ serie_heritee_de), soit l'outil lit la fiche et interroge les indicateurs liés.
    """
    id_unique = str(id_unique).strip()
    filtres = {"ref_area": ref_area, "time_period": time_period}
    limite = None if _complet else MAX_OBSERVATIONS      # l'amorçage lit la série entière
    code, corps = _api(_outil, f"/sdmx/data/{id_unique}", filtres)
    if code == 200:
        heritage = corps.get("serie_heritee_de")
        if not heritage:
            return dict(_serie_compacte(id_unique, corps, limite), serie_directe=True)
        porteur = heritage.get("id_unique")              # l'API a basculé sur la série de l'indicateur lié
        bloc = _serie_compacte(porteur, corps, limite)
        bloc.pop("id_unique", None)
        return {"id_unique": id_unique, "serie_directe": False,
                "message": f"Aucune série directe pour {id_unique} : données de l'indicateur lié {porteur}.",
                "donnees_via_indicateurs_lies": [dict({
                    "id_unique_lie": porteur, "libelle": heritage.get("libelle"), "relation": heritage.get("relation"),
                    "statut_du_lien": heritage.get("statut"), "score": heritage.get("score"),
                    "commentaire": heritage.get("commentaire")}, **bloc)],
                "autres_indicateurs_lies": heritage.get("autres_series_liees") or []}
    if code != 404:
        return _erreur(code, corps)

    # Pas de série directe et pas de bascule côté API : passage par les indicateurs liés de la fiche
    code_f, fiche = _api(_outil, f"/indicateurs/{id_unique}")
    if code_f != 200:
        return _erreur(code_f, fiche)
    sortie = {"id_unique": id_unique, "libelle": fiche["libelle"], "serie_directe": False,
              "message": "Aucune série directe pour cet indicateur avec ces filtres.", "donnees_via_indicateurs_lies": []}
    for lien in fiche["indicateurs_lies"]:
        code_l, corps_l = _api(_outil, f"/sdmx/data/{lien['id_unique']}", filtres)
        bloc = {"id_unique_lie": lien["id_unique"], "libelle": lien["libelle"], "relation": lien["relation"],
                "commentaire": lien.get("commentaire")}
        if code_l == 200 and not corps_l.get("serie_heritee_de"):
            bloc.update(_serie_compacte(lien["id_unique"], corps_l, limite))
            bloc.pop("id_unique", None)
        else:
            bloc["observations"] = MANQUANT
        sortie["donnees_via_indicateurs_lies"].append(bloc)
    if not sortie["donnees_via_indicateurs_lies"]:
        sortie["message"] += f" Aucun indicateur lié : données {MANQUANT}."
    return sortie


def auditer_gouvernance(domaine=None, _outil="auditer_gouvernance"):
    """Alertes de cohérence et métadonnées [MANQUANT] par domaine (GET /gouvernance/audit)."""
    domaine = str(domaine or "").strip().upper() or None
    if domaine and domaine not in DOMAINES:
        return {"erreur": f"domaine inconnu : {domaine}", "domaines_valides": sorted(DOMAINES)}
    code, corps = _api(_outil, "/gouvernance/audit", {"domaine": domaine, "detail": "false"})
    if code != 200:
        return _erreur(code, corps)
    return {"synthese": corps["synthese"],
            "par_domaine": [{k: d[k] for k in ("domaine", "nb_indicateurs", "nb_indicateurs_incomplets", "par_champ")}
                            for d in corps["metadonnees_manquantes"]],
            "alertes": [{"id_unique": a["id_unique"], "niveau": a["niveau"], "message": a["message"]}
                        for a in corps["alertes"][:15]],
            "alertes_transmises": min(15, len(corps["alertes"]))}


def taux_execution_referentiel(id_unique, _outil="calculer_performance"):
    """Taux d'exécution tenus par le référentiel (GET /gouvernance/execution, vue v_taux_execution) : dernière observation
    nationale rapportée à la cible de chaque ancrage, pour un lien validé de même grandeur et de même unité."""
    code, corps = _api(_outil, "/gouvernance/execution", {"indicateur": id_unique, "comparable": "true"})
    if code != 200:
        return []
    return [{"type": "TAUX_EXECUTION", "serie": "Ensemble (BF)", "periode": f"{l['annee_observation']} / {l['cible_annee']}",
             "libelle": f"Taux d'exécution de la cible {l['cible_annee']} ({l['cadre_id']}"
                        + (", cible cumulée" if l.get("cible_type") == "CIBLE_CUMULEE" else "") + ")",
             "valeur": l["taux_execution_pct"], "unite": "%",
             "detail": f"{_fmt(l['valeur_observee'])} observé en {l['annee_observation']} / {_fmt(l['cible_valeur'])} ciblé en {l['cible_annee']} x 100 "
                       f"(série de {l['indicateur_serie_id']}, lien validé, relation {l['relation']})"}
            for l in corps.get("lignes", []) if l.get("taux_execution_pct") is not None]


def calculer_performance(id_unique, _outil="calculer_performance"):
    """Indicateurs dérivés calculés par le programme (voir calculs_performance) à partir de la fiche et de la série."""
    id_unique = str(id_unique).strip()
    fiche = obtenir_fiche_indicateur(id_unique, _outil=_outil)
    if "erreur" in fiche:
        return fiche
    sdmx = obtenir_donnees_sdmx(id_unique, _outil=_outil, _complet=True)
    bloc = _bloc_donnees(id_unique, fiche.get("libelle"), sdmx, fiche, taux_execution_referentiel(id_unique, _outil))
    _DERNIER_BLOC.clear()
    _DERNIER_BLOC.update(bloc)
    return {"id_unique": id_unique, "libelle": bloc["libelle"], "calculs": bloc["calculs"] or MANQUANT,
            "note": "Valeurs calculées par le programme à partir des observations et des cibles du référentiel. À citer telles quelles."
                    if bloc["calculs"] else "Aucun calcul possible : il faut au moins deux années observées, ou une cible de même unité que la série."}


FONCTIONS = {f.__name__: f for f in (rechercher_indicateurs, obtenir_fiche_indicateur, obtenir_donnees_sdmx, auditer_gouvernance,
                                     calculer_performance)}


def _schema(nom, description, proprietes, requis=()):
    return {"type": "function", "function": {"name": nom, "description": description,
            "parameters": {"type": "object", "properties": proprietes, "required": list(requis)}}}


OUTILS = [
    _schema("rechercher_indicateurs",
            "Recherche d'indicateurs du référentiel. Tous les filtres sont facultatifs et combinés par ET. "
            "Retourne id_unique, libellé, domaine, niveau de planification, unité, nombre d'observations.", {
                "domaine": {"type": "string", "enum": sorted(DOMAINES), "description": "Code sur 3 lettres : INF (infrastructures), NUM (numérique), "
                            "SEC (sécurité), POS (poste), GOV (pilotage), TEL, DIF, MON, SYN (séries statistiques), PND, ITC, CSM."},
                "niveau_planification": {"type": "string", "enum": ["EXPLORATOIRE", "STRATEGIQUE", "OPERATIONNEL", "HORS_PLANIFICATION"]},
                "mot_cle": {"type": "string", "description": "Mots du libellé, ex. « fibre optique »."},
                "agence": {"type": "string", "description": "Sigle de l'agence dans l'identifiant, ex. MTDPCE."}}),
    _schema("obtenir_fiche_indicateur",
            "Fiche complète d'un indicateur : métadonnées, cibles (PTA, PAM, PND) avec source, traçabilité, "
            "conflits arbitrés, indicateurs liés, alertes.", {
                "id_unique": {"type": "string", "description": "Identifiant exact, ex. BF_MTDPCE_INF_002."}}, ["id_unique"]),
    _schema("obtenir_donnees_sdmx",
            "Valeurs observées (séries SDMX) d'un indicateur. Si l'indicateur n'a pas de série directe, "
            "retourne les séries de ses indicateurs liés (champ donnees_via_indicateurs_lies).", {
                "id_unique": {"type": "string", "description": "Identifiant exact de l'indicateur."},
                "ref_area": {"type": "string", "description": "BF (national) ou BF-01 à BF-13 (régions), séparés par des virgules."},
                "time_period": {"type": "string", "description": "Année (2023) ou intervalle (2019:2023)."}}, ["id_unique"]),
    _schema("auditer_gouvernance",
            "Qualité des données : alertes de cohérence et nombre de métadonnées [MANQUANT] par domaine et par champ.", {
                "domaine": {"type": "string", "enum": sorted(DOMAINES), "description": "Code de domaine sur 3 lettres (facultatif)."}}),
    _schema("calculer_performance",
            "Calculs exacts faits par le programme sur un indicateur : taux d'exécution (valeur observée / cible de la même année x 100), "
            "écart à la cible, niveau atteint par rapport à une cible future, écart absolu et taux de variation entre la première et la "
            "dernière année de la série. À appeler pour toute question de performance, d'atteinte de cible ou de croissance.", {
                "id_unique": {"type": "string", "description": "Identifiant exact de l'indicateur."}}, ["id_unique"]),
]


# ----------------------------------------------------------------------------------------
# BOUCLE AUTONOME D'EXÉCUTION D'OUTILS
# ----------------------------------------------------------------------------------------
def _executer(nom, arguments):
    fonction = FONCTIONS.get(nom)
    if fonction is None:
        return json.dumps({"erreur": f"outil inconnu : {nom}", "outils_disponibles": list(FONCTIONS)}, ensure_ascii=False)
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    attendus = [v for v in fonction.__code__.co_varnames[:fonction.__code__.co_argcount] if not v.startswith("_")]
    args = {k: v for k, v in dict(arguments or {}).items() if k in attendus and v not in (None, "", "null", "None")}
    if VERBEUX:
        print(f"  [outil] {nom}({', '.join(f'{k}={v!r}' for k, v in args.items())})")
    try:
        resultat = fonction(**args)
    except TypeError as e:
        resultat = {"erreur": f"arguments invalides pour {nom} : {e}"}
    _DERNIER.clear()
    _DERNIER.update(nom=nom, arguments=args, resultat=resultat)
    texte = json.dumps(resultat, ensure_ascii=False, default=str)
    return texte if len(texte) <= MAX_CARS_OUTIL else texte[:MAX_CARS_OUTIL] + " …[résultat tronqué : préciser la demande]"


def _nombres(texte):
    """Nombres d'un texte, normalisés (espaces de milliers retirés, virgule décimale -> point)."""
    texte = re.sub(r"BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}|DOC_[A-Z0-9_]+|S_[A-Z0-9_]+|BF-[0-9]{2}", " ", texte)
    trouves = set()
    for brut in re.findall(r"(?<![\w.])-?\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|(?<![\w.])-?\d+(?:[.,]\d+)?", texte):
        try:
            trouves.add(round(float(re.sub(r"[   ]", "", brut).replace(",", ".")), 6))
        except ValueError:
            pass
    return trouves


def controler(reponse, resultats_outils, question=""):
    """Nombres et identifiants de la réponse absents des résultats de l'API (les nombres de la question sont admis)."""
    source = "\n".join(resultats_outils)
    connus = _nombres(source) | _nombres(question)
    connus |= {abs(a - b) for a in list(connus)[:400] for b in list(connus)[:400]} if len(connus) <= 400 else set()
    suspects = sorted(n for n in _nombres(reponse) if abs(n) > 12 and n not in connus and abs(n) not in connus)
    ids = sorted({i for i in re.findall(r"BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}", reponse) if i not in source and i not in question})
    return {"nombres_non_sources": [int(n) if n == int(n) else n for n in suspects], "identifiants_non_sources": ids,
            "nb_requetes_api": len(JOURNAL), "nb_requetes_avec_donnees": sum(1 for a in JOURNAL if a.get("donnees")),
            "conforme": not suspects and not ids and any(a.get("donnees") for a in JOURNAL)}


# ----------------------------------------------------------------------------------------
# VERROU 1 : AMORÇAGE DÉTERMINISTE ET DONNÉES OFFICIELLES
# ----------------------------------------------------------------------------------------
def _sans_accent(texte):
    return "".join(c for c in unicodedata.normalize("NFD", str(texte).lower()) if unicodedata.category(c) != "Mn")


def extraire_mots_cles(question):
    """Mots significatifs de la question : sans accents, sans mots vides, sans nombres, pluriel retiré."""
    mots = []
    for brut in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", re.sub(r"BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}", " ", question)):
        sigle = brut.isupper() and len(brut) >= 3
        mot = _sans_accent(brut)
        if mot in MOTS_VIDES or (len(mot) < 4 and not sigle) or (sigle and brut in DOMAINES):
            continue
        if not sigle and len(mot) > 5 and mot[-1] in "sx":
            mot = mot[:-1]
        if mot not in MOTS_VIDES and mot not in mots:
            mots.append(mot)
    return mots[:AMORCAGE_MAX_MOTS]


def _bloc_donnees(id_unique, libelle=None, sdmx=None, fiche=None, execution=None):
    """Bloc de données officielles d'un indicateur, construit par le programme à partir des résultats d'outils.

    {"id_unique", "libelle", "series": [{"id_unique" (porteur de la série), "libelle", "relation" (None si
    série directe, sinon IDENTIQUE/PROCHE), "ref_area", "sex", "age", "ventilation", "unite", "source",
    "observations": {année: valeur}}], "cibles": [{"cadre", "type", "annee", "valeur", "unite", "source"}]}
    """
    bloc = {"id_unique": id_unique, "libelle": libelle or MANQUANT, "series": [], "cibles": [], "calculs": [],
            "execution": list(execution or [])}
    if isinstance(fiche, dict) and "erreur" not in fiche:
        bloc["libelle"] = fiche.get("libelle") or bloc["libelle"]
        bloc["cibles"] = list(fiche.get("cibles") or [])
        bloc["sens_evolution"], bloc["type_agregation"] = fiche.get("sens_evolution"), fiche.get("type_agregation")
    if isinstance(sdmx, dict) and "erreur" not in sdmx:
        if sdmx.get("serie_directe"):
            groupes = [(id_unique, bloc["libelle"], None, sdmx.get("series") or [])]
        else:
            groupes = [(g.get("id_unique_lie"), g.get("libelle") or MANQUANT, g.get("relation") or MANQUANT, g["series"])
                       for g in sdmx.get("donnees_via_indicateurs_lies") or [] if isinstance(g.get("series"), list)]
        for porteur, lib, relation, series in groupes:
            for s in series:
                bloc["series"].append({
                    "id_unique": porteur, "libelle": lib, "relation": relation, "ref_area": s.get("REF_AREA"),
                    "sex": s.get("SEX"), "age": s.get("AGE"), "ventilation": s.get("VENTILATION"),
                    "unite": s.get("unite") or MANQUANT, "source": s.get("source") or MANQUANT,
                    "observations": dict(s.get("observations") or {})})
    bloc["calculs"] = calculs_performance(bloc)
    return bloc


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _arrondi(v, decimales=1):
    v = round(float(v), decimales)
    return int(v) if v == int(v) else v


def _fmt(v):
    """Nombre écrit à la française (espace de milliers, virgule décimale)."""
    v = _arrondi(v, 2)
    return f"{v:,}".replace(",", " ").replace(".", ",")


MAX_SERIES_CALCULS = 12      # lignes de série sur lesquelles la variation est calculée (le total national en premier)


def calculs_performance(bloc):
    """Indicateurs dérivés d'un bloc de données, calculés par le programme (jamais par le modèle), arrondis à 0,1.

    Par ligne de série ayant au moins deux années chiffrées : ECART_ABSOLU (dernière - première valeur) et TAUX_VARIATION
    ((dernière - première) / |première| x 100). Pour la ligne de référence (total national, ou seule ligne) d'une série
    directe ou liée IDENTIQUE, de même unité que la cible : TAUX_EXECUTION (observé / cible de la même année x 100) et
    ECART_A_LA_CIBLE (observé - cible) ; à défaut d'observation l'année de la cible, NIVEAU_ATTEINT (dernière valeur
    observée / cible x 100), signalé comme indicatif si les périodes s'additionnent (agrégation SOMME).
    Chaque ligne : {"type", "libelle", "serie", "periode", "valeur", "unite", "detail" (opérandes et formule)}."""
    calculs = []
    sens, agregation = bloc.get("sens_evolution"), bloc.get("type_agregation")
    groupes = {}
    for s in bloc["series"]:
        groupes.setdefault((s["id_unique"], s["relation"], s["unite"]), []).append(s)
    for (porteur, relation, unite), series in groupes.items():
        series = sorted(series, key=lambda s: _etiquette_serie(s) != "Ensemble (BF)")
        via = "" if not relation else f" (série de l'indicateur lié {porteur}, relation {relation})"
        for s in series[:MAX_SERIES_CALCULS]:
            points = sorted((a, v) for a, v in s["observations"].items() if _num(v) and str(a).isdigit())
            if len(points) < 2:
                continue
            (a0, v0), (a1, v1) = points[0], points[-1]
            nom, periode = _etiquette_serie(s), f"{a0}-{a1}"
            calculs.append({"type": "ECART_ABSOLU", "libelle": "Écart absolu", "serie": nom, "periode": periode,
                            "valeur": _arrondi(v1 - v0, 2), "unite": unite,
                            "detail": f"{_fmt(v1)} ({a1}) - {_fmt(v0)} ({a0}){via}"})
            if v0 != 0:
                calculs.append({"type": "TAUX_VARIATION", "libelle": "Taux de variation globale", "serie": nom, "periode": periode,
                                "valeur": _arrondi((v1 - v0) / abs(v0) * 100), "unite": "%",
                                "detail": f"({_fmt(v1)} - {_fmt(v0)}) / {_fmt(abs(v0))} x 100{via}"})
        if relation not in (None, "IDENTIQUE") or len(groupes) != 1:
            continue                                         # grandeur voisine ou plusieurs séries sources : pas de rapport à la cible
        reference = next((s for s in series if _etiquette_serie(s) == "Ensemble (BF)"), series[0] if len(series) == 1 else None)
        if reference is None:
            continue
        obs = {str(a): v for a, v in reference["observations"].items() if _num(v) and str(a).isdigit()}
        if not obs:
            continue
        derniere = max(obs)
        indicatif = (" Réalisations comptées par année : rapprochement indicatif entre deux années différentes."
                     if agregation == "SOMME" else "")
        lecture = " Indicateur à faire baisser : un taux inférieur à 100 % est favorable." if sens == "DECROISSANT" else ""
        for c in bloc["cibles"]:
            annee, cible = str(c.get("annee")), c.get("valeur")
            if c.get("type") not in ("CIBLE_ANNUELLE", "CIBLE_FINALE") or not _num(cible) or cible == 0 or not annee.isdigit():
                continue
            if c.get("unite") != unite:
                continue                                     # unités différentes : aucun rapport calculé
            nom = _etiquette_serie(reference)
            if annee in obs:
                calculs.append({"type": "TAUX_EXECUTION", "libelle": f"Taux d'exécution de la cible {annee} ({c.get('cadre')})", "serie": nom,
                                "periode": annee, "valeur": _arrondi(obs[annee] / cible * 100), "unite": "%",
                                "detail": f"{_fmt(obs[annee])} observé / {_fmt(cible)} ciblé x 100{via}.{lecture}"})
                calculs.append({"type": "ECART_A_LA_CIBLE", "libelle": f"Écart à la cible {annee} ({c.get('cadre')})", "serie": nom,
                                "periode": annee, "valeur": _arrondi(obs[annee] - cible, 2), "unite": unite,
                                "detail": f"{_fmt(obs[annee])} observé - {_fmt(cible)} ciblé{via}"})
            elif annee > derniere:
                calculs.append({"type": "NIVEAU_ATTEINT", "libelle": f"Niveau atteint en {derniere} par rapport à la cible {annee} ({c.get('cadre')})",
                                "serie": nom, "periode": f"{derniere} / {annee}", "valeur": _arrondi(obs[derniere] / cible * 100), "unite": "%",
                                "detail": f"{_fmt(obs[derniere])} observé en {derniere} / {_fmt(cible)} ciblé en {annee} x 100{via}.{lecture}{indicatif}"})
    return list(bloc.get("execution") or []) + calculs


def _etiquette_serie(s):
    """Libellé court d'une ligne de série : zone, ventilation, sexe, âge (les totaux sont omis)."""
    parties = [s["ref_area"]] if s.get("ref_area") not in (None, "BF") else []
    parties += [str(s[k]) for k in ("ventilation", "sex", "age") if s.get(k) not in (None, "_T", "_Z")]
    return " · ".join(parties) or "Ensemble (BF)"


def _cellule(v):
    return "" if v is None else str(v).replace("|", "/").replace("\n", " ")


def tableaux_markdown(bloc, max_series=None):
    """Tableaux Markdown d'un bloc de données officielles (une table par série source, une table de cibles)."""
    lignes = [f"**{bloc['id_unique']} — {bloc['libelle'][:160]}**"]
    groupes = {}
    for s in bloc["series"]:
        groupes.setdefault((s["id_unique"], s["relation"], s["unite"], s["source"], s["libelle"]), []).append(s)
    for (porteur, relation, unite, source, lib), series in groupes.items():
        if relation:
            lignes.append(f"\nSérie de l'indicateur lié {porteur} — {lib} (relation {relation}"
                          + (" : grandeur différente" if relation == "PROCHE" else "") + f"). Unité : {unite}. Source : {source}.")
        else:
            lignes.append(f"\nValeurs observées. Unité : {unite}. Source : {source}.")
        annees = sorted({a for s in series for a in s["observations"]})
        lignes.append("| Série | " + " | ".join(annees) + " |")
        lignes.append("|---|" + "---:|" * len(annees))
        for s in series[:max_series] if max_series else series:
            lignes.append(f"| {_cellule(_etiquette_serie(s))} | " + " | ".join(_cellule(s["observations"].get(a)) for a in annees) + " |")
        if max_series and len(series) > max_series:
            lignes.append(f"({len(series) - max_series} autres lignes de cette série sont affichées à l'utilisateur.)")
    if bloc["cibles"]:
        lignes.append("\nCibles et références programmées.")
        lignes.append("| Cadre | Type | Année | Valeur | Unité | Source |")
        lignes.append("|---|---|---|---:|---|---|")
        for c in bloc["cibles"]:
            lignes.append("| " + " | ".join(_cellule(c.get(k)) for k in ("cadre", "type", "annee", "valeur", "unite", "source")) + " |")
    calculs = bloc.get("calculs") or []
    if calculs:
        retenus = calculs[:max_series * 3] if max_series else calculs
        lignes.append("\nCalculs du programme (valeurs exactes, à citer telles quelles).")
        lignes.append("| Calcul | Série | Période | Valeur | Unité | Détail |")
        lignes.append("|---|---|---|---:|---|---|")
        for c in retenus:
            lignes.append("| " + " | ".join(_cellule(c.get(k)) for k in ("libelle", "serie", "periode", "valeur", "unite", "detail")) + " |")
        if len(calculs) > len(retenus):
            lignes.append(f"({len(calculs) - len(retenus)} autres calculs sont affichés à l'utilisateur.)")
    if not bloc["series"]:
        lignes.append(f"\nValeurs observées : {MANQUANT} (aucune série directe ni liée).")
    return "\n".join(lignes)


PROMPT_JUGE = """Tu tries des indicateurs statistiques pour le référentiel du ministère chargé du numérique, des postes et des \
communications électroniques du Burkina Faso (MTDPCE).
On te donne une QUESTION et une liste d'INDICATEURS CANDIDATS (identifiant | libellé) trouvés par une recherche de mots.
La recherche de mots se trompe souvent : un candidat peut partager un mot avec la question sans mesurer la même chose.
Retiens un indicateur seulement s'il mesure précisément l'objet de la question (même grandeur, même secteur).
Exemple : pour « coût du transport conteneurisé », « coût de la minute d'appel » n'est PAS pertinent.
Si la question sort du champ du ministère ou si aucun candidat ne mesure son objet, ne retiens rien.
Réponds uniquement par un objet JSON : {"pertinents": ["identifiant", ...], "motif": "une phrase"}.
N'écris aucun identifiant absent de la liste. N'écris aucun chiffre."""


class ModeleIndisponible(Exception):
    """Le modèle d'analyse n'a pas pu être interrogé."""


def _erreur_ollama(e, modele=None):
    nature = type(e).__name__
    if nature in ("ConnectError", "ConnectionError"):
        return f"Ollama injoignable sur {OLLAMA_HOST}. Lancer : ollama serve"
    if "not found" in str(e).lower():
        return f"Modèle absent d'Ollama. Lancer : ollama pull {modele or MODELE}"
    return f"Erreur de l'agent : {nature} : {e}"


def juger_pertinence(question, candidats, modele=None):
    """Tri de pertinence par le modèle. candidats : [{id_unique, libelle, ...}]. Retourne (identifiants retenus, motif)."""
    if not candidats:
        return [], "Aucun candidat."
    if ollama is None:
        raise ModeleIndisponible("Bibliothèque ollama absente : pip install ollama")
    candidats = candidats[:JUGE_MAX_CANDIDATS]
    liste = "\n".join(f"- {c['id_unique']} | {str(c['libelle'])[:200]}" for c in candidats)
    try:
        r = ollama.Client(host=OLLAMA_HOST).chat(
            model=modele or MODELE, format="json", options=OPTIONS_OLLAMA,
            messages=[{"role": "system", "content": PROMPT_JUGE},
                      {"role": "user", "content": f"QUESTION : {question}\n\nINDICATEURS CANDIDATS :\n{liste}"}])
    except Exception as e:
        raise ModeleIndisponible(_erreur_ollama(e, modele)) from e
    texte = (r["message"].get("content") or "").strip()
    connus = [c["id_unique"] for c in candidats]
    try:
        d = json.loads(texte)
        cites = d.get("pertinents") if isinstance(d, dict) else None
        motif = str(d.get("motif") or "") if isinstance(d, dict) else ""
        if not isinstance(cites, list):
            raise ValueError
        cites = [str(x).split("|")[0].strip() for x in cites]
    except ValueError:                                   # réponse hors format : rien n'est retenu (jamais de série par défaut)
        cites, motif = [], "Réponse du modèle hors format."
    return [i for i in connus if i in cites], motif       # un identifiant inventé est ignoré


def amorcer(question, historique=None, recherches=None, juge=None):
    """Recherches et lectures automatiques. juge(liste de candidats) -> identifiants retenus : tri de pertinence
    par le modèle, appliqué avant toute lecture de série (None : pas de tri, recherches imposées).

    Retourne (mots-clés, texte de contexte, résultats JSON, candidats [(id_unique, libellé)], blocs de données officielles).
    """
    mots = extraire_mots_cles(question)
    if not mots and not recherches:                      # question de suivi (« et en 2022 ? ») : mots de la question précédente
        for m in reversed(historique or []):
            if m.get("role") == "user":
                mots = extraire_mots_cles(m.get("content", ""))
                if mots:
                    break
    if recherches is None:                               # paliers : tous les mots (ET), puis les paires, puis chaque mot
        paliers = [[" ".join(mots)]] if len(mots) > 1 else []
        if len(mots) > 2:
            paliers.append([f"{a} {b}" for i, a in enumerate(mots) for b in mots[i + 1:]])
        paliers.append(list(mots))
    else:
        paliers = [list(recherches)]
    textes, resultats, candidats, blocs, nb_recherches = [], [], {}, {}, 0

    def trace(texte):
        if VERBEUX:
            print(f"  [amorçage] {texte}")

    def memoriser(resultat):
        resultats.append(json.dumps(resultat, ensure_ascii=False, default=str))
        return resultats[-1]

    def lire_donnees(ident, libelle, plan):
        """Série SDMX complète (ou série liée) et, pour un indicateur de plan, cibles de la fiche."""
        fiche = None
        if plan:
            trace(f"obtenir_fiche_indicateur(id_unique={ident!r})")
            fiche = obtenir_fiche_indicateur(ident, _outil="amorçage : obtenir_fiche_indicateur")
            memoriser(fiche)
        sdmx = None
        if not plan or (isinstance(fiche, dict) and (fiche.get("indicateurs_lies") or fiche.get("series_directes"))):
            trace(f"obtenir_donnees_sdmx(id_unique={ident!r})")
            sdmx = obtenir_donnees_sdmx(ident, _outil="amorçage : obtenir_donnees_sdmx", _complet=True)
            memoriser(sdmx)
        execution = taux_execution_referentiel(ident, "amorçage : calculer_performance") if plan and sdmx is not None else None
        bloc = _bloc_donnees(ident, libelle, sdmx, fiche, execution)
        if bloc["calculs"]:
            memoriser({"calculs_du_programme": bloc["calculs"]})
        if bloc["series"] or bloc["cibles"]:
            blocs[ident] = bloc
        return fiche

    cites = list(dict.fromkeys(re.findall(r"BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}", question)))
    for ident in cites:                                  # identifiants cités dans la question : lus d'office
        fiche = lire_donnees(ident, None, True)
        if isinstance(fiche, dict) and "erreur" not in fiche:
            complement = {k: fiche.get(k) for k in ("definition", "formule_math", "unite", "periodicite", "source_officielle",
                                                    "metadonnees_manquantes", "conflits_arbitres", "indicateurs_lies", "alertes")
                          if k in fiche}
            texte = json.dumps(complement, ensure_ascii=False, default=str)
            textes.append(f"Fiche de {ident} (métadonnées) :\n" + texte[:MAX_CARS_AMORCAGE])
        else:
            textes.append(f"Fiche de {ident} : " + json.dumps(fiche, ensure_ascii=False, default=str)[:400])

    if re.search(MOTIF_GOUVERNANCE, _sans_accent(question)):   # question de qualité des données : audit lu d'office
        domaine = next((m for m in re.findall(r"\b[A-Z]{3}\b", question) if m in DOMAINES), None)
        trace(f"auditer_gouvernance(domaine={domaine!r})")
        audit = auditer_gouvernance(domaine, _outil="amorçage : auditer_gouvernance")
        textes.append(f"auditer_gouvernance(domaine={json.dumps(domaine)}) :\n" + memoriser(audit)[:MAX_CARS_AMORCAGE])

    for palier in paliers:                               # on s'arrête au premier palier qui trouve des indicateurs
        quota = max(2, AMORCAGE_MAX_CANDIDATS // max(1, len(palier)))    # chaque recherche du palier a sa part
        for requete in palier:
            if nb_recherches >= AMORCAGE_MAX_REQUETES or len(candidats) >= AMORCAGE_MAX_CANDIDATS:
                break
            nb_recherches += 1
            filtres = dict(requete) if isinstance(requete, dict) else {"mot_cle": requete}
            trace("rechercher_indicateurs(" + ", ".join(f"{k}={v!r}" for k, v in filtres.items()) + ")")
            r = rechercher_indicateurs(_outil="amorçage : rechercher_indicateurs", **filtres)
            memoriser(r)
            nouveaux = [i for i in r.get("indicateurs", []) if i["id_unique"] not in candidats]
            for ind in nouveaux[:quota]:
                if len(candidats) < AMORCAGE_MAX_CANDIDATS:
                    candidats[ind["id_unique"]] = dict(ind, _mots=extraire_mots_cles(filtres.get("mot_cle") or ""))
        if candidats:
            break

    # Classement : mots-clés présents dans le libellé, libellés anormalement longs en dernier, séries les plus fournies d'abord
    for c in candidats.values():
        libelle = _sans_accent(c["libelle"])
        c["_pertinence"] = sum(1 for m in (c["_mots"] if recherches else mots) if m in libelle)
    if recherches:                                       # recherches imposées : ordre de l'API, une recherche après l'autre
        groupes = {}
        for c in candidats.values():
            groupes.setdefault(tuple(c["_mots"]), []).append(c)
        rang = max(len(g) for g in groupes.values()) if groupes else 0
        liste = [g[n] for n in range(rang) for g in groupes.values() if n < len(g)]
        mots = [m for g in groupes for m in g]
    else:
        liste = sorted(candidats.values(), key=lambda c: (-c["_pertinence"], len(c["libelle"]) > 200, -c["nb_observations"]))
    if juge is not None:                                 # tri de pertinence par le modèle : seuls les retenus sont lus et affichés
        retenus = set(juge([c for c in liste if c["id_unique"] not in cites])) if liste else set()
        liste = [c for c in liste if c["id_unique"] in retenus]
    if liste:
        textes.append("Indicateurs réels trouvés par rechercher_indicateurs (classés par pertinence du libellé) :\n" + "\n".join(
            f"- {c['id_unique']} | {c['libelle'][:160]} | unité {c['unite']} | niveau {c['niveau_planification']} | "
            f"{c['nb_observations']} observation(s)" for c in liste))
    meilleur = liste[0]["_pertinence"] if liste else 0
    for c in [c for c in liste if juge is not None or c["_pertinence"] > 0 or meilleur == 0 or recherches][:AMORCAGE_DONNEES]:
        if c["id_unique"] not in blocs:
            lire_donnees(c["id_unique"], c["libelle"], c["nb_observations"] == 0)

    if blocs:
        textes.append("DONNÉES OFFICIELLES (déjà affichées à l'utilisateur par le programme) :\n\n"
                      + "\n\n".join(tableaux_markdown(b, MAX_SERIES_CONTEXTE) for b in blocs.values()))
    if not textes:
        contexte = ("[CONTEXTE OFFICIEL] Recherche automatique dans le référentiel : aucun indicateur trouvé pour les mots-clés "
                    f"{mots or recherches or []}. Sans résultat d'outil, la seule réponse autorisée est [MANQUANT]. [FIN DU CONTEXTE]")
    else:
        contexte = ("[CONTEXTE OFFICIEL] Résultats réels de l'API du référentiel, obtenus automatiquement "
                    f"(mots-clés : {', '.join(mots) or 'aucun'}).\n\n"
                    + "\n\n".join(textes) + "\n[FIN DU CONTEXTE]")
    return mots, contexte, resultats, [(c["id_unique"], c["libelle"][:160]) for c in liste], list(blocs.values())


# ----------------------------------------------------------------------------------------
# BOUCLE AUTONOME + VERROU 2 : COUPE-CIRCUIT
# ----------------------------------------------------------------------------------------
TITRE_DONNEES = "DONNÉES OFFICIELLES DU RÉFÉRENTIEL (extraites de l'API par le programme, sans intervention du modèle)"
TITRE_COMMENTAIRE = "COMMENTAIRE DU MODÈLE"


def _resultat(commentaire, controle, bloque=False, motif=None, mots=(), blocs=(), note=None, retire=False, jugement=None):
    """Assemble la réponse : tableaux des données officielles, puis commentaire du modèle ou note de blocage."""
    parties = []
    if blocs and not bloque:
        parties.append(TITRE_DONNEES + "\n\n" + "\n\n".join(tableaux_markdown(b) for b in blocs))
        if commentaire:
            parties.append(TITRE_COMMENTAIRE + "\n\n" + commentaire)
    elif commentaire:
        parties.append(commentaire)
    if note:
        parties.append(note)
    return {"reponse": "\n\n".join(parties), "commentaire": commentaire if not bloque else None, "note": note,
            "donnees_officielles": [] if bloque else list(blocs), "appels": list(JOURNAL), "controle": controle,
            "bloque": bloque, "motif": motif, "commentaire_retire": retire, "mots_cles": list(mots),
            "jugement": jugement or _JUGEMENT.get("dernier")}


def _sources_controle(resultats, blocs):
    """Résultats d'outils et calculs du programme : tout ce que le commentaire a le droit de citer."""
    return list(resultats) + [json.dumps(b.get("calculs") or [], ensure_ascii=False, default=str) for b in blocs]


def _completer_blocs(blocs, candidats):
    """Ajoute aux données officielles la série ou les cibles que le modèle vient de demander par outil."""
    nom, resultat = _DERNIER.get("nom"), _DERNIER.get("resultat")
    ident = str((_DERNIER.get("arguments") or {}).get("id_unique") or "").strip()
    if nom == "calculer_performance" and _DERNIER_BLOC.get("id_unique") == ident:
        nouveau = dict(_DERNIER_BLOC)
        existant = next((b for b in blocs if b["id_unique"] == ident), None)
        if existant is None:
            if nouveau["series"] or nouveau["cibles"]:
                blocs.append(nouveau)
        else:                                                # le bloc complet (série et cibles) remplace le bloc partiel
            existant.update(nouveau)
        return
    if nom not in ("obtenir_donnees_sdmx", "obtenir_fiche_indicateur") or not ident or not isinstance(resultat, dict):
        return
    nouveau = _bloc_donnees(ident, dict(candidats).get(ident) or resultat.get("libelle"),
                            sdmx=resultat if nom == "obtenir_donnees_sdmx" else None,
                            fiche=resultat if nom == "obtenir_fiche_indicateur" else None)
    existant = next((b for b in blocs if b["id_unique"] == ident), None)
    if existant is None:
        if nouveau["series"] or nouveau["cibles"]:
            blocs.append(nouveau)
        return
    if existant["libelle"] == MANQUANT:
        existant["libelle"] = nouveau["libelle"]
    for cle in ("series", "cibles"):
        if not existant[cle]:
            existant[cle] = nouveau[cle]
    for cle in ("sens_evolution", "type_agregation"):
        existant[cle] = existant.get(cle) or nouveau.get(cle)
    existant["calculs"] = calculs_performance(existant)


def repondre(question, historique=None, modele=None, recherches=None, commentaire=True):
    """Répond à une question : amorçage déterministe, boucle d'outils, contrôle, coupe-circuit.

    Les séries et les cibles sont restituées par le programme ("donnees_officielles", tableaux de "reponse") ;
    le modèle ne fournit que le commentaire. Clés retournées : voir l'en-tête du fichier.
    commentaire=False : le modèle n'est pas appelé ; seules les données officielles lues par le programme sont rendues.
    """
    del JOURNAL[:]
    _DERNIER.clear()
    _DERNIER_BLOC.clear()
    _JUGEMENT.clear()

    def juge(liste):
        """Toute question libre passe par le modèle : il désigne, parmi les candidats, ceux qui répondent à la question."""
        precedente = next((m.get("content", "") for m in reversed(historique or []) if m.get("role") == "user"), "")
        texte = question if extraire_mots_cles(question) or not precedente else f"{precedente} — puis : {question}"
        retenus, motif = juger_pertinence(texte, liste, modele)
        _JUGEMENT["dernier"] = {"candidats": [c["id_unique"] for c in liste[:JUGE_MAX_CANDIDATS]], "retenus": retenus, "motif": motif}
        return retenus

    libre = recherches is None                           # recherches imposées (audit prédéfini) : pas de tri
    gouvernance = bool(re.search(MOTIF_GOUVERNANCE, _sans_accent(question)))
    try:
        mots, contexte, resultats, candidats, blocs = amorcer(question, historique, recherches, juge if libre else None)
    except ModeleIndisponible as e:
        return _resultat(MESSAGE_MODELE_INDISPONIBLE, {"conforme": False, "nb_requetes_api": len(JOURNAL), "detail": str(e)},
                         True, "MODELE_INDISPONIBLE", extraire_mots_cles(question), note=str(e))
    if not commentaire:                                  # mode « données seules » : le modèle trie, il ne commente pas
        controle = {"conforme": True, "nb_requetes_api": len(JOURNAL), "nombres_non_sources": [], "identifiants_non_sources": []}
        if not blocs or not any(a.get("donnees") for a in JOURNAL):
            return _resultat(MESSAGE_AUCUNE_DONNEE, controle, True, "AUCUNE_DONNEE", mots)
        return _resultat(None, controle, False, None, mots, blocs)
    if ollama is None:
        return _resultat("Bibliothèque ollama absente : pip install ollama", {"conforme": False}, True, "ERREUR")
    if libre and not blocs and not gouvernance:          # rien de pertinent : message informatif, pas de commentaire inventé
        return _resultat(MESSAGE_AUCUNE_DONNEE, {"conforme": True, "nb_requetes_api": len(JOURNAL), "nombres_non_sources": [],
                                                 "identifiants_non_sources": []}, True, "AUCUNE_DONNEE", mots)

    client = ollama.Client(host=OLLAMA_HOST)
    messages = [{"role": "system", "content": PROMPT_SYSTEME}]
    messages += [{"role": m["role"], "content": m["content"]} for m in (historique or [])[-6:]
                 if m.get("role") in ("user", "assistant")]
    messages.append({"role": "user", "content": (
        f"{contexte}\n\nQUESTION : {question}\n\n"
        "Rédige le commentaire qui répond à la question, en 3 à 8 phrases ou puces. Cite l'identifiant, la première et la "
        "dernière valeur de la série avec leur année, l'unité et la source ; compare à la cible si elle figure dans le "
        "contexte ; pour un taux d'exécution, un écart ou une variation, reprends la valeur des « Calculs du programme » ; "
        "signale les [MANQUANT]. Ne recopie pas les tableaux. Utilise uniquement les identifiants et les valeurs "
        "du contexte officiel ou de tes outils. S'il manque une donnée, appelle obtenir_fiche_indicateur ou "
        "obtenir_donnees_sdmx ; sinon écris [MANQUANT].")})
    commentaire, controle, corrections = None, {}, 0
    try:
        for _ in range(MAX_TOURS):
            r = client.chat(model=modele or MODELE, messages=messages, tools=OUTILS, options=OPTIONS_OLLAMA)
            message = r["message"]
            appels = message.get("tool_calls") or []
            if appels:
                messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": [
                    {"function": {"name": a["function"]["name"], "arguments": dict(a["function"]["arguments"] or {})}}
                    for a in appels]})
                for a in appels:
                    nom = a["function"]["name"]
                    texte = _executer(nom, a["function"]["arguments"])
                    resultats.append(texte)
                    _completer_blocs(blocs, candidats)
                    messages.append({"role": "tool", "tool_name": nom, "content": texte})
                continue
            commentaire = (message.get("content") or "").strip()
            controle = controler(commentaire, _sources_controle(resultats, blocs), question)
            non_sources = controle["nombres_non_sources"] + controle["identifiants_non_sources"]
            if not non_sources or corrections >= 1:
                break
            corrections += 1                             # une relance corrective, puis le coupe-circuit tranche
            if VERBEUX:
                print(f"  [contrôle] éléments non sourcés : {non_sources} -> relance corrective")
            messages.append({"role": "assistant", "content": commentaire})
            messages.append({"role": "user", "content": (
                "CONTRÔLE AUTOMATIQUE : ta réponse contient des éléments absents des résultats de l'API : "
                + ", ".join(map(str, non_sources)) + ". Réécris ta réponse en utilisant uniquement les valeurs et identifiants "
                "du contexte officiel et des résultats d'outils. Appelle un outil si nécessaire. "
                "Ce qui n'y figure pas s'écrit [MANQUANT].")})
            commentaire = None
        if commentaire is None:
            commentaire = f"{MANQUANT} : pas de conclusion en {MAX_TOURS} tours d'outils. Reformuler ou préciser la question."
            controle = controler(commentaire, _sources_controle(resultats, blocs), question)
    except Exception as e:
        erreur = _erreur_ollama(e, modele)
        controle = {"conforme": False, "nb_requetes_api": len(JOURNAL)}
        if blocs:                                        # le modèle est en panne, les données officielles restent valables
            return _resultat(None, controle, False, "ERREUR", mots, blocs, f"Commentaire du modèle indisponible. {erreur}", True)
        return _resultat(erreur, controle, True, "ERREUR", mots)

    # Verrou 2 : coupe-circuit
    if not any(a.get("donnees") for a in JOURNAL):       # a. aucun HTTP 200 porteur de données
        return _resultat(MESSAGE_AUCUNE_DONNEE, controle, True, "AUCUNE_DONNEE", mots)
    non_sources = controle["nombres_non_sources"] + controle["identifiants_non_sources"]
    if non_sources:                                      # b. chiffres ou identifiants absents des résultats de l'API
        detail = ", ".join(map(str, non_sources[:12]))
        if not BLOCAGE_STRICT:
            return _resultat(commentaire, controle, False, None, mots, blocs,
                             "Contrôle : éléments du commentaire introuvables dans les résultats de l'API, à vérifier : " + detail)
        if blocs:                                        # le commentaire est retiré, les données officielles restent
            return _resultat(None, controle, False, "NON_SOURCE", mots, blocs,
                             "Commentaire du modèle retiré : il citait des chiffres ou des identifiants absents des "
                             f"résultats de l'API ({detail}). Les données officielles ci-dessus ne sont pas concernées.", True)
        texte = ("Réponse du modèle bloquée : elle citait des chiffres ou des identifiants absents des résultats de l'API ("
                 + detail + ").")
        if candidats:
            texte += ("\n\nIndicateurs réels trouvés dans le référentiel pour cette requête :\n"
                      + "\n".join(f"- {i} — {l}" for i, l in candidats[:6])
                      + "\n\nReformuler la question avec l'un de ces identifiants.")
        return _resultat(texte, controle, True, "NON_SOURCE", mots)
    return _resultat(commentaire, controle, False, None, mots, blocs)


def audit_autonome(modele=None, commentaire=True):
    """Mode [1] : audit décisionnel de la connectivité et des infrastructures numériques."""
    perimetre = {"domaine": "INF", "niveau_planification": "OPERATIONNEL", "agence": "MTDPCE"}
    return repondre(MISSION_AUDIT, modele=modele, recherches=[dict(perimetre, mot_cle="fibre optique"),
                                                              dict(perimetre, mot_cle="RESINA")], commentaire=commentaire)


# ----------------------------------------------------------------------------------------
# TERMINAL
# ----------------------------------------------------------------------------------------
def _afficher(resultat):
    if resultat.get("bloque"):
        print("\n" + "!" * 78 + "\nRÉPONSE BLOQUÉE (" + str(resultat.get("motif")) + ")")
    elif resultat.get("commentaire_retire"):
        print("\n" + "!" * 78 + "\nCOMMENTAIRE DU MODÈLE RETIRÉ (" + str(resultat.get("motif")) + ") — données officielles conservées")
    print("\n" + "=" * 78 + "\n" + resultat["reponse"] + "\n" + "=" * 78)
    print(f"Traçabilité : {len(resultat['appels'])} requête(s) API")
    for n, a in enumerate(resultat["appels"], 1):
        print(f"  {n:>2}. [{a['outil']}] {a['methode']} {a['url']} -> HTTP {a['statut']}")
    c = resultat.get("controle", {})
    print("Contrôle zéro hallucination : " + ("conforme" if c.get("conforme") else "BLOQUÉ" if resultat.get("bloque") else "À VÉRIFIER") + "\n")


def main():
    global VERBEUX
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.reconfigure(encoding="utf-8")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="Agent décisionnel local du Référentiel national d'indicateurs.")
    p.add_argument("--modele", default=MODELE, help="modèle Ollama (défaut : qwen2.5:7b)")
    p.add_argument("--question", help="pose une seule question puis quitte")
    a = p.parse_args()
    VERBEUX = True

    try:
        requests.get(API_URL + "/openapi.json", timeout=5).raise_for_status()
    except requests.RequestException:
        sys.exit(f"ERREUR : API injoignable sur {API_URL}. Lancer d'abord : python 02_api_referentiel.py")
    if ollama is None:
        sys.exit("ERREUR : bibliothèque ollama absente. Installer : pip install ollama")

    print(f"Agent du Référentiel national — modèle {a.modele} — API {API_URL} — hors ligne")
    if a.question:
        _afficher(repondre(a.question, modele=a.modele))
        return
    print("  [1] Audit décisionnel autonome : connectivité et infrastructures numériques du MTDPCE\n"
          "      (cibles PTA 2026 croisées avec les séries historiques)\n"
          "  [2] Poser mes propres questions")
    choix = input("Choix [1/2] : ").strip()
    if choix == "1":
        print("\nAudit en cours…")
        _afficher(audit_autonome(a.modele))
        return
    historique = []
    print("\nQuestions en langage naturel (ligne vide ou « quitter » pour sortir).")
    while True:
        try:
            question = input("\nQuestion : ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question or question.lower() in ("quitter", "exit", "q"):
            break
        resultat = repondre(question, historique, a.modele)
        _afficher(resultat)
        if not resultat.get("bloque") and resultat.get("commentaire"):   # seul le commentaire validé retourne au modèle
            historique += [{"role": "user", "content": question}, {"role": "assistant", "content": resultat["commentaire"]}]


if __name__ == "__main__":
    main()
