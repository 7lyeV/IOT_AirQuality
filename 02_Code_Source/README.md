# Code Source — AirQuality AIoT (Équipe 2 — SEI2027)

Ce dossier regroupe l'ensemble du code source **propre, vérifié et exécutable** du projet **AirQuality** (Master 2 I2A, UMBB, 2026–2027), sans fichiers binaires (`.exe`), sans environnements virtuels (`.venv`), ni identifiants privés (`secrets.h`, `mosquitto.conf`).

## 1. Structure de `02_Code_Source/`

- `edge/` : firmware ESP32 **ESP-IDF / PlatformIO** (`main/main.c`, tâches FreeRTOS, TinyML INT8 `airquality_inference.c` + `airquality_model.{h,c}`, câblage `diagram.json`, config `wokwi.toml`).
- `fog/` : passerelle Python (`main.py`, `mqtt_subscriber.py`, `processing.py`, `model_inference.py` Decision Tree, `database.py` SQLite WAL, `cloud_client.py`).
- `cloud/` : backend REST **FastAPI** (`api.py`, `database.py`, `schemas.py`, `model_inference.py` Random Forest, `dashboard.html` Chart.js).
- `ia/` : pipeline ML complet (`prepare_dataset.py`, `preprocessing.py`, `train_models.py`, `tune_mlp.py`, `export_mlp.py`, `quantize_int8.py`, `export_c_model.py`), modèles `.pkl`/`.json`/C et rapports d'évaluation.
- `infrastructure/` : `mosquitto/mosquitto.example.conf`, certificat `mosquitto/emqx-ca.crt` et copie originale de `docker-compose.yml`.

## 2. Prérequis

- **Windows 10/11 + PowerShell** (ou Linux/macOS en adaptant l'activation `.venv`).
- **Docker Desktop** (pour le conteneur `eclipse-mosquitto:2` en bridge TLS vers EMQX Cloud).
- **Python 3.11+** (recommandé : Python 3.13).
- **VS Code + PlatformIO + extension Wokwi** (pour compiler et simuler le firmware ESP32).
- Un compte gratuit **EMQX Cloud** (port TLS `8883`) pour relier le nœud simulé Wokwi au broker local (Annexe F.4, Option B).

## 3. Configuration des identifiants (aucun secret inclus dans l'archive)

1. **Edge** : copier `edge/main/secrets.example.h` vers `edge/main/secrets.h` et renseigner vos identifiants Wi-Fi/MQTT (pour Wokwi : `Wokwi-GUEST`, mot de passe vide).
2. **Bridge Mosquitto** : copier `infrastructure/mosquitto/mosquitto.example.conf` vers `infrastructure/mosquitto/mosquitto.conf` et renseigner `remote_username` et `remote_password` EMQX Cloud.

## 4. Option recommandée — Tout lancer avec Docker Compose (`mosquitto` + `cloud` + `fog`)

Après avoir créé `infrastructure/mosquitto/mosquitto.conf` depuis `infrastructure/mosquitto/mosquitto.example.conf` :
```powershell
cd 02_Code_Source
docker compose up -d --build
docker compose ps
docker compose logs -f mosquitto cloud fog

docker exec airquality-mqtt mosquitto_sub -h 127.0.0.1 -p 1883 -t "m2i2a/equipe02/#" -v | Tee-Object -FilePath "I:\iot\AirQuality\SEI2027_Equipe-02\03_Simulation\logs\mosquitto_sub.log"
```
- **Dashboard Web :** `http://127.0.0.1:8000/dashboard` (santé API : `http://127.0.0.1:8000/health`)
- **Flux MQTT local :** `docker exec -it airquality-mqtt mosquitto_sub -h 127.0.0.1 -p 1883 -t "m2i2a/equipe02/#" -v`
- **Vérifier la base Fog dans le conteneur :** `docker compose exec fog python check_database.py` et `docker compose exec fog python check_sync.py`
- Les bases SQLite (`airquality.db`, `cloud.db`) sont persistées dans les volumes Docker `fog_data` et `cloud_data`.

## 5. Alternative — Exécution locale sans Docker pour Fog/Cloud (PowerShell)

Les variables `MQTT_BROKER`, `MQTT_PORT`, `CLOUD_BASE_URL` et `DB_PATH` disposent de valeurs par défaut locales (`127.0.0.1` / fichiers `.db` courants).

### Étape 1 — Broker MQTT Docker (Bridge TLS vers EMQX Cloud)
```powershell
cd 02_Code_Source
docker compose up -d mosquitto
docker logs -f airquality-mqtt
```

### Étape 2 — Couche Cloud (FastAPI + SQLite + Dashboard)
```powershell
cd 02_Code_Source\cloud
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn api:app --host 127.0.0.1 --port 8000
```
Vérifier : `http://127.0.0.1:8000/health` et ouvrir le tableau de bord : **`http://127.0.0.1:8000/dashboard`**.

### Étape 3 — Couche Fog (Python MQTT + Validation + Decision Tree + Sync Cloud)
Dans un nouveau terminal :
```powershell
cd 02_Code_Source\fog
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

### Étape 4 — Couche Edge (Compilation PlatformIO & Simulation Wokwi)
Dans VS Code:
```powershell
pio run -d 02_Code_Source\edge
```
Lancer ensuite la simulation via **Wokwi: Start Simulator** (utilise `wokwi.toml` et `diagram.json`).

### Étape 5 — Vérification bout-en-bout
```powershell
# Vérifier le trafic MQTT local
docker exec -it airquality-mqtt mosquitto_sub -h 127.0.0.1 -p 1883 -t "m2i2a/equipe02/#" -v
# Vérifier la corrélation tri-couches sur l'API Cloud
Invoke-RestMethod http://127.0.0.1:8000/api/v1/predictions/comparison?limit=5
# Vérifier la base Fog
cd 02_Code_Source\fog; .\.venv\Scripts\python.exe check_database.py; .\.venv\Scripts\python.exe check_sync.py
```

## 5. Reproduction du pipeline IA (optionnel — modèles déjà pré-entraînés)

Les modèles finaux sont déjà présents dans `fog/models/`, `cloud/models/` et `edge/main/`. Pour reproduire le pipeline depuis `04_Donnees/dataset/data.csv` (à copier dans `ia/data.csv`) :
```powershell
cd 02_Code_Source\ia
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python prepare_dataset.py
python preprocessing.py
python train_models.py
python tune_mlp.py
python export_mlp.py
python quantize_int8.py
python export_c_model.py
```

## 6. Limites connues

- Le **CO₂ est simulé** via un potentiomètre (`GPIO35`) selon `CO2 = 252 + (ADC/4095) * 2262`.
- Le temps d'inférence Edge (`~2,78 ms`) est **indicatif `[I]`** (mesuré sous simulateur Wokwi) et la consommation énergétique physique n'est pas mesurée.
- Le listener local Mosquitto Docker (`127.0.0.1:1883`) utilise `allow_anonymous true` sans ACL ni TLS local ; FastAPI (`:8000`) fonctionne en HTTP sans authentification applicative.
