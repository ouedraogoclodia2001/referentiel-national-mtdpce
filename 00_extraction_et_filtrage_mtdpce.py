#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
00_extraction_et_filtrage_mtdpce.py — Extraction initiale des indicateurs, consolidation, puis filtrage du périmètre MTDPCE.

Exécution (VS Code : bouton « Exécuter le fichier Python », ou terminal) :
    python 00_extraction_et_filtrage_mtdpce.py
    python 00_extraction_et_filtrage_mtdpce.py --sources "C:\\chemin\\vers\\les\\sources"

Bibliothèques : pip install pdfplumber openpyxl python-docx pandas jsonschema

Les 10 fichiers sources sont cherchés dans : le dossier indiqué par --sources, le dossier du script, son sous-dossier
« sources », son dossier parent, le dossier courant. La Loi n°034-2018/AN n'est pas lue : elle sert seulement de règle
de classification du niveau de planification (table NIVEAUX_LOI).

ÉTAPE 1 — Extraction exhaustive par fichier source (section 1 du code)
    Matrice du plan d'action ministériel, PTA 2025, PTA 2026, PND 2026-2030 (Annexe 1, Tableau 6 des ODD et valeurs de
    référence du corps du texte), PS-ITCH, PS-CSM, Annuaires et Tableaux de bord statistiques 2022 et 2023.
    Chaque indicateur reçoit son niveau_planification selon la Loi n°034-2018/AN.
ÉTAPE 2 — Consolidation globale (section 2)
    Tous les indicateurs extraits, tous ministères confondus :
    01_tous_indicateurs_consolides.json et 01_tous_indicateurs_consolides.xlsx
ÉTAPE 3 — Filtrage strict du périmètre MTDPCE (section 3)
    Ne restent que les indicateurs du MTDPCE : programmation du ministère, indicateurs des politiques sectorielles et
    du PND dont il est responsable, séries statistiques des rubriques TIC, postes et économie numérique.
    02_referentiel_mtdpce.json (conforme à 02_modele_referentiel.schema.json) et 02_referentiel_mtdpce.xlsx
    (feuilles « controle_ecartes » et « bilan_filtrage »). Bilan affiché dans le terminal :
    [total extrait] -> [retenu MTDPCE] -> [écarté hors périmètre].
    06_observations_ecartees.csv : valeurs dérivées lues dans les tableaux (variation, pourcentage, TAMA, taux de
    réalisation, écart), non reprises comme observations parce qu'elles ne mesurent pas la grandeur de la série.

Version 3.1.0 (lecture des tableaux des Annuaires et des Tableaux de bord)
  - second en-tête sous les années (H, F, Ens ; Prévision, Exécution) : une colonne par couple année / sous-colonne ;
  - première colonne de valeurs des tableaux d'évolution des Tableaux de bord (auparavant fondue dans le libellé) ;
  - libellés écrits sur plusieurs lignes rattachés à la bonne ligne de valeurs ;
  - colonnes et lignes dérivées écartées des séries et tracées ; tranches d'âge [25-30[ portées par la dimension AGE ;
  - table RAPPROCHEMENTS_DEFINITION : définition d'un concept des sources proposée aux indicateurs de plan (CONCEPT_PROCHE).

Règles
  - Sources : uniquement les fichiers du projet. Une métadonnée absente vaut « [MANQUANT] ».
  - Identifiants BF_<AGENCE>_<DOMAINE>_<NNN> figés dans registre_ids.json (à conserver à côté du script).
  - Valeurs contradictoires : le document le plus récent fait référence, l'ancienne valeur va dans historique_conflits.
  - Les règles de filtrage sont des tables en tête de la section 3 : elles se modifient sans toucher au reste du code.
"""
from __future__ import annotations

import argparse, collections, csv, datetime, json, logging, math, os, re, sys, unicodedata, warnings, outils_csv
from pathlib import Path

# ============================================================================== 0. PARAMÈTRES
DOSSIER = Path(__file__).resolve().parent
VERSION_DONNEES = "3.1.0"                                   # version écrite dans les sorties
DATE_GENERATION = os.environ.get("RNI_DATE_GENERATION") or datetime.date.today().isoformat()   # date figée possible (reproductibilité)
FICHIER_SCHEMA = DOSSIER / "02_modele_referentiel.schema.json"
FICHIER_REGISTRE = DOSSIER / "registre_ids.json"
SORTIE_TOUS = DOSSIER / "01_tous_indicateurs_consolides"   # .json et .xlsx
SORTIE_MTDPCE = DOSSIER / "02_referentiel_mtdpce"          # .json et .xlsx
SORTIE_OBS_ECARTEES = DOSSIER / "06_observations_ecartees.csv"   # valeurs dérivées lues dans les tableaux, non reprises comme observations
M = "[MANQUANT]"
OBS_ECARTEES = []                                           # valeurs dérivées non reprises comme observations (tracées dans 06_observations_ecartees.csv)
log = logging.getLogger("rni")


def dire(*morceaux):
    """Message de suivi dans le terminal."""
    log.info(" ".join(str(m) for m in morceaux))


def trouver_sources(indique=None):
    """Dossier qui contient les fichiers sources : le premier candidat où se trouve la matrice du plan d'action."""
    temoin = "Matrice Plan d'action ministériel MTDPCE.xlsx"
    candidats = ([Path(indique)] if indique else []) + [DOSSIER, DOSSIER / "sources", DOSSIER.parent, Path.cwd(), Path.cwd() / "sources"]
    for d in candidats:
        if (d / temoin).exists():
            return d.resolve()
    sys.exit("ERREUR : fichiers sources introuvables. Cherchés dans : " + " ; ".join(str(c) for c in candidats)
             + "\nIndiquer leur dossier : python 00_extraction_et_filtrage_mtdpce.py --sources \"C:\\chemin\\du\\dossier\"")


# ============================================================================== 1. EXTRACTION EXHAUSTIVE PAR FICHIER SOURCE
# Table des documents sources, liens et libellés validés, règles d'alignement.
# id -> (fichier, titre, type, édition, rôles, rang de récence)
DOCUMENTS = {
    "DOC_PTA_2026": ("PTA 2026 MTDPCE.docx", "Plan de travail annuel 2026 du MTDPCE", "PLAN_TRAVAIL_ANNUEL", "2026", ["CIBLES_PROGRAMMATION"], 100),
    "DOC_PAM_2026_2028": ("Matrice Plan d'action ministériel MTDPCE.xlsx", "Matrice du plan d'action ministériel 2026-2028 du MTDPCE", "PLAN_ACTION_MINISTERIEL", "2026-2028", ["CADRE_STRATEGIQUE", "CIBLES_PROGRAMMATION"], 90),
    "DOC_PND_2026_2030": ("PND-2026-2030__RELANCE.pdf", "Plan national de développement 2026-2030", "REFERENTIEL_NATIONAL", "2026-2030", ["CADRE_STRATEGIQUE", "CIBLES_PROGRAMMATION"], 80),
    "DOC_PTA_2025": ("PTA 2025 MTDPCE.xlsx", "Plan de travail annuel 2025 du MTDPCE", "PLAN_TRAVAIL_ANNUEL", "2025", ["CIBLES_PROGRAMMATION"], 70),
    "DOC_ANNUAIRE_2023": ("Annuaire statistique 2023 du MTDPCE.pdf", "Annuaire statistique 2023 du MTDPCE", "ANNUAIRE_STATISTIQUE", "2023", ["SERIES_CHIFFREES", "DEFINITIONS_METHODOLOGIQUES"], 60),
    "DOC_TDB_2023": ("Tableau de bord statistique 2023 du MTDPCE.pdf", "Tableau de bord statistique 2023 du MTDPCE", "TABLEAU_DE_BORD", "2023", ["DEFINITIONS_METHODOLOGIQUES", "SERIES_CHIFFREES"], 59),
    "DOC_ANNUAIRE_2022": ("Annuaire statistique 2022 du MTDPCE.pdf", "Annuaire statistique 2022 du MTDPCE", "ANNUAIRE_STATISTIQUE", "2022", ["SERIES_CHIFFREES", "DEFINITIONS_METHODOLOGIQUES"], 50),
    "DOC_TDB_2022": ("Tableau de bord statistique 2022 du MTDPCE.pdf", "Tableau de bord statistique 2022 du MTDPCE", "TABLEAU_DE_BORD", "2022", ["DEFINITIONS_METHODOLOGIQUES", "SERIES_CHIFFREES"], 49),
    "DOC_PS_ITCH": ("PS-ITCH.pdf", "Politique sectorielle Infrastructures de transport, de communication et d'habitat 2018-2027", "POLITIQUE_SECTORIELLE", "2018-2027", ["CADRE_STRATEGIQUE", "CIBLES_PROGRAMMATION"], 20),
    "DOC_PS_CSM": ("PS-CSM.pdf", "Politique sectorielle Commerce et services marchands 2018-2027", "POLITIQUE_SECTORIELLE", "2018-2027", ["CADRE_STRATEGIQUE", "CIBLES_PROGRAMMATION"], 19),
}
RANG = {k: v[5] for k, v in DOCUMENTS.items()}
FEUILLE_PTA_2025 = "PTA 2025 REVU VF"          # version retenue du PTA 2025
FAMILLE_PROGRAMMATION = {"PAM_2026_2028", "PTA_2025", "PTA_2026"}   # cadres comparés entre eux pour les conflits de cibles

# Identifiants déjà validés (pilote) : ligne Excel de la matrice -> ID_Unique
IDS_FIGES_PAM = {50: "BF_MTDPCE_INF_001", 54: "BF_MTDPCE_INF_001", 71: "BF_MTDPCE_INF_002", 72: "BF_MTDPCE_INF_003",
                 94: "BF_MTDPCE_NUM_001", 138: "BF_MTDPCE_SEC_001", 140: "BF_MTDPCE_SEC_002", 141: "BF_MTDPCE_SEC_003",
                 142: "BF_MTDPCE_SEC_004", 146: "BF_MTDPCE_SEC_005", 166: "BF_MTDPCE_POS_001"}
LIBELLES_VALIDES = {
    "BF_MTDPCE_INF_001": "Linéaire de fibre optique posée",
    "BF_MTDPCE_INF_002": "Nombre de bâtiments administratifs interconnectés au RESINA",
    "BF_MTDPCE_INF_003": "Nombre de communes interconnectées au RESINA",
    "BF_MTDPCE_NUM_001": "Nombre de procédures administratives dématérialisées",
    "BF_MTDPCE_SEC_001": "Nombre de personnes sensibilisées sur la cybersécurité",
    "BF_MTDPCE_SEC_002": "Nombre d'OIC supervisés conformément au plan annuel de supervision",
    "BF_MTDPCE_SEC_003": "Proportion des incidents de sécurité de l'information déclarés à l'ANSSI pris en charge",
    "BF_MTDPCE_SEC_004": "Nombre de bulletins de sécurité élaborés",
    "BF_MTDPCE_SEC_005": "Nombre d'audits de sécurité des systèmes d'information réalisés",
    "BF_MTDPCE_POS_001": "Nombre de nouvelles agences de LA POSTE BF construites",
}
# Libellés différents désignant le même indicateur (validés lors du pilote) : variante -> libellé de référence
EQUIVALENCES = {
    "Linéaire de fibre optique déployée": "Linéaire de fibre optique posée en km",
    "Nombre de bâtiments administratifs interconnectés au RESINA": "Nombre de bâtiments interconnectés",
}
# Liens validés entre un indicateur de la matrice et une série statistique : ID -> [(début du libellé de la série, relation, commentaire)]
LIENS_VALIDES = {
    "BF_MTDPCE_INF_001": [("Evolution de la longueur du réseau fibre optique", "PROCHE", "Stock cumulé tous acteurs ; la matrice mesure un flux par activité.")],
    "BF_MTDPCE_INF_002": [("Nombre de nouveaux bâtiments administratifs connectés au RESINA", "IDENTIQUE", "Flux annuel de bâtiments connectés."),
                          ("Evolution du nombre de bâtiments administratifs connectés au RESINA", "PROCHE", "Stock cumulé par type de connexion.")],
    "BF_MTDPCE_INF_003": [("Nombre de localités (provinces) couvertes par le RESINA", "PROCHE", "Maille province et non commune.")],
    "BF_MTDPCE_SEC_001": [("Nombre de personnes sensibilisées au bon usage des TIC", "PROCHE", "Série de la CIL ; la matrice vise la cybersécurité (ANSSI).")],
    "BF_MTDPCE_SEC_002": [("Nombre d'organismes bénéficiant de protection spéciale", "PROCHE", "Organismes à infrastructures critiques protégés par l'ANSSI."),
                          ("Pourcentage d'organismes particuliers supervisés", "PROCHE", "Taux et non nombre.")],
    "BF_MTDPCE_SEC_003": [("Pourcentage des incidents de sécurité de l'information résolus", "PROCHE", "« Résolus » et non « pris en charge »."),
                          ("Nombre d'incidents rapportés", "PROCHE", "Dénominateur du taux.")],
    "BF_MTDPCE_SEC_004": [("Nombre d'alertes diffusées", "PROCHE", "Alertes et non bulletins.")],
    "BF_MTDPCE_SEC_005": [("Nombre d'organismes audités", "PROCHE", "Organismes audités et non audits.")],
    "BF_MTDPCE_POS_001": [("Evolution de la couverture géographique des agences postales par région", "PROCHE", "Stock d'agences postales ; la matrice compte les agences construites.")],
}
# Règles de déduction action (PAM, PTA) -> effet attendu du PND : (motif sur le libellé de l'action, effet, base)
REGLES_ALIGNEMENT_PND = [
    (r"connectivit[ée] large bande", "PND.EA4.6.1", "PND § II.5.4.6 : « (i) le développement de la connectivité large bande au grand public »"),
    (r"intranet|resina|h[ée]bergement", "PND.EA4.6.1", "PND § II.5.4.6 : « (ii) le renforcement du RESINA ; (iii) le renforcement des capacités d'hébergement et de stockage de données »"),
    (r"administration [ée]lectronique", "PND.EA4.6.2", "PND § II.5.4.6 : « (i) le développement de l'administration électronique »"),
    (r"s[ée]curisation|cyber", "PND.EA4.6.2", "PND § II.5.4.6 : « (ii) le renforcement de la sécurisation du cyberespace national »"),
    (r"donn[ée]es [àa] caract[èe]re", "PND.EA4.6.2", "PND § II.5.4.6 : « (iii) le renforcement de la protection des données à caractère sensible et/ou personnel »"),
    (r"[ée]mergente", "PND.EA4.6.2", "PND § II.5.4.6 : « (iv) la promotion de l'usage des technologies numériques émergentes »"),
    (r"expertise nationale|entrepreneuriat", "PND.EA4.6.2", "PND § II.5.4.6 : « (v) le développement de l'expertise nationale et de l'entrepreneuriat numérique »"),
    (r"r[ée]seau postal", "PND.EA4.6.3", "PND § II.5.4.6 : « (i) l'extension et la modernisation du réseau postal »"),
    (r"inclusion financi[èe]re", "PND.EA4.6.3", "PND § II.5.4.6 : « (ii) la promotion de l'inclusion financière postale »"),
    (r"activit[ée]s postales", "PND.EA4.6.3", "PND § II.5.4.6 : « (iii) le développement d'un environnement favorable à l'exercice des activités postales »"),
]
# À défaut de règle : rattachement par numéro de programme (1, 2, 3). Programme 4 (pilotage) : aucun effet du PND déduit.
ALIGNEMENT_PAR_PROGRAMME = {"1": "PND.EA4.6.1", "2": "PND.EA4.6.2", "3": "PND.EA4.6.3"}
# Liens écrits dans le PND (tableau effets / cibles ODD, p. PDF 92-93)
ALIGNEMENTS_ODD = [("PND.EA4.6.1", "ODD.C17.8", "Cible 17.8"), ("PND.EA4.6.1", "ODD.C9.C", "Cible 9.c"),
                   ("PND.EA4.6.2", "ODD.C9.C", "Cible 9.c"), ("PND.EA4.6.3", "ODD.C9.1", "Cible 9.1")]
# Niveau de planification (Loi n°034-2018/AN, art. 4) : terme qui désigne chaque type de document dans la loi.
# Le niveau est lu dans la loi : c'est celui de l'article (5, 17 ou 61) qui cite ce terme.
# Niveau de planification par type de document : règle tirée de la Loi n°034-2018/AN (art. 4 : découpage du système national
# de planification ; art. 5 : niveau exploratoire ; art. 17 : niveau stratégique ; art. 61 : niveau opérationnel).
# La loi n'est pas un fichier source : elle ne contient aucun indicateur.
NIVEAUX_LOI = {"REFERENTIEL_NATIONAL": ("STRATEGIQUE", "17"), "POLITIQUE_SECTORIELLE": ("STRATEGIQUE", "17"),
               "PLAN_ACTION_MINISTERIEL": ("OPERATIONNEL", "61"), "PLAN_TRAVAIL_ANNUEL": ("OPERATIONNEL", "61")}
ORDRE_NIVEAUX = ["EXPLORATOIRE", "STRATEGIQUE", "OPERATIONNEL"]      # du plus élevé au plus fin
# Structures qui relèvent du MTDPCE et thème MTDPCE dans un libellé (politiques sectorielles : voir aussi la section 3)
STRUCTURES_MTDPCE = re.compile(r"MTDPCE|MDENP|MENPTD|SONAPOST|LA POSTE|ARCEP|ANPTIC|ANSSI|\bCIL\b", re.I)   # ministère (noms successifs) et structures rattachées
AGENCE_ILLISIBLE = "MANQUANT"
THEME_MTDPCE_PLAN = re.compile(
    r"num[ée]rique|digital|\bTIC\b|t[ée]l[ée]phon|t[ée]l[ée]com|communications? [ée]lectroniques?|internet|haut d[ée]bit|large bande|bande passante"
    r"|fibre optique|RESINA|postal|postaux|\bposte(s)?\b(?! de contr[ôo]le)|cyber|donn[ée]es [àa] caract[èe]re personnel", re.I)
ANCIENS_NOMS_MINISTERE = {"MDENP": "MTDPCE", "MENPTD": "MTDPCE"}   # anciens noms du ministère (sigles de l'Annuaire)


def _lire_table_organisations(fichier="09_organisations.csv"):
    """Remplace les deux tables ci-dessus par celles de 09_organisations.csv s'il est à côté du script : colonne
    filtre_perimetre = OUI pour les sigles qui valent appartenance au MTDPCE, lignes ANCIEN du ministère pour ses anciens
    noms. Sans ce fichier, les tables écrites ci-dessus s'appliquent."""
    global STRUCTURES_MTDPCE, ANCIENS_NOMS_MINISTERE
    chemin = DOSSIER / fichier
    if not chemin.exists():
        return
    formes, anciens = [], {}
    with outils_csv.ouvrir_csv(chemin) as f:
        for l in csv.DictReader(f, delimiter=";"):
            sigle = (l.get("sigle") or "").strip()
            if not sigle:
                continue
            if (l.get("filtre_perimetre") or "").strip().upper() == "OUI":
                formes += [sigle] + [x.strip() for x in (l.get("alias") or "").split("|") if x.strip()]
            if (l.get("type") or "").strip() == "MINISTERE" and (l.get("etat") or "").strip() == "ANCIEN":
                anciens[re.sub(r"[^A-Z0-9]", "", sigle.upper())] = (l.get("code") or "").strip()
    if formes:
        STRUCTURES_MTDPCE = re.compile("|".join(r"(?<![A-Za-z0-9])" + re.escape(x) + r"(?![A-Za-z0-9])"
                                                for x in sorted(set(formes), key=len, reverse=True)), re.I)
    if anciens:
        ANCIENS_NOMS_MINISTERE = anciens


_lire_table_organisations()
REGIONS = {"boucle du mouhoun": "BF-01", "cascades": "BF-02", "cascade": "BF-02", "centre": "BF-03", "centre est": "BF-04",
           "centre nord": "BF-05", "centre ouest": "BF-06", "centre sud": "BF-07", "est": "BF-08", "hauts bassins": "BF-09",
           "haut bassins": "BF-09", "hauts bassin": "BF-09", "haut bassin": "BF-09", "nord": "BF-10", "plateau central": "BF-11",
           "sahel": "BF-12", "sud ouest": "BF-13"}
TOTAUX = {"ensemble", "total", "burkina faso", "total general", "national", "ensemble national"}

# Rapprochements explicites entre un libellé d'indicateur de plan et un concept défini dans les sources (glossaire des
# Annuaires, notes méthodologiques des Tableaux de bord). (motif sur le libellé normalisé, motif sur le concept normalisé,
# True si seule la formule est reprise). Table à compléter ou à corriger sans toucher au reste du code.
RAPPROCHEMENTS_DEFINITION = [
    (r"^taux de couverture .*population.*(reseau|3g|4g|large bande)", r"^taux de couverture de la population en reseau", False),
    (r"^taux de couverture du territoire", r"^taux de couverture du territoire", False),
    (r"^taux de penetration .*internet", r"^taux de penetration a internet", False),
    (r"bande passante international|largeur de bande internet international", r"^bande passante internationale$", False),
    (r"^(longueur|lineaire) de fibre optique", r"^reseau fibre optique$", False),
    (r"^taux de couverture geographique des agences", r"^couverture geographique des agences", False),
    (r"^taux moyen d accroissement", r"^tama$", True),
]


def _lire_config_metier(fichier="config_metier.json"):
    """Remplace les tables métier ci-dessus par celles de config_metier.json s'il est à côté du script. Ce fichier se
    modifie dans un éditeur de texte, sans toucher au code. Sans lui, les tables écrites ci-dessus s'appliquent.
    Une erreur de saisie (identifiant mal formé, motif invalide, effet inconnu) arrête le script avec la ligne en cause."""
    global IDS_FIGES_PAM, LIBELLES_VALIDES, EQUIVALENCES, LIENS_VALIDES, REGLES_ALIGNEMENT_PND, ALIGNEMENT_PAR_PROGRAMME
    global ALIGNEMENTS_ODD, RAPPROCHEMENTS_DEFINITION
    chemin = DOSSIER / fichier
    if not chemin.exists():
        return
    try:
        c = json.loads(chemin.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        sys.exit(f"ERREUR : {fichier} n'est pas un JSON valide ({e}).")
    erreurs = []
    motif_id = re.compile(r"^BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}$")

    def ident(v, ou):
        if not motif_id.match(str(v)):
            erreurs.append(f"{ou} : identifiant mal formé « {v} » (attendu : BF_MTDPCE_INF_001)")
        return str(v)

    def motif(v, ou):
        try:
            re.compile(v)
        except (re.error, TypeError) as e:
            erreurs.append(f"{ou} : motif invalide « {v} » ({e})")
        return v

    def effet(v, ou):
        if not re.match(r"^PND\.EA\d+\.\d+\.\d+$", str(v)):
            erreurs.append(f"{ou} : effet attendu mal formé « {v} » (attendu : PND.EA4.6.1)")
        return str(v)

    try:
        if "ids_figes_pam" in c:
            IDS_FIGES_PAM = {int(l["ligne_matrice"]): ident(l["id_unique"], f"ids_figes_pam, ligne {n + 1}")
                             for n, l in enumerate(c["ids_figes_pam"])}
        if "libelles_valides" in c:
            LIBELLES_VALIDES = {ident(k, "libelles_valides"): str(v) for k, v in c["libelles_valides"].items()}
        if "equivalences" in c:
            EQUIVALENCES = {str(l["variante"]): str(l["libelle_reference"]) for l in c["equivalences"]}
        if "liens_valides" in c:
            liens = {}
            for n, l in enumerate(c["liens_valides"]):
                ou = f"liens_valides, ligne {n + 1}"
                if l.get("relation") not in ("IDENTIQUE", "PROCHE"):
                    erreurs.append(f"{ou} : relation « {l.get('relation')} » (attendu : IDENTIQUE ou PROCHE)")
                liens.setdefault(ident(l["id_unique"], ou), []).append((str(l["debut_libelle_serie"]), l.get("relation"), str(l.get("commentaire") or "")))
            LIENS_VALIDES = liens
        if "regles_alignement_pnd" in c:
            REGLES_ALIGNEMENT_PND = [(motif(l["motif_action"], f"regles_alignement_pnd, ligne {n + 1}"),
                                      effet(l["effet_pnd"], f"regles_alignement_pnd, ligne {n + 1}"), str(l.get("base") or ""))
                                     for n, l in enumerate(c["regles_alignement_pnd"])]
        if "alignement_par_programme" in c:
            ALIGNEMENT_PAR_PROGRAMME = {str(k): effet(v, "alignement_par_programme") for k, v in c["alignement_par_programme"].items()}
        if "alignements_odd" in c:
            ALIGNEMENTS_ODD = [(effet(l["effet_pnd"], f"alignements_odd, ligne {n + 1}"), str(l["cible_odd"]), str(l["libelle"]))
                               for n, l in enumerate(c["alignements_odd"])]
        if "rapprochements_definition" in c:
            RAPPROCHEMENTS_DEFINITION = [(motif(l["motif_libelle"], f"rapprochements_definition, ligne {n + 1}"),
                                          motif(l["motif_concept"], f"rapprochements_definition, ligne {n + 1}"), bool(l.get("formule_seule")))
                                         for n, l in enumerate(c["rapprochements_definition"])]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        sys.exit(f"ERREUR : {fichier} : rubrique incomplète ou mal formée ({type(e).__name__} : {e}).")
    if erreurs:
        sys.exit(f"ERREUR : {fichier} :\n  - " + "\n  - ".join(erreurs))


_lire_config_metier()


def extraire(dossier_sources, registre_ids, date_reference, version):
    """Lit chaque source et renvoie (référentiel de tous les indicateurs, registre des identifiants mis à jour)."""
    import openpyxl, docx, pdfplumber
    warnings.simplefilter("ignore")
    DOSSIER_SOURCES, DATE_REFERENCE, VERSION_MODELE = Path(dossier_sources), date_reference, version
    TABLEAUX, PND_LIGNES = {}, []
    dire("Dossier des sources :", DOSSIER_SOURCES)

    # ## 1. Fonctions communes

    def propre(v):
        return re.sub(r"\s+", " ", str(v).replace("\xa0", " ")).strip() if v is not None else ""

    def norm(s):
        s = unicodedata.normalize("NFKD", propre(s).lower())
        s = "".join(c for c in s if not unicodedata.combining(c))
        s = re.sub(r"[’'`]", " ", s)
        s = re.sub(r"\b(de|entre)\s+(19|20)\d\d\s+(a|et)\s+(19|20)\d\d\b", " ", s)
        s = re.sub(r"\ben (19|20)\d\d\b", " ", s)
        s = re.sub(r"\(suite[^)]*\)|\bsuite et fin\b", " ", s)
        s = re.sub(r"[^a-z0-9%]+", " ", s)
        return s.strip()

    MOTS_VIDES = set("de du des d la le les l un une et en a au aux par pour sur dans est sont ou qui que se ce son sa ses leur leurs".split())
    def mots(s):
        return [m for m in norm(s).split() if m not in MOTS_VIDES]

    EQUIV_N = {norm(a): norm(b) for a, b in EQUIVALENCES.items()}
    GENERIQUES = re.compile(r"^(nombre|nbre|nombres|rapport|disponibilite|taux|niveau|rang|existence|proportion|pv|compte rendu)( de| du| des| d)?( la| l)?( rapports?| sessions?| structures?| edition| projets?| salles?| realisation| couverture| etude| plateforme| referentiel| rencontre| reunion| participation| centres? equipes?| agents? formes?)?( de suivi| de mission| de suivi controle| d etude| d activites?)?( elabores?| produits?| disponibles?| tenues?| realises?)?$")
    def est_generique(lib):
        n = norm(lib)
        return len(mots(lib)) < 4 or bool(GENERIQUES.match(n))

    def ref(doc, loc, extrait=None):
        r = {"document_id": doc, "localisation": loc}
        if extrait:
            r["extrait"] = extrait[:400]
        return r

    NB = re.compile(r"^[-+]?\d{1,3}(?:[ \u202f]\d{3})+(?:[.,]\d+)?$|^[-+]?\d+(?:[.,]\d+)?$")
    def nombre(v):
        """Renvoie (valeur numérique ou None, texte brut ou None)."""
        if v is None:
            return None, None
        if isinstance(v, bool):
            return None, str(v)
        if isinstance(v, (int, float)):
            return (int(v) if float(v).is_integer() else round(float(v), 6)), None
        t = propre(v)
        if not t:
            return None, None
        u = t.rstrip("*").strip()
        u2 = re.sub(r"\s*(%|km|kms)$", "", u, flags=re.I).strip()
        if NB.match(u2):
            x = float(u2.replace(" ", "").replace("\u202f", "").replace(",", "."))
            return (int(x) if x.is_integer() else x), (t if u2 != t else None)
        return None, t

    class Unite(str):
        """Code d'unité accompagné de son multiplicateur (UNIT_MULT, puissance de 10)."""
        mult = 0
    def _u(code, mult=0):
        u = Unite(code); u.mult = mult
        return u

    # Unité écrite dans le libellé ou le titre : (motif, code UNIT_MEASURE). Ordre = priorité.
    UNITES_ECRITES = [
        (r"pour 100 ?000 hab|population de 100 ?000 hab|/ ?100 ?000 hab", "PER_100000_POP"),
        (r"pour 10 ?000 hab|/ ?10 ?000 hab", "PER_10000_POP"),
        (r"pour 100 hab|/ ?100 hab", "PER_100_POP"),
        (r"(pour|au|aux|par) 1 ?000 ?km ?(2|²)", "PER_1000_KM2"),
        (r"(pour|au|aux|par) 100 ?km ?(2|²)", "PER_100_KM2"),
        (r"\((en )?(gigabits?|gbps|gbits?)[^)]*\)|\ben gbps\b", "GBPS"),
        (r"\((en )?(m[ée]gabits?|mbps|mbits?)[^)]*\)|\ben mbps\b", "MBPS"),
        (r"\bbits?/s", "BPS"),
        (r"\(mw\)", "MW"),
        (r"\(gwh\)", "GWH"),
        (r"millions? (de )?m3|\(m3\)", "M3"),
        (r"(milliers?|millions?) de tonnes|^tonnage", "T"),
        (r"\(jours?\)|en jours\b", "DAY"),
        (r"f\s?cfa|fcfa", "XOF"),
    ]
    def _mult(t):
        m = re.search(r"\(?\ben (milliards?|millions?|milliers?)\b", t)
        return {"milliard": 9, "million": 6, "millier": 3}[m.group(1).rstrip("s")] if m else 0

    def unite_ecrite(lib):
        """Unité et multiplicateur lus dans un libellé ; None si rien n'y est écrit."""
        t = propre(lib).lower().replace("’", "'")
        for motif, code in UNITES_ECRITES:
            if re.search(motif, t):
                mult = _mult(t)
                if code in ("M3", "T") and re.search(r"millions? (de )?(m3|tonnes)", t): mult = 6
                if code == "T" and re.search(r"milliers? de tonnes", t): mult = 3
                return _u(code, mult if code in ("XOF", "M3", "T") else 0)
        n = norm(lib)
        if re.match(r"^indice\b", n) or re.search(r"\(/ ?100\)", t): return _u("IX")
        if re.match(r"^ratio\b", n): return _u("RO")
        if _mult(t):
            if re.match(r"^valeur\b", n): return _u("XOF", _mult(t))            # valeur monétaire : monnaie non écrite, déduite
            if re.match(r"^(volume|nombre|evolution de la population|population)\b", n): return _u("NUMBER", _mult(t))
        return None

    def unite_depuis_libelle(lib):
        n = norm(lib)
        u = unite_ecrite(lib)
        if u: return u
        if re.search(r"^(taux|proportion|pourcentage|part )|\(%\)|en %|en pourcentage|\(en %", lib.lower()) or re.match(r"^(taux|proportion|pourcentage|part)\b", n): return "PT"
        if re.search(r"\bkm\b|kilomet|^lineaire|^longueur", n): return "KM"
        if re.search(r"^(taux|proportion|pourcentage|part )|\(%\)|en %|en pourcentage|\(en %", lib.lower()) or re.match(r"^(taux|proportion|pourcentage|part)\b", n): return "PT"
        if re.match(r"^(nombre|nbre|nombres|nonbre|le nombre|effectif)\b", n): return "NUMBER"
        return M

    def unite_depuis_titre(titre):
        t = titre.lower()
        mult = 0
        if re.search(r"milliards?", t): mult = 9
        elif re.search(r"millions?", t): mult = 6
        elif re.search(r"milliers?", t): mult = 3
        u = unite_ecrite(titre)
        if u and u not in ("XOF", "GBPS", "MBPS"): return str(u), u.mult
        if re.search(r"f\s?cfa|fcfa", t): return "XOF", mult
        if re.search(r"minutes?|\bmns?\b", t): return "MIN", mult
        if re.search(r"\bgo\b|giga-?octets?", t): return "GO", mult
        if re.search(r"gigabits?|gbps|gbit", t): return "GBPS", mult
        if re.search(r"mbits?|mbps", t): return "MBPS", mult
        if re.search(r"kilom[èe]tre|\bkm\b", t): return "KM", mult
        if re.search(r"en %|pourcentage|\(%\)|^[ée]volution (du|des) taux|^taux|^proportion", t): return "PT", 0
        if re.search(r"sms", t): return "SMS", mult
        if re.search(r"nombre|effectif|personnel|parc|comptes|agences|volume", t): return "NUMBER", mult
        return M, mult

    PERSONNES = re.compile(r"personne|agent|personnel|population|abonn[ée]s\b|[ée]tudiant|jeune|femme|acteur|cadre|b[ée]n[ée]ficiaire|form[ée]s|sensibilis|recrue|[ée]l[èe]ve|habitant|candidat|expert|utilisateur|promoteur|individu|m[ée]nage", re.I)

    def slug(s, n=40):
        return re.sub(r"[^A-Z0-9]+", "_", norm(s).upper()).strip("_")[:n] or "_T"

    def code_num(txt):
        m = re.search(r"(\d+(?:\.\d+)*)", txt or "")
        return m.group(1).rstrip(".") if m else ""

    def domaine_programme(programme, action):
        p = code_num(programme)[:1]
        if p == "1": return "INF"
        if p == "2": return "SEC" if re.search(r"s[ée]curi|cyber|donn[ée]es [àa] caract", action or "", re.I) else "NUM"
        if p == "3": return "POS"
        return "GOV"

    # ----------------------------------------------------------------------------- MAGASIN
    INDICATEURS = collections.OrderedDict()      # clé -> fiche
    NOEUDS = collections.OrderedDict()           # code -> nœud
    CADRES = collections.OrderedDict()           # id -> (libellé, début, fin, document)
    ALIGNEMENTS = collections.OrderedDict()      # (source, cible) -> alignement
    GLOSSAIRE = []
    RAPPORT = []

    def noeud(cadre, code, niveau, libelle, parent=None, objectif="", resultat="", attributs=None, source=None):
        if code not in NOEUDS:
            NOEUDS[code] = {"_cadre": cadre, "code": code, "niveau": niveau, "libelle": libelle, "parent": parent}
            if objectif: NOEUDS[code]["objectif"] = objectif
            if resultat: NOEUDS[code]["resultat_attendu"] = resultat
            if attributs: NOEUDS[code]["attributs"] = attributs
            if source: NOEUDS[code]["source"] = source
        return code

    def cle_indicateur(libelle, doc, code_local):
        n = norm(libelle)
        n = EQUIV_N.get(n, n)
        if est_generique(libelle):
            return f"{n}|{doc}|{code_local}"
        n = re.sub(r"\bnombres\b", "nombre", n)                 # variantes d'écriture d'une édition à l'autre
        n = re.sub(r"\b(des|du)\b", "de", n)
        n = re.sub(r"\bf cfa\b", "fcfa", n)
        return n

    def indicateur(libelle, doc, code_local, agence, domaine, niveau, src):
        k = cle_indicateur(libelle, doc, code_local)
        if k not in INDICATEURS:
            INDICATEURS[k] = {
                "_cle": k, "_agence": agence, "_docs": set(), "_obs": {}, "_serie": None, "_structures": [], "_sources_off": [],
                "id_unique": None, "libelle": propre(libelle), "libelles_source": [], "domaine": domaine,
                "definition": M, "definition_statut": "MANQUANT", "definition_source": None,
                "formule_math": M, "formule_statut": "MANQUANT", "formule_source": None,
                "unite": M, "unite_statut": "MANQUANT", "unite_source": None, "unit_mult": 0,
                "periodicite": M, "periodicite_statut": "MANQUANT",
                "desagregation": None, "source_officielle": M, "source_officielle_ref": None, "structure_responsable": M,
                "niveau_resultat": niveau, "tracabilite": [], "cibles": [], "series": [], "indicateurs_lies": [],
                "controles_coherence": [], "historique_conflits": [], "metadonnees_manquantes": [],
            }
        f = INDICATEURS[k]
        f["_docs"].add(doc)
        if not any(l["source"] == src for l in f["libelles_source"]):
            f["libelles_source"].append({"libelle": propre(libelle), "source": src})
        return f

    def poser_unite(f, code, statut, src, mult=0):
        ordre = {"MANQUANT": 0, "DEDUIT": 1, "SOURCE_DIRECTE": 2}
        if code != M and ordre[statut] > ordre[f["unite_statut"]]:
            f.update(unite=str(code), unite_statut=statut, unite_source=src, unit_mult=mult or getattr(code, "mult", 0))

    def lier(f, cadre, code, type_lien, deduit=False, commentaire=""):
        if any(t["noeud_code"] == code for t in f["tracabilite"]):
            return
        e = {"cadre_id": cadre, "noeud_code": code, "type_lien": type_lien, "lien_pnd_deduit": bool(deduit)}
        if commentaire: e["commentaire"] = commentaire
        f["tracabilite"].append(e)

    def cible(f, cadre, code, type_valeur, annee, brut, src):
        v, txt = nombre(brut)
        if v is None and txt is None and type_valeur != "REFERENCE":
            return
        c = {"cadre_id": cadre, "noeud_code": code, "type_valeur": type_valeur, "annee": annee,
             "valeur": v if v is not None else M, "unite": f["unite"], "source": src}
        if txt and v is None: c["valeur_texte"] = txt
        if c not in f["cibles"]:
            f["cibles"].append(c)

    def alerte(f, niveau, message):
        if not any(a["message"] == message for a in f["controles_coherence"]):
            f["controles_coherence"].append({"niveau": niveau, "message": message})

    def fichier(doc):
        p = DOSSIER_SOURCES / DOCUMENTS[doc][0]
        if not p.exists():
            RAPPORT.append({"document_id": doc, "fichier": DOCUMENTS[doc][0], "statut": M, "detail": "Fichier absent du dossier des sources."})
            dire("ABSENT :", p.name)
            return None
        return p

    # ## 2. Excel et Word : matrice du plan d'action (PAM) et plans de travail annuels (PTA)

    def aligner_action(cadre, code_action, libelle_action, programme):
        """Déduit l'effet du PND d'une action (règles de libellé, à défaut numéro de programme)."""
        cible_pnd, base, mode = None, None, None
        for motif, effet, b in REGLES_ALIGNEMENT_PND:
            if re.search(motif, libelle_action, re.I):
                cible_pnd, base, mode = effet, "Libellé de l'action rapproché d'une « principale action » de l'effet du PND. " + b, "LIBELLE"
                break
        if not cible_pnd:
            e = ALIGNEMENT_PAR_PROGRAMME.get(code_num(programme)[:1])
            if e:
                cible_pnd, base, mode = e, "Aucune « principale action » du PND ne correspond au libellé ; rattachement par programme ministériel.", "PROGRAMME"
        if cible_pnd:
            ALIGNEMENTS[(code_action, cible_pnd)] = {"noeud_source": code_action, "noeud_cible": cible_pnd, "type_lien": "INFERE_LIBELLE",
                                                     "lien_pnd_deduit": True, "base": base, "source": ref("DOC_PND_2026_2030", "§ II.5.4.6, p. PDF 80-81")}
        return cible_pnd

    def integrer_programmation(doc, cadre, pref, lignes, annee_ref_defaut, annees_cibles):
        """lignes : dictionnaires issus de la matrice ou d'un PTA (une ligne = un indicateur d'activité)."""
        n = 0
        for r in lignes:
            if not r["indicateur"]:
                continue
            n += 1
            cp, ca, ct = code_num(r["programme"]), code_num(r["action"]), code_num(r["code_activite"])
            P = noeud(cadre, f"{pref}.P{cp}", "PROGRAMME", r["programme"], None, r.get("objectif_strategique", ""), r.get("impact", ""), source=ref(doc, r["feuille"]))
            A = noeud(cadre, f"{pref}.AC{ca}", "ACTION", r["action"], P, r.get("objectif_operationnel", ""), r.get("effet", ""), source=ref(doc, r["feuille"]))
            T = noeud(cadre, f"{pref}.A{ct}", "ACTIVITE", r["activite_libelle"], A, resultat=r.get("produit", ""),
                      attributs={"structure_responsable": r["structure"] or M, "cout_milliers_fcfa": r["cout"] if r["cout"] not in (None, "") else M,
                                 "source_financement": r["financement"] or M}, source=ref(doc, r["loc"]))
            effet_pnd = aligner_action(cadre, A, r["action"], r["programme"])
            src = ref(doc, r["loc"])
            f = indicateur(r["indicateur"], doc, ct, "MTDPCE", domaine_programme(r["programme"], r["action"]), "PRODUIT", src)
            if r.get("id_fige"): f["_id_fige"] = r["id_fige"]
            lier(f, cadre, T, "MESURE_DIRECTE")
            if effet_pnd:
                lier(f, "PND_2026_2030", effet_pnd, "VIA_ALIGNEMENT", True, f"Via l'action {A}.")
            if r["structure"] and r["structure"] not in f["_structures"]: f["_structures"].append(r["structure"])
            # unité
            u = propre(r.get("unite"))
            if u:
                code = {"nombre": "NUMBER", "pourcentage": "PT", "%": "PT", "km": "KM", "taux": "PT"}.get(norm(u), M)
                poser_unite(f, code, "SOURCE_DIRECTE", ref(doc, r["loc"] + ", colonne Unité (« " + u + " »)"))
            poser_unite(f, unite_depuis_libelle(r["indicateur"]), "DEDUIT", ref(doc, r["loc"] + ", libellé de l'indicateur"))
            f["periodicite"], f["periodicite_statut"] = "A", "DEDUIT"
            f["periodicite_base"] = "Programmation annuelle (cibles par année) ; périodicité non écrite dans les sources."
            # valeurs
            ar = r["ref_annee"] if isinstance(r["ref_annee"], int) and 1990 < r["ref_annee"] < 2100 else annee_ref_defaut
            cible(f, cadre, T, "REFERENCE", ar, r["ref_val"], src)
            if nombre(r["ref_val"]) == (None, None):
                alerte(f, "ALERTE", f"Valeur de référence vide ({doc}, {r['loc']}).")
            vals = []
            for an, v in zip(annees_cibles, r["cibles"]):
                cible(f, cadre, T, "CIBLE_ANNUELLE", an, v, src)
                if isinstance(nombre(v)[0], (int, float)): vals.append(nombre(v)[0])
            if "cumul" in r:
                cible(f, cadre, T, "CIBLE_CUMULEE", annees_cibles[-1], r["cumul"], src)
                cu = nombre(r["cumul"])[0]
                if cu is not None and vals and f["unite"] != "PT" and abs(sum(vals) - cu) > 1e-9:
                    alerte(f, "INFO", f"{doc}, {r['loc']} : cible cumulée = {cu}, somme des cibles annuelles = {sum(vals)}.")
        return n

    def lire_feuille_hierarchique(ws, col, premiere_ligne, feuille, code_dans_libelle):
        """Lit une feuille où programmes, objectifs, actions et effets sont des lignes de titre."""
        ctx = dict(programme="", objectif_strategique="", impact="", action="", objectif_operationnel="", effet="")
        out, courant, ignorees = [], None, 0
        for i, row in enumerate(ws.iter_rows(values_only=True, max_col=20), start=1):
            if i < premiere_ligne:
                continue
            a, low = propre(row[0]), propre(row[0]).lower()
            ind = propre(row[col["indicateur"]])
            if a and not ind and not low.startswith("activit"):
                if low.startswith("programme"): ctx.update(programme=a, objectif_strategique="", impact="", action="", objectif_operationnel="", effet="")
                elif low.startswith("objectif strat"): ctx["objectif_strategique"] = a
                elif low.startswith("impact"): ctx["impact"] = a
                elif low.startswith("action"): ctx.update(action=a, objectif_operationnel="", effet="")
                elif low.startswith("objectif op"): ctx["objectif_operationnel"] = a
                elif low.startswith("effet"): ctx["effet"] = a
                continue
            if low.startswith("activit"):
                if code_dans_libelle:
                    code, lib = (a.split(":", 1) + [""])[:2] if ":" in a else (a, a)
                    code, lib = propre(code), a
                else:
                    code, lib = a, a + " : " + propre(row[col["activite"]])
                courant = dict(code_activite=code, activite_libelle=lib)
            elif not ind or courant is None:
                continue
            if not ind:
                ignorees += 1
                continue
            g = lambda k: row[col[k]] if k in col and col[k] < len(row) else None
            r = dict(ctx, **courant)
            r.update(indicateur=ind, produit=propre(g("produit")), unite=g("unite"), ref_val=g("ref_val"), ref_annee=g("ref_annee"),
                     cibles=[g(k) for k in col["cibles"]] if isinstance(col["cibles"], list) and isinstance(col["cibles"][0], str) else [row[c] for c in col["cibles"]],
                     structure=propre(g("structure")), cout=g("cout"), financement=propre(g("financement")),
                     feuille=f"feuille « {feuille} »", loc=f"feuille « {feuille} », ligne {i}", ligne=i)
            if "cumul" in col: r["cumul"] = row[col["cumul"]]
            out.append(r)
        return out, ignorees

    # ---- Matrice PAM 2026-2028
    doc = "DOC_PAM_2026_2028"
    p = fichier(doc)
    if p:
        CADRES["PAM_2026_2028"] = ("Plan d'action ministériel 2026-2028 du MTDPCE", 2026, 2028, doc)
        wb = openpyxl.load_workbook(p, data_only=True)
        ws = wb[wb.sheetnames[0]]
        col = dict(activite=1, produit=2, indicateur=3, ref_val=4, ref_annee=5, cumul=6, cibles=[7, 8, 9], structure=10, cout=11, financement=15)
        lignes, ign = lire_feuille_hierarchique(ws, col, 5, ws.title, code_dans_libelle=False)
        for r in lignes:
            r["id_fige"] = IDS_FIGES_PAM.get(r["ligne"])
        n = integrer_programmation(doc, "PAM_2026_2028", "PAM", lignes, None, [2026, 2027, 2028])
        autres = [s for s in wb.sheetnames[1:]]
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "openpyxl, lecture structurée",
                        "lignes_indicateurs": n, "detail": f"Feuille « {ws.title} » : {n} lignes d'indicateurs. Activités sans indicateur : {ign}. Feuilles sans indicateur chiffré non reprises : {', '.join(autres)}."})
        dire("PAM :", n, "lignes d'indicateurs")

    # ---- PTA 2025 (Excel)
    doc = "DOC_PTA_2025"
    p = fichier(doc)
    if p:
        CADRES["PTA_2025"] = ("Plan de travail annuel 2025 du MTDPCE", 2025, 2025, doc)
        wb = openpyxl.load_workbook(p, data_only=True)
        ws = wb[FEUILLE_PTA_2025]
        col = dict(produit=1, indicateur=2, unite=3, ref_val=4, cibles=[5], cout=6, financement=7, structure=12)
        lignes, ign = lire_feuille_hierarchique(ws, col, 3, ws.title, code_dans_libelle=True)
        for r in lignes: r["ref_annee"] = 2024
        n = integrer_programmation(doc, "PTA_2025", "PTA2025", lignes, 2024, [2025])
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "openpyxl, lecture structurée", "lignes_indicateurs": n,
                        "detail": f"Feuille « {ws.title} » retenue (les feuilles « Initial » et « REVU VP » sont des versions antérieures) : {n} lignes d'indicateurs."})
        dire("PTA 2025 :", n, "lignes d'indicateurs")

    # ---- PTA 2026 (Word)
    SIGLES = {}
    doc = "DOC_PTA_2026"
    p = fichier(doc)
    if p:
        CADRES["PTA_2026"] = ("Plan de travail annuel 2026 du MTDPCE", 2026, 2026, doc)
        d = docx.Document(p)
        def cellules(row):
            out, prec = [], None
            for c in row.cells:
                if c._tc is not prec:
                    out.append(propre(c.text))
                prec = c._tc
            return out
        tprog = max(d.tables, key=lambda t: len(t.rows))
        for t in d.tables:
            if len(t.columns) == 3 and t is not tprog:
                for r in t.rows:
                    c = cellules(r)
                    if len(c) == 3 and c[1] == ":": SIGLES[c[0]] = c[2]
        ctx = dict(programme="", objectif_strategique="", impact="", action="", objectif_operationnel="", effet="")
        lignes, courant = [], None
        for i, row in enumerate(tprog.rows, start=1):
            c = cellules(row)
            if not c or not c[0] and len(c) < 3:
                continue
            a, low = c[0], c[0].lower()
            if len([x for x in c if x]) == 1 or (len(c) < 6 and not low.startswith("activit")):
                if low.startswith("programme") and "actions" not in low: ctx.update(programme=a, objectif_strategique="", impact="", action="", objectif_operationnel="", effet="")
                elif low.startswith("objectif strat"): ctx["objectif_strategique"] = a
                elif low.startswith("impact"): ctx["impact"] = a
                elif low.startswith("action"): ctx.update(action=a, objectif_operationnel="", effet="")
                elif low.startswith("objectif op"): ctx["objectif_operationnel"] = a
                elif low.startswith("effet"): ctx["effet"] = a
                continue
            if low.startswith("activit"):
                courant = dict(code_activite=propre(a.split(":", 1)[0]), activite_libelle=a)
            if courant is None or len(c) < 6 or not c[2] or c[2].lower() in ("intitulé", "indicateurs de résultats"):
                continue
            c = c + [""] * (13 - len(c))
            r = dict(ctx, **courant)
            r.update(indicateur=c[2], produit=c[1], unite=c[3], ref_val=c[4], ref_annee=2025, cibles=[c[5]], cout=c[6], financement=c[7], structure=c[12],
                     feuille="§ IV, tableau de programmation", loc=f"§ IV, tableau de programmation, ligne {i}", ligne=i)
            lignes.append(r)
        n = integrer_programmation(doc, "PTA_2026", "PTA2026", lignes, 2025, [2026])
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "python-docx, tableau de programmation (cellules fusionnées dédoublonnées)",
                        "lignes_indicateurs": n, "detail": f"Tableau de {len(tprog.rows)} lignes : {n} lignes d'indicateurs."})
        dire("PTA 2026 :", n, "lignes d'indicateurs")

    # ## 3. PDF : PND 2026-2030 (cadre de mesure de la performance) et politiques sectorielles

    def tables_pages(pdf, motif):
        for i, page in enumerate(pdf.pages, start=1):
            txt = page.extract_text() or ""
            if re.search(motif, txt):
                for t in page.extract_tables():
                    if t and len(t) >= 3 and len(t[0]) >= 4:
                        yield i, t

    def lire_tableau_odd(pdf):
        """Tableau 6 du PND : {code effet: {cible ODD: (libellé, page PDF)}}. Une ligne par cible ; l'effet est écrit sur la première ligne de son groupe."""
        effs, cur = collections.OrderedDict(), None
        for i, page in enumerate(pdf.pages, start=1):
            if i < 20 or not re.search(r"Cibles ODD", page.extract_text() or ""):
                continue
            bords = sorted({round(r["top"]) for r in page.rects if r["bottom"] - r["top"] <= 1.5 and r["x0"] < 80 and r["x1"] - r["x0"] > 200})
            ys = [y for k, y in enumerate(bords) if k == 0 or y - bords[k - 1] > 4]
            vs = [round(r["x0"]) for r in page.rects if r["x1"] - r["x0"] <= 1.5 and r["bottom"] - r["top"] > 10 and page.width * 0.3 < r["x0"] < page.width * 0.6]
            if len(ys) < 2 or not vs:
                continue
            xm = min(vs)
            words = page.extract_words(x_tolerance=2, y_tolerance=3)
            tri = lambda L: " ".join(w["text"] for w in sorted(L, key=lambda w: (round(w["top"]), w["x0"])))
            for a, b in zip(ys, ys[1:]):
                ws = [w for w in words if a <= (w["top"] + w["bottom"]) / 2 <= b]
                g, d = tri([w for w in ws if w["x0"] < xm - 2]), tri([w for w in ws if w["x0"] >= xm - 2])
                m = re.match(r"\s*EA\s*(\d+\.\d+\.\d+)", g)
                if m: cur = m.group(1)
                if not cur: continue
                for c in re.finditer(r"Cible\s+(\d+\.[\da-z]+)\s*:\s*(.*?)(?=Cible\s+\d+\.[\da-z]+\s*:|$)", d):
                    effs.setdefault(cur, collections.OrderedDict()).setdefault(c.group(1), (propre(c.group(2)), i))
        return effs

    # ---- PND : Annexe 1
    doc = "DOC_PND_2026_2030"
    p = fichier(doc)
    if p:
        CADRES["PND_2026_2030"] = ("Plan national de développement 2026-2030", 2026, 2030, doc)
        CADRES["ODD"] = ("Objectifs de développement durable (cibles citées par le PND 2026-2030)", None, None, doc)
        etat = dict(pilier=None, prog=None, effet=None, mode="IMPACT", n_imp=0)
        courant, n, sans_libelle = None, 0, 0
        def clore():
            pass
        with pdfplumber.open(p) as pdf:
            for page, t in tables_pages(pdf, r"Intitulé indicateur"):
                ent = None
                for row in t:
                    cells = [(j, propre(c)) for j, c in enumerate(row) if propre(c)]
                    if not cells:
                        continue
                    txts = [c for _, c in cells]
                    if any("Intitulé indicateur" in c for c in txts):
                        pos = {k: next((j for j, c in cells if c.startswith(k)), None) for k in ("Programme", "Impacts", "Intitulé", "Structure", "Ministère")}
                        ent = pos
                        continue
                    if ent is None or txts[0] in ("responsable", "du calcul") or (len(txts) == 1 and txts[0] in ("Cible", "2028", "2030")):
                        continue
                    if len(cells) == 1 and re.match(r"^Pilier\s*\d", txts[0]):
                        k = code_num(txts[0])
                        etat["pilier"] = noeud("PND_2026_2030", f"PND.P{k}", "PILIER", txts[0], None, source=ref(doc, f"Annexe 1, p. PDF {page}"))
                        etat["prog"] = None
                        continue
                    if len(cells) == 1 and txts[0].startswith("Effets du Plan"):
                        etat["mode"] = "EFFET"
                        continue
                    iE, iI, iS, iM = ent["Impacts"], ent["Intitulé"], ent["Structure"], ent["Ministère"]
                    z = dict(prog=[], effet=[], lib=[], struct=[], mini=[], cib=[])
                    for j, c in cells:
                        if j < iE: z["prog"].append(c)
                        elif j < iI: z["effet"].append(c)
                        elif j < iS - 1: z["lib"].append(c)
                        elif j < iM: z["struct"].append(c)
                        elif j == iM: z["mini"].append(c)
                        else: z["cib"].append(c)
                    ancre = bool(z["cib"]) or bool(z["mini"])
                    # programme
                    for c in z["prog"]:
                        if re.match(r"^Programme\s*\d", c):
                            k = code_num(c)
                            etat["prog"] = noeud("PND_2026_2030", f"PND.PR{k}", "PROGRAMME", c, etat["pilier"], source=ref(doc, f"Annexe 1, p. PDF {page}"))
                        elif etat["prog"] and not c.startswith("Impacts"):
                            NOEUDS[etat["prog"]]["libelle"] += " " + c
                    # effet ou impact
                    for c in z["effet"]:
                        m = re.match(r"^EA\s*(\d+(?:\.\d+)+)", c)
                        if m:
                            etat["effet"] = noeud("PND_2026_2030", f"PND.EA{m.group(1)}", "EFFET_ATTENDU", c, etat["prog"], source=ref(doc, f"Annexe 1, p. PDF {page}"))
                        elif etat["mode"] == "IMPACT" and c[:1].isupper() and (etat["effet"] is None or NOEUDS[etat["effet"]]["libelle"].rstrip().endswith(("s", "e", "é")) and ancre):
                            etat["n_imp"] += 1
                            etat["effet"] = noeud("PND_2026_2030", f"PND.IMP{etat['n_imp']}", "IMPACT", c, None, source=ref(doc, f"Annexe 1, p. PDF {page}"))
                        elif etat["effet"]:
                            NOEUDS[etat["effet"]]["libelle"] += " " + c
                    if ancre:
                        lib = " ".join(z["lib"])
                        courant = dict(lib=lib, struct=" ".join(z["struct"]), mini=" ".join(z["mini"]), cib=z["cib"], page=page, effet=etat["effet"])
                        PND_LIGNES.append(courant)
                    elif courant is not None:
                        if z["lib"]: courant["lib"] += " " + " ".join(z["lib"])
                        if z["struct"]: courant["struct"] += " " + " ".join(z["struct"])
                        if z["mini"]: courant["mini"] += " " + " ".join(z["mini"])
        for r in PND_LIGNES:
            if not r["lib"]:
                sans_libelle += 1
                continue
            n += 1
            mini = propre(r["mini"]) or M
            agence = re.sub(r"[^A-Z0-9]", "", norm(mini).upper()) or "ND"
            eff = r["effet"]
            if agence == "MTDPCE":
                dom = "POS" if re.search(r"post", r["lib"], re.I) else ("INF" if eff == "PND.EA4.6.1" else "NUM")
            else:
                dom = "PND"
            src = ref(doc, f"Annexe 1, cadre de mesure de la performance, p. PDF {r['page']}")
            niveau = "IMPACT" if eff and eff.startswith("PND.IMP") else "EFFET"
            existe = cle_indicateur(r["lib"], doc, eff or "") in INDICATEURS
            f = indicateur(r["lib"], doc, eff or "", agence, dom, niveau, src)
            if eff:
                deja = [t for t in f["tracabilite"] if t["noeud_code"] == eff]
                if deja:
                    deja[0].update(type_lien="INDICATEUR_HOMONYME", lien_pnd_deduit=False, commentaire="Indicateur d'effet du PND portant le même libellé.")
                else:
                    lier(f, "PND_2026_2030", eff, "INDICATEUR_HOMONYME" if existe else "MESURE_DIRECTE", False)
            st = propre(r["struct"])
            if st and st not in f["_structures"]: f["_structures"].append(st + (f" ({mini})" if mini != "MTDPCE" and mini != M else ""))
            poser_unite(f, unite_depuis_libelle(r["lib"]), "DEDUIT", ref(doc, src["localisation"] + ", libellé de l'indicateur"))
            cib = r["cib"] + [None, None]
            cible(f, "PND_2026_2030", eff, "CIBLE_ANNUELLE", 2028, cib[0], src)
            cible(f, "PND_2026_2030", eff, "CIBLE_FINALE", 2030, cib[1], src)
        # Tableau 6 du PND : correspondance de chaque effet attendu avec les cibles ODD (tous programmes)
        with pdfplumber.open(p) as pdf:
            TABLEAU_ODD = lire_tableau_odd(pdf)
        liens_odd = [("PND.EA" + e, "ODD.C" + c.upper(), "Cible " + c, txt, pg) for e, cs in TABLEAU_ODD.items() for c, (txt, pg) in cs.items()]
        if not liens_odd:                                   # tableau illisible : liens du programme 4.6 relevés à la main
            liens_odd = [(a, b, lib, "", "92-93") for a, b, lib in ALIGNEMENTS_ODD]
        n_odd = 0
        for a, b, lib, txt, pg in liens_odd:
            if a in NOEUDS:
                if b not in NOEUDS:
                    noeud("ODD", b, "CIBLE_ODD", lib, None, objectif=txt, source=ref(doc, f"Tableau 6 (effets du PND / cibles ODD), p. PDF {pg}"))
                ALIGNEMENTS[(a, b)] = {"noeud_source": a, "noeud_cible": b, "type_lien": "EXPLICITE", "lien_pnd_deduit": False,
                                       "base": "Tableau 6 du PND : correspondance des effets attendus et des cibles ODD.", "source": ref(doc, f"Tableau 6, p. PDF {pg}")}
                n_odd += 1
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "pdfplumber, tableaux de l'Annexe 1", "lignes_indicateurs": n,
                        "detail": f"{n} indicateurs du cadre de mesure de la performance (tous ministères). Lignes sans libellé lisible : {sans_libelle}. Valeurs de référence absentes de l'annexe (elles figurent dans le corps du texte). Correspondance effets / cibles ODD : {n_odd} liens lus au Tableau 6 ({len(TABLEAU_ODD)} effets)."})
        dire("PND :", n, "indicateurs")

    # ---- Politiques sectorielles (cadres logiques)
    def extraire_ps(doc, cadre, pref, dom, avec_code):
        p = fichier(doc)
        if not p:
            return
        CADRES[cadre] = (DOCUMENTS[doc][1], 2018, 2027, doc)
        n, effet, vus = 0, None, set()
        with pdfplumber.open(p) as pdf:
            for page, t in tables_pages(pdf, r"Indicateurs d'effet|Indicateurs d’effet"):
                for row in t:
                    txts = [propre(c) for c in row if propre(c)]
                    if not txts:
                        continue
                    un = " ".join(txts)
                    m = re.match(r"^(?:Effet attendu\s*\()?\s*(E\.?S\.?A)\.?\s*(\d+(?:\.\d+)+)\)?\s*:?\s*(.*)", un)
                    if m and len(txts) <= 2:
                        effet = noeud(cadre, f"{pref}.ESA{m.group(2)}", "EFFET_ATTENDU", un, None, source=ref(doc, f"Cadre logique, p. PDF {page}"))
                        continue
                    if re.search(r"^Code\b|Indicateurs d.effet|^Valeurs de|^référence|^\(20\d\d\)$|^Axe |^O\.?S|^Objectif", un):
                        continue
                    code = ""
                    if avec_code:
                        if not re.match(r"^IE-?\s*[\d.]+", txts[0]):
                            continue
                        code = txts[0].replace(" ", "")
                        txts = txts[1:]
                    if len(txts) < 3 or not re.search(r"\d", " ".join(txts[1:3])):
                        continue
                    lib = txts[0]
                    if (code or norm(lib)) in vus:
                        continue
                    vus.add(code or norm(lib))
                    n += 1
                    resp = txts[3] if avec_code and len(txts) > 3 else (txts[4] if len(txts) > 4 else M)
                    sigle = re.sub(r"[^A-Z0-9]", "", norm(resp.split("/")[0].split(",")[0]).upper()) or "ND"
                    agence = ANCIENS_NOMS_MINISTERE.get(sigle, sigle)
                    if STRUCTURES_MTDPCE.search(resp) or (resp == M and THEME_MTDPCE_PLAN.search(lib)):
                        agence = "MTDPCE"                   # structure rattachée au ministère, ou structure illisible et libellé TIC / postes
                    src = ref(doc, f"Cadre logique{', ' + code if code else ''}, p. PDF {page}")
                    f = indicateur(lib, doc, code or (effet or ""), agence, dom, "EFFET", src)
                    if effet: lier(f, cadre, effet, "MESURE_DIRECTE")
                    if resp != M and resp not in f["_structures"]: f["_structures"].append(resp)
                    if not avec_code and len(txts) > 3:
                        f["_sources_off"].append((txts[3], ref(doc, src["localisation"] + ", colonne Source de vérification")))
                    u = "PT" if "%" in txts[1] + txts[2] else ("KM" if re.search(r"\bkm\b", txts[1] + txts[2], re.I) else unite_depuis_libelle(lib))
                    poser_unite(f, u, "DEDUIT", ref(doc, src["localisation"] + ", valeurs et libellé"))
                    an = re.search(r"\((20\d\d)\)", txts[1])
                    v = re.sub(r"\s*\((20\d\d)\)", "", txts[1])
                    v = re.sub(r"(?<=\d)\s*[A-Za-zéû/]+(\s*/\s*\w+)?$", "", v) if u in ("KM",) else v
                    c2 = re.sub(r"(?<=\d)\s*[A-Za-zéû/]+$", "", txts[2]) if u in ("KM",) else txts[2]
                    cible(f, cadre, effet, "REFERENCE", int(an.group(1)) if an else 2016, v, src)
                    cible(f, cadre, effet, "CIBLE_FINALE", 2027, c2, src)
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "pdfplumber, tableaux du cadre logique", "lignes_indicateurs": n,
                        "detail": f"{n} indicateurs d'effet. Année de référence : 2016 sauf mention contraire dans la cellule ; cible finale : 2027."})
        dire(doc, ":", n, "indicateurs")

    extraire_ps("DOC_PS_ITCH", "PS_ITCH_2018_2027", "PSITCH", "ITC", avec_code=True)
    extraire_ps("DOC_PS_CSM", "PS_CSM_2018_2027", "PSCSM", "CSM", avec_code=False)

    # ## 4. PDF : Annuaires statistiques et Tableaux de bord (tableaux de données, glossaires, notes méthodologiques)

    VAL = re.compile(r"^(?:[-+]?\d{1,3}(?: \d{3})+|[-+]?\d+)(?:[.,]\d+)?\s?%?\*?$")
    VIDE = {"NA", "ND", "-", "–", "nd", "na", "N/A", "NA*", "ND*"}
    ANNEE = re.compile(r"^(?:19|20)\d\d\*?$")
    TITRE = re.compile(r"^Tableau\s+(\d+(?:\s?\.\s?\d+)*)\s*(?:\((?i:suite)[^)]*\)\s*:?|:\s*(?:\((?i:suite)[^)]*\))?|\.(?=\s+[A-ZÉ]))\s*(.+)$")

    def lignes_page(page):
        ws = page.extract_words(x_tolerance=2, y_tolerance=3, keep_blank_chars=False)
        ws.sort(key=lambda w: (round(w["top"]), w["x0"]))
        lignes = []
        for w in ws:
            if lignes and abs(w["top"] - lignes[-1]["top"]) <= 3.2:
                lignes[-1]["mots"].append(w)
            else:
                lignes.append({"top": w["top"], "mots": [w]})
        for l in lignes:
            l["mots"].sort(key=lambda w: w["x0"])
            jetons = []
            for w in l["mots"]:
                if jetons and w["x0"] - jetons[-1]["x1"] < 4.5:
                    jetons[-1]["text"] += " " + w["text"]; jetons[-1]["x1"] = w["x1"]
                else:
                    jetons.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"]})
            # un jeton « 12 584 15 374 » qui n'est pas un nombre valide est redécoupé
            fin = []
            for j in jetons:
                if re.match(r"^[\d ,.%*-]+$", j["text"]) and " " in j["text"] and not VAL.match(j["text"]):
                    parts = [w for w in l["mots"] if w["x0"] >= j["x0"] - .1 and w["x1"] <= j["x1"] + .1]
                    fin += [{"text": w["text"], "x0": w["x0"], "x1": w["x1"]} for w in parts]
                else:
                    fin.append(j)
            l["jetons"] = fin
            l["texte"] = " ".join(j["text"] for j in fin)
            l["x0"] = fin[0]["x0"]
        return lignes

    def est_val(t):
        return bool(VAL.match(t)) or t in VIDE

    def analyser_bloc(bloc):
        """bloc : lignes entre le titre et la source. Renvoie (colonnes, lignes[{libelle, valeurs}])."""
        if not bloc:
            return [], []
        # 1. ligne d'en-tête à années
        ent = None
        for k, l in enumerate(bloc[:6]):
            an = [j for j in l["jetons"] if ANNEE.match(j["text"])]
            if len(an) >= 3 and len(an) >= 0.6 * (len(l["jetons"]) - 1):
                ent = k
                cols = [((j["x0"] + j["x1"]) / 2, j["text"].rstrip("*")) for j in an]
                break
        corps = bloc[ent + 1:] if ent is not None else bloc
        composite = False
        if ent is not None:
            # 1 bis. second en-tête : sous-colonnes répétées sous chaque année (H, F, Ens ; Prévision, Exécution).
            #        Chaque sous-colonne devient une colonne nommée « année|sous-colonne ».
            for k2 in range(ent + 1, min(ent + 4, len(bloc))):
                js = bloc[k2]["jetons"]
                trouve = None
                for cand in (js, js[1:]):
                    n = len(cols)
                    if len(cand) >= 2 * n and len(cand) % n == 0 and not any(est_val(q["text"]) for q in cand):
                        m_ = len(cand) // n
                        if m_ <= 4 and len({q["text"] for q in cand[:m_]}) == m_ and all(q["text"] == cand[i % m_]["text"] for i, q in enumerate(cand)):
                            trouve = (cand, m_)
                            break
                if trouve:
                    cand, m_ = trouve
                    cols = [((q["x0"] + q["x1"]) / 2, cols[i // m_][1] + "|" + q["text"]) for i, q in enumerate(cand)]
                    corps, composite = bloc[k2 + 1:], m_
                    break
                if any(est_val(q["text"]) for q in js[1:]):
                    break                                  # première ligne de données atteinte : pas de second en-tête
        if ent is None:
            # 2. colonnes déduites de l'alignement des valeurs. Une ligne faite uniquement de valeurs (libellé écrit
            #    sur la ligne voisine) compte dès son premier jeton : sinon la première colonne serait perdue.
            def jetons_valeurs(l):
                seule = all(est_val(q["text"]) for q in l["jetons"]) and not ANNEE.match(l["jetons"][0]["text"])
                return l["jetons"] if seule else l["jetons"][1:]
            xs = sorted((j["x0"] + j["x1"]) / 2 for l in corps for j in jetons_valeurs(l) if est_val(j["text"])
                        if sum(est_val(q["text"]) for q in l["jetons"]) >= 2)
            if not xs:
                return [], []
            grappes = [[xs[0]]]
            for x in xs[1:]:
                (grappes[-1].append(x) if x - grappes[-1][-1] <= 14 else grappes.append([x]))
            nb_l = max(1, sum(1 for l in corps if sum(est_val(q["text"]) for q in l["jetons"]) >= 2))
            centres = [sum(g) / len(g) for g in grappes if len(g) >= max(2, 0.3 * nb_l)]
            if not centres:
                return [], []
            cols = [(c, "") for c in centres]
        centres = [c for c, _ in cols]
        pas = min([b - a for a, b in zip(centres, centres[1:])] or [60])
        borne = centres[0] - max(18, pas * 0.55)
        def col_de(j):
            x = (j["x0"] + j["x1"]) / 2
            k = min(range(len(centres)), key=lambda i: abs(centres[i] - x))
            return k if abs(centres[k] - x) <= max(12, pas * 0.5) else None
        donnees, textes, entetes = [], [], []
        noms_courants = [n for _, n in cols]
        for l in corps:
            an = [j for j in l["jetons"] if ANNEE.match(j["text"])]
            if ent is not None and len(an) >= 3 and len(an) >= 0.6 * (len(l["jetons"]) - 1) and len({j["text"] for j in an}) == len(an):
                nouveaux = list(noms_courants)             # nouvel en-tête (tableau poursuivi sans titre) : les colonnes changent d'année
                if composite and len(an) * composite == len(nouveaux):
                    nouveaux = [an[i // composite]["text"].rstrip("*") + "|" + n.split("|", 1)[1] for i, n in enumerate(nouveaux)]
                elif not composite:
                    for j in an:
                        k = col_de(j)
                        if k is not None: nouveaux[k] = j["text"].rstrip("*")
                noms_courants = nouveaux
                continue
            droite = [j for j in l["jetons"] if (j["x0"] + j["x1"]) / 2 > borne]
            gauche = [j for j in l["jetons"] if (j["x0"] + j["x1"]) / 2 <= borne]
            vals = {}
            for j in droite:
                if est_val(j["text"]):
                    k = col_de(j)
                    if k is not None and k not in vals:
                        vals[k] = j["text"]
            if vals and (len(vals) >= 2 or len(centres) <= 2 or len(droite) == len(vals)):
                donnees.append({"top": l["top"], "lib": [(l["top"], " ".join(j["text"] for j in gauche))] if gauche else [], "vals": vals, "noms": noms_courants})
            elif droite and not donnees and ent is None:
                entetes.append(droite)
            elif gauche and not droite:
                textes.append((l["top"], " ".join(j["text"] for j in gauche)))
            elif droite and donnees and not vals and not gauche:
                pass
            elif gauche:
                textes.append((l["top"], " ".join(j["text"] for j in gauche)))
        if not donnees:
            return [], []
        if ent is None:
            noms = [[] for _ in centres]
            for dr in entetes:
                for j in dr:
                    k = col_de(j)
                    if k is not None: noms[k].append(j["text"])
            cols, vus = [], collections.Counter()
            for i, (c, nm) in enumerate(zip(centres, noms)):
                nom = " ".join(nm) or f"col{i + 1}"
                vus[nom] += 1                               # deux colonnes de même nom (« Pourcentage ») : la seconde est numérotée
                cols.append((c, nom if vus[nom] == 1 else f"{nom} #{vus[nom]}"))
        premier = donnees[0]["top"]
        # Fragments de libellé écrits sur des lignes sans valeur : rattachés à une ligne de données.
        # Entre deux lignes de données, le partage se fait au plus grand interligne ; entre interlignes voisins, devant la
        # ligne qui commence par une majuscule, puis là où le libellé s'équilibre le mieux autour de sa ligne de valeurs.
        tops = [d["top"] for d in donnees]
        textes = sorted(t for t in textes if not (ent is None and t[0] < premier - 16))
        for top, t in textes:
            if top < tops[0]:
                if tops[0] - top <= 30: donnees[0]["lib"].append((top, t))
            elif top > tops[-1]:
                if top - tops[-1] <= 30: donnees[-1]["lib"].append((top, t))
        for k in range(len(donnees) - 1):
            haut, bas = tops[k], tops[k + 1]
            entre = [(top, t) for top, t in textes if haut < top < bas]
            if not entre:
                continue
            lignes_ = [haut] + [top for top, _ in entre] + [bas]
            ecarts = [b_ - a_ for a_, b_ in zip(lignes_, lignes_[1:])]
            au_dessus = sum(1 for top, _ in donnees[k]["lib"] if top < haut)
            propre_bas = " ".join(t for top, t in donnees[k + 1]["lib"] if top == bas)   # libellé écrit sur la ligne de valeurs suivante
            def debut(c):                                      # la ligne qui suit la coupure commence-t-elle un libellé ?
                suivant = entre[c][1] if c < len(entre) else propre_bas
                return bool(re.match(r"[A-ZÉÈÀÂÎÔ0-9\[]", suivant))
            # coupe = nombre de fragments laissés à la ligne du haut : grand interligne d'abord, puis début de libellé, puis équilibre
            coupe = min(range(len(entre) + 1), key=lambda c: (max(ecarts) - ecarts[c] >= 1.5, not debut(c), abs(c - au_dessus), c))
            for n_, (top, t) in enumerate(entre):
                d = donnees[k] if n_ < coupe else donnees[k + 1]
                if abs(d["top"] - top) <= 45:
                    d["lib"].append((top, t))
        out = []
        for d in donnees:
            lib = propre(" ".join(t for _, t in sorted(d["lib"])))
            if lib:
                out.append({"libelle": lib, "valeurs": {(d["noms"][k] if ent is not None else cols[k][1]): v for k, v in d["vals"].items()}})
        noms = [n for _, n in cols]
        if ent is not None:
            for d in donnees:
                for n in d["noms"]:
                    if n not in noms: noms.append(n)
        return noms, out

    POINTS_CONDUITE = re.compile(r"\.{4,}\s*\d+\s*$")
    def reparer_libelle(t):
        """Répare un libellé abîmé par l'extraction PDF : points de conduite d'une table des matières, mots coupés."""
        t = re.split(r"\s*\.{3,}", t)[0]
        t = re.sub(r"\b([mM]) (illi(?:ers?|ons?|ards?)|TDPCE)\b", r"\1\2", t)
        return propre(t)

    def nettoyer_titre(t):
        """Retire du titre d'un tableau les fragments d'en-tête ou de numérotation captés avec lui."""
        t = reparer_libelle(re.sub(r"\(suite[^)]*\)|:\s*\(suite[^)]*\)", "", t, flags=re.I))
        t = re.sub(r"^\d+\s*:\s*", "", t)
        for _ in range(2):
            t = re.sub(r"\s+(Secteur/?|Tranche|Années?|Régions?|Indicateurs?|Désignation|Libellés?|Rubriques?|Opérateurs?|Structures?)$", "", t)
            t = re.sub(r"\s+(de|entre)\s+(19|20)\d\d\s+(à|et)$", "", t)
        return t

    def extraire_tableaux(doc, p):
        """Renvoie {numéro: {titre, pages, source, colonnes, lignes}} pour un Annuaire ou un Tableau de bord."""
        T = collections.OrderedDict()
        notes = []
        with pdfplumber.open(p) as pdf:
            for no, page in enumerate(pdf.pages, start=1):
                L = lignes_page(page)
                idx = [k for k, l in enumerate(L) if TITRE.match(l["texte"]) and "...." not in l["texte"]]
                if len(idx) >= 6 or sum(1 for l in L if POINTS_CONDUITE.search(l["texte"])) >= 3:
                    continue                               # liste des tableaux (table des matières, points de conduite)
                for a, k in enumerate(idx):
                    m = TITRE.match(L[k]["texte"])
                    num, titre = m.group(1).replace(" ", ""), m.group(2)
                    fin = idx[a + 1] if a + 1 < len(idx) else len(L)
                    bloc, source, j = [], M, k + 1
                    # suite du titre : ligne de texte seul, collée au titre
                    while j < fin and L[j]["top"] - L[j - 1]["top"] < 15 and len(L[j]["jetons"]) == 1 and not est_val(L[j]["texte"]) and not L[j]["texte"].startswith("Source"):
                        titre += " " + L[j]["texte"]; j += 1
                    while j < fin:
                        t = L[j]["texte"]
                        if re.match(r"^Sources?\s*:", t):
                            source = propre(t.split(":", 1)[1])
                            if j + 1 < fin and L[j + 1]["top"] - L[j]["top"] < 13 and not TITRE.match(L[j + 1]["texte"]) and not est_val(L[j + 1]["jetons"][-1]["text"]):
                                source += " " + L[j + 1]["texte"]
                            break
                        if re.match(r"^(Graphique|Notes méthodologiques|Commentaire|Points saillants)", t):
                            break
                        bloc.append(L[j]); j += 1
                    cols, rows = analyser_bloc(bloc)
                    e = T.setdefault(num, {"numero": num, "titre": nettoyer_titre(titre), "pages": [], "source": M, "colonnes": [], "lignes": collections.OrderedDict()})
                    e["pages"].append(no)
                    if source != M and e["source"] == M: e["source"] = source
                    for c in cols:
                        if c not in e["colonnes"]: e["colonnes"].append(c)
                    for r in rows:
                        e["lignes"].setdefault(r["libelle"], {}).update(r["valeurs"])
                # notes méthodologiques (Tableaux de bord)
                txt = page.extract_text() or ""
                if "Notes méthodologiques" in txt:
                    part = txt.split("Notes méthodologiques", 1)[1]
                    part = re.split(r"\n\s*(?:Tableau \d+|Graphique \d+|Source\s*:)", part)[0]
                    courant = None
                    for ligne in part.split("\n"):
                        ligne = propre(ligne.lstrip(": "))
                        if not ligne or re.match(r"^(Tableau de bord statistique|Chapitre \d|\d+$)", ligne):
                            continue
                        m2 = re.match(r"^((?:Une?|Les?|La|L’|L')?\s?[A-ZÉa-zé][^:]{3,110}?)\s:\s(.+)$", ligne)
                        if m2 and ligne[0].isupper() and len(m2.group(1).split()) <= 16:
                            courant = [m2.group(1), m2.group(2), no]
                            notes.append(courant)
                        elif courant:
                            courant[1] += " " + ligne
        return T, notes

    def extraire_glossaire(doc, p):
        out = []
        with pdfplumber.open(p) as pdf:
            pages = [i for i, pg in enumerate(pdf.pages, start=1) if re.search(r"CONCEPTS\s+DEFINITIONS", pg.extract_text() or "")]
            if pages:
                pages = list(range(min(pages), max(pages) + 1))
            for i in pages:
                for t in pdf.pages[i - 1].extract_tables():
                    if not t or len(t[0]) < 2 or not propre(t[0][0]) or len([c for c in t[0] if propre(c)]) < 2:
                        continue
                    k = next(j for j in range(1, len(t[0])) if propre(t[0][j]))
                    concept = propre(" ".join(propre(r[0]) for r in t if propre(r[0])).replace("/", " "))
                    definition = propre(" ".join(propre(c) for r in t for c in r[k:] if propre(c)))
                    if concept.upper() != "CONCEPTS" and len(definition) > 15:
                        out.append({"concept": propre(t[0][0].replace("\n", " ")) if "\n" in (t[0][0] or "") else concept, "definition": definition, "source": ref(doc, f"Glossaire, p. PDF {i}")})
        return out

    def code_zone(lib):
        n = norm(lib)
        if n in TOTAUX: return "BF"
        return REGIONS.get(n)

    INDIC = re.compile(r"^(nombre|nombres|nbre|taux|pourcentage|proportion|marge|debit|montant|capacite|indice|ratio|part|cout|duree|volume|trafic|chiffre|delai|evolution|total des|comptes|agences|valeur|pib|population|produit)\b")
    def domaine_stat(doc, num, titre):
        if "ANNUAIRE" in doc:
            ch = ".".join(num.split(".")[:2])
            d = {"2.1": "GOV", "2.2": "SYN", "2.3": "TEL", "2.4": "INF", "2.5": "TEL", "2.6": "DIF", "2.7": "MON", "2.8": "POS"}.get(ch, "SYN")
            if ch == "2.6" and re.search(r"s[ée]curit", titre, re.I): d = "SEC"
            if ch == "2.4" and re.search(r"donn[ée]es [àa] caract[èe]re|agr[ée]ments|domaine", titre, re.I): d = "NUM" if "gréments" in titre or "domaine" in titre else "SEC"
            return d
        t = titre.lower()
        for motif, d in ((r"personnel|budg|ressources|dépenses|recettes", "GOV"), (r"post|courrier|colis|cne|ccp|mandat|boîte|agences", "POS"), (r"sécurité", "SEC"),
                         (r"monnaie|money|transactions|transferts", "MON"), (r"fibre|resina|bâtiments", "INF"), (r"canaux|médias|télévision|radio", "DIF"), (r"promotion|diffusion des tic", "NUM")):
            if re.search(motif, t): return d
        return "TEL"

    DERIVEE = re.compile(r"\bvariation\b|\bevolution par rapport\b|\bpar rapport a\b|\btama\b|\btaux de realisation\b|\btaux d execution\b|\becarts?\b|\btaux de croissance\b|\baccroissement\b")
    DERIVEE_PT = re.compile(r"^pourcentage\b|^%$|^part \(%\)$|^proportion \(%\)$")     # dérivée seulement si le tableau n'est pas lui-même en pourcentage

    def integrer_tableaux(doc, T):
        edition = int(DOCUMENTS[doc][3])
        nb_ind = nb_obs = vides = 0
        # libellés de ligne présents dans plusieurs tableaux du même document : ambigus sans le titre du tableau
        freq_lib = collections.Counter(norm(l) for num, e in T.items() if not num.startswith("1.") for l in e["lignes"])
        for num, e in T.items():
            if num.startswith("1."):
                continue                                    # listes d'acteurs, pas des indicateurs
            if not e["lignes"]:
                vides += 1
                continue
            titre = e["titre"]
            loc = f"Tableau {num}, p. PDF {'-'.join(str(x) for x in sorted(set(e['pages']))[:1] + sorted(set(e['pages']))[-1:]) if len(set(e['pages'])) > 1 else e['pages'][0]}"
            src = ref(doc, loc)
            cols = e["colonnes"]
            annees = len(cols) >= 2 and all(ANNEE.match(c.split("|")[0]) for c in cols)
            labs = list(e["lignes"])
            f_reg = sum(1 for l in labs if code_zone(l)) / len(labs)
            f_ind = sum(1 for l in labs if INDIC.match(norm(l))) / len(labs)
            u_t, mult = unite_depuis_titre(titre)
            dom = domaine_stat(doc, num, titre)
            an_titre = re.search(r"\ben\s+((?:19|20)\d\d)\b", titre)
            def fiche(lib, code_local, unite):
                f = indicateur(lib, doc, f"T{num}|{code_local}", "MTDPCE", dom, "STATISTIQUE", src)
                poser_unite(f, unite[0], "SOURCE_DIRECTE" if unite[2] else "DEDUIT", ref(doc, loc + (", titre du tableau" if unite[2] else ", libellé")), unite[1])
                if e["source"] != M: f["_sources_off"].append((e["source"], ref(doc, loc + ", mention « Source »")))
                if annees and f["periodicite"] == M:
                    f["periodicite"], f["periodicite_statut"] = "A", "DEDUIT"
                    f["periodicite_base"] = "Série annuelle de l'Annuaire statistique ; périodicité non écrite au niveau de l'indicateur."
                return f
            def poser(f, zone, periode, brut, sexe="_T", age="_T", vent="_T"):
                nonlocal nb_obs
                v, txt = nombre(brut)
                statut = "A"
                if v is None:
                    if propre(brut).rstrip("*") in VIDE or propre(brut) in VIDE:
                        statut = "O"
                    else:
                        return
                cle = (zone, str(periode), sexe, age, vent)
                o = {"TIME_PERIOD": str(periode), "REF_AREA": zone, "SEX": sexe, "AGE": age, "VENTILATION": vent, "OBS_VALUE": v, "OBS_STATUS": statut}
                if txt and v is not None and "*" in str(brut): o["COMMENT_OBS"] = "Valeur marquée d'un astérisque dans la source."
                anc = f["_obs"].get(cle)
                if anc is None:
                    f["_obs"][cle] = (o, doc, src)
                    nb_obs += 1
                elif anc[1] != doc and anc[0]["OBS_VALUE"] != v and v is not None and anc[0]["OBS_VALUE"] is not None:
                    garde, ecarte = ((o, doc, src), anc) if RANG[doc] > RANG[anc[1]] else (anc, (o, doc, src))
                    f["_obs"][cle] = garde
                    f["historique_conflits"].append({"champ": "observation", "cle": "|".join(cle), "valeur_retenue": garde[0]["OBS_VALUE"], "source_retenue": garde[2],
                                                     "valeur_ecartee": ecarte[0]["OBS_VALUE"], "source_ecartee": ecarte[2], "regle": "DOCUMENT_LE_PLUS_RECENT"})
                elif anc[1] != doc and anc[0]["OBS_VALUE"] is None and v is not None and RANG[doc] > RANG[anc[1]]:
                    f["_obs"][cle] = (o, doc, src)
            def ecarter(lib, col, brut, motif):
                OBS_ECARTEES.append({"document_id": doc, "tableau": num, "titre": titre, "ligne": lib, "colonne": col, "valeur": propre(brut), "motif": motif})
            def sous_dims(c):
                """Colonne « année|sous-colonne » : (année, dimensions portées par la sous-colonne)."""
                if "|" not in c:
                    return c, {}
                an, sc = c.split("|", 1)
                n = norm(sc)
                if n in ("h", "hommes", "homme", "m", "masculin"): return an, dict(sexe="M")
                if n in ("f", "femmes", "femme", "feminin"): return an, dict(sexe="F")
                if n in ("ens", "ensemble", "total", "t"): return an, {}
                return an, dict(vent=slug(sc, 28))
            def fusion(d, s):
                """Dimensions de la ligne + dimensions de la sous-colonne (ventilations concaténées)."""
                r = dict(d)
                for k, v in s.items():
                    r[k] = (r[k][:28] + "__" + v) if k == "vent" and "vent" in r else v
                return r
            def dims(lib):
                n = norm(lib)
                z = code_zone(lib)
                if z: return dict(zone=z)
                if n in ("hommes", "homme", "masculin"): return dict(sexe="M")
                if n in ("femmes", "femme", "feminin"): return dict(sexe="F")
                if re.search(r"\d+\s*(a|-)\s*\d+\s*ans|moins de \d+|plus de \d+|\d+ ans et plus", n): return dict(age=slug(lib, 24))
                if re.match(r"^\[\s*\d+\s*-\s*\d+\s*[\[\]]$|^\[\s*\d+\s+et\s+plus\s*[\[\]]?$", propre(lib)): return dict(age=slug(lib, 24))   # tranche d'âge écrite [25-30[
                return dict(vent=slug(lib))
            u_dir = u_t != M
            if annees and f_reg < 0.6 and f_ind >= 0.5:
                for lib, vals in e["lignes"].items():               # une ligne = un indicateur
                    if re.match(r"^(annuaire|tableau de bord) statistique", norm(lib)) or not mots(lib):
                        continue                                    # en-tête de page capté comme ligne
                    u = unite_depuis_libelle(lib)
                    court = lib
                    if est_generique(lib) or freq_lib[norm(lib)] > 1: lib = f"{lib} ({titre})"  # libellé court ou répété : précisé par le titre du tableau
                    f = fiche(lib, slug(lib, 30), (u_t, mult, True) if u_dir and u in (M, u_t) else ((str(u), getattr(u, "mult", 0), False) if u != M else (u_t, mult, u_dir)))
                    f["_court"] = court
                    for c, v in vals.items():
                        an, s = sous_dims(c)
                        poser(f, "BF", an, v, s.get("sexe", "_T"), "_T", s.get("vent", "_T"))
                    nb_ind += 1
            else:
                f = fiche(titre, "TABLE", (u_t, mult, u_dir))        # le tableau = un indicateur, les lignes = ventilations
                nb_ind += 1
                # Colonnes et lignes dérivées (variation, pourcentage, TAMA, taux de réalisation, écart) : ce ne sont pas des
                # observations de la grandeur du tableau. Elles sont écartées de la série et tracées (06_observations_ecartees.csv).
                en_pt = u_t == "PT"
                def derivee(texte):
                    n = norm(texte)
                    return bool(DERIVEE.search(n)) or (not en_pt and bool(DERIVEE_PT.search(n)))
                utiles = [c for c in cols if not derivee(c)]
                if not annees and len(cols) >= 4 and utiles and not derivee(cols[0]) and 2 * (len(cols) - len(utiles)) >= len(cols):
                    utiles = [cols[0]]                              # tableau d'évolution d'un Tableau de bord : seule la première colonne est une valeur de niveau
                unique = utiles[0] if (not annees and len(utiles) == 1 and len(cols) > 1) else None
                if unique and u_t == M:                             # unité écrite dans l'en-tête de la seule colonne de valeurs
                    uc = unite_depuis_libelle(unique)
                    if uc != M: poser_unite(f, uc, "SOURCE_DIRECTE" if unite_ecrite(unique) else "DEDUIT", ref(doc, loc + ", en-tête de colonne"), getattr(uc, "mult", 0) or _mult(propre(unique).lower()))
                for lib, vals in e["lignes"].items():
                    if re.match(r"^(annuaire|tableau de bord) statistique", norm(lib)):
                        continue                                    # pied de page capté comme ligne
                    d = dims(lib)
                    ligne_derivee = "vent" in d and derivee(lib)
                    for c, v in vals.items():
                        if ligne_derivee:
                            ecarter(lib, c, v, "LIGNE_DERIVEE"); continue
                        if annees:
                            an, s = sous_dims(c)
                            d2 = fusion(d, s)
                            poser(f, d2.get("zone", "BF"), an, v, d2.get("sexe", "_T"), d2.get("age", "_T"), d2.get("vent", "_T"))
                        elif c not in utiles:
                            ecarter(lib, c, v, "COLONNE_DERIVEE")
                        else:
                            per = an_titre.group(1) if an_titre else edition
                            vent = slug(c, 30) if "vent" not in d else (d["vent"][:28] + "__" + slug(c, 28))
                            if ANNEE.match(c): per, vent = c, d.get("vent", "_T")
                            elif c == unique:                       # une seule colonne de valeurs : la ligne seule fait la ventilation
                                m_an = re.search(r"\b((?:19|20) ?\d\d)\b", propre(c))
                                per, vent = (m_an.group(1).replace(" ", "") if m_an else per), d.get("vent", "_T")
                            poser(f, d.get("zone", "BF"), per, v, d.get("sexe", "_T"), d.get("age", "_T"), vent)
                if not annees and not an_titre:
                    alerte(f, "INFO", f"{doc}, Tableau {num} : colonnes non temporelles ; période fixée à l'année d'édition ({edition}).")
        return nb_ind, nb_obs, vides

    NOTES = []
    for doc in ("DOC_ANNUAIRE_2023", "DOC_ANNUAIRE_2022", "DOC_TDB_2023", "DOC_TDB_2022"):
        p = fichier(doc)
        if not p:
            continue
        T, notes = extraire_tableaux(doc, p)
        TABLEAUX[doc] = T
        ni, no_, vides = integrer_tableaux(doc, T)
        g = extraire_glossaire(doc, p) if "ANNUAIRE" in doc else []
        GLOSSAIRE += g
        for c, d, pg in notes:
            e = {"concept": propre(c), "definition": propre(d), "source": ref(doc, f"Notes méthodologiques, p. PDF {pg}")}
            GLOSSAIRE.append(e); NOTES.append(e)
        RAPPORT.append({"document_id": doc, "fichier": p.name, "statut": "EXTRAIT", "methode": "pdfplumber, position des mots (colonnes reconstituées)",
                        "tableaux_detectes": len(T), "lignes_indicateurs": ni, "observations": no_,
                        "detail": f"{len(T)} tableaux détectés, dont {vides} sans valeur exploitable ; {ni} indicateurs ou séries ; {no_} observations nouvelles ; {len(g)} entrées de glossaire ; {len(notes)} notes méthodologiques. Les graphiques ne sont pas lus."})
        dire(doc, ":", len(T), "tableaux,", ni, "séries,", no_, "observations,", len(g), "concepts,", len(notes), "notes")


    # ---- Niveau de planification : règle de la Loi n°034-2018/AN (table NIVEAUX_LOI)
    NIVEAU_DOC = {t: (niv, f"Loi n°034-2018/AN, art. 4 et {art}") for t, (niv, art) in NIVEAUX_LOI.items()}   # type de document -> (niveau, base juridique)
    dire("Niveaux de planification :", {k: v[0] for k, v in NIVEAU_DOC.items()})

    # ## 5. Consolidation : définitions, conflits, désagrégation, identifiants

    # ---- 5.1 Définitions et formules (glossaires, notes méthodologiques)
    def nettoyer_concept(c):
        c = norm(re.sub(r"^(une?|les?|la|l)\s+", "", norm(c)))
        return re.sub(r"^(pourcentage|proportion)\b", "taux", c)
    DEFS = {}
    for e in GLOSSAIRE:
        DEFS.setdefault(nettoyer_concept(e["concept"]), e)       # premier = document le plus récent (ordre de lecture)
    DEFS_MOTS = [(set(mots(k)), k) for k in DEFS if len(mots(k)) >= 2]
    RATIO = re.compile(r"rapport entre|rapport[ée]e?s? [àa]|\bsur le nombre\b|\bsur la\b|divis[ée]|multipli[ée]", re.I)
    for f in INDICATEURS.values():
        lib_def = f.get("_court") or f["libelle"]
        n = nettoyer_concept(lib_def)
        n2 = re.sub(r"^evolution (du|de la|des|de l) ", "", n)
        e, statut = None, None
        for cand in (n, n2):
            if cand in DEFS:
                e, statut = DEFS[cand], "SOURCE_DIRECTE"; break
        if not e:
            m_ind = set(mots(lib_def))
            ok = [(len(ms), k) for ms, k in DEFS_MOTS if ms <= m_ind and len(ms) >= max(2, 0.6 * len(m_ind))]
            if ok:
                e, statut = DEFS[max(ok)[1]], "CONCEPT_PROCHE"
        if e:
            f.update(definition=f"{e['concept']} : {e['definition']}", definition_statut=statut, definition_source=e["source"])
            if RATIO.search(e["definition"]):
                f.update(formule_math=e["definition"], formule_statut=statut, formule_source=e["source"])

    # ---- 5.1 bis Rapprochements explicites indicateur de plan -> concept défini dans les sources (table RAPPROCHEMENTS_DEFINITION).
    #      Sert aux indicateurs d'effet du PND et des politiques sectorielles, dont le libellé diffère de celui des notes
    #      méthodologiques. Statut CONCEPT_PROCHE : la définition est celle du concept, à valider pour l'indicateur.
    for f in INDICATEURS.values():
        if f["definition"] != M:
            continue
        n = nettoyer_concept(f.get("_court") or f["libelle"])
        for motif_lib, motif_concept, formule_seule in RAPPROCHEMENTS_DEFINITION:
            if not re.search(motif_lib, n):
                continue
            cle = next((k for k in DEFS if re.search(motif_concept, k)), None)
            if cle:
                e = DEFS[cle]
                if not formule_seule:
                    f.update(definition=f"{e['concept']} : {e['definition']}", definition_statut="CONCEPT_PROCHE", definition_source=e["source"])
                if (formule_seule or RATIO.search(e["definition"])) and f["formule_math"] == M:
                    f.update(formule_math=f"{e['concept']} : {e['definition']}" if formule_seule else e["definition"], formule_statut="CONCEPT_PROCHE", formule_source=e["source"])
            break

    # ---- 5.2 Conflits de cibles entre documents de programmation : le plus récent fait référence
    for f in INDICATEURS.values():
        groupes = collections.defaultdict(list)
        for c in f["cibles"]:
            if c["cadre_id"] in FAMILLE_PROGRAMMATION and c["type_valeur"] in ("REFERENCE", "CIBLE_ANNUELLE") and c["annee"] and c["valeur"] != M:
                groupes[(c["type_valeur"], c["annee"])].append(c)
        for (tv, an), cs in groupes.items():
            docs = {c["source"]["document_id"] for c in cs}
            if len(docs) < 2:
                continue
            recent = max(docs, key=lambda d: RANG[d])
            retenues = [c for c in cs if c["source"]["document_id"] == recent]
            vals = {c["valeur"] for c in retenues}
            for c in cs:
                if c["source"]["document_id"] != recent and c["valeur"] not in vals:
                    f["cibles"].remove(c)
                    f["historique_conflits"].append({"champ": "cible" if tv == "CIBLE_ANNUELLE" else "reference", "cle": str(an),
                                                     "valeur_retenue": retenues[0]["valeur"], "source_retenue": retenues[0]["source"],
                                                     "valeur_ecartee": c["valeur"], "source_ecartee": c["source"], "regle": "DOCUMENT_LE_PLUS_RECENT"})
                    alerte(f, "ALERTE", f"{'Cible' if tv == 'CIBLE_ANNUELLE' else 'Référence'} {an} : {retenues[0]['valeur']} retenue ({recent}), {c['valeur']} écartée ({c['source']['document_id']}).")

    # ---- 5.3 Séries, désagrégation, champs finaux
    for f in INDICATEURS.values():
        if f["_obs"]:
            obs = [o for o, _, _ in f["_obs"].values()]
            docs = sorted({d for _, d, _ in f["_obs"].values()}, key=lambda d: -RANG[d])
            srcs = {}
            for _, d, s in f["_obs"].values(): srcs.setdefault(d, s)
            obs.sort(key=lambda o: (o["REF_AREA"], o["SEX"], o["AGE"], o["VENTILATION"], o["TIME_PERIOD"]))
            s = {"serie_code": None, "libelle": f["libelles_source"][0]["libelle"], "type_correspondance": "IDENTIQUE",
                 "definition": f["definition"], "definition_source": f["definition_source"], "unite": f["unite"], "unit_mult": f["unit_mult"],
                 "freq": "A", "source_primaire": f["_sources_off"][0][0] if f["_sources_off"] else M, "source": srcs[docs[0]], "observations": obs}
            if len(docs) > 1: s["sources_complementaires"] = [srcs[d] for d in docs[1:]]
            f["series"] = [s]
            # contrôle : somme des régions = total
            par = collections.defaultdict(dict)
            for o in obs:
                if o["SEX"] == o["AGE"] == o["VENTILATION"] == "_T" and o["OBS_VALUE"] is not None:
                    par[o["TIME_PERIOD"]][o["REF_AREA"]] = o["OBS_VALUE"]
            for per, z in par.items():
                regs = [v for k, v in z.items() if k != "BF"]
                if "BF" in z and len(regs) == 13 and f["unite"] != "PT" and abs(sum(regs) - z["BF"]) > 0.5:
                    alerte(f, "ALERTE", f"Année {per} : somme des 13 régions = {sum(regs)}, total national = {z['BF']}.")
        zones = {o["REF_AREA"] for o, _, _ in f["_obs"].values()}
        sexes = {o["SEX"] for o, _, _ in f["_obs"].values()} - {"_T"}
        ages = {o["AGE"] for o, _, _ in f["_obs"].values()} - {"_T"}
        vents = {o["VENTILATION"] for o, _, _ in f["_obs"].values()} - {"_T"}
        pers = bool(PERSONNES.search(f["libelle"]))
        src0 = f["series"][0]["source"] if f["series"] else None
        def d(statut, niveaux=(), detail=""):
            x = {"statut": statut, "niveaux": list(niveaux)}
            if detail: x["detail"] = detail
            if statut == "DISPONIBLE" and src0: x["source"] = src0
            return x
        geo = d("DISPONIBLE", ["NATIONAL", "REGION"]) if len(zones) > 1 else (d("DISPONIBLE", ["NATIONAL"], "Série nationale uniquement.") if zones else d("MANQUANT", detail=M))
        f["desagregation"] = {
            "geo": geo,
            "genre": d("DISPONIBLE", sorted(sexes)) if sexes else (d("MANQUANT", detail="Indicateur portant sur des personnes ; aucune ventilation par sexe dans les sources.") if pers else d("NON_APPLICABLE", detail="Indicateur ne portant pas sur des personnes.")),
            "age": d("DISPONIBLE", sorted(ages)) if ages else (d("MANQUANT", detail="Indicateur portant sur des personnes ; aucune ventilation par âge dans les sources.") if pers else d("NON_APPLICABLE", detail="Indicateur ne portant pas sur des personnes.")),
        }
        if vents:
            f["desagregation"]["autres"] = [d("DISPONIBLE", sorted(vents)[:40], f"{len(vents)} modalités.")]
        if f["_sources_off"]:
            f["source_officielle"], f["source_officielle_ref"] = f["_sources_off"][0]
        if f["_structures"]:
            f["structure_responsable"] = " ; ".join(f["_structures"][:6])
        for c in f["cibles"]:
            c["unite"] = f["unite"]
            if f["unite"] == "PT" and isinstance(c["valeur"], (int, float)) and 0 < c["valeur"] <= 1 and c["cadre_id"] in FAMILLE_PROGRAMMATION:
                c["valeur"] = round(c["valeur"] * 100, 6)
                alerte(f, "INFO", "Valeurs saisies en fraction (0 à 1) dans la source ; converties en pourcentage.")
        for h in f["historique_conflits"]:
            if f["unite"] == "PT" and h["champ"] != "observation":
                for k in ("valeur_retenue", "valeur_ecartee"):
                    if isinstance(h[k], (int, float)) and 0 < h[k] <= 1: h[k] = round(h[k] * 100, 6)
        # niveau de planification : instrument de plus haut niveau où figure l'indicateur
        niveaux = [(ORDRE_NIVEAUX.index(NIVEAU_DOC[DOCUMENTS[d_][2]][0]), -RANG[d_], d_) for d_ in f["_docs"] if DOCUMENTS[d_][2] in NIVEAU_DOC]
        if niveaux:
            d_ = min(niveaux)[2]
            niv, base = NIVEAU_DOC[DOCUMENTS[d_][2]]
            autres = sorted({x[2] for x in niveaux} - {d_})
            f.update(niveau_planification=niv, niveau_planification_statut="DEDUIT",
                     niveau_planification_base=f"{d_} ; {base}" + (f" ; figure aussi dans {', '.join(autres)}" if autres else ""))
        else:
            f.update(niveau_planification=M, niveau_planification_statut="MANQUANT",
                     niveau_planification_base="Série des Annuaires ou Tableaux de bord absente de tout instrument de planification ; la loi ne classe pas les publications statistiques.")
        mq = []
        if f["niveau_planification"] == M: mq.append("niveau_planification")
        if f["definition_statut"] == "MANQUANT": mq.append("definition")
        if f["formule_math"] == M: mq.append("formule_math")
        if f["unite"] == M: mq.append("unite")
        if f["periodicite"] == M: mq.append("periodicite")
        if f["source_officielle"] == M: mq.append("source_officielle")
        if f["structure_responsable"] == M: mq.append("structure_responsable")
        for k in ("geo", "genre", "age"):
            if f["desagregation"][k]["statut"] == "MANQUANT": mq.append("desagregation_" + k)
        if any(c["valeur"] == M and "valeur_texte" not in c for c in f["cibles"]): mq.append("valeur_reference_ou_cible")
        f["metadonnees_manquantes"] = mq

    # ---- 5.4 Identifiants BF_<AGENCE>_<DOMAINE>_<NNN>, figés dans registre_ids.json
    registre = dict(registre_ids)
    for f in INDICATEURS.values():
        if f.get("_id_fige"): registre[f["_cle"]] = f["_id_fige"]
    compteurs = collections.Counter()
    for v in registre.values():
        pre, n = v.rsplit("_", 1)
        compteurs[pre] = max(compteurs[pre], int(n))
    for f in INDICATEURS.values():
        if f["_cle"] in registre and registre[f["_cle"]].split("_")[1] == f["_agence"]:
            f["id_unique"] = registre[f["_cle"]]
            continue
        pre = f"BF_{f['_agence']}_{f['domaine']}"
        compteurs[pre] += 1
        assert compteurs[pre] <= 999, f"Plus de 999 indicateurs pour {pre} : scinder le domaine."
        f["id_unique"] = registre[f["_cle"]] = f"{pre}_{compteurs[pre]:03d}"
    PAR_ID = {f["id_unique"]: f for f in INDICATEURS.values()}
    for f in INDICATEURS.values():
        if f["id_unique"] in LIBELLES_VALIDES: f["libelle"] = LIBELLES_VALIDES[f["id_unique"]]
        for s in f["series"]: s["serie_code"] = "S_" + f["id_unique"][3:]

    # ---- 5.5 Liens validés entre indicateurs de la matrice et séries statistiques
    for iid, liens in LIENS_VALIDES.items():
        if iid not in PAR_ID:
            continue
        for debut, relation, com in liens:
            cands = [g for g in INDICATEURS.values() if g["niveau_resultat"] == "STATISTIQUE" and any(norm(l["libelle"]).startswith(norm(debut)) for l in g["libelles_source"])]
            if cands:
                PAR_ID[iid]["indicateurs_lies"].append({"id_unique": cands[0]["id_unique"], "relation": relation, "commentaire": com})
            else:
                alerte(PAR_ID[iid], "INFO", f"Série liée non retrouvée à l'extraction : « {debut} ».")

    # ---- 5.6 Héritage du niveau de planification : une série statistique liée reprend le niveau de l'indicateur de plan
    for f in INDICATEURS.values():
        if f["niveau_planification_statut"] != "DEDUIT":
            continue
        for l in f["indicateurs_lies"]:
            g = PAR_ID[l["id_unique"]]
            if g["niveau_planification_statut"] == "DEDUIT":
                continue
            if g["niveau_planification"] == M or ORDRE_NIVEAUX.index(f["niveau_planification"]) < ORDRE_NIVEAUX.index(g["niveau_planification"]):
                g.update(niveau_planification=f["niveau_planification"], niveau_planification_statut="HERITE",
                         niveau_planification_base=f"Hérité de {f['id_unique']} (lien {l['relation']}) ; {f['niveau_planification_base']}")
                if "niveau_planification" in g["metadonnees_manquantes"]: g["metadonnees_manquantes"].remove("niveau_planification")

    # ---- 5.7 Correspondance avec les ODD
    # (a) cibles ODD : celles que le Tableau 6 du PND associe à l'effet attendu auquel l'indicateur est rattaché
    # (b) indicateur mondial ODD : seulement quand le libellé désigne le même concept (rapprochement déduit, à valider)
    INDICATEURS_ODD_MONDIAUX = [   # (motif sur le libellé normalisé, cible, indicateur, intitulé officiel ONU)
        (r"couverture.*population.*reseaux? mobile", "9.c", "9.c.1", "Proportion of population covered by a mobile network, by technology"),
        (r"(proportion|pourcentage|taux) (d |de |des )?(individus|personnes).*utilis.*internet", "17.8", "17.8.1", "Proportion of individuals using the Internet"),
        (r"abonnements au haut debit sur ligne fixe.*pour 100 habitants", "17.6", "17.6.1", "Fixed broadband subscriptions per 100 inhabitants, by speed"),
    ]
    CADRE_ODD_MONDIAL = "Cadre mondial d'indicateurs des ODD (ONU, Division de statistique, révision 2025) ; liste externe aux fichiers du projet"
    ODD_PAR_EFFET = collections.defaultdict(list)
    for (a, b), al in ALIGNEMENTS.items():
        if b.startswith("ODD.C"): ODD_PAR_EFFET[a].append((b, al["source"]))
    for f in INDICATEURS.values():
        odd = []
        for t in f["tracabilite"]:
            for b, src_odd in ODD_PAR_EFFET.get(t["noeud_code"], []):
                cible_odd = b[5:].lower()
                if not any(o["cible_odd"] == cible_odd and "indicateur_odd" not in o for o in odd):
                    odd.append({"cible_odd": cible_odd, "noeud_code": b, "via": t["noeud_code"],
                                "statut": "DEDUIT" if t["lien_pnd_deduit"] else "SOURCE_DIRECTE",
                                "base": "Tableau 6 du PND (effet attendu / cibles ODD)" + (" ; rattachement de l'indicateur à l'effet déduit (lien_pnd_deduit)." if t["lien_pnd_deduit"] else "."),
                                "source": src_odd})
        n = norm(f["libelle"])
        for motif, c, ind_odd, intitule in INDICATEURS_ODD_MONDIAUX:
            if re.search(motif, n):
                odd.append({"cible_odd": c, "indicateur_odd": ind_odd, "libelle_odd": intitule, "statut": "DEDUIT",
                            "base": "Rapprochement du libellé avec l'intitulé officiel de l'indicateur mondial ; concept proche, à valider. " + CADRE_ODD_MONDIAL + "."})
        if odd: f["correspondance_odd"] = odd

    # ---- 5.8 Listes de codes : correspondance avec les listes officielles (vérifiées sur le registre mondial SDMX le 2026-12-07)
    LISTES_OFFICIELLES = {
        "FREQ": ("DIMENSION", "CL_FREQ", "SDMX", "2.1", "https://registry.sdmx.org/ws/public/sdmxapi/rest/codelist/SDMX/CL_FREQ/"),
        "REF_AREA": ("DIMENSION", "ISO 3166-1 alpha-2 et ISO 3166-2:BF", "ISO", "[MANQUANT]", "https://www.iso.org/obp/ui/#iso:code:3166:BF"),
        "SEX": ("DIMENSION", "CL_SEX", "SDMX", "2.1", "https://sdmx.org/sdmx_cdcl/"),
        "AGE": ("DIMENSION", "CL_AGE", "SDMX", "1.0", "https://sdmx.org/sdmx_cdcl/"),
        "UNIT_MEASURE": ("ATTRIBUT", "CL_UNIT_MEASURE", "IAEG-SDGs", "1.20", "https://registry.sdmx.org/ws/public/sdmxapi/rest/codelist/IAEG-SDGs/CL_UNIT_MEASURE/latest"),
        "UNIT_MULT": ("ATTRIBUT", "CL_UNIT_MULT", "SDMX", "1.1", "https://registry.sdmx.org/ws/public/sdmxapi/rest/codelist/SDMX/CL_UNIT_MULT/"),
        "OBS_STATUS": ("ATTRIBUT", "CL_OBS_STATUS", "SDMX", "2.3", "https://registry.sdmx.org/ws/public/sdmxapi/rest/codelist/SDMX/CL_OBS_STATUS/"),
    }
    # code -> (libellé, code officiel ou None, note). None = code local, absent de la liste officielle.
    CODES = {
        "FREQ": {"A": ("Annuelle", "A", ""), "S": ("Semestrielle", "S", ""), "Q": ("Trimestrielle", "Q", ""), "M": ("Mensuelle", "M", ""),
                 M: ("Périodicité absente des sources", "_U", "Code officiel le plus proche : _U (Unspecified).")},
        "SEX": {"_T": ("Total", "_T", ""), "M": ("Hommes", "M", ""), "F": ("Femmes", "F", "")},
        "AGE": {"_T": ("Total", "_T", "")},
        "UNIT_MULT": {"0": ("Unités", "0", ""), "3": ("Milliers", "3", ""), "6": ("Millions", "6", ""), "9": ("Milliards", "9", "")},
        "OBS_STATUS": {"A": ("Valeur normale", "A", ""), "E": ("Valeur estimée", "E", ""), "P": ("Valeur provisoire", "P", ""),
                       "O": ("Valeur manquante", "O", ""), "M": ("Valeur manquante, la donnée ne peut pas exister", "M", "")},
        "UNIT_MEASURE": {
            "NUMBER": ("Nombre", "NUMBER", ""), "PT": ("Pourcentage", "PT", ""), "KM": ("Kilomètre", "KM", ""),
            "PER_100_POP": ("Pour 100 habitants", "PER_100_POP", ""), "PER_10000_POP": ("Pour 10 000 habitants", "PER_10000_POP", ""),
            "PER_100000_POP": ("Pour 100 000 habitants", "PER_100000_POP", ""), "IX": ("Indice", "IX", ""), "RO": ("Ratio", "RO", ""),
            "T": ("Tonne", "T", ""),
            "XOF": ("Franc CFA (BCEAO)", None, "Code de monnaie ISO 4217 ; la liste des ODD ne propose que CUR_LCU (monnaie locale)."),
            "MIN": ("Minute", None, ""), "DAY": ("Jour", None, ""), "GO": ("Gigaoctet", None, ""), "GBPS": ("Gigabit par seconde", None, ""),
            "MBPS": ("Mégabit par seconde", None, ""), "BPS": ("Bit par seconde", None, ""), "SMS": ("SMS", None, ""), "HAB": ("Habitant", None, ""),
            "MW": ("Mégawatt", None, ""), "GWH": ("Gigawattheure", None, ""), "M3": ("Mètre cube", None, ""),
            "PER_100_KM2": ("Pour 100 km²", None, ""), "PER_1000_KM2": ("Pour 1 000 km²", None, ""),
            M: ("Unité absente des sources", None, ""),
        },
    }
    REGIONS_ISO = {"BF-01": "Boucle du Mouhoun", "BF-02": "Cascades", "BF-03": "Centre", "BF-04": "Centre-Est", "BF-05": "Centre-Nord", "BF-06": "Centre-Ouest",
                   "BF-07": "Centre-Sud", "BF-08": "Est", "BF-09": "Hauts-Bassins", "BF-10": "Nord", "BF-11": "Plateau-Central", "BF-12": "Sahel", "BF-13": "Sud-Ouest"}
    CODES["REF_AREA"] = {"BF": ("Burkina Faso", "BF", "ISO 3166-1 alpha-2, repris par CL_AREA 2.0 (SDMX).")}
    CODES["REF_AREA"].update({k: (v, k, "") for k, v in REGIONS_ISO.items()})
    utilises = {k: set() for k in CODES}
    for f in INDICATEURS.values():
        utilises["UNIT_MEASURE"].add(f["unite"]); utilises["FREQ"].add(f["periodicite"]); utilises["UNIT_MULT"].add(str(f["unit_mult"]))
        for o, _, _ in f["_obs"].values():
            utilises["REF_AREA"].add(o["REF_AREA"]); utilises["SEX"].add(o["SEX"]); utilises["OBS_STATUS"].add(o["OBS_STATUS"])
            if o["AGE"] == "_T": utilises["AGE"].add("_T")
    LISTES_DE_CODES = []
    for concept, (role, lid, agence, version, url) in LISTES_OFFICIELLES.items():
        codes = []
        for c in list(CODES[concept]) + sorted(utilises[concept] - set(CODES[concept])):
            lib, off, note = CODES[concept].get(c, (M, None, "Code utilisé dans les données, absent de la table de correspondance."))
            e = {"code": c, "libelle": lib, "code_officiel": off, "statut": "LOCAL" if off is None else ("IDENTIQUE" if off == c else "CORRESPONDANCE"),
                 "utilise": c in utilises[concept]}
            if note: e["note"] = note
            codes.append(e)
        l = {"concept": concept, "role": role, "liste_officielle": {"id": lid, "agence": agence, "version": version, "url": url}, "verifie_le": "2026-12-07", "codes": codes}
        if concept == "REF_AREA":
            l["note"] = "ISO 3166-2:BF ne code que le découpage en 13 régions ; aucun code ISO pour les 17 régions citées par le PTA 2026 : table de passage [MANQUANT]."
        if concept == "AGE":
            l["note"] = "Seul _T est repris de CL_AGE ; les tranches d'âge des Annuaires sont des codes locaux construits depuis le libellé de la ligne."
        if concept == "UNIT_MEASURE":
            l["note"] = "Le SDMX n'a pas de liste transversale d'unités ; la liste de référence retenue est celle du DSD mondial des ODD (IAEG-SDGs). Les codes LOCAL n'y figurent pas."
        LISTES_DE_CODES.append(l)
    dire("Correspondance ODD :", sum(1 for f in INDICATEURS.values() if f.get("correspondance_odd")), "indicateurs |",
          "codes locaux utilisés :", {l["concept"]: sum(1 for c in l["codes"] if c["statut"] == "LOCAL" and c["utilise"]) for l in LISTES_DE_CODES})

    dire(len(INDICATEURS), "indicateurs uniques |", sum(len(f["_obs"]) for f in INDICATEURS.values()), "observations |",
          sum(len(f["historique_conflits"]) for f in INDICATEURS.values()), "conflits arbitrés")



    def public(d):
        return {k: v for k, v in d.items() if not k.startswith("_")}

    REFERENTIEL = {
        "referentiel": {
            "id": "BF_RNI_TOUS_INDICATEURS", "version": VERSION_MODELE, "date_generation": DATE_REFERENCE,
            "agence_mainteneur": "MTDPCE/DGESS",
            "norme": "Modèle d'information SDMX (concepts, listes de codes, dimensions FREQ/REF_AREA/SEX/AGE/TIME_PERIOD, attributs UNIT_MEASURE/UNIT_MULT/OBS_STATUS)",
            "conventions": {
                "valeur_manquante": "[MANQUANT] = métadonnée absente des fichiers sources",
                "id_unique": "BF_<AGENCE>_<DOMAINE>_<NNN> ; AGENCE = MTDPCE, ou sigle du ministère responsable pour les indicateurs du PND et des politiques sectorielles portés par un autre ministère",
                "conflits": "Document le plus récent (rang_recence le plus élevé) = valeur de référence ; valeur écartée conservée dans historique_conflits. Cibles : comparaison entre PAM 2026-2028, PTA 2025 et PTA 2026. Observations : comparaison entre éditions des Annuaires et Tableaux de bord.",
                "niveau_planification": "Déduit de la Loi n°034-2018/AN (art. 4, 5, 17, 61) : niveau de l'instrument de planification où figure l'indicateur ; si plusieurs, le plus élevé (STRATEGIQUE avant OPERATIONNEL). Une série statistique liée à un indicateur de plan (indicateurs_lies) hérite de son niveau (statut HERITE). [MANQUANT] pour une série sans lien avec un instrument. Aucun document EXPLORATOIRE (étude prospective, schéma d'aménagement) dans les sources.",
                "lien_pnd_deduit": "true pour tout rattachement action -> effet du PND (non écrit dans la matrice ni dans les PTA)",
                "fusion": "Deux lignes de même libellé (après normalisation) forment un seul indicateur ; un libellé générique (moins de 4 mots significatifs, ex. « Nombre de rapports ») reste propre à son activité",
                "ref_area": "BF = national ; BF-01 à BF-13 = régions (ISO 3166-2:BF, découpage en 13 régions des Annuaires)",
                "listes_de_codes": "Chaque code employé est rapproché d'une liste officielle (listes_de_codes) : IDENTIQUE = même code ; CORRESPONDANCE = code officiel différent ; LOCAL = absent de la liste officielle",
                "unite": "Unité écrite dans une colonne ou un titre de tableau = SOURCE_DIRECTE ; unité lue dans le libellé de l'indicateur (km, Gbps, pour 100 habitants, en milliers…) = DEDUIT",
                "correspondance_odd": "Cibles ODD reprises du Tableau 6 du PND par l'effet attendu de rattachement ; indicateur mondial ODD proposé seulement pour un concept voisin (statut DEDUIT)",
                "pages": "p. PDF = rang de la page dans le fichier PDF",
                "perimetre": "Tous les indicateurs extraits des sources, tous ministères confondus. Le périmètre MTDPCE est dans 02_referentiel_mtdpce.json.",
            },
        },
        "documents_source": [{"id": k, "fichier": v[0], "titre": v[1], "type_document": v[2], "edition": v[3], "roles": v[4], "rang_recence": v[5],
                              "niveau_planification": NIVEAU_DOC.get(v[2], ("NON_APPLICABLE",))[0],
                              **({"niveau_planification_base": NIVEAU_DOC[v[2]][1]} if v[2] in NIVEAU_DOC else {})} for k, v in DOCUMENTS.items()],
        "cadres_strategiques": [{"id": c, "libelle": v[0], "periode_debut": v[1], "periode_fin": v[2], "document_id": v[3],
                                 "noeuds": [public(n) for n in NOEUDS.values() if n["_cadre"] == c]} for c, v in CADRES.items()],
        "alignements": list(ALIGNEMENTS.values()),
        "indicateurs": [public(f) for f in sorted(INDICATEURS.values(), key=lambda f: f["id_unique"])],
        "glossaire": GLOSSAIRE,
        "rapport_extraction": RAPPORT,
        "listes_de_codes": LISTES_DE_CODES,
    }
    for i in REFERENTIEL["indicateurs"]:
        if not i["indicateurs_lies"]: i.pop("indicateurs_lies")
        i["libelles_source"] = i["libelles_source"][:60]

    ids = [i["id_unique"] for i in REFERENTIEL["indicateurs"]]
    assert len(ids) == len(set(ids)), "Identifiants en double"
    codes = set(NOEUDS)
    assert all(t["noeud_code"] in codes for i in REFERENTIEL["indicateurs"] for t in i["tracabilite"]), "Nœud de traçabilité inconnu"

    return REFERENTIEL, registre


# ============================================================================== 1 bis. VALEURS DE RÉFÉRENCE DU CORPS DU TEXTE DU PND
# Les phrases du PND du type « de 2 332 en 2020 à 3 025 en 2024 » sont rattachées à un indicateur par similarité de libellé (TF-IDF + mots-clés métier).
# ------------------------------------------------------------------------------ paramètres
SEUIL_LIEN = 0.50          # score minimal pour retenir un lien DEDUIT
SEUIL_IDENTIQUE = 0.85     # score à partir duquel la relation est IDENTIQUE (si la nature de mesure concorde)
SEUIL_REFERENCE = 0.45     # score minimal pour rattacher une phrase du PND à un indicateur
COSINUS_MIN_REFERENCE = 0.55   # cosinus minimal pour rattacher une phrase du PND à un indicateur
COSINUS_MIN = 0.40         # cosinus minimal quand un mot-clé métier précis est commun (sinon 0,80 exigé)
MAX_LIENS = 3              # nombre maximal de séries liées par indicateur de planification
POIDS_COSINUS, POIDS_METIER = 0.6, 0.4
ANNEES_REFERENCE = (2020, 2024)
DOC_PND, CADRE_PND, FICHIER_PND = "DOC_PND_2026_2030", "PND_2026_2030", "PND-2026-2030__RELANCE.pdf"
ORDRE_NIVEAUX = ["EXPLORATOIRE", "STRATEGIQUE", "OPERATIONNEL"]

# Mots-clés métier : concept -> motif (appliqué au libellé normalisé, sans accents ni majuscules)
LEXIQUE = {
    "RESINA": r"resina|reseau informatique national|reseau intranet|intranet de l administration",
    "BATIMENT": r"batiments?",
    "FIBRE_OPTIQUE": r"fibre optique|backbone",
    "LARGE_BANDE": r"large bande|haut debit|\b[34]g\b",
    "COUVERTURE_RESEAU": r"reseaux? (mobiles?|de telephonie)|couverture .*\b(mobiles?|[234]g|telephonie)\b",
    "INTERNET": r"internet",
    "PENETRATION": r"penetration|teledensite",
    "BANDE_PASSANTE": r"bande passante",
    "TELEPHONIE_FIXE": r"telephon\w* fixes?|lignes? telephoniques?|commutateurs?",
    "TELEPHONIE_MOBILE": r"telephon\w* mobiles?|abonnements? .*mobiles?|parc .*mobiles?",
    "TRAFIC": r"trafic",
    "SMS": r"\bsms\b",
    "HEBERGEMENT": r"data ?centers?|hebergement|stockage",
    "PYLONE": r"pylones?|zones? blanches?",
    "DEMATERIALISATION": r"dematerialis|e services?|procedures? administratives?|services? en ligne",
    "PLATEFORME": r"plateformes?",
    "CYBERSECURITE": r"cybersecurite|securite des systemes d information|securite de l information|\bssi\b|\banssi\b|\bcirt\b|cyberespace",
    "INCIDENT": r"incidents?",
    "AUDIT": r"audits?|audites?",
    "ALERTE": r"alertes?|bulletins? de securite",
    "OIC": r"\boic\b|infrastructures? critiques?|protection speciale|organismes particuliers",
    "DONNEES_PERSONNELLES": r"donnees a caractere personnel|\bcil\b|declarations? de traitement|plaintes?|demandes? d avis",
    "SENSIBILISATION": r"sensibilis",
    "AGENCE_POSTALE": r"agences? postales?|agences? (de )?(la )?poste|points? de contacts? postaux|bureaux? de poste|agences? interconnectees?|couverture geographique des agences",
    "COURRIER_COLIS": r"courriers?|colis|boites? postales?",
    "FINANCE_POSTALE": r"\bccp\b|\bcne\b|comptes? courants? postaux|caisse nationale d epargne|mandats?|transferts? de fonds|epargne",
    "MONNAIE_ELECTRONIQUE": r"monnaie electronique|mobile money",
    "AGREMENT": r"agrements?|\bati\b",
    "NOM_DOMAINE": r"noms? de domaine",
    "IDENTIFIANT_UNIQUE": r"identifiant unique",
    "INDICE_TIC": r"indice de developpement des tic",
    "PERSONNEL": r"personnel|effectifs?",
    "FORMATION": r"\bformes?\b|\bformations?\b",
    "BUDGET": r"budget\w*|dotations?|depenses|recettes",
    "MEDIAS": r"medias?|radios?|televisions?|presse",
    "CHIFFRE_AFFAIRES": r"chiffres? d affaires|revenus?|investissements?",
    "EMPLOI": r"emplois?",
}
LEXIQUE = {k: re.compile(v) for k, v in LEXIQUE.items()}
# Concepts trop larges pour fonder un lien à eux seuls
CONCEPTS_FAIBLES = {"PERSONNEL", "FORMATION", "BUDGET", "PLATEFORME", "INTERNET", "BATIMENT", "TRAFIC", "EMPLOI", "AUDIT", "ALERTE", "MEDIAS",
                    "SENSIBILISATION", "CHIFFRE_AFFAIRES", "LARGE_BANDE"}

# Synonymes ramenés à une forme unique avant le calcul TF-IDF
SYNONYMES = [
    (r"\binterconnecte\w*", "connecte"), (r"\bconnecte\w*", "connecte"), (r"\bdeploye\w*|\bposee?s?\b|\brealisee?s?\b|\bconstruit\w*", "realise"),
    (r"\bpublics?\b", "administratif"), (r"\badministrati\w+", "administratif"),
    (r"\breseau informatique( national)?( de l administration( publique)?)?\b", "resina"),
    (r"\bpostaux\b|\bpostales?\b|\bla poste( bf)?\b", "postal"), (r"\bproportion\b|\bpourcentage\b|\bpart\b", "taux"),
    (r"\bnombres\b|\bnbre\b|\beffectifs?\b", "nombre"), (r"\blineaire\b|\blongueur\b", "longueur"),
    (r"\bcybersecurite\b|\bsecurite des systemes d information\b|\bssi\b", "securite information"),
    (r"\btelephon\w+", "telephonie"), (r"\babonn\w+", "abonnement"), (r"\bdematerialis\w+", "dematerialise"),
    (r"\bsensibilis\w+", "sensibilise"), (r"\bkilometres?\b|\bkm\b", "km"),
]
SYNONYMES = [(re.compile(a), b) for a, b in SYNONYMES]
MOTS_VIDES = set("""a au aux avec ce ces d dans de des du en et l la le les leur leurs ou par pour qu que qui sa se ses son sur un une y
    evolution repartition situation etat total ensemble annee annees an par region regions selon type nature dont entre niveau
    burkina faso national nationale mtdpce ministere""".split())
# Livrables d'activité (rapports, sessions, ateliers…) : exclus du rapprochement avec les séries statistiques
LIVRABLE = re.compile(r"^(dispon\w*|existence|rapports?|pv|compte rendu|tdr)\b|^(nombre|taux) (de |d )?(rapports?|sessions?|ateliers?|rencontres?|reunions?|missions?|"
                      r"etudes?|pv|comptes? rendus?|tdr|documents?|textes?|sorties?|cadres? de concertation|participations?|voyages?|editions?|"
                      r"projets? de (decrets?|lois?|textes?)|avant projets?|seminaires?|capsules?|cartographies?|guides?|campagnes?|realisation)\b")
CLASSES_MESURE = [("TAUX", r"^(taux|ratio|indice)\b"), ("NOMBRE", r"^(nombre|longueur|capacite|volume|montant|trafic|parc)\b")]


# ============================================================================== NORMALISATION
def sans_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))

def normaliser(texte):
    """Minuscules, sans accents, sans années ni unités entre parenthèses, synonymes métier unifiés."""
    s = sans_accents(str(texte).lower().replace("œ", "oe"))
    s = re.sub(r"[’'`]", " ", s)
    s = re.sub(r"\((en |pour )[^)]*\)", " ", s)                              # (en milliers de FCFA), (pour 1000 km2)
    s = re.sub(r"\b(de|entre)\s+(19|20)\d\d\s+(a|et)(\s+(19|20)\d\d)?\b", " ", s)
    s = re.sub(r"\ben (19|20)\d\d\b|\b(19|20)\d\d\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    for motif, forme in SYNONYMES:
        s = motif.sub(forme, s)
    return re.sub(r"\s+", " ", s).strip()

def racine(mot):
    """Racinisation légère du français : pluriels et féminins."""
    if len(mot) > 4:
        for fin in ("ees", "es", "ee", "s", "x", "e"):
            if mot.endswith(fin) and len(mot) - len(fin) >= 3:
                return mot[: -len(fin)]
    return mot

def jetons(texte_normalise):
    return [racine(m) for m in texte_normalise.split() if m not in MOTS_VIDES and (len(m) > 1 or m.isdigit())]

def concepts(texte):
    """Concepts métier présents dans un libellé (sur la forme sans accents, avant synonymes)."""
    s = re.sub(r"[^a-z0-9]+", " ", sans_accents(str(texte).lower()).replace("’", " ")).strip()
    return {c for c, motif in LEXIQUE.items() if motif.search(s)}

def classe_mesure(texte_normalise):
    t = re.sub(r"^((le|la|les|l|un|une|d|de|du|des)\s+)+", "", texte_normalise)
    t = re.sub(r"^(augmentation|amelioration|evolution|accroissement|hausse|baisse|reduction)\s+(de la|de l|des|du|de|d)\s+", "", t)
    for nom, motif in CLASSES_MESURE:
        if re.search(motif, t):
            return nom
    return "AUTRE"

def variantes(ind):
    """Libellés à comparer pour un indicateur : libellé de référence, libellés sources, forme courte sans titre de tableau."""
    libs = [ind["libelle"]] + [l["libelle"] for l in ind.get("libelles_source", [])]
    out = []
    for l in libs:
        out.append(l)
        m = re.match(r"^(.{8,}?)\s\((.+)\)$", l)                # « libellé de ligne (titre du tableau) »
        if m and len(m.group(2).split()) >= 4:
            out.append(m.group(1))
    return list(dict.fromkeys(out))


# ============================================================================== TF-IDF
class Tfidf:
    def __init__(self, documents):
        """documents : liste de listes de jetons."""
        self.n = len(documents)
        df = collections.Counter(j for d in documents for j in set(d))
        self.idf = {j: math.log((1 + self.n) / (1 + c)) + 1 for j, c in df.items()}
        self.idf_defaut = math.log(1 + self.n) + 1

    def vecteur(self, jetons_):
        tf = collections.Counter(jetons_)
        v = {j: (1 + math.log(c)) * self.idf.get(j, self.idf_defaut) for j, c in tf.items()}
        norme = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {j: x / norme for j, x in v.items()}

def cosinus(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(j, 0.0) for j, x in a.items())

def score(profil_a, profil_b):
    """Score composite entre deux profils (cosinus maximal entre variantes + recouvrement des concepts métier)."""
    cos = max((cosinus(x, y) for x in profil_a["vecteurs"] for y in profil_b["vecteurs"]), default=0.0)
    ca, cb = profil_a["concepts"], profil_b["concepts"]
    communs = ca & cb
    jac = len(communs) / len(ca | cb) if (ca | cb) else 0.0
    return POIDS_COSINUS * cos + POIDS_METIER * jac, cos, communs

def profil(ind, tfidf):
    vs = variantes(ind)
    normes = [normaliser(v) for v in vs]
    return {"vecteurs": [tfidf.vecteur(jetons(n)) for n in normes if jetons(n)], "concepts": set().union(*[concepts(v) for v in vs]),
            "classe": classe_mesure(normes[0]), "norme": normes[0]}


# ============================================================================== 1. RAPPROCHEMENT
def est_planification(ind):
    return ind.get("niveau_planification_statut") == "DEDUIT"

def est_serie(ind):
    return ind.get("niveau_resultat") == "STATISTIQUE"

def rapprocher(indicateurs, seuil, max_liens):
    plan = [i for i in indicateurs if est_planification(i)]
    series = [i for i in indicateurs if est_serie(i)]
    tfidf = Tfidf([jetons(normaliser(v)) for i in indicateurs for v in variantes(i)])
    P = {i["id_unique"]: profil(i, tfidf) for i in plan + series}
    propositions, exclus = [], 0
    for p in plan:
        pp = P[p["id_unique"]]
        if LIVRABLE.search(pp["norme"]):
            exclus += 1
            continue
        deja = {l["id_unique"] for l in p.get("indicateurs_lies", [])}
        cands = []
        for s in series:
            if s["id_unique"] in deja:
                continue
            sc, cos, communs = score(pp, P[s["id_unique"]])
            forts = communs - CONCEPTS_FAIBLES
            # garde-fou : un lien exige un concept métier précis en commun, ou des libellés quasi identiques
            if sc >= seuil and ((forts and cos >= COSINUS_MIN) or cos >= 0.80):
                cands.append((sc, cos, communs, s))
        cands.sort(key=lambda c: (-c[0], c[3]["id_unique"]))
        for sc, cos, communs, s in cands[:max_liens]:
            meme_classe = pp["classe"] == P[s["id_unique"]]["classe"]
            relation = "IDENTIQUE" if sc >= SEUIL_IDENTIQUE and meme_classe else "PROCHE"
            propositions.append({"plan": p, "serie": s, "score": round(sc, 3), "cosinus": round(cos, 3), "mots_cles": sorted(communs),
                                 "relation": relation, "meme_classe": meme_classe})
    return propositions, tfidf, P, {"indicateurs_planification": len(plan), "series_statistiques": len(series), "livrables_exclus": exclus}

def appliquer_liens(indicateurs, propositions):
    for i in indicateurs:                                       # liens déjà présents : validés à la main
        for l in i.get("indicateurs_lies", []):
            l.setdefault("statut", "VALIDE")
    for pr in propositions:
        com = f"Lien proposé automatiquement (score {pr['score']:.2f} ; cosinus TF-IDF {pr['cosinus']:.2f} ; mots-clés : {', '.join(pr['mots_cles']) or 'aucun'})."
        if not pr["meme_classe"]:
            com += " Nature de mesure différente (taux / nombre)."
        com += " À valider."
        pr["plan"].setdefault("indicateurs_lies", []).append({
            "id_unique": pr["serie"]["id_unique"], "relation": pr["relation"], "statut": "DEDUIT", "score": pr["score"],
            "methode": "TFIDF_COSINUS+MOTS_CLES_METIER", "mots_cles": pr["mots_cles"], "commentaire": com})

def heriter_niveaux(indicateurs):
    par_id = {i["id_unique"]: i for i in indicateurs}
    n = 0
    meilleurs = {}                                              # série -> (rang du niveau, -score, indicateur de plan, lien)
    for p in indicateurs:
        if not est_planification(p):
            continue
        for l in p.get("indicateurs_lies", []):
            s = par_id.get(l["id_unique"])
            if s is None or s.get("niveau_planification_statut") == "DEDUIT":
                continue
            cle = (ORDRE_NIVEAUX.index(p["niveau_planification"]), 0 if l.get("statut") == "VALIDE" else 1, -l.get("score", 1.0), p["id_unique"])
            if s["id_unique"] not in meilleurs or cle < meilleurs[s["id_unique"]][0]:
                meilleurs[s["id_unique"]] = (cle, p, l)
    for sid, (_, p, l) in meilleurs.items():
        s = par_id[sid]
        avant = s.get("niveau_planification")
        detail = "lien validé" if l.get("statut") == "VALIDE" else f"lien déduit, score {l.get('score', 0):.2f}"
        s.update(niveau_planification=p["niveau_planification"], niveau_planification_statut="HERITE",
                 niveau_planification_base=f"Hérité de {p['id_unique']} ({detail}, relation {l['relation']}) ; {p.get('niveau_planification_base', '')}".rstrip(" ;"))
        if "niveau_planification" in s.get("metadonnees_manquantes", []):
            s["metadonnees_manquantes"].remove("niveau_planification")
        n += avant == M
    return n


# ============================================================================== 2. VALEURS DE RÉFÉRENCE DU PND
NUM = r"\d{1,3}(?:[   ]\d{3})+(?:,\d+)?|\d+(?:,\d+)?"
UNITES = {"%": "PT", "gbps": "GBPS", "mbps": "MBPS", "km": "KM", "fcfa": "XOF", "f cfa": "XOF", "go": "GO"}
U = r"(?:%|Gbps|Mbps|Kbps|km|F ?CFA|G[Oo]|T[Oo]|jours?|mois|CPU cores|milliards?|millions?)"
VAL = rf"(?:{NUM})\s?{U}?(?:\s?/\s?(?:{NUM})\s?{U}?)?"
# « de X en 2020 à Y en 2024 », « de X en 2024 à Y 2030 », « de X en 2024 à Y »
MOTIF_DATE = re.compile(rf"\bde\s+(?P<v1>{VAL})\s+en\s+(?P<a1>20\d\d)\s+à\s+(?P<v2>{VAL})(?:\s+(?:au moins\s+)?(?:en\s+)?(?P<a2>20\d\d))?(?=[\s;.,)]|$)")
# « de X à Y » sans année : daté seulement si la phrase (ou la précédente) fixe une période « entre 2020 et 2024 »
MOTIF_SANS_DATE = re.compile(rf"\bde\s+(?P<v1>{VAL})\s+à\s+(?P<v2>{VAL})(?P<suite>\s+pour\s+la\s+technologie\s+\w+)?(?=[\s;.,)]|$)")
MOTIF_PERIODE = re.compile(r"\bentre\s+(20\d\d)\s+et\s+(20\d\d)\b")
THEME_MTDPCE = re.compile(r"numérique|digital|RESINA|fibre optique|postal|postaux|internet|communications? électroniques?|large bande|bande passante|dématérialis|cyber|TIC\b", re.I)

def lire_valeur(brut):
    """'3 025' -> (3025, None, None) ; '50,4%' -> (50.4, 'PT', None) ; '80,3% / 66,8%' -> (None, None, texte)."""
    t = re.sub(r"\s+", " ", brut.replace(" ", " ").replace(" ", " ")).strip()
    m = re.fullmatch(rf"({NUM})\s?(%|[A-Za-zÀ-ÿ ]+)?", t)
    if not m or "/" in t:
        return None, None, t
    v = float(m.group(1).replace(" ", "").replace(",", "."))
    v = int(v) if v == int(v) and "," not in m.group(1) else v
    u = (m.group(2) or "").strip().lower()
    return v, UNITES.get(u), (None if u in UNITES or not u else t)

def phrases_pnd(chemin):
    """[(page, phrase)] du corps du texte (avant l'Annexe 1), pages traitant du champ du MTDPCE."""
    import pdfplumber
    out = []
    with pdfplumber.open(chemin) as pdf:
        pages = [(n, p.extract_text() or "") for n, p in enumerate(pdf.pages, start=1)]
    fin = next((n for n, t in pages if n > 40 and re.search(r"^\s*ANNEXES?\b|Annexe\s*1\s*:", t[:400], re.I | re.M)), len(pages) + 1)
    for n, t in pages:
        if n >= fin or not THEME_MTDPCE.search(t):
            continue
        t = re.sub(r"-\n(?=[a-zà-ÿ])", "", t)
        t = re.sub(r"\s*\n\s*", " ", t)
        for ph in re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý(])", t):
            if re.search(r"\d", ph) and re.search(r"20\d\d", ph):
                out.append((n, ph.strip()))
            elif re.search(r"\d", ph):
                out.append((n, ph.strip()))
    return out

def libelle_avant(phrase, debut):
    """Membre de phrase qui précède la valeur : coupé au dernier séparateur d'énumération."""
    avant = phrase[:debut]
    morceaux = re.split(r";|\(\s?[ivx]+\s?\)|:\s|\bet de\b(?=\s+\d)|,\s(?=l[ea’']|les\s|l’)|\bavec une?\b", avant)
    seg = morceaux[-1].strip()
    if len(seg.split()) < 3 and len(morceaux) > 1:
        seg = (morceaux[-2] + " " + seg).strip()
    # « … a permis de faire passer le taux de … » : le libellé suit le verbe
    verbes = list(re.finditer(r"\b(faisant passer|faire passer|faire évoluer|d[’']augmenter|augmenter|accro[iî]tre|porter|réduire|relever|maintenir)\b", seg))
    if verbes and len(seg[verbes[-1].end():].split()) >= 3:
        seg = seg[verbes[-1].end():].strip()
    # « le taux de … a connu une évolution significative en passant » : le libellé précède le verbe
    seg = re.split(r"\b(a connu|ont connu|est passée?|sont passée?s|s[’']est améliorée?|a évolué|ont évolué|en passant|passant)\b", seg)[0].strip(" ,") or seg
    return seg

def extraire_references(chemin_pnd, indicateurs, tfidf, annees):
    cibles_plan = [i for i in indicateurs if est_planification(i) and not LIVRABLE.search(normaliser(i["libelle"]))]
    cibles_stat = [i for i in indicateurs if est_serie(i)]
    profils = {i["id_unique"]: profil(i, tfidf) for i in cibles_plan + cibles_stat}
    est_pnd = lambda i: any(l["source"]["document_id"] == DOC_PND for l in i.get("libelles_source", []))

    def rattacher(libelle, phrase, unite_lue):
        """Meilleur indicateur, tous ministères confondus ; retenu seulement s'il relève du MTDPCE."""
        norme = normaliser(libelle)
        pl = {"vecteurs": [tfidf.vecteur(jetons(norme))], "concepts": concepts(libelle) or concepts(phrase)}
        classe = classe_mesure(norme)
        # palier 1 : indicateurs du PND lui-même (la phrase paraphrase son propre cadre de mesure) ; palier 2 : tous les autres
        for palier, cos_min in ((1, COSINUS_MIN), (2, COSINUS_MIN_REFERENCE)):
            meilleur = None
            for i in cibles_plan + cibles_stat:
                if (palier == 1) != est_pnd(i):
                    continue
                pi = profils[i["id_unique"]]
                sc, cos, communs = score(pl, pi)
                if cos < cos_min or not (communs - CONCEPTS_FAIBLES or cos >= 0.8):
                    continue
                if classe != "AUTRE" and pi["classe"] != "AUTRE" and classe != pi["classe"]:
                    continue                                                      # un nombre ne renseigne pas un taux
                if unite_lue and i.get("unite", M) not in (M, unite_lue):
                    continue                                                      # unité lue incompatible avec celle de l'indicateur
                sc += 0.01 if est_planification(i) else 0.0                       # à score égal : indicateur de plan avant série
                if meilleur is None or sc > meilleur[0]:
                    meilleur = (min(1.0, sc), i, cos, communs)
            if meilleur and meilleur[0] >= SEUIL_REFERENCE:
                return meilleur if meilleur[1]["id_unique"].startswith("BF_MTDPCE_") else None
        return None

    ajoutes, non_rattaches, vus = [], [], set()
    periode_prec = None
    for page, ph in phrases_pnd(chemin_pnd):
        trouvailles = []                                        # (début, libellé, année, valeur brute, qualificatif)
        periode = MOTIF_PERIODE.search(ph)
        periode = (int(periode.group(1)), int(periode.group(2))) if periode else None
        dates = [(int(m.group("a1")), int(m.group("a2")) if m.group("a2") else None) for m in MOTIF_DATE.finditer(ph)]
        pris = []
        for m in MOTIF_DATE.finditer(ph):
            lib = libelle_avant(ph, m.start())
            trouvailles.append((m.start(), lib, int(m.group("a1")), m.group("v1"), ""))
            if m.group("a2"):
                trouvailles.append((m.start(), lib, int(m.group("a2")), m.group("v2"), ""))
            pris.append((m.start(), m.end()))
        fin_prec, lib_prec = None, None
        ctx = periode or (dates[-1] if dates and dates[-1][1] else None) or (periode_prec if re.search(r"même période", ph) else None)
        for m in MOTIF_SANS_DATE.finditer(ph):
            if any(a <= m.start() < b for a, b in pris):
                continue
            lib = libelle_avant(ph, m.start())
            if fin_prec is not None and len(ph[fin_prec:m.start()].split()) <= 2:      # « … 3G et de 33,1% à 66,8% pour la technologie 4G »
                lib = lib_prec
            fin_prec, lib_prec = m.end(), lib
            qual = (m.group("suite") or "").strip()
            if ctx:
                trouvailles.append((m.start(), lib, ctx[0], m.group("v1"), qual))
                trouvailles.append((m.start(), lib, ctx[1], m.group("v2"), qual))
            elif THEME_MTDPCE.search(ph):
                non_rattaches.append({"page_pdf": page, "motif": "VALEUR_NON_DATEE", "libelle_detecte": lib, "valeur": f"{m.group('v1')} à {m.group('v2')}", "extrait": ph[:400]})
        if periode or (dates and dates[-1][1]):
            periode_prec = periode or dates[-1]
        dernier_lib = None
        for debut, lib, annee, brut, qual in sorted(trouvailles, key=lambda t: t[0]):
            if not (annees[0] <= annee <= annees[1]):
                continue
            if len(jetons(normaliser(lib))) < 2 and dernier_lib:               # « … et de 33,1% à 66,8% pour la technologie 4G »
                lib = dernier_lib
            dernier_lib = lib
            v, unite_lue, texte = lire_valeur(brut)
            r = rattacher(lib, ph, unite_lue)
            if not r:
                if THEME_MTDPCE.search(ph):
                    non_rattaches.append({"page_pdf": page, "motif": "AUCUN_INDICATEUR_PROCHE", "libelle_detecte": lib, "annee": annee, "valeur": brut.strip(), "extrait": ph[:400]})
                continue
            sc, ind, cos, communs = r
            cle = (ind["id_unique"], annee, brut.strip(), qual)
            if cle in vus:
                continue
            vus.add(cle)
            noeud = next((t["noeud_code"] for t in ind.get("tracabilite", []) if t["cadre_id"] == CADRE_PND), None)
            c = {"cadre_id": CADRE_PND, "noeud_code": noeud, "type_valeur": "REFERENCE", "annee": annee, "valeur": v if v is not None else M,
                 "unite": ind.get("unite", M), "source": {"document_id": DOC_PND, "localisation": f"Corps du texte, p. PDF {page}", "extrait": ph[:500]}}
            if v is None or qual or texte:
                c["valeur_texte"] = (texte or brut.strip()) + (f" ({qual})" if qual else "")
            existe = any(x["cadre_id"] == c["cadre_id"] and x["type_valeur"] == "REFERENCE" and x["annee"] == annee and x["valeur"] == c["valeur"]
                         and x.get("valeur_texte") == c.get("valeur_texte") for x in ind.get("cibles", []))
            if existe:
                continue
            # contrôles : même année, autre valeur de référence
            for x in ind.get("cibles", []):
                if x["type_valeur"] == "REFERENCE" and x["annee"] == annee and x["valeur"] != c["valeur"] and x["valeur"] != M and c["valeur"] != M and not qual:
                    ind.setdefault("controles_coherence", []).append({"niveau": "ALERTE", "message":
                        f"Référence {annee} : {c['valeur']} dans le corps du PND (p. PDF {page}) contre {x['valeur']} ({x['source']['document_id']}, {x['source']['localisation']})."})
            ind.setdefault("cibles", []).append(c)
            if unite_lue and ind.get("unite") == M:
                ind.update(unite=unite_lue, unite_statut="SOURCE_DIRECTE", unite_source={"document_id": DOC_PND, "localisation": f"Corps du texte, p. PDF {page}"})
                c["unite"] = unite_lue
            if "valeur_reference_ou_cible" in ind.get("metadonnees_manquantes", []) and c["valeur"] != M:
                pass                                            # d'autres cibles peuvent rester manquantes : on ne retire rien
            ajoutes.append({"id_unique": ind["id_unique"], "libelle": ind["libelle"], "annee": annee, "valeur": c["valeur"], "valeur_texte": c.get("valeur_texte", ""),
                            "page_pdf": page, "libelle_detecte": lib, "score_rattachement": round(sc, 3), "mots_cles": sorted(communs)})
    return ajoutes, non_rattaches

# ============================================================================== 2. CONSOLIDATION GLOBALE
def completer_references_pnd(ref, dossier_sources):
    """Ajoute aux indicateurs les valeurs de référence 2020-2024 écrites dans le corps du texte du PND."""
    inds = ref["indicateurs"]
    _, tfidf, _, _ = rapprocher(inds, SEUIL_LIEN, MAX_LIENS)          # seul le vocabulaire TF-IDF est utilisé : aucun lien n'est ajouté ici
    herites = heriter_niveaux(inds)                                  # une série hérite du niveau de l'indicateur de plan auquel elle est liée (liens validés)
    pnd = Path(dossier_sources) / FICHIER_PND
    if not pnd.exists():
        dire(f"PND : {FICHIER_PND} introuvable, aucune valeur de référence du corps du texte")
        refs, non_ratt = [], []
    else:
        refs, non_ratt = extraire_references(pnd, inds, tfidf, ANNEES_REFERENCE)
    ref["rapport_reconciliation"] = {"date": DATE_GENERATION, "script": "00_extraction_et_filtrage_mtdpce.py", "references_pnd": {"fichier": FICHIER_PND, "annees": list(ANNEES_REFERENCE), "ajoutees": len(refs), "detail": refs},
                                    "references_non_rattachees": non_ratt, "niveau_planification": {"herites_par_ce_script": herites}}
    dire(f"PND, corps du texte : {len(refs)} valeurs de référence ajoutées, {len(non_ratt)} non rattachées")
    return ref


def consolider(dossier_sources):
    """Étapes 1 et 2 : extraction de chaque source, fusion des doublons, identifiants. Renvoie le référentiel complet."""
    registre_ids = json.loads(FICHIER_REGISTRE.read_text(encoding="utf-8")) if FICHIER_REGISTRE.exists() else (dire("AVERTISSEMENT : registre_ids.json absent. Les identifiants sont réattribués et peuvent différer de ceux du référentiel publié.") or {})
    ref, registre = extraire(dossier_sources, registre_ids, DATE_GENERATION, VERSION_DONNEES)
    if registre != registre_ids:
        ecrire_json(registre, FICHIER_REGISTRE)
        dire("Registre des identifiants mis à jour :", len(registre) - len(registre_ids), "nouvelle(s) clé(s)")
    return completer_references_pnd(ref, dossier_sources)


# ============================================================================== 3. FILTRAGE DU PÉRIMÈTRE MTDPCE
# Règle 1 : tout indicateur de la programmation propre au MTDPCE (matrice du plan d'action, PTA 2025, PTA 2026) est retenu.
DOCUMENTS_PROPRES_MTDPCE = {"DOC_PAM_2026_2028", "DOC_PTA_2025", "DOC_PTA_2026"}
# Règle 1 bis : les politiques sectorielles (PS-ITCH, PS-CSM) couvrent plusieurs ministères (routes, transport, habitat, commerce,
# communication…). Un indicateur n'y est retenu que si sa structure responsable relève du MTDPCE, ou, quand la structure
# n'est pas lisible dans le document, si son libellé parle de TIC, de télécommunications ou de postes.
DOCUMENTS_POLITIQUES_SECTORIELLES = {"DOC_PS_ITCH", "DOC_PS_CSM"}
# (tables STRUCTURES_MTDPCE et THEME_MTDPCE_PLAN : en tête de la section 1, elles servent aussi à former les identifiants)
# Règle 2 : dans le PND, sont retenus les indicateurs du programme 4.6 (effets EA 4.6.1 infrastructures de communications
# électroniques, EA 4.6.2 services numériques, EA 4.6.3 services postaux) et ceux dont le ministère responsable est le MTDPCE.
DOCUMENT_PND = "DOC_PND_2026_2030"
PREFIXES_EFFETS_PND_MTDPCE = ("PND.EA4.6", "PND.PR4.6")
AGENCE_MTDPCE = "MTDPCE"
# Règle 3 : dans les Annuaires et Tableaux de bord, un tableau est écarté s'il relève du contexte général (démographie,
# économie générale, éducation, énergie) et qu'aucun de ses libellés ne parle de TIC, de postes ou d'économie numérique.
DOCUMENTS_STATISTIQUES = {"DOC_ANNUAIRE_2022", "DOC_ANNUAIRE_2023", "DOC_TDB_2022", "DOC_TDB_2023"}
THEME_MTDPCE_STAT = re.compile(
    r"num[ée]rique|digital|\bTIC\b|t[ée]l[ée]phon|t[ée]l[ée]com|communications? [ée]lectroniques?|internet|haut d[ée]bit|large bande|bande passante|fibre|RESINA"
    r"|ordinateur|mobile|\bSMS\b|abonn|post(e|es|al|aux|ale|ales)\b|courrier|colis|monnaie [ée]lectronique|cyber|s[ée]curit[ée] des syst[èe]mes"
    r"|donn[ée]es [àa] caract[èe]re personnel|nom(s)? de domaine|technologies", re.I)
CONTEXTE_GENERAL = re.compile(
    r"population|d[ée]mograph|\bPIB\b|produit int[ée]rieur brut|alphab[ée]tisation|scolarisation|[ée]lectrification|[ée]lectricit[ée]|[ée]nerg", re.I)
# Signalement (sans effet sur le tri) : indicateur écarté dont le libellé touche pourtant au numérique.
THEME_A_VERIFIER = re.compile(r"num[ée]rique|digital|en ligne|d[ée]mat[ée]rialis|[ée]lectronique|internet|\bTIC\b|t[ée]l[ée]phon|postal|postaux|cyber", re.I)


def _documents(ind):
    return {l["source"]["document_id"] for l in ind.get("libelles_source", [])} | {c["source"]["document_id"] for c in ind.get("cibles", [])} \
        | {s["source"]["document_id"] for s in ind.get("series", [])}


def _tableau(ind):
    """(document, numéro de tableau) du premier libellé source d'une série statistique."""
    src = ind["libelles_source"][0]["source"]
    m = re.match(r"Tableau ([\d.]+)", src["localisation"])
    return src["document_id"], (m.group(1) if m else src["localisation"])


def _textes(ind):
    return " ".join([ind["libelle"]] + [l["libelle"] for l in ind.get("libelles_source", [])])


def classer_indicateurs(ref):
    """Applique les trois règles. Renvoie {id_unique: (retenu, règle, motif)}."""
    libelle_noeud = {n["code"]: n["libelle"] for c in ref["cadres_strategiques"] for n in c["noeuds"]}
    # règle 3, par tableau : thème MTDPCE présent dans au moins un libellé du tableau
    theme_tableau = collections.defaultdict(bool)
    for i in ref["indicateurs"]:
        if _documents(i) <= DOCUMENTS_STATISTIQUES:
            theme_tableau[_tableau(i)] |= bool(THEME_MTDPCE_STAT.search(_textes(i)))
    decisions = {}
    for i in ref["indicateurs"]:
        docs, agence = _documents(i), i["id_unique"].split("_")[1]
        propres = sorted(docs & DOCUMENTS_PROPRES_MTDPCE)
        ps = sorted(docs & DOCUMENTS_POLITIQUES_SECTORIELLES)
        structure = i.get("structure_responsable") or M
        if propres:
            decisions[i["id_unique"]] = (True, "PROGRAMMATION_MTDPCE", "Présent dans " + ", ".join(propres))
        elif ps and (agence == AGENCE_MTDPCE or STRUCTURES_MTDPCE.search(structure)):
            decisions[i["id_unique"]] = (True, "POLITIQUE_SECTORIELLE_STRUCTURE_MTDPCE", f"{', '.join(ps)} ; structure responsable : {structure if structure != M else 'MTDPCE'}")
        elif ps and agence == AGENCE_ILLISIBLE and structure == M and THEME_MTDPCE_PLAN.search(i["libelle"]):
            decisions[i["id_unique"]] = (True, "POLITIQUE_SECTORIELLE_THEME_MTDPCE", f"{', '.join(ps)} ; structure responsable illisible, libellé du domaine TIC, télécommunications ou postes")
        elif ps and DOCUMENT_PND not in docs:
            decisions[i["id_unique"]] = (False, "POLITIQUE_SECTORIELLE_AUTRE_STRUCTURE", f"{', '.join(ps)} ; structure responsable : {structure}")
        elif DOCUMENT_PND in docs:
            effets = [t["noeud_code"] for t in i.get("tracabilite", []) if t["cadre_id"] == "PND_2026_2030"]
            dans_46 = [e for e in effets if e.startswith(PREFIXES_EFFETS_PND_MTDPCE)]
            if dans_46:
                decisions[i["id_unique"]] = (True, "PND_PROGRAMME_4_6", libelle_noeud.get(dans_46[0], dans_46[0]))
            elif agence == AGENCE_MTDPCE:
                decisions[i["id_unique"]] = (True, "PND_MINISTERE_RESPONSABLE_MTDPCE", "Ministère responsable : MTDPCE ; " + (libelle_noeud.get(effets[0], "") if effets else ""))
            else:
                decisions[i["id_unique"]] = (False, "PND_HORS_RUBRIQUE", f"Ministère responsable : {agence} ; " + (libelle_noeud.get(effets[0], effets[0]) if effets else "effet non lu"))
        elif docs & DOCUMENTS_STATISTIQUES:
            tab = _tableau(i)
            if not theme_tableau[tab] and CONTEXTE_GENERAL.search(_textes(i)):
                decisions[i["id_unique"]] = (False, "STATISTIQUE_CONTEXTE_GENERAL", f"{tab[0]}, tableau {tab[1]} : contexte général, sans libellé TIC, postes ou économie numérique")
            else:
                decisions[i["id_unique"]] = (True, "STATISTIQUE_RUBRIQUE_MTDPCE", f"{tab[0]}, tableau {tab[1]}")
        else:
            decisions[i["id_unique"]] = (False, "SOURCE_NON_CLASSEE", "Documents : " + ", ".join(sorted(docs)))
    return decisions


def filtrer_mtdpce(ref):
    """Étape 3 : renvoie (référentiel MTDPCE, lignes des indicateurs écartés, bilan par règle)."""
    decisions = classer_indicateurs(ref)
    retenus = {k for k, d in decisions.items() if d[0]}
    mtd = json.loads(json.dumps(ref))                                # copie indépendante
    ecartes = []
    for i in ref["indicateurs"]:
        ok, regle, motif = decisions[i["id_unique"]]
        if not ok:
            src = i["libelles_source"][0]["source"]
            ecartes.append({"id_unique": i["id_unique"], "libelle": i["libelle"], "agence": i["id_unique"].split("_")[1], "domaine": i["domaine"],
                            "niveau_resultat": i["niveau_resultat"], "documents": " | ".join(sorted(_documents(i))), "localisation": src["localisation"],
                            "regle": regle, "motif": motif, "nb_cibles": len(i.get("cibles", [])),
                            "nb_observations": sum(len(s["observations"]) for s in i.get("series", [])),
                            "a_verifier": "OUI : libellé lié au numérique" if THEME_A_VERIFIER.search(i["libelle"]) else ""})
    mtd["indicateurs"] = [i for i in mtd["indicateurs"] if i["id_unique"] in retenus]
    for i in mtd["indicateurs"]:                                     # liens vers un indicateur écarté : retirés
        if "indicateurs_lies" in i:
            i["indicateurs_lies"] = [l for l in i["indicateurs_lies"] if l["id_unique"] in retenus]
            if not i["indicateurs_lies"]: i.pop("indicateurs_lies")
    # cadres : ne restent que les nœuds utilisés par un indicateur retenu, leurs ascendants, les nœuds alignés et les cadres propres au MTDPCE
    parent = {n["code"]: n.get("parent") for c in mtd["cadres_strategiques"] for n in c["noeuds"]}
    gardes = {n["code"] for c in mtd["cadres_strategiques"] if c["document_id"] in DOCUMENTS_PROPRES_MTDPCE for n in c["noeuds"]}   # PAM et PTA en entier
    gardes |= {t["noeud_code"] for i in mtd["indicateurs"] for t in i.get("tracabilite", [])}
    gardes |= {c["noeud_code"] for i in mtd["indicateurs"] for c in i.get("cibles", []) if c.get("noeud_code") in parent}
    while True:
        plus = {parent[c] for c in gardes if parent.get(c)} | {a["noeud_cible"] for a in mtd["alignements"] if a["noeud_source"] in gardes}
        if plus <= gardes: break
        gardes |= plus
    for c in mtd["cadres_strategiques"]:
        c["noeuds"] = [n for n in c["noeuds"] if n["code"] in gardes]
    mtd["cadres_strategiques"] = [c for c in mtd["cadres_strategiques"] if c["noeuds"]]
    mtd["alignements"] = [a for a in mtd["alignements"] if a["noeud_source"] in gardes and a["noeud_cible"] in gardes]
    mtd["referentiel"]["id"] = "BF_RNI_MTDPCE"
    mtd["referentiel"]["conventions"]["perimetre"] = (
        "Périmètre MTDPCE : (1) tout indicateur de la matrice du plan d'action et des PTA 2025 et 2026 ; dans la PS-ITCH et la PS-CSM, les indicateurs dont la structure responsable relève du MTDPCE ; "
        "(2) dans le PND, les indicateurs du programme 4.6 et ceux dont le ministère responsable est le MTDPCE ; "
        "(3) dans les Annuaires et Tableaux de bord, tous les tableaux sauf ceux de contexte général (démographie, économie générale, éducation, énergie). "
        "Les indicateurs écartés restent dans 01_tous_indicateurs_consolides.json.")
    if "rapport_reconciliation" in mtd:                              # ne garder que les références rattachées à un indicateur retenu
        rp = mtd["rapport_reconciliation"]["references_pnd"]
        rp["detail"] = [d for d in rp["detail"] if d["id_unique"] in retenus]
        rp["ajoutees"] = len(rp["detail"])
    regles = collections.Counter((d[1], d[0]) for d in decisions.values())
    bilan = [{"regle": r, "decision": "RETENU" if ok else "ECARTE", "indicateurs": n} for (r, ok), n in sorted(regles.items(), key=lambda x: (not x[0][1], x[0][0]))]
    return mtd, ecartes, bilan


# ============================================================================== 4. CONTRÔLES ET EXPORTS
def controler(ref, schema):
    """Validation contre le schéma JSON et contrôles d'intégrité. Renvoie la liste des anomalies (vide = conforme)."""
    import jsonschema
    anomalies = []
    validateur = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    for e in sorted(validateur.iter_errors(ref), key=lambda e: list(map(str, e.path)))[:50]:
        anomalies.append("schéma : " + "/".join(str(x) for x in e.path) + " : " + e.message[:160])
    ids = [i["id_unique"] for i in ref["indicateurs"]]
    if len(ids) != len(set(ids)):
        anomalies.append("identifiants en double")
    noeuds = {n["code"] for c in ref["cadres_strategiques"] for n in c["noeuds"]}
    if any(t["noeud_code"] not in noeuds for i in ref["indicateurs"] for t in i["tracabilite"]):
        anomalies.append("nœud de traçabilité inconnu")
    connus = set(ids)
    if any(l["id_unique"] not in connus for i in ref["indicateurs"] for l in i.get("indicateurs_lies", [])):
        anomalies.append("lien vers un indicateur absent")
    return anomalies


def ecrire_json(objet, chemin):
    Path(chemin).write_text(json.dumps(objet, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def exporter_excel(REFERENTIEL, chemin):
    """Classeur de lecture : une feuille par objet du référentiel."""
    import openpyxl
    import pandas as pd
    NOEUDS = {n["code"]: {**n, "_cadre": c["id"]} for c in REFERENTIEL["cadres_strategiques"] for n in c["noeuds"]}
    PAR_ID = {i["id_unique"]: i for i in REFERENTIEL["indicateurs"]}
    def des(d):
        return d["statut"] if d["statut"] != "DISPONIBLE" else "DISPONIBLE : " + ", ".join(d["niveaux"])
    def srcs(r):
        return f"{r['document_id']} — {r['localisation']}" if r else M
    L_ind, L_cib, L_obs, L_tra, L_con, L_ale, L_lib, L_lie, L_odd = [], [], [], [], [], [], [], [], []
    for i in REFERENTIEL["indicateurs"]:
        k = i["id_unique"]
        pnd = [t for t in i["tracabilite"] if t["cadre_id"] == "PND_2026_2030"]
        L_ind.append({"ID_Unique": k, "Libellé": i["libelle"], "Domaine": i["domaine"], "Niveau": i["niveau_resultat"],
                      "Niveau_planification": i["niveau_planification"], "Niveau_planification_statut": i["niveau_planification_statut"], "Niveau_planification_base": i["niveau_planification_base"],
                      "Définition": i["definition"], "Définition_statut": i["definition_statut"], "Formule_Math": i["formule_math"],
                      "Unité": i["unite"], "Unité_statut": i["unite_statut"], "Multiplicateur_10^": i["unit_mult"],
                      "Cibles_ODD": " | ".join(sorted({o["cible_odd"] for o in i.get("correspondance_odd", [])})),
                      "Périodicité": i["periodicite"], "Périodicité_statut": i["periodicite_statut"],
                      "Désagrégation_Géo": des(i["desagregation"]["geo"]), "Désagrégation_Genre": des(i["desagregation"]["genre"]), "Désagrégation_Âge": des(i["desagregation"]["age"]),
                      "Source_Officielle": i["source_officielle"], "Structure_responsable": i["structure_responsable"],
                      "Documents": " | ".join(sorted({l["source"]["document_id"] for l in i["libelles_source"]})),
                      "Effet_PND": " | ".join(t["noeud_code"] for t in pnd) or M, "lien_pnd_deduit": any(t["lien_pnd_deduit"] for t in pnd) if pnd else "",
                      "Nb_cibles": len(i["cibles"]), "Nb_observations": sum(len(s["observations"]) for s in i["series"]),
                      "Nb_conflits": len(i["historique_conflits"]), "Métadonnées_manquantes": " | ".join(i["metadonnees_manquantes"]) or "aucune"})
        for l in i["libelles_source"]:
            L_lib.append({"ID_Unique": k, "Libellé_source": l["libelle"], "Document": l["source"]["document_id"], "Localisation": l["source"]["localisation"]})
        for c in i["cibles"]:
            L_cib.append({"ID_Unique": k, "Cadre": c["cadre_id"], "Nœud": c["noeud_code"], "Type": c["type_valeur"], "Année": c["annee"], "Valeur": c["valeur"],
                          "Valeur_texte": c.get("valeur_texte", ""), "Unité": c["unite"], "Source": srcs(c["source"])})
        for s in i["series"]:
            for o in s["observations"]:
                L_obs.append({"DATAFLOW": "BF_MTDPCE:DF_RNI(1.1)", "FREQ": s["freq"], "REF_AREA": o["REF_AREA"], "INDICATOR": k, "SERIES": s["serie_code"], "SEX": o["SEX"], "AGE": o["AGE"],
                              "VENTILATION": o["VENTILATION"], "TIME_PERIOD": o["TIME_PERIOD"], "OBS_VALUE": o["OBS_VALUE"], "UNIT_MEASURE": s["unite"], "UNIT_MULT": s["unit_mult"],
                              "OBS_STATUS": o["OBS_STATUS"], "NIVEAU_PLANIFICATION": i["niveau_planification"], "SOURCE_DETAIL": srcs(s["source"]), "COMMENT_OBS": o.get("COMMENT_OBS", "")})
        for t in i["tracabilite"]:
            L_tra.append({"ID_Unique": k, "Cadre": t["cadre_id"], "Nœud": t["noeud_code"], "Libellé_nœud": NOEUDS[t["noeud_code"]]["libelle"], "Type_lien": t["type_lien"],
                          "lien_pnd_deduit": t["lien_pnd_deduit"], "Commentaire": t.get("commentaire", "")})
        for h in i["historique_conflits"]:
            L_con.append({"ID_Unique": k, "Libellé": i["libelle"], "Champ": h["champ"], "Clé": h["cle"], "Valeur_retenue": h["valeur_retenue"], "Source_retenue": srcs(h["source_retenue"]),
                          "Valeur_écartée": h["valeur_ecartee"], "Source_écartée": srcs(h["source_ecartee"]), "Règle": h["regle"]})
        for a in i["controles_coherence"]:
            L_ale.append({"ID_Unique": k, "Niveau": a["niveau"], "Message": a["message"]})
        for o in i.get("correspondance_odd", []):
            L_odd.append({"ID_Unique": k, "Libellé": i["libelle"], "Cible_ODD": o["cible_odd"], "Indicateur_ODD": o.get("indicateur_odd", ""), "Intitulé_ODD": o.get("libelle_odd", ""),
                          "Via": o.get("via", ""), "Statut": o["statut"], "Base": o["base"], "Source": srcs(o["source"]) if o.get("source") else ""})
        for l in i.get("indicateurs_lies", []):
            L_lie.append({"ID_Unique": k, "Libellé": i["libelle"], "ID_lié": l["id_unique"], "Libellé_lié": PAR_ID[l["id_unique"]]["libelle"], "Relation": l["relation"], "Statut": l.get("statut", ""), "Score": l.get("score", ""), "Commentaire": l.get("commentaire", "")})
    feuilles = {
        "indicateurs": L_ind, "cibles": L_cib, "observations": L_obs, "tracabilite": L_tra, "historique_conflits": L_con, "alertes": L_ale,
        "indicateurs_lies": L_lie, "correspondance_odd": L_odd, "libelles_source": L_lib,
        "listes_de_codes": [{"Concept": l["concept"], "Rôle": l["role"], "Code": c["code"], "Libellé": c["libelle"], "Liste_officielle": l["liste_officielle"]["id"],
                             "Agence": l["liste_officielle"]["agence"], "Version": l["liste_officielle"]["version"], "Code_officiel": c["code_officiel"] or "",
                             "Statut": c["statut"], "Utilisé": c["utilise"], "Note": c.get("note", "")} for l in REFERENTIEL.get("listes_de_codes", []) for c in l["codes"]],
        "noeuds": [{"Cadre": n["_cadre"], "Code": n["code"], "Niveau": n["niveau"], "Libellé": n["libelle"], "Parent": n["parent"], "Objectif": n.get("objectif", ""),
                    "Résultat_attendu": n.get("resultat_attendu", ""), "Attributs": json.dumps(n.get("attributs", {}), ensure_ascii=False), "Source": srcs(n.get("source"))} for n in NOEUDS.values()],
        "alignements": [{"Nœud_source": a["noeud_source"], "Nœud_cible": a["noeud_cible"], "Type_lien": a["type_lien"], "lien_pnd_deduit": a["lien_pnd_deduit"], "Base": a["base"], "Source": srcs(a["source"])} for a in REFERENTIEL["alignements"]],
        "glossaire": [{"Concept": g["concept"], "Définition": g["definition"], "Source": srcs(g["source"])} for g in REFERENTIEL.get("glossaire", [])],
        "documents": REFERENTIEL["documents_source"],
        "rapport_extraction": REFERENTIEL.get("rapport_extraction", []),
    }
    ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
    with pd.ExcelWriter(chemin, engine="openpyxl") as xl:
        for nom, lignes in feuilles.items():
            df = pd.DataFrame(lignes)
            for c in df.columns:
                if df[c].dtype == object:
                    df[c] = df[c].map(lambda v: ILLEGAL.sub(" ", v)[:32000] if isinstance(v, str) else (" | ".join(map(str, v)) if isinstance(v, list) else v))
            df.to_excel(xl, sheet_name=nom, index=False)
            ws = xl.sheets[nom]
            ws.freeze_panes = "B2" if nom == "indicateurs" else "A2"
            ws.auto_filter.ref = ws.dimensions
            for j, c in enumerate(df.columns, start=1):
                larg = min(60, max(12, int(df[c].astype(str).str.len().quantile(0.9)) + 2)) if len(df) else 14
                ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = larg

def ajouter_feuilles_controle(chemin, ecartes, bilan, total, retenus):
    """Ajoute au classeur MTDPCE les feuilles « controle_ecartes » et « bilan_filtrage »."""
    import openpyxl
    wb = openpyxl.load_workbook(chemin)
    ws = wb.create_sheet("controle_ecartes")
    colonnes = ["id_unique", "libelle", "agence", "domaine", "niveau_resultat", "documents", "localisation", "regle", "motif", "nb_cibles", "nb_observations", "a_verifier"]
    ws.append(colonnes)
    for e in sorted(ecartes, key=lambda e: (e["a_verifier"] == "", e["regle"], e["id_unique"])):
        ws.append([e[c] for c in colonnes])
    ws.freeze_panes, ws.auto_filter.ref = "C2", ws.dimensions
    for j, larg in enumerate([24, 70, 12, 10, 16, 28, 34, 30, 70, 10, 14, 30], start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = larg
    wb2 = wb.create_sheet("bilan_filtrage")
    wb2.append(["mesure", "valeur"])
    for ligne in [("Total extrait (01_tous_indicateurs_consolides)", total), ("Retenu MTDPCE (02_referentiel_mtdpce)", retenus), ("Écarté hors périmètre", len(ecartes))]:
        wb2.append(list(ligne))
    wb2.append([]); wb2.append(["regle", "decision", "indicateurs"])
    for b in bilan:
        wb2.append([b["regle"], b["decision"], b["indicateurs"]])
    wb2.column_dimensions["A"].width, wb2.column_dimensions["B"].width = 50, 14
    wb.save(chemin)


# ============================================================================== PROGRAMME PRINCIPAL
def main():
    ap = argparse.ArgumentParser(description="Extraction des indicateurs, consolidation, filtrage du périmètre MTDPCE.")
    ap.add_argument("--sources", default=None, help="dossier des fichiers sources (défaut : recherche automatique)")
    a = ap.parse_args()
    if os.environ.get("PYTHONHASHSEED") != "0":            # même ordre de parcours d'une exécution à l'autre : résultats stables
        import subprocess
        return subprocess.call([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]], env=dict(os.environ, PYTHONHASHSEED="0"))
    for flux in (sys.stdout, sys.stderr):                  # console Windows : accents sans erreur d'encodage
        try:
            flux.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[logging.StreamHandler(sys.stdout)])
    for nom in ("pdfminer", "pdfplumber"):
        logging.getLogger(nom).setLevel(logging.ERROR)
    if not FICHIER_SCHEMA.exists():
        sys.exit(f"ERREUR : {FICHIER_SCHEMA.name} doit se trouver à côté du script.")
    schema = json.loads(FICHIER_SCHEMA.read_text(encoding="utf-8"))
    sources = trouver_sources(a.sources)

    dire("=== ÉTAPE 1 — Extraction exhaustive par fichier source")
    tous = consolider(sources)

    dire("\n=== ÉTAPE 2 — Consolidation globale")
    anomalies_tous = controler(tous, schema)
    ecrire_json(tous, SORTIE_TOUS.with_suffix(".json"))
    exporter_excel(tous, SORTIE_TOUS.with_suffix(".xlsx"))
    par_doc = collections.Counter(d for i in tous["indicateurs"] for d in _documents(i))
    for d, n in sorted(par_doc.items()):
        dire(f"  {d:<20}{n:>5} indicateurs")
    dire(f"  {'TOTAL (sans doublon)':<20}{len(tous['indicateurs']):>5} indicateurs |", "schéma :", "conforme" if not anomalies_tous else f"{len(anomalies_tous)} anomalie(s)")
    dire("  Fichiers :", SORTIE_TOUS.with_suffix(".json").name, "et", SORTIE_TOUS.with_suffix(".xlsx").name)

    dire("\n=== ÉTAPE 3 — Filtrage strict du périmètre MTDPCE")
    mtd, ecartes, bilan = filtrer_mtdpce(tous)
    anomalies = controler(mtd, schema)
    ecrire_json(mtd, SORTIE_MTDPCE.with_suffix(".json"))
    exporter_excel(mtd, SORTIE_MTDPCE.with_suffix(".xlsx"))
    ajouter_feuilles_controle(SORTIE_MTDPCE.with_suffix(".xlsx"), ecartes, bilan, len(tous["indicateurs"]), len(mtd["indicateurs"]))
    for b in bilan:
        dire(f"  {b['decision']:<8}{b['regle']:<36}{b['indicateurs']:>5}")
    for x in anomalies_tous[:10] + anomalies[:10]:
        dire("  ANOMALIE :", x)
    dire("  Schéma 02_referentiel_mtdpce.json :", "conforme" if not anomalies else f"{len(anomalies)} anomalie(s)")
    dire("  Fichiers :", SORTIE_MTDPCE.with_suffix(".json").name, "et", SORTIE_MTDPCE.with_suffix(".xlsx").name, "(feuilles controle_ecartes et bilan_filtrage)")

    if OBS_ECARTEES:                                        # valeurs dérivées non reprises comme observations
        with open(SORTIE_OBS_ECARTEES, "w", newline="", encoding="utf-8-sig") as fcsv:
            w = csv.DictWriter(fcsv, fieldnames=list(OBS_ECARTEES[0]), delimiter=";")
            w.writeheader(); w.writerows(OBS_ECARTEES)
        dire(f"  {len(OBS_ECARTEES)} valeurs dérivées (variation, pourcentage, TAMA, taux de réalisation, écart) écartées des séries :", SORTIE_OBS_ECARTEES.name)

    total, retenu = len(tous["indicateurs"]), len(mtd["indicateurs"])
    dire("\n" + "=" * 78)
    dire(f"BILAN : [{total} extraits] -> [{retenu} retenus MTDPCE] -> [{len(ecartes)} écartés hors périmètre]")
    dire("=" * 78)
    return 1 if anomalies or anomalies_tous else 0


if __name__ == "__main__":
    sys.exit(main())
