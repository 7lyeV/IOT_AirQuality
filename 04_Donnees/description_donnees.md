# Description du Jeu de Données — AirQuality AIoT

## 1. Fichiers inclus dans `04_Donnees/dataset/`

- `data.csv` : jeu de données principal (`2 000` échantillons, `4` variables d'entrée + `1` étiquette cible, `0` valeur manquante).
- `train.csv` : ensemble d'entraînement (`1 400` échantillons — `70 %`, séparation stratifiée, `random_state=42`).
- `val.csv` : ensemble de validation (`300` échantillons — `15 %`, séparation stratifiée, `random_state=42`).
- `test.csv` : ensemble de test hors-échantillon (`300` échantillons — `15 %`, séparation stratifiée, `random_state=42`).

## 2. Schéma des variables

| Variable | Type | Unité / Plage observée (`data.csv`) | Rôle | Source Edge correspondante |
|---|---|---|---|---|
| `Temperature` | `float` | `7.9` – `39.8` °C (moy. `22.61`, σ `5.98`) | Entrée | DHT22 (`GPIO4`) |
| `Humidity` | `float` | `8.5` – `99.1` % (moy. `51.40`, σ `17.58`) | Entrée | DHT22 (`GPIO4`) |
| `Light` | `float/int` | `-13.0` – `1427.0` (moy. `592.08`, σ `309.06`) | Entrée | LDR (`GPIO34 / ADC1_CH6`) |
| `CO2` | `float/int` | `252.0` – `2514.0` ppm (moy. `995.73`, σ `525.17`) | Entrée | Potentiomètre (`GPIO35`) : `252 + (ADC/4095)*2262` |
| `label` | `category` | `BON` (`756`), `MOYEN` (`668`), `MAUVAIS` (`576`) | Cible | Classes : `BON=0, MAUVAIS=1, MOYEN=2` |

## 3. Répartition des classes par jeu

| Jeu | Total | `BON` | `MAUVAIS` | `MOYEN` |
|---|---:|---:|---:|---:|
| Complet (`data.csv`) | 2 000 | 756 (37,80 %) | 576 (28,80 %) | 668 (33,40 %) |
| Entraînement (`train.csv`) | 1 400 | 529 (37,79 %) | 403 (28,79 %) | 468 (33,43 %) |
| Validation (`val.csv`) | 300 | 113 (37,67 %) | 87 (29,00 %) | 100 (33,33 %) |
| Test (`test.csv`) | 300 | 114 (38,00 %) | 86 (28,67 %) | 100 (33,33 %) |

## 4. Audit d'intégrité et absence de fuite de données

- Doublons exacts dans `train.csv`, `val.csv`, `test.csv` : `0`.
- Chevauchement de vecteurs de caractéristiques entre `train/val`, `train/test` et `val/test` : `0`.
- `StandardScaler` et `LabelEncoder` ajustés exclusivement sur `train.csv` (`ml/preprocessing.py`).

---

# Méthode de Préparation et de Collecte des Données

## 1. Origine et contexte des données

Le dépôt `dataset/` contient les fichiers de référence de surveillance environnementale intérieure . À partir de ces plages physiques réalistes (`Temperature`, `Humidity`, `Light`, `CO2`), le jeu de données supervisé consolidé `ai/data.csv` (`2 000` échantillons) attribue trois classes d'état de qualité de l'air intérieur (`BON`, `MOYEN`, `MAUVAIS`).

## 2. Correspondance avec les capteurs simulés (Wokwi / ESP32)

- **Température & Humidité :** mesurées en simulation par le capteur numérique **DHT22** (`GPIO4`).
- **Luminosité :** mesurée sur l'entrée analogique **LDR** (`GPIO34 / ADC1_CHANNEL_6`, 12 bits).
- **CO₂ simulé :** en l'absence de capteur NDIR physique dans Wokwi, la concentration CO₂ est dérivée linéairement du potentiomètre sur `GPIO35 / ADC1_CHANNEL_7` selon la plage observée dans `ml/data.csv` (`[252, 2514]` ppm) :
  $$\text{CO}_2 = 252 + \frac{\text{ADC}}{4095} \times 2262$$

## 3. Pipeline reproductible de préparation

1. `prepare_dataset.py` : validation d'intégrité (`0` valeur nulle), découpage stratifié reproductible (`random_state=42`) en `70 % / 15 % / 15 %`.
2. `preprocessing.py` : encodage `LabelEncoder` (`BON=0, MAUVAIS=1, MOYEN=2`) et standardisation `StandardScaler` ajustée uniquement sur `train.csv`, exportée vers `scaler.pkl` et `label_encoder.pkl` (identiques sur Fog et Cloud, et exportés en constantes C `aq_scaler_mean` / `aq_scaler_scale` pour Edge).
