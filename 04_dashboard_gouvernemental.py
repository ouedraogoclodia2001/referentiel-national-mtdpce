#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
04_dashboard_gouvernemental.py — Tableau de bord du Référentiel national d'indicateurs (Streamlit + Plotly).

Prérequis :
  - API 02_api_referentiel.py lancée sur http://127.0.0.1:8000 ;
  - 03_agent_gouvernemental.py dans le même dossier, Ollama lancé avec qwen2.5:7b ;
  - pip install streamlit plotly requests pandas ollama

Lancement : streamlit run 04_dashboard_gouvernemental.py

Quatre onglets : pilotage et séries SDMX (fiche, chaîne de rattachement, export SDMX-CSV), gouvernance et qualité
statistique, assistant décisionnel, validation des rapprochements.

Sources des données : uniquement l'API (/indicateurs, /indicateurs/{id}, /sdmx/data/{id}, /sdmx/export.csv,
/gouvernance/audit, /gouvernance/execution, /gouvernance/dedoublonnage, /gouvernance/liens, /organisations).
Seule écriture : les décisions de l'onglet 4, envoyées par PATCH /gouvernance/liens.
Au premier affichage, les fiches de tous les indicateurs sont lues une fois (cibles, liens, conflits),
puis gardées en cache ; bouton « Recharger les données » dans la barre latérale.

Assistant (onglet 3) : le script importe 03_agent_gouvernemental.py et appelle repondre(question, historique)
  et audit_autonome(). Le résultat porte :
    donnees_officielles : séries et cibles lues dans l'API par le programme. Elles sont affichées telles quelles
                          (graphique Plotly + tableau), sans passer par le modèle ;
    commentaire         : texte du modèle, affiché sous les données ; retiré s'il cite un chiffre absent de l'API ;
    appels              : journal des requêtes HTTP, affiché sous chaque réponse ;
    bloque, motif       : coupe-circuit. Sans appel HTTP 200 ayant retourné des données, rien n'est affiché
                          hormis l'encart rouge (st.error). Le tableau de bord revérifie lui-même le journal.

Présentation : bandeau institutionnel, tuiles de chiffres clés à filet de couleur, tableaux à en-tête marine.
  Police par défaut de Streamlit, aucune ressource externe. Grille adaptative (4, 2 ou 1 tuile par ligne),
  tableaux défilants, fiche empilée sur petit écran, thèmes clair et sombre.
"""
import html
import importlib.util
import io
import os
import re
import subprocess
import sys
import time
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

# ----------------------------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------------------------
API_URL = "http://127.0.0.1:8000"
FICHIER_AGENT = Path(__file__).resolve().parent / "03_agent_gouvernemental.py"
MESSAGE_AUCUNE_DONNEE = ("Le référentiel ne contient pas d'indicateur qui réponde à cette question. Il couvre les indicateurs du MTDPCE : "
                         "communications électroniques, économie numérique, postes et pilotage du ministère.")
AFFICHER_JOURNAL = True             # False : masque le volet repliable « Traçabilité des sources » sous chaque réponse
ACCENT = "#2a66b8"         # couleur d'accent des onglets et des boutons

TITRE = "Référentiel national d'indicateurs de développement"
SOUS_TITRE = "MTDPCE · Burkina Faso — pilotage, séries SDMX et gouvernance des données"
MANQUANT = "[MANQUANT]"
AGENCE_PERIMETRE = "MTDPCE"            # seuls les indicateurs BF_<AGENCE_PERIMETRE>_... sont affichés ; None : tout le contenu de la base
AFFICHER_COMMENTAIRE_MODELE = False    # False : le bloc « Commentaire du modèle » est masqué et le modèle Ollama n'est pas appelé
COULEURS_NIVEAU = {"STRATEGIQUE": "#0e3d7e", "OPERATIONNEL": "#00795c", "EXPLORATOIRE": "#6a4ce2"}   # autre valeur : gris
NIVEAUX = {"Tous": None, "EXPLORATOIRE": "EXPLORATOIRE", "STRATEGIQUE": "STRATEGIQUE",
           "OPERATIONNEL": "OPERATIONNEL", "HORS PLANIFICATION": "HORS_PLANIFICATION"}
LIBELLES_MAILLON = {"PILIER": "Pilier", "AXE": "Axe", "PROGRAMME": "Programme", "OBJECTIF_STRATEGIQUE": "Objectif stratégique", "IMPACT": "Impact",
                    "EFFET_ATTENDU": "Effet attendu", "ACTION": "Action", "ACTIVITE": "Activité", "OBJECTIF_ODD": "Objectif de développement durable",
                    "CIBLE_ODD": "Cible ODD"}
LIBELLES_ROLE = {"TRACEUR_PND": "Indicateur du PND", "CONTRIBUTION_PND": "Contribue à un effet du PND",
                 "CONTRIBUTION_SECTORIELLE": "Politique sectorielle", "SUIVI_OPERATIONNEL": "Suivi opérationnel (PAM, PTA)",
                 "CORRESPONDANCE_ODD": "Correspondance ODD"}
LIBELLES_CONTRIBUTION = {"DIRECTE": "directe (écrit dans le document)", "INDIRECTE": "indirecte (alignement)", "HERITEE": "héritée (série liée)"}
LIBELLES_DOMAINE = {       # code de domaine -> sens du code. Affichage seulement : le référentiel, la base et l'API gardent le code seul.
    "INF": "INFRASTRUCTURES", "NUM": "NUMÉRIQUE", "SEC": "SÉCURITÉ", "POS": "POSTES", "GOV": "GOUVERNANCE",
    "TEL": "TÉLÉCOMMUNICATIONS", "DIF": "DIFFUSION", "MON": "MONNAIE ÉLECTRONIQUE", "SYN": "SYNOPTIQUE",
    "PND": "PLAN NATIONAL", "ITC": "INFRASTRUCTURES (ITCH)",
    "CSM": "COMMERCE ET SERVICES"}
DUREE_CACHE = 1800         # secondes
LECTURES_PARALLELES = 6
MAX_COURBES = 8

REQUETES_RAPIDES = {      # libellé du bouton -> question envoyée à l'agent
    "Fibre optique : cible PTA 2026": "Quelle est la cible PTA 2026 du linéaire de fibre optique posée et quelle est la série historique liée ?",
    "Bâtiments connectés au RESINA": "Combien de bâtiments administratifs sont connectés au RESINA ? Donne l'évolution et la source.",
    "Qualité des données INF": "Quelles sont les alertes de cohérence et les métadonnées manquantes du domaine INF ?",
}
LIBELLE_AUDIT = "Audit décisionnel autonome"
QUESTION_AUDIT = "Audit décisionnel autonome : connectivité et infrastructures numériques du MTDPCE (cibles PTA 2026 et séries historiques)."

# Palette catégorielle (ordre fixe) clair / sombre ; séquentielle bleue ; neutres.
SERIES_CLAIR = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
SERIES_SOMBRE = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
SEQUENTIEL = [[0.0, "#cce3fd"], [0.5, "#338ced"], [1.0, "#0e3d7e"]]
ENCRE_CIBLE = "#7f7f7f"
GRIS_MANQUANT = "#b8b8b8"
SYMBOLES_CADRE = [("PTA_2025", "diamond"), ("PTA_2026", "square"), ("PND", "star"), ("PAM", "triangle-up"), ("PS_", "cross")]
TYPES_VALEUR = {"REFERENCE": "Référence", "CIBLE_ANNUELLE": "Cible annuelle", "CIBLE_CUMULEE": "Cible cumulée",
                "CIBLE_FINALE": "Cible finale"}
CHAMPS = {"definition": "Définition", "formule_math": "Formule de calcul", "UNIT_MEASURE": "Unité de mesure",
          "FREQ": "Périodicité", "NIVEAU_PLANIFICATION": "Niveau de planification", "source_officielle": "Source officielle",
          "desagregation_geo": "Désagrégation géographique", "desagregation_genre": "Désagrégation par genre",
          "desagregation_age": "Désagrégation par âge"}

st.set_page_config(page_title="Référentiel national d'indicateurs", layout="wide")

try:                                                  # couleur d'accent de Streamlit (onglets, boutons, cases) : bleu institutionnel
    if st.get_option("theme.primaryColor") != ACCENT:
        st._config.set_option("theme.primaryColor", ACCENT)
        st.rerun()                                    # le thème est transmis au navigateur au lancement suivant du script
except AttributeError:
    pass

def large(fonction, *args, **kwargs):
    """Affiche en pleine largeur, quelle que soit la version de Streamlit."""
    try:
        return fonction(*args, width="stretch", **kwargs)
    except TypeError:
        return fonction(*args, use_container_width=True, **kwargs)


def theme_sombre():
    try:
        return st.context.theme.type == "dark"
    except Exception:
        return st.get_option("theme.base") == "dark"


def injecter_style():
    """Feuille de style : bandeau institutionnel, tuiles de chiffres clés, fiche, tableaux ; thèmes clair et sombre."""
    st.markdown("""
<style>
.block-container {padding-top: 2.2rem; padding-bottom: 2rem; max-width: 1500px;}

/* Bandeau institutionnel */
.rni-bandeau {background: linear-gradient(115deg, #0b2440 0%, #123a63 62%, #17487a 100%); color: #ffffff; border-radius: 8px;
              padding: 0 26px 3px 34px; margin-bottom: 0; position: relative; overflow: hidden; height: 78px;
              display: flex; flex-wrap: nowrap; align-items: center; justify-content: space-between; gap: 8px 32px;
              box-shadow: 0 2px 10px rgba(11,36,64,.28);}
.rni-bandeau:before {content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 10px;
                     background: linear-gradient(to bottom, #ef2b2d 0 50%, #009e49 50% 100%);}
.rni-bandeau:after {content: ""; position: absolute; left: 0; right: 0; bottom: 0; height: 3px;
                    background: linear-gradient(to right, #ef2b2d 0 33%, #fcd116 33% 66%, #009e49 66% 100%); opacity: .9;}
.rni-bandeau > div:first-child {flex: 0 1 auto; min-width: 0;}
.rni-bandeau h1 {font-size: clamp(1rem, 1.55vw, 1.5rem); font-weight: 700; margin: 0; padding: 0; color: #ffffff; letter-spacing: .2px; line-height: 1.25;
                 white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}
.rni-bandeau p {margin: 3px 0 0 0; font-size: .9rem; color: #c9d6e6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}
.rni-bandeau .rni-norme {display: flex; flex: 1 1 0; min-width: 0; flex-wrap: wrap; gap: 8px; justify-content: flex-end; align-items: center;
                         height: 25px; overflow: hidden;}
.rni-bandeau .rni-norme span {font-size: .74rem; font-weight: 600; letter-spacing: .3px; color: #ffffff; white-space: nowrap;
                              border: 1px solid rgba(255,255,255,.38); background: rgba(255,255,255,.09); border-radius: 12px; padding: 2px 11px;}

/* En-tête figé : le bandeau et la barre d'onglets restent visibles quand la page défile */
[data-testid="stHeader"] {background: transparent !important; pointer-events: none;}
[data-testid="stHeader"] * {pointer-events: auto;}
[data-testid="stElementContainer"]:has(.rni-bandeau) {position: sticky; top: 0; z-index: 991; padding-top: 12px; margin-top: -12px;
                                                      background: var(--rni-fond);}
[data-testid="stTabs"] [role="tablist"] {position: sticky; top: 90px; z-index: 990; background: var(--rni-fond); padding-top: 6px;
                                         border-bottom: 1px solid rgba(128,128,128,.3); box-shadow: 0 7px 8px -8px rgba(0,0,0,.28);}
[data-testid="stTabs"] [role="tab"] {padding: 8px 14px; border-radius: 6px 6px 0 0;}
[data-testid="stTabs"] [role="tab"] p {font-size: .95rem; font-weight: 600;}
[data-testid="stTabs"] [role="tab"][aria-selected="true"] {background: rgba(42,102,184,.10);}
[data-testid="stTabs"] [role="tab"]:hover {background: rgba(128,128,128,.10);}

/* Tuiles de chiffres clés : filet de couleur à gauche, grille adaptative */
.rni-grille {display: grid; grid-template-columns: repeat(auto-fit, minmax(215px, 1fr)); gap: 14px; margin: 8px 0 18px 0;}
.rni-kpi {border: 1px solid rgba(128,128,128,.28); border-left: 5px solid #257de0; border-radius: 6px;
          padding: 12px 16px 10px 16px; background: rgba(128,128,128,.06);}
.rni-kpi.alerte {border-left-color: #d1343a;}
.rni-kpi.neutre {border-left-color: #8a8a8a;}
.rni-kpi.vert {border-left-color: #009e49;}
.rni-kpi .l {font-size: .8rem; font-weight: 600; text-transform: uppercase; letter-spacing: .6px; opacity: .75;}
.rni-kpi .v {font-size: 1.95rem; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums;}
.rni-kpi .d {font-size: .82rem; opacity: .75; margin-top: 2px;}

/* Fiche d'identité */
.rni-fiche {border: 1px solid rgba(128,128,128,.28); border-top: 4px solid #0e2a47; border-radius: 6px; padding: 14px 18px;
            background: rgba(128,128,128,.05);}
.rni-fiche h3 {font-size: 1.08rem; margin: 2px 0 2px 0; padding: 0;}
.rni-fiche .id, .rni-id {font-family: monospace; font-size: .85rem; font-weight: 600; color: #257de0;}
.rni-entete {font-size: .95rem; line-height: 1.75; margin: 0 0 4px 0;}
.rni-entete .k {display: inline-block; min-width: 168px; opacity: .75;}
.rni-entete .rni-niveau {margin-left: 0;}
.rni-entete .n {opacity: .8; font-size: .88rem;}
.rni-fiche table {width: 100%; border-collapse: collapse; margin-top: 8px; font-size: .9rem;}
.rni-fiche td {padding: 6px 8px 6px 0; vertical-align: top; border: 0; border-top: 1px solid rgba(128,128,128,.2);}
.rni-fiche td.c {width: 250px; font-weight: 600;}
.rni-fiche .x {font-family: monospace; font-size: .7rem; font-weight: 400; opacity: .6; letter-spacing: .2px;}
.rni-fiche tr.s td {background: rgba(14,42,71,.09); border-top: 2px solid #0e2a47; font-weight: 700; font-size: .93rem; padding: 7px 10px;}
.rni-export {font-size: .8rem; font-weight: 700; letter-spacing: .5px; text-transform: uppercase; opacity: .7; margin: 0 0 2px 0;}
.rni-pastille {display: inline-block; font-size: .7rem; border: 1px solid rgba(128,128,128,.5); border-radius: 10px;
               padding: 0 7px; margin-left: 6px; opacity: .85; white-space: nowrap;}
.rni-manquant {color: #c0392b; font-weight: 600;}
.rni-niveau {display: inline-block; font-size: .72rem; font-weight: 700; letter-spacing: .5px; color: #ffffff; border-radius: 4px;
             padding: 1px 8px; margin-left: 8px; vertical-align: middle; white-space: nowrap;}

/* Intertitres et tableaux de l'assistant */
.rni-surtitre {font-size: .95rem; font-weight: 700; border-left: 4px solid #257de0; padding-left: 10px; margin: 10px 0 4px 0;}
.rni-table-cadre {overflow-x: auto; border: 1px solid rgba(128,128,128,.28); border-radius: 6px; margin: 6px 0 12px 0; max-height: 420px;}
.rni-table {width: 100%; border-collapse: collapse; font-size: .88rem; font-variant-numeric: tabular-nums;}
.rni-table th {position: sticky; top: 0; background: #0e2a47; color: #ffffff; font-weight: 600; text-align: right;
               padding: 7px 9px; border: 0; white-space: nowrap;}
.rni-table td {padding: 6px 9px; text-align: right; border: 0; border-top: 1px solid rgba(128,128,128,.2); white-space: nowrap;}
.rni-table tbody tr:nth-child(even) {background: rgba(128,128,128,.06);}
.rni-table th:first-child, .rni-table td:first-child, .rni-table .g {text-align: left;}
.rni-table td:first-child {font-weight: 600;}
.rni-table td.g {white-space: normal; min-width: 220px;}
.rni-table .m {opacity: .55; font-size: .78rem;}

.rni-chaine {margin: 2px 0 14px 0;}
.rni-chaine .c {font-weight: 700; margin-bottom: 4px;}
.rni-chaine .c .v {font-weight: 400; opacity: .7; font-size: .85rem;}
.rni-chaine .m {border-left: 3px solid #257de0; padding: 3px 0 3px 10px; margin-top: 4px; font-size: .92rem;}
.rni-chaine .m .t {display: inline-block; font-size: .7rem; font-weight: 700; letter-spacing: .4px; text-transform: uppercase; opacity: .7; margin-right: 8px;}
.rni-chaine .m .d {font-size: .82rem; opacity: .72;}
.rni-badge {display: inline-block; font-size: .66rem; font-weight: 700; letter-spacing: .4px; text-transform: uppercase; border-radius: 9px;
            padding: 0 8px; margin-left: 8px; vertical-align: middle; white-space: nowrap; border: 1px solid;}
.rni-badge.e {color: #1a7f4b; border-color: #1a7f4b;}
.rni-badge.d {color: #b26a00; border-color: #b26a00;}
.rni-badge.r {color: #c0392b; border-color: #c0392b;}
.rni-lien {border: 1px solid rgba(128,128,128,.28); border-radius: 6px; padding: 10px 14px; margin: 4px 0 2px 0; font-size: .92rem;}
.rni-lien .q {font-size: .8rem; opacity: .72; margin-top: 6px;}
.rni-chaine .s {font-size: .78rem; font-weight: 700; opacity: .75; margin-top: 8px;}
[data-testid="stAppDeployButton"], .stAppDeployButton {display: none !important;}
.rni-pied {font-size: .76rem; opacity: .65; margin-top: 18px; border-top: 1px solid rgba(128,128,128,.25); padding-top: 6px;}

/* Petits écrans */
@media (max-width: 760px) {
  .block-container {padding-top: 1.6rem;}
  .rni-bandeau {padding: 14px 16px 16px 24px; height: auto;}
  .rni-bandeau h1 {font-size: 1.2rem; white-space: normal;}
  .rni-bandeau p {white-space: normal;}
  [data-testid="stElementContainer"]:has(.rni-bandeau), [data-testid="stTabs"] [role="tablist"] {position: static;}
  .rni-fiche td, .rni-fiche td.c {display: block; width: auto; white-space: normal; padding-right: 0;}
  .rni-fiche td.c {padding-bottom: 0; font-size: .78rem;}
  .rni-fiche td:not(.c) {border-top: 0; padding-top: 2px;}
}
</style>""", unsafe_allow_html=True)


injecter_style()
st.markdown(f"<style>:root {{--rni-fond: {'#0e1117' if theme_sombre() else '#ffffff'};}}</style>", unsafe_allow_html=True)


LIBELLES_SENS = {"CROISSANT": "Croissant (la hausse est une amélioration)", "DECROISSANT": "Décroissant (la baisse est une amélioration)"}
LIBELLES_AGREGATION = {"SOMME": "Somme (les périodes s'additionnent)", "MOYENNE": "Moyenne de la période", "STOCK": "Stock (état en fin de période)"}
LIBELLES_CHAMP = {"definition": "définition", "formule_math": "formule", "unite": "unité", "periodicite": "périodicité", "source_officielle": "source officielle",
                  "structure_responsable": "structure responsable", "desagregation": "désagrégation", "numerateur_denominateur": "numérateur et dénominateur",
                  "sens_evolution": "sens d'évolution", "type_agregation": "agrégation dans le temps", "decalage_publication": "délai de publication",
                  "limites": "limites méthodologiques"}
LIBELLES_FUSION = {"DOUBLON_EXACT": "Doublon exact", "VARIANTE_DESAGREGEE": "Variante désagrégée"}


def nom_domaine(code):
    """« INF - INFRASTRUCTURES » : code du domaine suivi de ce qu'il veut dire (affichage seulement)."""
    return f"{code} - {LIBELLES_DOMAINE[code]}" if code in LIBELLES_DOMAINE else code


def nb(n):
    return f"{n:,}".replace(",", " ")


def badge_lien(deduit, titre=None, texte=None):
    """Badge d'un rattachement : explicite (écrit dans les sources) ou déduit (proposé par une règle, à valider)."""
    titre = titre or ("Alignement déduit par une règle, absent des sources : à valider" if deduit else "Alignement écrit dans les sources")
    return f'<span class="rni-badge {"d" if deduit else "e"}" title="{html.escape(titre)}">{html.escape(texte or ("déduit" if deduit else "explicite"))}</span>'


def html_chaine(chaine):
    """Chaîne de rattachement d'un indicateur dans un document : un maillon par ligne, du plus général au plus précis."""
    def ligne(m, rang):
        detail = "".join(f'<div class="d">{html.escape(t)}</div>' for t in (m.get("objectif"), m.get("resultat_attendu")) if t)
        return (f'<div class="m" style="margin-left:{rang * 22}px"><span class="t">{html.escape(LIBELLES_MAILLON.get(m["niveau"], m["niveau"]))}</span>'
                f'{html.escape(m["libelle"])}{detail}</div>')
    titre = html.escape(chaine["cadre"]) + (f' <span class="v">par l\'indicateur lié {html.escape(chaine["via_indicateur"])}</span>'
                                            if chaine.get("via_indicateur") else "")
    statut = chaine.get("statut")
    titre += (badge_lien(True, "Rattachement repris d'un lien proposé entre indicateurs, à valider", "lien déduit") if statut == "DEDUIT"
              else badge_lien(False, "Rattachement repris d'un lien validé entre indicateurs", "lien validé") if statut == "VALIDE"
              else badge_lien(False, "Rattachement écrit dans le document"))
    corps = "".join(ligne(m, n) for n, m in enumerate(chaine["maillons"]))
    rang = len(chaine["maillons"])
    odd = []
    for p in chaine.get("prolongements") or []:
        if p["cadre_id"] == "ODD":
            odd += [m for m in p["maillons"] if m["niveau"] == "CIBLE_ODD"]
            continue
        corps += (f'<div class="s" style="margin-left:{rang * 22}px">Contribue à : {html.escape(p["cadre"])}{badge_lien(p.get("deduit"))}</div>'
                  + "".join(ligne(m, rang + 1 + n) for n, m in enumerate(p["maillons"])))
    if odd:
        corps += (f'<div class="s" style="margin-left:{rang * 22}px">Objectifs de développement durable{badge_lien(not all(p.get("lien_ecrit", not p.get("deduit")) for p in chaine.get("prolongements") or [] if p["cadre_id"] == "ODD"), "Correspondance entre l'effet du PND et les cibles ODD écrite dans le PND (Tableau 6)" if all(p.get("lien_ecrit") for p in chaine.get("prolongements") or [] if p["cadre_id"] == "ODD") else None)}</div>'
                  + "".join(ligne(m, rang + 1) for m in odd))
    return f'<div class="rni-chaine"><div class="c">{titre}</div>{corps}</div>'


def pastille_niveau(niveau, secondaire=False, titre="Niveau de planification"):
    """Pastille HTML du niveau de planification (Loi n°034-2018/AN). secondaire : niveau porté par un autre ancrage (contour)."""
    niveau = niveau or MANQUANT
    couleur = COULEURS_NIVEAU.get(niveau, "#8a8a8a")
    style = f"background:#ffffff;color:{couleur};border:1px solid {couleur}" if secondaire else f"background:{couleur}"
    return (f'<span class="rni-niveau" style="{style}" title="{html.escape(titre)}">'
            f'{html.escape(str(niveau).replace("_", " "))}</span>')


def pastilles_niveaux(principal, niveaux_ancrages=None):
    """Un seul niveau par indicateur : le niveau de planification principal."""
    return pastille_niveau(principal)


def cartes_kpi(cartes):
    """Rangée de tuiles (libellé, valeur, détail[, ton]) en grille adaptative. Ton : "" (bleu), alerte, neutre, vert."""
    st.markdown('<div class="rni-grille">' + "".join(
        f'<div class="rni-kpi {c[3] if len(c) > 3 else ""}"><div class="l">{html.escape(c[0])}</div>'
        f'<div class="v">{html.escape(str(c[1]))}</div><div class="d">{html.escape(c[2])}&nbsp;</div></div>'
        for c in cartes) + "</div>", unsafe_allow_html=True)


def mise_en_page(fig, titre, hauteur):
    fig.update_layout(title=dict(text=titre, font=dict(size=15)), height=hauteur, margin=dict(l=10, r=10, t=50, b=10))
    return fig


# ----------------------------------------------------------------------------------------
# ACCÈS À L'API
# ----------------------------------------------------------------------------------------
class ApiIndisponible(Exception):
    pass


def api_get(chemin, params=None):
    """GET sur l'API. Retourne (code HTTP, JSON)."""
    params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    try:
        r = requests.get(API_URL + chemin, params=params, timeout=60)
    except requests.RequestException as e:
        raise ApiIndisponible(f"API injoignable sur {API_URL} ({type(e).__name__})") from e
    try:
        corps = r.json()
    except ValueError:
        corps = {"detail": r.text[:300]}
    return r.status_code, corps


def api_patch(chemin, corps):
    """PATCH sur l'API. Retourne (code HTTP, JSON)."""
    jeton = os.environ.get("RNI_JETON_ADMIN") or st.session_state.get("jeton_admin")
    try:
        r = requests.patch(API_URL + chemin, json=corps, headers={"X-Jeton-Admin": jeton} if jeton else {}, timeout=60)
    except requests.RequestException as e:
        raise ApiIndisponible(f"API injoignable sur {API_URL} ({type(e).__name__})") from e
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"detail": r.text[:300]}


@st.cache_data(ttl=DUREE_CACHE, show_spinner=False)
def charger_export_sdmx(id_unique):
    """Fichier SDMX-CSV des observations d'un indicateur (GET /sdmx/export.csv). None s'il n'a pas d'observation."""
    try:
        r = requests.get(API_URL + "/sdmx/export.csv", params={"indicateur": id_unique}, timeout=60)
    except requests.RequestException:
        return None
    return r.content if r.status_code == 200 else None


def api_ok(chemin, params=None):
    code, corps = api_get(chemin, params)
    if code != 200:
        raise ApiIndisponible(f"GET {chemin} -> HTTP {code} : {corps.get('detail', corps) if isinstance(corps, dict) else corps}")
    return corps


@st.cache_data(ttl=DUREE_CACHE, show_spinner=False)
def charger_indicateurs(domaine, niveau, mot_cle):
    lignes, decalage = [], 0
    while True:
        page = api_ok("/indicateurs", {"domaine": domaine, "niveau_planification": niveau, "mot_cle": mot_cle,
                                       "agence": AGENCE_PERIMETRE, "limite": 500, "decalage": decalage})
        lignes += page["resultats"]
        decalage += 500
        if decalage >= page["total"] or not page["resultats"]:
            return lignes


@st.cache_data(ttl=DUREE_CACHE, show_spinner=False)
def charger_audit():
    return api_ok("/gouvernance/audit")


@st.cache_data(ttl=DUREE_CACHE, show_spinner="Lecture des fiches du référentiel (une seule fois)…")
def charger_fiches(ids):
    """Fiches de tous les indicateurs, par id_unique (lectures parallèles). ids : tuple."""
    def lire(i):
        for essai in range(5):                           # 503 = API momentanément saturée : nouvel essai
            code, corps = api_get(f"/indicateurs/{i}")
            if code == 200:
                return corps
            if code != 503:
                break
            time.sleep(0.4 * (essai + 1))
        raise ApiIndisponible(f"GET /indicateurs/{i} -> HTTP {code}")

    with ThreadPoolExecutor(LECTURES_PARALLELES) as ex:
        return {f["id_unique"]: f for f in ex.map(lire, ids)}


def sdmx_vers_lignes(message):
    """Décode un message SDMX-JSON 2.0 en lignes plates (une par observation)."""
    structure = message["data"]["structures"][0]
    dims = structure["dimensions"]["series"]
    temps = structure["dimensions"]["observation"][0]["values"]
    att_series = structure["attributes"]["series"]
    att_obs = structure["attributes"]["observation"]

    def code(v):
        return v.get("id", v.get("value"))

    lignes = []
    for cle, serie in message["data"]["dataSets"][0]["series"].items():
        base = {}
        for dim, idx in zip(dims, cle.split(":")):
            v = dim["values"][int(idx)]
            base[dim["id"]] = code(v)
            base[dim["id"] + "_LIB"] = v.get("name") or code(v)
        for att, idx in zip(att_series, serie.get("attributes", [])):
            base[att["id"]] = None if idx is None else (code(att["values"][idx]) if "values" in att else idx)
        for idx_t, obs in serie["observations"].items():
            ligne = dict(base, TIME_PERIOD=temps[int(idx_t)]["id"], OBS_VALUE=obs[0])
            for att, v in zip(att_obs, obs[1:]):
                ligne[att["id"]] = code(att["values"][v]) if ("values" in att and v is not None) else v
            lignes.append(ligne)
    return lignes


@st.cache_data(ttl=DUREE_CACHE, show_spinner=False)
def charger_observations(id_unique):
    code, corps = api_get(f"/sdmx/data/{id_unique}")
    if code == 404:
        return []
    if code != 200:
        raise ApiIndisponible(f"GET /sdmx/data/{id_unique} -> HTTP {code}")
    if corps.get("serie_heritee_de"):                    # série d'un indicateur lié : déjà tracée sous son propre identifiant
        return []
    return sdmx_vers_lignes(corps)


# ----------------------------------------------------------------------------------------
# ASSISTANT : liaison avec 03_agent_gouvernemental.py
# ----------------------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def charger_agent():
    """Importe 03_agent_gouvernemental.py. Retourne (module, message d'erreur)."""
    if not FICHIER_AGENT.exists():
        return None, f"{FICHIER_AGENT.name} {MANQUANT} dans {FICHIER_AGENT.parent}"
    try:
        spec = importlib.util.spec_from_file_location("agent_gouvernemental", FICHIER_AGENT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as e:
        return None, f"import de {FICHIER_AGENT.name} impossible : {type(e).__name__} : {e}"
    if not callable(getattr(module, "repondre", None)):
        return None, f"fonction repondre() {MANQUANT} dans {FICHIER_AGENT.name}"
    return module, None


def appel_avec_donnees(appel):
    """Vrai si l'appel du journal est un HTTP 200 ayant retourné des données."""
    return appel.get("statut") == 200 and appel.get("donnees", True) is not False


def interroger_agent(agent, question, historique, audit_autonome=False):
    """Retourne {"reponse", "commentaire", "note", "donnees_officielles", "appels", "controle", "bloque", "motif", "mots_cles"}.

    Coupe-circuit du tableau de bord (indépendant de celui du 03) : si le journal ne contient aucun
    appel HTTP 200 ayant retourné des données, tout est remplacé par MESSAGE_AUCUNE_DONNEE.
    """
    vide = {"commentaire": None, "note": None, "donnees_officielles": [], "mots_cles": []}
    try:
        if audit_autonome and callable(getattr(agent, "audit_autonome", None)):
            resultat = agent.audit_autonome(commentaire=AFFICHER_COMMENTAIRE_MODELE)
        else:
            resultat = agent.repondre(question, historique, commentaire=AFFICHER_COMMENTAIRE_MODELE)
    except Exception as e:
        return dict(vide, reponse=f"Erreur de l'agent : {type(e).__name__} : {e}", appels=[], controle={}, bloque=True, motif="ERREUR")
    if not isinstance(resultat, dict):
        resultat = {"reponse": resultat}
    r = {"reponse": str(resultat.get("reponse", MANQUANT)), "appels": list(resultat.get("appels") or []),
         "controle": dict(resultat.get("controle") or {}), "bloque": bool(resultat.get("bloque")),
         "motif": resultat.get("motif"), "mots_cles": list(resultat.get("mots_cles") or []),
         "donnees_officielles": list(resultat.get("donnees_officielles") or []), "note": resultat.get("note"),
         "commentaire": resultat.get("commentaire", resultat.get("reponse")) if "donnees_officielles" in resultat
                        else str(resultat.get("reponse", MANQUANT))}
    if not AFFICHER_COMMENTAIRE_MODELE:                  # commentaire masqué : ni texte ni note du modèle
        r.update(commentaire=None, note=None)
    if r["bloque"]:
        r.update(commentaire=None, donnees_officielles=[])
    if r["motif"] not in ("ERREUR", "MODELE_INDISPONIBLE") and not any(appel_avec_donnees(a) for a in r["appels"]):
        r.update(vide, reponse=MESSAGE_AUCUNE_DONNEE, bloque=True, motif="AUCUNE_DONNEE")
    return r


# ----------------------------------------------------------------------------------------
# EN-TÊTE, FILTRES, DONNÉES
# ----------------------------------------------------------------------------------------
st.markdown(f'<div class="rni-bandeau"><div><h1>{html.escape(TITRE)}</h1><p>{html.escape(SOUS_TITRE)}</p></div>'
            '<div class="rni-norme"><span>Modèle d\'information SDMX</span><span>Loi n°034-2018/AN</span>'
            '<span>Correspondance ODD</span></div></div>', unsafe_allow_html=True)

try:
    audit = charger_audit()
    tous = charger_indicateurs(None, None, None)
except ApiIndisponible as e:
    st.error(f"{e}. Lancer d'abord : python 02_api_referentiel.py")
    st.stop()

domaines = [d["domaine"] for d in audit["metadonnees_manquantes"]]
ECRANS = ["Tableau de bord", "Validation des rapprochements", "Validation du dédoublonnage"]
with st.sidebar:
    st.header("Filtres")
    choix_domaine = st.selectbox("Domaine", ["Tous"] + domaines, format_func=nom_domaine,
                                 help="Code du domaine (3e segment de l'identifiant) et ce qu'il veut dire.")
    choix_niveau = st.selectbox("Niveau de planification", list(NIVEAUX), help="Loi n°034-2018/AN, art. 4, 5, 17 et 61.")
    mot_cle = st.text_input("Recherche par mot-clé", placeholder="ex. fibre optique", help="Recherche dans le libellé, sans casse ni accents.").strip()
    st.divider()
    st.header("Affichage")
    vue = st.radio("Écran affiché", ECRANS, label_visibility="collapsed",
                   help="Les deux écrans de validation enregistrent les décisions de l'administrateur du référentiel.")
    st.divider()
    if st.button("Recharger les données"):
        st.cache_data.clear()
        st.rerun()
    st.markdown(f'<a href="{API_URL}/sdmx/export.csv" style="font-size:.85rem">Export complet du référentiel (SDMX-CSV)</a>', unsafe_allow_html=True)

try:
    indicateurs = charger_indicateurs(None if choix_domaine == "Tous" else choix_domaine, NIVEAUX[choix_niveau], mot_cle or None)
    fiches = charger_fiches(tuple(i["id_unique"] for i in tous))
except ApiIndisponible as e:
    st.error(str(e))
    st.stop()

ids_filtres = {i["id_unique"] for i in indicateurs}
libelles = {i["id_unique"]: i["libelle"] for i in tous}
internationaux = {i["id_unique"]: i for i in tous if i.get("indicateur_international")}     # indicateurs à correspondance internationale
niveaux = {i["id_unique"]: i.get("niveau_planification") or MANQUANT for i in tous}
niveaux_ancrages = {i["id_unique"]: i.get("niveaux_planification") or [] for i in tous}     # tous les niveaux, par ancrage


def tous_niveaux(k):
    """Niveau de planification affiché : un seul par indicateur."""
    return str(niveaux.get(k, MANQUANT)).replace("_", " ")


avec_obs = {i["id_unique"] for i in tous if i["nb_observations"] > 0}
alertes = [a for a in audit["alertes"] if a["id_unique"] in ids_filtres]
palette = SERIES_SOMBRE if theme_sombre() else SERIES_CLAIR

# ----------------------------------------------------------------------------------------
# FICHE D'UN INDICATEUR : en-tête, lignes, export
# ----------------------------------------------------------------------------------------
def libelle_affiche(k, repli=""):
    """Dénomination affichée : celle de la fiche internationale quand l'indicateur en a une, sinon le libellé national."""
    return (internationaux.get(k) or {}).get("libelle_international") or libelles.get(k) or repli


def entete_indicateur(k, repli=""):
    """En-tête commun aux onglets : Code, Niveau Planification, Libellé (une ligne chacun)."""
    national = libelles.get(k) or repli
    affiche = libelle_affiche(k, repli)
    lignes = [("Code", f'<span class="rni-id">{html.escape(k)}</span>'),
              ("Niveau Planification", pastilles_niveaux(niveaux.get(k), niveaux_ancrages.get(k))),
              ("Libellé", f"<strong>{html.escape(str(affiche).strip())}</strong>")]
    if affiche != national and national:
        lignes.append(("Libellé national", f'<span class="n">{html.escape(str(national).strip())}</span>'))
    return '<div class="rni-entete">' + "".join(f'<div><span class="k">{c}</span>: {v}</div>' for c, v in lignes) + "</div>"


def sections_de_fiche(fiche):
    """Fiche d'identité : les champs du référentiel, présentés comme les fiches de métadonnées de la Division de statistique
    de l'ONU (rubriques numérotées, nom du champ entre parenthèses). Seule la présentation est reprise, pas les rubriques de l'ONU.
    Retour : [(titre, [(rubrique, champ du référentiel, valeur HTML)])]. Un champ absent des sources vaut [MANQUANT].
    Un indicateur qui a une fiche internationale en reprend la définition, la formule et l'unité."""
    def cellule(meta, base=None):
        valeur, statut = meta["valeur"], meta.get("statut")
        texte = (f'<span class="rni-manquant">{MANQUANT}</span>' if valeur == MANQUANT else html.escape(str(valeur)))
        if statut and statut not in ("MANQUANT", "SOURCE_DIRECTE"):
            texte += f'<span class="rni-pastille">{html.escape(statut)}</span>'
        src = meta.get("source")
        if src and src.get("document_id"):
            texte += f'<br><span style="opacity:.65;font-size:.8rem">{html.escape(src["document_id"])} — {html.escape(src.get("localisation") or "")}</span>'
        if base:
            texte += f'<br><span style="opacity:.65;font-size:.8rem">{html.escape(base)}</span>'
        return texte

    petit = lambda t: f'<br><span style="opacity:.65;font-size:.8rem">{html.escape(t)}</span>'
    inter = fiche.get("fiche_internationale") or {}
    ref_inter = (f"{inter.get('referentiel')} {inter.get('code')}" + (f", métadonnées du {inter['metadonnees_maj']}" if inter.get("metadonnees_maj") else "")) if inter else ""

    def champ_inter(cle, nationale, mention=""):
        if inter.get(cle):
            return cellule({"valeur": inter[cle], "statut": "INTERNATIONAL"}, ref_inter + mention)
        return cellule(nationale)

    methodo = fiche.get("fiche_methodologique") or {}
    def champ(c, libelles=None):
        if c not in methodo:
            return cellule({"valeur": MANQUANT})
        meta = dict(methodo[c])
        if libelles and meta["valeur"] in libelles:
            meta["valeur"] = libelles[meta["valeur"]]
        return cellule(meta, meta.get("base"))

    # 1. Identification
    par_niveau = fiche.get("niveaux_planification") or []
    propose = fiche.get("niveau_resultat_propose")
    libelle = f"<strong>{html.escape(libelle_affiche(fiche['id_unique'], fiche['libelle']))}</strong>"
    if inter:
        libelle += petit(f"Libellé national : {fiche['libelle']}")
    section1 = [
        ("1.a. Code", "id_unique", f'<span class="rni-id">{html.escape(fiche["id_unique"])}</span>'),
        ("1.b. Libellé", "libelle", libelle),
        ("1.c. Type d'indicateur", "niveau_resultat", html.escape(fiche["niveau_resultat"])
         + (petit(f"Type proposé : {propose['valeur']}. {propose.get('base') or ''}") if propose else "")),
        ("1.d. Domaine", "domaine", html.escape(f"{nom_domaine(fiche['domaine'])} · agence {fiche['agence']}")),
        ("1.e. Niveau de planification (Loi n°034-2018/AN)", "niveau_planification",
         cellule({"valeur": str(fiche["niveau_planification"]["valeur"]).replace("_", " ")})),
    ]

    # 2. Définition et méthode de calcul
    if not methodo:
        rapport = cellule({"valeur": MANQUANT})
    elif methodo["numerateur"]["statut"] == "NON_APPLICABLE":
        rapport = cellule({"valeur": "Sans objet", "statut": None}, methodo["numerateur"].get("base"))
    else:
        rapport = "Numérateur : " + champ("numerateur") + "<br>Dénominateur : " + champ("denominateur")
    unite = (cellule({"valeur": inter["unit_measure"] + (f" ({inter['unite_libelle']})" if inter.get("unite_libelle") else ""), "statut": "INTERNATIONAL"}, ref_inter)
             if inter.get("unit_measure") else cellule(fiche["unit_measure"]))
    section2 = [
        ("2.a. Définition", "definition", champ_inter("definition", fiche["definition"], " ; traduction non officielle")),
        ("2.b. Formule de calcul", "formule_math", champ_inter("formule_math", fiche["formule_math"], " ; traduction non officielle")),
        ("2.c. Numérateur et dénominateur", "numerateur, denominateur", rapport),
        ("2.d. Unité de mesure", "unit_measure", unite),
        ("2.e. Sens d'évolution", "sens_evolution", champ("sens_evolution", LIBELLES_SENS)),
        ("2.f. Agrégation dans le temps", "type_agregation", champ("type_agregation", LIBELLES_AGREGATION)),
    ]

    # 3. Source et collecte
    rc = fiche.get("responsable_collecte") or {}
    if rc.get("statut") and rc["statut"] != "MANQUANT":
        nom = rc.get("libelle") if rc.get("libelle") not in (None, MANQUANT) else None
        collecte = cellule({"valeur": (rc.get("organisation") or rc.get("texte")) + (f" — {nom}" if nom else ""), "statut": rc["statut"]},
                           f"Mention de la source : {rc.get('texte')}")
    else:
        collecte = cellule({"valeur": MANQUANT})
    section3 = [
        ("3.a. Périodicité", "freq", cellule(fiche["freq"], fiche["freq"].get("base"))),
        ("3.b. Source officielle", "source_officielle", cellule(fiche["source_officielle"])),
        ("3.c. Structure responsable", "structure_responsable", cellule({"valeur": fiche["structure_responsable"]})),
        ("3.d. Responsable de collecte", "responsable_collecte", collecte),
        ("3.e. Délai de publication", "decalage_publication", champ("decalage_publication")),
    ]

    # 4. Qualité
    completude = fiche.get("completude") or {}
    section4 = [("4.a. Limites méthodologiques", "limites", champ("limites"))]
    if completude.get("score") is not None:
        section4.append(("4.b. Complétude de la fiche", "completude", f'{completude["score"]:.0f} %'.replace(".", ",")
                         + (petit("À compléter : " + ", ".join(LIBELLES_CHAMP.get(c, c) for c in completude["champs_manquants"]))
                            if completude.get("champs_manquants") else "")))

    # 5. Correspondances
    odd = fiche.get("correspondance_odd") or []
    codes = sorted({(o.get("indicateur_odd") or o["cible_odd"]) + ("" if o["statut"] == "SOURCE_DIRECTE" else " (déduit)") for o in odd})
    section5 = [("5.a. Correspondance ODD", "correspondance_odd",
                 (html.escape(", ".join(codes)) + petit("Cibles des ODD associées aux effets du PND (Tableau 6 du PND)")) if codes
                 else '<span style="opacity:.7">Aucune dans les sources</span>')]
    if inter:
        deduit = inter.get("statut_correspondance") != "SOURCE_DIRECTE"
        section5.append(("5.b. Référence internationale", "fiche_internationale",
                         html.escape(f"{inter['referentiel']} {inter['code']}" + (f" (cible {inter['cible']})" if inter.get("cible") else "")
                                     + (f" · catégorie {inter['categorie']}" if inter.get("categorie") else ""))
                         + badge_lien(deduit, "Correspondance proposée par rapprochement des libellés : à valider" if deduit else "Correspondance écrite dans les sources")
                         + (petit(f"Dénomination d'origine : {inter['libelle_original']}") if inter.get("libelle_original") else "")
                         + (petit(f"Suivi mondial : {inter['organisme_responsable']}") if inter.get("organisme_responsable") else "")
                         + (f'<br><a href="{html.escape(inter["source_url"])}">{html.escape(inter["source_url"])}</a>' if inter.get("source_url") else "")))
    regroupes = fiche.get("identifiants_fusionnes") or []
    if regroupes:                                        # anciens identifiants fondus dans cet indicateur (dédoublonnage)
        section5.append((f"5.{'c' if inter else 'b'}. Identifiants regroupés", "identifiants_fusionnes", html.escape(", ".join(f["id_unique"] for f in regroupes))
                         + petit(f"{len(regroupes)} ancien(s) identifiant(s) du même concept, réunis sous cet indicateur")))

    return [("1. Identification", section1), ("2. Définition et méthode de calcul", section2), ("3. Source et collecte", section3),
            ("4. Qualité", section4), ("5. Correspondances", section5)]


def html_fiche(k, fiche):
    """Fiche affichée : en-tête Code / Niveau Planification / Libellé, puis les champs du référentiel par rubrique."""
    corps = ""
    for titre, rubriques in sections_de_fiche(fiche):
        corps += f'<tr class="s"><td colspan="2">{html.escape(titre)}</td></tr>'
        for rubrique, code, valeur in rubriques:
            corps += f'<tr><td class="c">{html.escape(rubrique)}<br><span class="x">({code})</span></td><td>{valeur}</td></tr>'
    return f'<div class="rni-fiche">{entete_indicateur(k)}<table>{corps}</table></div>'


def texte_brut(h):
    """Valeur HTML d'une ligne de fiche -> texte pour l'export (pastilles et badges entre crochets)."""
    h = re.sub(r'<span class="rni-(?:pastille|badge)[^>]*>(.*?)</span>', r" [\1]", h)
    h = re.sub(r"<br\s*/?>", "\n", h)
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def chaine_en_lignes(chaine):
    """Chaîne de rattachement -> (titre, [(retrait, étiquette, texte)]) pour l'export."""
    statut = {"DEDUIT": "lien déduit", "VALIDE": "lien validé"}.get(chaine.get("statut"), "explicite")
    titre = chaine["cadre"] + (f" (par l'indicateur lié {chaine['via_indicateur']})" if chaine.get("via_indicateur") else "") + f" [{statut}]"
    lignes = []
    def ajouter(m, rang):
        detail = " ; ".join(t for t in (m.get("objectif"), m.get("resultat_attendu")) if t)
        lignes.append((rang, LIBELLES_MAILLON.get(m["niveau"], m["niveau"]), m["libelle"] + (f" ({detail})" if detail else "")))
    for n, m in enumerate(chaine["maillons"]):
        ajouter(m, n)
    rang = len(chaine["maillons"])
    for pr in chaine.get("prolongements") or []:
        if pr["cadre_id"] == "ODD":
            for m in pr["maillons"]:
                if m["niveau"] == "CIBLE_ODD":
                    ajouter(m, rang + 1)
            continue
        lignes.append((rang, "Contribue à", pr["cadre"] + (" [déduit]" if pr.get("deduit") else " [explicite]")))
        for n, m in enumerate(pr["maillons"]):
            ajouter(m, rang + 1 + n)
    return titre, lignes


FORMATS_EXPORT = {"Word (.docx)": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                  "PDF": ("pdf", "application/pdf")}


@st.cache_data(ttl=DUREE_CACHE, show_spinner=False)
def document_fiche(k, avec_chaine, extension):
    """Fiche de l'indicateur k en Word ou en PDF (octets), avec ou sans la chaîne de rattachement."""
    fiche = fiches[k]
    entete = [("Code", k), ("Niveau Planification", str(niveaux.get(k) or MANQUANT).replace("_", " ")), ("Libellé", libelle_affiche(k, fiche["libelle"]))]
    if entete[-1][1] != fiche["libelle"]:
        entete.append(("Libellé national", fiche["libelle"]))
    sections = [(titre, [(f"{r} ({c})", texte_brut(v)) for r, c, v in rubriques]) for titre, rubriques in sections_de_fiche(fiche)]
    chaines = [chaine_en_lignes(c) for c in fiche.get("chaine_rattachement") or []] if avec_chaine else []
    maj = f"Dernière mise à jour : {str(fiche.get('date_maj') or MANQUANT)[:10]}"
    pied = f"{TITRE} · {AGENCE_PERIMETRE or ''} · fiche exportée le {date.today():%d/%m/%Y} · présentation reprise des fiches de métadonnées de l'ONU (Division de statistique)"
    tampon = io.BytesIO()
    if extension == "docx":
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor
        doc = Document()
        for section in doc.sections:
            section.left_margin = section.right_margin = Cm(2.2)
        doc.styles["Normal"].font.size = Pt(10.5)
        par = doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        par.add_run(maj).font.size = Pt(9)
        titre_doc = doc.add_paragraph()
        titre_doc.add_run("Métadonnées de l'indicateur").bold = True
        titre_doc.runs[0].font.size = Pt(16)
        for c, v in entete:
            par = doc.add_paragraph()
            par.paragraph_format.space_after = Pt(2)
            par.add_run(f"{c} : ").font.color.rgb = RGBColor(0x55, 0x55, 0x55)
            par.add_run(v).bold = True
        def bloc_texte(v):
            for n, t in enumerate(v.split("\n")):
                par = doc.add_paragraph()
                par.paragraph_format.space_after = Pt(3)
                par.add_run(t)
        for titre, rubriques in sections:
            par = doc.add_paragraph()
            par.paragraph_format.space_before, par.paragraph_format.space_after = Pt(12), Pt(3)
            passe = par.add_run(titre)
            passe.bold, passe.font.size, passe.font.color.rgb = True, Pt(12.5), RGBColor(0x0E, 0x2A, 0x47)
            for rubrique, v in rubriques:
                if rubrique:
                    par = doc.add_paragraph()
                    par.paragraph_format.space_before, par.paragraph_format.space_after = Pt(6), Pt(1)
                    par.add_run(rubrique).bold = True
                bloc_texte(v)
        if avec_chaine:
            par = doc.add_paragraph()
            par.paragraph_format.space_before = Pt(12)
            passe = par.add_run("Chaîne de rattachement")
            passe.bold, passe.font.size, passe.font.color.rgb = True, Pt(12.5), RGBColor(0x0E, 0x2A, 0x47)
            if not chaines:
                doc.add_paragraph("Aucune : l'indicateur n'est rattaché à aucun cadre de planification.")
            for titre, maillons in chaines:
                doc.add_paragraph().add_run(titre).bold = True
                for rang, etiquette, texte in maillons:
                    par = doc.add_paragraph()
                    par.paragraph_format.left_indent, par.paragraph_format.space_after = Cm(0.6 * rang), Pt(2)
                    par.add_run(etiquette.upper() + "  ").font.size = Pt(7.5)
                    par.add_run(texte)
        doc.add_paragraph().add_run(pied).font.size = Pt(8)
        doc.save(tampon)
    else:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import cm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
        styles = getSampleStyleSheet()
        normal = ParagraphStyle("n", parent=styles["Normal"], fontSize=10, leading=13.5, spaceAfter=3)
        petit = ParagraphStyle("p", parent=normal, fontSize=7.5, leading=10, textColor=colors.HexColor("#666666"))
        st_section = ParagraphStyle("s", parent=normal, fontName="Helvetica-Bold", fontSize=12.5, leading=16, spaceBefore=12, spaceAfter=3,
                                    textColor=colors.HexColor("#0e2a47"))
        st_rubrique = ParagraphStyle("r", parent=normal, fontName="Helvetica-Bold", spaceBefore=6, spaceAfter=1, keepWithNext=True)
        def propre(t):                                    # polices standard du PDF : caractères hors Latin-1 remplacés
            t = str(t).replace("’", "'").replace("≥", ">=").replace("≤", "<=").replace("…", "...").replace("–", "-").replace("—", "-").replace("œ", "oe")
            return html.escape(t.encode("cp1252", "replace").decode("cp1252"))
        def par(t, style=normal):
            return Paragraph(propre(t).replace("\n", "<br/>"), style)
        flux = [par(maj, ParagraphStyle("d", parent=petit, alignment=TA_RIGHT, fontSize=8.5)),
                Paragraph("Métadonnées de l'indicateur", ParagraphStyle("t", parent=normal, fontName="Helvetica-Bold", fontSize=16, leading=20, spaceAfter=6))]
        flux += [Paragraph(f'<font color="#555555">{propre(c)} :</font> <b>{propre(v)}</b>', ParagraphStyle("e", parent=normal, fontSize=10.5, leading=15, spaceAfter=0))
                 for c, v in entete]
        for titre, rubriques in sections:
            flux.append(par(titre, st_section))
            for rubrique, v in rubriques:
                if rubrique:
                    flux.append(par(rubrique, st_rubrique))
                flux += [par(t) for t in v.split("\n")]
        if avec_chaine:
            flux.append(par("Chaîne de rattachement", st_section))
            if not chaines:
                flux.append(par("Aucune : l'indicateur n'est rattaché à aucun cadre de planification."))
            for titre, maillons in chaines:
                flux.append(par(titre, ParagraphStyle("c", parent=normal, fontName="Helvetica-Bold", spaceBefore=6, spaceAfter=2)))
                for rang, etiquette, texte in maillons:
                    flux.append(Paragraph(f'<font size="7" color="#555555">{propre(etiquette.upper())}</font>&nbsp;&nbsp;' + propre(texte),
                                          ParagraphStyle(f"m{rang}", parent=normal, leftIndent=14 * rang, spaceAfter=2)))
        flux += [Spacer(1, 12), par(pied, petit)]
        SimpleDocTemplate(tampon, pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm, topMargin=1.8 * cm, bottomMargin=1.8 * cm,
                          title=f"Fiche {k}").build(flux)
    return tampon.getvalue()


def pdf_disponible():
    return importlib.util.find_spec("reportlab") is not None


def export_fiche(k, cle, observations=None):
    """Cadre « Téléchargements » de l'indicateur k : format et contenu de la fiche à gauche, boutons alignés à droite.
    observations : contenu SDMX-CSV des observations (bouton affiché seulement s'il y en a)."""
    formats = [f for f in FORMATS_EXPORT if f != "PDF" or pdf_disponible()]
    with st.container(border=True):
        st.markdown('<div class="rni-export">Téléchargements</div>', unsafe_allow_html=True)
        c1, c2, c3, c4 = st.columns([1.2, 1.9, 1.6, 1.9], vertical_alignment="bottom")
        choix_format = c1.selectbox("Format de la fiche", formats, key=f"{cle}_format",
                                    help=None if pdf_disponible() else "Pour le format PDF : pip install reportlab")
        avec_chaine = c2.checkbox("Avec la chaîne de rattachement", value=True, key=f"{cle}_chaine",
                                  help="Cochée : la fiche contient la chaîne de rattachement (programme, action, activité, effet du PND, cibles ODD). "
                                       "Décochée : la fiche seule.")
        extension, mime = FORMATS_EXPORT[choix_format]
        large(c3.download_button, "Fiche de l'indicateur", document_fiche(k, avec_chaine, extension),
              file_name=f"fiche_{k}{'_avec_chaine' if avec_chaine else ''}.{extension}", mime=mime, key=f"{cle}_bouton", type="primary",
              help="Champs du référentiel, présentés comme les fiches de métadonnées de la Division de statistique de l'ONU.")
        if observations:
            large(c4.download_button, "Observations (SDMX-CSV)", observations, file_name=f"sdmx_{k}.csv", mime="text/csv", key=f"{cle}_sdmx",
                  help="Format d'échange SDMX-CSV : une ligne par observation, dimensions et attributs en colonnes.")


def etiqueter_fins(fig, fins, hauteur):
    """Nom de chaque courbe écrit à droite de son dernier point, dans sa couleur, sans chevauchement : les étiquettes trop
    proches sont écartées verticalement. Remplace la légende. fins : [(x, y, nom, couleur)]."""
    if not fins:
        return
    noms = [f[2] for f in fins]
    prefixe = os.path.commonprefix([n.split(" · ")[0] + " · " for n in noms]) if len(noms) > 1 and all(" · " in n for n in noms) else ""
    haut = max(max(float(v) for t in fig.data for v in t.y if v is not None), 0)
    pas = (haut or 1) * 1.08 * 19 / max(hauteur - 110, 100)          # 19 pixels entre deux étiquettes
    groupes = []                                         # étiquettes trop proches : réparties autour de leur hauteur moyenne
    for f in sorted(fins, key=lambda f: f[1]):
        groupes.append([f])
        while len(groupes) > 1:
            bas, dessus = groupes[-2], groupes[-1]
            centre = lambda g: max(sum(x[1] for x in g) / len(g), (len(g) - 1) * pas / 2)
            if centre(dessus) - (len(dessus) - 1) * pas / 2 - (centre(bas) + (len(bas) - 1) * pas / 2) >= pas:
                break
            groupes[-2:] = [bas + dessus]
    places = []
    for g in groupes:
        depart = max(sum(x[1] for x in g) / len(g), (len(g) - 1) * pas / 2) - (len(g) - 1) * pas / 2
        places += [(x, y, depart + n * pas, nom[len(prefixe):] or nom, couleur) for n, (x, y, nom, couleur) in enumerate(g)]
    tous_x = [f[0] for f in fins]                         # les étiquettes s'alignent sur la dernière période observée
    droite = max(tous_x) if all(isinstance(v, (int, float)) for v in tous_x) else sorted(str(v) for v in tous_x)[-1]
    for x, y, cible, nom, couleur in places:             # étiquette à droite du graphique, reliée au dernier point par un trait fin
        fig.add_annotation(x=x, y=y, xref="x", yref="y", ax=droite, ay=cible, axref="x", ayref="y", text="&nbsp;&nbsp;" + html.escape(nom[:34]),
                           showarrow=True, arrowhead=0, arrowwidth=1, arrowcolor=couleur, standoff=6, opacity=0.95, xanchor="left",
                           font=dict(size=12, color=couleur))
    fig.update_layout(showlegend=False)
    fig.update_yaxes(range=[0, max(haut * 1.08, places[-1][2] + pas)])
    if prefixe:
        fig.add_annotation(x=0, y=1.0, xref="paper", yref="paper", yshift=14, xanchor="left", showarrow=False,
                           text=html.escape(prefixe.rstrip(" ·")), font=dict(size=11, color="#7f7f7f"))


def fmt_valeur(v):
    """Valeur d'une cellule : nombre avec séparateur de milliers, [MANQUANT] atténué, vide si absent."""
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return html.escape(f"{v:,.10g}".replace(",", " ").replace(".", ","))
    if str(v) == MANQUANT:
        return f'<span class="m">{MANQUANT}</span>'
    return html.escape(str(v))


def table_html(entetes, lignes, colonnes_texte=()):
    """Tableau HTML défilant (colonnes numériques alignées à droite)."""
    corps = "".join("<tr>" + "".join(
        f'<td class="g">{c}</td>' if n in colonnes_texte else f"<td>{c}</td>" for n, c in enumerate(l)) + "</tr>" for l in lignes)
    st.markdown('<div class="rni-table-cadre"><table class="rni-table"><thead><tr>'
                + "".join(f'<th class="g">{html.escape(e)}</th>' if n in colonnes_texte else f"<th>{html.escape(e)}</th>"
                          for n, e in enumerate(entetes))
                + f"</tr></thead><tbody>{corps}</tbody></table></div>", unsafe_allow_html=True)


def appliquer_decisions():
    """Rejoue le rapprochement (05) puis recharge la base (01), comme python lancer.py --rapprocher --charger."""
    dossier = Path(__file__).resolve().parent
    for script in ("05_reconciliation_semantique.py", "01_charger_postgres.py"):
        r = subprocess.run([sys.executable, str(dossier / script)], cwd=dossier, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return False, f"{script} a échoué : " + " ".join((r.stdout + r.stderr).strip().splitlines()[-3:])
    st.cache_data.clear()
    return True, "Décisions appliquées : rapprochement rejoué et base rechargée."


def bouton_appliquer(cle):
    """Bouton commun aux deux écrans de validation."""
    if st.button("Appliquer les décisions au référentiel", key=cle,
                 help="Rejoue le rapprochement puis recharge la base (moins d'une minute). Équivaut à : python lancer.py --rapprocher --charger"):
        with st.spinner("Rapprochement et rechargement de la base en cours…"):
            reussi, message = appliquer_decisions()
        st.session_state["retour_lien"] = ("ok" if reussi else "erreur", message)
        st.rerun()


# ----------------------------------------------------------------------------------------
# ÉCRANS DE VALIDATION (choisis dans la colonne de gauche) : RAPPROCHEMENTS, PUIS DÉDOUBLONNAGE
# ----------------------------------------------------------------------------------------
LIBELLES_RELATION = {"IDENTIQUE": "même grandeur", "PROCHE": "grandeur voisine"}


def decider_lien(lien, decision, observation=""):
    """Envoie la décision à l'API et garde le compte rendu pour l'affichage suivant."""
    code, corps = api_patch("/gouvernance/liens", {"indicateur_id": lien["indicateur_id"], "indicateur_lie_id": lien["indicateur_lie_id"],
                                                   "decision": decision, "observation": observation or None})
    if code == 200:
        verbe = {"VALIDE": "validé", "REJETE": "rejeté", "A_REVOIR": "remis à l'étude"}[decision]
        st.session_state["retour_lien"] = ("ok", f"Lien {lien['indicateur_id']} / {lien['indicateur_lie_id']} {verbe}.")
        st.session_state["donnees_perimees"] = True          # les fiches portent le statut des liens : relues au retour au tableau de bord
    else:
        detail = corps.get("detail", corps) if isinstance(corps, dict) else corps
        st.session_state["retour_lien"] = ("erreur", f"Décision non enregistrée : {detail}")
    st.rerun()


if vue == ECRANS[1]:
    try:
        etat_liens = api_ok("/gouvernance/liens")
    except ApiIndisponible as e:
        etat_liens = None
        st.error(str(e))
    if etat_liens is not None:
        retour = st.session_state.pop("retour_lien", None)
        if retour:
            (st.success if retour[0] == "ok" else st.error)(retour[1])
        liens = etat_liens["liens"]
        a_trancher = [l for l in liens if l["statut"] == "DEDUIT"]
        decides = [l for l in liens if l["statut"] != "DEDUIT" and l["modifiable"]]
        pilote = [l for l in liens if not l["modifiable"]]
        cartes_kpi([
            ("Liens à trancher", nb(len(a_trancher)), "proposés par le rapprochement", "alerte" if a_trancher else "vert"),
            ("Liens validés", nb(sum(1 for l in liens if l["statut"] == "VALIDE")), f"dont {len(pilote)} validés lors du pilote", "vert"),
            ("Liens rejetés", nb(sum(1 for l in liens if l["statut"] == "REJETE")), "retirés de la base", "neutre"),
        ])
        st.caption("Un lien rattache un indicateur de plan à la série statistique qui le mesure. Chaque décision est enregistrée dans la base "
                   f"et dans le fichier {etat_liens['fichier_decisions'] or 'reconciliation_decisions.csv'}. Les rattachements hérités par la série "
                   "suivent quand les décisions sont appliquées.")
        bouton_appliquer("appliquer_liens")
        if etat_liens["ecriture_protegee"] and not os.environ.get("RNI_JETON_ADMIN"):
            st.text_input("Jeton d'administration", type="password", key="jeton_admin",
                          help="Valeur de RNI_JETON_ADMIN dans le fichier .env de l'API.")

        st.markdown('<div class="rni-surtitre">Liens à trancher, du plus sûr au moins sûr</div>', unsafe_allow_html=True)
        if not a_trancher:
            st.info("Tous les liens proposés ont reçu une décision.")
        for n, l in enumerate(a_trancher):
            unites = (f"unité {l['unite']}" if l["unite"] == l["unite_liee"] else f"unités différentes : {l['unite']} et {l['unite_liee']}")
            st.markdown(
                f'<div class="rni-lien"><span class="rni-id">{html.escape(l["indicateur_id"])}</span> {html.escape(l["libelle"])}'
                f'<br><span class="rni-id">{html.escape(l["indicateur_lie_id"])}</span> {html.escape(l["libelle_lie"])}'
                f'<div class="q">Similarité {fmt_valeur(round(l["score"], 2)) if l["score"] is not None else MANQUANT} · '
                f'{html.escape(LIBELLES_RELATION.get(l["relation"], l["relation"]))} · {html.escape(unites)}'
                + (f' · termes communs : {html.escape(", ".join(m.replace("_", " ").lower() for m in l["mots_cles"]))}' if l["mots_cles"] else "")
                + "</div></div>", unsafe_allow_html=True)
            c1, c2, c3 = st.columns([5, 1, 1])
            observation = c1.text_input("Observation", key=f"obs_lien_{n}", label_visibility="collapsed", placeholder="Observation (facultative)")
            if large(c2.button, "Valider", key=f"valider_{n}", type="primary"):
                decider_lien(l, "VALIDE", observation)
            if large(c3.button, "Rejeter", key=f"rejeter_{n}"):
                decider_lien(l, "REJETE", observation)

        if decides:
            st.markdown('<div class="rni-surtitre">Décisions prises</div>', unsafe_allow_html=True)
            table_html(["Indicateur de plan", "Série statistique", "Décision", "Similarité", "Observation"],
                       [[f'<span class="rni-id">{html.escape(l["indicateur_id"])}</span> {html.escape(l["libelle"])}',
                         f'<span class="rni-id">{html.escape(l["indicateur_lie_id"])}</span> {html.escape(l["libelle_lie"])}',
                         f'<span class="rni-badge {"e" if l["statut"] == "VALIDE" else "r"}">{"validé" if l["statut"] == "VALIDE" else "rejeté"}</span>',
                         fmt_valeur(round(l["score"], 2)) if l["score"] is not None else "", html.escape(l.get("observation") or "")]
                        for l in decides], colonnes_texte=(0, 1, 2, 4))
            c1, c2 = st.columns([5, 1])
            choix_retour = c1.selectbox("Décision à annuler", range(len(decides)), label_visibility="collapsed",
                                        format_func=lambda k: f"{decides[k]['indicateur_id']} / {decides[k]['indicateur_lie_id']}")
            if large(c2.button, "Remettre à l'étude", key="revoir_lien"):
                decider_lien(decides[choix_retour], "A_REVOIR")
        if pilote:
            with st.expander(f"Liens validés lors du pilote ({len(pilote)})"):
                table_html(["Indicateur de plan", "Série statistique", "Relation"],
                           [[f'<span class="rni-id">{html.escape(l["indicateur_id"])}</span> {html.escape(l["libelle"])}',
                             f'<span class="rni-id">{html.escape(l["indicateur_lie_id"])}</span> {html.escape(l["libelle_lie"])}',
                             html.escape(LIBELLES_RELATION.get(l["relation"], l["relation"]))] for l in pilote], colonnes_texte=(0, 1, 2))


# --- Dédoublonnage : paires d'indicateurs proches, à fusionner ou à garder distinctes ----------
def decider_paire(paire, decision, observation=""):
    """Envoie la décision à l'API, qui l'écrit dans le fichier d'arbitrage."""
    code, corps = api_patch("/gouvernance/dedoublonnage", {"id_a": paire["id_a"], "id_b": paire["id_b"], "decision": decision,
                                                           "observation": observation or None})
    if code == 200:
        verbe = {"FUSIONNER": "à fusionner", "DISTINCT": "gardés distincts", "A_REVOIR": "remis à l'étude"}[decision]
        st.session_state["retour_lien"] = ("ok", f"{paire['id_a']} / {paire['id_b']} : {verbe}.")
    else:
        detail = corps.get("detail", corps) if isinstance(corps, dict) else corps
        st.session_state["retour_lien"] = ("erreur", f"Décision non enregistrée : {detail}")
    st.rerun()


def ligne_paire(p):
    return [f'<span class="rni-id">{html.escape(p["id_a"])}</span> {html.escape(p["libelle_a"])}',
            f'<span class="rni-id">{html.escape(p["id_b"])}</span> {html.escape(p["libelle_b"])}',
            f'<span class="rni-badge {"e" if p["decision"] == "FUSIONNER" else "r"}">{"fusionner" if p["decision"] == "FUSIONNER" else "distincts"}</span>',
            html.escape(p.get("observation") or "")]


if vue == ECRANS[2]:
    try:
        etat_paires = api_ok("/gouvernance/dedoublonnage")
    except ApiIndisponible as e:
        etat_paires = None
        st.error(str(e))
    if etat_paires is not None:
        retour = st.session_state.pop("retour_lien", None)
        if retour:
            (st.success if retour[0] == "ok" else st.error)(retour[1])
        a_trancher = [p for p in etat_paires["paires_a_valider"] if not p["decision"]]
        en_attente = [p for p in etat_paires["paires_a_valider"] if p["decision"]]
        appliquees = etat_paires.get("paires_decidees", [])
        cartes_kpi([
            ("Paires à trancher", nb(len(a_trancher)), "indicateurs proches, sans certitude", "alerte" if a_trancher else "vert"),
            ("Décisions à appliquer", nb(len(en_attente)), "enregistrées, pas encore dans le référentiel", "alerte" if en_attente else "neutre"),
            ("Identifiants déjà fusionnés", nb(etat_paires["identifiants_fusionnes"]),
             f"{nb(etat_paires['doublons_exacts'])} doublons exacts, {nb(etat_paires['variantes_desagregees'])} variantes désagrégées", "vert"),
        ])
        st.caption("Deux indicateurs proches sont soit le même indicateur (à fusionner : les observations rejoignent l'identifiant conservé, "
                   "l'autre devient un ancien identifiant), soit deux indicateurs distincts. Chaque décision est enregistrée dans le fichier "
                   f"{etat_paires['fichier_arbitrage'] or '10_dedoublonnage_decisions.csv'}. Elle modifie le référentiel quand les décisions sont appliquées.")
        if etat_paires.get("ecriture_protegee") and not os.environ.get("RNI_JETON_ADMIN"):
            st.text_input("Jeton d'administration", type="password", key="jeton_admin",
                          help="Valeur de RNI_JETON_ADMIN dans le fichier .env de l'API.")
        bouton_appliquer("appliquer_paires")

        st.markdown('<div class="rni-surtitre">Paires à trancher</div>', unsafe_allow_html=True)
        if not a_trancher:
            st.info("Toutes les paires proposées ont reçu une décision.")
        for n, p in enumerate(a_trancher):
            unites = (f"unité {p['unite_a']}" if p.get("unite_a") == p.get("unite_b") else f"unités différentes : {p.get('unite_a')} et {p.get('unite_b')}")
            st.markdown(
                f'<div class="rni-lien"><span class="rni-id">{html.escape(p["id_a"])}</span> {html.escape(p["libelle_a"])}'
                f'<br><span class="rni-id">{html.escape(p["id_b"])}</span> {html.escape(p["libelle_b"])}'
                f'<div class="q">Similarité {fmt_valeur(round(p["score"], 2)) if p["score"] is not None else MANQUANT} · {html.escape(unites)}'
                + (f' · découpage : {html.escape(p["dimension"])}' if p.get("dimension") else "")
                + (f' · {html.escape(p["motif"])}' if p.get("motif") else "") + "</div></div>", unsafe_allow_html=True)
            c1, c2, c3 = st.columns([4, 1, 1.4])
            observation = c1.text_input("Observation", key=f"obs_paire_{n}", label_visibility="collapsed", placeholder="Observation (facultative)")
            if large(c2.button, "Fusionner", key=f"fusionner_{n}", type="primary"):
                decider_paire(p, "FUSIONNER", observation)
            if large(c3.button, "Garder distincts", key=f"distinct_{n}"):
                decider_paire(p, "DISTINCT", observation)

        decides = en_attente + appliquees
        if decides:
            st.markdown('<div class="rni-surtitre">Décisions prises</div>', unsafe_allow_html=True)
            table_html(["Indicateur conservé", "Indicateur comparé", "Décision", "Observation", "État"],
                       [ligne_paire(p) + ["à appliquer" if p in en_attente else "appliquée"] for p in decides], colonnes_texte=(0, 1, 2, 3, 4))
            c1, c2 = st.columns([5, 1])
            choix_retour = c1.selectbox("Décision à annuler", range(len(decides)), label_visibility="collapsed",
                                        format_func=lambda k: f"{decides[k]['id_a']} / {decides[k]['id_b']}")
            if large(c2.button, "Remettre à l'étude", key="revoir_paire"):
                decider_paire(decides[choix_retour], "A_REVOIR")

if vue != ECRANS[0]:                                         # écran de validation : le tableau de bord n'est pas calculé
    st.markdown('<div class="rni-pied">Référentiel national d\'indicateurs de développement · MTDPCE · Burkina Faso</div>', unsafe_allow_html=True)
    st.stop()
if st.session_state.pop("donnees_perimees", False):           # des décisions ont été prises : les fiches sont relues une fois
    st.cache_data.clear()
    st.rerun()

onglet1, onglet2, onglet3 = st.tabs(["Pilotage & séries SDMX", "Gouvernance & qualité statistique", "Assistant décisionnel autonome (IA)"])

# ----------------------------------------------------------------------------------------
# ONGLET 1 : PILOTAGE & SÉRIES SDMX
# ----------------------------------------------------------------------------------------
with onglet1:
    nb_series = sum(i["nb_series"] for i in indicateurs if i["nb_observations"] > 0)
    nb_cibles = sum(1 for i in indicateurs for c in fiches[i["id_unique"]]["cibles"] if c["type_valeur"] != "REFERENCE")
    nb_ind_cibles = sum(1 for i in indicateurs if any(c["type_valeur"] != "REFERENCE" for c in fiches[i["id_unique"]]["cibles"]))
    cartes_kpi([
        ("Indicateurs filtrés", nb(len(indicateurs)), f"sur {nb(len(tous))} au référentiel"),
        ("Séries avec observations", nb(nb_series), f"{nb(sum(i['nb_observations'] for i in indicateurs))} observations"),
        ("Cibles programmées", nb(nb_cibles), f"portées par {nb(nb_ind_cibles)} indicateurs"),
        ("Alertes actives", nb(len(alertes)), f"dont {sum(a['niveau'] == 'ALERTE' for a in alertes)} de niveau ALERTE",
         "alerte" if alertes else "vert")])

    PERIMETRES = ["Tous", "Avec observations", "Avec observations et cibles (via indicateurs liés)"]
    perimetre = st.radio("Indicateurs proposés", PERIMETRES, index=1, horizontal=True,
                         help="Les observations sont portées par les séries statistiques et les cibles par les indicateurs de plan. "
                              "Le croisement des deux passe par les liens entre indicateurs.")
    nb_inter = sum(1 for i in indicateurs if i["id_unique"] in internationaux)
    seulement_inter = st.toggle(f"Correspondances internationales uniquement ({nb(nb_inter)})", value=False,
                                help="Ne propose que les indicateurs qui correspondent à un indicateur international (cadre mondial des ODD). "
                                     "Ces indicateurs portent la dénomination, la définition, la formule et l'unité de la fiche internationale.")
    candidats = indicateurs
    if perimetre == PERIMETRES[1]:
        candidats = [i for i in indicateurs if i["nb_observations"] > 0]
    elif perimetre == PERIMETRES[2]:
        def croisable(k):
            f = fiches[k]
            lies = [l["id_unique"] for l in f["indicateurs_lies"]]
            return (bool(f["cibles"]) and any(l in avec_obs for l in lies)) or (k in avec_obs and bool(lies))
        candidats = [i for i in indicateurs if croisable(i["id_unique"])]
    if seulement_inter:
        candidats = [i for i in candidats if i["id_unique"] in internationaux]

    if not candidats:
        st.info("Aucun indicateur ne correspond aux filtres et au périmètre choisis.")
    else:
        choix = st.selectbox(f"Indicateur ({nb(len(candidats))} proposés)", [i["id_unique"] for i in candidats],
                             format_func=lambda k: f"{k} — {tous_niveaux(k)} — {libelle_affiche(k)[:110]}",
                             help="Après l'identifiant : niveau de planification de l'indicateur.")
        with st.expander(f"Liste des {nb(len(candidats))} indicateurs proposés, avec leur niveau de planification"):
            large(st.dataframe, pd.DataFrame([{
                "ID_Unique": i["id_unique"], "Libellé": libelle_affiche(i["id_unique"]), "Niveau de planification": tous_niveaux(i["id_unique"]),
                "Référence internationale": (f"ODD {i['indicateur_international']}" if i.get("indicateur_international") else ""),
                "Type d'indicateur": i["niveau_resultat"], "Domaine": nom_domaine(i["domaine"]), "Observations": i["nb_observations"],
                "Complétude (%)": i.get("score_completude")}
                for i in candidats]), hide_index=True, height=320)
        fiche = fiches[choix]

        # --- Fiche d'identité ---
        par_niveau = fiche.get("niveaux_planification") or []
        regroupes = fiche.get("identifiants_fusionnes") or []
        st.markdown(html_fiche(choix, fiche), unsafe_allow_html=True)
        chaines = fiche.get("chaine_rattachement") or []
        if chaines:                                          # du programme à l'activité, puis effet du PND et cibles ODD
            with st.expander("Chaîne de rattachement", expanded=True):
                st.markdown("".join(html_chaine(c) for c in chaines), unsafe_allow_html=True)
        export_fiche(choix, "fiche", charger_export_sdmx(choix) if choix in avec_obs else None)
        if regroupes:
            with st.expander(f"Identifiants regroupés ({len(regroupes)})"):
                large(st.dataframe, pd.DataFrame([{
                    "Ancien identifiant": f["id_unique"], "Libellé d'origine": f["libelle"], "Regroupement": LIBELLES_FUSION.get(f["type_fusion"], f["type_fusion"]),
                    "Dimension": " : ".join(x for x in (f.get("dimension"), f.get("dimension_valeur")) if x) or "",
                    "Observations reprises": f["observations_reprises"],
                    "Source": " ; ".join(f"{x['document_id']}, {x['localisation']}" for x in f.get("sources") or [])} for f in regroupes]), hide_index=True)
        st.write("")

        # --- Observations et cibles : indicateur choisi + indicateurs liés ---
        relies = [(choix, None, None)] + [(l["id_unique"], l["relation"], l["commentaire"]) for l in fiche["indicateurs_lies"]]
        obs, cibles = [], []
        for k, _, _ in relies:
            for ligne in charger_observations(k):
                obs.append(dict(ligne, INDICATEUR=k))
            for c in fiches[k]["cibles"]:
                if c["valeur"] is not None and c["time_period"]:
                    cibles.append(dict(c, INDICATEUR=k, document_id=c["source"]["document_id"]))
        df_obs, df_cib = pd.DataFrame(obs), pd.DataFrame(cibles)
        if len(relies) > 1:
            st.markdown('<div class="rni-surtitre">Indicateurs liés tracés sur le même graphique</div>'
                        + "<ul style='margin:2px 0 8px 0'>" + "".join(
                            f"<li><span class='rni-id'>{html.escape(k)}</span> {html.escape(libelle_affiche(k))} "
                            f"<span style='opacity:.65'>({'même indicateur' if rel == 'IDENTIQUE' else 'indicateur voisin'})</span></li>"
                            for k, rel, _ in relies[1:]) + "</ul>", unsafe_allow_html=True)

        if df_obs.empty and df_cib.empty:
            st.warning(f"Aucune observation ni cible chiffrée pour cet indicateur : {MANQUANT}.")
        else:
            df_regions = pd.DataFrame()
            f1, f2, f3 = st.columns(3)
            if not df_obs.empty:
                zones = sorted(df_obs["REF_AREA"].unique(), key=lambda z: (len(z), z))
                noms_zone = dict(zip(df_obs["REF_AREA"], df_obs["REF_AREA_LIB"]))
                sel_zones = f1.multiselect("Zone (REF_AREA)", zones, default=["BF"] if "BF" in zones else zones[:MAX_COURBES],
                                           format_func=lambda z: f"{z} — {noms_zone[z]}")
                ventils = sorted(df_obs["VENTILATION"].unique())
                sel_ventils = f2.multiselect("Ventilation", ventils, default=["_T"] if "_T" in ventils else ventils[:4])
                df_regions = df_obs[(df_obs["REF_AREA"] != "BF") & df_obs["VENTILATION"].isin(sel_ventils[:1])]
                df_obs = df_obs[df_obs["REF_AREA"].isin(sel_zones) & df_obs["VENTILATION"].isin(sel_ventils)]
            if not df_cib.empty:
                cadres = sorted(df_cib["cadre_id"].unique())
                sel_cadres = f3.multiselect("Cadres des cibles", cadres, default=cadres)
                df_cib = df_cib[df_cib["cadre_id"].isin(sel_cadres)]

            annuel = all(len(str(p)) == 4 for p in list(df_obs.get("TIME_PERIOD", [])) + list(df_cib.get("time_period", [])))
            axe = (lambda p: int(p)) if annuel else str
            fig = go.Figure()

            if not df_obs.empty:      # une courbe par (indicateur, série, zone, sexe, âge, ventilation)
                cles = ["INDICATEUR", "SERIES", "REF_AREA", "SEX", "AGE", "VENTILATION"]
                groupes = list(df_obs.sort_values(cles + ["TIME_PERIOD"]).groupby(cles, sort=True))
                if len(groupes) > MAX_COURBES:
                    st.warning(f"{len(groupes)} courbes sélectionnées : seules les {MAX_COURBES} premières sont tracées. Réduire la sélection.")
                    groupes = groupes[:MAX_COURBES]
                series_par_ind = df_obs.groupby("INDICATEUR")["SERIES"].nunique()
                fins = []
                for n, (cle, g) in enumerate(groupes):
                    ind, serie, zone, sexe, age, ventil = cle
                    nom = " · ".join([g["REF_AREA_LIB"].iloc[0]] + [x for x, garde in (
                        (ventil, ventil != "_T"), (f"sexe {sexe}", sexe != "_T"), (f"âge {age}", age != "_T"),
                        (serie, series_par_ind[ind] > 1), (f"lié {ind}", ind != choix)) if garde])
                    g = g.dropna(subset=["OBS_VALUE"])
                    if len(g):
                        fins.append((axe(g["TIME_PERIOD"].iloc[-1]), float(g["OBS_VALUE"].iloc[-1]), nom, palette[n]))
                    fig.add_trace(go.Scatter(
                        x=[axe(p) for p in g["TIME_PERIOD"]], y=g["OBS_VALUE"], name=nom, mode="lines+markers",
                        line=dict(width=2, color=palette[n], dash="dot" if ind != choix else "solid"),
                        marker=dict(size=8, color=palette[n]), hovertemplate="%{y:,} <extra>" + nom + "</extra>"))

            if not df_cib.empty:      # cibles : symbole par cadre, plein = cible, vide = valeur de référence
                for (cadre, type_valeur, ind), g in df_cib.groupby(["cadre_id", "type_valeur", "INDICATEUR"], sort=True):
                    symbole = next((s for prefixe, s in SYMBOLES_CADRE if cadre.startswith(prefixe)), "circle")
                    if type_valeur == "REFERENCE":
                        symbole += "-open"
                    nom = f"{TYPES_VALEUR.get(type_valeur, type_valeur)} {cadre}" + ("" if ind == choix else f" · lié {ind}")
                    g = g.groupby("time_period", as_index=False)["valeur"].agg("sum" if type_valeur == "CIBLE_ANNUELLE" else "max")
                    fig.add_trace(go.Scatter(
                        x=[axe(p) for p in g["time_period"]], y=g["valeur"], name=nom, mode="markers+text",
                        text=[("Réf. " if type_valeur == "REFERENCE" else "Cible ") + f"{v:,.10g}".replace(",", " ") for v in g["valeur"]],
                        textposition="top center", textfont=dict(size=11, color=ENCRE_CIBLE),
                        marker=dict(size=12, symbol=symbole, color=ENCRE_CIBLE, line=dict(width=2, color=ENCRE_CIBLE)),
                        hovertemplate="%{y:,} <extra>" + nom + "</extra>"))

            unites = sorted({str(u) for u in list(df_obs.get("UNIT_MEASURE", [])) + list(df_cib.get("unit_measure", [])) if u})
            mise_en_page(fig, "Série chronologique SDMX (OBS_VALUE par TIME_PERIOD) et cibles programmées", 500)
            fig.update_layout(
                hovermode="x unified", showlegend=False, margin=dict(r=150),
                xaxis=dict(title="TIME_PERIOD", dtick=1 if annuel else None, type="linear" if annuel else "category",
                           categoryorder="category ascending", showgrid=False),
                yaxis=dict(title=" / ".join(unites) or MANQUANT, rangemode="tozero", separatethousands=True))
            if not df_obs.empty:
                etiqueter_fins(fig, fins, 500)

            # Ventilation régionale : dernière période disponible
            fig_reg = None
            if not df_regions.empty:
                derniere = df_regions.dropna(subset=["OBS_VALUE"])["TIME_PERIOD"].max()
                r = df_regions[(df_regions["TIME_PERIOD"] == derniere)].dropna(subset=["OBS_VALUE"])
                if "_T" in set(r["SEX"]):
                    r = r[r["SEX"] == "_T"]
                r = r.groupby(["REF_AREA", "REF_AREA_LIB"], as_index=False)["OBS_VALUE"].first().sort_values("OBS_VALUE")
                if not r.empty:
                    fig_reg = go.Figure(go.Bar(
                        x=r["OBS_VALUE"], y=r["REF_AREA_LIB"], orientation="h", marker=dict(color=palette[0], cornerradius=4),
                        text=[f"{v:,.10g}".replace(",", " ") for v in r["OBS_VALUE"]], textposition="auto",
                        customdata=r["REF_AREA"], hovertemplate="%{y} (%{customdata}) : %{x:,}<extra></extra>"))
                    mise_en_page(fig_reg, f"Ventilation par région (REF_AREA) — {derniere}", 500)
                    fig_reg.update_layout(xaxis=dict(showgrid=False, title=None, separatethousands=True), yaxis=dict(title=None))

            if fig_reg is not None and fig.data:
                g1, g2 = st.columns([3, 2])
                with g1:
                    large(st.plotly_chart, fig)
                with g2:
                    large(st.plotly_chart, fig_reg)
            elif fig.data:
                large(st.plotly_chart, fig)
            elif fig_reg is not None:
                large(st.plotly_chart, fig_reg)
            else:
                st.info("Aucune courbe avec la sélection actuelle.")

            if len(unites) > 1:
                st.warning(f"Unités différentes sur le même axe ({', '.join(unites)}) : comparer avec prudence.")
            if not df_cib.empty:
                st.caption("Cibles (symboles gris) : diamant = PTA 2025, carré = PTA 2026, étoile = PND, triangle = PAM, croix = politique "
                           "sectorielle ; plein = cible, vide = valeur de référence. Si plusieurs activités portent une cible la même "
                           "année dans un cadre, les cibles annuelles sont additionnées et les autres ramenées à leur maximum.")

            with st.expander("Table des données du graphique"):
                if not df_obs.empty:
                    st.markdown('<div class="rni-surtitre">Observations</div>', unsafe_allow_html=True)
                    large(st.dataframe, df_obs[["INDICATEUR", "SERIES", "REF_AREA", "TIME_PERIOD", "SEX", "AGE", "VENTILATION",
                                                "OBS_VALUE", "UNIT_MEASURE", "OBS_STATUS", "SOURCE_DETAIL"]], hide_index=True)
                if not df_cib.empty:
                    st.markdown('<div class="rni-surtitre">Cibles et valeurs de référence</div>', unsafe_allow_html=True)
                    large(st.dataframe, df_cib[["INDICATEUR", "cadre_id", "noeud_code", "type_valeur", "time_period", "valeur",
                                                "unit_measure", "document_id"]], hide_index=True)

# ----------------------------------------------------------------------------------------
# ONGLET 2 : GOUVERNANCE & QUALITÉ STATISTIQUE
# ----------------------------------------------------------------------------------------
with onglet2:
    manquants = pd.DataFrame(
        [{"domaine": d["domaine"], "id_unique": i["id_unique"], "champ": champ}
         for d in audit["metadonnees_manquantes"] for i in d["indicateurs"] if i["id_unique"] in ids_filtres
         for champ in i["champs"]], columns=["domaine", "id_unique", "champ"])
    conflits = pd.DataFrame([{
        "domaine": fiches[k]["domaine"], "id_unique": k, "libelle": fiches[k]["libelle"], "champ": c.get("champ"), "clé": c.get("cle"),
        "valeur retenue": str(c.get("valeur_retenue")), "document retenu": (c.get("source_retenue") or {}).get("document_id"),
        "valeur écartée": str(c.get("valeur_ecartee")), "document écarté": (c.get("source_ecartee") or {}).get("document_id"),
        "localisation écartée": (c.get("source_ecartee") or {}).get("localisation"), "règle": c.get("regle"),
    } for k in sorted(ids_filtres) for c in fiches[k]["conflits_arbitres"]])

    n_ind = len(indicateurs)
    total_cases = n_ind * len(CHAMPS)
    taux = 100 * (1 - len(manquants) / total_cases) if total_cases else 0
    cartes_kpi([
        ("Complétude des métadonnées", f"{taux:.0f} %", f"{nb(total_cases - len(manquants))} renseignées sur {nb(total_cases)}"),
        ("Métadonnées [MANQUANT]", nb(len(manquants)), f"sur {nb(manquants['id_unique'].nunique())} indicateurs", "neutre"),
        ("Alertes de cohérence", nb(len(alertes)), f"{sum(a['niveau'] == 'ALERTE' for a in alertes)} ALERTE · {sum(a['niveau'] == 'INFO' for a in alertes)} INFO",
         "alerte" if alertes else "vert"),
        ("Conflits arbitrés", nb(len(conflits)), f"sur {nb(conflits['id_unique'].nunique()) if len(conflits) else 0} indicateurs")])

    scores = [i["score_completude"] for i in indicateurs if i.get("score_completude") is not None]
    if scores:
        st.subheader("Qualité des fiches d'indicateurs")
        proposes = [i for i in indicateurs if i.get("niveau_resultat_propose")]
        redaction = [a for a in alertes if a.get("code")]
        cartes_kpi([
            ("Score de complétude moyen", f"{sum(scores) / len(scores):.0f} %", f"de {min(scores):.0f} % à {max(scores):.0f} % sur 12 champs par fiche"),
            ("Fiches sous 50 %", nb(sum(s < 50 for s in scores)), f"sur {nb(len(scores))} indicateurs", "neutre"),
            ("Libellés non neutres", nb(sum(a["code"] == "LIBELLE_NON_NEUTRE" for a in redaction)), "verbe d'action ou sens de variation en tête", "vert" if not any(a["code"] == "LIBELLE_NON_NEUTRE" for a in redaction) else "alerte"),
            ("Indicateurs à préciser", nb(sum(a["code"] == "INDICATEUR_FOURRE_TOUT" for a in redaction)), "plusieurs mesures ou objets dans un libellé", "neutre"),
            ("Type d'indicateur proposé", nb(len(proposes)), f"{sum(i['niveau_resultat_propose'] == 'ACTIVITE' for i in proposes)} Activité · {sum(i['niveau_resultat_propose'] == 'INTRANT' for i in proposes)} Intrant", "neutre"),
        ])
        fig_s = go.Figure(go.Histogram(x=scores, xbins=dict(start=0, end=100.01, size=8.34), marker=dict(color=palette[0], line=dict(width=1, color="white")),
                                       hovertemplate="%{x} % : %{y} indicateurs<extra></extra>"))
        fig_s.update_xaxes(title_text="Score de complétude de la fiche (%)", range=[0, 100])
        fig_s.update_yaxes(title_text="Indicateurs")
        large(st.plotly_chart, mise_en_page(fig_s, "Répartition des indicateurs selon la complétude de leur fiche", 300))
        with st.expander("Fiches les moins complètes, libellés à préciser et types proposés"):
            large(st.dataframe, pd.DataFrame([{
                "ID_Unique": i["id_unique"], "Libellé": i["libelle"], "Complétude (%)": i["score_completude"],
                "Type d'indicateur": i["niveau_resultat"], "Type proposé": i.get("niveau_resultat_propose") or "",
                "Contrôle de rédaction": " ; ".join(a["message"] for a in redaction if a["id_unique"] == i["id_unique"])}
                for i in sorted(indicateurs, key=lambda x: (x.get("score_completude") or 0, x["id_unique"]))]), hide_index=True, height=320)

    st.subheader("Taux de complétude des métadonnées")
    if n_ind == 0:
        st.info("Aucun indicateur pour ces filtres.")
    else:
        par_champ = manquants.groupby("champ")["id_unique"].nunique().reindex(list(CHAMPS), fill_value=0)
        ordre = par_champ.sort_values(ascending=False).index          # du moins complet (bas) au plus complet (haut)
        ok = [100 * (n_ind - par_champ[c]) / n_ind for c in ordre]
        ko = [100 * par_champ[c] / n_ind for c in ordre]
        noms = [CHAMPS[c] for c in ordre]
        fig1 = go.Figure()
        fig1.add_trace(go.Bar(y=noms, x=ok, name="Renseignée", orientation="h",
                              marker=dict(color=palette[0], line=dict(width=1, color="rgba(0,0,0,0)")),
                              text=[f"{v:.0f} %" if v >= 8 else "" for v in ok], textposition="inside", insidetextanchor="start",
                              customdata=[n_ind - par_champ[c] for c in ordre],
                              hovertemplate="%{y} : %{customdata} renseignées (%{x:.1f} %)<extra></extra>"))
        fig1.add_trace(go.Bar(y=noms, x=ko, name=MANQUANT, orientation="h", marker=dict(color=GRIS_MANQUANT),
                              text=[f"{v:.0f} %" if v >= 8 else "" for v in ko], textposition="inside", insidetextanchor="end",
                              customdata=[par_champ[c] for c in ordre],
                              hovertemplate="%{y} : %{customdata} manquantes (%{x:.1f} %)<extra></extra>"))
        mise_en_page(fig1, "Renseignée ou [MANQUANT], par métadonnée", 430)
        fig1.update_layout(barmode="stack", bargap=0.3, legend=dict(orientation="h", yanchor="top", y=-0.08, x=0, traceorder="normal"),
                           xaxis=dict(range=[0, 100], ticksuffix=" %", showgrid=False), yaxis=dict(title=None, automargin=True),
                           margin=dict(l=10, r=34, t=50, b=10))

        totaux = pd.Series([i["domaine"] for i in indicateurs]).value_counts().sort_index()
        croise = manquants.groupby(["domaine", "champ"])["id_unique"].nunique().unstack(fill_value=0) \
            .reindex(index=totaux.index, columns=list(CHAMPS), fill_value=0)
        complet = (1 - croise.div(totaux, axis=0)) * 100
        fig2 = go.Figure(go.Heatmap(
            z=complet.values, x=[CHAMPS[c] for c in complet.columns], y=[f"{d} ({totaux[d]})" for d in complet.index],
            colorscale=SEQUENTIEL, zmin=0, zmax=100, xgap=2, ygap=2, texttemplate="%{z:.0f} %", customdata=croise.values,
            colorbar=dict(title="Complétude", ticksuffix=" %"),
            hovertemplate="%{y} · %{x}<br>complétude %{z:.0f} % (%{customdata} manquantes)<extra></extra>"))
        mise_en_page(fig2, "Complétude par domaine (nombre d'indicateurs) et par métadonnée", 430)
        fig2.update_layout(yaxis=dict(autorange="reversed"), xaxis=dict(tickangle=-30))
        g1, g2 = st.columns([2, 3])
        with g1:
            large(st.plotly_chart, fig1)
        with g2:
            large(st.plotly_chart, fig2)
        with st.expander("Liste des métadonnées manquantes par indicateur"):
            liste = manquants.groupby(["domaine", "id_unique"])["champ"].agg(", ".join).reset_index()
            liste.insert(2, "libelle", liste["id_unique"].map(libelles))
            large(st.dataframe, liste, hide_index=True)

    st.subheader("Alertes de cohérence")
    if not alertes:
        st.success("Aucune alerte pour ces filtres.")
    else:
        a1, a2 = st.columns([1, 2])
        sel_niveaux = a1.multiselect("Niveau", ["ALERTE", "INFO"], default=["ALERTE", "INFO"])
        texte_alerte = a2.text_input("Filtrer les alertes (identifiant, libellé ou message)", key="filtre_alertes").strip().lower()
        df_al = pd.DataFrame([a for a in alertes if a["niveau"] in sel_niveaux])
        if not df_al.empty and texte_alerte:
            df_al = df_al[df_al.apply(lambda l: texte_alerte in f"{l['id_unique']} {l['libelle']} {l['message']}".lower(), axis=1)]
        st.caption(f"{len(df_al)} alerte(s) affichée(s).")
        if not df_al.empty:
            df_al["niveau"] = df_al["niveau"].map({"ALERTE": "Alerte", "INFO": "Information"})
            large(st.dataframe, df_al[["niveau", "domaine", "id_unique", "libelle", "message"]], hide_index=True)

    st.subheader("Historique des conflits arbitrés entre documents")
    st.caption("Règle d'arbitrage : le document le plus récent fait foi ; la valeur du document plus ancien est conservée ici.")
    if conflits.empty:
        st.success("Aucun conflit arbitré pour ces filtres.")
    else:
        c1, c2, c3 = st.columns([1, 1, 2])
        sel_champs = c1.multiselect("Champ en conflit", sorted(conflits["champ"].dropna().unique()),
                                    default=sorted(conflits["champ"].dropna().unique()))
        docs = sorted(conflits["document retenu"].dropna().unique())
        sel_docs = c2.multiselect("Document retenu", docs, default=docs)
        texte_conflit = c3.text_input("Filtrer les conflits (identifiant ou libellé)", key="filtre_conflits").strip().lower()
        df_c = conflits[conflits["champ"].isin(sel_champs) & conflits["document retenu"].isin(sel_docs)]
        if texte_conflit:
            df_c = df_c[df_c.apply(lambda l: texte_conflit in f"{l['id_unique']} {l['libelle']}".lower(), axis=1)]
        st.caption(f"{len(df_c)} conflit(s) sur {df_c['id_unique'].nunique()} indicateur(s).")
        large(st.dataframe, df_c, hide_index=True)

    st.subheader("Dédoublonnage des indicateurs")
    try:
        dedoublonnage = api_ok("/gouvernance/dedoublonnage")
    except ApiIndisponible:
        dedoublonnage = None
    if dedoublonnage and (dedoublonnage["groupes"] or dedoublonnage["paires_a_valider"]):
        cartes_kpi([
            ("Indicateurs du référentiel", nb(dedoublonnage["indicateurs"]), "un concept, un identifiant", "vert"),
            ("Identifiants regroupés", nb(dedoublonnage["identifiants_fusionnes"]), f"dans {nb(len(dedoublonnage['groupes']))} indicateurs", ""),
            ("Doublons exacts", nb(dedoublonnage["doublons_exacts"]), "même indicateur, autre édition ou autre plan", ""),
            ("Variantes désagrégées", nb(dedoublonnage["variantes_desagregees"]), "même concept, autre découpage", ""),
            ("Paires à valider", nb(len(dedoublonnage["paires_a_valider"])), dedoublonnage.get("fichier_arbitrage") or "", "alerte" if dedoublonnage["paires_a_valider"] else "vert"),
        ])
        if dedoublonnage["groupes"]:
            with st.expander(f"Indicateurs qui regroupent plusieurs identifiants ({len(dedoublonnage['groupes'])})"):
                large(st.dataframe, pd.DataFrame([{
                    "Indicateur": g["id_unique"], "Libellé": g["libelle"], "Identifiants regroupés": g["nb_identifiants_fusionnes"],
                    "Doublons exacts": g["nb_doublons_exacts"], "Variantes désagrégées": g["nb_variantes_desagregees"],
                    "Observations reprises": g["observations_reprises"], "Anciens identifiants": ", ".join(g["anciens_identifiants"])}
                    for g in dedoublonnage["groupes"]]), hide_index=True, height=320)
        if dedoublonnage["paires_a_valider"]:
            st.caption("Paires proches que les règles ne fusionnent pas seules. La décision (FUSIONNER ou DISTINCT) s'écrit dans le fichier d'arbitrage.")
            large(st.dataframe, pd.DataFrame([{
                "Indicateur A": x["id_a"], "Libellé A": x["libelle_a"], "Indicateur B": x["id_b"], "Libellé B": x["libelle_b"],
                "Score": x["score"], "Motif": x["motif"], "Décision": x["decision"] or ""} for x in dedoublonnage["paires_a_valider"]]), hide_index=True, height=320)
    else:
        st.info("Aucun regroupement d'indicateurs pour ces données.")

    st.subheader("Taux d'exécution des cibles")
    try:
        execution = api_ok("/gouvernance/execution")
    except ApiIndisponible:
        execution = {"total": 0, "comparables": 0, "lignes": []}
    if not execution["lignes"]:
        st.info("Aucune cible ne peut être rapprochée d'une série pour ces données.")
    else:
        st.caption("Dernière observation nationale de la série liée, rapportée à la cible du plan. Le taux est calculé quand l'indicateur et l'unité sont identiques.")
        large(st.dataframe, pd.DataFrame([{
            "Indicateur de plan": l["indicateur_id"], "Libellé": l["libelle"], "Cadre": l["cadre_id"], "Cible": l["cible_valeur"], "Année cible": l["cible_annee"],
            "Série": l["indicateur_serie_id"], "Relation": l["relation"], "Observation": l["valeur_observee"], "Année": l["annee_observation"],
            "Unités": l["unite_cible"] if l["unite_cible"] == l["unite_observation"] else f"{l['unite_cible']} / {l['unite_observation']}",
            "Taux d'exécution (%)": l["taux_execution_pct"]} for l in execution["lignes"]]), hide_index=True)

    st.subheader("Institutions et historique des sigles")
    try:
        organisations = api_ok("/organisations")["organisations"]
    except ApiIndisponible:
        organisations = []
    if organisations:
        large(st.dataframe, pd.DataFrame([{
            "Organisation": o["code"], "Type": o["type"], "Sigle": g["sigle"], "Libellé": g["libelle"],
            "Début": g["periode_debut"], "Fin": g["periode_fin"], "État": g["etat"], "Indicateurs collectés": o["nb_indicateurs"],
            "Source": f"{g['source']['document_id']}, {g['source']['localisation']}" if g.get("source") else MANQUANT}
            for o in organisations for g in o["sigles"]]), hide_index=True, height=320)

# ----------------------------------------------------------------------------------------
# ONGLET 3 : ASSISTANT DÉCISIONNEL AUTONOME (IA)
# ----------------------------------------------------------------------------------------
MOTIFS_BLOCAGE = {
    "AUCUNE_DONNEE": "Coupe-circuit : aucun appel HTTP 200 n'a retourné de données. Le texte du modèle n'est pas affiché.",
    "NON_SOURCE": "Coupe-circuit : le texte du modèle citait des chiffres ou des identifiants absents des résultats de l'API. Il n'est pas affiché.",
    "ERREUR": "Agent en erreur : aucune réponse produite.",
}


def etiquette_serie(s):
    parties = [s["ref_area"]] if s.get("ref_area") not in (None, "BF") else []
    parties += [str(s[k]) for k in ("ventilation", "sex", "age") if s.get(k) not in (None, "_T", "_Z")]
    return " · ".join(parties) or "Ensemble (BF)"


def numerique(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def afficher_bloc(bloc, cle):
    """Données officielles d'un indicateur : graphique et tableau par série source, puis cibles programmées."""
    st.markdown(entete_indicateur(bloc["id_unique"], str(bloc["libelle"]).strip()[:200]), unsafe_allow_html=True)
    if bloc["id_unique"] in fiches:
        with st.expander("Exporter la fiche de cet indicateur"):
            export_fiche(bloc["id_unique"], f"{cle}_export")
    groupes = {}
    for s in bloc.get("series", []):
        groupes.setdefault((s["id_unique"], s.get("relation"), s.get("unite"), s.get("source"), s.get("libelle")), []).append(s)
    for n, ((porteur, relation, unite, source, lib), series) in enumerate(groupes.items()):
        if relation:
            st.caption(f"Série de l'indicateur lié {porteur} — {lib} · relation {relation}"
                       + (" (grandeur différente)" if relation == "PROCHE" else "") + f" · unité {unite} · {source}")
        else:
            st.caption(f"Valeurs observées · unité {unite} · {source}")
        series = sorted(series, key=lambda s: etiquette_serie(s) != "Ensemble (BF)")     # le total national en premier
        annees = sorted({a for s in series for a in s["observations"]})
        annuel = all(str(a).isdigit() for a in annees)
        if len(annees) >= 2:                             # courbe : au plus MAX_COURBES séries, les plus élevées en fin de période
            def dernier(s):
                valeurs = [s["observations"][a] for a in annees if numerique(s["observations"].get(a))]
                return valeurs[-1] if valeurs else float("-inf")
            tracees = sorted(series, key=dernier, reverse=True)[:MAX_COURBES]
            fig, fins = go.Figure(), []
            for k, s in enumerate(tracees):
                points = [(int(a) if annuel else a, s["observations"][a]) for a in annees if numerique(s["observations"].get(a))]
                if not points:
                    continue
                nom = etiquette_serie(s)
                fins.append((points[-1][0], float(points[-1][1]), nom, palette[k]))
                fig.add_trace(go.Scatter(
                    x=[p[0] for p in points], y=[p[1] for p in points], name=nom, mode="lines+markers",
                    line=dict(width=2, color=palette[k], dash="dot" if relation else "solid"),
                    marker=dict(size=8, color=palette[k]), hovertemplate="%{y:,} <extra>" + html.escape(nom) + "</extra>"))
            if annuel and relation in (None, "IDENTIQUE") and len(groupes) == 1:      # cibles de la même grandeur
                par_cadre = {}
                for c in bloc.get("cibles", []):
                    if numerique(c.get("valeur")) and str(c.get("annee")).isdigit() and c.get("type") != "CIBLE_CUMULEE":
                        par_cadre.setdefault((c["cadre"], c["type"]), []).append((int(c["annee"]), c["valeur"]))
                for (cadre, type_valeur), points in par_cadre.items():
                    symbole = next((sy for prefixe, sy in SYMBOLES_CADRE if cadre.startswith(prefixe)), "circle")
                    nom = f"{TYPES_VALEUR.get(type_valeur, type_valeur)} {cadre}"
                    fig.add_trace(go.Scatter(
                        x=[p[0] for p in points], y=[p[1] for p in points], name=nom, mode="markers+text",
                        text=[("Réf. " if type_valeur == "REFERENCE" else "Cible ") + f"{p[1]:,.10g}".replace(",", " ") for p in points],
                        textposition="top center", textfont=dict(size=11, color=ENCRE_CIBLE),
                        marker=dict(size=11, symbol=symbole + ("-open" if type_valeur == "REFERENCE" else ""), color=ENCRE_CIBLE,
                                    line=dict(width=2, color=ENCRE_CIBLE)),
                        hovertemplate="%{y:,} <extra>" + html.escape(nom) + "</extra>"))
            fig.update_layout(
                height=360, margin=dict(l=10, r=170, t=28, b=10), hovermode="x unified", showlegend=False,
                xaxis=dict(title=None, dtick=1 if annuel else None, showgrid=False),
                yaxis=dict(title=str(unite), rangemode="tozero", separatethousands=True))
            etiqueter_fins(fig, fins, 360)
            large(st.plotly_chart, fig, key=f"{cle}_g{n}")
            if len(series) > len(tracees):
                st.caption(f"{len(tracees)} séries tracées sur {len(series)} (les plus élevées en fin de période). "
                           "Le tableau ci-dessous les contient toutes.")
        table_html(["Série"] + [str(a) for a in annees],
                   [[html.escape(etiquette_serie(s))] + [fmt_valeur(s["observations"].get(a)) for a in annees] for s in series])
    if bloc.get("cibles"):
        st.caption("Cibles et références programmées")
        table_html(["Cadre", "Type", "Année", "Valeur", "Unité", "Source"],
                   [[html.escape(str(c.get("cadre"))), html.escape(TYPES_VALEUR.get(c.get("type"), str(c.get("type")))),
                     fmt_valeur(str(c.get("annee"))), fmt_valeur(c.get("valeur")), fmt_valeur(c.get("unite")),
                     html.escape(str(c.get("source")))] for c in bloc["cibles"]], colonnes_texte=(1, 5))
    if bloc.get("calculs"):
        st.caption("Taux d'exécution, écarts et variations calculés à partir des valeurs ci-dessus")
        table_html(["Calcul", "Série", "Période", "Valeur", "Unité", "Détail du calcul"],
                   [[html.escape(str(c.get("libelle"))), html.escape(str(c.get("serie"))), html.escape(str(c.get("periode"))),
                     fmt_valeur(c.get("valeur")), html.escape(str(c.get("unite"))), html.escape(str(c.get("detail")))]
                    for c in bloc["calculs"]], colonnes_texte=(0, 1, 5))
    if not bloc.get("series"):
        st.caption(f"Valeurs observées : {MANQUANT} (aucune série directe ni liée).")


def afficher_journal(m):
    """Volet repliable : requêtes envoyées au référentiel pour cette réponse."""
    appels = m.get("appels", [])
    if not AFFICHER_JOURNAL or not appels:
        return
    with st.expander("Traçabilité des sources"):
        st.code("\n".join(f"{n:>2}. {a.get('methode', 'GET')} {a.get('url', '?')}  ->  HTTP {a.get('statut', '?')}"
                          for n, a in enumerate(appels, 1)), language="http")


def afficher_reponse(m, cle):
    """Réponse de l'assistant : encart rouge si blocage ; sinon données officielles (graphique + tableau), puis commentaire."""
    if m.get("bloque"):                                  # aucune série : message informatif sobre
        if m.get("motif") in ("MODELE_INDISPONIBLE", "ERREUR"):
            st.warning(m["content"])
        else:
            st.info(m["content"])
        return
    blocs = m.get("donnees") or []
    if blocs:
        st.markdown('<div class="rni-surtitre">Données officielles du référentiel</div>', unsafe_allow_html=True)
        if len(blocs) == 1:
            afficher_bloc(blocs[0], f"{cle}_0")
        else:
            for n, (onglet, bloc) in enumerate(zip(st.tabs([b["id_unique"] for b in blocs]), blocs)):
                with onglet:
                    afficher_bloc(bloc, f"{cle}_{n}")
        if AFFICHER_COMMENTAIRE_MODELE:
            st.markdown('<div class="rni-surtitre">Commentaire du modèle</div>', unsafe_allow_html=True)
    if m.get("commentaire") and AFFICHER_COMMENTAIRE_MODELE:
        st.markdown(m["commentaire"])
    elif not blocs:
        st.markdown(m["content"])
    if m.get("note") and AFFICHER_COMMENTAIRE_MODELE:
        st.warning(m["note"])
    afficher_journal(m)


with onglet3:
    agent, erreur_agent = charger_agent()
    if agent is None:
        st.error(f"Assistant indisponible : {erreur_agent}.")
    else:
        st.session_state.setdefault("messages", [])

        st.markdown('<div class="rni-surtitre">Requêtes rapides</div>', unsafe_allow_html=True)
        demande, audit_demande = None, False
        colonnes = st.columns(len(REQUETES_RAPIDES) + 1)
        for n, (libelle, texte) in enumerate(REQUETES_RAPIDES.items()):
            if large(colonnes[n].button, libelle, key=f"rapide_{n}", help=texte):
                demande = texte
        if large(colonnes[-1].button, LIBELLE_AUDIT, key="rapide_audit", type="primary", help=QUESTION_AUDIT):
            demande, audit_demande = QUESTION_AUDIT, True

        fil = st.container()                             # conversation au-dessus de la zone de saisie
        saisie = st.chat_input("Question sur les indicateurs, les cibles ou la qualité des données")
        with fil:
            for n, m in enumerate(st.session_state["messages"]):
                with st.chat_message(m["role"]):
                    if m["role"] == "assistant":
                        afficher_reponse(m, f"m{n}")
                    else:
                        st.markdown(m["content"])
            question = demande or saisie
            if question:
                with st.chat_message("user"):
                    st.markdown(question)
                # Historique transmis au modèle : questions et commentaires validés seulement (ni blocage, ni tableaux)
                historique = [{"role": m["role"], "content": m["content"] if m["role"] == "user" else m["commentaire"]}
                              for m in st.session_state["messages"]
                              if m["role"] == "user" or (not m.get("bloque") and m.get("commentaire"))]
                with st.chat_message("assistant"):
                    with st.spinner("Analyse de la question et lecture du référentiel…"):
                        r = interroger_agent(agent, question, historique, audit_autonome=audit_demande)
                    message = {"role": "assistant", "content": r["reponse"], "commentaire": r["commentaire"], "note": r["note"],
                               "donnees": r["donnees_officielles"], "appels": r["appels"], "controle": r["controle"],
                               "bloque": r["bloque"], "motif": r["motif"], "mots_cles": r["mots_cles"]}
                    afficher_reponse(message, f"m{len(st.session_state['messages']) + 1}")
                st.session_state["messages"] += [{"role": "user", "content": question}, message]
        if st.session_state["messages"] and st.button("Effacer la conversation"):
            st.session_state["messages"] = []
            st.rerun()

st.markdown('<div class="rni-pied">Référentiel national d\'indicateurs de développement · MTDPCE · Burkina Faso</div>', unsafe_allow_html=True)
