#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
01_charger_postgres.py — Chargement de referentiel_reconcilie.json dans PostgreSQL.

Prérequis :
  - base referentiel_national créée et 03_referentiel_postgresql.sql déjà exécuté (schéma rni) ;
  - pilote Python : pip install "psycopg[binary]"   (ou : pip install psycopg2-binary).

Usage : python 01_charger_postgres.py   (relançable : les tables de données sont vidées avant insertion)

Étapes :
  1. Connexion à postgresql://postgres:***@localhost:5432/referentiel_national. Le mot de passe est lu dans le
     fichier .env voisin (PGPASSWORD=... ; modèle : env.exemple). PGHOST, PGPORT, PGDATABASE, PGUSER sont facultatifs.
  2. TRUNCATE ... RESTART IDENTITY CASCADE des tables de données. Les listes de codes cl_* remplies
     par le 03 sont conservées et complétées (ON CONFLICT DO NOTHING) avec les codes du JSON.
  3. Insertion dans l'ordre des clés étrangères, en une seule transaction (échec = base inchangée).
  4. Bilan SELECT COUNT(*) par table, comparé au JSON.

Correspondances JSON -> modèle 03 :
  - historique_conflits : colonne jsonb indicateur.historique_conflits (lecture : vue v_historique_conflits).
  - organisations -> organisation + organisation_sigle ; indicateurs[].ancrages -> indicateur_ancrage ; échelon des cadres,
    responsable de collecte, vues v_niveaux_planification et v_taux_execution (version 1.5.0, mise à niveau automatique).
  - fiche méthodologique, niveau proposé, score de complétude -> colonnes de indicateur ; code des contrôles de rédaction ->
    controle_coherence.code ; vue v_completude (version 1.7.0, mise à niveau automatique).
  - indicateurs[].identifiants_fusionnes -> indicateur_alias, vue v_dedoublonnage (version 1.6.0, mise à niveau automatique).
  - listes_de_codes -> cl_correspondance ; indicateurs[].correspondance_odd -> indicateur_odd (version 1.4.0 ;
    les deux tables sont créées au besoin sur une base existante).
  - Sans table dans le 03, donc non chargés : en-tête « referentiel », « rapport_extraction »,
    documents_source[].niveau_planification_base. indicateurs[].metadonnees_manquantes est recalculé
    par la vue v_metadonnees_a_completer.
  - Libellés absents du JSON (codes de ventilation, d'âge, organisations) : '[MANQUANT]'.
"""
import json
import os
import pathlib
import sys
from pathlib import Path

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
# Fichier à charger : referentiel_reconcilie.json par défaut, ou le fichier passé en argument
#   python 01_charger_postgres.py 02_referentiel_mtdpce.json
FICHIER_JSON = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
                else Path(__file__).resolve().parent / "referentiel_reconcilie.json")

MANQUANT = "[MANQUANT]"

# Libellés des zones : 03/05 du référentiel (ISO 3166-2:BF, découpage en 13 régions des Annuaires 2022-2023).
NOTE_REGION = "Code ISO 3166-2:BF ; découpage en 13 régions des Annuaires 2022-2023"
ZONES = {
    "BF": "Burkina Faso", "BF-01": "Boucle du Mouhoun", "BF-02": "Cascades", "BF-03": "Centre",
    "BF-04": "Centre-Est", "BF-05": "Centre-Nord", "BF-06": "Centre-Ouest", "BF-07": "Centre-Sud",
    "BF-08": "Est", "BF-09": "Hauts-Bassins", "BF-10": "Nord", "BF-11": "Plateau-Central",
    "BF-12": "Sahel", "BF-13": "Sud-Ouest",
}

# Tables de données vidées avant chargement (les listes de codes cl_* ne sont pas vidées).
TABLES_DONNEES = [
    "document_source", "organisation", "cadre_strategique", "noeud_strategique", "alignement_noeud",
    "indicateur", "indicateur_libelle_source", "indicateur_desagregation", "indicateur_provenance",
    "indicateur_noeud", "indicateur_cible", "controle_coherence", "indicateur_lien", "serie",
    "observation", "glossaire", "indicateur_odd", "cl_correspondance", "organisation_sigle", "indicateur_ancrage",
    "indicateur_alias",
]
# Tables de la version 1.4.0, créées ici si la base vient d'un 03 antérieur (sans effet si elles existent)
DDL_1_4_0 = [
    """CREATE TABLE IF NOT EXISTS cl_correspondance (
  concept          text NOT NULL CHECK (concept IN ('FREQ','REF_AREA','SEX','AGE','UNIT_MEASURE','UNIT_MULT','OBS_STATUS')),
  code             text NOT NULL,
  libelle          text NOT NULL,
  role             text NOT NULL CHECK (role IN ('DIMENSION','ATTRIBUT')),
  liste_officielle text NOT NULL,                       -- ex. CL_FREQ, CL_UNIT_MEASURE, ISO 3166-2:BF
  agence           text NOT NULL,                       -- SDMX, IAEG-SDGs, ISO
  version          text NOT NULL,
  code_officiel    text,                                -- NULL : code local, absent de la liste officielle
  statut           text NOT NULL CHECK (statut IN ('IDENTIQUE','CORRESPONDANCE','LOCAL')),
  utilise          boolean NOT NULL DEFAULT true,
  note             text,
  PRIMARY KEY (concept, code)
)""",
    """CREATE TABLE IF NOT EXISTS indicateur_odd (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  indicateur_id   text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  cible_odd       text NOT NULL,                        -- ex. 9.c, 17.8
  indicateur_odd  text,                                 -- ex. 9.c.1 ; NULL : correspondance au niveau de la cible seulement
  libelle_odd     text,                                 -- intitulé officiel de l'indicateur mondial (ONU)
  noeud_code      text REFERENCES noeud_strategique(code),   -- nœud ODD.C<cible>
  via_noeud       text REFERENCES noeud_strategique(code),   -- effet attendu du PND qui porte la correspondance
  statut          text NOT NULL CHECK (statut IN ('SOURCE_DIRECTE','DEDUIT')),
  base            text NOT NULL,
  document_id     text REFERENCES document_source(id),
  localisation    text
)""",
    "CREATE INDEX IF NOT EXISTS indicateur_odd_indicateur_idx ON indicateur_odd (indicateur_id)",
    "CREATE INDEX IF NOT EXISTS indicateur_odd_cible_idx ON indicateur_odd (cible_odd)",
]
# Modèle 1.5.0 (ancrages multiples) : mêmes instructions que la section 6 bis du 03, rejouables sur une base existante
DDL_1_5_0 = [
    """ALTER TABLE organisation
  ADD COLUMN IF NOT EXISTS sigle_actuel text,
  ADD COLUMN IF NOT EXISTS type text NOT NULL DEFAULT 'AUTRE' CHECK (type IN ('MINISTERE','STRUCTURE_RATTACHEE','DIRECTION','PROJET','EXTERNE','AUTRE')),
  ADD COLUMN IF NOT EXISTS rattachement_code text""",
    """CREATE TABLE IF NOT EXISTS organisation_sigle (
  organisation_code text NOT NULL REFERENCES organisation(code) ON DELETE CASCADE,
  sigle             text NOT NULL,                       -- sigle tel qu'écrit dans les documents de la période
  libelle           text NOT NULL DEFAULT '[MANQUANT]',
  periode_debut     int,                                 -- NULL = [MANQUANT]
  periode_fin       int,                                 -- NULL = sigle en vigueur ou [MANQUANT]
  etat              text NOT NULL CHECK (etat IN ('ACTUEL','ANCIEN')),
  document_id       text REFERENCES document_source(id),
  localisation      text,
  note              text,
  PRIMARY KEY (organisation_code, sigle)
)""",
    """ALTER TABLE cadre_strategique
  ADD COLUMN IF NOT EXISTS echelon text NOT NULL DEFAULT '[MANQUANT]' CHECK (echelon IN ('INTERNATIONAL','NATIONAL','SECTORIEL','MINISTERIEL','[MANQUANT]')),
  ADD COLUMN IF NOT EXISTS echelon_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (echelon_statut IN ('DEDUIT','MANQUANT')),
  ADD COLUMN IF NOT EXISTS NIVEAU_PLANIFICATION text REFERENCES cl_niveau_planification(code)""",
    """INSERT INTO cl_niveau_planification VALUES
  ('HORS_PLANIFICATION','Série statistique qu''aucun instrument de planification ne reprend (aucun ancrage)','Sans objet : la Loi n°034-2018/AN ne classe pas les publications statistiques')
  ON CONFLICT (code) DO NOTHING""",
    """ALTER TABLE indicateur DROP CONSTRAINT IF EXISTS indicateur_niveau_planification_statut_check""",
    """ALTER TABLE indicateur ADD CONSTRAINT indicateur_niveau_planification_statut_check
  CHECK (NIVEAU_PLANIFICATION_STATUT IN ('DEDUIT','HERITE','NON_APPLICABLE','MANQUANT'))""",
    """ALTER TABLE indicateur
  ADD COLUMN IF NOT EXISTS responsable_collecte_code text REFERENCES organisation(code),
  ADD COLUMN IF NOT EXISTS responsable_collecte_texte text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS responsable_collecte_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (responsable_collecte_statut IN ('SOURCE_DIRECTE','DEDUIT','MANQUANT'))""",
    """ALTER TABLE serie
  ADD COLUMN IF NOT EXISTS responsable_collecte_code text REFERENCES organisation(code),
  ADD COLUMN IF NOT EXISTS responsable_collecte_texte text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS responsable_collecte_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (responsable_collecte_statut IN ('SOURCE_DIRECTE','DEDUIT','MANQUANT'))""",
    """CREATE TABLE IF NOT EXISTS indicateur_ancrage (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  indicateur_id       text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  cadre_id            text NOT NULL REFERENCES cadre_strategique(id),
  noeud_code          text REFERENCES noeud_strategique(code),
  role                text NOT NULL CHECK (role IN ('TRACEUR_PND','CONTRIBUTION_PND','CONTRIBUTION_SECTORIELLE','SUIVI_OPERATIONNEL','CORRESPONDANCE_ODD')),
  type_contribution   text NOT NULL CHECK (type_contribution IN ('DIRECTE','INDIRECTE','HERITEE')),
  statut              text NOT NULL CHECK (statut IN ('SOURCE_DIRECTE','DEDUIT','VALIDE')),
  NIVEAU_PLANIFICATION text REFERENCES cl_niveau_planification(code),   -- niveau du document du cadre ; NULL pour les ODD
  echelon             text NOT NULL,
  reference_annee     int,
  reference_valeur    numeric,
  reference_texte     text,
  cible_annee         int,                                -- dernière cible écrite dans ce cadre (détail : indicateur_cible)
  cible_valeur        numeric,
  cible_texte         text,
  cible_type          text,
  nb_cibles           int NOT NULL DEFAULT 0,
  via_indicateur_id   text REFERENCES indicateur(id_unique) ON DELETE CASCADE,   -- ancrage hérité : indicateur de plan lié
  responsable_collecte_code   text REFERENCES organisation(code),
  responsable_collecte_texte  text,
  responsable_collecte_statut text,
  base                text
)""",
    """CREATE INDEX IF NOT EXISTS ix_ancrage_indicateur ON indicateur_ancrage(indicateur_id)""",
    """CREATE INDEX IF NOT EXISTS ix_ancrage_cadre ON indicateur_ancrage(cadre_id, role)""",
    """CREATE OR REPLACE VIEW v_niveaux_planification AS
SELECT indicateur_id, NIVEAU_PLANIFICATION, type_contribution, array_agg(DISTINCT cadre_id ORDER BY cadre_id) AS cadres
FROM indicateur_ancrage WHERE NIVEAU_PLANIFICATION IS NOT NULL
GROUP BY indicateur_id, NIVEAU_PLANIFICATION, type_contribution""",
    """CREATE OR REPLACE VIEW v_taux_execution AS
WITH liens AS (
  SELECT indicateur_id AS plan_id, indicateur_lie_id AS serie_ind_id, relation FROM indicateur_lien WHERE statut = 'VALIDE'
  UNION
  SELECT indicateur_lie_id, indicateur_id, relation FROM indicateur_lien WHERE statut = 'VALIDE'
  UNION
  SELECT id_unique, id_unique, 'IDENTIQUE' FROM indicateur
), derniere AS (
  SELECT DISTINCT ON (s.indicateur_id) s.indicateur_id, s.code AS serie_code, s.UNIT_MEASURE, s.UNIT_MULT, o.TIME_PERIOD, o.OBS_VALUE
  FROM serie s JOIN observation o ON o.serie_code = s.code
  WHERE o.REF_AREA = 'BF' AND o.SEX = '_T' AND o.AGE = '_T' AND o.VENTILATION = '_T'
    AND o.OBS_VALUE IS NOT NULL AND o.TIME_PERIOD ~ '^[0-9]{4}$'
  ORDER BY s.indicateur_id, o.TIME_PERIOD DESC, s.code
)
SELECT a.indicateur_id, i.libelle, a.cadre_id, a.noeud_code, a.role, a.NIVEAU_PLANIFICATION,
       a.reference_annee, a.reference_valeur, a.cible_annee, a.cible_valeur, a.cible_type, i.UNIT_MEASURE AS unite_cible,
       l.serie_ind_id AS indicateur_serie_id, l.relation, d.serie_code,
       d.TIME_PERIOD AS annee_observation, d.OBS_VALUE AS valeur_observee, d.UNIT_MEASURE AS unite_observation,
       (l.relation = 'IDENTIQUE' AND i.UNIT_MEASURE = d.UNIT_MEASURE) AS comparable,
       CASE WHEN l.relation = 'IDENTIQUE' AND i.UNIT_MEASURE = d.UNIT_MEASURE AND a.cible_valeur <> 0
            THEN round((100 * d.OBS_VALUE * power(10::numeric, d.UNIT_MULT) / (a.cible_valeur * power(10::numeric, i.UNIT_MULT)))::numeric, 1) END AS taux_execution_pct
FROM indicateur_ancrage a
JOIN indicateur i ON i.id_unique = a.indicateur_id
JOIN liens l ON l.plan_id = a.indicateur_id
JOIN derniere d ON d.indicateur_id = l.serie_ind_id
WHERE a.type_contribution = 'DIRECTE' AND a.cible_valeur IS NOT NULL""",
]
# Modèle 1.6.0 (dédoublonnage) : mêmes instructions que la section 6 ter du 03
DDL_1_6_0 = [
    """CREATE TABLE IF NOT EXISTS indicateur_alias (
  id_ancien           text PRIMARY KEY,                    -- identifiant retiré, jamais réattribué
  indicateur_id       text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  libelle             text NOT NULL,                       -- libellé que portait l'ancien identifiant
  type_fusion         text NOT NULL CHECK (type_fusion IN ('DOUBLON_EXACT','VARIANTE_DESAGREGEE')),
  statut              text NOT NULL DEFAULT 'DEDUIT' CHECK (statut IN ('DEDUIT','VALIDE')),
  score               numeric,
  dimension_concept   text,                                -- OPERATEUR, SEX, AGE, REF_AREA, VENTILATION
  dimension_valeur    text,                                -- code porté par VENTILATION (ex. ONATEL_SA)
  observations_reprises    int NOT NULL DEFAULT 0,
  observations_redondantes int NOT NULL DEFAULT 0,
  conflits            int NOT NULL DEFAULT 0,
  sources             jsonb NOT NULL DEFAULT '[]'::jsonb
)""",
    """CREATE INDEX IF NOT EXISTS ix_alias_indicateur ON indicateur_alias(indicateur_id)""",
    """CREATE OR REPLACE VIEW v_dedoublonnage AS
SELECT i.id_unique, i.libelle, count(*) AS nb_identifiants_fusionnes,
       count(*) FILTER (WHERE a.type_fusion = 'DOUBLON_EXACT') AS nb_doublons_exacts,
       count(*) FILTER (WHERE a.type_fusion = 'VARIANTE_DESAGREGEE') AS nb_variantes_desagregees,
       sum(a.observations_reprises) AS observations_reprises, sum(a.conflits) AS conflits,
       array_agg(a.id_ancien ORDER BY a.id_ancien) AS anciens_identifiants
FROM indicateur_alias a JOIN indicateur i ON i.id_unique = a.indicateur_id
GROUP BY i.id_unique, i.libelle""",
]
# Modèle 1.7.0 (fiche méthodologique, INTRANT / ACTIVITE, complétude) : mêmes instructions que la section 6 quater du 03
# Modèle 1.7.1 : index de lecture d'une série sur une période (même instruction que la section 5 du 03)
DDL_1_7_1 = ["CREATE INDEX IF NOT EXISTS ix_obs_serie_periode ON observation(serie_code, TIME_PERIOD)"]

DDL_1_7_0 = [
    """ALTER TABLE indicateur DROP CONSTRAINT IF EXISTS indicateur_niveau_resultat_check""",
    """ALTER TABLE indicateur ADD CONSTRAINT indicateur_niveau_resultat_check
  CHECK (niveau_resultat IN ('IMPACT','EFFET','PRODUIT','ACTIVITE','INTRANT','STATISTIQUE'))""",
    """ALTER TABLE indicateur
  ADD COLUMN IF NOT EXISTS niveau_resultat_propose text CHECK (niveau_resultat_propose IN ('ACTIVITE','INTRANT')),
  ADD COLUMN IF NOT EXISTS niveau_resultat_propose_base text,
  ADD COLUMN IF NOT EXISTS numerateur text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS numerateur_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (numerateur_statut IN ('DEDUIT','NON_APPLICABLE','MANQUANT','SOURCE_DIRECTE')),
  ADD COLUMN IF NOT EXISTS denominateur text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS denominateur_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (denominateur_statut IN ('DEDUIT','NON_APPLICABLE','MANQUANT','SOURCE_DIRECTE')),
  ADD COLUMN IF NOT EXISTS sens_evolution text NOT NULL DEFAULT '[MANQUANT]' CHECK (sens_evolution IN ('CROISSANT','DECROISSANT','[MANQUANT]')),
  ADD COLUMN IF NOT EXISTS sens_evolution_statut text NOT NULL DEFAULT 'MANQUANT',
  ADD COLUMN IF NOT EXISTS type_agregation text NOT NULL DEFAULT '[MANQUANT]' CHECK (type_agregation IN ('SOMME','MOYENNE','STOCK','[MANQUANT]')),
  ADD COLUMN IF NOT EXISTS type_agregation_statut text NOT NULL DEFAULT 'MANQUANT',
  ADD COLUMN IF NOT EXISTS decalage_publication text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS decalage_publication_statut text NOT NULL DEFAULT 'MANQUANT',
  ADD COLUMN IF NOT EXISTS limites text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS limites_statut text NOT NULL DEFAULT 'MANQUANT',
  ADD COLUMN IF NOT EXISTS bases_deduction jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS score_completude numeric,
  ADD COLUMN IF NOT EXISTS champs_manquants text[] NOT NULL DEFAULT '{}'""",
    """ALTER TABLE controle_coherence ADD COLUMN IF NOT EXISTS code text""",
    """CREATE OR REPLACE VIEW v_completude AS
SELECT i.domaine, i.niveau_resultat, count(*) AS nb_indicateurs, round(avg(i.score_completude), 1) AS score_moyen,
       min(i.score_completude) AS score_min, max(i.score_completude) AS score_max
FROM indicateur i GROUP BY i.domaine, i.niveau_resultat""",
]
LISTES_CODES = [
    "cl_freq", "cl_unit_measure", "cl_obs_status", "cl_sex", "cl_age", "cl_ventilation",
    "cl_statut_meta", "cl_niveau_planification", "cl_area",
]


# ----------------------------------------------------------------------------------------
# 1. Transformation du JSON en lignes par table
# ----------------------------------------------------------------------------------------
class J:
    """Marque une valeur à stocker en jsonb."""
    def __init__(self, v):
        self.v = v


class A:
    """Marque une liste à stocker en text[]."""
    def __init__(self, v):
        self.v = list(v or [])


def src(d):
    """(document_id, localisation) d'un bloc « source », (None, None) si absent."""
    d = d or {}
    return d.get("document_id"), d.get("localisation")


def construire_lignes(ref):
    """Retourne une liste ordonnée (table, colonnes, lignes) respectant les clés étrangères."""
    docs, cadres, inds = ref["documents_source"], ref["cadres_strategiques"], ref["indicateurs"]
    lots = []

    def lot(table, colonnes, lignes):
        lots.append((table, colonnes, lignes))

    # --- Listes de codes : compléter celles du DDL avec les codes utilisés dans le JSON ---
    series = [s for i in inds for s in i.get("series", [])]
    obs = [o for s in series for o in s.get("observations", [])]
    cibles = [c for i in inds for c in i.get("cibles", [])]
    unites = {i["unite"] for i in inds} | {s["unite"] for s in series} | {c["unite"] for c in cibles if c.get("unite")}
    freqs = {i["periodicite"] for i in inds} | {s["freq"] for s in series}
    lot("cl_unit_measure", ["code", "libelle"], [(c, MANQUANT) for c in sorted(unites)])
    lot("cl_freq", ["code", "libelle"], [(c, MANQUANT) for c in sorted(freqs)])
    lot("cl_obs_status", ["code", "libelle"], [(c, MANQUANT) for c in sorted({o["OBS_STATUS"] for o in obs})])
    lot("cl_sex", ["code", "libelle"], [(c, MANQUANT) for c in sorted({o["SEX"] for o in obs})])
    lot("cl_age", ["code", "libelle"], [(c, MANQUANT) for c in sorted({o["AGE"] for o in obs})])
    lot("cl_ventilation", ["code", "libelle", "concept"],
        [(c, MANQUANT, MANQUANT) for c in sorted({o["VENTILATION"] for o in obs})])
    statuts = set()
    for i in inds:
        statuts |= {i["definition_statut"], i["formule_statut"], i["unite_statut"], i["periodicite_statut"]}
    lot("cl_statut_meta", ["code", "libelle"], [(c, MANQUANT) for c in sorted(statuts)])
    niveaux_planif = {i["niveau_planification"] for i in inds} | {
        d["niveau_planification"] for d in docs if d.get("niveau_planification") not in (None, "NON_APPLICABLE")}
    lot("cl_niveau_planification", ["code", "libelle", "base_juridique"],
        [(c, MANQUANT, MANQUANT) for c in sorted(niveaux_planif)])
    zones = set(ZONES) | {o["REF_AREA"] for o in obs}
    lignes_zone = []
    for code in sorted(zones, key=lambda c: (len(c), c)):       # pays avant régions
        pays = "-" not in code
        lignes_zone.append((code, ZONES.get(code, MANQUANT), "PAYS" if pays else "REGION",
                            None if pays else code.split("-")[0],
                            None if pays else (NOTE_REGION if code in ZONES else None)))
        if not pays:
            zones.add(code.split("-")[0])
    connus = {l[0] for l in lignes_zone}
    lignes_zone = [(c, MANQUANT, "PAYS", None, None) for c in sorted(zones - connus)] + lignes_zone
    lot("cl_area", ["code", "libelle", "niveau", "parent_code", "note"], lignes_zone)

    # --- Sources et organisations ---
    lot("document_source",
        ["id", "fichier", "titre", "type_document", "edition", "roles", "NIVEAU_PLANIFICATION", "rang_recence"],
        [(d["id"], d["fichier"], d["titre"], d["type_document"], d.get("edition"), A(d.get("roles")),
          None if d.get("niveau_planification") in (None, "NON_APPLICABLE") else d["niveau_planification"],
          d.get("rang_recence", 0)) for d in docs])
    organisations = ref.get("organisations") or []
    codes_org = {o["code"] for o in organisations}
    lot("organisation", ["code", "libelle", "sigle_actuel", "type", "rattachement_code"],
        [(o["code"], o.get("libelle", MANQUANT), o.get("sigle_actuel"), o.get("type", "AUTRE"), o.get("rattachement")) for o in organisations])
    lot("organisation_sigle",
        ["organisation_code", "sigle", "libelle", "periode_debut", "periode_fin", "etat", "document_id", "localisation", "note"],
        [(o["code"], g["sigle"], g.get("libelle", MANQUANT), g.get("periode_debut"), g.get("periode_fin"), g.get("etat", "ACTUEL"),
          *src(g.get("source")), g.get("note")) for o in organisations for g in o.get("sigles", [])])

    def resp(bloc):
        """(code d'organisation ou NULL, texte, statut) d'un bloc responsable_collecte."""
        bloc = bloc or {}
        code = bloc.get("organisation")
        return (code if code in codes_org else None, bloc.get("texte", MANQUANT), bloc.get("statut", "MANQUANT"))

    # --- Cadres, nœuds (parents avant enfants), alignements ---
    lot("cadre_strategique", ["id", "libelle", "periode_debut", "periode_fin", "document_id", "echelon", "echelon_statut", "NIVEAU_PLANIFICATION"],
        [(c["id"], c["libelle"], c.get("periode_debut"), c.get("periode_fin"), c["document_id"], c.get("echelon", MANQUANT),
          c.get("echelon_statut", "MANQUANT"), c.get("niveau_planification")) for c in cadres])
    attente = [(c["id"], n) for c in cadres for n in c["noeuds"]]
    emis, noeuds = set(), []
    while attente:
        reste = []
        for cid, n in attente:
            if n.get("parent") is None or n["parent"] in emis:
                doc, loc = src(n.get("source"))
                noeuds.append((n["code"], cid, n["niveau"], n["libelle"], n.get("parent"), n.get("objectif"),
                               n.get("resultat_attendu"), J(n.get("attributs") or {}), doc, loc))
                emis.add(n["code"])
            else:
                reste.append((cid, n))
        if len(reste) == len(attente):
            raise ValueError("Nœuds stratégiques dont le parent est introuvable : "
                             + ", ".join(n["code"] for _, n in reste[:10]))
        attente = reste
    lot("noeud_strategique",
        ["code", "cadre_id", "niveau", "libelle", "parent_code", "objectif", "resultat_attendu",
         "attributs", "document_id", "localisation"], noeuds)
    lot("alignement_noeud",
        ["noeud_source", "noeud_cible", "type_lien", "lien_pnd_deduit", "base", "document_id", "localisation"],
        [(a["noeud_source"], a["noeud_cible"], a["type_lien"], bool(a["lien_pnd_deduit"]), a.get("base"),
          *src(a.get("source"))) for a in ref.get("alignements", [])])

    # --- Indicateurs et tables filles ---
    l_ind, l_lib, l_des, l_prov, l_noeud, l_cible, l_ctrl, l_lien, l_serie, l_obs = ([] for _ in range(10))
    l_anc = []
    l_alias = []

    def nombre(bloc):
        """(année, valeur numérique, valeur texte, type) d'un bloc valeur_reference ou derniere_cible."""
        if not bloc:
            return None, None, None, None
        v, vt = bloc.get("valeur"), bloc.get("valeur_texte")
        if isinstance(v, str):
            vt = vt if vt is not None else (None if v == MANQUANT else v)
            v = None
        return bloc.get("annee"), v, vt, bloc.get("type_valeur")

    for i in inds:
        iid = i["id_unique"]
        l_ind.append((
            iid, i["libelle"], i["domaine"], i["definition"], i["definition_statut"], i["formule_math"],
            i["formule_statut"], i["unite"], i["unite_statut"], i.get("unit_mult", 0), i["periodicite"],
            i["periodicite_statut"], i.get("periodicite_base"), i["source_officielle"],
            i["structure_responsable"], i["niveau_resultat"], i["niveau_planification"],
            i["niveau_planification_statut"], i.get("niveau_planification_base"),
            J(i.get("historique_conflits") or []), *resp(i.get("responsable_collecte")),
            i.get("niveau_resultat_propose"), i.get("niveau_resultat_propose_base"),
            i.get("numerateur", MANQUANT), i.get("numerateur_statut", "MANQUANT"), i.get("denominateur", MANQUANT), i.get("denominateur_statut", "MANQUANT"),
            i.get("sens_evolution", MANQUANT), i.get("sens_evolution_statut", "MANQUANT"), i.get("type_agregation", MANQUANT), i.get("type_agregation_statut", "MANQUANT"),
            i.get("decalage_publication", MANQUANT), i.get("decalage_publication_statut", "MANQUANT"), i.get("limites", MANQUANT), i.get("limites_statut", "MANQUANT"),
            J(i.get("bases_deduction") or {}), (i.get("completude") or {}).get("score"), (i.get("completude") or {}).get("champs_manquants") or []))
        for f in i.get("identifiants_fusionnes", []):
            d = f.get("dimension") or {}
            l_alias.append((f["id_unique"], iid, f["libelle"], f["type_fusion"], f.get("statut", "DEDUIT"), f.get("score"),
                            d.get("concept"), d.get("valeur"), f.get("observations_reprises", 0),
                            f.get("observations_redondantes", 0), f.get("conflits", 0), J(f.get("sources") or [])))
        for a in i.get("ancrages", []):
            ra, rv, rt, _ = nombre(a.get("valeur_reference"))
            ca, cv, ct, ctype = nombre(a.get("derniere_cible"))
            rc = resp(a.get("responsable_collecte")) if a.get("responsable_collecte") else (None, None, None)
            l_anc.append((iid, a["cadre_id"], a.get("noeud_code"), a["role"], a["type_contribution"], a["statut"],
                          a.get("niveau_planification"), a.get("echelon", MANQUANT), ra, rv, rt, ca, cv, ct, ctype,
                          a.get("nb_cibles", 0), a.get("via_indicateur"), *rc, a.get("base")))
        for l in i.get("libelles_source", []):
            doc, loc = src(l.get("source"))
            l_lib.append((iid, doc, l["libelle"], loc))
        des = i.get("desagregation") or {}
        for cle, dim in (("geo", "GEO"), ("genre", "GENRE"), ("age", "AGE")):
            if cle in des:
                d = des[cle]
                l_des.append((iid, dim, 1, d["statut"], A(d.get("niveaux")), d.get("detail"), *src(d.get("source"))))
        for rang, d in enumerate(des.get("autres") or [], 1):
            l_des.append((iid, "AUTRE", rang, d["statut"], A(d.get("niveaux")), d.get("detail"), *src(d.get("source"))))
        for champ, cle in (("definition", "definition_source"), ("formule_math", "formule_source"),
                           ("unite", "unite_source"), ("source_officielle", "source_officielle_ref")):
            if i.get(cle):
                doc, loc = src(i[cle])
                l_prov.append((iid, champ, doc, loc, i[cle].get("extrait")))
        for t in i.get("tracabilite", []):
            l_noeud.append((iid, t["noeud_code"], t["type_lien"], bool(t.get("lien_pnd_deduit", False)), t.get("commentaire")))
        for c in i.get("cibles", []):
            v, vt = c.get("valeur"), c.get("valeur_texte")
            if isinstance(v, str):                       # '[MANQUANT]' -> NULL ; autre texte -> valeur_texte
                vt = vt if vt is not None else (None if v == MANQUANT else v)
                v = None
            l_cible.append((iid, c["cadre_id"], c.get("noeud_code"), c["type_valeur"],
                            None if c.get("annee") is None else str(c["annee"]), v, vt, c.get("unite"),
                            *src(c.get("source"))))
        for k in i.get("controles_coherence", []):
            l_ctrl.append((iid, k["niveau"], k["message"], k.get("code")))
        for l in i.get("indicateurs_lies", []):
            l_lien.append((iid, l["id_unique"], l["relation"], l.get("commentaire"), l.get("statut", "VALIDE"),
                           l.get("score"), l.get("methode"), A(l.get("mots_cles"))))
        for s in i.get("series", []):
            ddoc, dloc = src(s.get("definition_source"))
            sdoc, sloc = src(s.get("source"))
            l_serie.append((s["serie_code"], iid, s["libelle"], s["type_correspondance"],
                            s.get("commentaire_correspondance"), s.get("definition", MANQUANT), ddoc, dloc,
                            s["unite"], s.get("unit_mult", 0), s["freq"],
                            J(s.get("sources_complementaires") or []), s.get("source_primaire", MANQUANT), sdoc, sloc,
                            *resp(s.get("responsable_collecte"))))
            for o in s.get("observations", []):
                l_obs.append((s["serie_code"], o["REF_AREA"], o["TIME_PERIOD"], o.get("SEX", "_T"), o.get("AGE", "_T"),
                              o.get("VENTILATION", "_T"), o.get("OBS_VALUE"), o.get("OBS_STATUS", "A"), o.get("COMMENT_OBS")))

    lot("indicateur",
        ["id_unique", "libelle", "domaine", "definition", "definition_statut", "formule_math", "formule_statut",
         "UNIT_MEASURE", "UNIT_MEASURE_STATUT", "UNIT_MULT", "FREQ", "FREQ_STATUT", "FREQ_BASE", "source_officielle",
         "structure_responsable", "niveau_resultat", "NIVEAU_PLANIFICATION", "NIVEAU_PLANIFICATION_STATUT",
         "NIVEAU_PLANIFICATION_BASE", "historique_conflits",
         "responsable_collecte_code", "responsable_collecte_texte", "responsable_collecte_statut",
         "niveau_resultat_propose", "niveau_resultat_propose_base", "numerateur", "numerateur_statut", "denominateur", "denominateur_statut",
         "sens_evolution", "sens_evolution_statut", "type_agregation", "type_agregation_statut", "decalage_publication",
         "decalage_publication_statut", "limites", "limites_statut", "bases_deduction", "score_completude", "champs_manquants"], l_ind)
    lot("indicateur_libelle_source", ["indicateur_id", "document_id", "libelle", "localisation"], l_lib)
    lot("indicateur_desagregation",
        ["indicateur_id", "dimension", "rang", "statut", "niveaux", "detail", "document_id", "localisation"], l_des)
    lot("indicateur_provenance", ["indicateur_id", "champ", "document_id", "localisation", "extrait"], l_prov)
    lot("indicateur_noeud", ["indicateur_id", "noeud_code", "type_lien", "lien_pnd_deduit", "commentaire"], l_noeud)
    lot("indicateur_cible",
        ["indicateur_id", "cadre_id", "noeud_code", "type_valeur", "TIME_PERIOD", "valeur", "valeur_texte",
         "UNIT_MEASURE", "document_id", "localisation"], l_cible)
    lot("controle_coherence", ["indicateur_id", "niveau", "message", "code"], l_ctrl)
    lot("indicateur_lien", ["indicateur_id", "indicateur_lie_id", "relation", "commentaire",
                            "statut", "score", "methode", "mots_cles"], l_lien)
    lot("glossaire", ["concept", "definition", "document_id", "localisation"],
        [(g["concept"], g["definition"], *src(g.get("source"))) for g in ref.get("glossaire", [])])
    lot("indicateur_odd",
        ["indicateur_id", "cible_odd", "indicateur_odd", "libelle_odd", "noeud_code", "via_noeud", "statut", "base",
         "document_id", "localisation"],
        [(i["id_unique"], o["cible_odd"], o.get("indicateur_odd"), o.get("libelle_odd"), o.get("noeud_code"), o.get("via"),
          o["statut"], o["base"], *src(o.get("source"))) for i in inds for o in i.get("correspondance_odd", [])])
    lot("cl_correspondance",
        ["concept", "code", "libelle", "role", "liste_officielle", "agence", "version", "code_officiel", "statut",
         "utilise", "note"],
        [(l["concept"], c["code"], c["libelle"], l["role"], l["liste_officielle"]["id"], l["liste_officielle"]["agence"],
          l["liste_officielle"]["version"], c.get("code_officiel"), c["statut"], c.get("utilise", True), c.get("note"))
         for l in ref.get("listes_de_codes", []) for c in l["codes"]])
    lot("serie",
        ["code", "indicateur_id", "libelle", "type_correspondance", "commentaire_correspondance", "definition",
         "definition_document_id", "definition_localisation", "UNIT_MEASURE", "UNIT_MULT", "FREQ",
         "sources_complementaires", "source_primaire", "document_id", "localisation",
         "responsable_collecte_code", "responsable_collecte_texte", "responsable_collecte_statut"], l_serie)
    lot("observation",
        ["serie_code", "REF_AREA", "TIME_PERIOD", "SEX", "AGE", "VENTILATION", "OBS_VALUE", "OBS_STATUS", "COMMENT_OBS"],
        l_obs)
    lot("indicateur_ancrage",
        ["indicateur_id", "cadre_id", "noeud_code", "role", "type_contribution", "statut", "NIVEAU_PLANIFICATION", "echelon",
         "reference_annee", "reference_valeur", "reference_texte", "cible_annee", "cible_valeur", "cible_texte", "cible_type",
         "nb_cibles", "via_indicateur_id", "responsable_collecte_code", "responsable_collecte_texte",
         "responsable_collecte_statut", "base"], l_anc)
    lot("indicateur_alias",
        ["id_ancien", "indicateur_id", "libelle", "type_fusion", "statut", "score", "dimension_concept", "dimension_valeur",
         "observations_reprises", "observations_redondantes", "conflits", "sources"], l_alias)

    return lots


# ----------------------------------------------------------------------------------------
# 2. Chargement
# ----------------------------------------------------------------------------------------
def connecter():
    try:
        import psycopg as pilote                         # psycopg 3
    except ImportError:
        try:
            import psycopg2 as pilote
        except ImportError:
            sys.exit('ERREUR : pilote PostgreSQL absent. Installer : pip install "psycopg[binary]"')
    if not MOT_DE_PASSE:
        sys.exit("ERREUR : mot de passe PostgreSQL absent. Créer le fichier .env à côté des scripts (copie de env.exemple) avec la ligne PGPASSWORD=..., ou lancer : python lancer.py")
    try:
        return pilote.connect(host=HOTE, port=PORT, dbname=BASE, user=UTILISATEUR,
                              password=MOT_DE_PASSE, connect_timeout=10)
    except Exception as e:
        raison = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        sys.exit(f"ERREUR : connexion impossible à postgresql://{UTILISATEUR}:***@{HOTE}:{PORT}/{BASE} : {raison}")


def valeur(v):
    if isinstance(v, J):
        return json.dumps(v.v, ensure_ascii=False)
    if isinstance(v, A):
        return v.v
    return v


def main():
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.reconfigure(encoding="utf-8")
        except Exception:
            pass

    with open(FICHIER_JSON, encoding="utf-8") as f:
        ref = json.load(f)
    lots = construire_lignes(ref)
    attendu = {t: len(l) for t, _, l in lots}
    n_conflits = sum(len(i.get("historique_conflits") or []) for i in ref["indicateurs"])

    cx = connecter()
    cur = cx.cursor()
    print(f"Connecté : postgresql://{UTILISATEUR}:***@{HOTE}:{PORT}/{BASE} (schéma {SCHEMA})")
    try:
        # Mise à niveau 1.3.0 d'une base créée avec un 03 antérieur : colonnes des liens déduits (sans effet si présentes)
        cur.execute("SELECT to_regclass(%s)", (f"{SCHEMA}.indicateur_lien",))
        if cur.fetchone()[0]:
            cur.execute(f"""ALTER TABLE {SCHEMA}.indicateur_lien
                ADD COLUMN IF NOT EXISTS statut text NOT NULL DEFAULT 'VALIDE' CHECK (statut IN ('VALIDE','DEDUIT')),
                ADD COLUMN IF NOT EXISTS score numeric CHECK (score BETWEEN 0 AND 1),
                ADD COLUMN IF NOT EXISTS methode text,
                ADD COLUMN IF NOT EXISTS mots_cles text[] NOT NULL DEFAULT '{{}}'""")
        # Mise à niveau 1.4.0 : tables cl_correspondance et indicateur_odd (sans effet si présentes)
        cur.execute("SELECT to_regclass(%s)", (f"{SCHEMA}.indicateur",))
        if cur.fetchone()[0]:
            cur.execute(f"SET search_path = {SCHEMA}, public")
            for ddl in DDL_1_4_0 + DDL_1_5_0 + DDL_1_6_0 + DDL_1_7_0 + DDL_1_7_1:  # 1.5.0 ancrages ; 1.6.0 dédoublonnage ; 1.7.0 fiche méthodologique
                cur.execute(ddl)
        # Contrôle : le 03 a bien été exécuté
        cur.execute("SELECT table_name, column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = %s", (SCHEMA,))
        types = {}
        for table, colonne, type_ in cur.fetchall():
            types.setdefault(table, {})[colonne] = type_
        absentes = [t for t in LISTES_CODES + TABLES_DONNEES if t not in types]
        if absentes:
            cx.close()
            sys.exit(f"ERREUR : tables absentes du schéma {SCHEMA} : {', '.join(absentes)}. "
                     "Exécuter d'abord 03_referentiel_postgresql.sql dans cette base.")
        cur.execute(f"SET search_path = {SCHEMA}, public")

        # Vidage
        cur.execute("TRUNCATE TABLE " + ", ".join(TABLES_DONNEES) + " RESTART IDENTITY CASCADE")
        print(f"Tables vidées : {len(TABLES_DONNEES)} (TRUNCATE ... RESTART IDENTITY CASCADE)")

        # Insertion dans l'ordre des clés étrangères
        for table, colonnes, lignes in lots:
            if not lignes:
                continue
            marques = []
            for c in colonnes:
                t = types[table].get(c.lower(), "")
                marques.append("%s::jsonb" if t == "jsonb" else "%s::text[]" if t == "ARRAY" else "%s")
            sql = "INSERT INTO %s (%s) VALUES (%s)%s" % (
                table, ", ".join(colonnes), ", ".join(marques),
                " ON CONFLICT DO NOTHING" if table in LISTES_CODES else "")
            cur.executemany(sql, [tuple(valeur(v) for v in l) for l in lignes])
            print(f"  inséré : {table}")
        # Libellés des listes de codes restés '[MANQUANT]' : repris de la correspondance officielle
        for liste, concept in (("cl_unit_measure", "UNIT_MEASURE"), ("cl_freq", "FREQ"), ("cl_obs_status", "OBS_STATUS"), ("cl_sex", "SEX")):
            cur.execute(f"UPDATE {liste} l SET libelle = c.libelle FROM cl_correspondance c "
                        "WHERE c.concept = %s AND c.code = l.code AND l.libelle = %s AND c.libelle <> %s",
                        (concept, MANQUANT, MANQUANT))
        cx.commit()
    except Exception as e:
        cx.rollback()
        cx.close()
        sys.exit(f"ERREUR pendant le chargement (transaction annulée, base inchangée) : {e}")

    # Bilan
    print("\nBILAN — SELECT COUNT(*) par table")
    print(f"  {'table':<28}{'en base':>9}{'JSON':>9}  état")
    ecarts = 0
    comptes = {}
    for t in LISTES_CODES + TABLES_DONNEES:
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        n = comptes[t] = cur.fetchone()[0]
        if t in LISTES_CODES:                            # liste de codes : au moins les codes du JSON
            etat = "OK" if n >= attendu[t] else "ÉCART"
            ref_txt = f">={attendu[t]}"
        else:
            etat = "OK" if n == attendu[t] else "ÉCART"
            ref_txt = str(attendu[t])
        ecarts += etat != "OK"
        print(f"  {t:<28}{n:>9}{ref_txt:>9}  {etat}")
    cur.execute("SELECT COUNT(*) FROM v_historique_conflits")
    n = cur.fetchone()[0]
    etat = "OK" if n == n_conflits else "ÉCART"
    ecarts += etat != "OK"
    print(f"  {'conflits (v_historique_conflits)':<28}{n:>5}{n_conflits:>9}  {etat}")
    cx.close()

    print("\n" + "=" * 62)
    print(f"Indicateurs en base  : {comptes['indicateur']:>6}  (JSON : {attendu['indicateur']})")
    print(f"Observations en base : {comptes['observation']:>6}  (JSON : {attendu['observation']})")
    print("Résultat : " + ("OK, base identique au JSON." if not ecarts else f"{ecarts} ÉCART(S) entre la base et le JSON."))
    print("=" * 62)
    sys.exit(0 if not ecarts else 1)


if __name__ == "__main__":
    main()
