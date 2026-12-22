#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
02_api_referentiel.py — API de lecture du Référentiel national d'indicateurs (FastAPI + psycopg2).

Prérequis :
  - base referentiel_national chargée (03_referentiel_postgresql.sql puis 01_charger_postgres.py) ;
  - pip install fastapi uvicorn psycopg2-binary
  - mot de passe PostgreSQL dans le fichier .env voisin du script : PGPASSWORD=...  (modèle : env.exemple ;
    PGHOST, PGPORT, PGDATABASE, PGUSER facultatifs). Aucun mot de passe dans le code.

Lancement : python 02_api_referentiel.py
  API           : http://127.0.0.1:8000
  Documentation : http://127.0.0.1:8000/docs      (Swagger UI)
  Schéma outils : http://127.0.0.1:8000/openapi.json  (à fournir à l'agent IA)

Endpoints (lecture des tables et vues du schéma rni ; deux écritures : PATCH /gouvernance/liens et PATCH /gouvernance/dedoublonnage) :
  GET /indicateurs               recherche multicritère
  GET /indicateurs/{id_unique}   fiche complète
  GET /sdmx/data/{id_unique}     observations au format SDMX-JSON 2.0.0 (message de données)
  GET /sdmx/export.csv           toutes les observations au format SDMX-CSV (vue v_sdmx_observation), en téléchargement
  GET /gouvernance/liens         liens proposés entre indicateurs de plan et séries, avec leur décision
  PATCH /gouvernance/liens       valider, rejeter ou remettre à l'étude un lien proposé (base + reconciliation_decisions.csv)
  PATCH /gouvernance/dedoublonnage   décider d'une paire d'indicateurs proches : FUSIONNER, DISTINCT ou A_REVOIR (10_dedoublonnage_decisions.csv)
  GET /gouvernance/audit         alertes de cohérence et métadonnées [MANQUANT] par domaine
  GET /gouvernance/execution     dernière observation rapportée à la cible, par ancrage (liens validés)
  GET /organisations             institutions et historique de leurs sigles

Correspondance : « agence » n'est pas une colonne du modèle ; c'est le 2e segment de id_unique
(BF_<AGENCE>_<DOMAINE>_<NNN>, ex. MTDPCE), calculé par split_part(id_unique, '_', 2).
"""
import csv, outils_csv
import io
import os
import pathlib
import re
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional, Union

import psycopg2
import psycopg2.extras
import psycopg2.pool
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

# ----------------------------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------------------------
def _lire_env(fichier=None):
    """Charge le fichier .env voisin du script (lignes CLE=valeur). Une variable d'environnement déjà définie prime."""
    fichier = fichier or pathlib.Path(__file__).resolve().with_name(".env")
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8-sig").splitlines():
            cle, egal, val = ligne.strip().partition("=")
            if egal and cle.strip() and not cle.startswith("#"):
                os.environ.setdefault(cle.strip(), val.strip().strip('"').strip("'"))


_lire_env()
MOT_DE_PASSE = os.environ.get("PGPASSWORD", "")        # jamais dans le code : fichier .env (modèle : env.exemple)
HOTE = os.environ.get("PGHOST", "localhost")
PORT = int(os.environ.get("PGPORT", "5432"))
BASE = os.environ.get("PGDATABASE", "referentiel_national")
UTILISATEUR = os.environ.get("PGUSER", "postgres")
SCHEMA = "rni"

API_HOTE = "127.0.0.1"
API_PORT = 8000

MANQUANT = "[MANQUANT]"
DATAFLOW = "BF_MTDPCE:DF_RNI(1.0)"
SDMX_JSON_SCHEMA = "https://json.sdmx.org/2.0.0/sdmx-json-data-schema.json"
MOTIF_ID = r"^BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}$"
MOTIF_CODE_SDMX = re.compile(r"[A-Za-z0-9_@$-]+")
FICHIER_FICHES_INTERNATIONALES = "11_fiches_internationales.csv"   # fiches des indicateurs internationaux (ODD), table éditable
_FICHES_INTERNATIONALES = {"date": None, "fiches": {}}


def fiches_internationales():
    """{code de l'indicateur international: ligne de 11_fiches_internationales.csv}. Le fichier est relu quand il change ;
    absent, la correspondance garde seulement l'intitulé enregistré en base."""
    fichier = pathlib.Path(__file__).resolve().with_name(FICHIER_FICHES_INTERNATIONALES)
    try:
        date = fichier.stat().st_mtime
    except OSError:
        return {}
    if date != _FICHES_INTERNATIONALES["date"]:
        with outils_csv.ouvrir_csv(fichier, strict=False) as f:
            lignes = {l["code"].strip(): {k: (v or "").strip() for k, v in l.items() if k} for l in csv.DictReader(f, delimiter=";")}
        _FICHES_INTERNATIONALES.update(date=date, fiches=lignes)
    return _FICHES_INTERNATIONALES["fiches"]


def fiche_internationale(code, libelle_base=None, statut=None, base=None):
    """Fiche internationale d'un indicateur : dénomination, définition, formule et unité du référentiel international.
    Un champ absent de la table vaut None : l'affichage garde alors la valeur nationale."""
    if not code:
        return None
    f = fiches_internationales().get(code, {})
    return {
        "code": code, "referentiel": f.get("referentiel") or "ODD", "cible": f.get("cible") or None,
        "libelle": f.get("libelle_fr") or f.get("libelle_en") or libelle_base or MANQUANT,
        "libelle_original": f.get("libelle_en") or libelle_base, "definition": f.get("definition_fr") or None,
        "definition_originale": f.get("definition_en") or None, "formule_math": f.get("formule_fr") or None,
        "formule_originale": f.get("formule_en") or None, "unit_measure": f.get("unit_measure") or None,
        "unite_libelle": f.get("unite_libelle") or None, "organisme_responsable": f.get("organisme_responsable") or None,
        "fournisseur_donnees": f.get("fournisseur_donnees") or None,
        "series": [x.strip() for x in (f.get("series_onu") or "").split("|") if x.strip()],
        "categorie": f.get("categorie") or None, "metadonnees_maj": f.get("metadonnees_maj") or None,
        "source_url": f.get("source_url") or None, "source_libelle_url": f.get("source_libelle_url") or None,
        "consulte_le": f.get("consulte_le") or None, "note": f.get("note") or None,
        "statut_correspondance": statut, "base_correspondance": base}

# ----------------------------------------------------------------------------------------
# ACCÈS À LA BASE (pool psycopg2, sessions en lecture seule)
# ----------------------------------------------------------------------------------------
_pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None


def _obtenir_pool():
    global _pool
    if _pool is None:
        # 40 connexions au plus = taille du pool de threads de FastAPI (pas d'épuisement sous appels parallèles)
        _pool = psycopg2.pool.ThreadedConnectionPool(
            1, 40, host=HOTE, port=PORT, dbname=BASE, user=UTILISATEUR, password=MOT_DE_PASSE,
            connect_timeout=10, options=f"-c search_path={SCHEMA},public -c default_transaction_read_only=on")
    return _pool


def curseur():
    """Dépendance FastAPI : curseur dictionnaire sur une connexion du pool."""
    try:
        pool = _obtenir_pool()
        cx = pool.getconn()
    except psycopg2.Error as e:
        raison = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        raise HTTPException(503, f"Base PostgreSQL injoignable ({HOTE}:{PORT}/{BASE}) : {raison}")
    casse = False
    try:
        cx.autocommit = True
        with cx.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
    except psycopg2.Error as e:
        casse = True
        raise HTTPException(500, f"Erreur PostgreSQL : {str(e).strip().splitlines()[0]}")
    finally:
        pool.putconn(cx, close=casse)


def nombre(v):
    """numeric PostgreSQL -> int ou float JSON."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


# ----------------------------------------------------------------------------------------
# SCHÉMAS PYDANTIC
# ----------------------------------------------------------------------------------------
class NiveauPlanification(str, Enum):
    """Niveau de planification (Loi n°034-2018/AN). MANQUANT = série statistique sans instrument de planification."""
    EXPLORATOIRE = "EXPLORATOIRE"
    STRATEGIQUE = "STRATEGIQUE"
    OPERATIONNEL = "OPERATIONNEL"
    HORS_PLANIFICATION = "HORS_PLANIFICATION"
    MANQUANT = "MANQUANT"                 # ancien nom de HORS_PLANIFICATION, conservé pour les appels existants


class Domaine(str, Enum):
    """Domaine de l'indicateur : 3e segment de id_unique. Liste fermée des 12 codes du référentiel."""
    INF = "INF"      # infrastructures numériques (programmation MTDPCE)
    NUM = "NUM"      # transformation numérique
    SEC = "SEC"      # sécurité et protection des données
    POS = "POS"      # postes
    GOV = "GOV"      # pilotage et soutien
    TEL = "TEL"      # séries statistiques : télécommunications et TIC
    DIF = "DIF"      # séries statistiques : diffusion des TIC
    MON = "MON"      # séries statistiques : économie numérique et postale
    SYN = "SYN"      # séries statistiques : données synoptiques
    PND = "PND"      # Plan national de développement
    ITC = "ITC"      # politique sectorielle ITCH
    CSM = "CSM"      # politique sectorielle CSM


class DecisionLien(str, Enum):
    VALIDE = "VALIDE"        # le lien proposé devient un lien validé
    REJETE = "REJETE"        # le lien proposé est retiré
    A_REVOIR = "A_REVOIR"    # annule une décision : le lien redevient une proposition


class NiveauAlerte(str, Enum):
    INFO = "INFO"
    ALERTE = "ALERTE"


class Erreur(BaseModel):
    detail: str = Field(description="Cause de l'erreur.")


class SourceRef(BaseModel):
    document_id: Optional[str] = Field(None, description="Identifiant du document source (table document_source), ex. DOC_PTA_2026.")
    localisation: Optional[str] = Field(None, description="Emplacement dans le document (feuille, ligne, tableau, page PDF).")


# --- GET /indicateurs -------------------------------------------------------------------
class IndicateurResume(BaseModel):
    id_unique: str = Field(description="Identifiant unique BF_<AGENCE>_<DOMAINE>_<NNN>. À passer aux autres endpoints.")
    libelle: str
    agence: str = Field(description="Sigle de l'agence ou du ministère responsable (2e segment de id_unique).")
    domaine: str = Field(description="Code de domaine sur 3 lettres (3e segment de id_unique).")
    niveau_planification: str = Field(description="Niveau principal : EXPLORATOIRE, STRATEGIQUE, OPERATIONNEL ou HORS_PLANIFICATION (série sans ancrage).")
    niveaux_planification: List[str] = Field(default_factory=list, description="Tous les niveaux portés par les ancrages de l'indicateur (directs, indirects, hérités).")
    nb_ancrages: int = Field(0, description="Nombre de cadres de planification où l'indicateur est ancré.")
    niveau_resultat: str = Field(description="IMPACT, EFFET, PRODUIT, ACTIVITE, INTRANT ou STATISTIQUE.")
    niveau_resultat_propose: Optional[str] = Field(None, description="ACTIVITE ou INTRANT proposé d'après le libellé ; niveau_resultat n'est pas modifié.")
    score_completude: Optional[float] = Field(None, description="Part des champs de la fiche renseignés, de 0 à 100.")
    unit_measure: str = Field(description="Code SDMX UNIT_MEASURE (liste cl_unit_measure) ou [MANQUANT].")
    freq: str = Field(description="Code SDMX FREQ (A = annuelle) ou [MANQUANT].")
    structure_responsable: str
    source_officielle: str
    nb_series: int = Field(description="Nombre de séries statistiques rattachées.")
    nb_observations: int = Field(description="Nombre d'observations disponibles via /sdmx/data/{id_unique}. 0 = aucune donnée chiffrée.")
    indicateur_international: Optional[str] = Field(None, description="Code de l'indicateur international correspondant (ex. 9.c.1 du cadre mondial des ODD). Absent : aucune correspondance.")
    libelle_international: Optional[str] = Field(None, description="Dénomination internationale de l'indicateur (11_fiches_internationales.csv). libelle reste le libellé national.")


class ListeIndicateurs(BaseModel):
    total: int = Field(description="Nombre total d'indicateurs correspondant aux filtres (avant pagination).")
    limite: int
    decalage: int
    resultats: List[IndicateurResume]


# --- GET /indicateurs/{id_unique} -------------------------------------------------------
class MetadonneeTracee(BaseModel):
    valeur: str = Field(description="Valeur de la métadonnée ; [MANQUANT] si absente des sources.")
    statut: str = Field(description="SOURCE_DIRECTE, CONCEPT_PROCHE, DEDUIT, HERITE, NON_APPLICABLE ou MANQUANT.")
    base: Optional[str] = Field(None, description="Justification de la valeur déduite ou héritée.")
    source: Optional[SourceRef] = Field(None, description="Provenance de la valeur (table indicateur_provenance).")


class LibelleSource(BaseModel):
    libelle: str = Field(description="Libellé exact écrit dans le document source.")
    document_id: str
    localisation: str


class Desagregation(BaseModel):
    dimension: str = Field(description="GEO, GENRE, AGE ou AUTRE.")
    rang: int
    statut: str = Field(description="DISPONIBLE, NON_APPLICABLE ou MANQUANT.")
    niveaux: List[str] = Field(description="Modalités disponibles (ex. NATIONAL, REGION, F, M).")
    detail: Optional[str] = None
    source: Optional[SourceRef] = None


class NoeudChemin(BaseModel):
    code: str
    niveau: str = Field(description="PILIER, AXE, PROGRAMME, OBJECTIF_STRATEGIQUE, IMPACT, EFFET_ATTENDU, ACTION, ACTIVITE, OBJECTIF_ODD ou CIBLE_ODD.")
    libelle: str


class Tracabilite(BaseModel):
    cadre_id: str = Field(description="Cadre stratégique du nœud (ex. PAM_2026_2028, PTA_2026, PND_2026_2030).")
    noeud_code: str = Field(description="Nœud auquel l'indicateur est rattaché (ex. PAM.A1.2.4, PTA2026.A1.2.2, PND.EA4.6.1).")
    niveau: str
    type_lien: str = Field(description="MESURE_DIRECTE, VIA_ALIGNEMENT, INDICATEUR_HOMONYME ou INDICATEUR_PROCHE.")
    chemin: List[NoeudChemin] = Field(description="Chaîne de la racine du cadre jusqu'au nœud.")
    noeud_aligne: Optional[str] = Field(None, description="Nœud d'un autre cadre aligné sur ce chemin (ex. effet attendu du PND).")
    libelle_noeud_aligne: Optional[str] = None
    type_alignement: Optional[str] = Field(None, description="EXPLICITE ou INFERE_LIBELLE.")
    noeud_aligne_niveau_2: Optional[str] = Field(None, description="Alignement suivant (ex. cible ODD atteinte via l'effet PND).")
    lien_pnd_deduit: bool = Field(description="true : rattachement au PND déduit, non écrit dans les sources.")


class Cible(BaseModel):
    cadre_id: str
    noeud_code: Optional[str] = None
    type_valeur: str = Field(description="REFERENCE, CIBLE_ANNUELLE, CIBLE_CUMULEE ou CIBLE_FINALE.")
    time_period: Optional[str] = Field(None, description="Année de la valeur ; null = [MANQUANT].")
    valeur: Optional[float] = Field(None, description="Valeur numérique ; null = [MANQUANT] ou valeur non numérique (voir valeur_texte).")
    valeur_texte: Optional[str] = Field(None, description="Valeur telle qu'écrite dans la source si non numérique.")
    unit_measure: Optional[str] = None
    source: SourceRef


class Conflit(BaseModel):
    champ: Optional[str] = Field(None, description="Champ en conflit (ex. reference, cible).")
    cle: Optional[str] = Field(None, description="Clé de la valeur (ex. année).")
    valeur_retenue: Optional[Any] = Field(None, description="Valeur du document le plus récent (fait foi).")
    source_retenue: Optional[SourceRef] = None
    valeur_ecartee: Optional[Any] = Field(None, description="Valeur du document plus ancien, écartée.")
    source_ecartee: Optional[SourceRef] = None
    regle: Optional[str] = Field(None, description="Règle d'arbitrage (DOCUMENT_LE_PLUS_RECENT).")


class IndicateurLie(BaseModel):
    id_unique: str
    libelle: str
    relation: str = Field(description="IDENTIQUE ou PROCHE.")
    statut: Optional[str] = Field(None, description="VALIDE ou DEDUIT (lien proposé automatiquement, à valider).")
    score: Optional[float] = Field(None, description="Score de similarité d'un lien DEDUIT (0 à 1).")
    sens: str = Field(description="SORTANT : lien déclaré par cet indicateur ; ENTRANT : lien déclaré par l'autre indicateur.")
    commentaire: Optional[str] = None


class SerieResume(BaseModel):
    code: str = Field(description="Code de série (dimension SERIES de /sdmx/data).")
    libelle: str
    type_correspondance: str = Field(description="IDENTIQUE ou PROCHE par rapport à l'indicateur.")
    unit_measure: str
    unit_mult: int
    freq: str
    source_primaire: str
    source: SourceRef
    nb_observations: int
    periode_debut: Optional[str] = None
    periode_fin: Optional[str] = None


class Alerte(BaseModel):
    niveau: str = Field(description="INFO ou ALERTE.")
    message: str
    code: Optional[str] = Field(None, description="LIBELLE_NON_NEUTRE ou INDICATEUR_FOURRE_TOUT pour un contrôle de rédaction.")


class Completude(BaseModel):
    score: Optional[float] = Field(None, description="Part des champs renseignés, de 0 à 100.")
    champs_manquants: List[str] = Field(default_factory=list)


class FicheMethodologique(BaseModel):
    numerateur: MetadonneeTracee
    denominateur: MetadonneeTracee
    sens_evolution: MetadonneeTracee = Field(description="CROISSANT (la hausse est une amélioration), DECROISSANT ou [MANQUANT].")
    type_agregation: MetadonneeTracee = Field(description="Agrégation dans le temps : SOMME, MOYENNE, STOCK ou [MANQUANT].")
    decalage_publication: MetadonneeTracee
    limites: MetadonneeTracee


class CorrespondanceOdd(BaseModel):
    cible_odd: str = Field(description="Cible des ODD, ex. 9.c.")
    indicateur_odd: Optional[str] = Field(None, description="Indicateur mondial des ODD, ex. 9.c.1 ; absent si la correspondance s'arrête à la cible.")
    libelle_odd: Optional[str] = None
    via_noeud: Optional[str] = Field(None, description="Effet attendu du PND qui porte la correspondance.")
    statut: str = Field(description="SOURCE_DIRECTE ou DEDUIT.")
    base: str
    source: Optional[SourceRef] = None


class FicheInternationale(BaseModel):
    code: str = Field(description="Code de l'indicateur dans le référentiel international, ex. 9.c.1.")
    referentiel: str = Field(description="Référentiel international : ODD (cadre mondial d'indicateurs des Nations Unies).")
    cible: Optional[str] = None
    libelle: str = Field(description="Dénomination internationale en français (texte officiel du cadre mondial).")
    libelle_original: Optional[str] = Field(None, description="Dénomination dans la langue des métadonnées (anglais).")
    definition: Optional[str] = Field(None, description="Définition en français (traduction non officielle).")
    definition_originale: Optional[str] = Field(None, description="Définition officielle, texte des métadonnées.")
    formule_math: Optional[str] = None
    formule_originale: Optional[str] = None
    unit_measure: Optional[str] = Field(None, description="Code SDMX UNIT_MEASURE du référentiel national équivalent à l'unité internationale.")
    unite_libelle: Optional[str] = None
    organisme_responsable: Optional[str] = Field(None, description="Organisation chargée du suivi mondial.")
    fournisseur_donnees: Optional[str] = None
    series: List[str] = Field(default_factory=list, description="Codes des séries de la base mondiale des ODD.")
    categorie: Optional[str] = Field(None, description="Catégorie (tier) de l'indicateur dans le cadre mondial.")
    metadonnees_maj: Optional[str] = None
    source_url: Optional[str] = None
    source_libelle_url: Optional[str] = None
    consulte_le: Optional[str] = None
    note: Optional[str] = None
    statut_correspondance: Optional[str] = Field(None, description="SOURCE_DIRECTE ou DEDUIT (rapprochement proposé, à valider).")
    base_correspondance: Optional[str] = None


class CodeListe(BaseModel):
    concept: str = Field(description="Concept SDMX : FREQ, REF_AREA, SEX, AGE, UNIT_MEASURE, UNIT_MULT, OBS_STATUS.")
    code: str
    libelle: str
    role: str = Field(description="DIMENSION ou ATTRIBUT.")
    liste_officielle: str = Field(description="Liste de codes de référence, ex. CL_FREQ.")
    agence: str = Field(description="Agence de maintenance : SDMX, IAEG-SDGs, ISO.")
    version: str
    code_officiel: Optional[str] = Field(None, description="Code de la liste officielle ; absent pour un code local.")
    statut: str = Field(description="IDENTIQUE, CORRESPONDANCE ou LOCAL.")
    utilise: bool
    note: Optional[str] = None


class ListesDeCodes(BaseModel):
    total: int
    par_statut: Dict[str, int]
    codes: List[CodeListe]


class ResponsableCollecte(BaseModel):
    organisation: Optional[str] = Field(None, description="Code de l'organisation (GET /organisations) ; null si non résolu.")
    libelle: Optional[str] = None
    texte: Optional[str] = Field(None, description="Mention telle qu'écrite dans la source.")
    statut: Optional[str] = Field(None, description="SOURCE_DIRECTE, DEDUIT ou MANQUANT.")


class ValeurAncrage(BaseModel):
    annee: Optional[int] = None
    valeur: Optional[float] = None
    valeur_texte: Optional[str] = None
    type_valeur: Optional[str] = None


class Ancrage(BaseModel):
    cadre_id: str
    cadre: Optional[str] = Field(None, description="Libellé du cadre.")
    noeud_code: Optional[str] = None
    noeud: Optional[str] = Field(None, description="Libellé du nœud.")
    role: str = Field(description="TRACEUR_PND, CONTRIBUTION_PND, CONTRIBUTION_SECTORIELLE, SUIVI_OPERATIONNEL ou CORRESPONDANCE_ODD.")
    type_contribution: str = Field(description="DIRECTE (écrit dans le document), INDIRECTE (alignement, ODD) ou HERITEE (série liée à un indicateur de plan).")
    statut: str = Field(description="SOURCE_DIRECTE, DEDUIT (à valider) ou VALIDE.")
    niveau_planification: Optional[str] = Field(None, description="Niveau du document du cadre (Loi n°034-2018/AN) ; null pour les ODD.")
    echelon: str = Field(description="INTERNATIONAL, NATIONAL, SECTORIEL ou MINISTERIEL (déduit du type de document).")
    valeur_reference: Optional[ValeurAncrage] = None
    derniere_cible: Optional[ValeurAncrage] = None
    nb_cibles: int = 0
    via_indicateur: Optional[str] = Field(None, description="Ancrage hérité : indicateur de plan lié.")
    responsable_collecte: Optional[ResponsableCollecte] = None
    base: Optional[str] = None


class Maillon(BaseModel):
    code: str
    niveau: str = Field(description="PILIER, AXE, PROGRAMME, OBJECTIF_STRATEGIQUE, EFFET_ATTENDU, ACTION, ACTIVITE, OBJECTIF_ODD ou CIBLE_ODD.")
    libelle: str
    objectif: Optional[str] = Field(None, description="Objectif stratégique (programme) ou opérationnel (action), s'il est écrit dans le document.")
    resultat_attendu: Optional[str] = Field(None, description="Impact (programme), effet (action) ou produit (activité) attendu.")


class Prolongement(BaseModel):
    cadre_id: str
    cadre: str
    deduit: bool = Field(description="true : le rattachement n'est pas écrit dans les sources, il est déduit (à valider).")
    lien_ecrit: bool = Field(True, description="true : ce maillon précis est écrit dans les sources (ex. effet du PND vers cible ODD, Tableau 6 du PND), "
                                               "même si un maillon en amont de la chaîne est déduit.")
    maillons: List[Maillon]


class ChaineRattachement(BaseModel):
    cadre_id: str
    cadre: str = Field(description="Document de planification.")
    via_indicateur: Optional[str] = Field(None, description="Série statistique : indicateur de plan lié qui porte ce rattachement.")
    statut: str = Field("SOURCE_DIRECTE", description="SOURCE_DIRECTE : rattachement écrit dans le document. VALIDE ou DEDUIT : rattachement "
                                                      "hérité d'un lien entre indicateurs, validé ou proposé.")
    maillons: List[Maillon] = Field(description="Du niveau le plus haut (pilier, programme) au nœud qui porte l'indicateur.")
    prolongements: List[Prolongement] = Field(default_factory=list, description="Effet attendu du PND puis cibles des ODD auxquels cette chaîne contribue.")


class LienRapprochement(BaseModel):
    indicateur_id: str = Field(description="Indicateur de plan.")
    libelle: str
    unite: Optional[str] = None
    indicateur_lie_id: str = Field(description="Série statistique rapprochée.")
    libelle_lie: str
    unite_liee: Optional[str] = None
    relation: str = Field(description="IDENTIQUE (même grandeur) ou PROCHE (grandeur voisine).")
    statut: str = Field(description="DEDUIT (proposition à trancher), VALIDE, ou REJETE (retiré de la base, conservé dans le fichier de décisions).")
    score: Optional[float] = Field(None, description="Similarité du rapprochement, de 0 à 1. Absent pour un lien validé lors du pilote.")
    mots_cles: List[str] = Field(default_factory=list)
    decision: Optional[str] = Field(None, description="Décision écrite dans reconciliation_decisions.csv : VALIDE ou REJETE.")
    observation: Optional[str] = None
    modifiable: bool = Field(description="false : lien validé lors du pilote, hors du fichier de décisions.")


class ListeLiens(BaseModel):
    total: int
    par_statut: Dict[str, int]
    fichier_decisions: Optional[str] = Field(None, description="Fichier où chaque décision est aussi écrite, relu par 05_reconciliation_semantique.py.")
    ecriture_protegee: bool = Field(description="true : PATCH exige l'en-tête X-Jeton-Admin (variable RNI_JETON_ADMIN du fichier .env).")
    liens: List[LienRapprochement]


class DemandeDecisionLien(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"indicateur_id": "BF_MTDPCE_INF_001", "indicateur_lie_id": "BF_MTDPCE_INF_144",
                                                                  "decision": "VALIDE", "observation": "Même grandeur, confirmé par la DGESS."}]})
    indicateur_id: str = Field(pattern=MOTIF_ID)
    indicateur_lie_id: str = Field(pattern=MOTIF_ID)
    decision: DecisionLien
    observation: Optional[str] = Field(None, max_length=500)


class ResultatDecisionLien(BaseModel):
    indicateur_id: str
    indicateur_lie_id: str
    decision: str
    statut: str = Field(description="Statut du lien après la décision : VALIDE, DEDUIT ou REJETE.")
    fichier_decisions: str
    a_propager: str = Field(description="Ce qui reste à relancer pour que les rattachements hérités suivent la décision.")


class DecisionPaire(str, Enum):
    FUSIONNER = "FUSIONNER"  # les deux identifiants désignent le même indicateur
    DISTINCT = "DISTINCT"    # les deux indicateurs restent séparés
    A_REVOIR = "A_REVOIR"    # annule une décision


class DemandeDecisionPaire(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id_a": "BF_MTDPCE_GOV_002", "id_b": "BF_MTDPCE_GOV_086", "decision": "FUSIONNER",
                                                                  "observation": "Même session, libellé au pluriel."}]})
    id_a: str = Field(pattern=MOTIF_ID)
    id_b: str = Field(pattern=MOTIF_ID)
    decision: DecisionPaire
    observation: Optional[str] = Field(None, max_length=500)


class ResultatDecisionPaire(BaseModel):
    id_a: str
    id_b: str
    decision: str
    fichier_arbitrage: str
    a_appliquer: str = Field(description="Ce qui reste à relancer pour que la décision modifie le référentiel.")


class NiveauParAncrage(BaseModel):
    niveau: str
    type_contribution: str
    cadres: List[str]


class SigleOrganisation(BaseModel):
    sigle: str
    libelle: str
    periode_debut: Optional[int] = None
    periode_fin: Optional[int] = None
    etat: str = Field(description="ACTUEL ou ANCIEN.")
    source: Optional[SourceRef] = None
    note: Optional[str] = None


class Organisation(BaseModel):
    code: str
    libelle: str
    sigle_actuel: Optional[str] = None
    type: str = Field(description="MINISTERE, STRUCTURE_RATTACHEE, DIRECTION, PROJET, EXTERNE ou AUTRE.")
    rattachement: Optional[str] = None
    nb_indicateurs: int = Field(description="Indicateurs dont elle est responsable de collecte.")
    sigles: List[SigleOrganisation]


class ListeOrganisations(BaseModel):
    total: int
    organisations: List[Organisation]


class LigneExecution(BaseModel):
    indicateur_id: str
    libelle: str
    cadre_id: str
    noeud_code: Optional[str] = None
    role: str
    niveau_planification: Optional[str] = None
    reference_annee: Optional[int] = None
    reference_valeur: Optional[float] = None
    cible_annee: Optional[int] = None
    cible_valeur: Optional[float] = None
    cible_type: Optional[str] = None
    unite_cible: str
    indicateur_serie_id: str
    relation: str
    serie_code: str
    annee_observation: str
    valeur_observee: float
    unite_observation: str
    comparable: bool = Field(description="Vrai si le lien est IDENTIQUE et les unités égales : le taux n'est calculé que dans ce cas.")
    taux_execution_pct: Optional[float] = Field(None, description="100 x dernière observation nationale / dernière cible de l'ancrage.")


class Execution(BaseModel):
    total: int
    comparables: int
    lignes: List[LigneExecution]


class IdentifiantFusionne(BaseModel):
    id_unique: str = Field(description="Ancien identifiant, fondu dans l'indicateur. Il n'est jamais réattribué.")
    libelle: str
    type_fusion: str = Field(description="DOUBLON_EXACT (même indicateur, autre édition, plan ou rédaction) ou VARIANTE_DESAGREGEE (même concept, autre découpage).")
    statut: str = Field(description="DEDUIT (règles de dédoublonnage) ou VALIDE (décision du fichier d'arbitrage).")
    score: Optional[float] = None
    dimension: Optional[str] = Field(None, description="Dimension qui distinguait la variante : OPERATEUR, SEX, AGE, REF_AREA, VENTILATION.")
    dimension_valeur: Optional[str] = Field(None, description="Code porté par VENTILATION quand la variante ne couvrait qu'une modalité.")
    observations_reprises: int = 0
    observations_redondantes: int = 0
    conflits: int = 0
    sources: List[SourceRef] = Field(default_factory=list)


class GroupeFusionne(BaseModel):
    id_unique: str
    libelle: str
    nb_identifiants_fusionnes: int
    nb_doublons_exacts: int
    nb_variantes_desagregees: int
    observations_reprises: int
    conflits: int
    anciens_identifiants: List[str]


class PaireAValider(BaseModel):
    id_a: str
    libelle_a: str
    id_b: str
    libelle_b: str
    score: Optional[float] = None
    dimension: Optional[str] = None
    motif: Optional[str] = None
    decision: Optional[str] = None
    classement: Optional[str] = Field(None, description="A_VALIDER, DISTINCT, DOUBLON_EXACT ou VARIANTE_DESAGREGEE.")
    observation: Optional[str] = None
    unite_a: Optional[str] = None
    unite_b: Optional[str] = None


class Dedoublonnage(BaseModel):
    indicateurs: int = Field(description="Indicateurs du référentiel après dédoublonnage.")
    identifiants_fusionnes: int
    doublons_exacts: int
    variantes_desagregees: int
    groupes: List[GroupeFusionne]
    fichier_arbitrage: Optional[str] = Field(None, description="Fichier des paires à trancher (colonne Décision : FUSIONNER ou DISTINCT).")
    paires_a_valider: List[PaireAValider] = Field(default_factory=list)
    paires_decidees: List[PaireAValider] = Field(default_factory=list, description="Paires déjà appliquées qui portent une décision de l'administrateur.")
    ecriture_protegee: bool = False


class FicheIndicateur(BaseModel):
    id_unique: str
    identifiant_demande: Optional[str] = Field(None, description="Ancien identifiant demandé, quand il a été fondu dans cet indicateur.")
    identifiants_fusionnes: List[IdentifiantFusionne] = Field(default_factory=list, description="Anciens identifiants regroupés sous cet indicateur (modèle 1.6.0).")
    libelle: str
    agence: str = Field(description="2e segment de id_unique.")
    domaine: str
    niveau_resultat: str
    definition: MetadonneeTracee
    formule_math: MetadonneeTracee
    unit_measure: MetadonneeTracee
    unit_mult: int = Field(description="Multiplicateur d'unité SDMX (puissance de 10).")
    freq: MetadonneeTracee
    niveau_planification: MetadonneeTracee
    source_officielle: MetadonneeTracee
    structure_responsable: str
    date_maj: datetime
    libelles_source: List[LibelleSource]
    desagregation: List[Desagregation]
    tracabilite: List[Tracabilite] = Field(description="Rattachements aux nœuds des cadres (PAM, PTA, PND, PS) et alignements PND/ODD.")
    cibles: List[Cible] = Field(description="Valeurs de référence et cibles par cadre.")
    conflits_arbitres: List[Conflit] = Field(description="Conflits entre sources tranchés en faveur du document le plus récent.")
    indicateurs_lies: List[IndicateurLie]
    series: List[SerieResume] = Field(description="Séries d'observations ; données via /sdmx/data/{id_unique}.")
    alertes: List[Alerte] = Field(description="Contrôles de cohérence de l'indicateur.")
    metadonnees_manquantes: List[str] = Field(description="Champs au statut MANQUANT (vue v_metadonnees_a_completer).")
    correspondance_odd: List[CorrespondanceOdd] = Field(default_factory=list, description="Cibles et indicateurs des ODD rattachés (Tableau 6 du PND). Vide si aucune correspondance dans les sources.")
    ancrages: List[Ancrage] = Field(default_factory=list, description="Ancrages de l'indicateur dans les cadres de planification (modèle 1.5.0).")
    niveaux_planification: List[NiveauParAncrage] = Field(default_factory=list, description="Niveaux de planification par type de contribution.")
    chaine_rattachement: List[ChaineRattachement] = Field(default_factory=list, description="Chaîne de rattachement par document : programme, action, activité, puis effet du PND et cibles ODD. Vide si l'indicateur n'est rattaché à aucun cadre.")
    responsable_collecte: Optional[ResponsableCollecte] = None
    fiche_methodologique: Optional[FicheMethodologique] = Field(None, description="Numérateur, dénominateur, sens d'évolution, agrégation temporelle, délai de publication, limites (modèle 1.7.0).")
    niveau_resultat_propose: Optional[MetadonneeTracee] = Field(None, description="Niveau ACTIVITE ou INTRANT proposé d'après le libellé.")
    completude: Optional[Completude] = None
    fiche_internationale: Optional[FicheInternationale] = Field(None, description="Fiche de l'indicateur international correspondant. Présente : l'affichage reprend ses dénomination, définition, formule et unité à la place des valeurs nationales, qui restent dans libelle, definition, formule_math et unit_measure.")


# --- GET /sdmx/data/{id_unique} : SDMX-JSON 2.0.0 ---------------------------------------
class SdmxModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class SdmxParty(SdmxModel):
    id: str
    name: Optional[str] = None


class SdmxMeta(SdmxModel):
    schema_: str = Field(alias="schema", description="URL du schéma SDMX-JSON de validation.")
    id: str = Field(description="Identifiant unique du message.")
    prepared: str = Field(description="Date-heure de préparation (ISO 8601).")
    test: bool = False
    contentLanguages: List[str]
    sender: SdmxParty


class SdmxValue(SdmxModel):
    id: Optional[str] = Field(None, description="Code (valeur codée conforme au motif d'identifiant SDMX).")
    name: Optional[str] = Field(None, description="Libellé du code.")
    value: Optional[str] = Field(None, description="Valeur non codée, ou code hors motif SDMX tel que [MANQUANT].")
    start: Optional[str] = None
    end: Optional[str] = None


class SdmxDimension(SdmxModel):
    id: str
    name: str
    keyPosition: int = Field(description="Position de la dimension dans la clé.")
    roles: Optional[List[str]] = None
    values: List[SdmxValue] = Field(description="Valeurs présentes ; les clés de série et d'observation sont des index dans ce tableau.")


class SdmxComponent(SdmxModel):
    id: str
    name: str
    roles: Optional[List[str]] = None
    relationship: Optional[Dict[str, Any]] = Field(None, description="Attributs seulement : niveau d'attachement.")
    values: Optional[List[SdmxValue]] = Field(None, description="Si présent, la valeur transmise est un index dans ce tableau ; sinon la valeur est transmise directement.")


class SdmxDimensions(SdmxModel):
    dataSet: List[SdmxDimension] = []
    series: List[SdmxDimension]
    observation: List[SdmxDimension]


class SdmxMeasures(SdmxModel):
    observation: List[SdmxComponent]


class SdmxAttributes(SdmxModel):
    dataSet: List[SdmxComponent] = []
    dimensionGroup: List[SdmxComponent] = []
    series: List[SdmxComponent]
    observation: List[SdmxComponent]


class SdmxLink(SdmxModel):
    urn: Optional[str] = None
    href: Optional[str] = None
    rel: str


class SdmxAnnotation(SdmxModel):
    id: str
    title: Optional[str] = None
    type: Optional[str] = None
    text: Optional[str] = None


class SdmxStructure(SdmxModel):
    name: str
    links: List[SdmxLink]
    dataSets: List[int]
    dimensions: SdmxDimensions
    measures: SdmxMeasures
    attributes: SdmxAttributes
    annotations: Optional[List[SdmxAnnotation]] = Field(
        None, description="Annotation « serie_heritee_de » (title = indicateur source) quand les données viennent d'une série liée.")


class SdmxSeries(SdmxModel):
    attributes: List[Optional[Union[int, str]]] = Field(description="Une entrée par attribut de structures[].attributes.series (index dans values, ou null).")
    observations: Dict[str, List[Any]] = Field(
        description="Clé = index dans dimensions.observation[0].values (TIME_PERIOD). "
                    "Valeur = [OBS_VALUE, index OBS_STATUS, COMMENT_OBS].")


class SdmxDataSet(SdmxModel):
    structure: int = 0
    action: str = "Information"
    links: List[SdmxLink]
    series: Dict[str, SdmxSeries] = Field(
        description="Clé = index des valeurs des dimensions de série séparés par « : », dans l'ordre de keyPosition.")
    annotations: Optional[List[int]] = Field(None, description="Index dans structures[0].annotations.")


class SdmxData(SdmxModel):
    structures: List[SdmxStructure]
    dataSets: List[SdmxDataSet]


class SerieHeritee(BaseModel):
    """Présent seulement quand l'indicateur demandé n'a pas de série directe."""
    id_unique: str = Field(description="Indicateur statistique dont les séries sont renvoyées (valeur de la dimension INDICATOR).")
    libelle: str
    indicateur_demande: str = Field(description="Identifiant passé dans l'URL.")
    relation: str = Field(description="IDENTIQUE ou PROCHE.")
    statut: str = Field(description="VALIDE : lien confirmé par une personne ; DEDUIT : lien proposé automatiquement, à valider.")
    score: Optional[float] = Field(None, description="Score de similarité du lien DEDUIT (0 à 1).")
    commentaire: Optional[str] = None
    autres_series_liees: List[str] = Field(default_factory=list, description="Autres indicateurs liés disposant de données, non renvoyés ici.")


class MessageSdmx(SdmxModel):
    """Message de données SDMX-JSON 2.0.0."""
    meta: SdmxMeta
    data: SdmxData
    serie_heritee_de: Optional[SerieHeritee] = Field(
        None, description="Absent si les données sont celles de l'indicateur demandé. Sinon : série liée (indicateur_lien) utilisée à sa place.")


# --- GET /gouvernance/audit -------------------------------------------------------------
class AlerteAudit(BaseModel):
    id_unique: str
    libelle: str
    domaine: str
    niveau: str = Field(description="INFO ou ALERTE.")
    message: str
    code: Optional[str] = None


class IndicateurIncomplet(BaseModel):
    id_unique: str
    champs: List[str] = Field(description="Champs au statut MANQUANT : definition, formule_math, UNIT_MEASURE, FREQ, "
                                          "NIVEAU_PLANIFICATION, source_officielle, desagregation_geo/genre/age.")


class AuditDomaine(BaseModel):
    domaine: str
    nb_indicateurs: int = Field(description="Nombre d'indicateurs du domaine.")
    nb_indicateurs_incomplets: int = Field(description="Indicateurs ayant au moins une métadonnée MANQUANT.")
    nb_metadonnees_manquantes: int
    par_champ: Dict[str, int] = Field(description="Nombre d'indicateurs concernés par champ manquant.")
    indicateurs: List[IndicateurIncomplet] = Field(description="Détail par indicateur (vide si detail=false).")


class SyntheseAudit(BaseModel):
    nb_indicateurs: int
    nb_alertes: int
    nb_alertes_par_niveau: Dict[str, int]
    nb_indicateurs_incomplets: int
    nb_metadonnees_manquantes: int
    par_champ: Dict[str, int]
    score_completude_moyen: Optional[float] = Field(None, description="Moyenne du score de complétude des fiches, de 0 à 100.")
    nb_controles_redaction: Dict[str, int] = Field(default_factory=dict, description="Contrôles de rédaction par code.")
    nb_niveaux_proposes: Dict[str, int] = Field(default_factory=dict, description="Indicateurs pour lesquels un niveau ACTIVITE ou INTRANT est proposé.")


class Audit(BaseModel):
    synthese: SyntheseAudit
    alertes: List[AlerteAudit] = Field(description="Contrôles de cohérence (table controle_coherence).")
    metadonnees_manquantes: List[AuditDomaine] = Field(description="Métadonnées [MANQUANT] par domaine (vue v_metadonnees_a_completer, statut MANQUANT).")


# ----------------------------------------------------------------------------------------
# APPLICATION
# ----------------------------------------------------------------------------------------
app = FastAPI(
    title="API Référentiel national d'indicateurs",
    version="1.10.0",
    description=(
        "Lecture du référentiel national d'indicateurs de développement (base PostgreSQL referentiel_national, "
        "schéma rni, modèle aligné SDMX). Toute métadonnée absente des sources vaut « [MANQUANT] ». "
        "Enchaînement type pour un agent : 1) GET /indicateurs pour trouver un id_unique ; "
        "2) GET /indicateurs/{id_unique} pour la fiche ; 3) GET /sdmx/data/{id_unique} pour les valeurs ; "
        "4) GET /gouvernance/audit pour la qualité. Export complet : GET /sdmx/export.csv (SDMX-CSV)."
    ),
)
DUREE_CACHE_HTTP = 60        # secondes : les données ne changent qu'au rechargement de la base
SANS_CACHE = ("/gouvernance/liens", "/gouvernance/dedoublonnage")


@app.middleware("http")
async def entetes_cache(requete: Request, appel_suivant):
    """Cache-Control sur les lectures réussies : un client ou un mandataire peut réutiliser la réponse pendant une minute."""
    reponse = await appel_suivant(requete)
    if requete.method == "GET" and reponse.status_code == 200 and "cache-control" not in reponse.headers:
        prive = requete.url.path.startswith(SANS_CACHE)
        reponse.headers["Cache-Control"] = "no-store" if prive else f"private, max-age={DUREE_CACHE_HTTP}"
    return reponse


ERREURS = {404: {"model": Erreur, "description": "Ressource introuvable."},
           503: {"model": Erreur, "description": "Base PostgreSQL injoignable."}}

# Comparaison de texte sans casse ni accents (sans extension PostgreSQL).
_ACC, _SANS = "àâäáãéèêëíìîïóòôöõúùûüçñ", "aaaaaeeeeiiiiooooouuuucn"


_LIEN_ETENDU: Optional[bool] = None


def _lien_etendu(cur) -> bool:
    """Vrai si indicateur_lien porte statut et score (modèle 1.3.0). Une base 1.2.0 reste lisible : tout lien y est VALIDE."""
    global _LIEN_ETENDU
    if _LIEN_ETENDU is None:
        cur.execute("SELECT count(*) AS n FROM information_schema.columns WHERE table_schema = %s "
                    "AND table_name = 'indicateur_lien' AND column_name IN ('statut', 'score')", (SCHEMA,))
        _LIEN_ETENDU = cur.fetchone()["n"] == 2
    return _LIEN_ETENDU


_TABLES: Dict[str, bool] = {}


def _table_existe(cur, table) -> bool:
    """Vrai si la table existe dans le schéma (tables de la version 1.4.0 : absentes d'une base plus ancienne)."""
    if table not in _TABLES:
        cur.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema = %s AND table_name = %s", (SCHEMA, table))
        _TABLES[table] = cur.fetchone()["n"] == 1
    return _TABLES[table]


def _norm_sql(expr):
    return f"translate(lower({expr}), '{_ACC}', '{_SANS}')"


def _norm_py(s):
    return s.lower().translate(str.maketrans(_ACC, _SANS))


def _identifiant_actuel(cur, id_unique):
    """Un ancien identifiant (fondu par le dédoublonnage) renvoie l'indicateur qui le porte."""
    if _table_existe(cur, "indicateur_alias"):
        cur.execute("SELECT indicateur_id FROM indicateur_alias WHERE id_ancien = %s", (id_unique,))
        r = cur.fetchone()
        if r:
            return r["indicateur_id"]
    return id_unique


def _liste(valeur: Optional[str]) -> Optional[List[str]]:
    """'BF,BF-01' -> ['BF', 'BF-01'] ; None si vide."""
    if valeur is None:
        return None
    items = [v.strip() for v in valeur.split(",") if v.strip()]
    return items or None


# --- 1. Recherche -----------------------------------------------------------------------
@app.get("/indicateurs", response_model=ListeIndicateurs, tags=["Indicateurs"],
         operation_id="rechercher_indicateurs", summary="Rechercher des indicateurs (filtres combinés par ET)",
         responses={503: ERREURS[503]})
def rechercher_indicateurs(
    domaine: Optional[Domaine] = Query(None, description="Code de domaine sur 3 lettres : INF, NUM, SEC, POS, GOV (programmation MTDPCE) ; "
                                                     "TEL, DIF, MON, SYN (séries statistiques) ; PND, ITC, CSM (PND et politiques sectorielles).",
                                   examples=["INF"]),
    niveau_planification: Optional[NiveauPlanification] = Query(None, description="Niveau de planification. MANQUANT = séries statistiques non rattachées à un plan."),
    mot_cle: Optional[str] = Query(None, description="Mots recherchés dans le libellé (sans casse ni accents ; tous les mots doivent être présents).",
                                   examples=["fibre optique"]),
    agence: Optional[str] = Query(None, description="Sigle de l'agence, 2e segment de id_unique (ex. MTDPCE).", examples=["MTDPCE"]),
    correspondance_internationale: Optional[bool] = Query(None, description="true : seulement les indicateurs qui correspondent à un indicateur international (cadre mondial des ODD) ; false : seulement les autres."),
    limite: int = Query(50, ge=1, le=500, description="Nombre maximal de résultats."),
    decalage: int = Query(0, ge=0, description="Nombre de résultats à sauter (pagination)."),
    cur=Depends(curseur),
):
    conds, params = [], []
    if domaine:
        conds.append("i.domaine = %s")
        params.append(domaine.value)
    if niveau_planification:
        conds.append("i.niveau_planification = %s")
        if niveau_planification in (NiveauPlanification.MANQUANT, NiveauPlanification.HORS_PLANIFICATION):
            conds[-1] = "i.niveau_planification IN (%s, %s)"
            params += ["HORS_PLANIFICATION", MANQUANT]
        elif _table_existe(cur, "indicateur_ancrage"):       # niveau principal ou niveau d'un ancrage direct ou hérité
            conds[-1] = ("(i.niveau_planification = %s OR EXISTS (SELECT 1 FROM indicateur_ancrage a "
                         "WHERE a.indicateur_id = i.id_unique AND a.niveau_planification = %s AND a.type_contribution <> 'INDIRECTE'))")
            params += [niveau_planification.value, niveau_planification.value]
        else:
            params.append(niveau_planification.value)
    if agence:
        conds.append("split_part(i.id_unique, '_', 2) = %s")
        params.append(agence.strip().upper())
    odd_existe = _table_existe(cur, "indicateur_odd")
    code_int = ("(SELECT min(o.indicateur_odd) FROM indicateur_odd o WHERE o.indicateur_id = i.id_unique AND o.indicateur_odd IS NOT NULL)"
                if odd_existe else "NULL::text")
    if correspondance_internationale is not None:
        conds.append(f"{code_int} IS {'NOT ' if correspondance_internationale else ''}NULL")
    for mot in (mot_cle or "").split():                      # mot du libellé national ou de la dénomination internationale
        codes = [c for c, f in fiches_internationales().items() if _norm_py(mot) in _norm_py(f.get("libelle_fr") or "")] if odd_existe else []
        conds.append("(" + _norm_sql("i.libelle") + " LIKE %s" + (f" OR {code_int} = ANY(%s)" if codes else "") + ")")
        params.append("%" + _norm_py(mot).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if codes:
            params.append(codes)
    ou = ("WHERE " + " AND ".join(conds)) if conds else ""
    cur.execute(f"SELECT count(*) AS n FROM indicateur i {ou}", params)
    total = cur.fetchone()["n"]
    anc = ("""(SELECT coalesce(array_agg(DISTINCT a.niveau_planification), '{}') FROM indicateur_ancrage a
                 WHERE a.indicateur_id = i.id_unique AND a.niveau_planification IS NOT NULL) AS niveaux_planification,
               (SELECT count(DISTINCT a.cadre_id) FROM indicateur_ancrage a WHERE a.indicateur_id = i.id_unique) AS nb_ancrages,"""
           if _table_existe(cur, "indicateur_ancrage") else "'{}'::text[] AS niveaux_planification, 0 AS nb_ancrages,")
    cur.execute(f"""
        SELECT i.id_unique, i.libelle, split_part(i.id_unique, '_', 2) AS agence, i.domaine,
               i.niveau_planification, {anc} i.niveau_resultat, i.unit_measure, i.freq,
               to_jsonb(i)->>'niveau_resultat_propose' AS niveau_resultat_propose, (to_jsonb(i)->>'score_completude')::float AS score_completude,
               i.structure_responsable, i.source_officielle, {code_int} AS indicateur_international,
               (SELECT count(*) FROM serie s WHERE s.indicateur_id = i.id_unique) AS nb_series,
               (SELECT count(*) FROM observation o JOIN serie s ON s.code = o.serie_code
                 WHERE s.indicateur_id = i.id_unique) AS nb_observations
        FROM indicateur i {ou}
        ORDER BY i.id_unique LIMIT %s OFFSET %s""", params + [limite, decalage])
    resultats = cur.fetchall()
    for r in resultats:
        if r["indicateur_international"]:
            r["libelle_international"] = fiche_internationale(r["indicateur_international"])["libelle"]
            if r["libelle_international"] == MANQUANT:
                r["libelle_international"] = None
    return {"total": total, "limite": limite, "decalage": decalage, "resultats": resultats}


def _chaines_rattachement(cur, id_unique):
    """Chaînes de rattachement de l'indicateur : pour chaque nœud qui le porte (ancrage direct, ou hérité pour une série),
    les nœuds parents jusqu'à la racine du cadre, puis l'effet du PND et les cibles ODD atteints par alignement."""
    cur.execute("""SELECT DISTINCT a.cadre_id, a.noeud_code, a.type_contribution, a.via_indicateur_id, a.statut
                   FROM indicateur_ancrage a
                   WHERE a.indicateur_id = %s AND a.type_contribution IN ('DIRECTE', 'HERITEE') AND a.noeud_code IS NOT NULL
                   ORDER BY a.type_contribution, a.cadre_id, a.noeud_code""", (id_unique,))
    bases = cur.fetchall()
    if not bases:
        return []
    cur.execute("SELECT id, libelle FROM cadre_strategique")
    cadres = {r["id"]: r["libelle"] for r in cur.fetchall()}
    noeuds, alignes = {}, {}

    def noeud(code):
        if code not in noeuds:
            cur.execute("SELECT code, cadre_id, niveau, libelle, objectif, resultat_attendu, parent_code FROM noeud_strategique WHERE code = %s", (code,))
            noeuds[code] = cur.fetchone()
        return noeuds[code]

    def remontee(code):
        """Du nœud racine au nœud demandé."""
        chemin, vus = [], set()
        while code and code not in vus and noeud(code):
            vus.add(code)
            chemin.append(noeud(code))
            code = noeud(code)["parent_code"]
        return chemin[::-1]

    def alignements(code):
        if code not in alignes:
            cur.execute("SELECT noeud_cible, lien_pnd_deduit FROM alignement_noeud WHERE noeud_source = %s ORDER BY noeud_cible", (code,))
            alignes[code] = cur.fetchall()
        return alignes[code]

    def maillon(n):
        return {"code": n["code"], "niveau": n["niveau"], "libelle": n["libelle"], "objectif": n["objectif"], "resultat_attendu": n["resultat_attendu"]}

    chaines, vues = [], set()
    for b in bases:
        if (b["noeud_code"], b["via_indicateur_id"]) in vues:
            continue
        vues.add((b["noeud_code"], b["via_indicateur_id"]))
        chemin = remontee(b["noeud_code"])
        if not chemin:
            continue
        prolongements, faits = [], set()

        def prolonger(depuis, deduit):
            for n in depuis:
                for a in alignements(n["code"]):
                    if a["noeud_cible"] in faits:
                        continue
                    faits.add(a["noeud_cible"])
                    suite = remontee(a["noeud_cible"])
                    if not suite:
                        continue
                    lien_deduit = deduit or bool(a["lien_pnd_deduit"])
                    prolongements.append({"cadre_id": suite[-1]["cadre_id"], "cadre": cadres.get(suite[-1]["cadre_id"], suite[-1]["cadre_id"]),
                                          "deduit": lien_deduit, "lien_ecrit": not a["lien_pnd_deduit"], "maillons": [maillon(x) for x in suite]})
                    prolonger(suite[-1:], lien_deduit)

        prolonger(chemin, False)
        chaines.append({"cadre_id": b["cadre_id"], "cadre": cadres.get(b["cadre_id"], b["cadre_id"]), "via_indicateur": b["via_indicateur_id"],
                        "statut": b["statut"] if b["type_contribution"] == "HERITEE" and b["statut"] in ("VALIDE", "DEDUIT") else "SOURCE_DIRECTE",
                        "maillons": [maillon(x) for x in chemin], "prolongements": prolongements})
    return chaines


# --- 2. Fiche complète ------------------------------------------------------------------
@app.get("/indicateurs/{id_unique}", response_model=FicheIndicateur, tags=["Indicateurs"],
         operation_id="lire_fiche_indicateur",
         summary="Fiche complète d'un indicateur (métadonnées, traçabilité, cibles, conflits, liens)",
         responses=ERREURS)
def lire_fiche_indicateur(
    id_unique: str = Path(description="Identifiant unique, ex. BF_MTDPCE_INF_001.", pattern=MOTIF_ID, examples=["BF_MTDPCE_INF_001"]),
    cur=Depends(curseur),
):
    demande, id_unique = id_unique, _identifiant_actuel(cur, id_unique)
    cur.execute("SELECT * FROM indicateur WHERE id_unique = %s", (id_unique,))
    i = cur.fetchone()
    if not i:
        raise HTTPException(404, f"Indicateur inconnu : {id_unique}")
    fusionnes = []
    if _table_existe(cur, "indicateur_alias"):
        cur.execute("SELECT id_ancien AS id_unique, libelle, type_fusion, statut, score, dimension_concept AS dimension, dimension_valeur, "
                    "observations_reprises, observations_redondantes, conflits, sources FROM indicateur_alias WHERE indicateur_id = %s ORDER BY id_ancien", (id_unique,))
        fusionnes = [{k: nombre(v) for k, v in r.items()} for r in cur.fetchall()]

    cur.execute("SELECT champ, document_id, localisation FROM indicateur_provenance "
                "WHERE indicateur_id = %s ORDER BY champ, document_id, localisation", (id_unique,))
    prov = {}
    for r in cur.fetchall():
        prov.setdefault(r["champ"], {"document_id": r["document_id"], "localisation": r["localisation"]})

    cur.execute("SELECT libelle, document_id, localisation FROM indicateur_libelle_source "
                "WHERE indicateur_id = %s ORDER BY document_id, localisation", (id_unique,))
    libelles = cur.fetchall()

    cur.execute("SELECT dimension, rang, statut, niveaux, detail, document_id, localisation FROM indicateur_desagregation "
                "WHERE indicateur_id = %s ORDER BY array_position(ARRAY['GEO','GENRE','AGE','AUTRE'], dimension), rang", (id_unique,))
    desag = [{**r, "source": {"document_id": r["document_id"], "localisation": r["localisation"]} if r["document_id"] else None}
             for r in cur.fetchall()]

    cur.execute("SELECT DISTINCT cadre_id, noeud_code, niveau, type_lien, chemin, noeud_aligne, libelle_noeud_aligne, "
                "type_alignement, noeud_aligne_niveau_2, lien_pnd_deduit FROM v_tracabilite "
                "WHERE id_unique = %s ORDER BY cadre_id, noeud_code, noeud_aligne, noeud_aligne_niveau_2", (id_unique,))
    tracabilite = cur.fetchall()

    cur.execute("SELECT cadre_id, noeud_code, type_valeur, time_period, valeur, valeur_texte, unit_measure, document_id, localisation "
                "FROM indicateur_cible WHERE indicateur_id = %s ORDER BY cadre_id, noeud_code, time_period, type_valeur, id", (id_unique,))
    cibles = [{**r, "valeur": nombre(r["valeur"]), "source": {"document_id": r["document_id"], "localisation": r["localisation"]}}
              for r in cur.fetchall()]

    ext = "l.statut, l.score" if _lien_etendu(cur) else "'VALIDE'::text AS statut, NULL::numeric AS score"
    cur.execute(f"""
        SELECT l.indicateur_lie_id AS id_unique, x.libelle, l.relation, 'SORTANT' AS sens, l.commentaire, {ext}
          FROM indicateur_lien l JOIN indicateur x ON x.id_unique = l.indicateur_lie_id WHERE l.indicateur_id = %s
        UNION ALL
        SELECT l.indicateur_id, x.libelle, l.relation, 'ENTRANT', l.commentaire, {ext}
          FROM indicateur_lien l JOIN indicateur x ON x.id_unique = l.indicateur_id WHERE l.indicateur_lie_id = %s
        ORDER BY 4 DESC, 1""", (id_unique, id_unique))
    lies = [{**r, "score": nombre(r["score"])} for r in cur.fetchall()]

    cur.execute("""
        SELECT s.code, s.libelle, s.type_correspondance, s.unit_measure, s.unit_mult, s.freq, s.source_primaire,
               s.document_id, s.localisation, count(o.serie_code) AS nb_observations,
               min(o.time_period) AS periode_debut, max(o.time_period) AS periode_fin
        FROM serie s LEFT JOIN observation o ON o.serie_code = s.code
        WHERE s.indicateur_id = %s GROUP BY s.code ORDER BY s.code""", (id_unique,))
    series = [{**r, "source": {"document_id": r["document_id"], "localisation": r["localisation"]}} for r in cur.fetchall()]

    cur.execute("SELECT niveau, message, to_jsonb(k)->>'code' AS code FROM controle_coherence k WHERE indicateur_id = %s ORDER BY id", (id_unique,))
    alertes = cur.fetchall()
    fiche_methodo = None
    if "type_agregation" in i:
        bases = i.get("bases_deduction") or {}
        fiche_methodo = {c: {"valeur": i[c], "statut": i[c + "_statut"], "base": bases.get(c)}
                         for c in ("numerateur", "denominateur", "sens_evolution", "type_agregation", "decalage_publication", "limites")}

    cur.execute("SELECT champ FROM v_metadonnees_a_completer WHERE id_unique = %s AND statut = 'MANQUANT' ORDER BY champ", (id_unique,))
    manquantes = [r["champ"] for r in cur.fetchall()]

    odd = []
    if _table_existe(cur, "indicateur_odd"):
        cur.execute("SELECT cible_odd, indicateur_odd, libelle_odd, via_noeud, statut, base, document_id, localisation "
                    "FROM indicateur_odd WHERE indicateur_id = %s ORDER BY cible_odd, indicateur_odd NULLS FIRST", (id_unique,))
        odd = [{"cible_odd": r["cible_odd"], "indicateur_odd": r["indicateur_odd"], "libelle_odd": r["libelle_odd"],
                "via_noeud": r["via_noeud"], "statut": r["statut"], "base": r["base"],
                "source": {"document_id": r["document_id"], "localisation": r["localisation"]} if r["document_id"] else None}
               for r in cur.fetchall()]

    ancrages, niveaux, resp = [], [], None
    if _table_existe(cur, "indicateur_ancrage"):
        cur.execute("""
            SELECT a.*, c.libelle AS cadre, n.libelle AS noeud, o.libelle AS org_libelle
            FROM indicateur_ancrage a JOIN cadre_strategique c ON c.id = a.cadre_id
            LEFT JOIN noeud_strategique n ON n.code = a.noeud_code
            LEFT JOIN organisation o ON o.code = a.responsable_collecte_code
            WHERE a.indicateur_id = %s
            ORDER BY array_position(ARRAY['DIRECTE','HERITEE','INDIRECTE'], a.type_contribution), a.cadre_id, a.noeud_code, a.id""", (id_unique,))
        for r in cur.fetchall():
            val = lambda p, t: ({"annee": r[p + "_annee"], "valeur": nombre(r[p + "_valeur"]), "valeur_texte": r[p + "_texte"], "type_valeur": t}
                                if (r[p + "_annee"] is not None or r[p + "_valeur"] is not None or r[p + "_texte"]) else None)
            ancrages.append({
                "cadre_id": r["cadre_id"], "cadre": r["cadre"], "noeud_code": r["noeud_code"], "noeud": r["noeud"], "role": r["role"],
                "type_contribution": r["type_contribution"], "statut": r["statut"], "niveau_planification": r["niveau_planification"],
                "echelon": r["echelon"], "valeur_reference": val("reference", "REFERENCE"), "derniere_cible": val("cible", r["cible_type"]),
                "nb_cibles": r["nb_cibles"], "via_indicateur": r["via_indicateur_id"], "base": r["base"],
                "responsable_collecte": ({"organisation": r["responsable_collecte_code"], "libelle": r["org_libelle"],
                                          "texte": r["responsable_collecte_texte"], "statut": r["responsable_collecte_statut"]}
                                         if r["responsable_collecte_statut"] else None)})
        cur.execute("SELECT niveau_planification AS niveau, type_contribution, cadres FROM v_niveaux_planification WHERE indicateur_id = %s "
                    "ORDER BY array_position(ARRAY['EXPLORATOIRE','STRATEGIQUE','OPERATIONNEL'], niveau_planification), "
                    "array_position(ARRAY['DIRECTE','HERITEE','INDIRECTE'], type_contribution)", (id_unique,))
        niveaux = cur.fetchall()
        cur.execute("SELECT libelle FROM organisation WHERE code = %s", (i.get("responsable_collecte_code"),))
        org = cur.fetchone()
        resp = {"organisation": i.get("responsable_collecte_code"), "libelle": org["libelle"] if org else None,
                "texte": i.get("responsable_collecte_texte"), "statut": i.get("responsable_collecte_statut")}

    return {
        "identifiant_demande": demande if demande != id_unique else None, "identifiants_fusionnes": fusionnes,
        "ancrages": ancrages, "niveaux_planification": niveaux, "responsable_collecte": resp,
        "chaine_rattachement": _chaines_rattachement(cur, id_unique) if ancrages else [],
        "correspondance_odd": odd,
        "id_unique": i["id_unique"], "libelle": i["libelle"], "agence": i["id_unique"].split("_")[1],
        "domaine": i["domaine"], "niveau_resultat": i["niveau_resultat"],
        "definition": {"valeur": i["definition"], "statut": i["definition_statut"], "source": prov.get("definition")},
        "formule_math": {"valeur": i["formule_math"], "statut": i["formule_statut"], "source": prov.get("formule_math")},
        "unit_measure": {"valeur": i["unit_measure"], "statut": i["unit_measure_statut"], "source": prov.get("unite")},
        "unit_mult": i["unit_mult"],
        "freq": {"valeur": i["freq"], "statut": i["freq_statut"], "base": i["freq_base"]},
        "niveau_planification": {"valeur": i["niveau_planification"], "statut": i["niveau_planification_statut"],
                                 "base": i["niveau_planification_base"]},
        "source_officielle": {"valeur": i["source_officielle"],
                              "statut": "MANQUANT" if i["source_officielle"] == MANQUANT else "SOURCE_DIRECTE",
                              "source": prov.get("source_officielle")},
        "structure_responsable": i["structure_responsable"], "date_maj": i["date_maj"],
        "libelles_source": libelles, "desagregation": desag, "tracabilite": tracabilite, "cibles": cibles,
        "conflits_arbitres": i["historique_conflits"] or [], "indicateurs_lies": lies, "series": series,
        "alertes": alertes, "metadonnees_manquantes": manquantes,
        "fiche_methodologique": fiche_methodo,
        "niveau_resultat_propose": ({"valeur": i["niveau_resultat_propose"], "statut": "DEDUIT", "base": i.get("niveau_resultat_propose_base")}
                                    if i.get("niveau_resultat_propose") else None),
        "completude": {"score": nombre(i.get("score_completude")), "champs_manquants": i.get("champs_manquants") or []} if "score_completude" in i else None,
        "fiche_internationale": next((fiche_internationale(o["indicateur_odd"], o["libelle_odd"], o["statut"], o["base"])
                                      for o in odd if o["indicateur_odd"]), None),
    }


# --- 3. Données SDMX-JSON ---------------------------------------------------------------
DIM_SERIE = [  # (id, nom, rôle, liste de codes)
    ("FREQ", "Fréquence", "FREQ", "cl_freq"),
    ("REF_AREA", "Zone de référence", "REF_AREA", "cl_area"),
    ("INDICATOR", "Indicateur", None, None),
    ("SERIES", "Série", None, None),
    ("SEX", "Sexe", None, "cl_sex"),
    ("AGE", "Âge", None, "cl_age"),
    ("VENTILATION", "Ventilation propre à la source", None, "cl_ventilation"),
]
ATT_SERIE = [  # (id, nom, dimensions de rattachement, liste de codes)
    ("UNIT_MEASURE", "Unité de mesure", ["INDICATOR", "SERIES"], "cl_unit_measure"),
    ("UNIT_MULT", "Multiplicateur d'unité", ["INDICATOR", "SERIES"], None),
    ("NIVEAU_PLANIFICATION", "Niveau de planification", ["INDICATOR"], "cl_niveau_planification"),
    ("SERIES_MATCH", "Correspondance série-indicateur", ["INDICATOR", "SERIES"], None),
    ("SOURCE_DETAIL", "Document source et localisation", ["INDICATOR", "SERIES"], None),
]


def _libelles(cur, table, codes):
    if not codes:
        return {}
    cur.execute(f"SELECT code, libelle FROM {table} WHERE code = ANY(%s)", (list(codes),))
    return {r["code"]: r["libelle"] for r in cur.fetchall()}


@app.get("/sdmx/data/{id_unique}", response_model=MessageSdmx, response_model_exclude_none=True, tags=["SDMX"],
         operation_id="lire_donnees_sdmx", summary="Observations d'un indicateur au format SDMX-JSON 2.0.0",
         description=(
             "Message de données SDMX-JSON 2.0.0 (vue v_sdmx_observation). Lecture : dans data.dataSets[0].series, "
             "chaque clé « a:b:c:d:e:f:g » donne les index des valeurs des dimensions de série "
             "(FREQ, REF_AREA, INDICATOR, SERIES, SEX, AGE, VENTILATION) dans data.structures[0].dimensions.series[n].values ; "
             "dans observations, la clé est l'index de TIME_PERIOD et la valeur vaut "
             "[OBS_VALUE, index de OBS_STATUS, COMMENT_OBS]. OBS_VALUE null = valeur manquante (OBS_STATUS = O). "
             "Si l'indicateur demandé n'a aucune série directe (indicateur de plan), la route bascule sur la série "
             "statistique liée dans indicateur_lien (lien VALIDE avant DEDUIT, IDENTIQUE avant PROCHE, puis score décroissant) : "
             "le champ serie_heritee_de nomme alors l'indicateur dont viennent les données et la dimension INDICATOR porte son identifiant. "
             "Ce champ racine est une extension hors schéma SDMX-JSON : la même information figure dans l'annotation standard "
             "« serie_heritee_de » de data.structures[0].annotations, et strict=true retire le champ racine. "
             "Répond 404 si l'indicateur est inconnu, s'il n'a ni série directe ni série liée, ou si aucune observation ne correspond aux filtres."),
         responses=ERREURS)
def lire_donnees_sdmx(
    id_unique: str = Path(description="Identifiant unique de l'indicateur.", pattern=MOTIF_ID, examples=["BF_MTDPCE_INF_001"]),
    ref_area: Optional[str] = Query(None, description="Zone(s) : BF (national), BF-01 à BF-13 (régions). Plusieurs valeurs séparées par des virgules.",
                                    examples=["BF,BF-01"]),
    time_period: Optional[str] = Query(None, description="Période exacte (2023) ou intervalle d'années début:fin (2019:2023).",
                                       pattern=r"^[0-9]{4}(-(Q[1-4]|S[12]|[0-9]{2}))?$|^[0-9]{4}:[0-9]{4}$", examples=["2019:2023"]),
    sex: Optional[str] = Query(None, description="Sexe : _T (total), M, F. Plusieurs valeurs séparées par des virgules.", examples=["_T"]),
    age: Optional[str] = Query(None, description="Âge : _T (total) ou code de cl_age. Plusieurs valeurs séparées par des virgules.", examples=["_T"]),
    strict: bool = Query(False, description="true : message strictement conforme au schéma SDMX-JSON. Le champ racine serie_heritee_de "
                                            "est alors omis ; l'information reste dans l'annotation « serie_heritee_de » de data.structures[0]."),
    cur=Depends(curseur),
):
    id_unique = _identifiant_actuel(cur, id_unique)
    cur.execute("SELECT libelle FROM indicateur WHERE id_unique = %s", (id_unique,))
    ind = cur.fetchone()
    if not ind:
        raise HTTPException(404, f"Indicateur inconnu : {id_unique}")

    # Bascule : pas de série directe -> série statistique de l'indicateur lié
    demande, heritage = id_unique, None
    cur.execute("SELECT 1 FROM serie WHERE indicateur_id = %s LIMIT 1", (id_unique,))
    if not cur.fetchone():
        ext = "l.statut, l.score" if _lien_etendu(cur) else "'VALIDE'::text AS statut, NULL::numeric AS score"
        cur.execute(f"""
            SELECT * FROM (
              SELECT l.indicateur_lie_id AS id_unique, x.libelle, l.relation, l.commentaire, {ext}
                FROM indicateur_lien l JOIN indicateur x ON x.id_unique = l.indicateur_lie_id
               WHERE l.indicateur_id = %s
                 AND EXISTS (SELECT 1 FROM serie s JOIN observation o ON o.serie_code = s.code
                              WHERE s.indicateur_id = l.indicateur_lie_id)) q
            ORDER BY (statut = 'VALIDE') DESC, (relation = 'IDENTIQUE') DESC, score DESC NULLS LAST, id_unique""", (id_unique,))
        lies = cur.fetchall()
        if not lies:
            raise HTTPException(404, f"Aucune série pour {id_unique} : ni série directe, ni série liée dans indicateur_lien.")
        heritage = {**lies[0], "score": nombre(lies[0]["score"]), "indicateur_demande": demande,
                    "autres_series_liees": [r["id_unique"] for r in lies[1:]]}
        id_unique = heritage["id_unique"]
        ind = {"libelle": heritage["libelle"]}

    conds, params = ['"INDICATOR" = %s'], [id_unique]
    for colonne, valeur in (("REF_AREA", ref_area), ("SEX", sex), ("AGE", age)):
        items = _liste(valeur)
        if items:
            conds.append(f'"{colonne}" = ANY(%s)')
            params.append(items)
    if time_period:
        if ":" in time_period:
            debut, fin = time_period.split(":")
            conds.append('left("TIME_PERIOD", 4) BETWEEN %s AND %s')
            params += [debut, fin]
        else:
            conds.append('"TIME_PERIOD" = %s')
            params.append(time_period)
    cur.execute('SELECT * FROM v_sdmx_observation WHERE ' + " AND ".join(conds) +
                ' ORDER BY "SERIES", "REF_AREA", "SEX", "AGE", "VENTILATION", "TIME_PERIOD"', params)
    lignes = cur.fetchall()
    if not lignes:
        raise HTTPException(404, f"Aucune observation pour {id_unique} avec ces filtres "
                                 + (f"(série liée à {demande}) " if heritage else "")
                                 + "(vérifier nb_observations dans GET /indicateurs).")

    # Valeurs distinctes de chaque composant, dans l'ordre d'apparition
    def index(valeurs, v):
        return valeurs.setdefault(v, len(valeurs))

    val_dim = {d[0]: {} for d in DIM_SERIE}
    val_att = {a[0]: {} for a in ATT_SERIE}
    val_temps, val_statut = {}, {}
    for p in sorted({l["TIME_PERIOD"] for l in lignes}):
        index(val_temps, p)
    series: Dict[str, dict] = {}
    for l in lignes:
        cle = ":".join(str(index(val_dim[d[0]], l[d[0]])) for d in DIM_SERIE)
        s = series.get(cle)
        if s is None:
            s = series[cle] = {
                "attributes": [None if l[a[0]] is None else index(val_att[a[0]], str(l[a[0]])) for a in ATT_SERIE],
                "observations": {}}
        s["observations"][str(val_temps[l["TIME_PERIOD"]])] = [
            nombre(l["OBS_VALUE"]), index(val_statut, l["OBS_STATUS"]), l["COMMENT_OBS"]]

    # Libellés des codes
    cur.execute("SELECT code, libelle FROM serie WHERE indicateur_id = %s", (id_unique,))
    noms = {"INDICATOR": {id_unique: ind["libelle"]}, "SERIES": {r["code"]: r["libelle"] for r in cur.fetchall()}}
    for ident, _, _, table in DIM_SERIE:
        if table:
            noms[ident] = _libelles(cur, table, val_dim[ident])
    for ident, _, _, table in ATT_SERIE:
        if table:
            noms[ident] = _libelles(cur, table, val_att[ident])
    noms["OBS_STATUS"] = _libelles(cur, "cl_obs_status", val_statut)

    def valeurs(ident, vals):
        """Valeur codée -> {id, name} ; valeur libre ou code hors motif SDMX ([MANQUANT]) -> {value}."""
        codes = noms.get(ident)
        return [{"id": v, "name": codes.get(v, MANQUANT)} if codes is not None and MOTIF_CODE_SDMX.fullmatch(v)
                else {"value": v} for v in vals]

    def periode(p):
        v = {"id": p, "name": p}
        if re.fullmatch(r"[0-9]{4}", p):
            v["start"], v["end"] = f"{p}-01-01T00:00:00Z", f"{p}-12-31T23:59:59Z"
        return v

    urn = f"urn:sdmx:org.sdmx.infomodel.datastructure.Dataflow={DATAFLOW}"
    structure = {
        "name": "Référentiel national d'indicateurs — observations",
        "links": [{"urn": urn, "rel": "dataflow"}],
        "dataSets": [0],
        "dimensions": {
            "dataSet": [],
            "series": [{"id": ident, "name": nom, "keyPosition": k, "roles": [role] if role else None,
                        "values": valeurs(ident, val_dim[ident])}
                       for k, (ident, nom, role, _) in enumerate(DIM_SERIE)],
            "observation": [{"id": "TIME_PERIOD", "name": "Période", "keyPosition": len(DIM_SERIE),
                             "roles": ["TIME_PERIOD"], "values": [periode(p) for p in val_temps]}],
        },
        "measures": {"observation": [{"id": "OBS_VALUE", "name": "Valeur observée", "roles": ["OBS_VALUE"]}]},
        "attributes": {
            "dataSet": [], "dimensionGroup": [],
            "series": [{"id": ident, "name": nom, "relationship": {"dimensions": dims},
                        "values": valeurs(ident, val_att[ident])} for ident, nom, dims, _ in ATT_SERIE],
            "observation": [
                {"id": "OBS_STATUS", "name": "Statut de l'observation", "relationship": {"observation": {}},
                 "values": valeurs("OBS_STATUS", val_statut)},
                {"id": "COMMENT_OBS", "name": "Commentaire sur l'observation", "relationship": {"observation": {}}},
            ],
        },
    }
    if heritage:
        detail = f"lien {heritage['relation']}, {heritage['statut']}" + (f", score {heritage['score']:.2f}" if heritage["score"] is not None else "")
        structure["annotations"] = [{"id": "serie_heritee_de", "title": heritage["id_unique"], "type": "RNI_SERIE_HERITEE",
                                     "text": f"Données de {heritage['id_unique']} ({detail}) renvoyées pour {demande}, qui n'a pas de série directe."}]
    return {
        "meta": {"schema": SDMX_JSON_SCHEMA, "id": "RNI_" + uuid.uuid4().hex.upper(),
                 "prepared": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "test": False,
                 "contentLanguages": ["fr"], "sender": {"id": "BF_MTDPCE", "name": "MTDPCE/DGESS"}},
        "data": {"structures": [structure],
                 "dataSets": [{"structure": 0, "action": "Information", "links": [{"urn": urn, "rel": "dataflow"}],
                               "series": series, **({"annotations": [0]} if heritage else {})}]},
        "serie_heritee_de": None if strict else heritage,
    }


# --- 3 bis. Organisations et taux d'exécution (modèle 1.5.0) -----------------------------
@app.get("/organisations", response_model=ListeOrganisations, tags=["Gouvernance"], operation_id="lire_organisations",
         summary="Institutions et historique de leurs sigles", responses={503: ERREURS[503]})
def lire_organisations(
    type: Optional[str] = Query(None, description="MINISTERE, STRUCTURE_RATTACHEE, DIRECTION, PROJET ou EXTERNE."),
    sigle: Optional[str] = Query(None, description="Sigle actuel ou ancien (ex. MDENP renvoie le MTDPCE).", examples=["MDENP"]),
    cur=Depends(curseur),
):
    if not _table_existe(cur, "organisation_sigle"):
        return {"total": 0, "organisations": []}
    conds, params = [], []
    if type:
        conds.append("o.type = %s")
        params.append(type.strip().upper())
    if sigle:
        conds.append("EXISTS (SELECT 1 FROM organisation_sigle g WHERE g.organisation_code = o.code AND upper(g.sigle) = %s)")
        params.append(sigle.strip().upper())
    ou = ("WHERE " + " AND ".join(conds)) if conds else ""
    cur.execute(f"""
        SELECT o.code, o.libelle, o.sigle_actuel, o.type, o.rattachement_code AS rattachement,
               (SELECT count(*) FROM indicateur i WHERE i.responsable_collecte_code = o.code) AS nb_indicateurs
        FROM organisation o {ou} ORDER BY array_position(ARRAY['MINISTERE','STRUCTURE_RATTACHEE','DIRECTION','PROJET','EXTERNE','AUTRE'], o.type), o.code""", params)
    orgs = cur.fetchall()
    cur.execute("SELECT organisation_code, sigle, libelle, periode_debut, periode_fin, etat, document_id, localisation, note "
                "FROM organisation_sigle ORDER BY organisation_code, periode_debut NULLS LAST, sigle")
    sigles = {}
    for r in cur.fetchall():
        sigles.setdefault(r["organisation_code"], []).append({
            "sigle": r["sigle"], "libelle": r["libelle"], "periode_debut": r["periode_debut"], "periode_fin": r["periode_fin"], "etat": r["etat"],
            "note": r["note"], "source": {"document_id": r["document_id"], "localisation": r["localisation"]} if r["document_id"] else None})
    return {"total": len(orgs), "organisations": [{**o, "sigles": sigles.get(o["code"], [])} for o in orgs]}


@app.get("/gouvernance/execution", response_model=Execution, tags=["Gouvernance"], operation_id="lire_taux_execution",
         summary="Dernière observation rapportée à la cible, par ancrage (liens validés seulement)", responses={503: ERREURS[503]})
def lire_taux_execution(
    cadre_id: Optional[str] = Query(None, description="Restreint à un cadre (ex. PAM_2026_2028)."),
    comparable: Optional[bool] = Query(None, description="true : seulement les lignes dont le taux est calculable."),
    indicateur: Optional[str] = Query(None, description="Restreint à un indicateur de plan (id_unique).", pattern=MOTIF_ID),
    cur=Depends(curseur),
):
    if not _table_existe(cur, "indicateur_ancrage"):
        return {"total": 0, "comparables": 0, "lignes": []}
    conds, params = [], []
    if cadre_id:
        conds.append("cadre_id = %s")
        params.append(cadre_id.strip().upper())
    if comparable is not None:
        conds.append("comparable = %s")
        params.append(comparable)
    if indicateur:
        conds.append("indicateur_id = %s")
        params.append(_identifiant_actuel(cur, indicateur))
    ou = ("WHERE " + " AND ".join(conds)) if conds else ""
    cur.execute(f"SELECT * FROM v_taux_execution {ou} ORDER BY comparable DESC, indicateur_id, cadre_id, noeud_code, indicateur_serie_id", params)
    lignes = [{k: nombre(v) for k, v in r.items()} for r in cur.fetchall()]
    return {"total": len(lignes), "comparables": sum(1 for l in lignes if l["comparable"]), "lignes": lignes}


# --- 3 bis. Export SDMX-CSV -------------------------------------------------------------
COLONNES_SDMX_CSV = ["DATAFLOW", "FREQ", "REF_AREA", "INDICATOR", "SERIES", "SEX", "AGE", "VENTILATION", "TIME_PERIOD", "OBS_VALUE",
                     "UNIT_MEASURE", "UNIT_MULT", "OBS_STATUS", "NIVEAU_PLANIFICATION", "SERIES_MATCH", "SOURCE_DETAIL", "COMMENT_OBS"]


@app.get("/sdmx/export.csv", tags=["SDMX"], operation_id="exporter_sdmx_csv",
         summary="Toutes les observations au format SDMX-CSV (téléchargement)",
         description=(
             "Fichier SDMX-CSV 1.0 lu dans la vue v_sdmx_observation : une ligne par observation, première colonne DATAFLOW "
             "(BF_MTDPCE:DF_RNI(1.0)), puis les dimensions FREQ, REF_AREA, INDICATOR, SERIES, SEX, AGE, VENTILATION, TIME_PERIOD, "
             "la mesure OBS_VALUE et les attributs UNIT_MEASURE, UNIT_MULT, OBS_STATUS, NIVEAU_PLANIFICATION, SERIES_MATCH, "
             "SOURCE_DETAIL, COMMENT_OBS. Séparateur virgule, UTF-8, valeur manquante = champ vide. Sans filtre : tout le référentiel."),
         response_class=StreamingResponse,
         responses={200: {"content": {"application/vnd.sdmx.data+csv": {}}, "description": "Fichier SDMX-CSV."}, 404: ERREURS[404], 503: ERREURS[503]})
def exporter_sdmx_csv(
    indicateur: Optional[str] = Query(None, description="Restreint à un indicateur (id_unique).", pattern=MOTIF_ID, examples=["BF_MTDPCE_INF_144"]),
    domaine: Optional[Domaine] = Query(None, description="Restreint à un domaine."),
    time_period: Optional[str] = Query(None, description="Période exacte (2023) ou intervalle d'années début:fin (2019:2023).",
                                       pattern=r"^[0-9]{4}(-(Q[1-4]|S[12]|[0-9]{2}))?$|^[0-9]{4}:[0-9]{4}$", examples=["2019:2023"]),
    cur=Depends(curseur),
):
    conds, params = [], []
    if indicateur:
        conds.append('v."INDICATOR" = %s')
        params.append(_identifiant_actuel(cur, indicateur))
    if domaine:
        conds.append("split_part(v.\"INDICATOR\", '_', 3) = %s")
        params.append(domaine.value)
    if time_period and ":" in time_period:
        conds.append('left(v."TIME_PERIOD", 4) BETWEEN %s AND %s')
        params += time_period.split(":")
    elif time_period:
        conds.append('v."TIME_PERIOD" = %s')
        params.append(time_period)
    cur.execute("SELECT " + ", ".join(f'v."{c}"' for c in COLONNES_SDMX_CSV) + " FROM v_sdmx_observation v "
                + ("WHERE " + " AND ".join(conds) if conds else "")
                + ' ORDER BY v."INDICATOR", v."SERIES", v."REF_AREA", v."SEX", v."AGE", v."VENTILATION", v."TIME_PERIOD"', params)
    lignes = cur.fetchall()
    if not lignes:
        raise HTTPException(404, "Aucune observation ne correspond aux filtres.")
    tampon = io.StringIO()
    w = csv.writer(tampon, lineterminator="\r\n")
    w.writerow(COLONNES_SDMX_CSV)
    for r in lignes:
        w.writerow(["" if r[c] is None else nombre(r[c]) for c in COLONNES_SDMX_CSV])
    nom = "sdmx_" + (params[0] if indicateur else domaine.value if domaine else "referentiel_mtdpce") + ".csv"
    return StreamingResponse(iter([tampon.getvalue().encode("utf-8")]), media_type="application/vnd.sdmx.data+csv; version=1.0.0; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{nom}"', "X-Total-Observations": str(len(lignes))})


# --- 3 ter. Validation des rapprochements -----------------------------------------------
FICHIER_DECISIONS = "reconciliation_decisions.csv"
COLONNES_DECISIONS = ["ID_plan", "Libellé_plan", "ID_série", "Libellé_série", "Relation", "Score", "Mots_clés", "Décision", "Observation"]
A_PROPAGER = ("Le statut du lien et le taux d'exécution sont à jour dans la base. Pour mettre à jour les rattachements hérités "
              "par la série : python lancer.py --rapprocher --charger")


def _lire_decisions():
    """Lignes de reconciliation_decisions.csv, dans l'ordre du fichier. [] s'il est absent."""
    chemin = pathlib.Path(__file__).resolve().with_name(FICHIER_DECISIONS)
    if not chemin.exists():
        return chemin, []
    with outils_csv.ouvrir_csv(chemin, strict=False) as f:
        return chemin, [dict(r) for r in csv.DictReader(f, delimiter=";")]


def _decision_lue(ligne):
    d = _norm_py(ligne.get("Décision") or "").strip().upper()
    return d if d in ("VALIDE", "REJETE") else None


def _connexion_ecriture():
    """Connexion distincte du pool (lui est en lecture seule), ouverte le temps d'une décision."""
    try:
        return psycopg2.connect(host=HOTE, port=PORT, dbname=BASE, user=UTILISATEUR, password=MOT_DE_PASSE, connect_timeout=10,
                                options=f"-c search_path={SCHEMA},public")
    except psycopg2.Error as e:
        raison = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        raise HTTPException(503, f"Base PostgreSQL injoignable ({HOTE}:{PORT}/{BASE}) : {raison}")


@app.get("/gouvernance/liens", response_model=ListeLiens, tags=["Gouvernance"], operation_id="lire_liens_rapprochement",
         summary="Liens entre indicateurs de plan et séries statistiques, avec leur décision", responses={503: ERREURS[503]})
def lire_liens_rapprochement(
    statut: Optional[str] = Query(None, description="DEDUIT (à trancher), VALIDE ou REJETE.", pattern="^(DEDUIT|VALIDE|REJETE)$", examples=["DEDUIT"]),
    cur=Depends(curseur),
):
    chemin, lignes = _lire_decisions()
    fichier = {(l.get("ID_plan", "").strip(), l.get("ID_série", "").strip()): l for l in lignes}
    cur.execute("""SELECT l.indicateur_id, a.libelle, a.unit_measure AS unite, l.indicateur_lie_id, b.libelle AS libelle_lie,
                          b.unit_measure AS unite_liee, l.relation, l.statut, l.score, l.mots_cles
                   FROM indicateur_lien l JOIN indicateur a ON a.id_unique = l.indicateur_id JOIN indicateur b ON b.id_unique = l.indicateur_lie_id""")
    liens, vus = [], set()
    for r in cur.fetchall():
        cle = (r["indicateur_id"], r["indicateur_lie_id"])
        vus.add(cle)
        l = fichier.get(cle)
        liens.append(dict(r, score=nombre(r["score"]), decision=_decision_lue(l) if l else None,
                          observation=(l.get("Observation") or "").strip() or None if l else None,
                          modifiable=r["statut"] == "DEDUIT" or l is not None))
    rejetes = [(cle, l) for cle, l in fichier.items() if cle not in vus and _decision_lue(l) == "REJETE"]
    if rejetes:                                              # liens retirés de la base : rappelés depuis le fichier de décisions
        cur.execute("SELECT id_unique, unit_measure FROM indicateur WHERE id_unique = ANY(%s)", ([x for cle, _ in rejetes for x in cle],))
        unites = {r["id_unique"]: r["unit_measure"] for r in cur.fetchall()}
        for cle, l in rejetes:
            if cle[0] not in unites or cle[1] not in unites:
                continue
            try:
                score = float((l.get("Score") or "").replace(",", "."))
            except ValueError:
                score = None
            liens.append({"indicateur_id": cle[0], "libelle": l.get("Libellé_plan", ""), "unite": unites[cle[0]], "indicateur_lie_id": cle[1],
                          "libelle_lie": l.get("Libellé_série", ""), "unite_liee": unites[cle[1]], "relation": l.get("Relation") or "PROCHE",
                          "statut": "REJETE", "score": score, "mots_cles": [m.strip() for m in (l.get("Mots_clés") or "").split(",") if m.strip()],
                          "decision": "REJETE", "observation": (l.get("Observation") or "").strip() or None, "modifiable": True})
    par_statut: Dict[str, int] = {}
    for l in liens:
        par_statut[l["statut"]] = par_statut.get(l["statut"], 0) + 1
    if statut:
        liens = [l for l in liens if l["statut"] == statut]
    liens.sort(key=lambda l: (-(l["score"] if l["score"] is not None else 2), l["indicateur_id"], l["indicateur_lie_id"]))
    return {"total": len(liens), "par_statut": par_statut, "fichier_decisions": chemin.name if chemin.exists() else None,
            "ecriture_protegee": bool(os.environ.get("RNI_JETON_ADMIN")), "liens": liens}


@app.patch("/gouvernance/liens", response_model=ResultatDecisionLien, tags=["Gouvernance"], operation_id="decider_lien_rapprochement",
           summary="Valider ou rejeter un lien proposé (seule écriture de l'API)",
           description=(
               "Applique la décision de l'administrateur du référentiel à un lien proposé par le rapprochement. VALIDE : le lien passe "
               "au statut VALIDE dans indicateur_lien. REJETE : le lien est retiré de la base. A_REVOIR : la décision est annulée, le lien "
               "redevient DEDUIT. La décision est écrite d'abord dans reconciliation_decisions.csv, que relit "
               "05_reconciliation_semantique.py : elle survit ainsi au rechargement de la base. Un lien validé lors du pilote n'est pas "
               "modifiable ici. Si la variable RNI_JETON_ADMIN est définie, l'en-tête X-Jeton-Admin doit la reprendre."),
           responses={403: {"model": Erreur, "description": "Jeton d'administration absent ou faux."}, 404: ERREURS[404],
                      409: {"model": Erreur, "description": "Lien non modifiable, ou fichier de décisions verrouillé."}, 503: ERREURS[503]})
def decider_lien_rapprochement(demande: DemandeDecisionLien, x_jeton_admin: Optional[str] = Header(None)):
    jeton = os.environ.get("RNI_JETON_ADMIN")
    if jeton and x_jeton_admin != jeton:
        raise HTTPException(403, "Jeton d'administration absent ou faux (en-tête X-Jeton-Admin).")
    cle = (demande.indicateur_id, demande.indicateur_lie_id)
    chemin, lignes = _lire_decisions()
    ligne = next((l for l in lignes if (l.get("ID_plan", "").strip(), l.get("ID_série", "").strip()) == cle), None)
    cx = _connexion_ecriture()
    try:
        with cx, cx.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT relation, statut, score, mots_cles, commentaire FROM indicateur_lien WHERE indicateur_id = %s AND indicateur_lie_id = %s FOR UPDATE", cle)
            lien = cur.fetchone()
            if lien is None and ligne is None:
                raise HTTPException(404, f"Lien {cle[0]} / {cle[1]} inconnu.")
            if ligne is None and lien["statut"] != "DEDUIT":
                raise HTTPException(409, "Lien validé lors du pilote : il ne se modifie pas ici.")
            if ligne is None:                                # lien proposé absent du fichier : sa ligne est créée
                cur.execute("SELECT id_unique, libelle FROM indicateur WHERE id_unique = ANY(%s)", (list(cle),))
                noms = {r["id_unique"]: r["libelle"] for r in cur.fetchall()}
                ligne = dict(zip(COLONNES_DECISIONS, [cle[0], noms.get(cle[0], ""), cle[1], noms.get(cle[1], ""), lien["relation"],
                                                      str(nombre(lien["score"]) if lien["score"] is not None else "").replace(".", ","),
                                                      ", ".join(lien["mots_cles"] or []), "", ""]))
                lignes.append(ligne)
            decision = demande.decision.value
            ligne["Décision"] = "" if decision == "A_REVOIR" else decision
            ligne["Observation"] = (demande.observation or "").replace("\n", " ").strip() if decision != "A_REVOIR" else ""
            note = f" Validé à la relecture ({FICHIER_DECISIONS})" + (f" : {ligne['Observation']}" if ligne["Observation"] else "") + "."
            if decision == "REJETE":
                cur.execute("DELETE FROM indicateur_lien WHERE indicateur_id = %s AND indicateur_lie_id = %s", cle)
                statut = "REJETE"
            elif lien is None:                               # lien rejeté auparavant : rétabli depuis le fichier de décisions
                cur.execute("SELECT count(*) AS n FROM indicateur WHERE id_unique = ANY(%s)", (list(cle),))
                if cur.fetchone()["n"] != 2:
                    raise HTTPException(404, "L'un des deux indicateurs n'existe plus dans la base.")
                try:
                    score = float((ligne.get("Score") or "").replace(",", "."))
                except ValueError:
                    score = None
                statut = "VALIDE" if decision == "VALIDE" else "DEDUIT"
                cur.execute("""INSERT INTO indicateur_lien (indicateur_id, indicateur_lie_id, relation, commentaire, statut, score, methode, mots_cles)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                            (cle[0], cle[1], ligne.get("Relation") if ligne.get("Relation") in ("IDENTIQUE", "PROCHE") else "PROCHE",
                             ("Lien rétabli depuis le fichier de décisions." + (note if statut == "VALIDE" else " À valider.")), statut, score,
                             "TFIDF_COSINUS+MOTS_CLES_METIER", [m.strip() for m in (ligne.get("Mots_clés") or "").split(",") if m.strip()]))
            elif decision == "VALIDE":
                cur.execute("UPDATE indicateur_lien SET statut = 'VALIDE', commentaire = %s WHERE indicateur_id = %s AND indicateur_lie_id = %s",
                            (((lien["commentaire"] or "").replace(" À valider.", "") + note).strip(),) + cle)
                statut = "VALIDE"
            else:                                            # A_REVOIR sur un lien présent : il redevient une proposition
                cur.execute("UPDATE indicateur_lien SET statut = 'DEDUIT', commentaire = %s WHERE indicateur_id = %s AND indicateur_lie_id = %s",
                            ((re.sub(r" Validé à la relecture \([^)]*\)[^.]*\.", "", lien["commentaire"] or "").strip() + " À valider.").strip(),) + cle)
                statut = "DEDUIT"
            try:                                             # le fichier est écrit avant la validation de la transaction
                with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f, delimiter=";")
                    w.writerow(COLONNES_DECISIONS)
                    w.writerows([[l.get(c, "") or "" for c in COLONNES_DECISIONS] for l in lignes])
            except OSError as e:
                raise HTTPException(409, f"{FICHIER_DECISIONS} ne peut pas être écrit ({type(e).__name__}) : le fermer s'il est ouvert dans "
                                         "un tableur, puis recommencer. Aucune modification n'a été faite.")
    except psycopg2.Error as e:
        raise HTTPException(500, f"Erreur PostgreSQL : {str(e).strip().splitlines()[0]}")
    finally:
        cx.close()
    return {"indicateur_id": cle[0], "indicateur_lie_id": cle[1], "decision": demande.decision.value, "statut": statut,
            "fichier_decisions": FICHIER_DECISIONS, "a_propager": A_PROPAGER}


# --- 3 quater. Dédoublonnage (modèle 1.6.0) ----------------------------------------------
FICHIER_DEDOUBLONNAGE = "10_dedoublonnage_decisions.csv"


@app.get("/gouvernance/dedoublonnage", response_model=Dedoublonnage, tags=["Gouvernance"], operation_id="lire_dedoublonnage",
         summary="Identifiants regroupés par le dédoublonnage et paires à trancher", responses={503: ERREURS[503]})
def lire_dedoublonnage(cur=Depends(curseur)):
    cur.execute("SELECT count(*) AS n FROM indicateur")
    total = cur.fetchone()["n"]
    groupes = []
    if _table_existe(cur, "indicateur_alias"):
        cur.execute("SELECT * FROM v_dedoublonnage ORDER BY nb_identifiants_fusionnes DESC, id_unique")
        groupes = [{k: nombre(v) for k, v in r.items()} for r in cur.fetchall()]
    paires, decidees, chemin = [], [], pathlib.Path(__file__).resolve().with_name(FICHIER_DEDOUBLONNAGE)
    if chemin.exists():
        with outils_csv.ouvrir_csv(chemin, strict=False) as f:
            for r in csv.DictReader(f, delimiter=";"):
                a_valider = r.get("Classement") == "A_VALIDER"
                if a_valider or (r.get("Décision") or "").strip():
                    try:
                        score = float((r.get("Score") or "").replace(",", "."))
                    except ValueError:
                        score = None
                    (paires if a_valider else decidees).append({
                        "id_a": r.get("ID_conservé", ""), "libelle_a": r.get("Libellé_conservé", ""), "id_b": r.get("ID_comparé", ""),
                        "libelle_b": r.get("Libellé_comparé", ""), "score": score, "dimension": r.get("Dimension") or None,
                        "motif": r.get("Motif") or None, "decision": (r.get("Décision") or "").strip() or None, "classement": r.get("Classement") or None,
                        "observation": (r.get("Observation") or "").strip() or None, "unite_a": r.get("Unité_conservé") or None,
                        "unite_b": r.get("Unité_comparé") or None})
    return {"indicateurs": total, "identifiants_fusionnes": sum(g["nb_identifiants_fusionnes"] for g in groupes),
            "doublons_exacts": sum(g["nb_doublons_exacts"] for g in groupes), "variantes_desagregees": sum(g["nb_variantes_desagregees"] for g in groupes),
            "groupes": groupes, "fichier_arbitrage": chemin.name if chemin.exists() else None, "paires_a_valider": paires,
            "paires_decidees": decidees, "ecriture_protegee": bool(os.environ.get("RNI_JETON_ADMIN"))}


A_APPLIQUER = "La décision est enregistrée dans le fichier d'arbitrage. Pour qu'elle modifie le référentiel : python lancer.py --rapprocher --charger"


@app.patch("/gouvernance/dedoublonnage", response_model=ResultatDecisionPaire, tags=["Gouvernance"], operation_id="decider_paire_dedoublonnage",
           summary="Décider d'une paire d'indicateurs proches (fusionner ou garder distincts)",
           description=(
               "Écrit la décision de l'administrateur dans la colonne Décision de 10_dedoublonnage_decisions.csv : FUSIONNER, DISTINCT, ou "
               "A_REVOIR pour l'annuler. La base n'est pas modifiée : une fusion déplace des observations et retire un identifiant, ce que "
               "fait 05_reconciliation_semantique.py à sa prochaine exécution. Si la variable RNI_JETON_ADMIN est définie, l'en-tête "
               "X-Jeton-Admin doit la reprendre."),
           responses={403: {"model": Erreur, "description": "Jeton d'administration absent ou faux."}, 404: ERREURS[404],
                      409: {"model": Erreur, "description": "Fichier d'arbitrage verrouillé."}})
def decider_paire_dedoublonnage(demande: DemandeDecisionPaire, x_jeton_admin: Optional[str] = Header(None)):
    jeton = os.environ.get("RNI_JETON_ADMIN")
    if jeton and x_jeton_admin != jeton:
        raise HTTPException(403, "Jeton d'administration absent ou faux (en-tête X-Jeton-Admin).")
    chemin = pathlib.Path(__file__).resolve().with_name(FICHIER_DEDOUBLONNAGE)
    if not chemin.exists():
        raise HTTPException(404, f"{FICHIER_DEDOUBLONNAGE} est absent : lancer d'abord python lancer.py --rapprocher")
    with outils_csv.ouvrir_csv(chemin, strict=False) as f:
        lecteur = csv.DictReader(f, delimiter=";")
        colonnes, lignes = lecteur.fieldnames, list(lecteur)
    paire = {demande.id_a, demande.id_b}
    ligne = next((l for l in lignes if {(l.get("ID_conservé") or "").strip(), (l.get("ID_comparé") or "").strip()} == paire), None)
    if ligne is None or len(paire) != 2:
        raise HTTPException(404, f"Paire {demande.id_a} / {demande.id_b} absente de {FICHIER_DEDOUBLONNAGE}.")
    decision = demande.decision.value
    ligne["Décision"] = "" if decision == "A_REVOIR" else decision
    ligne["Observation"] = "" if decision == "A_REVOIR" else (demande.observation or "").replace("\n", " ").strip()
    try:
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(colonnes)
            w.writerows([[l.get(c, "") or "" for c in colonnes] for l in lignes])
    except OSError as e:
        raise HTTPException(409, f"{FICHIER_DEDOUBLONNAGE} ne peut pas être écrit ({type(e).__name__}) : le fermer s'il est ouvert dans "
                                 "un tableur, puis recommencer. Aucune modification n'a été faite.")
    return {"id_a": demande.id_a, "id_b": demande.id_b, "decision": decision, "fichier_arbitrage": FICHIER_DEDOUBLONNAGE, "a_appliquer": A_APPLIQUER}


# --- 4. Audit de gouvernance ------------------------------------------------------------
@app.get("/listes-de-codes", response_model=ListesDeCodes, tags=["SDMX"], operation_id="lire_listes_de_codes",
         summary="Listes de codes du référentiel et correspondance avec les listes officielles (SDMX, IAEG-SDGs, ISO)",
         responses={503: ERREURS[503]})
def lire_listes_de_codes(
    concept: Optional[str] = Query(None, description="Restreint à un concept SDMX (ex. UNIT_MEASURE).", examples=["UNIT_MEASURE"]),
    statut: Optional[str] = Query(None, description="IDENTIQUE, CORRESPONDANCE ou LOCAL.", examples=["LOCAL"]),
    cur=Depends(curseur),
):
    if not _table_existe(cur, "cl_correspondance"):
        return {"total": 0, "par_statut": {}, "codes": []}
    conds, params = [], []
    if concept:
        conds.append("concept = %s"); params.append(concept.strip().upper())
    if statut:
        conds.append("statut = %s"); params.append(statut.strip().upper())
    cur.execute("SELECT concept, code, libelle, role, liste_officielle, agence, version, code_officiel, statut, utilise, note "
                "FROM cl_correspondance " + ("WHERE " + " AND ".join(conds) if conds else "") + " ORDER BY concept, code", params)
    codes = cur.fetchall()
    par_statut: Dict[str, int] = {}
    for c in codes:
        par_statut[c["statut"]] = par_statut.get(c["statut"], 0) + 1
    return {"total": len(codes), "par_statut": par_statut, "codes": codes}


@app.get("/gouvernance/audit", response_model=Audit, tags=["Gouvernance"], operation_id="auditer_gouvernance",
         summary="Alertes de cohérence et métadonnées [MANQUANT] par domaine", responses={503: ERREURS[503]})
def auditer_gouvernance(
    domaine: Optional[Domaine] = Query(None, description="Restreint l'audit à un domaine (code sur 3 lettres).", examples=["INF"]),
    niveau: Optional[NiveauAlerte] = Query(None, description="Restreint les alertes à un niveau."),
    detail: bool = Query(True, description="false : synthèse par domaine sans la liste des indicateurs incomplets."),
    cur=Depends(curseur),
):
    dom = domaine.value if domaine else None
    f_dom, p_dom = ("AND i.domaine = %s", [dom]) if dom else ("", [])

    cur.execute(f"SELECT i.domaine, count(*) AS n FROM indicateur i WHERE true {f_dom} GROUP BY i.domaine", p_dom)
    nb_par_domaine = {r["domaine"]: r["n"] for r in cur.fetchall()}

    f_niv, p_niv = ("AND k.niveau = %s", [niveau.value]) if niveau else ("", [])
    cur.execute(f"""
        SELECT k.indicateur_id AS id_unique, i.libelle, i.domaine, k.niveau, k.message, to_jsonb(k)->>'code' AS code
        FROM controle_coherence k JOIN indicateur i ON i.id_unique = k.indicateur_id
        WHERE true {f_dom} {f_niv} ORDER BY k.niveau, i.domaine, k.indicateur_id, k.id""", p_dom + p_niv)
    alertes = cur.fetchall()
    par_niveau: Dict[str, int] = {}
    for a in alertes:
        par_niveau[a["niveau"]] = par_niveau.get(a["niveau"], 0) + 1

    cur.execute(f"""
        SELECT i.domaine, v.id_unique, v.champ
        FROM v_metadonnees_a_completer v JOIN indicateur i ON i.id_unique = v.id_unique
        WHERE v.statut = 'MANQUANT' {f_dom} ORDER BY i.domaine, v.id_unique, v.champ""", p_dom)
    domaines: Dict[str, dict] = {d: {"par_champ": {}, "inds": {}} for d in nb_par_domaine}
    total_champ: Dict[str, int] = {}
    for r in cur.fetchall():
        d = domaines.setdefault(r["domaine"], {"par_champ": {}, "inds": {}})
        d["par_champ"][r["champ"]] = d["par_champ"].get(r["champ"], 0) + 1
        d["inds"].setdefault(r["id_unique"], []).append(r["champ"])
        total_champ[r["champ"]] = total_champ.get(r["champ"], 0) + 1

    manquantes = [{
        "domaine": code, "nb_indicateurs": nb_par_domaine.get(code, 0),
        "nb_indicateurs_incomplets": len(d["inds"]),
        "nb_metadonnees_manquantes": sum(d["par_champ"].values()),
        "par_champ": dict(sorted(d["par_champ"].items())),
        "indicateurs": [{"id_unique": k, "champs": v} for k, v in d["inds"].items()] if detail else [],
    } for code, d in sorted(domaines.items())]

    cur.execute("SELECT round(avg((to_jsonb(i)->>'score_completude')::numeric), 1) AS s FROM indicateur i")
    score_moyen = nombre(cur.fetchone()["s"])
    cur.execute("SELECT to_jsonb(i)->>'niveau_resultat_propose' AS n, count(*) AS c FROM indicateur i GROUP BY 1")
    proposes = {r["n"]: r["c"] for r in cur.fetchall() if r["n"]}
    redaction: Dict[str, int] = {}
    for a in alertes:
        if a.get("code"):
            redaction[a["code"]] = redaction.get(a["code"], 0) + 1
    return {
        "synthese": {
            "score_completude_moyen": score_moyen, "nb_controles_redaction": redaction, "nb_niveaux_proposes": proposes,
            "nb_indicateurs": sum(nb_par_domaine.values()),
            "nb_alertes": len(alertes), "nb_alertes_par_niveau": par_niveau,
            "nb_indicateurs_incomplets": sum(m["nb_indicateurs_incomplets"] for m in manquantes),
            "nb_metadonnees_manquantes": sum(total_champ.values()),
            "par_champ": dict(sorted(total_champ.items())),
        },
        "alertes": alertes,
        "metadonnees_manquantes": manquantes,
    }


# ----------------------------------------------------------------------------------------
# LANCEMENT : http://127.0.0.1:8000  (documentation : /docs)
# ----------------------------------------------------------------------------------------
if __name__ == "__main__":
    if not MOT_DE_PASSE:
        sys.exit("ERREUR : mot de passe PostgreSQL absent. Créer le fichier .env à côté des scripts (copie de env.exemple) avec la ligne PGPASSWORD=..., ou lancer : python lancer.py")
    uvicorn.run(app, host=API_HOTE, port=API_PORT)
