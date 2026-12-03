# Envergo

Améliorer la prise en compte de l'environnement dans les projets d'urbanisme.

## À propos

Cette page concerne le code source du projet Envergo. Pour en savoir plus sur le
projet lui-même, se référer au site [Envergo.beta.gouv.fr](https://envergo.beta.gouv.fr).

## Solution technique

Les outils principaux suivants sont utilisés :

- le [framework Django](https://www.djangoproject.com/)
- le [système de design de l'état français](https://www.systeme-de-design.gouv.fr/)
- le [projet Cookiecutter-Django pour l'initialisation du dépôt](https://cookiecutter-django.readthedocs.io/en/latest/).

## Démarrage

Cookiecutter-Django est un initialiseur de projet.

Par conséquent, [on se référera à sa doc](https://cookiecutter-django.readthedocs.io/en/latest/index.html) pour en savoir plus sur l'organisation du projet et les différents outils mis en place.

### Développement local

Pour développer en local, deux solutions :

1/ [Créer un environnement local sur sa machine.](https://cookiecutter-django.readthedocs.io/en/latest/developing-locally.html)

2/ [Utiliser l'image Docker](https://cookiecutter-django.readthedocs.io/en/latest/developing-locally-docker.html).

Il est recommandé de se baser sur la version docker.

#### Avec Docker

Pour lancer l'environnement rapidement :

```bash
$ git clone … && cd envergo
$ touch .env
```

Remplir le fichier `.env` avec les variables d'environnement pour travailler en local

```
DJANGO_SETTINGS_MODULE=config.settings.local
ENV_NAME=development
```

Créer et démarrer les conteneurs

```bash
$ docker compose build
$ docker compose up
```

Pour construire la base de données (dans un autre shell) :

```bash
$ docker compose run --rm django python manage.py migrate
```

Pour avoir accès aux fichiers `static` depuis le serveur de debug :

```bash
$ npm ci
$ npm run build
$ docker compose run --rm django python manage.py collectstatic

```

Générer les traductions :

```bash
docker compose run --rm django python manage.py compilemessages
```

Ajouter dans `/etc/hosts` les domaines utilisés pour Envergo (http://envergo.local:8000/) et le Guichet Unique de la Haie (http://haie.local:8000/).

```
<url du conteneur envergo_django> envergo.local haie.local
```

#### En local

```bash
$ git clone … && cd envergo
$ touch .env
$ python -m venv .venv
$ source .venv/bin/activate
$ pip install pip-tools
$ pip-sync requirements/local.txt
```

Remplir le fichier `.env` avec des valeurs appropriées.

Il est nécessaire d'avoir au préalable configuré un utilisateur dans postgres avec
les droits de création de base et d'extension.

#### Résoudre l'erreur "raster does not exist"

Dans les versions les plus récentes de postgis, il est nécessaire [d'installer l'extension "raster"](https://docs.djangoproject.com/fr/5.0/ref/contrib/gis/install/postgis/#post-installation).
Si, lors du `docker compose up` ci-dessus vous avez ce type d'erreur :

    envergo_postgres  | 2024-05-13 14:35:21.651 UTC [35] ERROR:  type "raster" does not exist at character 118

Il vous faudra créer cette extension (dans un autre terminal, avec le `docker compose up` qui tourne en parallèle) :

```bash
$ docker compose run --rm postgres create_raster
```

Puis interrompre et relancer le `docker compose up`. Les migrations Django devraient alors s'exécuter sans erreur.

#### Ajouter les domaines pour l'accès en local

Pour que le navigateur puisse accéder à l'application en local, les domaines `envergo.local` et `haie.local` doivent être ajoutés au modèle Sites > Sites, par exemple via le shell de django.

```python
from django.contrib.sites.models import Site

Site.objects.get_or_create(domain="envergo.local", name="Envergo local")
Site.objects.get_or_create(domain="haie.local", name="Haie local")
```

#### Créer un utilisateur en local

Pour créer un nouveau compte, utiliser la page de création de compte de l'application. Récupérer le lien pour valider l'email dans les logs.

Pour créer un compte super utilisateur, utiliser la commande django `django shell` pour modifier un compte existant et lui donner les droits de super utilisateur. Envergo utilise un modèle custom pour la gestion des utilisateurs : `envergo.users.models.User`.

### Qualité du code

De nombreux outils sont mis en place pour garantir la qualité et l'homogénéité du code.

- [pre-commit](https://pre-commit.com/) qui lance plusieurs outils de validation au moment du commit (cf. [sa configuration](https://github.com/MTES-MCT/envergo/blob/main/.pre-commit-config.yaml))
- [flake8 pour la validation du code python](https://flake8.pycqa.org/en/latest/)
- [black pour l'auto-formattage du code python](https://github.com/psf/black)
- [isort pour l'ordonnancement des imports python](https://github.com/PyCQA/isort)
- [Djhtml pour l'indentation des templates](https://github.com/rtts/djhtml)
- [detect-secrets pour éviter d'introduire des secrets dans la code base](https://github.com/Yelp/detect-secrets)

Pour activer tout ça :

```bash
pre-commit install
```

### Intégration continue

L'intégration continue est [réalisée par des actions Github](https://github.com/MTES-MCT/envergo/blob/main/.github/workflows/ci.yml).

## Configurer son environnement

Le projet propose un fichier [Editorconfig](https://editorconfig.org/) pour [configurer globalement les éditeurs de code](https://github.com/MTES-MCT/envergo/blob/main/.editorconfig).

### VSCode

Pour VSCode, il est recommandé d'utiliser la configuration suivante.

Installer les extensions :

- [EditorConfig pour vscode](https://marketplace.visualstudio.com/items?itemName=EditorConfig.EditorConfig)
- [Flake8 pour le linting](https://marketplace.visualstudio.com/items?itemName=ms-python.flake8)
- [Black pour le formattage](https://marketplace.visualstudio.com/items?itemName=ms-python.black-formatter)
- [Isort pour l'organisation des imports](https://marketplace.visualstudio.com/items?itemName=ms-python.isort)
- [Prettier pour le formattage du code css / sass](https://marketplace.visualstudio.com/items?itemName=esbenp.prettier-vscode)

Voici un fichier `settings.json` à enregistres dans `.vscode/settings.json` pour configurer
correctement VSCode :

```json
{
  "[python]": {
    "editor.autoIndent": "keep",
    "editor.wrappingIndent": "same",
    "editor.defaultFormatter": "ms-python.black-formatter",
    "editor.formatOnSave": true,
    "editor.codeActionsOnSave": {
      "source.organizeImports": true
    },
    "editor.rulers": [88]
  },
  "[html]": {
    "editor.defaultFormatter": "vscode.html-language-features"
  },
  "[django-html]": {
    "editor.rulers": [120],
    "editor.defaultFormatter": "monosans.djlint",
    "editor.wordWrap": "wordWrapColumn"
  },
  "[css][scss][less]": {
    "editor.defaultFormatter": "esbenp.prettier-vscode"
  },
  "isort.args": ["--profile", "black"],
  "black-formatter.args": ["--line-length=88"],
  "files.associations": {
    "**/templates/*.html": "django-html",
    "**/templates/*": "django-txt",
    "**/requirements{/**,*}.{txt,in}": "pip-requirements"
  },
  "files.watcherExclude": {
    "**/.git/objects/**": true,
    "**/.git/subtree-cache/**": true,
    "**/node_modules/**": true,
    "**/.hg/store/**": true,
    "**/staticfiles/**": true,
    "**/.venv/**": true,
    "**/*.pyc": true
  },
  "emmet.includeLanguages": {
    "django-html": "html"
  }
}
```

Pour être certain de la présence de tous les outils configurés, il est recommandé de créer un environnement virtuel python, puis d'installer toutes les dépendances locales (cf. plus bas).

## Gestion des dépendances

Les [dépendances sont gérées avec pip-tools](https://github.com/jazzband/pip-tools).

Pour installer une nouvelle dépendance, il faut éditer l'un des fichiers \*.in présents dans le répertoire `/requirements`.

```bash
cd requirements
echo "<nomdupaquet>"  >> local.in
./compile.sh
pip-sync local.txt
```

Pour mettre à jour l'image Docker, relancer `build` puis `up`.

## Tests unitaires

Les tests sont écrits avec [pytest](https://docs.pytest.org/). Tous les helpers de [pytest-django](https://pytest-django.readthedocs.io/en/latest/) sont disponibles.

Pour lancer les tests :

En local :

```bash
pytest
```

Via Docker :

```bash
docker compose run --rm django pytest
```

## Comment écrire des tests

Cette section recense les différents types de tests et les patterns à suivre pour en écrire de nouveaux. Chaque catégorie est accompagnée d'un exemple minimal.

### Principes généraux

- Les tests sont écrits avec [pytest](https://docs.pytest.org/) et [factory_boy](https://factoryboy.readthedocs.io/).
- Les `conftest.py` des répertoires `envergo/moulinette/tests/` et `envergo/evaluations/tests/` fournissent une fixture `autouse` qui accorde l'accès à la base de données et crée un objet `Site`. Il n'est donc **pas nécessaire** d'ajouter `pytestmark = pytest.mark.django_db` dans les fichiers de test de ces répertoires.
- Les fixtures geodata (`france_map`, `loire_atlantique_map`, etc.) sont ré-exportées par ces `conftest.py` — inutile de les importer depuis `envergo.geodata.conftest`.
- Les données de test doivent être créées via les factories de `envergo/moulinette/tests/factories.py` (`RegulationFactory`, `CriterionFactory`, `ConfigAmenagementFactory`, etc.) ou les helpers partagés de `envergo/moulinette/tests/utils.py`, jamais à la main avec `Model.objects.create(...)`. Pour les `ActionToTake`, utiliser `ActionToTakeFactory` qui gère la coexistence avec les données de migration via `django_get_or_create`.
- Quand plusieurs séries de tests cohérentes cohabitent dans un même fichier, il est possible d'utiliser des classes `class Test*` qui servent de _namespaces_.

### Tests moulinette aménagement

Utiliser `make_amenagement_data()` pour construire le dict de données et les helpers `setup_*` pour créer les régulations et critères. Les `setup_*` sont typiquement appelés dans une fixture `autouse` en haut du fichier de test, pas dans chaque test individuellement.

```python
import pytest

from envergo.moulinette.models import MoulinetteAmenagement
from envergo.moulinette.tests.utils import make_amenagement_data, setup_loi_sur_leau


@pytest.fixture(autouse=True)
def loisurleau_criteria(france_map):  # noqa
    return setup_loi_sur_leau(france_map)


def test_3310_small_footprint_outside_wetlands():
    moulinette = MoulinetteAmenagement(
        make_amenagement_data(created_surface=50, final_surface=50)
    )
    moulinette.catalog["wetlands_within_25m"] = False
    moulinette.evaluate()
    assert moulinette.loi_sur_leau.zone_humide.result == "non_concerne"
```

Helpers de setup disponibles dans `envergo/moulinette/tests/utils.py` :

- `setup_loi_sur_leau(activation_map)`
- `setup_natura2000(activation_map)`
- `setup_eval_env(activation_map)`
- `setup_ep(activation_map)`
- `setup_conditionnalite_pac(activation_map)`

Coordonnées prédéfinies : `COORDS_MOUAIS`, `COORDS_NANTES`, `COORDS_HERAULT`, `COORDS_NORMANDIE`, `COORDS_BIZOU`.

### Tests moulinette haie

Utiliser `make_moulinette_haie_data()` et `make_hedge()` pour construire les données. Comme pour les tests aménagement, les régulations et critères sont créés dans une fixture `autouse`.

```python
import pytest

from envergo.moulinette.models import MoulinetteHaie
from envergo.moulinette.tests.factories import (
    CriterionFactory,
    DCConfigHaieFactory,
    PerimeterFactory,
    RegulationFactory,
)
from envergo.moulinette.tests.utils import (
    COORDS_BIZOUS_EDGE,
    COORDS_BIZOUS_INSIDE,
    COORDS_BIZOUS_OUTSIDE,
    make_moulinette_haie_data,
    make_hedge,
)


@pytest.fixture(autouse=True)
def n2000_criteria(bizous_town_center):  # noqa
    regulation = RegulationFactory(regulation="natura2000_haie", has_perimeters=True)
    perimeter = PerimeterFactory(
        name="N2000 Bizous", activation_map=bizous_town_center, regulations=[regulation]
    )
    CriterionFactory(
        regulation=regulation,
        perimeter=perimeter,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000Haie",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
    )


@pytest.mark.parametrize(
    "coords, expected_result",
    [
        (COORDS_BIZOUS_INSIDE, "soumis"),
        (COORDS_BIZOUS_EDGE, "soumis"),
        (COORDS_BIZOUS_OUTSIDE, "non_concerne"),
    ],
)
def test_moulinette_evaluation(coords, expected_result):
    DCConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[make_hedge(coords=coords)], reimplantation="replantation"
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.natura2000_haie.result == expected_result
```

### Tests sur le site haie (vues, URLs, templates)

Les tests qui utilisent les URLs du site haie (i.e. qui font un `reverse()`, utilisent le `client` de test, ou dépendent du routage haie) **doivent** utiliser le marker `@pytest.mark.haie`. Ce marker configure automatiquement le `ROOT_URLCONF`, les settings de domaine et le nettoyage des caches URL.

Pour un fichier entier :

```python
import pytest
from django.urls import reverse

pytestmark = pytest.mark.haie


def test_haie_triage_form(client):
    url = reverse("triage")
    res = client.get(url)
    assert res.status_code == 200
```

Pour un test isolé :

```python
import pytest


@pytest.mark.haie
def test_haie_specific(client):
    # ...
```

Sans ce marker, les `reverse()` vers des URLs haie lèveront un `NoReverseMatch`.

Note : les fichiers dans `envergo/moulinette/tests/` n'ont pas besoin de `pytest.mark.django_db` (le `conftest.py` du répertoire s'en charge). Les fichiers hors de ce répertoire doivent l'ajouter explicitement :

```python
pytestmark = [pytest.mark.django_db, pytest.mark.haie]
```

### Tests avis réglementaires (evaluations)

Le `conftest.py` dans `envergo/evaluations/tests/` fournit une fixture `moulinette_config` qui crée un `ConfigAmenagement` avec des adresses email standard. La fixture ne retourne rien — elle crée les objets en base pour que le test puisse fonctionner. Demander cette fixture dans la signature du test suffit à déclencher le setup.

```python
from django.urls import reverse


def test_eval_request_wizard_step_1(client, moulinette_config):
    url = reverse("request_eval_wizard_step_1")
    data = {"address": "42 rue du Test, 44000 Testville"}
    res = client.post(url, data=data)
    assert res.status_code == 302
```

Les tests qui nécessitent un setup plus complet (régulations + critères) définissent leur propre fixture `moulinette_config` locale avec `autouse=True` qui étend le setup de base.

### Nouveau fichier de test moulinette

Boilerplate minimal pour un nouveau fichier dans `envergo/moulinette/tests/` :

```python
"""Tests for <feature>."""

import pytest

from envergo.moulinette.models import MoulinetteAmenagement
from envergo.moulinette.tests.utils import make_amenagement_data, setup_loi_sur_leau


@pytest.fixture(autouse=True)
def loisurleau_criteria(france_map):  # noqa
    return setup_loi_sur_leau(france_map)


def test_example():
    moulinette = MoulinetteAmenagement(
        make_amenagement_data(created_surface=200, final_surface=200)
    )
    moulinette.evaluate()
    assert moulinette.loi_sur_leau.zone_humide.result == "non_concerne"
```

Aucun import de conftest, aucun `pytestmark`, aucune fixture `autouse_site` locale nécessaire — l'accès à la base de données et l'objet `Site` sont gérés par le `conftest.py` du répertoire.

## Tests End-to-End

Les tests end-to-end sont écrits avec [Playwright](https://playwright.dev/).
Les tests E2E permet de valider que les chemins utilisateurs critiques (faire une simulation, demander un avis, répondre à une demande d'avis, etc) fonctionnent correctement.
Cela permet en outre de vérifier le bon fonctionnement des composants JavaScript de plus en plus présent sur les pages et pour le moment non couvert par d'autre tests.

Ils se basent sur une base de données de tests dédiée contenant une jeu de données minimum présent dans ce [fichier](e2e/fixtures/db_seed.json) et que l’on peut remplir pour les besoins de chaque test.

Ils tournent dans la CI de Github.

### Lancer les tests E2E en local

#### Prérequis

Pour lancer les tests E2E en local, il faut avant tout créer une base de données dédiée similaire à celle qui sera utilisée par la CI.
Pour cela, il faut lancer les commandes suivantes :

```bash
$ . envs/postgres
$ docker compose exec postgres bash -c 'dropdb --if-exists envergo-test -U "$POSTGRES_USER" -f'
$ docker compose exec postgres bash -c 'createdb envergo-test -U "$POSTGRES_USER" -O "$POSTGRES_USER"'
$ docker compose run -e POSTGRES_DB=envergo-test --rm django python manage.py migrate
$ docker compose run -e POSTGRES_DB=envergo-test --rm django python manage.py loaddata e2e/fixtures/db_seed.json
```

Ensuite, installez les dépendances Node du projet (dont Playwright) et les navigateurs Playwright :

```bash
$ npm ci
$ npm run playwright:install
```

#### Lancer les tests

Vous devez tout d'abord lancer l'application en pointant vers la base de test, avec le bon fichier de settings
et en définissant le site que vous souhaitez tester :

Pour aménagement :

```bash
$ POSTGRES_DB=envergo-test DJANGO_ENVERGO_AMENAGEMENT_DOMAIN=localhost docker compose -f docker-compose.yml -f docker-compose.e2e.yml  up -d
```

Pour le GUH :

```bash
$ POSTGRES_DB=envergo-test DJANGO_ENVERGO_HAIE_DOMAIN=localhost docker compose -f docker-compose.yml -f docker-compose.e2e.yml  up -d
```

Enfin vous pouvez lancer les tests avec l'une des commandes suivantes :

Pour aménagement :

```bash
$ npm run e2e-amenagement:ui # pour lancer les tests dans un navigateur
$ npm run e2e-amenagement # pour lancer les tests dans un shell
```

Pour le GUH :

```bash
$ npm run e2e-haie:ui # pour lancer les tests dans un navigateur
$ npm run e2e-haie # pour lancer les tests dans un shell
```

## Limitation de débit (rate limiting)

Un middleware de limitation de débit (`envergo/middleware/rate_limiting.py`) est en place pour
protéger l'application contre les abus. Il repose sur la librairie
[django-ratelimit](https://django-ratelimit.readthedocs.io/).

Trois règles sont appliquées, par adresse IP :

| Type | Méthodes | Routes concernées | Limite |
|------|----------|-------------------|--------|
| Hard | `POST`, `PUT`, `PATCH`, `DELETE` | Toutes | `RATELIMIT_HARD_RATE` (défaut : 100/min) |
| Hard | `GET` | `/moulinette/*`, `/avis/*` | `RATELIMIT_HARD_RATE` (défaut : 100/min) |
| Soft | `GET` | Toutes les autres | `RATELIMIT_SOFT_RATE` (défaut : 5000/min) |

En cas de dépassement, l'application retourne une réponse HTTP **429** et affiche le
template `429.html`. Un message de warning est également loggué avec l'IP, le chemin
et l'identifiant visiteur.

La valeur par défaut de la limite soft de 5000/min est très permissive. Elle permet de répondre au genre d'attaque que
nous avons essuyé jusqu'à présent (aux alentour de 30 000 requêtes).

### Variables de configuration

| Variable | Valeur par défaut | Description |
|----------|-------------------|-------------|
| `RATELIMIT_HARD_RATE` | `"100/m"` | Limite stricte (unsafe methods + routes sensibles GET) |
| `RATELIMIT_SOFT_RATE` | `"5000/m"` | Limite souple (tous les autres GET) |
| `RATELIMIT_IP_META_KEY` | *(non défini)* | Clé HTTP pour l'IP réelle derrière un reverse proxy (ex. `HTTP_X_REAL_IP` en production) |
| `RATELIMIT_ENABLE` | `True` | Mettre à `False` pour désactiver (automatiquement désactivé dans les tests) |

## Processus de collaboration

Le dépôt git est lié aux environnements du projet.

- main -> le code prêt à partir en production
- staging -> déployé sur l'environnement de recette
- prod -> déployé en production + environnement de formation

### Workflow classique

Le développement d'une fonctionnalité se déroule classiquement ainsi.

- tout développement s'effectue sur une branche spécifique
- toute branche de dev doit être créée depuis la branche `main`
- une fois complétée, la branche de dev est fusionnée dans `staging` pour recette, ou recettée sur une review app si elle est de grande ampleur
- en parallèle, créer une PR pour revue de code.
- en cas de retours : compléter la branche dev, re-fusionner dans `staging`
- quand la branche est valide (revue ok, recette ok, pipeline ok), on peut fusionner la PR
- c'est l'auteur de la PR qui est responsable de sa fusion.

**La branche `main` contient uniquement du code prêt à partir en production à tout moment.**

**Hors commit trivial, tout changement sur `main` passe par une PR relue.**

### Environnements de recette

Deux possibilités existent pour la mise en disponibilité d'un environnement de recette :

- 1/ création d'une « review app » manuellement via scalingo ;
- 2/ utilisation de l'environnement de recette permanent `envergo.incubateur.net`.

Les « review app » peuvent être créées manuellement à l'envi depuis l'interface
de Scalingo. Une review app est automatiquement supprimée lorsque la Pull Request
correspondante est fusionnée.

L'environnement de staging est permanent, avec un déploiement automatique de la
branche `staging`.

### Déploiement en production

Le déploiement se fait sur la plateforme Scalingo. Pour lancer un déploiement,
il suffit de pousser de nouveaux commits sur la branche `prod`.

Le déploiement se lancera automatiquement si les actions github sont au vert.

Le point d'entrée se trouve dans le fichier `Procfile`.

Les scripts utilisés sont dans le répertoire `bin`.

Le workflow à suivre :

0. Consulter le calendrier d'équipe pour vérifier qu'aucune formation ou démo importante n'est en cours
1. Envoyer un message sur le canal #startup-envergo-produit pour prévenir de la mise en production imminente
2. S'assurer du bon fonctionnement de main en local (notamment les nouvelles fonctionnalités)
3. Si la CI est ok sur la branche main, fusionner main dans prod et pousser la branche prod
4. Quand le déploiement est terminé, vérifier que le site est bien accessible
5. Prévenir sur le canal de la finalisation de la mise en prod
6. Fusionner la branche main dans staging et pousser la branche staging
7. (facultatif) fusionner et tester les mises à jour de dépendance proposées par Snyk

Les tickets sont déplacés de "Fusionnés" à "Done en prod" par læ PO.

## Pour une bonne collaboration

Le dépôt git est partagé par toute l'équipe. Les conventions suivantes permettent à chacun d'avancer sans être freiné par le travail des autres. Elles reposent sur deux principes :

- chaque dev gère les effets de ses propres changements ;
- `staging` contient `main` et les développements en cours de validation, rien d'autre.

**Fusionner en staging des branches dont les tests passent**

Les tests de `staging` sont un signal commun à toute l'équipe. Une branche y arrive donc avec des tests au vert. Si la fusion casse des tests, la branche interagit avec un autre développement en cours. Son auteur est le mieux placé pour corriger.

**Recetter les branches de grande ampleur sur une review app**

Une branche qui modifie largement le code crée des conflits à chaque fusion en `staging`. Une review app permet de la recetter à part. Une fois la branche validée, son auteur la fusionne dans `staging` et résout les conflits en une seule fois.

**Conserver l'historique d'une branche une fois fusionnée en staging**

Une branche créée depuis `main` doit pouvoir se fusionner sans conflit dans `staging`. Un rebase après la fusion en `staging` casse cette garantie. Les commits rebasés reçoivent de nouveaux identifiants, et chaque fusion de `main` vers `staging` produit alors de faux conflits. Pour récupérer les derniers changements de `main`, on fusionne `main` dans la branche.

**Passer par une suggestion pour modifier la branche d'un autre dev**

Chaque dev est responsable de sa branche. Pour proposer une correction ou une amélioration, on utilise les suggestions de la revue GitHub.

**Garder des PR courtes et ciblées**

Une PR qui porte un seul changement se relit plus vite et plus sûrement. Autant que possible, on découpe le travail en plusieurs PR.
Les _stack_ de Github sont un outil intéressant pour les PR dépendantes les unes des autres.

## Installation des dépendances Géo sur Scalingo

Envergo utilise GeoDjango, une version de Django s'appuyant sur des dépendances
externes pour les fonctions géographiques (gdal, geos, proj…).

Pour installer ces dépendances, [Scalingo proposait un buildpack
dédié](https://github.com/Scalingo/geo-buildpack), qui est tombé en désuétude.

À titre de solution temporaire, les actions suivantes ont été réalisées :

1/ Forker le `heroku-geo-buildpack` et [modifier cette ligne](https://github.com/thibault/heroku-geo-buildpack/blob/main/bin/compile#L31) pour obtenir la bonne url.

2/ Remplacer le buildpack scalingo par l'url du buildpack clôné : https://github.com/MTES-MCT/envergo/blob/fix_geo_buildpack/.buildpacks#L3

3/ Configurer la variable d'environnement `DISABLE_COLLECTSTATIC`. (On appelle déjà manuellement collectstatic dans notre build https://github.com/MTES-MCT/envergo/blob/main/bin/build_assets.sh#L35).

4/ Lancer le déploiement. L'app build sans soucis. Je n'ai pas encore noté de bugs sur les fonctions geo.

### Versions de gdal, geos et proj

Le buildpack lit les versions dans les variables d'environnement `GDAL_VERSION`,
`GEOS_VERSION` et `PROJ_VERSION`. Sans ces variables, il réutilise la version
gardée dans son cache de build et ne la met jamais à jour.

Heroku ne fournit pas GDAL au-delà de 3.12. `GEO_ARCHIVES_URL` fait donc
télécharger les archives depuis les releases de notre fork du buildpack. Son
README explique comment y ajouter une version.

`PIP_NO_BINARY=fiona` fait compiler fiona contre ce GDAL.

## Compilation de Pillow sur Scalingo

La wheel de Pillow embarque ses propres copies de libjpeg, FreeType, HarfBuzz…
Ubuntu ne corrige pas ces copies. Pillow est donc compilé contre les
bibliothèques d'Ubuntu, via `PIP_NO_BINARY`. L'`Aptfile` fournit les en-têtes
nécessaires.

## Réglages des buildpacks sur Scalingo

Le fichier `buildpacks.env` déclare les réglages des buildpacks. Après chaque
modification de ce fichier, les appliquer sur Scalingo :

```
$ grep -v '^#' buildpacks.env | xargs -d '\n' scalingo --app envergo env-set
```

Le buildpack Python garde fiona et Pillow compilés dans son cache de build. Il
ne les recompile pas quand les réglages changent. Vider ce cache avant de
déployer :

```
$ scalingo --app envergo deployment-delete-cache
```

## Faire un dump de la base de prod

[Se référer à cette documentation.](https://doc.scalingo.com/databases/postgresql/dump-restore)

```bash
$ scalingo -a envergo env | grep POSTGRESQL
$ scalingo -a envergo db-tunnel DATABASE_URL
Building tunnel to envergo-1234.postgresql.dbs.scalingo.com:35314
You can access your database on:
127.0.0.1:10000
```

Depuis un autre shell :

```bash
pg_dump --dbname postgresql://<user>:<pass>@localhost:10000/<db> > /tmp/envergo.dump
```

Alternative : récupérer le backup nocture depuis Scalingo.

## Charger une BD de dev depuis un dump

```bash
$ . envs/postgres
$ docker compose exec postgres bash -c 'dropdb envergo -U "$POSTGRES_USER" -f'
$ docker compose exec postgres bash -c 'createdb envergo -U "$POSTGRES_USER" -O "$POSTGRES_USER"'
$ cat /tmp/envergo.dump | docker exec -i envergo_postgres psql -U $POSTGRES_USER -d $POSTGRES_DB
$ docker compose run --rm django python manage.py migrate
$ . envs/postgres && bash bin/anonymize_db.sh --mode=pseudonymization "postgres://$POSTGRES_USER:$POSTGRES_PASSWORD@localhost:5432/$POSTGRES_DB"
```

## Anonymisation

`bin/anonymize_db.sh --mode=pseudonymization|anonymization <database-url>`
supprime ou remplace les données personnelles d'une base. Opération
irréversible, réservée aux copies jetables (review apps, copie statistiques,
dev local).

Le mode est obligatoire :

- `pseudonymization` : remplace les coordonnées (emails, noms, téléphones,
  entreprises), supprime les secrets (mots de passe, sessions, clés OTP,
  jetons) et conserve les données métier. Nettoie aussi les métadonnées des
  événements analytics (formulaires bruts, contacts et messages de retour,
  coordonnées, adresses, paramètres personnels des URLs). Utilisé pour les
  review apps et le dev local. Aucun compte ne peut se connecter avec son mot
  de passe d'origine.
- `anonymization` : `pseudonymization`, plus la suppression des données
  personnelles, sensibles ou géolocalisées inutiles aux statistiques (textes
  libres, adresses, coordonnées dans les URLs, géométries et identifiants des haies,
  références, fichiers). Utilisé pour la copie statistiques
  (`bin/sync_stats_db.sh`).

## Base statistiques (metabase)

Metabase (app Scalingo `envergo-stats`) n'interroge jamais la base de
production : il interroge une copie anonymisée, reconstruite chaque nuit par
`bin/sync_stats_db.sh`. Le modèle de sécurité est détaillé en tête de ces
deux scripts.

## Stockage de fichiers

Les documents sont stockés sur un répertoire distant compatible avec le protocole S3 sur [Scaleway](https://console.scaleway.com/object-storage/buckets) ce processus est géré via la librairie python boto en combinaison avec le package default_storage de Django

Voir [la documentation officielle Scaleway sur le stockage de fichiers](https://www.scaleway.com/en/docs/object-storage/)

### Backup des buckets S3

Chaque semaine, on souhaite faire une sauvegarde du contenu des buckets s3 de production. Ceux-ci seront sauvegardés dans un object storage "glacier".

Pour executer cette sauvegarde, on utilise [github action](.github/workflows/s3_backup.yml)

Pour s'exécuter, github action a besoin des identifiants s3 à configurer dans [Settings](https://github.com/MTES-MCT/envergo/settings) > Secrets and variables > [Actions](https://github.com/MTES-MCT/envergo/settings/secrets/actions).

Ajouter les `Repository secrets` :

- S3_ACCESS_KEY
- S3_SECRET_KEY

### Restauration des buckets S3

Pour récupérer les backups et les restaurer.

Voir la [documentation Scaleway pour restaurer un fichier depuis le glacier](https://www.scaleway.com/en/docs/object-storage/how-to/restore-an-object-from-glacier/)

## Monitoring

### Page de contrôle

Une page de statut technique existe à une adresse "secrète" (stockée en variable d'environnement),
accessible aux utilisateurs is_staff connectés et protégée par un token le reste du temps.

Les URL sont de la forme `<url_de_base>/<HEALTH_CHECK_URL>/[quick|full]/`

Par exemple en dev :
- http://envergo.local:8000/ht/quick
- http://envergo.local:8000/ht/full

Pour analyser la situation en ligne de commande avec le client scalingo :

```
scalingo --app nom_de_lapplication run "python manage.py health_check --no-http monitoring:check_full"
scalingo --app nom_de_lapplication run "python manage.py health_check --no-http monitoring:check_quick"
```

Les variables d'env concernées sont respectivement `HEALTH_CHECK_URL` et `HEALTH_CHECK_AUTH_TOKEN`.

### Workers

Pour vérifier le bon fonctionnement des workers (Celery), la commande monitoring_send_pulse est
programmée à intervalles réguliers. Elle planifie une tâche qui lance une requête http vers une
URL définie dans le paramètre `HEALTH_CHECK_PULSE_URL` ou à défaut laisse une entrée de log.

## Glossaire

Voici un petit index des acronymes et termes métiers fréquemment rencontrés.

- LSE : Loi sur l'eau
- 3.2.2.1, 2.1.5.0… : références à certaines rubriques de la Loi sur l'eau, décrivant les critères qui font que certains projets sont soumis ou non à déclaration Loi sur l'eau.
- IOTA : Installations, ouvrages, travaux et aménagements, i.e un « projet ».
- DREAL : Direction régionale de l'Environnement, de l'aménagement et du logement.
- CEREMA : Centre d'études et d'expertise sur les risques, l'environnement, la mobilité et l'aménagement
- DGALN : Direction générale de l'Aménagement, du Logement et de la Nature
- EP : espèces protégées
