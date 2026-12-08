# IA locale : protocole du banc d'essai (à faire sur le VPS, avec l'accord de Romain)

Objectif : choisir le modèle sur des **mesures réelles** et sur la **fidélité** des comptes rendus, pas sur la
vitesse seule. Les chiffres de l'étude (10-25 min par compte rendu, 40 s-2 min pour `/ia`) sont des estimations.

Outil : `python -m src.ai.bench` (aucune dépendance ajoutée, ne parle qu'à un moteur sur 127.0.0.1).

## 1. Modèles comparés

| # | Modèle | Quantification | Condition |
| --- | --- | --- | --- |
| 1 | Qwen3.5-9B | Q4_K_M | toujours |
| 2 | Ministral 3 8B | Q4_K_M | toujours |
| 3 | Ministral 3 14B | Q4_K_M | seulement si RAM disponible ≥ 12 Go avec Samae + moteur vocal lancés |

Chaque modèle reçoit le même Modelfile (`num_ctx 8192`, `num_thread 4`, `temperature 0.2`, voir
[déploiement](AI_LOCAL_DEPLOYMENT.md) §3) : on compare les modèles, pas les réglages. Une seconde passe
`num_thread 6` sur le modèle retenu mesure le gain de vitesse et l'effet sur le reste.

## 2. Jeu de test (phase 0, avant le VPS)

1. Choisir **2 à 3 réunions réelles** enregistrées (idéalement : une courte ~15 min, une longue ~45-60 min, une
   avec des désaccords et des propositions).
2. Les exporter, **pseudonymisées**, depuis une copie de la base (lecture seule) :
   ```bash
   mkdir -p bench/prives
   python -m src.ai.bench exporter --db data/samae.sqlite3 --reunion 12 --sortie bench/prives/r12.json
   ```
   Les orateurs deviennent « Membre A/B/… », les noms prononcés aussi. Relire le fichier : retirer à la main
   tout autre détail personnel. `bench/prives/` est ignoré par Git.
3. Écrire **à la main** la partie `reference` de chaque fichier (le compte rendu attendu) :
   `decisions` (accords réellement exprimés), `actions` (`texte`, `responsable`, `echeance`, « non précisé »
   si non dit), `propositions`, `questions`. Le format est celui de `bench/exemple-synthetique.json` (cas
   inventé, qui sert seulement à vérifier que l'outil tourne).
4. Écrire le glossaire (noms, termes du jeu) qui sera injecté plus tard.

## 3. Déroulé sur le VPS (par modèle)

```bash
# Samae et le moteur vocal lancés normalement, AUCUN enregistrement en cours.
free -m > bench/prives/repos-<modele>.txt                      # RAM au repos (avant chargement)
~/ollama/bin/ollama run samae-<modele> "Bonjour" > /dev/null   # charge le modèle
free -m >> bench/prives/repos-<modele>.txt                     # RAM modèle chargé
# Dans un second terminal, pendant toute la mesure :
pidstat -u -r -C ollama 5 > bench/prives/cpu-<modele>.txt      # CPU et mémoire toutes les 5 s (paquet sysstat)
# Mesure :
python -m src.ai.bench mesurer --modele samae-<modele> \
  --cas bench/prives/*.json --sortie bench/prives/resultats-<modele>.json
```

L'outil mesure lui-même : tokens/s en lecture et en génération (API native d'Ollama), temps d'une question
type `/ia`, durée de l'extraction complète de chaque réunion, pic de mémoire du processus `ollama`, charge
système, exactitude des citations (vérifiées par le **même code** que Samae) et fidélité à la référence.

**Impact sur faster-whisper** (une fois, avec le modèle retenu) : lancer une extraction pendant que
`voice-engine` transcrit un fichier de test enregistré (ou une courte réunion d'essai à deux), et comparer
le facteur temps réel de la transcription avec et sans IA. En production, Samae n'exécute **jamais** l'IA
pendant un enregistrement ; ce test mesure la marge si la règle devait être assouplie.

**Qualité du français** : relecture humaine des éléments produits (`elements` dans le JSON), note de 1 à 5.

## 4. Tableau des résultats (à compléter)

| Mesure | Qwen3.5-9B Q4 | Ministral 3 8B Q4 | Ministral 3 14B Q4 |
| --- | --- | --- | --- |
| RAM au repos (Samae + moteur vocal, sans modèle) | | | |
| RAM modèle chargé / pic pendant l'inférence | | | |
| CPU moyen pendant l'inférence (%) | | | |
| Lecture (tokens/s) | | | |
| Génération (tokens/s) | | | |
| Temps d'une question type `/ia` (s) | | | |
| Compte rendu réunion courte (min) | | | |
| Compte rendu réunion longue (min) | | | |
| Facteur temps réel faster-whisper pendant l'IA (sans IA : …) | | | |
| Exactitude des citations (vérifiées / proposées) | | | |
| Décisions retrouvées / attendues | | | |
| Actions retrouvées / attendues | | | |
| Éléments en trop (non attendus) | | | |
| Responsables inventés | | | |
| Morceaux en échec (JSON invalide) | | | |
| Qualité du français (1-5, relecture) | | | |

## 5. Critères de choix (dans cet ordre)

1. **Fidélité** : 0 responsable inventé, 0 décision inventée sur les 3 réunions ; ≥ 80 % des décisions et
   actions de référence retrouvées ; exactitude des citations ≥ 90 %.
2. **Robustesse** : 0 morceau en échec (sinon essayer `AI_LOCAL_JSON_MODE=object`).
3. **Délai** : compte rendu d'une réunion d'une heure en moins de 25 min ; `/ia` en moins de 2 min.
4. **Mémoire** : pic total (Samae + moteur vocal + modèle) ≤ 80 % de la RAM.
5. Qualité du français, à fidélité égale. Un modèle plus rapide mais moins fidèle n'est **pas** retenu.

## 6. Décisions à prendre après le banc

1. Modèle retenu (et `num_thread`).
2. Délai de 10-25 min accepté par l'équipe.
3. Principe du brouillon relu par le responsable (déjà codé ; à confirmer en équipe).
4. Durée de conservation des transcriptions brutes.
5. API externe pour certaines actions de `/ia` (hors réunions) : oui/non, lesquelles (`AI_EXTERNAL_TASKS`).
