# -*- coding: utf-8 -*-
"""
Lecture des fichiers CSV modifiables à la main (09_organisations.csv, fichiers de décisions, 11_fiches_internationales.csv).

Un CSV ne dit pas dans quel codage il est écrit, et chaque logiciel a le sien : UTF-8 pour le Bloc-notes et VS Code,
UTF-8 avec marque d'ordre (BOM) pour Excel « CSV UTF-8 », Windows-1252 pour Excel « CSV ». ouvrir_csv accepte les trois,
ligne par ligne si un fichier les mélange.

Des accents déjà détruits à l'enregistrement (caractère de remplacement « � ») ne peuvent pas être devinés : le fichier est
alors refusé avec un message qui dit quoi faire, plutôt que de charger des libellés abîmés dans le référentiel.
"""
import io
import pathlib
import sys

CONSEIL = ("Repartir de la dernière copie saine, la modifier, puis l'enregistrer au format « CSV UTF-8 (délimité par des "
           "points-virgules) » dans Excel, ou avec le Bloc-notes ou VS Code.")


def ouvrir_csv(chemin, strict=True):
    """Texte du fichier, prêt pour csv.reader ou csv.DictReader (s'utilise comme open : « with ouvrir_csv(chemin) as f »).
    strict : arrêt du programme si des accents ont été détruits ; False : le texte est rendu tel quel (lecture par l'API)."""
    lignes = []
    for brute in pathlib.Path(chemin).read_bytes().splitlines(keepends=True):
        try:
            lignes.append(brute.decode("utf-8"))
        except UnicodeDecodeError:
            lignes.append(brute.decode("cp1252", "replace"))
    texte = "".join(lignes).lstrip("\ufeff")
    abimees = [n for n, ligne in enumerate(texte.splitlines(), 1) if "\ufffd" in ligne or "ï¿½" in ligne]
    if abimees and strict:
        sys.exit(f"ERREUR : {pathlib.Path(chemin).name} : les accents ont été détruits à l'enregistrement (lignes "
                 f"{', '.join(map(str, abimees[:12]))}{'…' if len(abimees) > 12 else ''}). Le fichier n'est pas utilisé. {CONSEIL}")
    return io.StringIO(texte, newline="")
