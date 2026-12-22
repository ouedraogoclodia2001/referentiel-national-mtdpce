#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mesures_memoire.py — Recalcule les chiffres cités dans le mémoire (chapitres 2 à 4) et les compare au code et aux données.

Usage : python mesures_memoire.py            affiche le tableau et écrit CONCORDANCE_MEMOIRE.md
        python mesures_memoire.py --strict   code de sortie 1 s'il existe un écart

Chaque ligne : ce que dit le mémoire, la valeur attendue (celle du texte), la valeur mesurée ici.
Aucune connexion à la base ni au modèle : lecture des fichiers JSON, CSV, SQL et des constantes des programmes.
Le nombre de tests est compté par pytest (sans les exécuter).
"""
import collections
import csv
import importlib.util
import json
import re
import statistics
import sys
from pathlib import Path

D = Path(__file__).resolve().parent
M = "[MANQUANT]"


def charger(nom):
    spec = importlib.util.spec_from_file_location(nom.split(".")[0].replace("-", "_"), D / nom)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lire_csv(nom):
    with open(D / nom, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def constante(nom_fichier, nom):
    """Valeur d'une constante numérique d'un programme, lue dans son texte (sans l'exécuter)."""
    m = re.search(rf"^{nom}\s*=\s*([0-9.]+)", (D / nom_fichier).read_text(encoding="utf-8"), re.M)
    return float(m.group(1)) if m else None


def mesurer():
    L = []  # (chapitre, affirmation, attendu, mesuré)
    def a(ch, texte, attendu, mesure):
        L.append((ch, texte, attendu, mesure))

    ref = json.loads((D / "referentiel_reconcilie.json").read_text(encoding="utf-8"))
    brut = json.loads((D / "02_referentiel_mtdpce.json").read_text(encoding="utf-8"))
    tout = json.loads((D / "01_tous_indicateurs_consolides.json").read_text(encoding="utf-8"))
    I = ref["indicateurs"]
    r05 = charger("05_reconciliation_semantique.py")
    C = collections.Counter

    # ---------------- Chapitre 2 : corpus, paramètres de la méthode
    lignes = {x["document_id"]: x["lignes_indicateurs"] for x in ref["rapport_extraction"]}
    a(2, "Lignes d'indicateurs des dix sources (tableau du corpus)", 1375, sum(lignes.values()))
    a(2, "Indicateurs extraits, tous ministères", 1112, len(tout["indicateurs"]))
    a(2, "Indicateurs du MTDPCE avant dédoublonnage", 820, len(brut["indicateurs"]))
    a(2, "Observations avant dédoublonnage", 9201, sum(len(s["observations"]) for i in brut["indicateurs"] for s in i.get("series", [])))
    a(2, "Seuil de doublon exact", 0.95, r05.SEUIL_DOUBLON)
    a(2, "Seuil de variante désagrégée", 0.80, r05.SEUIL_VARIANTE)
    a(2, "Seuil de paire à valider", 0.75, r05.SEUIL_VOISIN)
    a(2, "Seuil de similarité des activités (plans)", 0.60, r05.SEUIL_ACTIVITE)
    a(2, "Champs de la fiche méthodologique", 12, len(r05.CHAMPS_COMPLETUDE))
    a(2, "Concepts du lexique du métier", 37, len(r05.LEXIQUE))
    a(2, "Règles de synonymie", 16, len(r05.SYNONYMES))
    a(2, "Concepts trop généraux", 14, len(r05.CONCEPTS_FAIBLES))
    par = ref["rapport_reconciliation"]["parametres"]
    a(2, "Poids du cosinus et du lexique dans le score", "0.6 / 0.4", f"{par['poids_cosinus']} / {par['poids_mots_cles']}")
    a(2, "Seuil d'un lien proposé", 0.50, r05.SEUIL_LIEN)
    a(2, "Cosinus minimal avec concept précis commun", 0.40, r05.COSINUS_MIN)
    a(2, "Seuil de la relation identique", 0.85, r05.SEUIL_IDENTIQUE)
    a(2, "Séries au plus par indicateur de plan", 3, r05.MAX_LIENS)
    a(2, "Seuil de rattachement d'une valeur du PND", 0.45, r05.SEUIL_REFERENCE)
    rangs = {x["id"]: x.get("rang_recence") for x in ref["documents_source"]}
    a(2, "Rangs de récence (PTA 2026, PAM, PND, PTA 2025)", "100, 90, 80, 70",
      ", ".join(str(rangs[k]) for k in ("DOC_PTA_2026", "DOC_PAM_2026_2028", "DOC_PND_2026_2030", "DOC_PTA_2025")))
    a(2, "Rangs de récence (Annuaires et Tableaux de bord 2023, 2022)", "60, 59, 50, 49",
      ", ".join(str(rangs[k]) for k in ("DOC_ANNUAIRE_2023", "DOC_TDB_2023", "DOC_ANNUAIRE_2022", "DOC_TDB_2022")))
    sql = (D / "03_referentiel_postgresql.sql").read_text(encoding="utf-8")
    a(2, "Tables de la base", 30, len(re.findall(r"CREATE TABLE", sql)))
    a(2, "Vues de la base", 9, len(re.findall(r"CREATE (?:OR REPLACE )?VIEW", sql)))
    a(2, "Mots significatifs gardés par question", 5, constante("03_agent_gouvernemental.py", "AMORCAGE_MAX_MOTS"))
    a(2, "Indicateurs candidats soumis au modèle", 12, constante("03_agent_gouvernemental.py", "JUGE_MAX_CANDIDATS"))
    agent = (D / "03_agent_gouvernemental.py").read_text(encoding="utf-8")
    a(2, "Température et graine du modèle", "0.0 / 0", "0.0 / 0" if '"temperature": 0.0, "seed": 0' in agent else "autre")
    a(2, "Petits nombres ignorés par le contrôle (jusqu'à)", 12, int(re.search(r"abs\(n\) > (\d+)", agent).group(1)))
    a(2, "Types de calcul de l'agent", 5, len(set(re.findall(r'"type": "([A-Z_]+)"', agent[agent.index("def calculs_performance"):agent.index("def calculs_performance") + 6000]))))

    # ---------------- Chapitre 3 : mise en œuvre
    for nom, n in (("00_extraction_et_filtrage_mtdpce.py", 2442), ("05_reconciliation_semantique.py", 1558), ("01_charger_postgres.py", 654),
                   ("02_api_referentiel.py", 1830), ("03_agent_gouvernemental.py", 1098), ("04_dashboard_gouvernemental.py", 1681), ("lancer.py", 243),
                   ("outils_csv.py", 34), ("libelles_organisations.py", 165), ("02_modele_referentiel.schema.json", 1715)):
        a(3, f"Lignes de {nom}", n, len((D / nom).read_text(encoding="utf-8").splitlines()))
    a(3, "Routes de l'interface de programmation", 12, len(re.findall(r"^@app\.(?:get|patch|post|put|delete)\(", (D / "02_api_referentiel.py").read_text(encoding="utf-8"), re.M)))
    a(3, "Outils de l'agent", 5, len(re.findall(r'^    _schema\("', agent, re.M)))
    a(3, "Allers et retours au plus entre le modèle et les outils", 10, constante("03_agent_gouvernemental.py", "MAX_TOURS"))
    a(3, "Taille maximale d'un résultat d'outil (caractères)", 6000, constante("03_agent_gouvernemental.py", "MAX_CARS_OUTIL"))
    a(3, "Taille du contexte du modèle (jetons)", 8192, constante("03_agent_gouvernemental.py", "NUM_CTX"))
    a(3, "Nœuds des cadres stratégiques", 593, sum(len(c.get("noeuds", [])) for c in ref["cadres_strategiques"]))
    try:
        import subprocess
        sortie = subprocess.run([sys.executable, "-m", "pytest", "tests", "--collect-only", "-q", "-p", "no:cacheprovider"], cwd=D,
                                capture_output=True, text=True, timeout=120).stdout
        nb_tests = sum(1 for ligne in sortie.splitlines() if "::" in ligne)
    except Exception:
        nb_tests = "pytest absent"
    a(3, "Tests automatiques", 105, nb_tests)
    x = next(i for i in I if i["id_unique"] == "BF_MTDPCE_INF_115")
    a(3, "Exemple RESINA : complétude de la fiche", 50.0, x["completude"]["score"])
    a(3, "Exemple RESINA : valeur de référence 2024", 104, next(c["valeur"] for c in x["cibles"] if c["type_valeur"] == "REFERENCE" and c["source"]["document_id"] == "DOC_PAM_2026_2028"))
    a(3, "Exemple RESINA : cible cumulée 2028", 240, next(c["valeur"] for c in x["cibles"] if c["type_valeur"] == "CIBLE_CUMULEE"))
    s123 = next(i for i in I if i["id_unique"] == "BF_MTDPCE_INF_123")["series"][0]
    v2023 = next(o["OBS_VALUE"] for o in s123["observations"] if o["TIME_PERIOD"] == "2023" and o["VENTILATION"] == "_T" and o["REF_AREA"] == "BF")
    a(3, "Exemple RESINA : valeur observée en 2023", 117, v2023)
    a(3, "Exemple RESINA : rapport à la cible cumulée (%)", 48.8, round(v2023 / 240 * 100, 1))

    # ---------------- Chapitre 4 : résultats
    series = [i for i in I if i.get("series")]
    obs = [(i, s, o) for i in I for s in i.get("series", []) for o in s["observations"]]
    cib = [c for i in I for c in i.get("cibles", [])]
    a(4, "Indicateurs du référentiel", 727, len(I))
    a(4, "Séries statistiques / indicateurs de plan", "255 / 472", f"{len(series)} / {len(I) - len(series)}")
    a(4, "Observations", 8954, len(obs))
    a(4, "Cibles et valeurs de référence", 1601, len(cib))
    t = C(c["type_valeur"] for c in cib)
    a(4, "Cibles annuelles, références, cumulées, finales", "815, 549, 209, 28", f"{t['CIBLE_ANNUELLE']}, {t['REFERENCE']}, {t['CIBLE_CUMULEE']}, {t['CIBLE_FINALE']}")
    a(4, "Ancrages", 1332, sum(len(i.get("ancrages", [])) for i in I))
    n = C(i["niveau_planification"] for i in I)
    a(4, "Niveaux : stratégique, opérationnel, hors planification", "43, 455, 229", f"{n['STRATEGIQUE']}, {n['OPERATIONNEL']}, {n['HORS_PLANIFICATION']}")
    dom = C(i["domaine"] for i in I)
    a(4, "Domaines GOV, INF, NUM, TEL, POS, SEC, MON", "194, 140, 96, 86, 76, 47, 45", ", ".join(str(dom[k]) for k in ("GOV", "INF", "NUM", "TEL", "POS", "SEC", "MON")))
    a(4, "Observations ventilées (hors total)", 5922, sum(1 for _, _, o in obs if o["VENTILATION"] != "_T"))
    a(4, "Observations régionales", 1529, sum(1 for _, _, o in obs if o["REF_AREA"] != "BF"))
    a(4, "Observations ventilées par sexe", 435, sum(1 for _, _, o in obs if o["SEX"] != "_T"))
    annees = [int(o["TIME_PERIOD"][:4]) for _, _, o in obs]
    a(4, "Première et dernière année des séries", "2012 - 2023", f"{min(annees)} - {max(annees)}")
    longueurs = [len({o["TIME_PERIOD"] for o in s["observations"]}) for i in I for s in i.get("series", [])]
    a(4, "Années couvertes par une série (médiane)", 7, statistics.median(longueurs))
    a(4, "Séries de dix années ou plus", 76, sum(1 for v in longueurs if v >= 10))
    st = C(c["statut"] for l in ref["listes_de_codes"] for c in l["codes"])
    a(4, "Codes identiques, en correspondance, locaux", "40, 1, 15", f"{st['IDENTIQUE']}, {st['CORRESPONDANCE']}, {st['LOCAL']}")
    rd = ref["rapport_dedoublonnage"]
    a(4, "Identifiants fondus / groupes", "93 / 56", f"{rd['identifiants_fusionnes']} / {rd['groupes_fusionnes']}")
    a(4, "Doublons exacts / variantes désagrégées", "36 / 57", f"{rd['dont_doublons_exacts']} / {rd['dont_variantes_desagregees']}")
    a(4, "Observations redondantes / conflits à la fusion", "168 / 79", f"{rd['observations_redondantes']} / {rd['conflits_de_valeur']}")
    a(4, "Paires à valider", 16, rd["paires_a_valider"])
    fus = C("serie" if i.get("series") else "plan" for i in I for _ in (i.get("identifiants_fusionnes") or []))
    a(4, "Fusions parmi les séries / parmi les plans", "72 / 21", f"{fus['serie']} / {fus['plan']}")
    g = next(x for x in rd["groupes"] if x["id_unique"] == "BF_MTDPCE_GOV_185")
    a(4, "Personnel du ministère : identifiants fondus, observations reprises, redondantes, conflits", "5, 661, 91, 2",
      f"{len(g['identifiants_fusionnes'])}, {g['observations_reprises']}, {g['observations_redondantes']}, {g['conflits']}")
    memes = collections.defaultdict(list)
    for i in I:
        memes[r05.normaliser(i["libelle"])].append(i["id_unique"])
    groupes = [v for v in memes.values() if len(v) > 1]
    a(4, "Groupes de même libellé normalisé restants / indicateurs concernés", "8 / 18", f"{len(groupes)} / {sum(len(v) for v in groupes)}")
    sans = lambda s: not (s or {}).get("document_id") or not (s or {}).get("localisation")
    a(4, "Observations sans source", 0, sum(1 for i in I for s in i.get("series", []) if sans(s.get("source")) for _ in s["observations"]))
    a(4, "Cibles sans source", 0, sum(1 for c in cib if sans(c.get("source"))))
    lib = [l for i in I for l in i.get("libelles_source", [])]
    a(4, "Libellés d'origine / sans source", "1067 / 0", f"{len(lib)} / {sum(1 for l in lib if not l.get('source', {}).get('document_id'))}")
    od = C(s["source"]["document_id"] for _, s, _ in obs)
    a(4, "Observations par document (Annuaire 2023, 2022, Tableau de bord 2023, 2022)", "7222, 1300, 330, 102",
      ", ".join(str(od[k]) for k in ("DOC_ANNUAIRE_2023", "DOC_ANNUAIRE_2022", "DOC_TDB_2023", "DOC_TDB_2022")))
    conf = [c for i in I for c in i.get("historique_conflits", [])]
    a(4, "Valeurs écartées / indicateurs touchés", "273 / 43", f"{len(conf)} / {sum(1 for i in I if i.get('historique_conflits'))}")
    a(4, "Valeurs écartées sans règle ou sans source", 0, sum(1 for c in conf if not c.get("regle") or sans(c.get("source_ecartee")) or sans(c.get("source_retenue"))))
    pc = C((c["source_retenue"]["document_id"], c["source_ecartee"]["document_id"]) for c in conf)
    a(4, "Conflits Annuaire 2023 / Annuaire 2022", 167, pc[("DOC_ANNUAIRE_2023", "DOC_ANNUAIRE_2022")])
    a(4, "Conflits Annuaire 2022 / Tableau de bord 2022", 15, pc[("DOC_ANNUAIRE_2022", "DOC_TDB_2022")])
    a(4, "Conflits entre plans (PTA 2026 / PAM, PAM / PTA 2025)", "7, 5", f"{pc[('DOC_PTA_2026', 'DOC_PAM_2026_2028')]}, {pc[('DOC_PAM_2026_2028', 'DOC_PTA_2025')]}")
    a(4, "Conflits portant sur des observations", 261, sum(1 for c in conf if c["champ"] == "observation"))
    rr = ref["rapport_reconciliation"]["rapprochement"]
    a(4, "Indicateurs de plan / livrables écartés / comparés", "472 / 219 / 253", f"{rr['indicateurs_planification']} / {rr['livrables_exclus']} / {rr['indicateurs_planification'] - rr['livrables_exclus']}")
    liens = lire_csv("reconciliation_liens.csv")
    # Les 27 liens proposés par le score sont ceux du fichier de décisions ; les autres liens ont été posés à la main.
    decisions = lire_csv("reconciliation_decisions.csv")
    proposes = {(d["ID_plan"], d["ID_série"]) for d in decisions}
    ded = [l for l in liens if (l["ID_plan"], l["ID_série"]) in proposes]
    a(4, "Liens proposés / dont identiques / indicateurs de plan concernés", "27 / 3 / 15", f"{len(ded)} / {sum(1 for l in ded if l['Relation'] == 'IDENTIQUE')} / {len({l['ID_plan'] for l in ded})}")
    a(4, "Liens posés à la main, hors ceux que la fusion RESINA a réunis aux propositions", 10, sum(1 for l in liens if (l["ID_plan"], l["ID_série"]) not in proposes))
    a(4, "Liens au total / indicateurs de plan liés / séries liées", "37 / 18 / 26", f"{len(liens)} / {len({l['ID_plan'] for l in liens})} / {len({l['ID_série'] for l in liens})}")
    sc = [float(l["Score"].replace(",", ".")) for l in ded if l["Score"].strip()]
    tr = [sum(1 for v in sc if lo <= v < hi) for lo, hi in ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01))]
    a(4, "Répartition des scores par tranche (25 liens encore notés ; les 2 liens RESINA, de scores 1 et 0,907, ne le sont plus)", "3, 8, 4, 7, 3", ", ".join(map(str, tr)))
    # Validation humaine des 27 liens proposés (décisions de Claudia, 2026-12-18).
    dc = C(d["Décision"].strip().upper() for d in decisions)
    a(4, "Décisions sur les 27 liens : validés / rejetés / sans décision", "16 / 0 / 11", f"{dc['VALIDE']} / {dc['REJETE']} / {dc['']}")
    val = [d for d in decisions if d["Décision"].strip().upper() == "VALIDE"]
    sv = [float(d["Score"].replace(",", ".")) for d in val if d["Score"].strip()]
    a(4, "Liens validés par tranche de score (hors les 2 liens RESINA)", "0, 0, 4, 7, 3",
      ", ".join(str(sum(1 for v in sv if lo <= v < hi)) for lo, hi in ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01))))
    a(4, "Liens validés : dont identiques / indicateurs de plan / séries", "3 / 10 / 13",
      f"{sum(1 for d in val if d['Relation'] == 'IDENTIQUE')} / {len({d['ID_plan'] for d in val})} / {len({d['ID_série'] for d in val})}")
    a(4, "Score le plus bas validé / le plus haut sans décision", "0.729 / 0.694",
      f"{min(sv)} / {max(float(d['Score'].replace(',', '.')) for d in decisions if not d['Décision'].strip())}")
    a(4, "Liens du référentiel : validés / encore proposés", "26 / 11", f"{sum(1 for l in liens if l['Statut'] == 'VALIDE')} / {sum(1 for l in liens if l['Statut'] == 'DEDUIT')}")
    # Essai du modèle réel (compte rendu écrit par tests/test_modele_reel.py sur le poste de Claudia, 2026-12-18).
    rapport = D / "tests" / "rapport_modele_reel.md"
    if rapport.exists():
        etats = re.findall(r"^- État : (.+?) \(motif", rapport.read_text(encoding="utf-8"), re.M)
        ce = C(etats)
        a(4, "Essai du modèle réel : questions / commentaires conformes / retirés / questions bloquées", "10 / 7 / 1 / 2",
          f"{len(etats)} / {ce['commentaire conforme']} / {ce['commentaire retiré']} / {ce['BLOQUÉE']}")
        rest = re.findall(r"^- Indicateurs restitués : (.+)$", rapport.read_text(encoding="utf-8"), re.M)
        a(4, "Essai du modèle réel : indicateurs restitués par question", "2, 1, 1, 1, 2, 3, 1, 0, 0, 0",
          ", ".join(str(0 if r.strip() == "aucun" else len(r.split(","))) for r in rest))
    dedoub = lire_csv("10_dedoublonnage_decisions.csv")
    dd = C(d["Décision"].strip().upper() for d in dedoub)
    a(4, "Paires tranchées par une personne : fusionnées / gardées distinctes", "12 / 6", f"{dd['FUSIONNER']} / {dd['DISTINCT']}")
    a(4, "Paires de doublons restant à trancher", 16, sum(1 for d in dedoub if d["Classement"] == "A_VALIDER" and not d["Décision"].strip()))
    dec = {g["id_unique"]: g for g in rd["groupes"]}
    fus_dec = [(d["ID_conservé"], d["ID_comparé"]) for d in dedoub if d["Décision"].strip().upper() == "FUSIONNER"]
    gd = [dec[k] for k in sorted({k for k, _ in fus_dec})]
    a(4, "Fusions décidées : observations reprises / redondantes / valeurs écartées", "43 / 14 / 75",
      f"{sum(g['observations_reprises'] for g in gd)} / {sum(g['observations_redondantes'] for g in gd)} / {sum(g['conflits'] for g in gd)}")
    a(4, "Valeurs écartées par la fusion des abonnements mobiles (SYN_021) / des tarifs (TEL_097)", "70 / 5",
      f"{dec['BF_MTDPCE_SYN_021']['conflits']} / {dec['BF_MTDPCE_TEL_097']['conflits']}")
    a(4, "Conflits entre deux tableaux de l'Annuaire 2023", 77, pc[("DOC_ANNUAIRE_2023", "DOC_ANNUAIRE_2023")])
    # rappel indirect : le score retrouverait-il les liens posés à la main ?
    plan = [i for i in I if r05.est_planification(i)]
    ser = [i for i in I if r05.est_serie(i)]
    tfidf = r05.Tfidf([r05.jetons(r05.normaliser(v)) for i in I for v in r05.variantes(i)])
    P = {i["id_unique"]: r05.profil(i, tfidf) for i in plan + ser}
    retrouves = total = 0
    for p in plan:
        for l in p.get("indicateurs_lies", []):
            if l["statut"] != "VALIDE" or (p["id_unique"], l["id_unique"]) in proposes:
                continue
            total += 1
            admis = []
            for s in ser:
                score, cos, communs = r05.score(P[p["id_unique"]], P[s["id_unique"]])
                if score >= r05.SEUIL_LIEN and (((communs - r05.CONCEPTS_FAIBLES) and cos >= r05.COSINUS_MIN) or cos >= 0.80):
                    admis.append((-score, s["id_unique"]))
            retrouves += l["id_unique"] in [x[1] for x in sorted(admis)[:r05.MAX_LIENS]] and not r05.LIVRABLE.search(P[p["id_unique"]]["norme"])
    a(4, "Liens posés à la main que le score retrouve (plus les 2 liens RESINA : 5 sur 12)", "3 / 10", f"{retrouves} / {total}")
    rp = ref["rapport_reconciliation"]["references_pnd"]
    a(4, "Valeurs de référence du PND rattachées / indicateurs", "17 / 9", f"{rp['ajoutees']} / {len({x['id_unique'] for x in rp['detail']})}")
    comp = [i["completude"]["score"] for i in I]
    a(4, "Complétude moyenne, minimale, maximale (%)", "50.6, 16.7, 66.7", f"{round(statistics.mean(comp), 1)}, {min(comp)}, {max(comp)}")
    rep = C(i["completude"]["champs_renseignes"] for i in I)
    a(4, "Indicateurs par nombre de champs renseignés (2 à 8)", "3, 14, 24, 150, 234, 298, 4", ", ".join(str(rep[k]) for k in range(2, 9)))
    manq = C(ch for i in I for ch in i["completude"]["champs_manquants"])
    taux = lambda ch: round(100 * (len(I) - manq[ch]) / len(I), 1)
    ordre = ("periodicite", "type_agregation", "desagregation", "unite", "numerateur_denominateur", "sens_evolution", "structure_responsable",
             "source_officielle", "definition", "formule_math", "decalage_publication", "limites")
    a(4, "Part des fiches renseignées par champ (%)", "91.7, 89.8, 89.8, 88.6, 75.2, 68.0, 64.5, 35.1, 3.7, 1.0, 0.0, 0.0", ", ".join(str(taux(ch)) for ch in ordre))
    a(4, "Définitions / formules renseignées", "27 / 7", f"{len(I) - manq['definition']} / {len(I) - manq['formule_math']}")
    ds = C(i.get("definition_statut") for i in I)
    a(4, "Définitions écrites pour l'indicateur / d'un concept voisin", "12 / 15", f"{ds['SOURCE_DIRECTE']} / {ds['CONCEPT_PROCHE']}")
    us = C(i.get("unite_statut") for i in I)
    a(4, "Unité écrite / déduite / manquante", "433 / 211 / 83", f"{us['SOURCE_DIRECTE']} / {us['DEDUIT']} / {us['MANQUANT']}")
    ps = C(i.get("periodicite_statut") for i in I)
    a(4, "Périodicité déduite / manquante", "667 / 60", f"{ps['DEDUIT']} / {ps['MANQUANT']}")
    fm = ref["rapport_reconciliation"]["fiche_methodologique"]
    a(4, "Libellés trop généraux / reclassements proposés (activité, intrant)", "39 / 69, 17",
      f"{fm['indicateurs_fourre_tout']} / {fm['niveau_resultat_propose']['ACTIVITE']}, {fm['niveau_resultat_propose']['INTRANT']}")
    etats = C()
    for ligne in (D / "CONFORMITE.md").read_text(encoding="utf-8").splitlines():
        if ligne.startswith("|") and not ligne.startswith(("| Exigence", "|---")):
            e = ligne.strip("|").split("|")[-1].strip()
            etats[next((k for k in ("Conforme", "Partiel", "Non couvert") if e.startswith(k)), "À faire")] += 1
    a(4, "Grille : exigences, conformes, partielles, non couvertes, à faire", "49, 41, 3, 4, 1",
      f"{sum(etats.values())}, {etats['Conforme']}, {etats['Partiel']}, {etats['Non couvert']}, {etats['À faire']}")
    ag = C(i["id_unique"].split("_")[1] for i in tout["indicateurs"])
    a(4, "Codes d'organisme dans l'extraction nationale / indicateurs sans ministère identifié", "37 / 40", f"{len(ag)} / {ag['MANQUANT']}")
    # Ajouts du 2026-12-18 : institutions, correspondances internationales, tables écrites à la main.
    org = ref["organisations"]
    a(4, "Organisations / dont libellé réduit au sigle", "35 / 3", f"{len(org)} / {sum(1 for o in org if o['libelle'] in (o['code'], o.get('sigle_actuel')))}")
    with open(D / "09_organisations.csv", encoding="utf-8-sig", newline="") as f:
        lo = list(csv.DictReader(f, delimiter=";"))
    a(4, "Lignes de la table des organisations / avec un document source", "43 / 40", f"{len(lo)} / {sum(1 for x in lo if x['document_id'].strip())}")
    with open(D / "11_fiches_internationales.csv", encoding="utf-8-sig", newline="") as f:
        a(4, "Fiches internationales (indicateurs ODD)", 3, len(list(csv.DictReader(f, delimiter=";"))))
    brut_i = [json.dumps(i, ensure_ascii=False) for i in ref["indicateurs"]]
    a(4, "Indicateurs avec une cible ODD / avec un indicateur ODD proposé", "325 / 8",
      f"{sum(1 for t in brut_i if chr(34) + 'cible_odd' + chr(34) in t)} / {sum(1 for t in brut_i if re.search(r'.indicateur_odd.: *.[0-9]', t))}")
    with open(D / "01_cartographie_sources.csv", encoding="utf-8-sig", newline="") as f:
        nc = len(list(csv.DictReader(f)))
    with open(D / "08_regions_2025_correspondance.csv", encoding="utf-8-sig", newline="") as f:
        nr = len(list(csv.DictReader(f, delimiter=";")))
    a(3, "Lignes de la cartographie des sources / régions de la table des régions", "11 / 17", f"{nc} / {nr}")
    cm = json.loads((D / "config_metier.json").read_text(encoding="utf-8"))
    a(3, "config_metier : identifiants figés, libellés validés, équivalences, liens validés, règles PND, programmes, ODD, définitions", "11, 10, 2, 12, 10, 3, 4, 7",
      ", ".join(str(len(cm[k])) for k in ("ids_figes_pam", "libelles_valides", "equivalences", "liens_valides", "regles_alignement_pnd", "alignement_par_programme", "alignements_odd", "rapprochements_definition")))
    return L


def egal(attendu, mesure):
    try:
        return abs(float(attendu) - float(mesure)) < 1e-9
    except (TypeError, ValueError):
        return str(attendu).strip() == str(mesure).strip()


def main():
    L = mesurer()
    ecarts = [x for x in L if not egal(x[2], x[3])]
    lignes = ["# Concordance entre le mémoire et le code", "",
              "Produit par `python mesures_memoire.py`. Chaque chiffre cité dans les chapitres 2 à 4 est recalculé à partir du code et des données.",
              "", f"Affirmations vérifiées : {len(L)}. Écarts : {len(ecarts)}.", "",
              "| Chapitre | Ce que dit le mémoire | Valeur du texte | Valeur mesurée | État |", "|---|---|---|---|---|"]
    for ch, texte, attendu, mesure in L:
        lignes.append(f"| {ch} | {texte} | {attendu} | {mesure} | {'OK' if egal(attendu, mesure) else 'ÉCART'} |")
    (D / "CONCORDANCE_MEMOIRE.md").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    for ch, texte, attendu, mesure in L:
        print(f"[{'OK   ' if egal(attendu, mesure) else 'ÉCART'}] ch. {ch} | {texte} : texte = {attendu} ; mesuré = {mesure}")
    print(f"\n{len(L)} affirmations vérifiées, {len(ecarts)} écart(s). Tableau écrit dans CONCORDANCE_MEMOIRE.md")
    if "--strict" in sys.argv and ecarts:
        sys.exit(1)


if __name__ == "__main__":
    main()
