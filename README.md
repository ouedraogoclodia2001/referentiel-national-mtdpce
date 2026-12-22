# Référentiel national d'indicateurs de développement : cas du MTDPCE

Chaîne complète, du document source à l'assistant décisionnel : extraction des indicateurs de 10 documents officiels, référentiel unique aligné sur SDMX, base PostgreSQL, API, tableau de bord et assistant local. Périmètre : le ministère chargé de la transition digitale, des postes et des communications électroniques (MTDPCE) du Burkina Faso.

État du référentiel : 727 indicateurs, 255 séries statistiques, 8 954 observations, 1 601 cibles.

## Mise en route

```
pip install -r requirements.txt
```

1. Créer la base PostgreSQL `referentiel_national` et y exécuter `03_referentiel_postgresql.sql`.
2. Copier `env.exemple` sous le nom `.env` et y écrire le mot de passe PostgreSQL. Ce fichier reste sur le poste.
3. `python lancer.py --charger` charge le référentiel et lance l'API puis le tableau de bord.
4. `python lancer.py --tests` exécute les tests automatiques.

Le guide complet est dans [LISEZMOI.md](LISEZMOI.md) : rôle de chaque fichier, règles du référentiel, conformité SDMX, API, garde-fous de l'assistant, reproductibilité, limites. La grille [CONFORMITE.md](CONFORMITE.md) relie chaque exigence à sa mise en œuvre et à son test.

## Documents sources

Les 10 documents sources, publics, sont dans le dossier `sources/` (liste : [sources/LISEZMOI.md](sources/LISEZMOI.md)). `python lancer.py --extraire` refait l'extraction à partir d'eux ; les fichiers qu'elle produit sont aussi fournis.

## Reproductibilité

Les versions des bibliothèques sont fixées (`requirements.txt`, `requirements-verrouille.txt`) et les identifiants sont figés par `registre_ids.json`. Deux exécutions complètes dans deux dossiers neufs donnent les mêmes fichiers JSON et CSV, à l'octet près. Détail : section 10 du guide.
