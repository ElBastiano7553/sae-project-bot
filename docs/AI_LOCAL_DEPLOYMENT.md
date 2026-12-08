# IA locale : procédure d'installation future sur le VPS (NON EXÉCUTÉE)

> ⚠️ **Rien de ce document n'a été exécuté.** Aucune connexion au VPS, aucune installation, aucun modèle
> téléchargé, aucun redémarrage. Chaque étape ci-dessous demande l'**accord explicite de Romain**, après le
> [banc d'essai](AI_LOCAL_BENCHMARK.md). Les commandes sont à lancer par Romain (ou avec lui) sur le serveur.

Rappels du serveur (à revérifier sur place) : Debian 12, 8 vCPU, ~23 Go de RAM, pas de GPU ; Samae tourne
dans `screen` sous l'utilisateur du bot, avec le moteur vocal (`voice-engine/`, faster-whisper `small` sur CPU).

## 0. Avant de commencer (points de contrôle)

1. Banc d'essai fait, modèle choisi, décisions d'équipe prises (voir [benchmark](AI_LOCAL_BENCHMARK.md) §6).
2. Conditions d'utilisation de l'hébergeur relues : usage CPU soutenu autorisé ?
3. Place disque : `df -h ~` (un modèle 8-9B en Q4 ≈ 5-6 Go ; 14B ≈ 9 Go).
4. Mémoire libre au repos, Samae et moteur vocal lancés : `free -m` (il faut ≥ 8 Go disponibles pour un 8-9B).
5. Sauvegarde de la base Samae à jour (`python -m src.ops backup`) avant la mise à jour 1.20.0 (migration v19,
   sauvegarde automatique aussi faite au démarrage).

## 1. Installer Ollama

Deux possibilités ; **A** est recommandée tant que le mot de passe sudo n'est pas retrouvé.

### A. Sans sudo, dans le dossier de l'utilisateur du bot (comme le moteur vocal)

```bash
mkdir -p ~/ollama && cd ~/ollama
curl -fsSL https://ollama.com/download/ollama-linux-amd64.tar.zst | tar x --zstd -C ~/ollama
~/ollama/bin/ollama -v
```

Lancement dans un `screen` dédié, **lié à 127.0.0.1 uniquement** :

```bash
screen -dmS ollama bash -c 'OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
  OLLAMA_KEEP_ALIVE=15m OLLAMA_MODELS=$HOME/ollama/models ~/ollama/bin/ollama serve >> ~/ollama/ollama.log 2>&1'
```

### B. Avec sudo (service systemd)

Script officiel (`curl -fsSL https://ollama.com/install.sh | sh`, à lire avant) ou archive dans `/usr`, puis
surcharge du service :

```ini
# sudo systemctl edit ollama
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_KEEP_ALIVE=15m"
```

### Réglages expliqués

| Variable | Valeur | Pourquoi |
| --- | --- | --- |
| `OLLAMA_HOST` | `127.0.0.1:11434` | défaut d'Ollama, écrit explicitement : jamais `0.0.0.0` |
| `OLLAMA_NUM_PARALLEL` | `1` | un seul calcul à la fois (Samae sérialise déjà) |
| `OLLAMA_MAX_LOADED_MODELS` | `1` | un seul modèle en mémoire (défaut CPU : 3) |
| `OLLAMA_KEEP_ALIVE` | `15m` | garde le modèle chargé entre deux morceaux d'un compte rendu |

## 2. Vérifier que le port n'est pas exposé

```bash
ss -ltnp | grep 11434          # doit montrer 127.0.0.1:11434 et RIEN d'autre
curl -s http://127.0.0.1:11434/api/version
```

Depuis un autre ordinateur, `curl http://<IP du VPS>:11434` doit **échouer**. Si un pare-feu est géré
(nftables/ufw, sudo), ajouter une règle qui refuse 11434 de l'extérieur, par sécurité en plus.

## 3. Télécharger le modèle et créer le modèle « Samae »

Seul trafic sortant de toute l'installation : le téléchargement des poids. Les noms exacts des modèles sont à
vérifier sur la bibliothèque Ollama au moment de l'installation (étiquettes Q4_K_M).

```bash
~/ollama/bin/ollama pull <qwen3.5 9B, quantification Q4_K_M>
cat > ~/ollama/Modelfile.samae <<'EOF'
FROM <même nom que ci-dessus>
PARAMETER num_ctx 8192
PARAMETER num_thread 4
PARAMETER temperature 0.2
EOF
~/ollama/bin/ollama create samae-qwen -f ~/ollama/Modelfile.samae
```

- `num_ctx 8192` : le défaut d'Ollama (4096 tokens) est trop court pour un morceau de 9 000 caractères +
  consignes + réponse JSON (Samae découpe pour tenir dans 8192).
- `num_thread 4` : moitié des 8 vCPU, pour laisser de la place à Samae et à faster-whisper (à ajuster selon le
  banc : l'IA ne tourne jamais pendant un enregistrement, mais le moteur vocal reste chargé).

## 4. Configurer Samae (`.env` du serveur)

Mise à jour du code (1.20.0) par la procédure habituelle de Romain (fusion locale, `git push vps`, `git pull`,
redémarrage dans `screen`) **seulement après accord**. Puis, par étapes :

```ini
# Étape 1 : /ia en local, comptes rendus encore désactivés
AI_PROVIDER=local
AI_LOCAL_URL=http://127.0.0.1:11434/v1
AI_LOCAL_MODEL=samae-qwen
AI_LOCAL_TIMEOUT_SECONDS=600
AI_MINUTES_ENABLED=false
AI_EXTERNAL_TASKS=
```

```ini
# Étape 2 (après 1-2 semaines sans souci) : comptes rendus en brouillon
AI_MINUTES_ENABLED=true
```

Si le modèle gère mal la sortie par schéma (erreurs « JSON invalide » répétées dans `ai_jobs.error`) :
`AI_LOCAL_JSON_MODE=object`.

Qwen3.5 est un modèle « à réflexion » : laissez `AI_LOCAL_THINK=false` (défaut). Sinon il dépense toute la limite
de longueur à réfléchir et renvoie une réponse vide (constaté sur le PC de test le 08/12/2026).

## 5. Vérifications après redémarrage

- `/etat` : « IA : activée ». Journal : « Comptes rendus IA activés (modèle local samae-qwen) » (étape 2).
- Plan de test manuel : [test-manuel.md § 1.20.0](test-manuel.md).
- Surveiller `free -m` et `ollama ps` pendant le premier compte rendu.

## 6. Retour arrière

- **Immédiat, sans redéployer** : `AI_PROVIDER=none` (ou `AI_MINUTES_ENABLED=false`) dans `.env`, redémarrer
  Samae. Les tables v19 restent (inutilisées), rien n'est perdu.
- Arrêter Ollama : `screen -S ollama -X quit` (A) ou `sudo systemctl stop ollama` (B).
- Code : retour à 1.19.0 par la procédure habituelle ; la base v19 ne s'ouvre pas avec 1.19.0 (« base plus
  récente ») : restaurer la sauvegarde `*-avantv19.sqlite3` faite automatiquement avant la migration, ou rester
  en 1.20.0 avec l'IA désactivée (recommandé).
- Supprimer les modèles : `ollama rm samae-qwen <modèle de base>`.
