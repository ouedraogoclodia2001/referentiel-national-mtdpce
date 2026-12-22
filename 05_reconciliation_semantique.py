#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
05_reconciliation_semantique.py — Réconciliation sémantique du référentiel national d'indicateurs.

Entrée  : 02_referentiel_mtdpce.json (produit par 00_extraction_et_filtrage_mtdpce.py ; périmètre MTDPCE seul)
          PND-2026-2030__RELANCE.pdf (corps du texte)
          reconciliation_decisions.csv et 10_dedoublonnage_decisions.csv (décisions déjà saisies, relues à chaque exécution)
Sortie  : referentiel_reconcilie.json (schéma 02_modele_referentiel.schema.json, version 1.7.0)
          10_dedoublonnage_decisions.csv (fusions faites et paires à trancher : colonne « Décision » = FUSIONNER ou DISTINCT)
          reconciliation_liens.csv (tous les liens, avec score)
          reconciliation_decisions.csv (grille de relecture des liens DEDUIT : colonne « Décision » à remplir par VALIDE
          ou REJETE, puis relancer ce script ; les décisions déjà saisies sont conservées)
          07_fiches_indicateurs_effet.csv (fiche de métadonnées des indicateurs d'effet et d'impact)

Traitements (dans l'ordre d'exécution)
  0. Dédoublonnage : un concept statistique = un indicateur. Normalisation du libellé, séparation du concept et de sa
     ventilation (opérateur, sexe, âge, zone), blocage si l'unité ou le mode de calcul diffèrent, puis seuils de décision.
     Les identifiants fondus restent tracés dans `identifiants_fusionnes`.
  1. Rapprochement automatique entre les indicateurs de planification (PND, PAM, PTA, PS) et les séries
     statistiques (Annuaires, Tableaux de bord) : normalisation avancée, similarité cosinus TF-IDF et
     mots-clés métier. Les liens retenus alimentent `indicateurs_lies` avec statut DEDUIT, score et méthode.
     Les liens déjà validés à la main sont conservés (statut VALIDE) et ne sont jamais écrasés.
  2. Héritage de `niveau_planification` par les séries statistiques liées (statut HERITE).
  3. Extraction, dans le corps du texte du PND, des valeurs de référence historiques (2020-2024 par défaut)
     des indicateurs du MTDPCE, ajoutées comme REFERENCE dans `cibles` avec la phrase source en extrait.
  4. Ancrages multiples : chaque indicateur est rattaché à tous les cadres qui le portent (rôle, type de contribution,
     niveau de planification par ancrage), organisations et historique de leurs sigles, responsable de collecte.
  5. Fiche méthodologique : numérateur, dénominateur, sens d'évolution, agrégation temporelle (statut DEDUIT, avec la
     règle appliquée), contrôles de rédaction du libellé, score de complétude.

Règles
  - Aucune valeur n'est inventée : une valeur du PND non rattachable à un indicateur est listée dans
    `rapport_reconciliation.references_non_rattachees`, pas ajoutée.
  - Un lien DEDUIT est une proposition : il porte son score et doit être relu avant d'être passé à VALIDE.

Usage
  python 05_reconciliation_semantique.py
  python 05_reconciliation_semantique.py --seuil 0.50 --max-liens 3 --entree 02_referentiel_mtdpce.json
Dépendances : pdfplumber (lecture du PND) ; jsonschema (facultatif, validation de la sortie).
"""
import argparse, collections, csv, datetime, difflib, json, math, os, re, sys, unicodedata, outils_csv
from pathlib import Path

M = "[MANQUANT]"
ICI = Path(__file__).resolve().parent

# ============================================================================== PARAMÈTRES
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

FICHIER_DECISIONS = "reconciliation_decisions.csv"
VERSION_DONNEES = "3.4.0"          # jeu de données ; modèle (schéma, SQL) 1.7.0
COLONNES_DECISIONS = ["ID_plan", "Libellé_plan", "ID_série", "Libellé_série", "Relation", "Score", "Mots_clés", "Décision", "Observation"]

def appliquer_decisions(indicateurs, chemin, alias=None):
    """Relecture des liens DEDUIT. Le fichier reconciliation_decisions.csv liste chaque lien proposé ; la colonne
    « Décision » se remplit à la main : VALIDE (lien validé) ou REJETE (lien retiré) ; vide, la ligne reste une proposition. Sur une ligne
    VALIDE, la « Relation » corrigée à la main (PROCHE : pas de taux d'exécution) est reprise. Le fichier est réécrit sans perdre les décisions."""
    decisions = {}
    if chemin.exists():
        with outils_csv.ouvrir_csv(chemin) as f:
            for r in csv.DictReader(f, delimiter=";"):
                cle = tuple((alias or {}).get(x, x) for x in (r.get("ID_plan", "").strip(), r.get("ID_série", "").strip()))
                if cle in decisions and decisions[cle][0]:                      # deux anciennes lignes devenues la même : la décision écrite l'emporte
                    continue
                decisions[cle] = (
                    sans_accents(r.get("Décision") or "").strip().upper(), (r.get("Observation") or "").strip(), (r.get("Relation") or "").strip().upper())
    par_id = {i["id_unique"]: i for i in indicateurs}
    valides = rejetes = 0
    lignes = []
    for i in indicateurs:
        gardes = []
        for l in i.get("indicateurs_lies", []):
            cle = (i["id_unique"], l["id_unique"])
            decision, obs, relation = decisions.get(cle, ("", "", ""))
            l["relation"] = relation if decision == "VALIDE" and relation in ("IDENTIQUE", "PROCHE") else l["relation"]
            if l.get("statut") == "DEDUIT" or cle in decisions:
                lignes.append([i["id_unique"], i["libelle"], l["id_unique"], par_id[l["id_unique"]]["libelle"], l["relation"],
                               str(l.get("score", "")).replace(".", ","), ", ".join(l.get("mots_cles", [])),
                               decision if decision in ("VALIDE", "REJETE") else "", obs])
            if l.get("statut") == "DEDUIT" and decision == "REJETE":
                rejetes += 1
                continue
            if l.get("statut") == "DEDUIT" and decision == "VALIDE":
                l["statut"] = "VALIDE"
                l["commentaire"] = (l.get("commentaire", "").replace(" À valider.", "") + f" Validé à la relecture ({FICHIER_DECISIONS})" + (f" : {obs}" if obs else "") + ".").strip()
                valides += 1
            gardes.append(l)
        if "indicateurs_lies" in i:
            i["indicateurs_lies"] = gardes
    try:
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(COLONNES_DECISIONS)
            w.writerows(lignes)
    except PermissionError:
        print(f"ATTENTION : {chemin.name} est ouvert dans un autre programme ; il n'a pas été réécrit (les décisions lues sont appliquées).")
    return valides, rejetes, sum(1 for l in lignes if not l[7])


def exporter_fiches_effet(indicateurs, chemin):
    """Fiche de métadonnées des indicateurs d'effet et d'impact : les huit champs SDMX minimaux, leur statut et leur source."""
    par_id = {i["id_unique"]: i for i in indicateurs}
    def src(r):
        return f"{r['document_id']} — {r.get('localisation', '')}" if r else ""
    def des(d):
        d = d or {}
        return d.get("statut", M) + (" : " + ", ".join(d["niveaux"]) if d.get("niveaux") else "")
    champs = ["definition", "formule_math", "unite", "periodicite", "source_officielle", "structure_responsable"]
    with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["ID_Unique", "Libellé", "Niveau_résultat", "Niveau_planification", "Définition", "Définition_statut", "Définition_source",
                    "Formule_Math", "Formule_statut", "Formule_source", "Unité", "Unité_statut", "Périodicité", "Désagrégation_Géo", "Désagrégation_Genre",
                    "Désagrégation_Âge", "Source_Officielle", "Structure_responsable", "Cadres", "Nb_cibles_et_références", "Séries_liées", "Cibles_ODD",
                    "Champs_à_compléter"])
        n = 0
        for i in indicateurs:
            if i.get("niveau_resultat") not in ("EFFET", "IMPACT"):
                continue
            n += 1
            d = i.get("desagregation", {})
            w.writerow([i["id_unique"], i["libelle"], i["niveau_resultat"], i.get("niveau_planification", M),
                        i["definition"], i.get("definition_statut", ""), src(i.get("definition_source")),
                        i["formule_math"], i.get("formule_statut", ""), src(i.get("formule_source")),
                        i["unite"], i.get("unite_statut", ""), i["periodicite"], des(d.get("geo")), des(d.get("genre")), des(d.get("age")),
                        i["source_officielle"], i["structure_responsable"],
                        ", ".join(sorted({t["cadre_id"] for t in i.get("tracabilite", [])})), len(i.get("cibles", [])),
                        " | ".join(f"{l['id_unique']} ({l['relation']}, {l.get('statut', 'VALIDE')}) {par_id[l['id_unique']]['libelle'][:80]}" for l in i.get("indicateurs_lies", [])),
                        ", ".join(sorted({o.get("indicateur_odd") or o["cible_odd"] for o in i.get("correspondance_odd", [])})),
                        ", ".join(c for c in champs if i.get(c) == M)])
    return n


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


# ============================================================================== 1 ter. ANCRAGES MULTIPLES (modèle 1.5.0)
# « Référentiel unique, ancrages multiples » : un indicateur est une entité unique ; chaque document de planification où il
# figure (ou auquel il est rattaché) forme un ancrage, avec son rôle, son niveau de planification, sa valeur de référence et
# sa cible. Le niveau de planification devient une propriété de l'ancrage ; l'indicateur garde un niveau principal.
FICHIER_ORGANISATIONS = "09_organisations.csv"
HORS_PLANIFICATION = "HORS_PLANIFICATION"
ORDRE_ANCRAGES = ["EXPLORATOIRE", "STRATEGIQUE", "OPERATIONNEL"]
# Échelon du cadre, déduit du type de document (la Loi n°034-2018/AN ne définit pas cet attribut : statut DEDUIT)
ECHELON_PAR_TYPE = {"REFERENTIEL_NATIONAL": "NATIONAL", "POLITIQUE_SECTORIELLE": "SECTORIEL",
                    "PLAN_ACTION_MINISTERIEL": "MINISTERIEL", "PLAN_TRAVAIL_ANNUEL": "MINISTERIEL"}
CADRE_ODD = "ODD"
ROLE_PAR_ECHELON = {"SECTORIEL": "CONTRIBUTION_SECTORIELLE", "MINISTERIEL": "SUIVI_OPERATIONNEL", "INTERNATIONAL": "CORRESPONDANCE_ODD"}


def lire_organisations(chemin):
    """09_organisations.csv -> (liste des organisations avec l'historique de leurs sigles, fonction de résolution d'un texte)."""
    if not chemin or not Path(chemin).exists():
        return [], (lambda texte: None)
    orgs, motifs = collections.OrderedDict(), []
    with outils_csv.ouvrir_csv(chemin) as f:
        for l in csv.DictReader(f, delimiter=";"):
            code = (l.get("code") or "").strip()
            if not code:
                continue
            o = orgs.setdefault(code, {"code": code, "libelle": M, "type": (l.get("type") or "").strip() or "AUTRE",
                                       "rattachement": (l.get("rattachement") or "").strip() or None, "sigles": []})
            an = lambda v: int(v) if (v or "").strip().isdigit() else None
            sg = {"sigle": l["sigle"].strip(), "libelle": (lambda v: l["sigle"].strip() if v in ("", M) else v)((l.get("libelle") or "").strip()), "periode_debut": an(l.get("periode_debut")),
                  "periode_fin": an(l.get("periode_fin")), "etat": (l.get("etat") or "ACTUEL").strip()}
            if (l.get("document_id") or "").strip():
                sg["source"] = {"document_id": l["document_id"].strip(), "localisation": (l.get("localisation") or "").strip() or M}
            if (l.get("note") or "").strip():
                sg["note"] = l["note"].strip()
            o["sigles"].append(sg)
            if sg["etat"] == "ACTUEL":
                o["libelle"], o["sigle_actuel"] = sg["libelle"], sg["sigle"]
            for forme in [sg["sigle"]] + [x for x in (l.get("alias") or "").split("|") if x.strip()]:
                motifs.append((re.compile(r"(?<![A-Za-zÀ-ÿ0-9])" + re.escape(forme.strip()) + r"(?![A-Za-zÀ-ÿ0-9])", re.I), code))

    def resoudre(texte):
        """Code de l'organisation citée dans un texte libre ; une direction ou une structure prime sur le ministère, puis la première citée."""
        trouves = []
        for motif, code in motifs:
            m = motif.search(texte or "")
            if m:
                trouves.append((orgs[code]["type"] == "MINISTERE", m.start(), code))
        return min(trouves)[2] if trouves else None

    return list(orgs.values()), resoudre


def _valeur_ancrage(c):
    v = {"annee": c.get("annee"), "valeur": c.get("valeur"), "type_valeur": c["type_valeur"]}
    if c.get("valeur_texte") is not None:
        v["valeur_texte"] = c["valeur_texte"]
    return v


def construire_ancrages(ref, chemin_organisations):
    """Pose organisations, échelon des cadres, ancrages et niveaux de planification par ancrage. Retourne le bilan."""
    inds = ref["indicateurs"]
    types_doc = {d["id"]: d["type_document"] for d in ref["documents_source"]}
    niveaux_doc = {d["id"]: d.get("niveau_planification") for d in ref["documents_source"]}
    organisations, resoudre = lire_organisations(chemin_organisations)
    cadres = {}
    for c in ref["cadres_strategiques"]:
        echelon = "INTERNATIONAL" if c["id"] == CADRE_ODD else ECHELON_PAR_TYPE.get(types_doc.get(c["document_id"]), M)
        niveau = None if c["id"] == CADRE_ODD else niveaux_doc.get(c["document_id"])
        c["echelon"], c["echelon_statut"] = echelon, "DEDUIT" if echelon != M else "MANQUANT"
        c["niveau_planification"] = niveau if niveau in ORDRE_ANCRAGES else None
        cadres[c["id"]] = c
    non_resolus = collections.Counter()

    def responsable(texte, base):
        if not texte or texte == M:
            return {"organisation": M, "texte": M, "statut": "MANQUANT"}
        code = resoudre(texte)
        if code is None:
            non_resolus[texte] += 1
        return {"organisation": code or M, "texte": texte, "statut": "DEDUIT", "base": base}

    par_id = {i["id_unique"]: i for i in inds}
    for i in inds:
        ancrages, vus = [], set()
        struct = i.get("structure_responsable") or M

        def poser(cadre_id, noeud, role, contribution, statut, **plus):
            cle = (cadre_id, noeud, plus.get("via_indicateur"))
            if cle in vus:
                return
            vus.add(cle)
            c = cadres.get(cadre_id, {})
            a = {"cadre_id": cadre_id, "noeud_code": noeud, "role": role, "type_contribution": contribution, "statut": statut,
                 "niveau_planification": c.get("niveau_planification"), "echelon": c.get("echelon", M)}
            if contribution == "DIRECTE":
                propres = [x for x in i.get("cibles", []) if x["cadre_id"] == cadre_id and (x.get("noeud_code") in (None, noeud) or noeud is None)]
                refs = sorted((x for x in propres if x["type_valeur"] == "REFERENCE"), key=lambda x: x.get("annee") or 0)
                cib = sorted((x for x in propres if x["type_valeur"] != "REFERENCE"), key=lambda x: (x.get("annee") or 0, x["type_valeur"] == "CIBLE_FINALE"))
                a["valeur_reference"] = _valeur_ancrage(refs[-1]) if refs else None
                a["derniere_cible"] = _valeur_ancrage(cib[-1]) if cib else None
                a["nb_cibles"] = len(cib)
                a["responsable_collecte"] = responsable(struct, "Structure responsable écrite dans le document pour l'activité ou l'indicateur ; la structure chargée de la collecte n'est pas nommée à part.")
            a.update(plus)
            ancrages.append(a)

        for t in i.get("tracabilite", []):
            c = cadres.get(t["cadre_id"], {})
            directe = t["type_lien"] == "MESURE_DIRECTE"
            if c.get("echelon") == "NATIONAL":
                role = "TRACEUR_PND" if directe else "CONTRIBUTION_PND"
            else:
                role = ROLE_PAR_ECHELON.get(c.get("echelon"), "SUIVI_OPERATIONNEL")
            plus = {"base": t["commentaire"]} if t.get("commentaire") else {}
            poser(t["cadre_id"], t["noeud_code"], role, "DIRECTE" if directe else "INDIRECTE",
                  "SOURCE_DIRECTE" if directe else "DEDUIT", **plus)
        for x in i.get("cibles", []):                    # valeur écrite dans un cadre sans rattachement à un nœud
            if not any(a["cadre_id"] == x["cadre_id"] and a["type_contribution"] == "DIRECTE" for a in ancrages):
                c = cadres.get(x["cadre_id"], {})
                poser(x["cadre_id"], None, "TRACEUR_PND" if c.get("echelon") == "NATIONAL" else ROLE_PAR_ECHELON.get(c.get("echelon"), "SUIVI_OPERATIONNEL"),
                      "DIRECTE", "SOURCE_DIRECTE", base="Valeur écrite dans le document, sans rattachement à un nœud du cadre.")
        for o in i.get("correspondance_odd", []):
            poser(CADRE_ODD, o.get("noeud_code"), "CORRESPONDANCE_ODD", "INDIRECTE", o["statut"], base=o.get("base"))
        i["ancrages"] = ancrages

    # Séries statistiques : ancrages hérités des indicateurs de plan liés (un par ancrage direct du plan)
    for p in inds:
        if not est_planification(p):
            continue
        for l in p.get("indicateurs_lies", []):
            s = par_id.get(l["id_unique"])
            if s is None or s is p:
                continue
            deja = {(a["cadre_id"], a["noeud_code"], a.get("via_indicateur")) for a in s["ancrages"]}
            for a in p["ancrages"]:
                if a["type_contribution"] != "DIRECTE" or (a["cadre_id"], a["noeud_code"], p["id_unique"]) in deja:
                    continue
                s["ancrages"].append({"cadre_id": a["cadre_id"], "noeud_code": a["noeud_code"], "role": a["role"], "type_contribution": "HERITEE",
                                      "statut": "VALIDE" if l.get("statut") == "VALIDE" else "DEDUIT", "niveau_planification": a["niveau_planification"],
                                      "echelon": a["echelon"], "via_indicateur": p["id_unique"],
                                      "base": f"Série liée à {p['id_unique']} (relation {l['relation']}, lien {'validé' if l.get('statut') == 'VALIDE' else 'déduit, à valider'})."})

    # Niveaux de planification par ancrage, niveau principal, responsable de collecte
    hors = 0
    for i in inds:
        groupes = collections.OrderedDict()
        for a in i["ancrages"]:
            if a["niveau_planification"]:
                groupes.setdefault((a["niveau_planification"], a["type_contribution"]), []).append(a["cadre_id"])
        ordre_c = {"DIRECTE": 0, "HERITEE": 1, "INDIRECTE": 2}
        i["niveaux_planification"] = [{"niveau": n, "type_contribution": t, "cadres": sorted(set(c))}
                                      for (n, t), c in sorted(groupes.items(), key=lambda kv: (ORDRE_ANCRAGES.index(kv[0][0]), ordre_c[kv[0][1]]))]
        if i.get("niveau_planification") in (M, None, HORS_PLANIFICATION):
            i.update(niveau_planification=HORS_PLANIFICATION, niveau_planification_statut="NON_APPLICABLE",
                     niveau_planification_base="Série statistique qu'aucun instrument de planification des sources ne reprend (aucun ancrage) ; la Loi n°034-2018/AN ne classe pas les publications statistiques.")
            if "niveau_planification" in i.get("metadonnees_manquantes", []):
                i["metadonnees_manquantes"].remove("niveau_planification")
            hors += 1
        for s in i.get("series", []):
            s["responsable_collecte"] = responsable(s.get("source_primaire"), "Mention « Source » du tableau : structure productrice de la donnée.")
        directs = [a["responsable_collecte"] for a in i["ancrages"] if a.get("responsable_collecte", {}).get("statut") == "DEDUIT"]
        de_series = [s["responsable_collecte"] for s in i.get("series", []) if s["responsable_collecte"]["statut"] == "DEDUIT"]
        i["responsable_collecte"] = (de_series or directs or [{"organisation": M, "texte": M, "statut": "MANQUANT"}])[0]

    cites = collections.Counter(r["organisation"] for i in inds for r in [i["responsable_collecte"]] if r["organisation"] != M)
    for o in organisations:
        o["nb_indicateurs"] = cites.get(o["code"], 0)
    ref["organisations"] = organisations
    conv = ref["referentiel"].setdefault("conventions", {})
    conv["ancrages"] = ("Un indicateur est une entité unique ; ancrages[] liste chaque cadre où il figure (type_contribution DIRECTE), auquel il est rattaché par "
                        "alignement ou correspondance ODD (INDIRECTE) ou dont il hérite par un indicateur de plan lié (HERITEE). Rôle déduit de l'échelon du cadre : "
                        "TRACEUR_PND, CONTRIBUTION_PND, CONTRIBUTION_SECTORIELLE, SUIVI_OPERATIONNEL, CORRESPONDANCE_ODD. valeur_reference et derniere_cible "
                        "résument cibles[] pour ce cadre.")
    conv["echelon"] = "Échelon du cadre déduit du type de document (INTERNATIONAL : ODD ; NATIONAL : PND ; SECTORIEL : politiques sectorielles ; MINISTERIEL : plan d'action et PTA) ; attribut distinct du niveau de planification de la loi."
    conv["niveau_planification"] = (conv.get("niveau_planification", "").split(" [MANQUANT] pour une série")[0].rstrip()
                                    + " Le niveau est porté par chaque ancrage (niveaux_planification) ; niveau_planification est le niveau principal (ancrages directs, ou hérité). "
                                      "HORS_PLANIFICATION : série statistique sans aucun ancrage.").strip()
    conv["organisations"] = f"organisations[] et l'historique des sigles viennent de {FICHIER_ORGANISATIONS} (chronologie et sigles des Annuaires). responsable_collecte : statut DEDUIT, à valider."
    return {"fichier_organisations": FICHIER_ORGANISATIONS if organisations else f"{M} : {FICHIER_ORGANISATIONS} introuvable",
            "organisations": len(organisations), "sigles": sum(len(o["sigles"]) for o in organisations),
            "ancrages": sum(len(i["ancrages"]) for i in inds),
            "par_role": dict(collections.Counter(a["role"] for i in inds for a in i["ancrages"])),
            "par_type_contribution": dict(collections.Counter(a["type_contribution"] for i in inds for a in i["ancrages"])),
            "indicateurs_a_plusieurs_niveaux": sum(1 for i in inds if len({n["niveau"] for n in i["niveaux_planification"]}) > 1),
            "indicateurs_hors_planification": hors,
            "responsable_collecte_resolu": sum(1 for i in inds if i["responsable_collecte"]["organisation"] != M),
            "responsable_collecte_texte_non_resolu": dict(non_resolus.most_common())}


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


# ============================================================================== 0. DÉDOUBLONNAGE (modèle 1.6.0)
# Un indicateur = un concept statistique. Les variantes de rédaction, les éditions successives d'un même tableau et les
# découpages (par opérateur, par sexe…) ne créent pas d'indicateur : ils deviennent des observations du même indicateur
# (dimensions SEX, AGE, REF_AREA, VENTILATION) ou des ancrages supplémentaires.
#   Règle 1 : normalisation du libellé (présentation, unité, années, casse, accents, mots vides).
#   Règle 2 : séparation du concept et de la dimension (« par opérateur », « selon le sexe », nom d'un opérateur…).
#   Règle 3 : blocage si l'unité, le multiplicateur, la nature de la mesure ou le caractère flux / stock diffèrent,
#             ou si un mot porteur de sens distingue les deux libellés (fixe / mobile, voix / SMS, Burkina / UEMOA…).
#   Règle 4 : score de similarité et seuils : doublon exact, variante désagrégée, zone grise (A_VALIDER), distinct.
# Les anciens identifiants ne sont jamais réutilisés : ils restent dans registre_ids.json et dans identifiants_fusionnes.
FICHIER_DEDOUBLONNAGE = "10_dedoublonnage_decisions.csv"
SEUIL_DOUBLON = 0.95        # score à partir duquel deux libellés désignent le même indicateur
SEUIL_VARIANTE = 0.80       # score minimal (dimension retirée) pour une variante désagrégée
SEUIL_VOISIN = 0.75         # en dessous : indicateurs distincts
# Mots qui nomment une mesure sans dire ce qui est mesuré : un libellé qui n'en contient pas d'autre ne désigne pas un concept
MOTS_DE_MESURE = {"cout", "duree", "dur", "nombr", "total", "volum", "montant", "valeur", "effectif", "taux", "annee", "prix", "tarif"}
SEUIL_ACTIVITE = 0.60       # indicateurs de plan : similarité minimale des activités mesurées, d'un plan à l'autre
COLONNES_DEDOUBLONNAGE = ["ID_conservé", "Libellé_conservé", "ID_comparé", "Libellé_comparé", "Unité_conservé", "Unité_comparé", "Score",
                          "Dimension", "Classement", "Motif", "Décision", "Observation"]

PREFIXES_PRESENTATION = re.compile(
    r"^((evolution|situation|repartition|recapitulatif|etat|niveau|point|bilan)\s+(annuelle?\s+|globale?\s+)?(de la|de l|des|du|de|d)\s+)+")
# Opérateurs cités par les Annuaires : valeurs de la dimension OPERATEUR (codes locaux, portés par VENTILATION)
OPERATEURS = [("ONATEL_SA", r"\bonatel( sa)?\b|\bmoov( africa)?\b"),
              ("ORANGE_BF", r"\borange( burkina( faso)?| bf)?( sa)?\b"),
              ("TELECEL_FASO", r"\btelecel( faso)?( sa)?\b")]
TOTAL_OPERATEURS = re.compile(r"\b(des|de l ensemble des|tous les) operateurs?\b")
# Locutions de découpage. « par an », « par abonnement », « par carte SIM » sont des dénominateurs, pas des dimensions.
DIMENSIONS = [("OPERATEUR", r"operateurs?"), ("SEX", r"sexe|genre"), ("AGE", r"tranches? d age|groupes? d age|age"),
              ("REF_AREA", r"regions?|provinces?|communes?|localites?|milieux?( de residence)?"),
              ("VENTILATION", r"categories?( professionnelles?)?|types?|natures?( de depenses?)?|sources? de financement|statuts?|secteurs?|"
                              r"technologies?|structures?|emplois?|corps")]
PIVOT = r"\b(et )?(par|selon|suivant|ventile par|reparti par)\s+(le |la |les |l )?"
CODES_OPERATEUR = {"ORANGE": "ORANGE_BF", "ORANGE_BF_SA": "ORANGE_BF", "ORANGE_BURKINA_FASO_SA": "ORANGE_BF", "ORANGE_SA": "ORANGE_BF",
                   "TELECEL_FASO_SA": "TELECEL_FASO", "TELECEL": "TELECEL_FASO", "ONATEL": "ONATEL_SA"}
LIBELLES_OPERATEUR = [(r"\b(de l[’']op[ée]rateur |de |d[’'])?(ONATEL|MOOV)( AFRICA)?( SA)?\b", "ONATEL_SA"),
                      (r"\b(de l[’']op[ée]rateur |de |d[’'])?ORANGE( BURKINA( FASO)?| BF)?( SA)?\b", "ORANGE_BF"),
                      (r"\b(de l[’']op[ée]rateur |de |d[’'])?TELECEL( FASO)?( SA)?\b", "TELECEL_FASO")]
MOTS_VIDES_DEDOUBLONNAGE = {"de", "la", "le", "du", "des", "en", "l", "d", "les", "et", "a", "au", "aux", "un", "une", "sur", "dans", "pour"}
# Mots qui ne changent pas le concept mesuré : leur présence d'un seul côté ne bloque pas une fusion
MOTS_NEUTRES = {"disponibl", "total", "global", "ensembl", "annuel", "nombr", "evolution", "ttc", "conclu", "realis", "par", "an"}
FLUX = re.compile(r"\b(nouveaux?|nouvelles?|supplementaires?|additionnels?|au cours de l annee|dans l annee)\b")
STOCK = re.compile(r"\b(cumul|cumule|cumulee?s?|parc|stock|existants?)\b")
RANG_DOCUMENT = {"ANNUAIRE": 2, "TDB": 1}


def _base_libelle(libelle):
    """Règle 1 : minuscules, sans accents, sans unité ni années."""
    s = sans_accents(str(libelle).lower().replace("œ", "oe"))
    s = re.sub(r"[’'`]", " ", s)
    s = re.sub(r"\(\s*(en|pour)\s[^()]*\)|\(\s*(gbps|mbps|kbps|%|fcfa|f cfa|km|mn|minutes?|nombre|milli(on|ard)s?[^()]*)\s*\)", " ", s)
    s = re.sub(r"\b(de|entre)\s+(19|20)\d\d\s+(a|et)(\s+(19|20)\d\d)?\b|\ben (19|20)\d\d\b|\b(19|20)\d\d\b", " ", s)
    s = re.sub(r"\ben (milliers?|millions?|milliards?)( de)?( f ?cfa| francs? cfa| minutes?)?\b|\ben (gigabits?|megabits?) par seconde\b|"
               r"\ben (pourcentage|f ?cfa( ttc)?|minutes?|mn|km)\b", " ", s)
    s = re.sub(r"\breseaux? mobiles?\b", "telephonie mobile", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+]+", " ", s)).strip()


def _racine_et_dimensions(texte):
    s, dims = texte, {}
    for code, motif in OPERATEURS:
        if re.search(motif, s):
            dims["OPERATEUR"] = code if "OPERATEUR" not in dims else "?"        # deux opérateurs cités : pas une valeur unique
            s = re.sub(motif, " ", s)
    if "OPERATEUR" not in dims and TOTAL_OPERATEURS.search(s) and re.search(r"\b(total|ensemble|global)\b", s):
        dims["OPERATEUR"] = "_T"
        s = re.sub(r"\b(total|ensemble|global|annuel)\b", " ", TOTAL_OPERATEURS.sub(" ", s))
    for concept, motif in DIMENSIONS:
        for m in list(re.finditer(PIVOT + r"(" + motif + r")\b", s))[::-1]:
            critere = racine(m.group(4).split()[0])
            if concept == "OPERATEUR":
                dims.setdefault(concept, "*")
            else:
                dims[concept] = "+".join(sorted(set(filter(None, [dims.get(concept), critere]))))
            s = s[:m.start()] + " " + s[m.end():]
    s = re.sub(r"\bde l operateur\b|\bdes operateurs\b", " ", s)
    s = PREFIXES_PRESENTATION.sub("", re.sub(r"\s+", " ", s).strip())
    s = re.sub(r"\bnombre total\b", "nombre", s)
    return " ".join(racine(m) for m in s.split() if m not in MOTS_VIDES_DEDOUBLONNAGE), dims


def decomposer_libelle(libelle):
    """Règles 1 et 2. Renvoie (racine du concept, racine de la ligne, dimensions {concept: valeur ou critère}).
    Un libellé « ligne (titre du tableau) » garde sa ligne à part : deux lignes différentes d'un même tableau restent distinctes."""
    m = re.match(r"^(.{3,}?)\s\((.+)\)$", str(libelle).strip())
    if m and len(m.group(2).split()) >= 4:
        ligne, dl = _racine_et_dimensions(_base_libelle(m.group(1)))
        titre, dt = _racine_et_dimensions(_base_libelle(m.group(2)))
        dims = dict(dt)
        for k, v in dl.items():
            dims[k] = v if dims.get(k) in (None, "*") else dims[k]
        return (ligne + " " + titre).strip(), ligne, dims
    complet, dims = _racine_et_dimensions(_base_libelle(libelle))
    return complet, "", dims


def _similarite(a, b):
    if a == b:
        return 1.0
    ma, mb = set(a.split()), set(b.split())
    if not ma or not mb:
        return 0.0
    return (difflib.SequenceMatcher(None, a, b).ratio() + len(ma & mb) / len(ma | mb)) / 2


def similarite_libelles(da, db):
    """Règle 4 : score de 0 à 1 (moyenne de la similarité de séquence et du recouvrement des mots) ; pour deux lignes de
    tableau, le plus faible des deux scores (ligne, libellé complet)."""
    s = _similarite(da[0], db[0])
    if da[1] and db[1]:
        s = min(s, _similarite(da[1], db[1]))
    return round(s, 3)


def ecart_substantiel(a, b):
    """Règle 3 : mots présents d'un seul côté et porteurs de sens (ni neutres, ni simple variante d'orthographe)."""
    ma, mb = set(a.split()), set(b.split())
    ecart = []
    for seul, autre in ((ma - mb, mb), (mb - ma, ma)):
        for mot in seul:
            if mot in MOTS_NEUTRES or mot.isdigit() and len(mot) < 2:
                continue
            if not any(len(mot) > 4 and difflib.SequenceMatcher(None, mot, x).ratio() >= 0.9 for x in autre):
                ecart.append(mot)
    return sorted(ecart)


def mode_calcul(racine_libelle):
    """Règle 3 : nature de la mesure (taux, nombre…) et caractère flux / stock."""
    return classe_mesure(racine_libelle), ("FLUX" if FLUX.search(racine_libelle) else "STOCK" if STOCK.search(racine_libelle) else "")


def _cadres_directs(ind):
    """Cadres où l'indicateur est écrit (ceux de ses cibles), avec le nœud mesuré."""
    out = collections.defaultdict(set)
    for c in ind.get("cibles", []):
        out[c["cadre_id"]].add(c["noeud_code"])
    if not out:
        for t in ind.get("tracabilite", []):
            if not t.get("lien_pnd_deduit"):
                out[t["cadre_id"]].add(t["noeud_code"])
    return out


def _rang_recence(ind):
    """Édition la plus récente où figure l'indicateur : (année, Annuaire avant Tableau de bord)."""
    rangs = [(0, 0)]
    for l in ind.get("libelles_source", []):
        doc = l["source"]["document_id"]
        annee = max([int(x) for x in re.findall(r"(?:19|20)\d\d", doc)] or [0])
        rangs.append((annee, max([v for k, v in RANG_DOCUMENT.items() if k in doc] or [0])))
    return max(rangs)


def comparer_indicateurs(a, b, da, db, noeuds):
    """Classe une paire : (classement, score, dimension, motif). Classement : DOUBLON_EXACT, VARIANTE_DESAGREGEE, A_VALIDER, None."""
    score = similarite_libelles(da, db)
    if score < SEUIL_VOISIN:
        return None, score, "", ""
    dims_a, dims_b = da[2], db[2]
    dimension = ", ".join(sorted(k for k in set(dims_a) | set(dims_b) if dims_a.get(k) != dims_b.get(k)))
    ecart = ecart_substantiel(da[0], db[0])
    ua, ub = a.get("unite"), b.get("unite")
    blocages = []
    if ua != ub:
        blocages.append(f"unité absente d'un côté ({ua} / {ub})" if M in (ua, ub) else f"unités différentes ({ua} / {ub})")
    elif a.get("unit_mult", 0) != b.get("unit_mult", 0) and est_serie(a):
        blocages.append(f"multiplicateurs différents (10^{a.get('unit_mult', 0)} / 10^{b.get('unit_mult', 0)})")
    if mode_calcul(da[0]) != mode_calcul(db[0]):
        blocages.append("mode de calcul différent (" + " / ".join("-".join(filter(None, mode_calcul(x[0]))) for x in (da, db)) + ")")
    if ecart:
        blocages.append("mots propres à un seul libellé : " + ", ".join(ecart))
    if a.get("niveau_resultat") != b.get("niveau_resultat"):
        blocages.append(f"niveaux de résultat différents ({a.get('niveau_resultat')} / {b.get('niveau_resultat')})")

    if not est_serie(a):                                                        # indicateurs de plan
        ca, cb = _cadres_directs(a), _cadres_directs(b)
        communs = [c for c in ca if c in cb and ca[c] != cb[c]]
        if communs:
            if score < SEUIL_DOUBLON or len(da[0].split()) < 4 or ecart:
                return None, score, dimension, ""                               # libellé générique : propre à chaque activité
            blocages.append(f"même plan ({communs[0]}), activités différentes")
        else:
            libs_a = [noeuds.get(n, "") for ns in ca.values() for n in ns]
            libs_b = [noeuds.get(n, "") for ns in cb.values() for n in ns]
            sim_act = max([_similarite(x, y) for x in libs_a for y in libs_b] or [0])
            if sim_act < SEUIL_ACTIVITE:
                if score < SEUIL_DOUBLON or len(da[0].split()) < 4:
                    return None, score, dimension, ""
                blocages.append(f"activités mesurées différentes (similarité {sim_act:.2f})")
        if score >= SEUIL_DOUBLON and not blocages:
            return "DOUBLON_EXACT", score, "", "Même indicateur écrit dans plusieurs plans pour la même activité."
        if score >= SEUIL_DOUBLON or (not ecart and score >= SEUIL_VARIANTE):
            return "A_VALIDER", score, dimension, " ; ".join(blocages) or "libellés proches"
        return None, score, dimension, ""

    emplacements = [{(l["source"]["document_id"], l["source"].get("localisation")) for l in x.get("libelles_source", [])} for x in (a, b)]
    if emplacements[0] & emplacements[1]:
        blocages.append("deux lignes du même tableau (" + ", ".join(sorted(emplacements[0] & emplacements[1])[0]) + ")")
    for d in (da, db):                                                          # séries statistiques
        if not set((d[1] or d[0]).split()) - MOTS_DE_MESURE and "libellé trop court" not in " ".join(blocages):
            blocages.append("libellé trop court pour désigner un concept (tableau à plusieurs niveaux d'en-tête)")
    if not blocages:
        if not dimension and score >= SEUIL_DOUBLON:
            return "DOUBLON_EXACT", score, "", "Même série d'une édition à l'autre ou variante de rédaction."
        if dimension and score >= SEUIL_VARIANTE:
            return "VARIANTE_DESAGREGEE", score, dimension, "Même concept, découpage différent."
        return "A_VALIDER", score, dimension, "libellés proches, sans dimension claire"
    if score >= SEUIL_DOUBLON or (score >= SEUIL_VARIANTE and not ecart):
        return "A_VALIDER", score, dimension, " ; ".join(blocages)
    return None, score, dimension, ""


def _cle_obs(o):
    return "|".join(str(o.get(k, "_T")) for k in ("REF_AREA", "TIME_PERIOD", "SEX", "AGE", "VENTILATION"))


def _libelle_concept(libelle):
    """Libellé du concept quand l'indicateur conservé porte lui-même un découpage : le nom de l'opérateur devient
    « par opérateur », la locution de découpage (« selon le sexe », « par catégorie »…) est retirée."""
    out = libelle
    for motif, _ in LIBELLES_OPERATEUR:
        out = re.sub(motif, "par opérateur", out, count=1, flags=re.I)
    plat = re.sub(r"[’'`]", " ", sans_accents(out.lower()))
    if len(plat) == len(out):
        for concept, motif in DIMENSIONS:
            if concept != "OPERATEUR":
                for m in list(re.finditer(PIVOT + r"(" + motif + r")\b", plat))[::-1]:
                    out, plat = out[:m.start()] + out[m.end():], plat[:m.start()] + plat[m.end():]
    return re.sub(r"\s+", " ", out).strip()


def fusionner_groupe(parent, membres, infos, decompositions):
    """Fond les membres dans le parent. infos[id] = (classement, score, dimension, statut). Renvoie le bilan du groupe."""
    bilan = {"observations_reprises": 0, "observations_redondantes": 0, "conflits": 0, "cibles_reprises": 0}
    dims_parent = decompositions[parent["id_unique"]][2]
    serie = parent["series"][0] if parent.get("series") else None
    index = {_cle_obs(o): o for o in serie["observations"]} if serie else {}
    fusionnes = []
    for o in (serie["observations"] if serie else []):
        o["VENTILATION"] = CODES_OPERATEUR.get(o["VENTILATION"], o["VENTILATION"])
    if serie:
        index = {_cle_obs(o): o for o in serie["observations"]}
        operateur = dims_parent.get("OPERATEUR")
        if dims_parent and any(infos[m["id_unique"]][0] == "VARIANTE_DESAGREGEE" for m in membres):
            if operateur not in (None, "_T", "*", "?"):                        # le parent lui-même ne porte qu'un opérateur
                for o in serie["observations"]:
                    if o["VENTILATION"] == "_T":
                        o["VENTILATION"] = operateur
                index = {_cle_obs(o): o for o in serie["observations"]}
            parent["libelle"] = _libelle_concept(parent["libelle"])
            serie["libelle"] = parent["libelle"]
    for m in membres:
        classement, score, dimension, statut = infos[m["id_unique"]]
        dims = decompositions[m["id_unique"]][2]
        operateur = dims.get("OPERATEUR")
        entree = {"id_unique": m["id_unique"], "libelle": m["libelle"], "type_fusion": classement, "statut": statut, "score": score,
                  "dimension": None, "sources": [l["source"] for l in m.get("libelles_source", [])],
                  "observations_reprises": 0, "observations_redondantes": 0, "conflits": 0}
        if classement == "VARIANTE_DESAGREGEE":
            entree["dimension"] = {"concept": dimension or "VENTILATION",
                                   "valeur": operateur if operateur not in (None, "*", "?") else None}
        for sm in m.get("series", []):
            if serie is None:
                parent.setdefault("series", []).append(sm)
                serie, index = sm, {_cle_obs(o): o for o in sm["observations"]}
                entree["observations_reprises"] += len(sm["observations"])
                continue
            for o in sm["observations"]:
                o = dict(o)
                o["VENTILATION"] = CODES_OPERATEUR.get(o["VENTILATION"], o["VENTILATION"])
                if classement == "VARIANTE_DESAGREGEE" and operateur not in (None, "_T", "*", "?") and o["VENTILATION"] == "_T":
                    o["VENTILATION"] = operateur
                cle = _cle_obs(o)
                deja = index.get(cle)
                if deja is None:
                    serie["observations"].append(o)
                    index[cle] = o
                    entree["observations_reprises"] += 1
                elif deja.get("OBS_VALUE") == o.get("OBS_VALUE") or o.get("OBS_VALUE") is None:
                    entree["observations_redondantes"] += 1
                elif deja.get("OBS_VALUE") is None:
                    deja.update(o)
                    entree["observations_reprises"] += 1
                else:
                    entree["conflits"] += 1
                    parent.setdefault("historique_conflits", []).append({
                        "champ": "observation", "cle": cle, "valeur_retenue": deja.get("OBS_VALUE"), "source_retenue": serie["source"],
                        "valeur_ecartee": o.get("OBS_VALUE"), "source_ecartee": sm["source"], "regle": "DEDOUBLONNAGE_EDITION_LA_PLUS_RECENTE"})
        cibles_vues = {(c["cadre_id"], c["noeud_code"], c["type_valeur"], c.get("annee")) for c in parent.get("cibles", [])}
        for c in m.get("cibles", []):
            if (c["cadre_id"], c["noeud_code"], c["type_valeur"], c.get("annee")) not in cibles_vues:
                parent.setdefault("cibles", []).append(c)
                bilan["cibles_reprises"] += 1
        traces = {(t["cadre_id"], t["noeud_code"]) for t in parent.get("tracabilite", [])}
        parent.setdefault("tracabilite", []).extend(t for t in m.get("tracabilite", []) if (t["cadre_id"], t["noeud_code"]) not in traces)
        connus = {(l["source"]["document_id"], l["source"].get("localisation")) for l in parent.get("libelles_source", [])}
        for l in m.get("libelles_source", []):                                  # un libellé par emplacement de source
            if (l["source"]["document_id"], l["source"].get("localisation")) not in connus:
                connus.add((l["source"]["document_id"], l["source"].get("localisation")))
                parent.setdefault("libelles_source", []).append(l)
        parent.setdefault("historique_conflits", []).extend(m.get("historique_conflits", []))
        parent.setdefault("controles_coherence", []).extend(m.get("controles_coherence", []))
        liens = {l["id_unique"] for l in parent.get("indicateurs_lies", [])}
        for l in m.get("indicateurs_lies", []):
            if l["id_unique"] not in liens:
                parent.setdefault("indicateurs_lies", []).append(l)
        for champ in ("definition", "formule_math"):                           # métadonnée absente du parent, écrite chez le membre
            prefixe = "formule" if champ == "formule_math" else champ
            if parent.get(champ) == M and m.get(champ) not in (None, M):
                parent[champ], parent[prefixe + "_statut"], parent[prefixe + "_source"] = m[champ], m.get(prefixe + "_statut"), m.get(prefixe + "_source")
        for axe in ("geo", "genre", "age"):
            dp, dm = parent["desagregation"][axe], m["desagregation"][axe]
            if dm.get("statut") == "DISPONIBLE":
                if dp.get("statut") != "DISPONIBLE":
                    parent["desagregation"][axe] = dict(dm)
                else:
                    dp["niveaux"] = sorted(set(dp.get("niveaux", [])) | set(dm.get("niveaux", [])))
        for k in ("observations_reprises", "observations_redondantes", "conflits"):
            bilan[k] += entree[k]
        fusionnes.append(entree)
    if serie:
        serie["observations"].sort(key=lambda o: (o["REF_AREA"], o["VENTILATION"], o["SEX"], o["AGE"], str(o["TIME_PERIOD"])))
        ventilations = sorted({o["VENTILATION"] for o in serie["observations"]} - {"_T"})
        if ventilations and any(f["type_fusion"] == "VARIANTE_DESAGREGEE" for f in fusionnes):
            parent["desagregation"]["autres"] = [{"statut": "DISPONIBLE", "niveaux": ventilations, "detail": f"{len(ventilations)} modalités (après regroupement des variantes).",
                                                  "source": serie["source"]}]
    parent["metadonnees_manquantes"] = [c for c in parent.get("metadonnees_manquantes", []) if parent.get(c) == M]
    parent["identifiants_fusionnes"] = fusionnes
    return bilan


def dedoublonner(ref, chemin):
    """Applique les quatre règles à ref["indicateurs"] (modifié sur place). Lit et réécrit le fichier d'arbitrage : la colonne
    « Décision » accepte FUSIONNER (la paire est fondue) ou DISTINCT (la paire reste séparée, même si le script la fondait).
    Renvoie (bilan, table {ancien identifiant: identifiant conservé})."""
    inds = ref["indicateurs"]
    par_id = {i["id_unique"]: i for i in inds}
    decisions = {}
    if chemin.exists():
        with outils_csv.ouvrir_csv(chemin) as f:
            for r in csv.DictReader(f, delimiter=";"):
                d = sans_accents(r.get("Décision") or "").strip().upper()
                paire = frozenset((r.get(COLONNES_DEDOUBLONNAGE[0], "").strip(), r.get(COLONNES_DEDOUBLONNAGE[2], "").strip()))
                if d in ("FUSIONNER", "DISTINCT") and len(paire) == 2 and paire <= set(par_id):
                    decisions[paire] = (d, (r.get("Observation") or "").strip())
    decomp = {i["id_unique"]: decomposer_libelle(i["libelle"]) for i in inds}
    noeuds = {n["code"]: _racine_et_dimensions(_base_libelle(re.sub(r"^\s*Activit[ée]\s*[\d.]+\s*:?", "", n.get("libelle", ""))))[0]
              for c in ref.get("cadres_strategiques", []) for n in c.get("noeuds", [])}
    avant = {"indicateurs": len(inds), "observations": sum(len(s["observations"]) for i in inds for s in i.get("series", [])),
             "cibles": sum(len(i.get("cibles", [])) for i in inds)}

    # Règles 1 à 4 sur chaque paire de même nature (série avec série, indicateur de plan avec indicateur de plan)
    paires = {}
    for groupe in ([i for i in inds if est_serie(i)], [i for i in inds if not est_serie(i)]):
        for x in range(len(groupe)):
            for y in range(x + 1, len(groupe)):
                a, b = groupe[x], groupe[y]
                classement, score, dimension, motif = comparer_indicateurs(a, b, decomp[a["id_unique"]], decomp[b["id_unique"]], noeuds)
                cle = frozenset((a["id_unique"], b["id_unique"]))
                if classement or cle in decisions:
                    paires[cle] = [classement or "DISTINCT", score, dimension, motif]

    # Groupes : fusions automatiques + décisions FUSIONNER ; DISTINCT retire l'arête
    chef = {i: i for i in par_id}
    def trouver_chef(x):
        while chef[x] != x:
            chef[x] = chef[chef[x]]
            x = chef[x]
        return x
    for cle, (classement, score, dimension, motif) in sorted(paires.items(), key=lambda kv: sorted(kv[0])):
        decision = decisions.get(cle, ("", ""))[0]
        if decision == "FUSIONNER" or (classement in ("DOUBLON_EXACT", "VARIANTE_DESAGREGEE") and decision != "DISTINCT"):
            a, b = sorted(cle)
            chef[trouver_chef(b)] = trouver_chef(a)
    groupes = collections.defaultdict(list)
    for i in inds:
        groupes[trouver_chef(i["id_unique"])].append(i)
    for cle, (decision, _) in decisions.items():                                # DISTINCT : le second identifiant sort du groupe
        a, b = sorted(cle)
        if decision == "DISTINCT" and trouver_chef(a) == trouver_chef(b):
            g = groupes[trouver_chef(a)]
            sorti = par_id[b] if g[0]["id_unique"] != b else par_id[a]
            if sorti in g and len(g) > 1:
                g.remove(sorti)
                groupes["#" + sorti["id_unique"]] = [sorti]

    # Un groupe où un opérateur doit être porté par VENTILATION alors que VENTILATION sert déjà : pas de fusion automatique
    alias, lignes, bilan_groupes, retires = {}, [], [], set()
    total = collections.Counter()
    for g in groupes.values():
        if len(g) < 2:
            continue
        def priorite(i):
            d = decomp[i["id_unique"]][2].get("OPERATEUR")
            return (d not in (None, "_T", "*"), len(decomp[i["id_unique"]][2]), tuple(-x for x in _rang_recence(i)), i["id_unique"])
        g.sort(key=priorite)
        parent, membres = g[0], g[1:]
        croise = [i for i in g if decomp[i["id_unique"]][2].get("OPERATEUR") not in (None, "_T", "*")
                  and any(o["VENTILATION"] != "_T" for s in i.get("series", []) for o in s["observations"])]
        operateurs = [decomp[i["id_unique"]][2].get("OPERATEUR") for i in g]
        if (croise and len({decomp[i["id_unique"]][2].get("OPERATEUR") for i in g}) > 1) or "?" in operateurs:
            for m in membres:
                cle = frozenset((parent["id_unique"], m["id_unique"]))
                if decisions.get(cle, ("",))[0] != "FUSIONNER":
                    p = paires.get(cle) or [None, similarite_libelles(decomp[parent["id_unique"]], decomp[m["id_unique"]]), "OPERATEUR", ""]
                    paires[cle] = ["A_VALIDER", p[1], p[2] or "OPERATEUR",
                                   "découpages croisés (opérateur et autre critère) : la dimension VENTILATION est déjà utilisée"]
            for cle in [k for k in paires if k <= {i["id_unique"] for i in g} and parent["id_unique"] not in k]:
                del paires[cle]
            continue
        infos = {}
        for m in membres:
            cle = frozenset((parent["id_unique"], m["id_unique"]))
            directes = [paires[k] for k in paires if m["id_unique"] in k and k <= {i["id_unique"] for i in g}
                        and paires[k][0] in ("DOUBLON_EXACT", "VARIANTE_DESAGREGEE")]
            p = paires.get(cle)
            if not p or p[0] not in ("DOUBLON_EXACT", "VARIANTE_DESAGREGEE"):
                p = max(directes, key=lambda x: x[1]) if directes else ["DOUBLON_EXACT", similarite_libelles(decomp[parent["id_unique"]], decomp[m["id_unique"]]), "", ""]
            dims_p, dims_m = decomp[parent["id_unique"]][2], decomp[m["id_unique"]][2]
            classement = "VARIANTE_DESAGREGEE" if dims_p != dims_m else "DOUBLON_EXACT"
            dimension = ", ".join(sorted(dims_m or dims_p)) if classement == "VARIANTE_DESAGREGEE" else ""
            valide = decisions.get(cle, ("",))[0] == "FUSIONNER"
            infos[m["id_unique"]] = (classement, p[1], dimension, "VALIDE" if valide else "DEDUIT")
            motif = ("Décision FUSIONNER du fichier d'arbitrage." if valide else
                     "Même concept, découpage différent : les observations rejoignent l'indicateur conservé." if dimension else
                     "Même indicateur (édition, plan ou rédaction différente).")
            lignes.append([parent["id_unique"], parent["libelle"], m["id_unique"], m["libelle"], parent.get("unite"), m.get("unite"),
                           str(p[1]).replace(".", ","), dimension, classement, motif] + list(decisions.get(cle, ("", ""))))
            alias[m["id_unique"]] = parent["id_unique"]
            retires.add(m["id_unique"])
            total[classement] += 1
        b = fusionner_groupe(parent, membres, infos, decomp)
        for k, v in b.items():
            total[k] += v
        bilan_groupes.append({"id_unique": parent["id_unique"], "libelle": parent["libelle"], "identifiants_fusionnes": [m["id_unique"] for m in membres], **b})

    # Zone grise et paires tranchées DISTINCT : une ligne par paire, rapportée aux identifiants conservés
    vues = set()
    for cle, (classement, score, dimension, motif) in sorted(paires.items(), key=lambda kv: (-kv[1][1], sorted(kv[0]))):
        a, b = sorted(alias.get(x, x) for x in cle) if len({alias.get(x, x) for x in cle}) == 2 else (None, None)
        decision = decisions.get(cle, ("", ""))
        if a is None or (a, b) in vues or (classement != "A_VALIDER" and decision[0] != "DISTINCT"):
            continue
        if frozenset((a, b)) != cle and decision[0] == "":
            decision = decisions.get(frozenset((a, b)), ("", ""))
        if decision[0] == "FUSIONNER":
            continue
        vues.add((a, b))
        lignes.append([a, par_id[a]["libelle"], b, par_id[b]["libelle"], par_id[a].get("unite"), par_id[b].get("unite"), str(score).replace(".", ","),
                       dimension, "DISTINCT" if decision[0] == "DISTINCT" else "A_VALIDER", motif, decision[0], decision[1]])
        total["DISTINCT_DECIDE" if decision[0] == "DISTINCT" else "A_VALIDER"] += 1

    # Retrait des identifiants fondus et report de leurs références (liens, décisions de rapprochement)
    ref["indicateurs"][:] = [i for i in inds if i["id_unique"] not in retires]
    for i in ref["indicateurs"]:
        if i.get("indicateurs_lies"):
            vus, gardes = set(), []
            for l in sorted(i["indicateurs_lies"], key=lambda l: l.get("statut") != "VALIDE"):
                l["id_unique"] = alias.get(l["id_unique"], l["id_unique"])
                if l["id_unique"] != i["id_unique"] and l["id_unique"] not in vus:
                    vus.add(l["id_unique"])
                    gardes.append(l)
            i["indicateurs_lies"] = gardes
    try:
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(COLONNES_DEDOUBLONNAGE)
            w.writerows(lignes)
    except PermissionError:
        print(f"ATTENTION : {chemin.name} est ouvert dans un autre programme ; il n'a pas été réécrit (les décisions lues sont appliquées).")
    apres = {"indicateurs": len(ref["indicateurs"]), "observations": sum(len(s["observations"]) for i in ref["indicateurs"] for s in i.get("series", [])),
             "cibles": sum(len(i.get("cibles", [])) for i in ref["indicateurs"])}
    bilan = {"fichier": chemin.name,
             "parametres": {"seuil_doublon": SEUIL_DOUBLON, "seuil_variante": SEUIL_VARIANTE, "seuil_voisin": SEUIL_VOISIN, "seuil_activite": SEUIL_ACTIVITE},
             "avant": avant, "apres": apres, "groupes_fusionnes": len(bilan_groupes), "identifiants_fusionnes": len(alias),
             "dont_doublons_exacts": total["DOUBLON_EXACT"], "dont_variantes_desagregees": total["VARIANTE_DESAGREGEE"],
             "paires_a_valider": total["A_VALIDER"], "paires_tranchees_distinctes": total["DISTINCT_DECIDE"],
             "decisions_lues": {"FUSIONNER": sum(1 for d in decisions.values() if d[0] == "FUSIONNER"), "DISTINCT": sum(1 for d in decisions.values() if d[0] == "DISTINCT")},
             "observations_reprises": total["observations_reprises"], "observations_redondantes": total["observations_redondantes"],
             "conflits_de_valeur": total["conflits"], "cibles_reprises": total["cibles_reprises"], "groupes": bilan_groupes}
    return bilan, alias


# ============================================================================== 1 quater. FICHE MÉTHODOLOGIQUE (modèle 1.7.0)
# Champs ajoutés à chaque indicateur : numérateur, dénominateur, sens d'évolution, agrégation temporelle, délai de publication,
# limites méthodologiques. Aucun n'est écrit tel quel dans les sources : la valeur est déduite du libellé, de l'unité ou des
# cibles (statut DEDUIT, règle citée dans bases_deduction), sinon elle vaut [MANQUANT]. Rien n'est inventé.
NIVEAUX_RESULTAT = ["IMPACT", "EFFET", "PRODUIT", "ACTIVITE", "INTRANT", "STATISTIQUE"]
CHAMPS_COMPLETUDE = ["definition", "formule_math", "unite", "periodicite", "source_officielle", "structure_responsable", "desagregation",
                     "numerateur_denominateur", "sens_evolution", "type_agregation", "decalage_publication", "limites"]
DENOMINATEURS_UNITE = {"PER_100_POP": "Population totale (pour 100 habitants)", "PER_10000_POP": "Population totale (pour 10 000 habitants)",
                       "PER_100000_POP": "Population totale (pour 100 000 habitants)", "PER_1000_KM2": "Superficie du territoire (pour 1 000 km²)"}
RATIO_LIBELLE = re.compile(r"^(taux|proportion|pourcentage|part|ratio|indice|densite|duree moyenne|nombre moyen|cout moyen|prix moyen|moyenne)\b")
PART_DE = re.compile(r"^(?:proportion|pourcentage|part)\s+(?:de la |de l[’']\s?|des |du |de |d[’']\s?)(.+)$", re.I)
PAR_DENOMINATEUR = re.compile(r"^(.+?)\s+par\s+(abonnements?|abonnés?|habitants?|carte SIM|ménages?|agents?|utilisateurs?|clients?|lignes?|employés?|km2)(?![\w-])", re.I)
# Agrégation dans le temps : SOMME (flux qui se cumulent), MOYENNE (ratio ou prix d'une période), STOCK (état en fin de période)
AGREGATION_STOCK = re.compile(r"\b(parc|effectifs?|personnel|abonnements?|abonnes|capacite|lineaire|longueur|couverture|penetration|acces|"
                              r"densite|disponibilite|existence|encours|nombre de (comptes|points|agences|bureaux|pylones|sites|datacenters|operateurs|"
                              r"localites|communes|batiments|boites|noms de domaine)|taux d equipement|rang)\b")
AGREGATION_MOYENNE = re.compile(r"\b(moyen(ne)?s?|cout|prix|tarifs?|duree|delai|indice|taux de (satisfaction|realisation|execution|croissance|"
                                r"disponibilite du reseau|recouvrement|reussite|traitement|prise en charge))\b")
PARTICIPE_FLUX = re.compile(r"\b(realis|form|organis|produi|tenu|elabor|construi|connect|interconnect|sensibilis|audit|trait|recu|emis|"
                            r"delivr|install|deploy|acqui|adopt|valid|diffus|recrut|dematerialis|equip|rehabilit|control|supervis|accompagn|"
                            r"cree|attribu|enregistr|rapport|alert|declar|pos)\w*\b")
# Sens d'évolution : une baisse est une amélioration pour ces mesures
SENS_BAISSE = re.compile(r"^((nombre|taux|niveau|volume) (de |des |d |du )?)?(delais?|couts?|tarifs?|prix|pannes?|pertes?|fraudes?|interruptions?|"
                         r"zones? blanches?|duree (moyenne )?de traitement|chomage|pauvrete|rejets?|coupures?|deficit|arrieres?|litiges?|infractions?)\b")
DISPONIBILITE = re.compile(r"^(dis?pon\w*|existence|presence)\b")
SENS_HAUSSE = re.compile(r"\b(taux de (couverture|penetration|acces|realisation|execution|satisfaction|connexion|dematerialisation|recouvrement|"
                         r"reussite|prise en charge|bancarisation|equipement|disponibilite)|proportion|pourcentage|part|indice)\b")
# Contrôles de rédaction
VERBE_ACTION = re.compile(r"^(augmenter|ameliorer|renforcer|reduire|accroitre|promouvoir|assurer|developper|garantir|faciliter|favoriser|"
                          r"diminuer|elever|porter|faire passer|contribuer|mettre en|realiser|organiser|elaborer|suivre|appuyer)\b")
VARIATION = re.compile(r"^(amelioration|augmentation|accroissement|reduction|renforcement|hausse|baisse|diminution|progression|"
                       r"intensification|consolidation|promotion|developpement)\b")
INTRANT = re.compile(r"\b(personnel|effectifs? (du|des|de l) (personnel|agents)|ressources (budgetaires|humaines|financieres)|budget|"
                     r"previsions budgetaires|dotations?|credits? (alloues|budgetaires))\b")
ACTIVITE = re.compile(r"^(dis?pon\w*|existence)\b.*\b(rapports?|pv|compte rendu|tdr)\b|^(nombre|taux) (de |d )?(sessions?|ateliers?|rencontres?|reunions?|"
                      r"missions?|sorties?|cadres? de concertation|participations?|voyages?|seminaires?|campagnes?|formations?)\b|"
                      r"^taux (de |d )(realisation|execution)\b")
MOTS_FOURRE_TOUT = 22       # nombre de mots au-delà duquel un libellé est signalé


def _plat(texte):
    s = re.sub(r"[’'`]", " ", sans_accents(str(texte).lower().replace("œ", "oe")))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%]+", " ", s)).strip()


def _sens_par_cibles(ind):
    """Sens lu dans les cibles : cible finale comparée à la valeur de référence du même cadre."""
    par_cadre = collections.defaultdict(dict)
    for c in ind.get("cibles", []):
        if isinstance(c.get("valeur"), (int, float)) and c.get("annee"):
            par_cadre[(c["cadre_id"], c["noeud_code"])].setdefault("REF" if c["type_valeur"] == "REFERENCE" else "CIBLE", []).append((c["annee"], c["valeur"]))
    sens = set()
    for (cadre, _), v in par_cadre.items():
        if v.get("REF") and v.get("CIBLE"):
            ref, cible = max(v["REF"])[1], max(v["CIBLE"])[1]
            if cible != ref:
                sens.add(("CROISSANT" if cible > ref else "DECROISSANT", cadre))
    if len({s for s, _ in sens}) == 1:
        return sorted(sens)[0][0], ", ".join(sorted(c for _, c in sens))
    return None


def deduire_fiche(ind):
    """Renvoie les champs de la fiche méthodologique d'un indicateur et la règle suivie pour chacun."""
    p = _plat(ind["libelle"])
    m = re.match(r"^(.{3,}?)\s\((.+)\)$", str(ind["libelle"]).strip())
    ligne = _plat(m.group(1)) if m and len(m.group(2).split()) >= 4 else p        # « ligne (titre du tableau) » : la ligne porte la mesure
    ligne = PREFIXES_PRESENTATION.sub("", ligne)
    unite = ind.get("unite")
    brut = re.sub(r"\s*\((en|pour)\s[^()]*\)\s*$", "", (m.group(1) if m and len(m.group(2).split()) >= 4 else str(ind["libelle"])).strip(), flags=re.I)
    ratio = bool(RATIO_LIBELLE.search(ligne)) or bool(re.search(r"\bmoyen(ne)?s?\b", ligne)) or unite in DENOMINATEURS_UNITE or unite in ("PT", "IX", "RO")
    out, bases = {}, {}

    # numérateur / dénominateur
    num = den = M
    sn = sd = "MANQUANT"
    if unite in DENOMINATEURS_UNITE:
        den, sd = DENOMINATEURS_UNITE[unite], "DEDUIT"
        bases["denominateur"] = f"Unité {unite}."
    par = PAR_DENOMINATEUR.search(brut)
    part = PART_DE.match(brut)
    if par and sd == "MANQUANT":
        num, den, sn, sd = par.group(1).strip(), par.group(2).strip()[:1].upper() + par.group(2).strip()[1:], "DEDUIT", "DEDUIT"
        bases["numerateur"] = bases["denominateur"] = "Libellé de la forme « mesure par unité » (abonné, habitant, ligne, carte SIM…)."
    elif part:
        num, sn = part.group(1).strip()[:1].upper() + part.group(1).strip()[1:], "DEDUIT"
        bases["numerateur"] = "Libellé de la forme « proportion de … » : partie comptée."
    elif not ratio and unite not in (M, None):
        num = den = "NON_APPLICABLE"
        sn = sd = "NON_APPLICABLE"
        bases["numerateur"] = bases["denominateur"] = "Mesure simple (comptage, volume ou montant) : pas de rapport."
    out.update(numerateur=num, numerateur_statut=sn, denominateur=den, denominateur_statut=sd)

    # agrégation temporelle
    agregation = M
    if DISPONIBILITE.match(ligne):
        agregation, bases["type_agregation"] = "STOCK", "Disponibilité ou existence d'un livrable : état en fin de période."
    elif ratio and not AGREGATION_MOYENNE.search(ligne) and (AGREGATION_STOCK.search(ligne) or (part and not PARTICIPE_FLUX.search(ligne))):
        agregation, bases["type_agregation"] = "STOCK", "Taux décrivant un état (couverture, pénétration, accès, équipement) : valeur de fin de période."
    elif ratio or AGREGATION_MOYENNE.search(ligne):
        agregation, bases["type_agregation"] = "MOYENNE", "Rapport, prix, durée ou indice : valeur moyenne de la période."
    elif PARTICIPE_FLUX.search(ligne) and re.match(r"^(nombres?|volume|montant|quantite)\b", ligne):
        agregation, bases["type_agregation"] = "SOMME", "Comptage de réalisations de la période (« nombre de … réalisés ») : les périodes s'additionnent."
    elif AGREGATION_STOCK.search(ligne):
        agregation, bases["type_agregation"] = "STOCK", "Parc, effectif ou capacité : état en fin de période."
    elif re.search(r"\b(trafic|volume|chiffres? d affaires|montant|valeur|recettes?|depenses?|investissements?|ressources budgetaires|previsions budgetaires|"
                   r"budget|transactions?|transferts?)\b", ligne) or unite in ("MIN", "SMS"):
        agregation, bases["type_agregation"] = "SOMME", "Flux de la période (trafic, montant, volume) : les périodes s'additionnent."
    elif re.match(r"^nombres?\b", ligne) and not est_serie(ind):
        agregation, bases["type_agregation"] = "SOMME", "Indicateur de plan compté par année de programmation."
    out.update(type_agregation=agregation, type_agregation_statut="DEDUIT" if agregation != M else "MANQUANT")

    # sens d'évolution
    sens, par_cibles = M, _sens_par_cibles(ind)
    hausse_en_tete = SENS_HAUSSE.match(ligne)
    if DISPONIBILITE.match(ligne):
        sens, bases["sens_evolution"] = "CROISSANT", "Disponibilité d'un livrable : la hausse est attendue."
    elif par_cibles and agregation in ("STOCK", "MOYENNE"):
        sens, bases["sens_evolution"] = par_cibles[0], f"Cible finale comparée à la valeur de référence ({par_cibles[1]})."
    elif hausse_en_tete:
        sens, bases["sens_evolution"] = "CROISSANT", "Taux de couverture, d'accès ou de réalisation : la hausse est une amélioration."
    elif SENS_BAISSE.search(ligne):
        sens, bases["sens_evolution"] = "DECROISSANT", "Mesure dont la baisse est une amélioration (délai, coût, incident…)."
    elif SENS_HAUSSE.search(ligne) or (not est_serie(ind) and (PARTICIPE_FLUX.search(ligne) or re.match(r"^(nombres?|nonbre|taux)\b", ligne))):
        sens, bases["sens_evolution"] = "CROISSANT", ("Taux de couverture, d'accès ou de réalisation : la hausse est une amélioration." if SENS_HAUSSE.search(ligne)
                                                       else "Indicateur de plan mesurant des réalisations : la hausse est attendue.")
    out.update(sens_evolution=sens, sens_evolution_statut="DEDUIT" if sens != M else "MANQUANT")

    # délai de publication et limites : aucune date de publication ni réserve méthodologique dans les sources
    out.update(decalage_publication=M, decalage_publication_statut="MANQUANT", limites=M, limites_statut="MANQUANT", bases_deduction=bases)

    # niveau de résultat proposé (INTRANT, ACTIVITE) : le niveau écrit par l'extraction n'est pas modifié
    propose = None
    if ind.get("niveau_resultat") == "PRODUIT" and ACTIVITE.search(ligne):
        propose = ("ACTIVITE", "Le libellé mesure la tenue d'une activité ou la disponibilité de son rapport, non un produit livré.")
    elif ind.get("niveau_resultat") == "STATISTIQUE" and INTRANT.search(p):
        propose = ("INTRANT", "Série de ressources humaines ou budgétaires : moyens mobilisés.")
    out["niveau_resultat_propose"] = propose[0] if propose else None
    out["niveau_resultat_propose_base"] = propose[1] if propose else None

    # contrôles de rédaction
    controles = []
    if VERBE_ACTION.search(p) or VARIATION.search(p):
        controles.append({"niveau": "INFO", "code": "LIBELLE_NON_NEUTRE",
                          "message": "Libellé non neutre : il commence par un verbe d'action ou un sens de variation (« " + ind["libelle"].split()[0]
                                     + " … ») ; un indicateur nomme la mesure, pas le changement attendu."})
    objets = re.findall(r"\b(?:nombres?|taux|proportion|pourcentage) (?:de |d |des |du )", ligne)
    mots = len(p.split()) if not (m and len(m.group(2).split()) >= 4) else len(_plat(m.group(1)).split())
    motifs = []
    if len(objets) >= 2:
        motifs.append("plusieurs mesures dans le même libellé")
    if not est_serie(ind) and re.search(r"^(nombres?|taux|proportion) (de |d |des |du )[^,]+? et (de |d |des |du )", ligne) and not PARTICIPE_FLUX.search(ligne.split(" et ")[0]):
        motifs.append("deux objets comptés ensemble (« … et de … »)")
    if mots > MOTS_FOURRE_TOUT:
        motifs.append(f"libellé de {mots} mots")
    if motifs:
        controles.append({"niveau": "INFO", "code": "INDICATEUR_FOURRE_TOUT", "message": "Indicateur à préciser : " + " ; ".join(motifs) + "."})
    return out, controles


def completer_fiches(ref):
    """Ajoute la fiche méthodologique, les contrôles de rédaction et le score de complétude à chaque indicateur."""
    bilan = collections.Counter()
    for ind in ref["indicateurs"]:
        champs, controles = deduire_fiche(ind)
        ind.update(champs)
        codes = {c["code"] for c in controles}
        ind["controles_coherence"] = [c for c in ind.get("controles_coherence", []) if c.get("code") not in ("LIBELLE_NON_NEUTRE", "INDICATEUR_FOURRE_TOUT")] + controles
        manquants = []
        for champ in CHAMPS_COMPLETUDE:
            if champ == "desagregation":
                vide = all(ind["desagregation"][a].get("statut") == "MANQUANT" for a in ("geo", "genre", "age"))
            elif champ == "numerateur_denominateur":
                vide = M in (ind["numerateur"], ind["denominateur"])
            else:
                vide = ind.get(champ) in (M, None, "")
            if vide:
                manquants.append(champ)
        ind["completude"] = {"score": round(100 * (len(CHAMPS_COMPLETUDE) - len(manquants)) / len(CHAMPS_COMPLETUDE), 1),
                             "champs_renseignes": len(CHAMPS_COMPLETUDE) - len(manquants), "champs_total": len(CHAMPS_COMPLETUDE), "champs_manquants": manquants}
        for champ in ("numerateur", "denominateur", "sens_evolution", "type_agregation"):
            bilan[champ + "_" + ind[champ + "_statut"]] += 1
        bilan["agregation_" + ind["type_agregation"]] += 1
        bilan["sens_" + ind["sens_evolution"]] += 1
        for c in codes:
            bilan[c] += 1
        if ind["niveau_resultat_propose"]:
            bilan["propose_" + ind["niveau_resultat_propose"]] += 1
    scores = [i["completude"]["score"] for i in ref["indicateurs"]]
    return {"champs_evalues": CHAMPS_COMPLETUDE, "score_moyen": round(sum(scores) / len(scores), 1) if scores else None,
            "score_min": min(scores) if scores else None, "score_max": max(scores) if scores else None,
            "numerateur_denominateur": {"deduits": bilan["numerateur_DEDUIT"], "denominateur_deduit": bilan["denominateur_DEDUIT"],
                                        "non_applicables": bilan["numerateur_NON_APPLICABLE"], "manquants": bilan["numerateur_MANQUANT"]},
            "type_agregation": {k: bilan["agregation_" + k] for k in ("SOMME", "MOYENNE", "STOCK", M)},
            "sens_evolution": {k: bilan["sens_" + k] for k in ("CROISSANT", "DECROISSANT", M)},
            "decalage_publication": {"manquants": len(scores)}, "limites": {"manquants": len(scores)},
            "libelles_non_neutres": bilan["LIBELLE_NON_NEUTRE"], "indicateurs_fourre_tout": bilan["INDICATEUR_FOURRE_TOUT"],
            "niveau_resultat_propose": {"ACTIVITE": bilan["propose_ACTIVITE"], "INTRANT": bilan["propose_INTRANT"]}}


# ============================================================================== PROGRAMME PRINCIPAL
def trouver(nom, *dossiers):
    for d in dossiers:
        if (Path(d) / nom).exists():
            return Path(d) / nom
    return None

def main():
    ap = argparse.ArgumentParser(description="Réconciliation sémantique du référentiel d'indicateurs.")
    ap.add_argument("--entree", default=None, help="02_referentiel_mtdpce.json")
    ap.add_argument("--sortie", default=None, help="referentiel_reconcilie.json")
    ap.add_argument("--pnd", default=None, help="PND-2026-2030__RELANCE.pdf")
    ap.add_argument("--seuil", type=float, default=SEUIL_LIEN)
    ap.add_argument("--max-liens", type=int, default=MAX_LIENS)
    ap.add_argument("--annees", default=f"{ANNEES_REFERENCE[0]}-{ANNEES_REFERENCE[1]}", help="période des valeurs de référence, ex. 2020-2024")
    a = ap.parse_args()
    entree = Path(a.entree) if a.entree else trouver("02_referentiel_mtdpce.json", ICI, Path.cwd())
    if not entree or not entree.exists():
        sys.exit("02_referentiel_mtdpce.json introuvable : lancer d'abord 00_extraction_et_filtrage_mtdpce.py, ou utiliser --entree.")
    sortie = Path(a.sortie) if a.sortie else entree.with_name("referentiel_reconcilie.json")
    pnd = Path(a.pnd) if a.pnd else trouver(FICHIER_PND, ICI, ICI / "sources", ICI.parent, Path.cwd(), "/content")
    annees = tuple(int(x) for x in a.annees.split("-"))

    ref = json.loads(entree.read_text(encoding="utf-8"))
    inds = ref["indicateurs"]
    dossier = Path(a.sortie).parent if a.sortie else entree.parent

    # 0. dédoublonnage : un concept = un indicateur (les anciens identifiants restent tracés)
    bilan_dedoublonnage, alias = dedoublonner(ref, dossier / FICHIER_DEDOUBLONNAGE)
    def reporter(x):                                                           # références du script 00 vers un identifiant fondu
        if isinstance(x, dict):
            return {k: (alias.get(v, v) if k == "id_unique" and isinstance(v, str) else reporter(v)) for k, v in x.items()}
        return [reporter(v) for v in x] if isinstance(x, list) else x
    if ref.get("rapport_reconciliation"):
        ref["rapport_reconciliation"] = reporter(ref["rapport_reconciliation"])
    avant_manquant = sum(1 for i in inds if i.get("niveau_planification") == M)
    avant_liens = sum(len(i.get("indicateurs_lies", [])) for i in inds)

    # 1. rapprochement
    props, tfidf, _, stats = rapprocher(inds, a.seuil, a.max_liens)
    appliquer_liens(inds, props)
    valides_relecture, rejetes_relecture, en_attente = appliquer_decisions(inds, dossier / FICHIER_DECISIONS, alias)
    herites = heriter_niveaux(inds)

    # 2. valeurs de référence du PND
    if pnd and pnd.exists():
        refs, non_ratt = extraire_references(pnd, inds, tfidf, annees)
        etat_pnd = f"lu : {pnd.name}"
    else:
        refs, non_ratt, etat_pnd = [], [], f"{M} : {FICHIER_PND} introuvable (utiliser --pnd) ; aucune valeur de référence ajoutée"

    # Références déjà posées par le script 00 : on garde leur détail (ce script ne les ajoute pas une seconde fois)
    deja = (ref.get("rapport_reconciliation") or {}).get("references_pnd") or {}
    if not refs and deja.get("detail"):
        refs, etat_pnd = list(deja["detail"]), deja.get("fichier", etat_pnd)
        non_ratt = (ref.get("rapport_reconciliation") or {}).get("references_non_rattachees", non_ratt)

    # 2 bis. ancrages multiples, organisations, niveaux par ancrage (modèle 1.5.0)
    bilan_ancrages = construire_ancrages(ref, trouver(FICHIER_ORGANISATIONS, ICI, entree.parent))

    # 2 ter. fiche méthodologique, contrôles de rédaction, score de complétude (modèle 1.7.0)
    bilan_fiches = completer_fiches(ref)

    # 3. rapport et export
    series_liees = {l["id_unique"] for i in inds for l in i.get("indicateurs_lies", [])}
    ref["referentiel"]["version"] = VERSION_DONNEES
    ref["referentiel"]["date_generation"] = (os.environ.get("RNI_DATE_GENERATION") or datetime.date.today().isoformat())
    ref["referentiel"].setdefault("conventions", {})["reconciliation"] = (
        "indicateurs_lies : statut VALIDE = lien posé à la main ; statut DEDUIT = lien proposé par similarité (score = "
        f"{POIDS_COSINUS} x cosinus TF-IDF + {POIDS_METIER} x recouvrement des mots-clés métier ; seuil {a.seuil}), à valider. "
        "Références du corps du PND : type_valeur REFERENCE, localisation « Corps du texte », phrase source en extrait.")
    ref["referentiel"]["conventions"]["dedoublonnage"] = (
        "Un indicateur = un concept statistique. Deux libellés qui ne diffèrent que par la rédaction, l'édition ou le plan sont un seul "
        "indicateur (DOUBLON_EXACT) ; deux libellés de même concept qui diffèrent par un découpage (opérateur, sexe, âge, catégorie…) sont "
        "un seul indicateur désagrégé (VARIANTE_DESAGREGEE) : la modalité passe dans les dimensions de l'observation. Aucune fusion si l'unité, "
        "le multiplicateur ou le mode de calcul diffèrent. identifiants_fusionnes garde chaque ancien identifiant, son libellé et ses sources ; "
        f"les paires douteuses sont dans {FICHIER_DEDOUBLONNAGE} (colonne Décision : FUSIONNER ou DISTINCT). Valeurs en conflit : "
        "celle de l'édition la plus récente est retenue, l'autre est gardée dans historique_conflits.")
    ref["rapport_dedoublonnage"] = bilan_dedoublonnage
    ref["referentiel"]["conventions"]["fiche_methodologique"] = (
        "numerateur, denominateur, sens_evolution (CROISSANT, DECROISSANT), type_agregation (SOMME, MOYENNE, STOCK), decalage_publication, limites : "
        "aucun de ces champs n'est écrit dans les sources. Valeur déduite du libellé, de l'unité ou des cibles = statut DEDUIT, règle dans "
        "bases_deduction ; mesure simple sans rapport = NON_APPLICABLE ; sinon [MANQUANT]. niveau_resultat_propose : ACTIVITE ou INTRANT proposé "
        "sans modifier niveau_resultat. completude.score : part des champs renseignés parmi " + ", ".join(CHAMPS_COMPLETUDE) + ".")
    ref["rapport_reconciliation"] = {
        "date": (os.environ.get("RNI_DATE_GENERATION") or datetime.date.today().isoformat()), "script": Path(__file__).name,
        "parametres": {"seuil_lien": a.seuil, "seuil_identique": SEUIL_IDENTIQUE, "seuil_reference": SEUIL_REFERENCE, "cosinus_min": COSINUS_MIN, "cosinus_min_reference": COSINUS_MIN_REFERENCE, "max_liens": a.max_liens,
                       "poids_cosinus": POIDS_COSINUS, "poids_mots_cles": POIDS_METIER, "annees_reference": list(annees)},
        "relecture": {"fichier": FICHIER_DECISIONS, "liens_valides_a_la_relecture": valides_relecture, "liens_rejetes_a_la_relecture": rejetes_relecture,
                      "liens_en_attente_de_decision": en_attente},
        "rapprochement": {**stats, "liens_valides_conserves": avant_liens, "liens_deduits_ajoutes": len(props),
                          "dont_identique": sum(1 for p in props if p["relation"] == "IDENTIQUE"),
                          "indicateurs_planification_lies": len({p["plan"]["id_unique"] for p in props}),
                          "series_liees": len(series_liees), "series_sans_lien": stats["series_statistiques"] - len(series_liees & {i["id_unique"] for i in inds if est_serie(i)})},
        "niveau_planification": {"manquants_avant": avant_manquant, "herites_par_ce_script": herites,
                                 "manquants_apres": sum(1 for i in inds if i.get("niveau_planification") in (M, HORS_PLANIFICATION)),
                                 "note": "Depuis le modèle 1.5.0, une série sans ancrage porte HORS_PLANIFICATION (statut NON_APPLICABLE) et non [MANQUANT]."},
        "ancrages": bilan_ancrages,
        "fiche_methodologique": bilan_fiches,
        "references_pnd": {"fichier": etat_pnd, "ajoutees": len(refs), "detail": refs},
        "references_non_rattachees": non_ratt,
    }
    sortie.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")

    par_id = {i["id_unique"]: i for i in inds}
    csv_liens = sortie.with_name("reconciliation_liens.csv")
    with open(csv_liens, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["ID_plan", "Libellé_plan", "Niveau_planification", "ID_série", "Libellé_série", "Relation", "Statut", "Score", "Mots_clés", "Commentaire"])
        for i in inds:
            for l in i.get("indicateurs_lies", []):
                w.writerow([i["id_unique"], i["libelle"], i.get("niveau_planification", ""), l["id_unique"], par_id[l["id_unique"]]["libelle"], l["relation"],
                            l.get("statut", ""), str(l.get("score", "")).replace(".", ","), ", ".join(l.get("mots_cles", [])), l.get("commentaire", "")])

    nb_fiches = exporter_fiches_effet(inds, sortie.with_name("07_fiches_indicateurs_effet.csv"))
    print(f"Relecture ({FICHIER_DECISIONS}) : {valides_relecture} liens validés, {rejetes_relecture} rejetés, {en_attente} en attente de décision")
    print(f"Fiches de métadonnées : {nb_fiches} indicateurs d'effet ou d'impact -> 07_fiches_indicateurs_effet.csv")

    # validation contre le schéma (si disponible)
    schema = trouver("02_modele_referentiel.schema.json", ICI, entree.parent)
    try:
        import jsonschema
        if schema:
            err = list(jsonschema.Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).iter_errors(ref))
            print(f"Validation {schema.name} : {len(err)} erreur(s)")
            for e in err[:10]:
                print("  -", "/".join(str(x) for x in e.path), ":", e.message[:160])
    except ImportError:
        print("jsonschema absent : validation non effectuée.")

    r = ref["rapport_reconciliation"]
    d = bilan_dedoublonnage
    print(f"Dédoublonnage : {d['avant']['indicateurs']} indicateurs -> {d['apres']['indicateurs']} ; {d['identifiants_fusionnes']} identifiants fusionnés "
          f"({d['dont_doublons_exacts']} doublons exacts, {d['dont_variantes_desagregees']} variantes désagrégées) en {d['groupes_fusionnes']} groupes ; "
          f"{d['paires_a_valider']} paires à valider -> {FICHIER_DEDOUBLONNAGE}")
    print(f"  observations : {d['avant']['observations']} -> {d['apres']['observations']} ({d['observations_redondantes']} redondantes, {d['conflits_de_valeur']} conflits de valeur)")
    print(f"Liens : {avant_liens} validés conservés, {len(props)} déduits ajoutés ({r['rapprochement']['dont_identique']} IDENTIQUE) ; "
          f"{r['rapprochement']['series_liees']} séries liées sur {stats['series_statistiques']}")
    print(f"niveau_planification : {avant_manquant} sans niveau avant, {r['niveau_planification']['manquants_apres']} hors planification après")
    b = r["ancrages"]
    print(f"Ancrages : {b['ancrages']} ({b['par_type_contribution']}) ; {b['indicateurs_a_plusieurs_niveaux']} indicateurs à plusieurs niveaux ; "
          f"{b['organisations']} organisations, {b['sigles']} sigles ; responsable de collecte résolu pour {b['responsable_collecte_resolu']} indicateurs")
    f = bilan_fiches
    print(f"Fiche méthodologique : agrégation {f['type_agregation']} ; sens {f['sens_evolution']} ; numérateur ou dénominateur déduit pour "
          f"{f['numerateur_denominateur']['deduits'] + f['numerateur_denominateur']['denominateur_deduit']} indicateurs ; "
          f"{f['libelles_non_neutres']} libellés non neutres, {f['indicateurs_fourre_tout']} indicateurs à préciser ; "
          f"niveau proposé {f['niveau_resultat_propose']} ; score de complétude moyen {f['score_moyen']} %")
    print(f"PND ({etat_pnd}) : {len(refs)} valeurs de référence ajoutées, {len(non_ratt)} non rattachées")
    print("Écrit :", sortie, "|", csv_liens)

if __name__ == "__main__":
    main()
