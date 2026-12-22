# Grille de conformité

Chaque exigence est reliée à l'endroit où elle est mise en œuvre et au test automatique qui la vérifie. État : `Conforme`, `Partiel` (la structure existe, les sources ne permettent pas de tout remplir) ou `Non couvert`.

## A. Exigences d'un référentiel d'indicateurs

| Exigence | Mise en œuvre | Vérification | État |
|---|---|---|---|
| Identifiant unique et immuable | `registre_ids.json`, table `indicateur_alias` | `test_registre_des_identifiants_coherent`, `test_double_extraction_memes_identifiants` | Conforme |
| Un concept = un indicateur | Section 0 du script 05 (4 règles), `10_dedoublonnage_decisions.csv` | `tests/test_dedoublonnage.py` | Conforme, 16 paires voisines à arbitrer |
| Libellé standardisé et neutre | Nettoyage du libellé ; contrôles `LIBELLE_NON_NEUTRE` et `INDICATEUR_FOURRE_TOUT` | `test_dedoublonnage.py` (fiche méthodologique) | Conforme (0 libellé non neutre, 39 à préciser) |
| Définition | Champ `definition` et son statut | `test_fiche_champs_sdmx_minimaux` | Partiel (27 sur 727) |
| Formule, numérateur, dénominateur | `formule_math`, `numerateur`, `denominateur` | idem | Partiel (déduits pour 43) |
| Unité de mesure | `UNIT_MEASURE`, liste `cl_unit_measure` | `test_chaque_code_existe_dans_sa_liste_de_codes` | Conforme (83 `[MANQUANT]`) |
| Périodicité | `FREQ`, liste `cl_freq` | idem | Conforme |
| Désagrégation (zone, sexe, âge) | Table `indicateur_desagregation`, dimensions des observations | `test_fiche_champs_sdmx_minimaux` | Conforme |
| Source officielle et traçabilité | Document et emplacement sur chaque valeur | `test_chaque_observation_remonte_a_un_indicateur_et_a_une_source` | Conforme |
| Niveau de résultat | Impact, Effet, Produit, Activité, Intrant, Statistique | `test_dedoublonnage.py` | Conforme, 86 reclassements proposés non appliqués |
| Sens d'évolution, agrégation temporelle | Déduits avec la règle appliquée | idem | Partiel (sens : 494 sur 727 ; agrégation : 653) |
| Délai de publication, limites méthodologiques | Champs présents | | Non couvert (absent des sources) |
| Structure responsable, responsable de collecte | `structure_responsable`, `responsable_collecte` | `test_ancrages_de_la_fiche` | Conforme (collecte résolue pour 712) |
| Rattachement aux cadres stratégiques | `indicateur_ancrage`, chaîne Activité, Action, Programme, Effet du PND, Cible ODD | `test_chaine_de_rattachement`, `test_chaine_de_rattachement_distingue_explicite_et_deduit` | Conforme, liens déduits signalés |
| Niveau de planification (Loi n°034-2018/AN) | `niveau_planification` par indicateur et par ancrage | `test_niveau_planification_present_sur_chaque_indicateur` | Conforme |
| Arbitrage des valeurs contradictoires | `historique_conflits` (le document le plus récent fait foi) | `test_dedoublonnage.py` | Conforme |
| Validation humaine des déductions | Statut `DEDUIT`, fichiers d'arbitrage, écrans « Validation des rapprochements » et « Validation du dédoublonnage » | `test_valider_rejeter_puis_remettre_a_l_etude` | Conforme |
| Score de complétude | `completude`, vue `v_completude` | `test_dedoublonnage.py` | Conforme (moyenne 50,6 %) |
| Critères SMART | | | Non couvert |

## B. Exigences SDMX

| Exigence | Mise en œuvre | Vérification | État |
|---|---|---|---|
| Séparation concepts, listes de codes, données | Tables `cl_*`, `indicateur`, `serie`, `observation` | `test_chaque_code_existe_dans_sa_liste_de_codes` (10 colonnes) | Conforme |
| Clé de série unique | Clé primaire sur les six dimensions de l'observation | `test_cle_de_serie_unique_et_periode_bien_formee` | Conforme |
| `TIME_PERIOD` normalisé | Année, semestre, trimestre ou mois | idem | Conforme |
| Valeur manquante déclarée | `OBS_STATUS = O` | `test_valeur_manquante_porte_le_statut_o` | Conforme |
| Codes transversaux | `_T` (total), zones ISO 3166-2 | `test_api.py` (structure du message) | Conforme |
| Alignement sur les listes officielles | `cl_correspondance` : 40 identiques, 1 en correspondance, 15 locaux déclarés | `GET /listes-de-codes` | Conforme |
| Message SDMX-JSON 2.0.0 | `GET /sdmx/data/{id}` | `test_sdmx_structure_du_message` | Conforme |
| Fichier SDMX-CSV | `GET /sdmx/export.csv` | `test_export_sdmx_csv_complet` (une ligne par observation) | Conforme |
| Une ventilation est une dimension, pas un indicateur | Dédoublonnage : variante désagrégée fondue, code porté par `VENTILATION` | `tests/test_dedoublonnage.py` | Conforme |
| Structure de données publiée (DSD en SDMX-ML) | | | Non couvert : la structure est décrite par le schéma JSON et le SQL |

## C. Exigences de l'API

| Exigence | Mise en œuvre | Vérification | État |
|---|---|---|---|
| Contrat documenté | OpenAPI généré (`/docs`, `/openapi.json`), modèles de réponse typés | `test_domaines_de_la_base_dans_la_liste_fermee` | Conforme |
| Paramètres validés | Listes fermées (domaine, niveau, décision), motifs sur les identifiants et les périodes | `test_domaine_hors_liste_refuse`, `test_fiche_identifiant_mal_forme_refuse` | Conforme |
| Lecture seule par défaut | Connexions du pool en lecture seule | `test_api_en_lecture_seule` | Conforme |
| Écriture limitée et tracée | `PATCH /gouvernance/liens` et `PATCH /gouvernance/dedoublonnage`, jeton facultatif, décision écrite dans le fichier d'arbitrage | `test_decision_refusee_sur_lien_inconnu_ou_du_pilote` | Conforme |
| Requêtes paramétrées | Aucune valeur d'utilisateur insérée dans le texte SQL | Relecture du code | Conforme |
| Pagination | `limite`, `decalage` | `test_pagination`, `test_limite_hors_bornes_refusee` | Conforme |
| Codes d'erreur explicites | 404, 409, 422, 503 avec la cause | `test_fiche_inconnue_404`, `test_sdmx_inconnu_404` | Conforme |
| Cache HTTP | `Cache-Control` sur les lectures réussies | `test_entete_cache_control` | Conforme |
| Performance des lectures | Index, dont `ix_obs_serie_periode` | `test_index_de_lecture_par_serie_et_periode` | Conforme |
| Authentification des lecteurs, HTTPS | | | Non couvert : API locale (`127.0.0.1`) |

## D. Exigences de l'assistant (IA)

| Exigence | Mise en œuvre | Vérification | État |
|---|---|---|---|
| Souveraineté des données | Modèle local Ollama, aucune requête sortante | Relecture du code | Conforme |
| Aucun chiffre produit par le modèle | Séries et cibles lues et affichées par le programme | `test_reponse_sans_chiffre_du_modele_les_donnees_restent` | Conforme |
| Calculs déterministes | `calculs_performance`, outil `calculer_performance` | `test_calculs_exacts`, `test_pourcentage_calcule_par_le_programme_accepte_par_le_controle` | Conforme |
| Détection des chiffres inventés | `controler`, relance corrective, retrait du commentaire | `test_chiffre_invente_99999_retire_par_le_coupe_circuit`, `test_pourcentage_calcule_par_le_modele_refuse` | Conforme |
| Pertinence de la réponse | Tri obligatoire des indicateurs candidats par le modèle | `test_question_hors_champ_message_informatif_sans_serie` | Conforme |
| Refus de répondre sans donnée | Message informatif, aucune série | `test_aucune_donnee_message_impose_et_rien_d_autre` | Conforme |
| Comportement en cas de panne du modèle | Message d'indisponibilité ; les données déjà lues restent | `test_modele_injoignable_aucune_serie`, `test_modele_en_panne_les_donnees_restent` | Conforme |
| Reproductibilité | Température 0, graine fixe | `test_parametres_envoyes_au_modele` | Conforme |
| Traçabilité | Journal des requêtes sous chaque réponse | `test_outil_demande_par_le_modele_execute_et_journalise` | Conforme |
| Évaluation sur le modèle réel | `tests/test_modele_reel.py` (10 questions) | À exécuter sur le poste équipé d'Ollama | À faire |
