# Mini-Projet ELK — Monitoring et analyse de logs (Smart Building IoT)

IT Business School — Zayani Mohamed Amine — Encadrant : Mohamed Najeh ISSAOUI

[![CI](https://github.com/Zayani-amine/mini-projet-elk/actions/workflows/ci.yml/badge.svg)](https://github.com/Zayani-amine/mini-projet-elk/actions/workflows/ci.yml)

Objectif 20/20 : socle (modules 1 à 5) + module L (observabilité) + module K (CI/CD et tests).

Scénario B : plateforme de centralisation, d'indexation et d'analyse des logs d'un bâtiment intelligent (~300 capteurs, 5 types de logs).

Stack : Elasticsearch / Logstash / Kibana 8.x, MongoDB 7, Redis 7, Flask 3, Docker Compose 2, Bootstrap 5, Chart.js.

## Numérotation

La numérotation **Jira** est la référence : `ELK-7` à `ELK-36` avec les identifiants `[T01]` à `[T30]`.
Les PDF de sprint 1 utilisent un décalage de -6 (leur `ELK-7` correspond à `ELK-13`). Les commits suivent le format `ELK-xx [Txx] description`.

## État d'avancement

| Sprint | Semaines | Tickets Jira | État |
| --- | --- | --- | --- |
| 1 | S1-S2 | ELK-7 à ELK-12 `[T01]`-`[T06]` | Terminé (analyse, architecture, mapping, maquettes, revue n°1) |
| 2 | S3-S4 | ELK-13 à ELK-18 `[T07]`-`[T12]` | Terminé (socle, Faker, templates, CI GitHub Actions) |
| 3 | S5-S6 | ELK-19 à ELK-24 `[T13]`-`[T18]` | Terminé (upload, ingestion, recherche, API) |
| 4 | S7-S8 | ELK-25 à ELK-31 `[T19]`-`[T25]` | Terminé (frontend Bootstrap 5, KPIs, export CSV, cache Redis, Kibana) |
| 5 | S9-S10 | ELK-32 à ELK-34 `[T26]`-`[T28]` | Terminé (observabilité : `/health`, `/metrics`, Prometheus, Grafana, revue n°3) |
| 6 | S11-S12 | ELK-35, ELK-36 `[T29]`-`[T30]`* | Terminé (tests pytest, CI/CD, déploiement continu, livraison) |

\* Numérotation Sprint 6 déduite du décalage Jira ; à confirmer.

## Branches

| Branche | Sprint | Tickets | Fusion |
| --- | --- | --- | --- |
| `sprint-01-analyse` | 1 | ELK-7 à ELK-12 | PR vers `main` |
| `sprint-02-infrastructure` | 2 | ELK-13 à ELK-18 | PR vers `main` |
| `sprint-03-backend` | 3 | ELK-19 à ELK-24 | PR vers `main` |
| `sprint-04-frontend` | 4 | ELK-25 à ELK-31 | PR vers `main` |
| `sprint-05-observabilite` | 5 | ELK-32 à ELK-34 | PR vers `main` |
| `sprint-06-livraison` | 6 | ELK-35, ELK-36 | PR vers `main` |

`main` reste la branche d'intégration : chaque sprint est développé sur sa branche, validé par la CI, puis fusionné via PR ( `--no-ff` ) en conservant la branche.

## Structure du dépôt

```
README.md               ce fichier
.env.example            variables d'environnement (sans secrets)
.gitignore
docker-compose.yml      6 services du socle (ELK-14)
Dockerfile              image Flask python:3.11-slim (ELK-15)
requirements.txt        dépendances Python minimales (ELK-15)
requirements-dev.txt    dépendances de test (pytest 8.3.4, ELK-35)
.dockerignore           exclusions du contexte de build (.env, docs, tests, git, caches)
elasticsearch/
  load_templates.sh     chargement des 6 index templates
  templates/            sb-logs-{capteurs,alertes,maintenance,energie,occupation}-*.json et ingest-errors.json
logstash/
  pipeline/             00-bootstrap.conf (ELK-14) ; 05-generated-to-es.conf (ELK-17) ; csv.conf et json.conf (ELK-22) ; TXT converti en CSV avant dépôt
  config/               logstash.yml et pipelines.yml (ELK-14)
mongodb/
  init_mongo.js         base elk_logs : files, searches, thresholds
redis/
  redis.conf            cache (ELK-14)
kibana/
  setup_data_view.sh    data views logs-*, sb-logs-* et sb-logs-*,logs-* (ELK-17)
  dashboards/           exports JSON (ELK-31)
  visualizations/       exports JSON (ELK-31)
app/
  api/ services/ models/ utils/   backend Flask (ELK-19 à ELK-24)
  templates/ static/             frontend Bootstrap 5 (ELK-25 à ELK-31)
  tests/                         suite pytest hors ligne : 108 tests, 8 modules (ELK-35)
scripts/
  generate_logs.py      simulateur Faker ~300 capteurs (ELK-16)
data/
  inbox/                dossier surveillé par Logstash (non versionné)
  samples/              fichiers de test CSV/JSON/TXT
  generated/            logs générés (non versionnés)
docs/                   PDFs S1/S2, diagrammes, maquettes, dossier technique
docs/sprints/           un PDF par sprint (S1 à S6)
monitoring/             Prometheus, Alertmanager et Grafana (ELK-33, ELK-34)
  prometheus/           prometheus.yml (scrape webapp:5000/metrics) et alerts.yml (règles ELK-47/ELK-48)
  alertmanager/         alertmanager.yml (récepteur noop, regroupement alertname/zone)
  grafana/              provisioning (datasource Prometheus, provider) et 3 dashboards JSON
.github/workflows/      GitHub Actions : 4 jobs CI (static-checks, tests, compose-check, docker-build) + deploy (self-hosted, push main) (ELK-18, ELK-35, ELK-36)
```

## Documentation

- `docs/S1 review.pdf` — analyse fonctionnelle et backlog de 30 tickets (S1).
- `docs/Planning ELK.pdf` — planning 12 semaines, 6 sprints, 183 h.
- `docs/Mini-Projet ELK Oct2026.pdf` — sujet et critères d'évaluation.
- `docs/ELK S2 Architecture et Diagrammes.pdf` — C4, déploiement Docker, séquences (S2).
- `docs/ELK_S2_Mapping_ES_MongoDB_Redis.pdf` — mappings ES, schémas MongoDB, clés Redis (S2).
- `docs/schemas_README.md` — modes d'emploi des templates et du script MongoDB.
- `docs/sprints/sprint-05-observabilite.pdf` — dossier technique Sprint 5 et revue n°3 : fonctionnement de l'observabilité et cas d'usage (ELK-32, ELK-33, ELK-34, ELK-47, ELK-48).
- `docs/sprints/sprint-06-livraison.pdf` — dossier technique Sprint 6 : tests pytest hors ligne, cache Redis de la recherche, CI/CD à 4 jobs et déploiement continu (ELK-35, ELK-36).
- `docs/guide_elk_donnees_logstash_recherche_redis_mongo.md` — guide des données, Logstash, recherche, cache Redis et MongoDB.

## Démarrage rapide

Six services permanents sur le réseau `elk-net` : Elasticsearch 8.17.0, Logstash 8.17.0, Kibana 8.17.0, MongoDB 7, Redis 7 et l'application Flask. Elasticsearch et Kibana démarrent avec `xpack.security.enabled=true` ; les credentials sont lus depuis `.env` (jamais versionné). Le service ponctuel `kibana-setup` configure le mot de passe du compte `kibana_system` avant le démarrage de Kibana.

Prérequis : Docker Engine avec le plugin `docker compose` v2, Python 3 et un shell bash (Linux, macOS, WSL ou Git Bash).

```bash
./scripts/deploy.sh
```

Le script crée `.env` depuis `.env.example` avec des secrets aléatoires si le fichier n'existe pas, lance `docker compose up -d --build`, puis attend que les 6 services permanents soient `healthy` avant d'afficher les URL (US10).

Installation manuelle équivalente :

```bash
cp .env.example .env
# Renseigner ELASTIC_PASSWORD et KIBANA_SYSTEM_PASSWORD dans .env
docker compose up -d --build
docker compose ps
curl -u elastic:$ELASTIC_PASSWORD localhost:9200/_cluster/health
curl localhost:5601/api/status
curl localhost:5000/
curl localhost:5000/health
curl -F "file=@data/samples/capteurs_20261119T195745Z.json" localhost:5000/api/v1/upload
curl localhost:5000/api/v1/files/<file_id>
curl --get localhost:5000/api/v1/search --data-urlencode 'q=temperature' --data-urlencode 'log_type=capteurs' --data-urlencode 'size=10'
curl 'localhost:5000/api/v1/history?page=1&size=10'
curl localhost:5000/docs
curl localhost:5000/openapi.json
```

La documentation interactive Swagger UI est disponible sur `http://localhost:5000/docs` et la spécification OpenAPI sur `http://localhost:5000/openapi.json` (ELK-24). Toutes les routes de l'API sont documentées et exécutables depuis Swagger. Les erreurs suivent un format JSON unique (BNF4) : `{"error":{"code":"...","message":"...","status":400,"detail":{}}}`. Les erreurs APIFlask et Werkzeug (400, 404, 405, 413, 415, 500, 503) passent par le même processeur d'erreur ; `detail.trace_id` reprend l'identifiant de corrélation de la requête.

### Observabilité (Sprint 5 : ELK-32, ELK-33, ELK-34, ELK-47, ELK-48)

- **ELK-32 — journalisation JSON et corrélation.** Chaque requête reçoit un `trace_id` (en-tête `X-Trace-Id` accepté ou UUID généré), renvoyé dans l'en-tête de réponse, dans les réponses JSON de `/health`, `/health/ready` et dans `detail.trace_id` des erreurs BNF4. Les logs applicatifs et d'accès sortent en JSON sur stdout (`ts`, `level`, `logger`, `trace_id`, `method`, `path`, `endpoint`, `status`, `duration_ms`, `remote_addr`). `GET /health` est une sonde de liveness rapide (200, sans entrée/sortie) ; `GET /health/ready` vérifie Elasticsearch, MongoDB et Redis en parallèle avec un délai maximal de 1 s par dépendance et répond 200 `healthy` ou 503 `degraded` avec le détail `checks`.
- **ELK-33 — métriques Prometheus.** `GET /metrics` expose le format texte Prometheus (`prometheus-client`). Compteur et histogramme HTTP : `elk_http_requests_total{method,endpoint,status}`, `elk_http_request_duration_seconds_bucket{method,endpoint,le}`. Jauges métier alimentées par un rafraîchissement périodique Elasticsearch (thread daemon, 30 s par défaut, fenêtre 15 min) : `elk_temperature_max_celsius{zone}`, `elk_temperature_avg_celsius{zone}`, `elk_co2_max_ppm{zone}`, `elk_energy_overconsumption{zone}`, `elk_energy_max_kwh{zone}`, `elk_critical_alerts_window{zone}`. Jauges techniques : `elk_app_info`, `elk_dependency_up{service}`, `elk_metrics_refresh_success`, `elk_metrics_last_refresh_timestamp_seconds`. Le scrape `/metrics` ne déclenche aucune requête Elasticsearch.
- **ELK-34 — pile Prometheus, Alertmanager et Grafana.** Trois services Docker Compose optionnels derrière le profil `observability` (le socle à 6 services reste inchangé) :

  ```bash
  docker compose --profile observability up -d
  # ou : DEPLOY_OBSERVABILITY=1 ./scripts/deploy.sh
  ```

  Prometheus (`http://localhost:9090`) scrape `webapp:5000/metrics` toutes les 15 s et évalue `monitoring/prometheus/alerts.yml`. Alertmanager (`http://localhost:9093`) reçoit les alertes avec un récepteur `noop` (regroupement `alertname` et `zone`) : la notification externe est volontairement désactivée pour ne versionner aucun secret SMTP. Grafana (`http://localhost:3000`, `admin` / `GRAFANA_ADMIN_PASSWORD`) provisionne la datasource Prometheus et 3 dashboards : `01-api-health.json` (API et santé), `02-smart-building.json` (température, CO2, énergie, alertes par zone), `03-alerting.json` (alertes en cours, règles, dépendances). La page `http://localhost:5000/observability` synthétise `/health/ready` et les jauges clés.
- **ELK-47 (US11).** `GET /health/ready`, `GET /metrics` et la page `/observability` permettent de consulter l'état du service, des dépendances et les métriques Prometheus.
- **ELK-48 (US12).** Règles Prometheus : `TemperatureCritique` (`elk_temperature_max_celsius > 30`), `Co2Critique` (`elk_co2_max_ppm > 1200`) et `SurconsommationEnergie` (`elk_energy_overconsumption > 0`) avec `ticket: ELK-48`. Règles techniques : `DependanceIndisponible` (`elk_dependency_up == 0`) et `MetriquesPerimees` (jauges non rafraîchies depuis plus de 180 s).
- **Test E2E.** `python3 scripts/e2e_smoke.py` vérifie `/health`, la propagation `X-Trace-Id`, `/health/ready`, dépose un fichier `capteurs` frais (température Z1 = 35 °C, CO2 Z2 = 1400 ppm), attend l'indexation Elasticsearch puis le rafraîchissement des jauges `/metrics`, et, si la pile d'observabilité tourne, les cibles Prometheus, les 5 règles, les alertes `TemperatureCritique` et `Co2Critique` à l'état `firing`, leur réception par Alertmanager et les 3 dashboards Grafana. Options : `--skip-observability` (socle seul), `--skip-alerts`, `--metrics-timeout`, `--alert-timeout`.

### Tests et CI/CD (Sprint 6 : ELK-35, ELK-36)

- **ELK-35 — suite pytest hors ligne.** `app/tests/` contient 108 tests répartis en 8 modules (`test_alerts.py`, `test_cache.py`, `test_dashboard.py`, `test_generate_logs.py`, `test_health_errors.py`, `test_observability.py`, `test_search.py`, `test_upload.py`). La suite utilise le client de test Flask et des doublures locales pour Elasticsearch, MongoDB et Redis : elle ne démarre aucun conteneur et n'effectue aucun appel réseau. `requirements-dev.txt` ajoute `pytest==8.3.4` aux dépendances d'exécution.

  ```bash
  python -m pip install -r requirements-dev.txt
  python -m pytest -q
  ```

  Sans Python local équipé, le même contrôle s'exécute dans l'image Python 3.11 :

  ```bash
  docker run --rm -v "$PWD":/src -w /src python:3.11-slim sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q"
  ```

- **ELK-36 — CI/CD et livraison.** Le workflow `.github/workflows/ci.yml` s'exécute sur chaque push vers `main` ou `sprint-*`, chaque PR vers `main` et manuellement avec `workflow_dispatch`. Quatre jobs CI indépendants : `static-checks` (compilation, contrat OpenAPI, contrôles Kibana et observabilité, vérification des livrables et génération de logs), `tests` (`pytest`), `compose-check` (`docker compose config`) et `docker-build` (construction de l'image `elk-webapp:ci` puis smoke test `/health` dans le conteneur avec les threads de fond désactivés). Le dossier `docs/sprints/sprint-06-livraison.pdf` documente la stratégie de test, le cache et la chaîne de livraison.

  ```yaml
  deploy:
    needs: [static-checks, tests, compose-check, docker-build]
    if: github.ref == 'refs/heads/main' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch') && vars.DEPLOY_ENABLED == 'true'
    runs-on: [self-hosted, linux, elk-deploy]
    environment: production
  ```

  Le job `deploy` automatise le déploiement continu sur la machine cible après une fusion ou un push sur `main`, lorsque la variable de dépôt `DEPLOY_ENABLED=true` est définie et qu'un runner auto-hébergé avec les labels `self-hosted`, `linux` et `elk-deploy` est enregistré sur cette machine. Il attend les quatre jobs CI, récupère le dépôt sans nettoyer `.env` ni `data/` (`clean: false`), exécute `./scripts/deploy.sh` avec `DEPLOY_OBSERVABILITY` optionnel (`0` par défaut, `1` pour Prometheus/Alertmanager/Grafana), puis vérifie `/health` et `/health/ready`. Aucun secret n'est stocké dans GitHub Actions : `.env` et ses secrets aléatoires restent sur la machine cible, générés par `scripts/deploy.sh`. Sans runner ou sans variable, le job `deploy` est ignoré sans faire échouer la CI ; le déploiement manuel `./scripts/deploy.sh` reste disponible.

  Installation unique du runner sur la machine de déploiement (Linux/WSL) : télécharger un runner GitHub Actions auto-hébergé dans un dossier dédié, exécuter `./config.sh --url https://github.com/Zayani-amine/mini-projet-elk --token <TOKEN> --labels elk-deploy` (les labels `self-hosted` et `linux` sont ajoutés automatiquement), l'installer comme service, vérifier que l'utilisateur du runner peut lancer `docker compose version`, `python3 --version` et `curl --version`, puis créer la variable de dépôt `DEPLOY_ENABLED=true`. Le prochain push sur `main` déclenche alors le déploiement automatique ; `DEPLOY_OBSERVABILITY=1` active aussi la pile d'observabilité. Pour un serveur distant par SSH, remplacer le runner auto-hébergé par un job sur `ubuntu-latest` avec les secrets de connexion.
- **Cache Redis de la recherche.** `GET /api/v1/search` met en cache 60 s le résultat Elasticsearch dans Redis sous une clé `elk:search:v1:<sha1>` calculée à partir de la requête normalisée, des filtres, de la pagination et du tri. La réponse et le document d'historique exposent `cache_hit` (`false` après appel Elasticsearch, `true` lors d'un succès du cache) ; un hit Redis enregistre toujours une nouvelle recherche dans MongoDB avec un nouveau `history_id`. Une panne Redis est ignorée et la recherche repasse par Elasticsearch.

Le endpoint `POST /api/v1/upload` valide le format, détecte le type de log, copie le fichier dans `data/inbox/uploads/` avec le statut `ingesting`, puis un polleur Flask interroge Elasticsearch par `source_file_id` pour passer le document à `indexed` dès que `logs_count` événements sont présents (ELK-21). Le endpoint `GET /api/v1/files/<file_id>` retourne les métadonnées, l'aperçu des 10 premières lignes (ELK-20) et le statut d'indexation. Le endpoint `GET /api/v1/search` interroge `sb-logs-*,logs-*` avec `q`, `log_type`, `from`, `to`, `source_file_id`, `severity`, `zone`, `entity_id`, `page`, `size` et `sort` (ELK-23) ; il met en cache 60 s le résultat Elasticsearch dans Redis (`cache Redis de 60 s`, clé `elk:search:v1:*`) et trace chaque requête dans `searches`, consultable via `GET /api/v1/history`. L'endpoint `GET /api/v1/suggest` propose des valeurs réelles issues d'Elasticsearch pendant la saisie, avec repli flou `fuzziness: AUTO`, cache Redis de 30 s et aucune écriture dans l'historique.

Ports exposés : `5000` (Flask), `9200` (Elasticsearch), `5601` (Kibana), `${MONGODB_PORT:-27017}` (MongoDB sur `127.0.0.1` uniquement). Avec le profil `observability` : `9090` (Prometheus), `9093` (Alertmanager) et `3000` (Grafana). Redis et Logstash restent internes au réseau Docker.

- Kibana : `http://localhost:5601`
- Interface web : `http://localhost:5000`
- MongoDB Compass : `mongodb://admin:<MONGO_INITDB_ROOT_PASSWORD>@localhost:${MONGODB_PORT:-27017}/?authSource=admin`, puis base `elk_logs`, collection `files`. Le mot de passe est celui de `.env` ; ne pas le versionner.
- API Logstash (interne) : `http://elk-logstash:9600/_node/pipelines`

Logstash utilise `pipelines.yml` avec quatre pipelines : `bootstrap` (`data/inbox/*.json`, stdout), `generated-to-es` (`data/inbox/generated/*.json`), `uploads-csv` (`data/inbox/uploads/*.csv`) et `uploads-json` (`data/inbox/uploads/*.json`). `06-uploads-to-es.conf` a été supprimé. Les uploads TXT sont convertis en CSV par Flask avant dépôt dans l'inbox, donc aucun fichier n'est ingéré deux fois. `pipeline.workers: 1` reste requis pour l'auto-détection des en-têtes CSV. Les uploads sont indexés dans `sb-logs-<type>-YYYY.MM` (préfixe `sb-logs` pour éviter le template de data stream intégré `logs-*-*` d'Elasticsearch 8) avec `source_file_id`. Les événements invalides sont tagués et envoyés dans `ingest-errors` ; le polleur Flask passe alors le fichier Mongo au statut `failed`. Le marquage des seuils est recalculé si le booléen est absent ou invalide : température > 26, humidité > 65, CO2 > 1000, alertes value > threshold, énergie quantity > 100, maintenance wear_level > 75, occupation occupancy_rate > 80. Les data views `logs-*`, `sb-logs-*` et `sb-logs-*,logs-*` sont créées par `kibana/setup_data_view.sh`. La vue combinée est celle que le tableau de bord et les visualisations utilisent.

## Schémas de données (S2)

Règle de conception : Elasticsearch est le seul moteur de recherche ; MongoDB conserve uniquement les métadonnées des fichiers, l'historique des recherches et les seuils ; Redis ne met en cache que des résultats issus d'Elasticsearch.

Chargement manuel des templates (une fois la stack démarrée) :

```bash
export ELASTIC_PASSWORD=...
bash elasticsearch/load_templates.sh
bash kibana/setup_data_view.sh
mongosh "mongodb://admin:PASSWORD@localhost:${MONGODB_PORT:-27017}/?authSource=admin" mongodb/init_mongo.js
```

Les six templates utilisent une priorité 200, 1 shard, 0 réplica et un rafraîchissement à 1 s.

## Vérification ELK-22

```bash
curl -s -u elastic:$ELASTIC_PASSWORD localhost:9200/_cat/indices/sb-logs-*,ingest-errors?v
curl -s -u elastic:$ELASTIC_PASSWORD -H 'Content-Type: application/json' \
  -X POST localhost:9200/sb-logs-*/_count \
  -d '{"query":{"term":{"source_file_id":"<SOURCE_FILE_ID>"}}}'
curl -s -u elastic:$ELASTIC_PASSWORD -H 'Content-Type: application/json' \
  -X POST localhost:9200/ingest-errors/_count \
  -d '{"query":{"term":{"source_file_id":"<SOURCE_FILE_ID>"}}}'
```

Pour chaque upload valide, le compteur `sb-logs-*` doit être égal à `logs_count`, `ingest-errors` doit être à 0 et le document Mongo doit passer à `indexed`. Un upload dont une valeur numérique est invalide doit produire un document dans `ingest-errors` et passer le fichier à `failed`.

## Vérification ELK-23

```bash
curl --get localhost:5000/api/v1/search --data-urlencode 'q=temperature' --data-urlencode 'log_type=capteurs' --data-urlencode 'from=2026-11-21T00:00:00Z' --data-urlencode 'size=10'
curl --get localhost:5000/api/v1/search --data-urlencode 'source_file_id=20261121T083640Z_56a696014a2c'
curl --get localhost:5000/api/v1/search --data-urlencode 'q=temperatur' --data-urlencode 'log_type=capteurs' --data-urlencode 'size=10'
curl 'localhost:5000/api/v1/history?page=1&size=10'
```

La recherche retourne `results`, `total`, `page`, `size`, `took_ms`, `history_id` et `cache_hit`. Le paramètre `q` est tolérant aux fautes de frappe (`temperatur` trouve `temperature`) et propose cet exemple dans Swagger UI : les correspondances exactes restent prioritaires, puis une requête floue `fuzziness: AUTO` est appliquée. Les filtres `from`/`to` restent inclusifs, acceptent l'ISO-8601 avec `Z` et sont saisis avec un calendrier `datetime-local` dans Swagger UI, converti en UTC avant envoi. `size` est plafonné à 100. Chaque recherche valide ajoute un document dans `searches` : `cache_hit: false` après un appel Elasticsearch, `cache_hit: true` lorsque le résultat provient du cache Redis de 60 s (clé `elk:search:v1:<sha1>`) ; un nouvel identifiant `history_id` est retourné dans les deux cas. L'historique est trié du plus récent au plus ancien et conservé 90 jours par le TTL MongoDB.

## Vérification ELK-24

Les 7 étapes à exécuter depuis Swagger UI (`http://localhost:5000/docs`) :

1. `GET /health` : réponse `200` avec `status: healthy`.
2. `POST /api/v1/upload` : cliquer sur `Choisir un fichier .csv/.json/.txt`, sélectionner `data/samples/capteurs_20261119T195745Z.json`, puis envoyer ; réponse `201` avec `file_id`. Sous Chrome/Edge, le sélecteur utilise `showOpenFilePicker` avec `excludeAcceptAllOption: true` : l'option `Tous les fichiers` n'apparaît pas et seuls `.csv`, `.json`, `.txt` sont proposés. Dans les autres navigateurs, le champ natif reste filtré et tout autre format est rejeté avant envoi puis par l'API avec un `415` JSON normalisé.
3. `GET /api/v1/files/{file_id}` : réponse `200`, `status: indexed`, `indexed_count` égal à `logs_count`.
4. `GET /api/v1/search` avec `log_type=capteurs` et `size=10` : réponse `200` avec des résultats et un `history_id`.
5. `GET /api/v1/history` : réponse `200` contenant la recherche précédente.
6. `GET /api/v1/files/not-an-object-id` : réponse `400` au format BNF4.
7. `POST /api/v1/upload` avec un fichier de 101 Mo : réponse `413` au format BNF4.

La page Swagger doit afficher la bannière verte `ELK API v1.2.0` ; si l'ancienne page reste affichée, ouvrir `http://localhost:5000/docs?v=10` ou vider le cache du navigateur. Les réponses `/docs` et `/openapi.json` sont désormais envoyées avec `Cache-Control: no-store`.

Vérification rapide en ligne de commande :

```bash
python scripts/check_api_contract.py
curl 'localhost:5000/docs?v=10'
curl localhost:5000/openapi.json
curl -I localhost:5000/docs
truncate -s 101M /tmp/capteurs_trop_gros.csv
curl -F "file=@/tmp/capteurs_trop_gros.csv;filename=capteurs_trop_gros.csv" localhost:5000/api/v1/upload
curl -F "file=@README.md;filename=capteurs_invalide.pdf" localhost:5000/api/v1/upload
```

## Recherche assistée et contraintes d'interface

La page `/search` propose des valeurs indexées pendant la saisie. Le navigateur attend 250 ms, exige au moins 2 caractères, annule les requêtes périmées avec `AbortController` et accepte la navigation au clavier via `role="listbox"`, `aria-activedescendant`, les flèches, Entrée et Échap. Les suggestions proviennent uniquement des champs Elasticsearch réels. Aucune valeur, aucun compteur ni aucun avis n'est inventé dans l'interface.

Le style est clair et sobre, avec des cartes blanches à coins arrondis, des ombres douces, des bordures fines, un fond gris pâle et un bleu système comme accent unique. Les boutons restent à coins modérés, la police est système, il n'y a ni dégradé violet, ni pilule, ni image générée, ni animation de curseur ou de défilement. Les KPI affichent `n/d` uniquement lorsqu'aucune donnée n'existe sur la période choisie, jamais zéro.

L'interface est utilisable au clavier : un lien d'évitement mène au contenu principal, les liens actifs exposent `aria-current`, les rangées de tableau ont une légende masquée et des en-têtes `scope`, les graphiques ont une description et un tableau de valeurs textuel, les erreurs de recherche et d'upload sont invalidées en ligne, et les boutons de réessai restent accessibles après échec. La zone de dépôt accepte Entrée et Espace, la limite de 100 Mo est contrôlée avant envoi, la progression annonce son pourcentage via `aria-valuetext`, et les détails JSON des documents sont focalisables avec un libellé explicite. Le focus est renforcé et `prefers-reduced-motion` désactive les transitions.

Le tableau de bord propose une période explicite : `1h`, `24h`, `7d` (par défaut), `30d` ou un intervalle personnalisé de 90 jours maximum. La sélection met à jour l'URL, les KPI, les graphiques, les légendes, les libellés accessibles et le message d'annonce des alertes. Les intervalles d'histogramme s'adaptent à la période : `1m`, `1h` ou `1d`. La maintenance reste limitée aux échéances futures. Le KPI énergie additionne les kWh de la période avec la date et l'âge du dernier relevé ; le volume d'eau en m3 reste séparé. L'intelligence d'interface repose sur des signaux réels : un point rouge apparaît uniquement lorsque la période affichée contient au moins une alerte critique. Il est présent sur le KPI, sur le graphique des alertes et dans le titre du tableau de bord. Le point est décoratif et `aria-hidden` ; un message `role="status"` annonce le nombre ou l'absence d'alertes. Les résultats de recherche critiques portent le même point à côté de la sévérité.

La mise en ligne reste subordonnée à trois éléments : domaine réel avec DNS et TLS, favicon et suppression de tout tag « Made with AI ». Le favicon est présent. Les pages `/privacy` et `/terms`, leurs routes et leurs liens ont été retirés. Le tag est absent et vérifié par la CI. Le proxy `proxy` fournit une configuration `server_name ${PUBLIC_DOMAIN}` sous profil Docker, avec `PUBLIC_DOMAIN=localhost` par défaut dans `.env.example`. Il doit être activé et configuré avec un vrai domaine avant publication :

```bash
docker compose --profile proxy up -d proxy
curl localhost:8088/health
```

## Vérification ELK-25 à ELK-31

1. Ouvrir `http://localhost:5000/` : choisir une période prédéfinie ou personnalisée, puis appliquer. Les 5 KPI et les graphiques Chart.js se chargent depuis `/api/v1/stats?period=...` avec leurs unités ; le badge indique combien d'indicateurs ont été servis par Redis. Une énergie sans relevé kWh sur la période affiche `n/d` ; dès qu'un relevé existe, le total kWh et l'âge du dernier relevé sont affichés. Tabuler jusqu'au lien d'évitement puis ouvrir chaque section « Voir les valeurs du graphique » : les mêmes valeurs que les graphiques sont lisibles sous forme de tableau.
2. Ouvrir `http://localhost:5000/upload` : glisser-déposer un `.csv`, `.json` ou `.txt`, suivre la progression, vérifier le `file_id` retourné, puis consulter l'historique des fichiers déposés sous le formulaire. Les fichiers `validated` et `ingesting` sont rafraîchis automatiquement.
3. Ouvrir `http://localhost:5000/search`, saisir `temperatur` : des valeurs telles que `temperature` apparaissent sous le champ avant la validation. Une date de fin antérieure à la date de début est signalée sous le champ sans navigation. Appuyer sur Entrée pour lancer la recherche : la page `/results` affiche 50 documents par page, le tri, le détail accessible de chaque document et le bouton d'export CSV.
4. Vérifier les endpoints JSON : `/api/v1/stats`, `/api/v1/maintenance/forecast` et `/api/v1/files`.
5. Créer les data views puis importer le dashboard Kibana :
   ```bash
   bash kibana/setup_data_view.sh
   bash kibana/import_dashboard.sh
   ```
   Le dashboard `Smart Building IoT` restaure la période 7 jours, utilise la data view combinée `sb-logs-*,logs-*` et contient cinq visualisations : température moyenne 7 j en °C, alertes critiques 24 h, énergie kWh 7 j, occupation 7j en pourcentage et prévisions de maintenance futures. L'import exige `success: true`, `successCount: 7` et l'absence d'avertissements.
6. Ouvrir une URL inconnue : la page 404 Bootstrap s'affiche ; une URL `/api/v1/...` inconnue renvoie toujours une erreur JSON BNF4.
7. Vérifier que `/privacy` et `/terms` renvoient une page 404 et qu'aucun lien juridique ni pastille `ELK` n'apparaît dans la navigation ou le pied de page.
8. Vérifier que le favicon est servi sur `/static/favicon.svg` et qu'aucune page n'affiche de tag « Made with AI ».
9. Vérifier l'autocomplétion au clavier : flèches, Entrée pour sélectionner une suggestion, Échap pour fermer la liste.
10. Vérifier le style clair : cartes blanches à coins arrondis, ombres douces, contraste lisible, focus visible et aucun dégradé violet. Le point rouge d'alerte ne s'affiche que si des alertes critiques réelles sont présentes.

Commandes rapides :

```bash
python scripts/check_api_contract.py
python scripts/check_kibana_dashboard.py
curl localhost:5000/
curl 'localhost:5000/api/v1/stats?period=24h'
curl 'localhost:5000/api/v1/stats?period=custom&from=2026-11-26T19:55:00Z&to=2026-11-27T19:55:00Z'
curl localhost:5000/api/v1/maintenance/forecast
curl 'localhost:5000/api/v1/suggest?q=temperatur&size=8'
curl 'localhost:5000/api/v1/logs/export?q=temperatur&size=50' -o /tmp/logs-export.csv
bash -n kibana/import_dashboard.sh
bash -n kibana/setup_data_view.sh
```

## Points à consigner suite à la revue n°1

- Port de l'application web : 5000 dans le livrable d'architecture, 8000 dans le sujet. Valeur actuelle : 5000.
- Version ELK figée à 8.17.0 : le layer de l'image 8.19.0 est corrompu dans le cache Docker local.
- Durées de vie Redis appliquées : 60 s pour la recherche (`elk:search:v1:*`), la température, les alertes et l'occupation, 10 s pour l'énergie, 300 s pour les prévisions de maintenance et 30 s pour les suggestions. Les clés KPI sont versionées `elk:kpi:v3:*` et intègrent la période pour les indicateurs sensibles au temps. Seuils ELK-22 fixés dans le pipeline Logstash.
