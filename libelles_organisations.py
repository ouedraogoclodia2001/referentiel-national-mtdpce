"""Complète les libellés de 09_organisations.csv à partir de l'Annuaire statistique 2023 du MTDPCE.

L'Annuaire écrit les structures sous la forme « libellé (SIGLE) » : liste de l'organisation du ministère
(page qui contient « Structures centrales du Ministère ») et phrases du reste du document. Ce script relit ces
mentions et remplit les libellés absents, coupés ou sans source. Un libellé qui porte déjà une source n'est
jamais modifié. Rien n'est inventé : un sigle que l'Annuaire ne développe pas reste tel quel.

  python libelles_organisations.py            montre ce qui serait changé, sans rien écrire
  python libelles_organisations.py --ecrire   met à jour 09_organisations.csv
  puis : python lancer.py --rapprocher --charger
"""
import argparse, csv, re, sys, unicodedata
from pathlib import Path

import outils_csv

DOSSIER = Path(__file__).resolve().parent
DOCUMENT_ID = "DOC_ANNUAIRE_2023"
REPERE_LISTE = "Structures centrales du Ministère"
M = "[MANQUANT]"
# Titres de la page d'organisation et type d'organisation donné aux structures listées dessous.
RUBRIQUES = (("Cabinet du Ministre", "AUTRE"), ("Structures centrales du Ministère", "DIRECTION"),
             ("Structures rattachées du Ministère", "STRUCTURE_RATTACHEE"), ("Services du Secrétariat Général", "AUTRE"),
             ("Structures de mission du Ministère", "AUTRE"))
ARTICLE = r"(?:^|[-–•]\s*|\d+\.\s*|\b(?:le|la|les)\s+|\bl[’'])"


def cle(texte):
    """Forme de comparaison : sans accents, sans ponctuation, en majuscules."""
    sans = unicodedata.normalize("NFD", texte or "")
    return re.sub(r"[^A-Z0-9]", "", "".join(c for c in sans if unicodedata.category(c) != "Mn").upper())


def trouver_annuaire():
    for dossier in (DOSSIER / "sources", DOSSIER):
        for f in sorted(dossier.glob("*.pdf")) if dossier.is_dir() else []:
            if "ANNUAIRE" in cle(f.name) and "2023" in f.name:
                return f
    return None


def texte_de_page(page):
    """Texte d'une page dans l'ordre de lecture : la colonne de gauche en entier, puis celle de droite."""
    lignes = page.extract_text_lines()
    droite = [l for l in lignes if l["x0"] > 0.6 * page.width]
    gauche = [l for l in lignes if l["x0"] <= 0.6 * page.width]
    return "\n".join(l["text"] for l in gauche + droite)


def mentions_du_texte(texte):
    """[(sigle, libellé)] des passages « libellé (SIGLE) » d'un texte. La casse sépare le libellé de ce qui précède."""
    trouvees = []
    for morceau in re.split(r"[;:.]\s|\n(?=\s*(?:[-–•]|\d+\.)\s)", texte):
        morceau = re.sub(r"\s+", " ", morceau).strip()
        for fin in re.finditer(r"\(([A-Z][A-Za-z\- ]{1,14})\)", morceau):
            avant = morceau[:fin.start()].rstrip()
            for debut in re.finditer(ARTICLE + r"(?=[A-ZÀ-Ý])", avant):      # premier début qui donne un intitulé plausible
                libelle = re.sub(r"^(?:Les?|La)\s+(?=[A-ZÀ-Ý])|^L[’']", "", avant[debut.end():].strip(" ,"))
                if 4 <= len(libelle) <= 140 and len(libelle.split()) <= 16 and not re.search(r"[()0-9°]", libelle):
                    trouvees.append((fin.group(1).strip(), libelle))
                    break
    return trouvees


def lire_annuaire(chemin):
    """Retourne ({clé du sigle: [(sigle, libellé, page, type ou None)]}, numéro de la page d'organisation) ; la liste d'organisation en tête."""
    import pdfplumber
    mentions, page_liste = {}, None
    with pdfplumber.open(chemin) as pdf:
        for numero, page in enumerate(pdf.pages, 1):
            brut = page.extract_text() or ""
            if "(" not in brut:
                continue
            est_liste = REPERE_LISTE in brut
            texte = texte_de_page(page) if est_liste else brut
            if est_liste:
                page_liste = numero
                positions = sorted((texte.find(titre.split(" du ")[0]), genre) for titre, genre in RUBRIQUES)
            for sigle, libelle in mentions_du_texte(texte):
                genre = None
                if est_liste:
                    ou = texte.find("(" + sigle + ")")
                    genre = ([g for p, g in positions if 0 <= p <= ou] or [None])[-1]
                mention = (sigle, libelle[0].upper() + libelle[1:], numero, genre)
                mentions.setdefault(cle(sigle), []).insert(0, mention) if est_liste else mentions.setdefault(cle(sigle), []).append(mention)
    return mentions, page_liste


def completer(lignes, mentions, page_liste):
    """Modifie les lignes en place. Retourne (changements, écarts laissés, structures de l'Annuaire absentes de la table).

    Un libellé est remplacé s'il est absent, s'il répète le sigle, s'il est coupé (début d'un libellé de l'Annuaire, au moins
    deux caractères en moins, dans le dernier mot) ou s'il n'a pas de source. Un libellé complet qui porte une source n'est pas touché."""
    changements, ecarts, vus = [], [], set()
    for l in lignes:
        formes = [l["sigle"]] + [x for x in (l.get("alias") or "").split("|") if x.strip()]
        candidates = [m for f in formes for m in mentions.get(cle(f), [])]
        if not candidates:
            continue
        vus.update(cle(f) for f in formes)
        actuel = (l.get("libelle") or "").strip()
        vide = actuel in ("", M) or cle(actuel) == cle(l["sigle"])
        coupe = next((m for m in candidates if cle(m[1]).startswith(cle(actuel)) and len(cle(m[1])) - len(cle(actuel)) >= 2
                      and " " not in m[1][len(actuel):].strip()), None)
        sigle, libelle, page, _ = coupe if (coupe and not vide) else candidates[0]
        if cle(actuel) == cle(libelle) and (l.get("document_id") or "").strip():
            continue
        if not vide and not coupe and (l.get("document_id") or "").strip():
            if page == page_liste:
                ecarts.append((l["sigle"], actuel, libelle, page))
            continue
        ou = ("Organisation du ministère" if page == page_liste else "Texte") + f", p. PDF {page}"
        changements.append((l["sigle"], actuel, libelle, ou))
        l["libelle"], l["document_id"], l["localisation"] = libelle, DOCUMENT_ID, ou
    for l in lignes:                                     # sans libellé dans l'Annuaire : le sigle sert de libellé
        if (l.get("libelle") or "").strip() in ("", M):
            l["libelle"] = l["sigle"].strip()
    absentes = [m[0] for k, m in mentions.items() if m[0][2] == page_liste and k not in vus]
    return changements, ecarts, absentes


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--pdf", default=None, help="chemin de l'Annuaire statistique 2023 (défaut : dossier sources/ ou dossier du script)")
    a.add_argument("--table", default=str(DOSSIER / "09_organisations.csv"))
    a.add_argument("--ecrire", action="store_true", help="écrit la table ; sans cette option, le script montre seulement les changements")
    a.add_argument("--ajouter", action="store_true", help="ajoute aussi les structures de la page d'organisation absentes de la table (sigle de 3 lettres ou plus)")
    args = a.parse_args()
    pdf = Path(args.pdf) if args.pdf else trouver_annuaire()
    if not pdf or not pdf.exists():
        sys.exit("ERREUR : Annuaire statistique 2023 introuvable. Indiquez-le avec --pdf \"chemin du fichier\".")
    with outils_csv.ouvrir_csv(args.table) as f:
        lecteur = csv.DictReader(f, delimiter=";")
        colonnes, lignes = lecteur.fieldnames, list(lecteur)
    mentions, page_liste = lire_annuaire(pdf)
    changements, ecarts, absentes = completer(lignes, mentions, page_liste)
    print(f"{pdf.name} : {len(mentions)} mentions « libellé (SIGLE) » lues ; page d'organisation : p. PDF {page_liste or M}.")
    print(f"\nLibellés complétés ({len(changements)}) :")
    for sigle, avant, apres, ou in changements:
        print(f"  {sigle:<12} {avant!r}\n  {'':<12} -> {apres!r}  ({ou})")
    print(f"\nLibellés déjà sourcés, différents de l'Annuaire, laissés tels quels ({len(ecarts)}) :")
    for sigle, avant, apres, page in ecarts:
        print(f"  {sigle:<12} table : {avant!r} ; Annuaire p. PDF {page} : {apres!r}")
    print(f"\nStructures de la page d'organisation absentes de la table ({len(absentes)}) :")
    for sigle, libelle, page, genre in absentes:
        ajoute = args.ajouter and len(cle(sigle)) >= 3
        print(f"  {sigle:<12} {libelle}" + ("  (ajoutée)" if ajoute else ""))
        if ajoute:
            lignes.append({**{c: "" for c in colonnes}, "code": re.sub(r"[^A-Z0-9]+", "_", sigle.upper()), "sigle": sigle, "libelle": libelle,
                           "type": genre or "AUTRE", "rattachement": "MTDPCE", "etat": "ACTUEL", "filtre_perimetre": "NON",
                           "document_id": DOCUMENT_ID, "localisation": f"Organisation du ministère, p. PDF {page}"})
    restants = [l["sigle"] for l in lignes if (l.get("libelle") or "").strip() in ("", M) or cle(l["libelle"]) == cle(l["sigle"])]
    print(f"\nSigles que l'Annuaire ne développe pas (le sigle sert de libellé) : {', '.join(restants) or 'aucun'}")
    if not args.ecrire:
        print("\nRien n'a été écrit. Relancez avec --ecrire pour mettre à jour la table.")
        return
    with open(args.table, "w", encoding="utf-8-sig", newline="") as f:
        ecrivain = csv.DictWriter(f, fieldnames=colonnes, delimiter=";", lineterminator="\r\n")
        ecrivain.writeheader()
        ecrivain.writerows(lignes)
    print(f"\n{Path(args.table).name} mis à jour. Ensuite : python lancer.py --rapprocher --charger")


if __name__ == "__main__":
    main()
