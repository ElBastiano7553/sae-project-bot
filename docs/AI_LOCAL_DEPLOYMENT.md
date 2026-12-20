# IA locale : installation sur le VPS (faite le 20/12/2026)

Ce document décrit l'installation **réellement en service** sur le VPS de production, puis les vérifications
faites et celles qui restent à faire. Architecture du code : [AI_LOCAL_ARCHITECTURE](AI_LOCAL_ARCHITECTURE.md) ·
banc d'essai : [AI_LOCAL_BENCHMARK](AI_LOCAL_BENCHMARK.md) · sécurité : [AI_LOCAL_SECURITY](AI_LOCAL_SECURITY.md).

> L'IA reste **facultative** : `AI_PROVIDER=none` dans `.env` puis redémarrage de Samae la désactive entièrement,
> sans rien perdre (§ 7). Samae ne dépend pas d'Ollama pour démarrer ni pour ses autres fonctions.

## 1. Serveur (vérifié le 20/12/2026)

| Élément | Valeur |
| --- | --- |
| Hébergeur | Contabo (VPS) |
| Système | Debian 13.8 |
| Processeur | 6 vCPU AMD EPYC, AVX2 et FMA, **pas de GPU** |
| Mémoire | 11,7 Go (≈ 10,5 Go libres avant Ollama, Samae et moteur vocal lancés) |
| Disque | 99 Go, 87 Go libres avant installation |
| Utilisateur | `samae`, **sans droits sudo généraux** |

Les anciennes versions de ce document supposaient 8 vCPU et 23 Go de RAM : ce n'est pas le serveur actuel.

## 2. Ollama

- **Version 0.40.25**, archive officielle `ollama-linux-amd64.tar.zst` décompressée dans `~/ollama` (utilisateur
  `samae`, sans sudo). Binaire : `~/ollama/bin/ollama`. Modèles : `~/ollama/models`. Place occupée : ≈ 2,6 Go pour
  Ollama (bibliothèques GPU incluses, inutilisées) + 6,6 Go pour le modèle.
- **Lancement** : `~/ollama/demarrer.sh` démarre `ollama serve` dans le `screen` « ollama », **sans effet s'il
  tourne déjà**. Réglages passés par ce script :

| Variable / option | Valeur | Pourquoi |
| --- | --- | --- |
| `OLLAMA_HOST` | `127.0.0.1:11434` | jamais joignable depuis le réseau |
| `OLLAMA_NUM_PARALLEL` | `1` | un seul calcul à la fois (Samae sérialise déjà) |
| `OLLAMA_MAX_LOADED_MODELS` | `1` | un seul modèle en mémoire |
| `OLLAMA_KEEP_ALIVE` | `15m` | modèle déchargé 15 min après la dernière demande |
| `OLLAMA_MODELS` | `~/ollama/models` | dans le dossier de `samae` |
| `nice -n 10` | priorité basse | Samae et le moteur vocal passent toujours avant |

- **Relance automatique** (crontab de `samae`, `crontab -l`) :

```cron
# IA locale de Samae (Ollama) : démarrage du serveur + relance si arrêtée
@reboot $HOME/ollama/demarrer.sh
*/5 * * * * $HOME/ollama/demarrer.sh
```

  Chaque lancement est noté dans `~/ollama/demarrages.log` ; journal d'Ollama : `~/ollama/ollama.log`.

## 3. Modèle « samae-qwen »

Modèle de base `qwen3.5:9b` (bibliothèque Ollama), quantification **Q4_K_M**, 9,0 milliards de paramètres,
6,6 Go. Modèle de Samae créé par `ollama create samae-qwen -f ~/ollama/Modelfile.samae` :

```
FROM qwen3.5:9b
PARAMETER num_ctx 8192
PARAMETER num_thread 6
PARAMETER temperature 0.2
```

- `num_ctx 8192` : le défaut d'Ollama (4096) est trop court pour un morceau de compte rendu.
- `num_thread 6` : les 6 vCPU. Mesuré : **+25 %** de vitesse par rapport à 4 (§ 5). La priorité basse (`nice`)
  protège Samae ; l'IA ne tourne jamais pendant un enregistrement vocal (règle du worker).
- La « réflexion » de Qwen3.5 est coupée côté Samae (`AI_LOCAL_THINK=false`), sinon il répond vide.

## 4. Configuration de Samae (`.env` du serveur)

Sauvegarde faite avant modification : `.env.avant-ia-locale-AAAAMMJJ-HHMMSS`. Valeurs en service (étape 1 :
`/ia` et compte rendu hebdomadaire en local, comptes rendus de réunion **désactivés**) :

```ini
AI_PROVIDER=local
AI_LOCAL_URL=http://127.0.0.1:11434/v1
AI_LOCAL_MODEL=samae-qwen
AI_LOCAL_TIMEOUT_SECONDS=600
AI_LOCAL_THINK=false
AI_EXTERNAL_TASKS=
AI_MINUTES_ENABLED=false
```

Journal de démarrage attendu : « IA : activée » et « Comptes rendus IA désactivés (AI_MINUTES_ENABLED=false…) ».

## 5. Vérifications et mesures réellement faites (20/12/2026)

| Vérification | Résultat |
| --- | --- |
| Port d'Ollama | `ss -ltn` : `127.0.0.1:11434` seulement ; `curl http://<IP publique>:11434` depuis l'extérieur : **refusé** |
| Priorité | `ps -o ni` : `ollama serve` à **10** |
| Relance | crontab installée (`@reboot` + toutes les 5 min) ; **redémarrage complet du VPS pas encore testé** |
| Appel direct de l'API | réponse correcte en français |
| Appel par le code de Samae | fournisseur `LocalProvider` choisi pour la tâche `hebdo`, réponse en **25 s** (modèle déjà chargé) |
| Chargement du modèle | ≈ 13 s |
| Vitesse, 4 fils | lecture 15,7 jetons/s, écriture 4,2 jetons/s (demande de 1 728 jetons) |
| Vitesse, 6 fils | lecture **20,0 jetons/s**, écriture **5,2 jetons/s** (même demande) |
| Mémoire, modèle chargé | ≈ 4,2 Go encore disponibles (Samae et moteur vocal lancés) |
| Démarrage de Samae | « IA : activée », aucune erreur |
| Compte rendu hebdomadaire, **hors Discord** | 36 messages **fictifs** (4 auteurs, 4 063 caractères, 1 morceau) passés au module de rédaction sur le VPS, sans Discord ni base : compte rendu **301 s**, suggestions pour le Sheet **266 s**, total **9 min 27 s** |

Qualité observée sur ce compte rendu fictif : thèmes corrects, auteurs cités, rien d'inventé de notable, mais une
proposition (« je propose de retirer l'endurance ») présentée comme acquise. **Suggestions pour le Google Sheet
inutilisables en l'état** : onglets inventés (`ZONES_ET_NIVEAUX`… au lieu de FEATURES, IDEAS, DECISIONS…),
recopie du compte rendu, et réponse **coupée en pleine phrase** (limite de 900 jetons atteinte, coupure non
détectée). À corriger avant de s'y fier ; le fichier `prompt-gdd` joint reste la voie fiable.

**1.22.0, mesuré le 21/12/2026 sur le VPS** (même semaine fictive, code de la branche lancé dans un dossier d'essai,
sans toucher au Samae en service) : compte rendu en 444 s (301 s la veille pour la même demande : la durée varie),
la proposition de Bob est cette fois présentée comme une proposition ; suggestions en JSON imposé : **187 s,
1 446 + 560 jetons, réponse complète**, 12 suggestions réparties sur 6 onglets. Reste une erreur de jugement (une
proposition classée en décision), signalée par « à confirmer par un admin ». Avec 700 jetons de réponse au plus,
le JSON était coupé (refusé proprement, aucune suggestion) : limite portée à 1 000.

**Pas encore testé** (à faire, voir [test-manuel](test-manuel.md) § 1.20.0) : `/ia` depuis Discord et son temps de
réponse réel, le comportement de `/ia` quand le délai est dépassé, le compte rendu hebdomadaire complet sur Discord,
les comptes rendus de réunion par IA, le redémarrage du VPS.

## 6. Étapes suivantes

1. Tests Discord de `/ia` (temps réel, refus hors sujet, Ollama arrêté → message clair, Samae reste utilisable).
2. Compte rendu hebdomadaire : premier passage automatique le dimanche 27/12/2026 à 20 h. Un passage manuel sur un
   **autre salon** n'est sûr qu'à partir de la 1.21.2 : avant, il bloquait sans bruit les passages automatiques
   du vrai salon (point de reprise du serveur au lieu de celui du salon). Jamais de passage manuel sur
   l'historique de production : les messages lus ne sont plus relus.
3. Après 1 à 2 semaines sans souci : `AI_MINUTES_ENABLED=true` (comptes rendus de réunion en brouillon validé par le
   responsable), avec le retour arrière du § 7.

Si le modèle gère mal la sortie par schéma (erreurs « JSON invalide » répétées dans `ai_jobs.error`) :
`AI_LOCAL_JSON_MODE=object`.

## 7. Désactiver, arrêter, revenir en arrière

| Besoin | Commande (utilisateur `samae`) |
| --- | --- |
| Désactiver l'IA dans Samae (immédiat, rien n'est perdu) | `AI_PROVIDER=none` dans `.env`, puis `sudo systemctl restart samae` |
| Garder `/ia` mais couper les comptes rendus de réunion | `AI_MINUTES_ENABLED=false`, puis redémarrer Samae |
| Arrêter Ollama | `screen -S ollama -X quit` (relancé dans les 5 min par la crontab : retirer d'abord les deux lignes avec `crontab -e`) |
| Voir l'état | `screen -ls`, `curl -s 127.0.0.1:11434/api/version`, `~/ollama/bin/ollama ps`, `free -m` |
| Supprimer les modèles | `~/ollama/bin/ollama rm samae-qwen qwen3.5:9b` |
| Tout désinstaller | IA désactivée dans Samae, lignes retirées de la crontab, Ollama arrêté, puis `rm -r ~/ollama` |

Sans Ollama, Samae démarre et fonctionne (vérifié dans le code et par les tests, pas encore sur le VPS) : aucun
appel à Ollama au démarrage, `/ia` affiche une erreur propre, le classement des demandes passe aux règles et le
compte rendu hebdomadaire publie le compte rendu de secours. Attention : dans ce cas, le point de reprise du compte
rendu hebdomadaire avance quand même (les messages de la semaine ne seront pas relus par l'IA plus tard).
