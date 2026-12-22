# Concordance entre le mémoire et le code

Produit par `python mesures_memoire.py`. Chaque chiffre cité dans les chapitres 2 à 4 est recalculé à partir du code et des données.

Affirmations vérifiées : 116. Écarts : 0.

| Chapitre | Ce que dit le mémoire | Valeur du texte | Valeur mesurée | État |
|---|---|---|---|---|
| 2 | Lignes d'indicateurs des dix sources (tableau du corpus) | 1375 | 1375 | OK |
| 2 | Indicateurs extraits, tous ministères | 1112 | 1112 | OK |
| 2 | Indicateurs du MTDPCE avant dédoublonnage | 820 | 820 | OK |
| 2 | Observations avant dédoublonnage | 9201 | 9201 | OK |
| 2 | Seuil de doublon exact | 0.95 | 0.95 | OK |
| 2 | Seuil de variante désagrégée | 0.8 | 0.8 | OK |
| 2 | Seuil de paire à valider | 0.75 | 0.75 | OK |
| 2 | Seuil de similarité des activités (plans) | 0.6 | 0.6 | OK |
| 2 | Champs de la fiche méthodologique | 12 | 12 | OK |
| 2 | Concepts du lexique du métier | 37 | 37 | OK |
| 2 | Règles de synonymie | 16 | 16 | OK |
| 2 | Concepts trop généraux | 14 | 14 | OK |
| 2 | Poids du cosinus et du lexique dans le score | 0.6 / 0.4 | 0.6 / 0.4 | OK |
| 2 | Seuil d'un lien proposé | 0.5 | 0.5 | OK |
| 2 | Cosinus minimal avec concept précis commun | 0.4 | 0.4 | OK |
| 2 | Seuil de la relation identique | 0.85 | 0.85 | OK |
| 2 | Séries au plus par indicateur de plan | 3 | 3 | OK |
| 2 | Seuil de rattachement d'une valeur du PND | 0.45 | 0.45 | OK |
| 2 | Rangs de récence (PTA 2026, PAM, PND, PTA 2025) | 100, 90, 80, 70 | 100, 90, 80, 70 | OK |
| 2 | Rangs de récence (Annuaires et Tableaux de bord 2023, 2022) | 60, 59, 50, 49 | 60, 59, 50, 49 | OK |
| 2 | Tables de la base | 30 | 30 | OK |
| 2 | Vues de la base | 9 | 9 | OK |
| 2 | Mots significatifs gardés par question | 5 | 5.0 | OK |
| 2 | Indicateurs candidats soumis au modèle | 12 | 12.0 | OK |
| 2 | Température et graine du modèle | 0.0 / 0 | 0.0 / 0 | OK |
| 2 | Petits nombres ignorés par le contrôle (jusqu'à) | 12 | 12 | OK |
| 2 | Types de calcul de l'agent | 5 | 5 | OK |
| 3 | Lignes de 00_extraction_et_filtrage_mtdpce.py | 2442 | 2442 | OK |
| 3 | Lignes de 05_reconciliation_semantique.py | 1558 | 1558 | OK |
| 3 | Lignes de 01_charger_postgres.py | 654 | 654 | OK |
| 3 | Lignes de 02_api_referentiel.py | 1830 | 1830 | OK |
| 3 | Lignes de 03_agent_gouvernemental.py | 1098 | 1098 | OK |
| 3 | Lignes de 04_dashboard_gouvernemental.py | 1681 | 1681 | OK |
| 3 | Lignes de lancer.py | 243 | 243 | OK |
| 3 | Lignes de outils_csv.py | 34 | 34 | OK |
| 3 | Lignes de libelles_organisations.py | 165 | 165 | OK |
| 3 | Lignes de 02_modele_referentiel.schema.json | 1715 | 1715 | OK |
| 3 | Routes de l'interface de programmation | 12 | 12 | OK |
| 3 | Outils de l'agent | 5 | 5 | OK |
| 3 | Allers et retours au plus entre le modèle et les outils | 10 | 10.0 | OK |
| 3 | Taille maximale d'un résultat d'outil (caractères) | 6000 | 6000.0 | OK |
| 3 | Taille du contexte du modèle (jetons) | 8192 | 8192.0 | OK |
| 3 | Nœuds des cadres stratégiques | 593 | 593 | OK |
| 3 | Tests automatiques | 105 | 105 | OK |
| 3 | Exemple RESINA : complétude de la fiche | 50.0 | 50.0 | OK |
| 3 | Exemple RESINA : valeur de référence 2024 | 104 | 104 | OK |
| 3 | Exemple RESINA : cible cumulée 2028 | 240 | 240 | OK |
| 3 | Exemple RESINA : valeur observée en 2023 | 117 | 117 | OK |
| 3 | Exemple RESINA : rapport à la cible cumulée (%) | 48.8 | 48.8 | OK |
| 4 | Indicateurs du référentiel | 727 | 727 | OK |
| 4 | Séries statistiques / indicateurs de plan | 255 / 472 | 255 / 472 | OK |
| 4 | Observations | 8954 | 8954 | OK |
| 4 | Cibles et valeurs de référence | 1601 | 1601 | OK |
| 4 | Cibles annuelles, références, cumulées, finales | 815, 549, 209, 28 | 815, 549, 209, 28 | OK |
| 4 | Ancrages | 1332 | 1332 | OK |
| 4 | Niveaux : stratégique, opérationnel, hors planification | 43, 455, 229 | 43, 455, 229 | OK |
| 4 | Domaines GOV, INF, NUM, TEL, POS, SEC, MON | 194, 140, 96, 86, 76, 47, 45 | 194, 140, 96, 86, 76, 47, 45 | OK |
| 4 | Observations ventilées (hors total) | 5922 | 5922 | OK |
| 4 | Observations régionales | 1529 | 1529 | OK |
| 4 | Observations ventilées par sexe | 435 | 435 | OK |
| 4 | Première et dernière année des séries | 2012 - 2023 | 2012 - 2023 | OK |
| 4 | Années couvertes par une série (médiane) | 7 | 7 | OK |
| 4 | Séries de dix années ou plus | 76 | 76 | OK |
| 4 | Codes identiques, en correspondance, locaux | 40, 1, 15 | 40, 1, 15 | OK |
| 4 | Identifiants fondus / groupes | 93 / 56 | 93 / 56 | OK |
| 4 | Doublons exacts / variantes désagrégées | 36 / 57 | 36 / 57 | OK |
| 4 | Observations redondantes / conflits à la fusion | 168 / 79 | 168 / 79 | OK |
| 4 | Paires à valider | 16 | 16 | OK |
| 4 | Fusions parmi les séries / parmi les plans | 72 / 21 | 72 / 21 | OK |
| 4 | Personnel du ministère : identifiants fondus, observations reprises, redondantes, conflits | 5, 661, 91, 2 | 5, 661, 91, 2 | OK |
| 4 | Groupes de même libellé normalisé restants / indicateurs concernés | 8 / 18 | 8 / 18 | OK |
| 4 | Observations sans source | 0 | 0 | OK |
| 4 | Cibles sans source | 0 | 0 | OK |
| 4 | Libellés d'origine / sans source | 1067 / 0 | 1067 / 0 | OK |
| 4 | Observations par document (Annuaire 2023, 2022, Tableau de bord 2023, 2022) | 7222, 1300, 330, 102 | 7222, 1300, 330, 102 | OK |
| 4 | Valeurs écartées / indicateurs touchés | 273 / 43 | 273 / 43 | OK |
| 4 | Valeurs écartées sans règle ou sans source | 0 | 0 | OK |
| 4 | Conflits Annuaire 2023 / Annuaire 2022 | 167 | 167 | OK |
| 4 | Conflits Annuaire 2022 / Tableau de bord 2022 | 15 | 15 | OK |
| 4 | Conflits entre plans (PTA 2026 / PAM, PAM / PTA 2025) | 7, 5 | 7, 5 | OK |
| 4 | Conflits portant sur des observations | 261 | 261 | OK |
| 4 | Indicateurs de plan / livrables écartés / comparés | 472 / 219 / 253 | 472 / 219 / 253 | OK |
| 4 | Liens proposés / dont identiques / indicateurs de plan concernés | 27 / 3 / 15 | 27 / 3 / 15 | OK |
| 4 | Liens posés à la main, hors ceux que la fusion RESINA a réunis aux propositions | 10 | 10 | OK |
| 4 | Liens au total / indicateurs de plan liés / séries liées | 37 / 18 / 26 | 37 / 18 / 26 | OK |
| 4 | Répartition des scores par tranche (25 liens encore notés ; les 2 liens RESINA, de scores 1 et 0,907, ne le sont plus) | 3, 8, 4, 7, 3 | 3, 8, 4, 7, 3 | OK |
| 4 | Décisions sur les 27 liens : validés / rejetés / sans décision | 16 / 0 / 11 | 16 / 0 / 11 | OK |
| 4 | Liens validés par tranche de score (hors les 2 liens RESINA) | 0, 0, 4, 7, 3 | 0, 0, 4, 7, 3 | OK |
| 4 | Liens validés : dont identiques / indicateurs de plan / séries | 3 / 10 / 13 | 3 / 10 / 13 | OK |
| 4 | Score le plus bas validé / le plus haut sans décision | 0.729 / 0.694 | 0.729 / 0.694 | OK |
| 4 | Liens du référentiel : validés / encore proposés | 26 / 11 | 26 / 11 | OK |
| 4 | Essai du modèle réel : questions / commentaires conformes / retirés / questions bloquées | 10 / 7 / 1 / 2 | 10 / 7 / 1 / 2 | OK |
| 4 | Essai du modèle réel : indicateurs restitués par question | 2, 1, 1, 1, 2, 3, 1, 0, 0, 0 | 2, 1, 1, 1, 2, 3, 1, 0, 0, 0 | OK |
| 4 | Paires tranchées par une personne : fusionnées / gardées distinctes | 12 / 6 | 12 / 6 | OK |
| 4 | Paires de doublons restant à trancher | 16 | 16 | OK |
| 4 | Fusions décidées : observations reprises / redondantes / valeurs écartées | 43 / 14 / 75 | 43 / 14 / 75 | OK |
| 4 | Valeurs écartées par la fusion des abonnements mobiles (SYN_021) / des tarifs (TEL_097) | 70 / 5 | 70 / 5 | OK |
| 4 | Conflits entre deux tableaux de l'Annuaire 2023 | 77 | 77 | OK |
| 4 | Liens posés à la main que le score retrouve (plus les 2 liens RESINA : 5 sur 12) | 3 / 10 | 3 / 10 | OK |
| 4 | Valeurs de référence du PND rattachées / indicateurs | 17 / 9 | 17 / 9 | OK |
| 4 | Complétude moyenne, minimale, maximale (%) | 50.6, 16.7, 66.7 | 50.6, 16.7, 66.7 | OK |
| 4 | Indicateurs par nombre de champs renseignés (2 à 8) | 3, 14, 24, 150, 234, 298, 4 | 3, 14, 24, 150, 234, 298, 4 | OK |
| 4 | Part des fiches renseignées par champ (%) | 91.7, 89.8, 89.8, 88.6, 75.2, 68.0, 64.5, 35.1, 3.7, 1.0, 0.0, 0.0 | 91.7, 89.8, 89.8, 88.6, 75.2, 68.0, 64.5, 35.1, 3.7, 1.0, 0.0, 0.0 | OK |
| 4 | Définitions / formules renseignées | 27 / 7 | 27 / 7 | OK |
| 4 | Définitions écrites pour l'indicateur / d'un concept voisin | 12 / 15 | 12 / 15 | OK |
| 4 | Unité écrite / déduite / manquante | 433 / 211 / 83 | 433 / 211 / 83 | OK |
| 4 | Périodicité déduite / manquante | 667 / 60 | 667 / 60 | OK |
| 4 | Libellés trop généraux / reclassements proposés (activité, intrant) | 39 / 69, 17 | 39 / 69, 17 | OK |
| 4 | Grille : exigences, conformes, partielles, non couvertes, à faire | 49, 41, 3, 4, 1 | 49, 41, 3, 4, 1 | OK |
| 4 | Codes d'organisme dans l'extraction nationale / indicateurs sans ministère identifié | 37 / 40 | 37 / 40 | OK |
| 4 | Organisations / dont libellé réduit au sigle | 35 / 3 | 35 / 3 | OK |
| 4 | Lignes de la table des organisations / avec un document source | 43 / 40 | 43 / 40 | OK |
| 4 | Fiches internationales (indicateurs ODD) | 3 | 3 | OK |
| 4 | Indicateurs avec une cible ODD / avec un indicateur ODD proposé | 325 / 8 | 325 / 8 | OK |
| 3 | Lignes de la cartographie des sources / régions de la table des régions | 11 / 17 | 11 / 17 | OK |
| 3 | config_metier : identifiants figés, libellés validés, équivalences, liens validés, règles PND, programmes, ODD, définitions | 11, 10, 2, 12, 10, 3, 4, 7 | 11, 10, 2, 12, 10, 3, 4, 7 | OK |
