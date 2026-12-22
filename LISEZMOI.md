# Référentiel national d'indicateurs de développement : MTDPCE

Système complet, du document source à l'assistant décisionnel : extraction des indicateurs, référentiel unique aligné SDMX, base PostgreSQL, API, tableau de bord et assistant local. Périmètre : les indicateurs du ministère chargé de la transition digitale, des postes et des communications électroniques (MTDPCE) du Burkina Faso.

Versions : données 3.4.0, modèle (schéma JSON et SQL) 1.7.1, API 1.10.0.

## 1. Vue d'ensemble

```
 10 documents sources (PND, PAM, PTA 2025 et 2026, PS-ITCH, PS-CSM, Annuaires et Tableaux de bord 2022 et 2023)
        |
        |  00_extraction_et_filtrage_mtdpce.py      règles métier : config_metier.json, 09_organisations.csv
        v
 02_referentiel_mtdpce.json                         820 indicateurs du MTDPCE (1 112 extraits, 292 hors périmètre)
        |
        |  05_reconciliation_semantique.py          arbitrages : 10_dedoublonnage_decisions.csv, reconciliation_decisions.csv
        v
 referentiel_reconcilie.json                        727 indicateurs, 8 954 observations, 1 601 cibles
        |
        |  01_charger_postgres.py                   modèle : 03_referentiel_postgresql.sql (schéma rni)
        v
 PostgreSQL  --->  02_api_referentiel.py  --->  04_dashboard_gouvernemental.py
                   (FastAPI, port 8000)         (Streamlit, port 8501)
                           |
                           +---------------->  03_agent_gouvernemental.py (modèle local Ollama, hors ligne)
```

Les numéros des scripts sont des noms, pas l'ordre d'exécution. L'ordre est celui du schéma : 00, 05, 01, puis 02, 03 et 04, que `lancer.py` enchaîne.

## 2. Installation

1. Python 3.11 ou plus récent (mis au point avec Python 3.13) : `pip install -r requirements.txt`. Les versions des bibliothèques y sont fixées : ce sont celles avec lesquelles les résultats ont été vérifiés.
2. PostgreSQL 14 ou plus récent : créer la base `referentiel_national`, puis y exécuter `03_referentiel_postgresql.sql` (pgAdmin ou `psql -f`).
3. Copier `env.exemple` sous le nom `.env` et y écrire le mot de passe PostgreSQL (ou laisser `lancer.py` le demander).
4. Assistant : installer Ollama, puis `ollama pull qwen2.5:7b`. Le reste fonctionne sans lui.
5. Pour refaire l'extraction seulement : placer les 10 fichiers sources dans le sous-dossier `sources/`.

## 3. Utilisation

| Besoin | Commande |
|---|---|
| Tout lancer (API puis tableau de bord) | `python lancer.py` |
| Recharger la base à partir de `referentiel_reconcilie.json` | `python lancer.py --charger` |
| Relire les sources après une modification de `config_metier.json` | `python lancer.py --extraire --charger` (environ 3 minutes) |
| Appliquer les décisions saisies dans un fichier d'arbitrage | `python lancer.py --rapprocher --charger` |
| Exécuter les tests automatiques | `python lancer.py --tests` |
| Vérifier que le mémoire et le code disent la même chose | `python mesures_memoire.py` (ni base ni modèle nécessaires) |
| Lancer l'API seule | `python lancer.py --sans-dashboard` |
| Interroger l'assistant dans le terminal | `python 03_agent_gouvernemental.py` |

Les sorties de l'extraction et du rapprochement sont déjà dans le dossier : une première mise en route ne demande que `python lancer.py --charger`.
Sur une base déjà créée, le chargement ajoute lui-même les tables, colonnes, vues et index des versions 1.4.0 à 1.7.1.

## 4. Rôle de chaque fichier

### Programmes

| Fichier | Rôle |
|---|---|
| `00_extraction_et_filtrage_mtdpce.py` | Lit les 10 sources (Excel, Word, PDF), consolide tous les indicateurs, attribue les identifiants, garde le périmètre MTDPCE. |
| `05_reconciliation_semantique.py` | Dédoublonne, rapproche les indicateurs de plan des séries statistiques, construit les ancrages et la fiche méthodologique. |
| `01_charger_postgres.py` | Vide puis recharge la base en une transaction et compare le contenu au JSON. |
| `02_api_referentiel.py` | API de lecture (deux écritures : la décision sur un lien proposé et la décision sur une paire du dédoublonnage). Documentation interactive sur `/docs`. |
| `03_agent_gouvernemental.py` | Assistant décisionnel local : il interroge l'API, le programme restitue les chiffres, le modèle ne fait que trier et commenter. |
| `04_dashboard_gouvernemental.py` | Tableau de bord à trois onglets, et deux écrans de validation (rapprochements, dédoublonnage) choisis dans la colonne de gauche. |
| `lancer.py` | Vérifie la configuration et enchaîne les étapes. |
| `mesures_memoire.py` | Recalcule les chiffres cités dans le mémoire (chapitres 2 à 4) et les compare au code et aux données ; écrit `CONCORDANCE_MEMOIRE.md`. |
| `tests/` | 105 tests automatiques (voir la section 9). |

### Modèle et configuration

| Fichier | Rôle |
|---|---|
| `02_modele_referentiel.schema.json` | Schéma JSON du référentiel : chaque sortie est validée contre lui. |
| `03_referentiel_postgresql.sql` | Modèle relationnel : listes de codes, indicateurs, séries, observations, cadres stratégiques, vues d'exploitation. |
| `config_metier.json` | Règles métier de l'extraction, modifiables sans toucher au code : identifiants et libellés validés, équivalences, liens validés, règles d'alignement sur le PND et les ODD. |
| `11_fiches_internationales.csv` | Fiches des indicateurs internationaux (cadre mondial des ODD, métadonnées de l'ONU) : dénomination, définition, formule, unité, organisme de suivi, adresse de la source. Un indicateur national qui correspond à l'un d'eux est affiché avec ces informations. Table modifiable : une ligne par indicateur international. |
| `outils_csv.py` | Lecture des fichiers CSV modifiables à la main, quel que soit le logiciel qui les a enregistrés (UTF-8, Excel « CSV UTF-8 », Excel « CSV »). Refuse avec un message clair un fichier dont les accents ont été détruits. Après une modification de `09_organisations.csv` : `python lancer.py --rapprocher --charger`. Dans Excel, enregistrer au format « CSV UTF-8 ». |
| `libelles_organisations.py` | Complète les libellés de `09_organisations.csv` à partir des mentions « libellé (SIGLE) » de l'Annuaire statistique 2023 (page d'organisation du ministère et texte). `python libelles_organisations.py` montre les changements, `--ecrire` les enregistre, `--ajouter` ajoute les structures absentes. Un libellé déjà sourcé n'est pas modifié. |
| `09_organisations.csv` | Institutions, sigles successifs du ministère et structures qui relèvent de son périmètre. |
| `registre_ids.json` | Registre des identifiants attribués. À conserver : il garantit qu'un identifiant ne change jamais d'une exécution à l'autre. |
| `env.exemple` | Modèle du fichier `.env` (connexion PostgreSQL, modèle Ollama, jeton d'administration facultatif). |

### Données produites

| Fichier | Contenu |
|---|---|
| `01_tous_indicateurs_consolides.json` et `.xlsx` | Les 1 112 indicateurs extraits, tous ministères confondus (contrôle de l'extraction). |
| `02_referentiel_mtdpce.json` et `.xlsx` | Les 820 indicateurs du MTDPCE avant dédoublonnage ; feuilles de contrôle des écartés. |
| `referentiel_reconcilie.json` | Le référentiel final chargé dans la base. |
| `01_cartographie_sources.csv` | Ce que chaque source apporte au référentiel. |
| `06_observations_ecartees.csv` | Valeurs dérivées lues dans les tableaux (variations, parts), tracées mais non reprises comme observations. |
| `07_fiches_indicateurs_effet.csv` | Fiche de métadonnées des 27 indicateurs d'effet. |
| `08_regions_2025_correspondance.csv` | Les 17 régions citées par le PND ; correspondance avec les 13 anciennes absente des sources. |
| `reconciliation_liens.csv` | Tous les liens entre indicateurs de plan et séries, avec leur score. |

### Fichiers d'arbitrage (remplis par l'administrateur du référentiel)

| Fichier | Décision attendue | Effet |
|---|---|---|
| `reconciliation_decisions.csv` | `VALIDE` ou `REJETE` pour chaque lien proposé (11 à trancher). Se remplit aussi depuis l'écran « Validation des rapprochements » (colonne de gauche). | Un lien validé ouvre le calcul du taux d'exécution et fait hériter la série du rattachement de l'indicateur de plan. |
| `10_dedoublonnage_decisions.csv` | `FUSIONNER` ou `DISTINCT` (16 paires voisines à trancher ; `DISTINCT` défait aussi une fusion automatique). | Deux identifiants sont fondus ou maintenus séparés. |

Ces fichiers sont relus à chaque rapprochement et les décisions saisies ne sont jamais perdues.

## 5. Règles du référentiel

- Sources : uniquement les 10 documents du projet. Une métadonnée absente des sources vaut `[MANQUANT]` ; rien n'est inventé.
- Statut de chaque métadonnée : `SOURCE_DIRECTE`, `DEDUIT` (avec la règle appliquée), `HERITE`, `NON_APPLICABLE` ou `MANQUANT`.
- Identifiant `BF_<AGENCE>_<DOMAINE>_<NNN>`, immuable. Un identifiant retiré par le dédoublonnage reste un alias : l'API renvoie la fiche de l'indicateur qui l'a absorbé.
- Un concept statistique = un indicateur. Une ventilation (opérateur, sexe, âge, région) est une dimension des observations, pas un nouvel indicateur.
- Un indicateur, plusieurs ancrages : il est rattaché à chaque cadre qui le porte (PND, politiques sectorielles, PAM, PTA), avec son rôle et son niveau de planification.
- Niveau de planification selon la Loi n°034-2018/AN : stratégique (PND, politiques sectorielles), opérationnel (PAM, PTA) ; les séries statistiques sans rattachement sont `HORS_PLANIFICATION`.
- Valeurs contradictoires entre deux documents : le plus récent fait foi, l'autre valeur est conservée dans l'historique des conflits.
- Toute valeur garde sa provenance : document et emplacement (feuille et ligne, tableau et page).

## 6. Conformité SDMX

| Élément | Mise en œuvre |
|---|---|
| Flux de données | `BF_MTDPCE:DF_RNI(1.0)` |
| Dimensions | `FREQ`, `REF_AREA`, `INDICATOR`, `SERIES`, `SEX`, `AGE`, `VENTILATION` (dimension locale), `TIME_PERIOD` |
| Mesure | `OBS_VALUE` |
| Attributs | `UNIT_MEASURE`, `UNIT_MULT`, `OBS_STATUS`, `COMMENT_OBS`, `NIVEAU_PLANIFICATION`, `SERIES_MATCH`, `SOURCE_DETAIL` |
| Listes de codes | Tables `cl_*` ; chaque code d'une observation y est contraint par clé étrangère. Total `_T`, zones ISO 3166-2 (`BF`, `BF-01` à `BF-13`). |
| Correspondance officielle | `GET /listes-de-codes` : 40 codes identiques aux listes officielles (SDMX, IAEG-SDGs, ISO), 1 en correspondance, 15 locaux déclarés comme tels. |
| Valeur manquante | `OBS_VALUE` vide et `OBS_STATUS = O` |
| Formats d'échange | SDMX-JSON 2.0.0 (`GET /sdmx/data/{id}`) et SDMX-CSV 1.0 (`GET /sdmx/export.csv`), lus dans la vue `v_sdmx_observation` |
| Champs minimaux de la fiche | Identifiant, libellé, définition, formule, unité, périodicité, désagrégation (zone, sexe, âge), source officielle |

## 7. API

| Route | Usage |
|---|---|
| `GET /indicateurs` | Recherche (domaine parmi 12 codes, niveau de planification, mots du libellé, agence), paginée |
| `GET /indicateurs/{id_unique}` | Fiche complète : métadonnées, fiche méthodologique, cibles, ancrages, chaîne de rattachement, liens, alertes |
| `GET /sdmx/data/{id_unique}` | Observations en SDMX-JSON 2.0.0 |
| `GET /sdmx/export.csv` | Toutes les observations en SDMX-CSV (filtres : indicateur, domaine, période) |
| `GET /listes-de-codes` | Listes de codes et correspondance avec les listes officielles |
| `GET /organisations` | Institutions et historique des sigles |
| `GET /gouvernance/audit` | Alertes de cohérence, métadonnées manquantes, complétude |
| `GET /gouvernance/execution` | Dernière observation rapportée à la cible (liens validés, même grandeur, même unité) |
| `GET /gouvernance/dedoublonnage` | Identifiants regroupés et paires à trancher |
| `GET /gouvernance/liens` | Liens proposés, validés et rejetés |
| `PATCH /gouvernance/liens` | Décision sur un lien proposé : `VALIDE`, `REJETE` ou `A_REVOIR` |
| `PATCH /gouvernance/dedoublonnage` | Décision sur une paire d'indicateurs proches : `FUSIONNER`, `DISTINCT` ou `A_REVOIR`. Écrit dans `10_dedoublonnage_decisions.csv`, sans toucher la base ; le bouton « Appliquer les décisions au référentiel » rejoue ensuite le rapprochement et le chargement. |

L'API écoute sur `127.0.0.1` et sa connexion courante à la base est en lecture seule. L'écriture sur un lien proposé passe par une connexion distincte, n'accepte que trois décisions et inscrit chaque décision dans `reconciliation_decisions.csv`. L'écriture sur une paire du dédoublonnage ne touche pas la base : elle n'écrit que dans `10_dedoublonnage_decisions.csv`. Pour la protéger, renseigner `RNI_JETON_ADMIN` dans `.env`.
Les lectures réussies portent `Cache-Control: private, max-age=60`.

## 8. Assistant décisionnel : garde-fous

Principe : les chiffres ne passent pas par le modèle.

1. Recherche déterministe : le programme extrait les mots de la question et interroge l'API.
2. Tri de pertinence : le modèle désigne, parmi les indicateurs trouvés, ceux qui répondent à la question. Il ne voit ni ne produit aucun chiffre à cette étape.
3. Restitution : le programme lit les séries et les cibles et les affiche telles quelles.
4. Calculs : taux d'exécution, écart à la cible, écart absolu et taux de variation sont calculés en Python, avec le détail de l'opération. Le modèle les cite, il ne les recalcule pas.
5. Coupe-circuit : un commentaire qui cite un nombre ou un identifiant absent des résultats de l'API est retiré après une relance corrective ; les données officielles restent affichées.

| Cas | Affichage |
|---|---|
| Un ou plusieurs indicateurs retenus | Graphique, tableaux et calculs de ces indicateurs |
| Aucun indicateur retenu (question hors du champ du MTDPCE) | Message informatif, aucune série |
| Ollama arrêté ou modèle absent | Message d'indisponibilité, aucune série |

Tout fonctionne hors ligne : modèle local (température 0, graine fixe), API locale, aucune ressource externe.
Réglages en tête de `04_dashboard_gouvernemental.py` : `AFFICHER_COMMENTAIRE_MODELE` (commentaire du modèle, masqué par défaut), `AFFICHER_JOURNAL` (volet « Traçabilité des sources »), `AGENCE_PERIMETRE`.

## 9. Tests

`python lancer.py --tests` exécute 105 tests ; 94 s'exécutent sans condition.

| Fichier | Ce qui est vérifié |
|---|---|
| `tests/test_api.py` | Recherche, fiche, messages SDMX-JSON, audit, ancrages, chaîne de rattachement, périmètre MTDPCE |
| `tests/test_agent.py` | Recherche déterministe, tri de pertinence, coupe-circuit, modèle en panne (modèle simulé, résultats reproductibles) |
| `tests/test_dedoublonnage.py` | Règles de dédoublonnage, décisions d'arbitrage, alias, fiche méthodologique |
| `tests/test_robustesse.py` | Intégrité SDMX de la base (chaque code existe dans sa liste), export SDMX-CSV, chiffre inventé retiré, calculs exacts, validation des liens aller et retour, registre des identifiants |
| `tests/test_modele_reel.py` | 10 questions posées au vrai modèle. Sur demande : `RNI_MODELE_REEL=1` |

Le test de double extraction (deux exécutions complètes, mêmes identifiants) dure plusieurs minutes et se lance sur demande : `RNI_TEST_EXTRACTION=1`.

## 10. Reproductibilité

Vérifié le 2026-12-22 : le projet déballé dans deux dossiers neufs, avec un environnement Python neuf, redonne deux fois les mêmes fichiers JSON et CSV, à l'octet près, et les mêmes chiffres que le mémoire.

| Condition | Pourquoi |
|---|---|
| Installer les versions de `requirements.txt` | Une autre version de la bibliothèque de lecture des PDF peut lire un tableau autrement. `requirements-verrouille.txt` fixe aussi les dépendances indirectes. |
| Garder `registre_ids.json` | Il fige les identifiants. Sans lui, l'extraction retrouve les mêmes 820 indicateurs, mais une partie change d'identifiant. Le programme l'écrit alors dans le terminal. |
| Garder les fichiers d'arbitrage et `config_metier.json` | Les décisions humaines font partie du résultat. |
| Utiliser les 10 fichiers sources d'origine | Ils sont dans le sous-dossier `sources/` du dépôt. |

Les sorties portent la date du jour de l'exécution. Pour obtenir un fichier identique à l'octet d'un jour à l'autre, fixer la date : variable d'environnement `RNI_DATE_GENERATION=2026-12-18` avant `python lancer.py --extraire`. Les classeurs Excel de contrôle ne sont pas identiques à l'octet (ils portent leur heure de création).

L'assistant : les chiffres affichés viennent du programme et sont reproductibles. Le commentaire du modèle local (température 0, graine fixe) peut varier d'une machine ou d'une version d'Ollama à l'autre.

## 11. Limites connues

- Définition renseignée pour 27 indicateurs sur 727 et formule pour une minorité : les documents de planification ne les donnent pas. Délai de publication et limites méthodologiques : absents des sources.
- Unité `[MANQUANT]` pour 83 indicateurs.
- Taux d'exécution : calculable seulement pour un ancrage qui a un lien validé, la même grandeur et la même unité. 11 liens proposés attendent une décision.
- Les séries s'arrêtent en 2023 et les cibles commencent en 2025 : aucun taux d'exécution à année égale n'est encore possible.
- Tableaux tarifaires de l'Annuaire à trois niveaux d'en-tête (2.5.14 à 2.5.16) : libellés partiels.
- Découpage en 17 régions du PND : aucune table de correspondance avec les 13 anciennes dans les sources, donc aucune série convertie.
- 70 indicateurs relèveraient du niveau Activité et 20 du niveau Intrant : le reclassement est proposé (`niveau_resultat_propose`), non appliqué.
- Environnement de mise au point : Linux, PostgreSQL 16, modèle simulé pour les tests. À confirmer sur le poste de soutenance : Windows, PostgreSQL 19, modèle `qwen2.5:7b`.

`CONCORDANCE_MEMOIRE.md` liste les 116 chiffres du mémoire recalculés à partir du code et des données, avec l'état de chacun.

La grille `CONFORMITE.md` relie chaque exigence (référentiel, SDMX, API, assistant) à sa mise en œuvre et au test qui la vérifie.
