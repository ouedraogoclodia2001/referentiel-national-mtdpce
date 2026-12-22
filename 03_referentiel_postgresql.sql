-- =====================================================================
-- RÉFÉRENTIEL NATIONAL D'INDICATEURS — MODÈLE CIBLE PostgreSQL (>= 14)
-- Alignement SDMX : listes de codes (CL_*), dimensions FREQ / REF_AREA /
-- SEX / AGE / TIME_PERIOD, attributs UNIT_MEASURE / UNIT_MULT / OBS_STATUS.
-- Nommage SDMX : les colonnes de dimensions et d'attributs portent l'identifiant du concept SDMX
-- (FREQ, REF_AREA, SEX, AGE, TIME_PERIOD, OBS_VALUE, UNIT_MEASURE, UNIT_MULT, OBS_STATUS, COMMENT_OBS)
-- et les listes de codes celui de la liste (cl_freq, cl_area, cl_sex, cl_age, cl_unit_measure, cl_obs_status).
-- VENTILATION = dimension locale (ventilations propres aux sources : public/privé, type d'opérateur…).
-- Identifiants non quotés : PostgreSQL les replie en minuscules, REF_AREA et ref_area désignent la même colonne.
-- La vue v_sdmx_observation expose les en-têtes SDMX-CSV en majuscules strictes (identifiants quotés).
-- Convention : toute métadonnée textuelle absente des sources = '[MANQUANT]'.
-- Version 1.7.1 : index ix_obs_serie_periode sur observation(serie_code, TIME_PERIOD). Base existante : 01_charger_postgres.py le crée.
-- Version 1.7.0 : fiche méthodologique (numérateur, dénominateur, sens d'évolution, agrégation temporelle, délai de
-- publication, limites), niveaux de résultat INTRANT et ACTIVITE, niveau proposé, score de complétude, code des contrôles
-- de rédaction, vue v_completude. Voir la section 6 quater.
-- Version 1.6.0 : dédoublonnage : indicateur_alias (anciens identifiants fondus dans un indicateur, type de fusion,
-- dimension qui distinguait la variante), vue v_dedoublonnage. Voir la section 6 ter.
-- Version 1.5.0 : référentiel unique à ancrages multiples : indicateur_ancrage (rôle, type de contribution, niveau de
-- planification par ancrage), organisation_sigle (historique des sigles), échelon des cadres, responsable de collecte,
-- vues v_niveaux_planification et v_taux_execution, niveau HORS_PLANIFICATION. Voir la section 6 bis.
-- Version 1.4.0 : cl_correspondance (chaque code rapproché d'une liste officielle : SDMX, IAEG-SDGs, ISO 3166),
-- indicateur_odd (cibles ODD du Tableau 6 du PND, indicateurs mondiaux proposés), nouveaux codes d'unité.
-- Base existante : 01_charger_postgres.py crée ces deux tables.
-- Version 1.3.0 : indicateur_lien porte statut (VALIDE, DEDUIT), score, methode, mots_cles
-- (liens proposés par 05_reconciliation_semantique.py). Base existante : 01_charger_postgres.py ajoute ces colonnes.
-- Version 1.2.0 : NIVEAU_PLANIFICATION (indicateur, document_source), liste cl_niveau_planification,
-- attribut SDMX NIVEAU_PLANIFICATION dans v_sdmx_observation (Loi n°034-2018/AN, art. 4, 5, 17, 61).
-- Version 1.1.0 : lien_pnd_deduit (alignement_noeud, indicateur_noeud), historique_conflits
-- (indicateur), rang_recence (document_source) ; règle : le document le plus récent fait référence.
-- Exécution : psql -f 03_referentiel_postgresql.sql  puis  05_pilote_seed.sql
-- =====================================================================
BEGIN;

CREATE SCHEMA IF NOT EXISTS rni;
SET search_path = rni, public;

-- ---------------------------------------------------------------------
-- 1. LISTES DE CODES
-- ---------------------------------------------------------------------
CREATE TABLE cl_freq        (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_unit_measure       (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_obs_status  (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_sex        (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_age         (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_ventilation (code text PRIMARY KEY, libelle text NOT NULL, concept text NOT NULL);
CREATE TABLE cl_statut_meta (code text PRIMARY KEY, libelle text NOT NULL);
CREATE TABLE cl_niveau_planification (code text PRIMARY KEY, libelle text NOT NULL, base_juridique text NOT NULL);
CREATE TABLE cl_area (
  code        text PRIMARY KEY,
  libelle     text NOT NULL,
  niveau      text NOT NULL CHECK (niveau IN ('PAYS','REGION','PROVINCE','COMMUNE')),
  parent_code text REFERENCES cl_area(code),
  note        text
);

INSERT INTO cl_freq VALUES
  ('A','Annuelle'),('S','Semestrielle'),('Q','Trimestrielle'),('M','Mensuelle'),
  ('[MANQUANT]','[MANQUANT]');
INSERT INTO cl_unit_measure VALUES
  ('NUMBER','Nombre'),('KM','Kilomètre'),('PT','Pourcentage'),
  ('XOF','Franc CFA (BCEAO)'),('MIN','Minute'),('GO','Gigaoctet'),('GBPS','Gigabit par seconde'),
  ('MBPS','Mégabit par seconde'),('SMS','SMS'),('HAB','Habitant'),('[MANQUANT]','[MANQUANT]'),
  ('PER_100_POP','Pour 100 habitants'),('PER_10000_POP','Pour 10 000 habitants'),('PER_100000_POP','Pour 100 000 habitants'),
  ('IX','Indice'),('RO','Ratio'),('T','Tonne'),('DAY','Jour'),('BPS','Bit par seconde'),('MW','Mégawatt'),
  ('GWH','Gigawattheure'),('M3','Mètre cube'),('PER_100_KM2','Pour 100 km²'),('PER_1000_KM2','Pour 1 000 km²');
-- Correspondance des codes employés avec les listes officielles (remplie par 01_charger_postgres.py depuis listes_de_codes)
CREATE TABLE cl_correspondance (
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
);
INSERT INTO cl_obs_status VALUES
  ('A','Valeur normale'),('E','Valeur estimée'),('P','Valeur provisoire'),
  ('O','Valeur manquante'),('M','Sans objet');
INSERT INTO cl_sex VALUES ('_T','Total'),('M','Hommes'),('F','Femmes');
INSERT INTO cl_age  VALUES ('_T','Total');
INSERT INTO cl_ventilation VALUES ('_T','Total','_T');
INSERT INTO cl_niveau_planification VALUES
  ('EXPLORATOIRE','Études exploratoires : études prospectives, schémas d''aménagement et de développement durable du territoire','Loi n°034-2018/AN, art. 4 et 5'),
  ('STRATEGIQUE','Planification stratégique : document national d''orientation, politiques sectorielles, politique nationale de développement, stratégies, plans régionaux et communaux','Loi n°034-2018/AN, art. 4 et 17'),
  ('OPERATIONNEL','Planification opérationnelle : plans d''actions, documents budgétaires, projets et programmes, plans annuels','Loi n°034-2018/AN, art. 4 et 61'),
  ('[MANQUANT]','Série statistique sans lien avec un instrument de planification','[MANQUANT]');
INSERT INTO cl_statut_meta VALUES
  ('SOURCE_DIRECTE','Valeur écrite telle quelle dans une source du projet'),
  ('CONCEPT_PROCHE','Valeur d''un concept voisin défini dans une source (à valider)'),
  ('DEDUIT','Valeur déduite de la structure d''une source (à valider)'),
  ('NON_APPLICABLE','Métadonnée sans objet pour cet indicateur'),
  ('MANQUANT','Absente des sources du projet');

-- ---------------------------------------------------------------------
-- 2. SOURCES ET ORGANISATIONS
-- ---------------------------------------------------------------------
CREATE TABLE document_source (
  id            text PRIMARY KEY CHECK (id ~ '^DOC_[A-Z0-9_]+$'),
  fichier       text NOT NULL,
  titre         text NOT NULL,
  type_document text NOT NULL CHECK (type_document IN (
                  'CADRE_JURIDIQUE','REFERENTIEL_NATIONAL','POLITIQUE_SECTORIELLE',
                  'PLAN_ACTION_MINISTERIEL','PLAN_TRAVAIL_ANNUEL',
                  'ANNUAIRE_STATISTIQUE','TABLEAU_DE_BORD')),
  edition       text,
  roles         text[] NOT NULL,
  NIVEAU_PLANIFICATION text REFERENCES cl_niveau_planification(code),  -- NULL : document hors instruments de planification
  rang_recence  int NOT NULL DEFAULT 0   -- plus élevé = plus récent ; arbitre les conflits de valeurs
);

CREATE TABLE organisation (
  code    text PRIMARY KEY,
  libelle text NOT NULL DEFAULT '[MANQUANT]'
);

-- ---------------------------------------------------------------------
-- 3. CADRES STRATÉGIQUES ET TRAÇABILITÉ
-- ---------------------------------------------------------------------
CREATE TABLE cadre_strategique (
  id            text PRIMARY KEY,
  libelle       text NOT NULL,
  periode_debut int,
  periode_fin   int,
  document_id   text NOT NULL REFERENCES document_source(id)
);

CREATE TABLE noeud_strategique (
  code             text PRIMARY KEY,                    -- ex. PAM.A1.2.4, PND.EA4.6.1
  cadre_id         text NOT NULL REFERENCES cadre_strategique(id),
  niveau           text NOT NULL CHECK (niveau IN (
                     'PILIER','AXE','PROGRAMME','OBJECTIF_STRATEGIQUE','IMPACT','EFFET_ATTENDU',
                     'ACTION','ACTIVITE','OBJECTIF_ODD','CIBLE_ODD')),
  libelle          text NOT NULL,
  parent_code      text REFERENCES noeud_strategique(code),
  objectif         text,          -- objectif stratégique (programme) / opérationnel (action)
  resultat_attendu text,          -- impact (programme) / effet (action) / produit (activité)
  attributs        jsonb NOT NULL DEFAULT '{}'::jsonb,  -- coût, financement, structure…
  document_id      text REFERENCES document_source(id),
  localisation     text
);
CREATE INDEX ix_noeud_parent ON noeud_strategique(parent_code);
CREATE INDEX ix_noeud_cadre  ON noeud_strategique(cadre_id, niveau);

-- Alignement entre cadres (PAM -> PND -> ODD)
CREATE TABLE alignement_noeud (
  noeud_source text NOT NULL REFERENCES noeud_strategique(code),
  noeud_cible  text NOT NULL REFERENCES noeud_strategique(code),
  type_lien    text NOT NULL CHECK (type_lien IN ('EXPLICITE','INFERE_LIBELLE')),
  lien_pnd_deduit boolean NOT NULL,     -- true : lien vers le PND déduit, non écrit dans les sources
  base         text,
  document_id  text REFERENCES document_source(id),
  localisation text,
  PRIMARY KEY (noeud_source, noeud_cible)
);

-- ---------------------------------------------------------------------
-- 4. INDICATEURS (métadonnées de référence)
-- ---------------------------------------------------------------------
CREATE TABLE indicateur (
  id_unique             text PRIMARY KEY CHECK (id_unique ~ '^BF_[A-Z0-9]+_[A-Z]{3}_[0-9]{3}$'),
  libelle               text NOT NULL,
  domaine               text NOT NULL,
  definition            text NOT NULL DEFAULT '[MANQUANT]',
  definition_statut     text NOT NULL DEFAULT 'MANQUANT' REFERENCES cl_statut_meta(code),
  formule_math          text NOT NULL DEFAULT '[MANQUANT]',
  formule_statut        text NOT NULL DEFAULT 'MANQUANT' REFERENCES cl_statut_meta(code),
  UNIT_MEASURE          text NOT NULL DEFAULT '[MANQUANT]' REFERENCES cl_unit_measure(code),
  UNIT_MEASURE_STATUT   text NOT NULL DEFAULT 'MANQUANT' REFERENCES cl_statut_meta(code),
  UNIT_MULT             int  NOT NULL DEFAULT 0,
  FREQ                  text NOT NULL DEFAULT '[MANQUANT]' REFERENCES cl_freq(code),
  FREQ_STATUT           text NOT NULL DEFAULT 'MANQUANT' REFERENCES cl_statut_meta(code),
  FREQ_BASE             text,
  source_officielle     text NOT NULL DEFAULT '[MANQUANT]',
  structure_responsable text NOT NULL DEFAULT '[MANQUANT]',
  niveau_resultat       text NOT NULL CONSTRAINT indicateur_niveau_resultat_check CHECK (niveau_resultat IN ('IMPACT','EFFET','PRODUIT','ACTIVITE','INTRANT','STATISTIQUE')),
  NIVEAU_PLANIFICATION  text NOT NULL DEFAULT '[MANQUANT]' REFERENCES cl_niveau_planification(code),
  NIVEAU_PLANIFICATION_STATUT text NOT NULL DEFAULT 'MANQUANT' CHECK (NIVEAU_PLANIFICATION_STATUT IN ('DEDUIT','HERITE','MANQUANT')),
  NIVEAU_PLANIFICATION_BASE   text,
  historique_conflits   jsonb NOT NULL DEFAULT '[]'::jsonb
                        CHECK (jsonb_typeof(historique_conflits) = 'array'),  -- valeurs écartées (document plus ancien)
  date_maj              timestamptz NOT NULL DEFAULT now(),
  recherche             tsvector GENERATED ALWAYS AS (
                          to_tsvector('french', libelle || ' ' || definition)) STORED
);
CREATE INDEX ix_indicateur_recherche ON indicateur USING gin (recherche);
CREATE INDEX ix_indicateur_niveau_planif ON indicateur(NIVEAU_PLANIFICATION);

CREATE TABLE indicateur_libelle_source (
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  document_id   text NOT NULL REFERENCES document_source(id),
  libelle       text NOT NULL,
  localisation  text NOT NULL,
  PRIMARY KEY (indicateur_id, document_id, localisation)
);

CREATE TABLE indicateur_desagregation (
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  dimension     text NOT NULL CHECK (dimension IN ('GEO','GENRE','AGE','AUTRE')),
  rang          int  NOT NULL DEFAULT 1,
  statut        text NOT NULL CHECK (statut IN ('DISPONIBLE','NON_APPLICABLE','MANQUANT')),
  niveaux       text[] NOT NULL DEFAULT '{}',
  detail        text,
  document_id   text REFERENCES document_source(id),
  localisation  text,
  PRIMARY KEY (indicateur_id, dimension, rang)
);

-- Provenance champ par champ (définition, formule, unité, source officielle…)
CREATE TABLE indicateur_provenance (
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  champ         text NOT NULL,
  document_id   text NOT NULL REFERENCES document_source(id),
  localisation  text NOT NULL,
  extrait       text,
  PRIMARY KEY (indicateur_id, champ, document_id, localisation)
);

-- Rattachement indicateur -> nœud stratégique
CREATE TABLE indicateur_noeud (
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  noeud_code    text NOT NULL REFERENCES noeud_strategique(code),
  type_lien     text NOT NULL CHECK (type_lien IN (
                  'MESURE_DIRECTE','VIA_ALIGNEMENT','INDICATEUR_HOMONYME','INDICATEUR_PROCHE')),
  lien_pnd_deduit boolean NOT NULL DEFAULT false,
  commentaire   text,
  PRIMARY KEY (indicateur_id, noeud_code)
);

-- Valeurs de référence et cibles (PAM, PTA, PND, politiques sectorielles)
CREATE TABLE indicateur_cible (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  cadre_id      text NOT NULL REFERENCES cadre_strategique(id),
  noeud_code    text REFERENCES noeud_strategique(code),
  type_valeur   text NOT NULL CHECK (type_valeur IN (
                  'REFERENCE','CIBLE_ANNUELLE','CIBLE_CUMULEE','CIBLE_FINALE')),
  TIME_PERIOD   text CHECK (TIME_PERIOD ~ '^[0-9]{4}$'),   -- année de la valeur ; NULL = [MANQUANT]
  valeur        numeric,                 -- NULL = [MANQUANT]
  valeur_texte  text,                    -- valeur écrite dans la source si non numérique (« ≥ 6% »)
  UNIT_MEASURE  text REFERENCES cl_unit_measure(code),
  document_id   text NOT NULL REFERENCES document_source(id),
  localisation  text NOT NULL
);
CREATE INDEX ix_cible_indicateur ON indicateur_cible(indicateur_id, TIME_PERIOD);

CREATE TABLE controle_coherence (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  indicateur_id text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  niveau        text NOT NULL CHECK (niveau IN ('INFO','ALERTE')),
  message       text NOT NULL
);

-- Liens entre indicateurs (ex. indicateur de la matrice <-> série de l'Annuaire)
CREATE TABLE indicateur_lien (
  indicateur_id      text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  indicateur_lie_id  text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  relation           text NOT NULL CHECK (relation IN ('IDENTIQUE','PROCHE')),
  commentaire        text,
  statut             text NOT NULL DEFAULT 'VALIDE' CHECK (statut IN ('VALIDE','DEDUIT')),  -- DEDUIT : lien proposé automatiquement, à valider
  score              numeric CHECK (score BETWEEN 0 AND 1),                                -- similarité du rapprochement ; NULL pour un lien VALIDE
  methode            text,
  mots_cles          text[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (indicateur_id, indicateur_lie_id)
);

-- Correspondance avec les ODD : cible (Tableau 6 du PND, par l'effet attendu) ou indicateur mondial proposé (DEDUIT)
CREATE TABLE indicateur_odd (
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
);
CREATE INDEX indicateur_odd_indicateur_idx ON indicateur_odd (indicateur_id);
CREATE INDEX indicateur_odd_cible_idx ON indicateur_odd (cible_odd);

CREATE TABLE glossaire (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  concept      text NOT NULL,
  definition   text NOT NULL,
  document_id  text NOT NULL REFERENCES document_source(id),
  localisation text NOT NULL
);

-- ---------------------------------------------------------------------
-- 5. SÉRIES ET OBSERVATIONS (données)
-- ---------------------------------------------------------------------
CREATE TABLE serie (
  code                       text PRIMARY KEY CHECK (code ~ '^S_[A-Z0-9_]+$'),
  indicateur_id              text NOT NULL REFERENCES indicateur(id_unique) ON DELETE CASCADE,
  libelle                    text NOT NULL,          -- libellé exact dans la source
  type_correspondance        text NOT NULL CHECK (type_correspondance IN ('IDENTIQUE','PROCHE')),
  commentaire_correspondance text,
  definition                 text NOT NULL DEFAULT '[MANQUANT]',
  definition_document_id     text REFERENCES document_source(id),
  definition_localisation    text,
  UNIT_MEASURE               text NOT NULL REFERENCES cl_unit_measure(code),
  UNIT_MULT                  int  NOT NULL DEFAULT 0,
  FREQ                       text NOT NULL REFERENCES cl_freq(code),
  sources_complementaires    jsonb NOT NULL DEFAULT '[]'::jsonb,
  source_primaire            text NOT NULL DEFAULT '[MANQUANT]',
  document_id                text NOT NULL REFERENCES document_source(id),
  localisation               text NOT NULL
);
CREATE INDEX ix_serie_indicateur ON serie(indicateur_id);

CREATE TABLE observation (
  serie_code  text NOT NULL REFERENCES serie(code) ON DELETE CASCADE,
  REF_AREA    text NOT NULL REFERENCES cl_area(code),
  TIME_PERIOD text NOT NULL CHECK (TIME_PERIOD ~ '^[0-9]{4}(-(Q[1-4]|S[12]|[0-9]{2}))?$'),
  SEX         text NOT NULL DEFAULT '_T' REFERENCES cl_sex(code),
  AGE         text NOT NULL DEFAULT '_T' REFERENCES cl_age(code),
  VENTILATION text NOT NULL DEFAULT '_T' REFERENCES cl_VENTILATION(code),
  OBS_VALUE   numeric,
  OBS_STATUS  text NOT NULL DEFAULT 'A' REFERENCES cl_OBS_STATUS(code),
  COMMENT_OBS text,
  PRIMARY KEY (serie_code, REF_AREA, TIME_PERIOD, SEX, AGE, VENTILATION)
);
CREATE INDEX ix_obs_periode ON observation(TIME_PERIOD);
CREATE INDEX ix_obs_area    ON observation(REF_AREA);
CREATE INDEX ix_obs_serie_periode ON observation(serie_code, TIME_PERIOD);   -- lecture d'une série sur une période (API, export SDMX-CSV)

-- ---------------------------------------------------------------------
-- 6. VUES D'EXPLOITATION (agent IA / API)
-- ---------------------------------------------------------------------

-- 6.1 Chaîne de traçabilité complète d'un nœud jusqu'à la racine de son cadre
CREATE VIEW v_noeud_chemin AS
WITH RECURSIVE r AS (
  SELECT code, cadre_id, code AS feuille, niveau, libelle, parent_code, 0 AS profondeur
  FROM noeud_strategique
  UNION ALL
  SELECT p.code, p.cadre_id, r.feuille, p.niveau, p.libelle, p.parent_code, r.profondeur + 1
  FROM r JOIN noeud_strategique p ON p.code = r.parent_code
)
SELECT feuille AS noeud_code,
       jsonb_agg(jsonb_build_object('code', code, 'niveau', niveau, 'libelle', libelle)
                 ORDER BY profondeur DESC) AS chemin
FROM r GROUP BY feuille;

-- 6.2 Traçabilité indicateur -> activité -> action -> programme (PAM) -> effet PND -> cible ODD
CREATE VIEW v_tracabilite AS
SELECT i.id_unique,
       i.libelle                AS indicateur,
       n.cadre_id,
       n.code                   AS noeud_code,
       n.niveau,
       inx.type_lien,
       c.chemin,
       al.noeud_cible           AS noeud_aligne,
       al.type_lien             AS type_alignement,
       na.libelle               AS libelle_noeud_aligne,
       al2.noeud_cible          AS noeud_aligne_niveau_2,  -- ex. cible ODD atteinte via l'effet PND
       (inx.lien_pnd_deduit OR coalesce(al.lien_pnd_deduit, false)) AS lien_pnd_deduit
FROM indicateur i
JOIN indicateur_noeud inx    ON inx.indicateur_id = i.id_unique
JOIN noeud_strategique n     ON n.code = inx.noeud_code
JOIN v_noeud_chemin c        ON c.noeud_code = n.code
LEFT JOIN LATERAL (
  SELECT a.* FROM alignement_noeud a
  WHERE a.noeud_source IN (SELECT (e->>'code') FROM jsonb_array_elements(c.chemin) e)
) al ON true
LEFT JOIN noeud_strategique na ON na.code = al.noeud_cible
LEFT JOIN alignement_noeud al2 ON al2.noeud_source = al.noeud_cible;

-- 6.3 Inventaire des métadonnées manquantes ou à valider
CREATE VIEW v_metadonnees_a_completer AS
SELECT id_unique, 'definition' AS champ, definition_statut AS statut FROM indicateur WHERE definition_statut <> 'SOURCE_DIRECTE'
UNION ALL SELECT id_unique, 'formule_math', formule_statut FROM indicateur WHERE formule_statut <> 'SOURCE_DIRECTE'
UNION ALL SELECT id_unique, 'UNIT_MEASURE', UNIT_MEASURE_STATUT FROM indicateur WHERE UNIT_MEASURE_STATUT <> 'SOURCE_DIRECTE'
UNION ALL SELECT id_unique, 'FREQ', FREQ_STATUT FROM indicateur WHERE FREQ_STATUT <> 'SOURCE_DIRECTE'
UNION ALL SELECT id_unique, 'NIVEAU_PLANIFICATION', 'MANQUANT' FROM indicateur WHERE NIVEAU_PLANIFICATION = '[MANQUANT]'
UNION ALL SELECT id_unique, 'source_officielle', 'MANQUANT' FROM indicateur WHERE source_officielle = '[MANQUANT]'
UNION ALL SELECT indicateur_id, 'desagregation_' || lower(dimension), statut FROM indicateur_desagregation WHERE statut = 'MANQUANT';

-- 6.3 bis Conflits entre sources : valeur retenue (document le plus récent) et valeur écartée
CREATE VIEW v_historique_conflits AS
SELECT i.id_unique, i.libelle,
       c->>'champ'                              AS champ,
       c->>'cle'                                AS cle,
       c->>'valeur_retenue'                     AS valeur_retenue,
       c->'source_retenue'->>'document_id'      AS document_retenu,
       c->>'valeur_ecartee'                     AS valeur_ecartee,
       c->'source_ecartee'->>'document_id'      AS document_ecarte,
       c->'source_ecartee'->>'localisation'     AS localisation_ecartee,
       c->>'regle'                              AS regle
FROM indicateur i, jsonb_array_elements(i.historique_conflits) c;

-- 6.4 Observations au format SDMX-CSV
CREATE VIEW v_sdmx_observation AS
SELECT 'BF_MTDPCE:DF_RNI(1.0)'::text AS "DATAFLOW",
       s.FREQ          AS "FREQ",
       o.REF_AREA      AS "REF_AREA",
       s.indicateur_id AS "INDICATOR",
       o.serie_code    AS "SERIES",
       o.SEX           AS "SEX",
       o.AGE           AS "AGE",
       o.VENTILATION   AS "VENTILATION",
       o.TIME_PERIOD   AS "TIME_PERIOD",
       o.OBS_VALUE     AS "OBS_VALUE",
       s.UNIT_MEASURE         AS "UNIT_MEASURE",
       s.UNIT_MULT     AS "UNIT_MULT",
       o.OBS_STATUS    AS "OBS_STATUS",
       i.NIVEAU_PLANIFICATION AS "NIVEAU_PLANIFICATION",
       s.type_correspondance AS "SERIES_MATCH",
       s.document_id || ' — ' || s.localisation AS "SOURCE_DETAIL",
       o.COMMENT_OBS   AS "COMMENT_OBS"
FROM observation o JOIN serie s ON s.code = o.serie_code JOIN indicateur i ON i.id_unique = s.indicateur_id;

-- 6.5 Fiche complète d'un indicateur en JSON (point d'entrée API)
CREATE FUNCTION api_indicateur(p_id text) RETURNS jsonb
LANGUAGE sql STABLE AS $$
SELECT jsonb_build_object(
  'id_unique', i.id_unique,
  'libelle', i.libelle,
  'definition', i.definition, 'definition_statut', i.definition_statut,
  'formule_math', i.formule_math, 'formule_statut', i.formule_statut,
  'unite', i.UNIT_MEASURE, 'unit_mult', i.UNIT_MULT,
  'periodicite', i.FREQ, 'periodicite_statut', i.FREQ_STATUT,
  'source_officielle', i.source_officielle,
  'structure_responsable', i.structure_responsable,
  'niveau_resultat', i.niveau_resultat,
  'niveau_planification', i.NIVEAU_PLANIFICATION, 'niveau_planification_statut', i.NIVEAU_PLANIFICATION_STATUT,
  'niveau_planification_base', i.NIVEAU_PLANIFICATION_BASE,
  'desagregation', (SELECT coalesce(jsonb_agg(jsonb_build_object(
        'dimension', d.dimension, 'statut', d.statut, 'niveaux', d.niveaux, 'detail', d.detail)
        ORDER BY d.dimension, d.rang), '[]'::jsonb)
      FROM rni.indicateur_desagregation d WHERE d.indicateur_id = i.id_unique),
  'tracabilite', (SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object(
        'cadre', t.cadre_id, 'noeud', t.noeud_code, 'type_lien', t.type_lien, 'chemin', t.chemin,
        'aligne_sur', t.noeud_aligne, 'type_alignement', t.type_alignement, 'puis', t.noeud_aligne_niveau_2,
        'lien_pnd_deduit', t.lien_pnd_deduit)), '[]'::jsonb)
      FROM rni.v_tracabilite t WHERE t.id_unique = i.id_unique),
  'cibles', (SELECT coalesce(jsonb_agg(jsonb_build_object(
        'cadre', c.cadre_id, 'noeud', c.noeud_code, 'type', c.type_valeur, 'annee', c.TIME_PERIOD,
        'valeur', coalesce(to_jsonb(c.valeur), to_jsonb(c.valeur_texte), '"[MANQUANT]"'::jsonb)) ORDER BY c.cadre_id, c.TIME_PERIOD), '[]'::jsonb)
      FROM rni.indicateur_cible c WHERE c.indicateur_id = i.id_unique),
  'series', (SELECT coalesce(jsonb_agg(jsonb_build_object(
        'serie', s.code, 'libelle', s.libelle, 'correspondance', s.type_correspondance,
        'unite', s.UNIT_MEASURE, 'source', s.document_id || ' — ' || s.localisation,
        'observations', (SELECT jsonb_agg(jsonb_build_object(
              'TIME_PERIOD', o.TIME_PERIOD, 'REF_AREA', o.REF_AREA, 'SEX', o.SEX, 'AGE', o.AGE, 'VENTILATION', o.VENTILATION,
              'OBS_VALUE', o.OBS_VALUE, 'OBS_STATUS', o.OBS_STATUS) ORDER BY o.REF_AREA, o.VENTILATION, o.TIME_PERIOD)
            FROM rni.observation o WHERE o.serie_code = s.code))), '[]'::jsonb)
      FROM rni.serie s WHERE s.indicateur_id = i.id_unique),
  'historique_conflits', i.historique_conflits,
  'alertes', (SELECT coalesce(jsonb_agg(jsonb_build_object('niveau', k.niveau, 'message', k.message)), '[]'::jsonb)
      FROM rni.controle_coherence k WHERE k.indicateur_id = i.id_unique)
)
FROM rni.indicateur i WHERE i.id_unique = p_id;
$$;

-- 6.6 Recherche plein texte (français) : SELECT * FROM rni.rechercher_indicateur('fibre optique');
CREATE FUNCTION rechercher_indicateur(p_requete text)
RETURNS TABLE (id_unique text, libelle text, score real)
LANGUAGE sql STABLE AS $$
  SELECT i.id_unique, i.libelle, ts_rank(i.recherche, q) AS score
  FROM rni.indicateur i, plainto_tsquery('french', p_requete) q
  WHERE i.recherche @@ q
  ORDER BY score DESC;
$$;

-- ---------------------------------------------------------------------
-- 6 bis. MODÈLE 1.5.0 : RÉFÉRENTIEL UNIQUE, ANCRAGES MULTIPLES
-- (instructions rejouables : 01_charger_postgres.py exécute les mêmes sur une base existante)
-- ---------------------------------------------------------------------
-- organisations : type, rattachement, sigle actuel ; historique des sigles
ALTER TABLE organisation
  ADD COLUMN IF NOT EXISTS sigle_actuel text,
  ADD COLUMN IF NOT EXISTS type text NOT NULL DEFAULT 'AUTRE' CHECK (type IN ('MINISTERE','STRUCTURE_RATTACHEE','DIRECTION','PROJET','EXTERNE','AUTRE')),
  ADD COLUMN IF NOT EXISTS rattachement_code text;
CREATE TABLE IF NOT EXISTS organisation_sigle (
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
);
-- cadres : échelon (déduit du type de document) et niveau de planification du document
ALTER TABLE cadre_strategique
  ADD COLUMN IF NOT EXISTS echelon text NOT NULL DEFAULT '[MANQUANT]' CHECK (echelon IN ('INTERNATIONAL','NATIONAL','SECTORIEL','MINISTERIEL','[MANQUANT]')),
  ADD COLUMN IF NOT EXISTS echelon_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (echelon_statut IN ('DEDUIT','MANQUANT')),
  ADD COLUMN IF NOT EXISTS NIVEAU_PLANIFICATION text REFERENCES cl_niveau_planification(code);
-- niveau principal : HORS_PLANIFICATION pour une série sans ancrage (statut NON_APPLICABLE)
INSERT INTO cl_niveau_planification VALUES
  ('HORS_PLANIFICATION','Série statistique qu''aucun instrument de planification ne reprend (aucun ancrage)','Sans objet : la Loi n°034-2018/AN ne classe pas les publications statistiques')
  ON CONFLICT (code) DO NOTHING;
ALTER TABLE indicateur DROP CONSTRAINT IF EXISTS indicateur_niveau_planification_statut_check;
ALTER TABLE indicateur ADD CONSTRAINT indicateur_niveau_planification_statut_check
  CHECK (NIVEAU_PLANIFICATION_STATUT IN ('DEDUIT','HERITE','NON_APPLICABLE','MANQUANT'));
-- responsable de collecte (indicateur, série)
ALTER TABLE indicateur
  ADD COLUMN IF NOT EXISTS responsable_collecte_code text REFERENCES organisation(code),
  ADD COLUMN IF NOT EXISTS responsable_collecte_texte text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS responsable_collecte_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (responsable_collecte_statut IN ('SOURCE_DIRECTE','DEDUIT','MANQUANT'));
ALTER TABLE serie
  ADD COLUMN IF NOT EXISTS responsable_collecte_code text REFERENCES organisation(code),
  ADD COLUMN IF NOT EXISTS responsable_collecte_texte text NOT NULL DEFAULT '[MANQUANT]',
  ADD COLUMN IF NOT EXISTS responsable_collecte_statut text NOT NULL DEFAULT 'MANQUANT' CHECK (responsable_collecte_statut IN ('SOURCE_DIRECTE','DEDUIT','MANQUANT'));
-- table pivot : un indicateur, un cadre, un nœud, un rôle
CREATE TABLE IF NOT EXISTS indicateur_ancrage (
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
);
CREATE INDEX IF NOT EXISTS ix_ancrage_indicateur ON indicateur_ancrage(indicateur_id);
CREATE INDEX IF NOT EXISTS ix_ancrage_cadre ON indicateur_ancrage(cadre_id, role);
-- niveaux de planification d'un indicateur, par type de contribution
CREATE OR REPLACE VIEW v_niveaux_planification AS
SELECT indicateur_id, NIVEAU_PLANIFICATION, type_contribution, array_agg(DISTINCT cadre_id ORDER BY cadre_id) AS cadres
FROM indicateur_ancrage WHERE NIVEAU_PLANIFICATION IS NOT NULL
GROUP BY indicateur_id, NIVEAU_PLANIFICATION, type_contribution;
-- taux d'exécution : dernière observation nationale de la série liée (lien VALIDE seulement) rapportée à la dernière cible de l'ancrage
CREATE OR REPLACE VIEW v_taux_execution AS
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
WHERE a.type_contribution = 'DIRECTE' AND a.cible_valeur IS NOT NULL;

-- ---------------------------------------------------------------------
-- 6 ter. MODÈLE 1.6.0 : DÉDOUBLONNAGE (un concept = un indicateur)
-- (instructions rejouables : 01_charger_postgres.py exécute les mêmes sur une base existante)
-- ---------------------------------------------------------------------
-- Anciens identifiants fondus dans un indicateur : doublons exacts et variantes désagrégées
CREATE TABLE IF NOT EXISTS indicateur_alias (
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
);
CREATE INDEX IF NOT EXISTS ix_alias_indicateur ON indicateur_alias(indicateur_id);
CREATE OR REPLACE VIEW v_dedoublonnage AS
SELECT i.id_unique, i.libelle, count(*) AS nb_identifiants_fusionnes,
       count(*) FILTER (WHERE a.type_fusion = 'DOUBLON_EXACT') AS nb_doublons_exacts,
       count(*) FILTER (WHERE a.type_fusion = 'VARIANTE_DESAGREGEE') AS nb_variantes_desagregees,
       sum(a.observations_reprises) AS observations_reprises, sum(a.conflits) AS conflits,
       array_agg(a.id_ancien ORDER BY a.id_ancien) AS anciens_identifiants
FROM indicateur_alias a JOIN indicateur i ON i.id_unique = a.indicateur_id
GROUP BY i.id_unique, i.libelle;

-- ---------------------------------------------------------------------
-- 6 quater. MODÈLE 1.7.0 : FICHE MÉTHODOLOGIQUE, NIVEAUX INTRANT ET ACTIVITE, SCORE DE COMPLÉTUDE
-- (instructions rejouables : 01_charger_postgres.py exécute les mêmes sur une base existante)
-- ---------------------------------------------------------------------
ALTER TABLE indicateur DROP CONSTRAINT IF EXISTS indicateur_niveau_resultat_check;
ALTER TABLE indicateur ADD CONSTRAINT indicateur_niveau_resultat_check
  CHECK (niveau_resultat IN ('IMPACT','EFFET','PRODUIT','ACTIVITE','INTRANT','STATISTIQUE'));
ALTER TABLE indicateur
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
  ADD COLUMN IF NOT EXISTS champs_manquants text[] NOT NULL DEFAULT '{}';
ALTER TABLE controle_coherence ADD COLUMN IF NOT EXISTS code text;
CREATE OR REPLACE VIEW v_completude AS
SELECT i.domaine, i.niveau_resultat, count(*) AS nb_indicateurs, round(avg(i.score_completude), 1) AS score_moyen,
       min(i.score_completude) AS score_min, max(i.score_completude) AS score_max
FROM indicateur i GROUP BY i.domaine, i.niveau_resultat;

-- ---------------------------------------------------------------------
-- 7. ACCÈS EN LECTURE SEULE POUR L'AGENT IA
-- ---------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ia_lecture') THEN
    CREATE ROLE agent_ia_lecture NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA rni TO agent_ia_lecture;
GRANT SELECT ON ALL TABLES IN SCHEMA rni TO agent_ia_lecture;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA rni TO agent_ia_lecture;
ALTER DEFAULT PRIVILEGES IN SCHEMA rni GRANT SELECT ON TABLES TO agent_ia_lecture;

COMMIT;

-- ---------------------------------------------------------------------
-- 8. REQUÊTES TYPES (après chargement de 05_pilote_seed.sql)
-- ---------------------------------------------------------------------
-- Fiche complète :            SELECT rni.api_indicateur('BF_MTDPCE_INF_002');
-- Traçabilité PAM->PND->ODD : SELECT * FROM rni.v_tracabilite WHERE id_unique = 'BF_MTDPCE_INF_001';
-- Métadonnées à compléter :   SELECT * FROM rni.v_metadonnees_a_completer ORDER BY 1, 2;
-- Export SDMX-CSV :           \copy (SELECT * FROM rni.v_sdmx_observation) TO 'obs.csv' CSV HEADER
-- Indicateurs d'un effet PND : SELECT DISTINCT id_unique, indicateur FROM rni.v_tracabilite WHERE noeud_aligne = 'PND.EA4.6.2';
-- Conflits arbitrés :        SELECT * FROM rni.v_historique_conflits;
-- Indicateurs stratégiques : SELECT id_unique, libelle FROM rni.indicateur WHERE NIVEAU_PLANIFICATION = 'STRATEGIQUE';
-- Indicateurs par cible ODD : SELECT cible_odd, statut, count(*) FROM rni.indicateur_odd GROUP BY 1, 2 ORDER BY 1;
-- Codes locaux (hors liste) : SELECT concept, code, libelle FROM rni.cl_correspondance WHERE statut = 'LOCAL' AND utilise;
-- Ancrages d'un indicateur : SELECT * FROM rni.indicateur_ancrage WHERE indicateur_id = 'BF_MTDPCE_GOV_009';
-- Complétude par domaine : SELECT * FROM rni.v_completude ORDER BY score_moyen;
-- Fiches à compléter :      SELECT id_unique, score_completude, champs_manquants FROM rni.indicateur ORDER BY score_completude LIMIT 20;
-- Libellés à revoir :       SELECT indicateur_id, code, message FROM rni.controle_coherence WHERE code IS NOT NULL;
-- Identifiants regroupés :  SELECT * FROM rni.v_dedoublonnage ORDER BY nb_identifiants_fusionnes DESC;
-- Ancien identifiant :      SELECT indicateur_id FROM rni.indicateur_alias WHERE id_ancien = 'BF_MTDPCE_TEL_105';
-- Taux d'exécution :        SELECT * FROM rni.v_taux_execution WHERE comparable ORDER BY taux_execution_pct;
-- Anciens sigles :          SELECT * FROM rni.organisation_sigle WHERE etat = 'ANCIEN' ORDER BY organisation_code, periode_debut;
-- Liens à valider :         SELECT * FROM rni.indicateur_lien WHERE statut = 'DEDUIT' ORDER BY score DESC;
-- Liens PND déduits :         SELECT * FROM rni.alignement_noeud WHERE lien_pnd_deduit;
-- Série régionale :           SELECT REF_AREA, TIME_PERIOD, OBS_VALUE FROM rni.observation
--                              WHERE serie_code = 'S_POSTE_AGENCES' AND TIME_PERIOD = '2023';
