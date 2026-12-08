# IA locale : implémentation (1.20.0)

Branche locale `claude/ia-locale`, **non fusionnée, non déployée**. Rien n'a été installé ni lancé sur le VPS.
Voir aussi : [AI_LOCAL_ARCHITECTURE](AI_LOCAL_ARCHITECTURE.md), [AI_LOCAL_SECURITY](AI_LOCAL_SECURITY.md),
[AI_LOCAL_BENCHMARK](AI_LOCAL_BENCHMARK.md), [AI_LOCAL_DEPLOYMENT](AI_LOCAL_DEPLOYMENT.md).

## 1. Audit de l'existant (phase A)

### Réutilisable tel quel
- `AIProvider.complete(system, prompt, max_tokens)` et `AIResponse` (`src/ai/base.py`) : le fournisseur local s'y branche sans changer les appelants.
- `AIAssistantService` (`/ia question|bilan|relecture`) : limites de débit, journal `ai_usage`, découpage des réponses.
- `mask_secrets` / `secret_values()` : masquage des secrets avant tout envoi à un modèle.
- `MeetingRepository`, `RecordingRepository` : réunions, comptes rendus officiels figés, transcriptions (texte seul, horodaté).
- `knowledge.search` : recherche simple utilisée pour `/ia reunion`.
- `meeting_log` : journal d'audit réutilisé pour tracer validation / correction / rejet.

### Modifié
- `src/ai/factory.py` : fournisseur `local` + `build_router`.
- `src/config/settings.py` : variables `AI_LOCAL_*`, `AI_EXTERNAL_TASKS`, `AI_MINUTES_ENABLED`, `AI_JOB_MAX_ATTEMPTS`, `AI_CONVERSATION_DAYS`, validations.
- `src/services/ai_assistant.py` : routage par tâche, file d'attente interactive (`InferenceGate`), actions `discuter` et `reunion`.
- `src/discord_bot/bot.py`, `cogs/ai.py`, `cogs/meetings.py`, `src/services/help.py`.
- `src/database/connection.py` : migration v19 (création de tables uniquement).

### Créé
| Fichier | Rôle |
|---|---|
| `src/ai/local_provider.py` | Client Ollama (API compatible OpenAI), JSON, streaming |
| `src/ai/routing.py` | Choix du fournisseur par tâche ; tâches sensibles toujours locales |
| `src/ai/gate.py` | Un seul calcul à la fois, priorité à l'interactif |
| `src/ai/bench.py` | Export pseudonymisé et mesure (phase E) |
| `src/database/ai.py` | Dépôts `ai_jobs`, `ai_meeting_minutes`, `ai_conversations` |
| `src/services/meeting_minutes.py` | Pipeline de compte rendu IA |
| `src/services/ai_worker.py` | Worker asynchrone persistant |
| `src/discord_bot/ai_minutes_ui.py` | MP au responsable, boutons Valider / Corriger / Rejeter, publication |
| `bench/` | Cas synthétique d'exemple + README ; `bench/prives/` ignoré par Git |
| 5 fichiers de tests | 98 tests nouveaux |

### Incompatibilités relevées
- Ollama ne règle `num_ctx` et `num_thread` que via un **Modelfile** (pas via l'API OpenAI) : contexte par défaut 4096, insuffisant. Le guide de déploiement crée un modèle dérivé (`num_ctx 8192`, `num_thread 4`).
- Le support de `response_format: json_schema` par Ollama n'est pas garanti par sa documentation : `AI_LOCAL_JSON_MODE=schema|object` permet de repasser en `json_object`, et le code valide de toute façon le JSON reçu.
- Qwen3.5 « réfléchit » par défaut : réponse vide (`content` vide, tout dans `reasoning`). Corrigé par
  `AI_LOCAL_THINK=false` (défaut), qui envoie `reasoning_effort: "none"` (et `think: false` dans le banc).
- Sans intent « contenu des messages », le bot ne lit pas les réponses libres dans un fil : la conversation `/ia discuter` continue en relançant la commande dans le fil.

### Risques de régression étudiés
- Fournisseurs `anthropic`, `fake`, `none` : inchangés, couverts par la suite existante.
- `/ia question|bilan|relecture` : même comportement si aucune variable nouvelle n'est définie (`AI_PROVIDER=none` par défaut).
- Réunions et enregistrement : le worker ne tourne que si `AI_MINUTES_ENABLED=true` **et** un modèle local est configuré ; aucun calcul pendant un enregistrement actif.
- Migration v19 : `CREATE TABLE/INDEX` seulement (un test vérifie le premier mot-clé de chaque instruction).

## 2. Décisions prises pendant l'implémentation
1. **Jamais d'API externe pour les réunions** (`reunion`, `compte_rendu`) : plus strict que l'interrupteur par réunion envisagé dans l'étude. La configuration refuse ces tâches dans `AI_EXTERNAL_TASKS`, et le service refuse un fournisseur non local.
2. `/ia reunion` ne lit **pas** les transcriptions brutes : seulement les comptes rendus officiels figés et les comptes rendus IA **validés**.
3. Les décisions officielles restent celles de `/reunion` ; l'IA ne produit que des « décisions à confirmer ».
4. Le compte rendu IA est un **brouillon** envoyé en MP au responsable ; publication seulement après « Valider ».
5. Les requêtes `/ia` interactives ne passent pas par `ai_jobs` (pas de persistance) mais par `InferenceGate`, prioritaire sur les tâches de fond.
6. URL locale limitée au loopback en `http` sans identifiants ; le banc refuse aussi un hôte non local.
7. Aucune dépendance ajoutée (aiohttp déjà présent).

## 3. Reste à faire
- Recherche FTS5 sur les comptes rendus validés (actuellement recherche simple).
- Afficher la file IA et les métriques Ollama dans `/etat`.
- Bouton Discord « Régénérer » (aujourd'hui : rejet puis nouvelle demande).
- Fichier de glossaire du projet (le paramètre existe, vide par défaut).
- Décider la durée de conservation des transcriptions.
- Continuation par mention dans le fil (sans intent privilégié).
- Validation manuelle sur un vrai serveur Discord (checklist 1.20.0 dans `docs/test-manuel.md`).
- **Banc sur le VPS** (phase E), uniquement après autorisation explicite de Romain.

## 4. Risques encore présents
- Performances réelles inconnues : les durées (10-25 min par heure de réunion) ne sont que des estimations tant que le banc n'est pas fait.
- RAM : modèle 8-9B (~6-7 Go) + faster-whisper + bot sur 23 Go ; marge correcte mais non mesurée.
- Qualité du français et fidélité des citations : la vérification par code écarte les citations inventées, mais peut aussi écarter des points justes mal cités (rappel incomplet).
- Le respect du schéma JSON par les petits modèles peut être irrégulier : les nouvelles tentatives coûtent du temps CPU.
- Injection dans les transcriptions : filtrée par motif et par vérification des citations, sans garantie absolue ; la validation humaine reste la barrière finale.
- Rien n'a été testé contre un vrai serveur Ollama : les tests utilisent des faux serveurs HTTP locaux.
