#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lancer.py — Lance toute la chaîne du Référentiel national d'indicateurs en une commande.

  python lancer.py                  vérifie la configuration, lance l'API puis le tableau de bord
  python lancer.py --charger        recharge d'abord la base (01_charger_postgres.py), puis lance tout
  python lancer.py --charger referentiel_reconcilie.json     idem, avec le fichier indiqué
  python lancer.py --extraire       relit les fichiers sources (00_extraction_et_filtrage_mtdpce.py, environ 3 minutes),
                                    puis refait le rapprochement (05_reconciliation_semantique.py). Règles : config_metier.json
  python lancer.py --rapprocher     refait seulement le rapprochement (après une décision dans un fichier d'arbitrage)
  python lancer.py --extraire --charger     enchaîne extraction, rapprochement et rechargement de la base
  python lancer.py --tests          lance l'API, exécute les tests automatiques (pytest), puis s'arrête
  python lancer.py --sans-dashboard lance seulement l'API (pour l'agent en terminal)

Étapes :
  1. Fichier .env : s'il est absent, le mot de passe PostgreSQL est demandé (saisie masquée) et le fichier est créé.
  2. Dépendances Python (requirements.txt) et connexion à la base : nombre d'indicateurs chargés.
  3. API 02_api_referentiel.py sur http://127.0.0.1:8000 (réutilisée si elle tourne déjà). Journal : journal_api.log.
  4. Ollama : présence du serveur et du modèle (simple avertissement : le tableau de bord fonctionne sans l'assistant).
  5. Tableau de bord 04_dashboard_gouvernemental.py (Streamlit, http://localhost:8501).
  Ctrl+C arrête proprement ce que le lanceur a démarré.
"""
import argparse
import getpass
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
FICHIER_ENV = DOSSIER / ".env"
API_URL = "http://127.0.0.1:8000"
OLLAMA_URL = "http://127.0.0.1:11434"
MODULES = {"fastapi": "fastapi", "uvicorn": "uvicorn", "psycopg2": "psycopg2-binary", "requests": "requests",
           "ollama": "ollama", "streamlit": "streamlit", "plotly": "plotly", "pandas": "pandas"}
DELAI_API = 40             # secondes d'attente du démarrage de l'API


def dire(etape, texte):
    print(f"[{etape}] {texte}", flush=True)


def arreter(texte):
    sys.exit(f"ERREUR : {texte}")


def lire_env():
    """Charge .env dans l'environnement (une variable déjà définie prime). Retourne les clés lues."""
    lues = {}
    if FICHIER_ENV.exists():
        for ligne in FICHIER_ENV.read_text(encoding="utf-8-sig").splitlines():
            cle, egal, val = ligne.strip().partition("=")
            if egal and cle.strip() and not cle.startswith("#"):
                lues[cle.strip()] = val.strip().strip('"').strip("'")
                os.environ.setdefault(cle.strip(), lues[cle.strip()])
    return lues


def preparer_env():
    lire_env()
    if os.environ.get("PGPASSWORD"):
        dire("1/5", f"Configuration lue ({FICHIER_ENV.name if FICHIER_ENV.exists() else 'variables d environnement'}).")
        return
    if not sys.stdin.isatty():
        arreter(f"mot de passe PostgreSQL absent. Créer {FICHIER_ENV} (copie de env.exemple) avec la ligne PGPASSWORD=...")
    dire("1/5", "Fichier .env absent ou sans mot de passe : création.")
    mot_de_passe = getpass.getpass("      Mot de passe PostgreSQL de l'utilisateur postgres (saisie masquée) : ")
    if not mot_de_passe:
        arreter("mot de passe vide.")
    lignes = [l for l in (FICHIER_ENV.read_text(encoding="utf-8-sig").splitlines() if FICHIER_ENV.exists() else [])
              if not l.strip().startswith("PGPASSWORD=")]
    if not lignes:
        lignes = ["# Configuration locale du Référentiel national d'indicateurs. Ne pas partager ce fichier.",
                  "PGHOST=localhost", "PGPORT=5432", "PGDATABASE=referentiel_national", "PGUSER=postgres"]
    FICHIER_ENV.write_text("\n".join(lignes + [f"PGPASSWORD={mot_de_passe}"]) + "\n", encoding="utf-8")
    os.environ["PGPASSWORD"] = mot_de_passe
    lire_env()
    dire("1/5", f"{FICHIER_ENV} créé.")


def verifier_dependances(avec_tests):
    manquants = [paquet for module, paquet in MODULES.items() if importlib.util.find_spec(module) is None]
    if avec_tests and importlib.util.find_spec("pytest") is None:
        manquants.append("pytest")
    if manquants:
        arreter("paquets Python absents : " + ", ".join(manquants) + ". Installer : pip install -r requirements.txt")


def connexion():
    import psycopg2
    return psycopg2.connect(host=os.environ.get("PGHOST", "localhost"), port=int(os.environ.get("PGPORT", "5432")),
                            dbname=os.environ.get("PGDATABASE", "referentiel_national"),
                            user=os.environ.get("PGUSER", "postgres"), password=os.environ["PGPASSWORD"], connect_timeout=10)


def verifier_base():
    """Nombre d'indicateurs en base, ou None si le schéma rni n'existe pas encore."""
    try:
        cx = connexion()
    except Exception as e:
        raison = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        arreter(f"connexion PostgreSQL impossible : {raison}\n         Vérifier que PostgreSQL est démarré et le contenu de {FICHIER_ENV}.")
    try:
        with cx.cursor() as cur:
            cur.execute("SELECT to_regclass('rni.indicateur')")
            if cur.fetchone()[0] is None:
                return None
            cur.execute("SELECT count(*) FROM rni.indicateur")
            return cur.fetchone()[0]
    finally:
        cx.close()


def api_repond():
    import requests
    try:
        return requests.get(API_URL + "/indicateurs", params={"limite": 1}, timeout=5).status_code == 200
    except requests.RequestException:
        return False


def lancer_api(processus):
    if api_repond():
        dire("3/5", f"API déjà active sur {API_URL} : réutilisée.")
        return
    journal = open(DOSSIER / "journal_api.log", "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(DOSSIER / "02_api_referentiel.py")], cwd=DOSSIER, stdout=journal, stderr=subprocess.STDOUT)
    processus.append(p)
    fin = time.time() + DELAI_API
    while time.time() < fin:
        if p.poll() is not None:
            arreter("l'API s'est arrêtée au démarrage. Voir journal_api.log.")
        if api_repond():
            dire("3/5", f"API lancée sur {API_URL} (journal : journal_api.log).")
            return
        time.sleep(0.5)
    arreter(f"l'API ne répond pas après {DELAI_API} s. Voir journal_api.log.")


def verifier_ollama():
    import requests
    modele = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
    try:
        noms = [m.get("name", "") for m in requests.get(OLLAMA_URL + "/api/tags", timeout=5).json().get("models", [])]
    except Exception:
        dire("4/5", f"AVERTISSEMENT : Ollama injoignable sur {OLLAMA_URL}. L'assistant affichera les données sans commentaire. Lancer : ollama serve")
        return
    if any(n == modele or n.startswith(modele + ":") or n.split(":")[0] == modele for n in noms):
        dire("4/5", f"Ollama actif, modèle {modele} présent.")
    else:
        dire("4/5", f"AVERTISSEMENT : modèle {modele} absent d'Ollama. Lancer : ollama pull {modele}")


def arreter_processus(processus):
    for p in reversed(processus):
        if p.poll() is None:
            p.terminate()
    for p in processus:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def main():
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.reconfigure(encoding="utf-8")
        except Exception:
            pass
    a = argparse.ArgumentParser(description="Lance la chaîne du Référentiel national d'indicateurs.")
    a.add_argument("--charger", nargs="?", const="", metavar="FICHIER_JSON",
                   help="recharge la base avec 01_charger_postgres.py (fichier JSON facultatif)")
    a.add_argument("--extraire", action="store_true",
                   help="relit les sources (script 00) puis refait le rapprochement (script 05) avant le reste")
    a.add_argument("--rapprocher", action="store_true", help="refait le rapprochement (script 05) avant le reste")
    a.add_argument("--sources", default=None, metavar="DOSSIER", help="dossier des fichiers sources pour --extraire (défaut : recherche automatique)")
    a.add_argument("--tests", action="store_true", help="exécute les tests automatiques puis s'arrête")
    a.add_argument("--sans-dashboard", action="store_true", help="lance seulement l'API")
    a.add_argument("--port", type=int, default=8501, help="port du tableau de bord (défaut : 8501)")
    args = a.parse_args()

    os.chdir(DOSSIER)
    if args.extraire or args.rapprocher:
        etapes = ([("Extraction des sources (00_extraction_et_filtrage_mtdpce.py), environ 3 minutes…",
                    [str(DOSSIER / "00_extraction_et_filtrage_mtdpce.py")] + (["--sources", args.sources] if args.sources else []))]
                  if args.extraire else [])
        etapes.append(("Rapprochement (05_reconciliation_semantique.py)…", [str(DOSSIER / "05_reconciliation_semantique.py")]))
        for texte, commande in etapes:
            dire("0/5", texte)
            if subprocess.call([sys.executable] + commande, cwd=DOSSIER) != 0:
                arreter("l'étape a échoué (détail ci-dessus). La base n'a pas été modifiée.")
        if args.charger is None and not args.tests:
            dire("0/5", "Sorties à jour. Recharger la base : python lancer.py --charger")
            return 0
    preparer_env()
    verifier_dependances(args.tests)
    nb = verifier_base()
    if args.charger is not None:
        if nb is None:
            arreter("schéma rni absent : exécuter d'abord 03_referentiel_postgresql.sql dans pgAdmin.")
        dire("2/5", "Chargement de la base (01_charger_postgres.py)…")
        commande = [sys.executable, str(DOSSIER / "01_charger_postgres.py")] + ([args.charger] if args.charger else [])
        if subprocess.call(commande, cwd=DOSSIER) != 0:
            arreter("le chargement a échoué.")
        nb = verifier_base()
    if nb is None:
        arreter("schéma rni absent : exécuter 03_referentiel_postgresql.sql dans pgAdmin, puis python lancer.py --charger")
    if nb == 0:
        arreter("base vide. Lancer : python lancer.py --charger")
    dire("2/5", f"Base PostgreSQL joignable : {nb} indicateurs.")

    processus = []
    try:
        lancer_api(processus)
        if args.tests:
            dire("4/5", "Tests automatiques (pytest)…")
            code = subprocess.call([sys.executable, "-m", "pytest", str(DOSSIER / "tests"), "-q"], cwd=DOSSIER)
            dire("5/5", "Tests réussis." if code == 0 else "Des tests ont échoué (détail ci-dessus).")
            return code
        verifier_ollama()
        if args.sans_dashboard:
            dire("5/5", "API seule. Ctrl+C pour arrêter.")
            while processus and processus[0].poll() is None:
                time.sleep(1)
            return 0
        dire("5/5", f"Tableau de bord : http://localhost:{args.port}  (Ctrl+C pour tout arrêter)")
        tableau = subprocess.Popen([sys.executable, "-m", "streamlit", "run", str(DOSSIER / "04_dashboard_gouvernemental.py"),
                                    "--server.port", str(args.port), "--browser.gatherUsageStats", "false"], cwd=DOSSIER)
        processus.append(tableau)
        return tableau.wait()
    except KeyboardInterrupt:
        print("\nArrêt demandé.")
        return 0
    finally:
        arreter_processus(processus)


if __name__ == "__main__":
    sys.exit(main())
