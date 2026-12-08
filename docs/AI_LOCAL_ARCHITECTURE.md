# IA locale de Samae : architecture technique (1.20.0)

État : **préparé et testé localement, non déployé.** Rien n'a été installé sur le VPS. Ce document décrit
ce qui est dans le code ; l'étude d'origine est `ia/etude-ia-locale-vps.md` (fichiers du projet).

Documents liés : [implémentation](AI_LOCAL_IMPLEMENTATION.md) · [banc d'essai](AI_LOCAL_BENCHMARK.md) ·
[déploiement futur](AI_LOCAL_DEPLOYMENT.md) · [sécurité](AI_LOCAL_SECURITY.md).

## 1. Vue d'ensemble

```
Discord ──► Samae (Python)
              │ /ia question · bilan · relecture · discuter · reunion          (interactif, prioritaire)
              │ réunion close + enregistrement fini ──► ai_jobs (SQLite)        (tâches de fond)
              ▼                                              │
         AIAssistant ──► AIRouter ──┬─► LocalProvider ◄──────┤  AIWorker (1 tâche à la fois,
              │                     │   HTTP 127.0.0.1:11434 │  jamais pendant un enregistrement)
              │                     │   (Ollama, API OpenAI) │
              │                     └─► AnthropicProvider    │  MeetingMinutesService :
              │                         (seulement tâches    │  préparer → extraire (JSON) → VÉRIFIER
              │                          autorisées, jamais  │  → fusionner → gabarit → brouillon
              │                          les réunions)       ▼
              └── InferenceGate : un seul calcul local à la fois, /ia passe avant les tâches de fond
```

Le modèle extrait, **le code vérifie**, un humain valide.

## 2. Fournisseur `local` (`src/ai/local_provider.py`)

- Même interface que les autres (`complete(system, prompt, max_tokens) → AIResponse`), plus
  `complete_json(…, schema)` et `stream(…, on_text)`.
- Client `aiohttp` (déjà une dépendance, **aucune dépendance ajoutée**), `trust_env=False` (jamais de proxy).
- Requête : `POST {AI_LOCAL_URL}/chat/completions`, `temperature 0.2`, `max_tokens`, et pour le JSON
  `response_format = {"type": "json_schema", …}` (ou `{"type": "json_object"}` avec `AI_LOCAL_JSON_MODE=object`).
- Erreurs traduites, sans détail interne :

| Cas | Exception | Effet |
| --- | --- | --- |
| moteur injoignable, coupure | `AIUnavailable` | /ia : message « réessayez » ; tâche : nouvel essai |
| délai `AI_LOCAL_TIMEOUT_SECONDS` dépassé | `AIUnavailable` | idem |
| HTTP 408/429/5xx | `AIUnavailable` | idem |
| HTTP 404 (modèle inconnu) | `AIError` « vérifiez AI_LOCAL_MODEL » | |
| corps illisible, pas de `choices`, texte vide | `AIError` | |
| `finish_reason = length` | `AIResponse.truncated` (texte) ; `AIError` en JSON | réponse incomplète jamais utilisée comme JSON |
| JSON invalide ou pas un objet | `AIError` | morceau signalé « non analysé » |
| demande > `AI_LOCAL_MAX_PROMPT_CHARS` | `AIError` **avant** l'envoi | |
| réponse > 40 000 caractères | `AIError` | |

- Journaux : modèle, durée, tokens, résultat. **Jamais** le texte envoyé ni reçu.
- Threads CPU et taille de contexte : non réglables par l'API compatible OpenAI ; fixés dans le Modelfile
  (`PARAMETER num_thread`, `PARAMETER num_ctx`, voir [déploiement](AI_LOCAL_DEPLOYMENT.md)).

## 3. Routage par tâche (`src/ai/routing.py`)

Tâches : `question`, `discuter`, `bilan`, `relecture`, `projet` (/samae), `reunion`, `compte_rendu`.

| Configuration | Tâches non sensibles | `reunion`, `compte_rendu` |
| --- | --- | --- |
| `AI_PROVIDER=local` | local | local |
| `local` + `AI_EXTERNAL_TASKS=relecture` (+ `AI_API_KEY`) | `relecture` → Claude, le reste local | local |
| `AI_PROVIDER=anthropic` (comportement d'avant) | Claude | local si `AI_LOCAL_MODEL`, sinon **indisponibles** |
| `AI_PROVIDER=fake` | faux fournisseur | faux fournisseur (aucun réseau) |
| `AI_PROVIDER=none` | désactivé | désactivé |

`reunion` et `compte_rendu` sont dans `SENSITIVE_TASKS` : la configuration refuse de les mettre dans
`AI_EXTERNAL_TASKS`, le routeur les retire même si on le force, et le service des comptes rendus refuse
encore un fournisseur qui n'est pas local. **Trois verrous indépendants.**

Décision : l'étude prévoyait un interrupteur « API externe réunion par réunion ». La mission demande
« JAMAIS » ; c'est la règle la plus stricte qui est codée. Rouvrir cette porte demanderait une décision
explicite de l'équipe et un changement de code.

## 4. File de tâches persistante (`ai_jobs`, migration v19)

| Colonne | Rôle |
| --- | --- |
| `id`, `kind`, `meeting_id`, `payload` | identifiant, type (`compte_rendu`), réunion, options (jamais de transcription) |
| `dedup_key` | `compte_rendu:<réunion>` ; **index unique partiel** sur les tâches `pending`/`running` |
| `status` | `pending` → `running` → `completed` ou `failed` (CHECK) |
| `priority` | plus petit = plus urgent |
| `attempts`, `max_attempts` | essais (`AI_JOB_MAX_ATTEMPTS`, 3 par défaut) |
| `not_before` | prochain essai au plus tôt (attente après un échec) |
| `progress`, `error`, `result_ref` | avancement (« morceau 2/5 »), erreur technique courte, `minutes:<id>` |
| `created_at`, `started_at`, `finished_at`, `updated_at` | dates |

- **Pas de doublon** : `INSERT … WHERE NOT EXISTS` + index unique partiel (la base tranche une course).
  `once=True` (scan automatique) : jamais deux tâches pour une même réunion, même après un échec ; une relance
  passe par `MeetingMinutesService.request` (responsable ou admin).
- **Pas de traitement concurrent** : `claim_next` ne prend une tâche que s'il n'y en a aucune `running`.
- **Redémarrage** : `recover_interrupted` remet les `running` en `pending`, ou les passe en `failed` si
  elles ont épuisé leurs essais (une tâche qui ferait planter Samae ne boucle pas).
- `postpone` remet une tâche en attente **sans** compter d'essai (enregistrement en cours).

## 5. Worker IA (`src/services/ai_worker.py`)

- Une boucle asyncio, une tâche à la fois ; dort `15 s` (ou jusqu'à `wake()`) quand la file est vide.
- **Jamais pendant un enregistrement** : ne prend aucune tâche si un enregistrement est actif ; une tâche en
  cours vérifie entre chaque morceau et se remet en attente (`NotReady(retry=True)`).
- Erreurs : `AIUnavailable` ou `AIError` → nouvel essai après 1, 5 puis 15 min ; `NotReady(retry=False)`
  (réunion annulée, transcription supprimée, vide) → `failed` ; exception inattendue → journalisée sans
  contenu, nouvel essai. La boucle ne meurt jamais.
- Avancement : `ai_jobs.progress`. Priorité à Samae : la boucle Discord n'est jamais bloquée (HTTP local
  asynchrone, préparation du texte légère), et `InferenceGate` fait passer `/ia` avant les morceaux de
  compte rendu (le créneau est rendu entre deux morceaux).
- Démarré dans `setup_hook` **seulement** si `AI_MINUTES_ENABLED=true` et qu'un modèle local existe.

## 6. Comptes rendus automatiques (`src/services/meeting_minutes.py`)

1. **Conditions** (`check_ready`) : réunion `finished` ; aucun enregistrement actif, nulle part ; tous les
   enregistrements de la réunion terminés ; texte complet (`transcript_sent_at` posé par la fin annoncée du
   moteur, ou 15 min après l'arrêt) ; transcription non supprimée et non vide. Le scan (`enqueue_ready`) crée
   la tâche quand tout est vrai.
2. **Préparation (code)** : segments d'un même orateur à moins de 30 s fusionnés, hésitations retirées
   (« euh », « heu », « bah »…), `<` et `>` neutralisés, lignes `[HH:MM:SS] Orateur : texte`. L'orateur vient
   de Discord (jamais deviné). Glossaire : participants, responsable (+ fonction `glossary` prévue).
3. **Extraction par morceaux** de ~9 000 caractères (~3 000 tokens, 10-15 min), coupés entre deux tours,
   JSON imposé : `points`, `propositions`, `decisions_a_confirmer`, `actions` (+ `responsable`, `echeance`),
   `questions`, `informations` ; chaque élément = `texte`, `citation`, `horodatage`.
4. **Vérification (code)**, élément par élément :
   - citation (≥ 8 caractères) retrouvée mot pour mot (casse, accents, ponctuation ignorés) dans un tour,
     sinon rejet « citation introuvable » ;
   - horodatage à ±60 s d'un tour qui contient la citation, sinon rejet « horodatage » ;
   - citation ou texte qui ressemble à une consigne adressée à l'IA → rejet + compteur `injections`, signalé ;
   - « décision » dont la citation est au conditionnel ou interrogative → **proposition** ;
   - responsable gardé s'il est nommé dans le tour, ou si l'orateur parle de lui (« je… ») ; échéance gardée
     si elle est prononcée dans le tour ; sinon « non précisé ».
   Un morceau au JSON invalide est compté (« non analysé ») sans faire échouer le reste ; tous invalides → échec.
5. **Fusion (code)** : doublons (même section, même citation) retirés, ordre chronologique. **Résumé général**
   (IA) à partir des seuls éléments vérifiés ; s'il échoue ou contient une consigne : « Résumé indisponible ».
6. **Gabarit Python** : Résumé général · Points discutés · **Décisions officiellement validées** (uniquement les
   notes `decision` de `/reunion`) · Décisions probables à confirmer · Propositions · Actions à effectuer
   (enregistrées + entendues « à confirmer ») · Questions en suspens · Informations importantes · ligne de
   vérification (retenus, écartés, rétrogradés, injections). Markdown et `@` neutralisés.
7. **Brouillon** (`ai_meeting_minutes`, état `draft`) envoyé en message privé au responsable : fichier `.md`,
   aperçu, boutons persistants **Valider et publier / Corriger / Rejeter** (responsable ou admin, vérifié au clic).
8. **Publication** seulement d'un compte rendu `validated` (corrigé ou non), dans le salon du compte rendu
   officiel, sous le titre « validé par … ». Le compte rendu officiel figé n'est **jamais** modifié.

## 7. Évolution de `/ia`

| Action | Données | Fournisseur | Affichage |
| --- | --- | --- | --- |
| `question`, `bilan`, `relecture` (inchangées) | comme avant | routage | éphémère |
| `discuter` | question + 10 derniers messages du fil | routage (local par défaut) | fil public ouvert par Samae, message d'attente avec position dans la file, réponse progressive (modifiée toutes les 3 s) |
| `reunion` | comptes rendus officiels + comptes rendus IA validés (recherche par mots-clés, 5 sources) | **local seulement** | éphémère, sources citées |

- Historique `discuter` : `ai_conversations` / `ai_conversation_messages`, 10 messages lus, oublié après
  `AI_CONVERSATION_DAYS` (7) jours d'inactivité (purge quotidienne, comme l'historique des demandes).
- Quotas existants (`AI_DAILY_LIMIT`, `AI_COOLDOWN_SECONDS`, une demande à la fois par membre) appliqués à toutes les actions.
- L'IA ne modifie aucune donnée de Samae : elle n'a accès à aucun outil d'écriture.
- **Limite Discord** : sans l'intent privilégié « contenu des messages », Samae ne lit pas les messages du fil ;
  la suite de la conversation se fait en relançant `/ia action:discuter` **dans le fil**.

## 8. Ce qui n'est pas fait

Voir [AI_LOCAL_IMPLEMENTATION.md § Reste à faire](AI_LOCAL_IMPLEMENTATION.md#reste-à-faire).
