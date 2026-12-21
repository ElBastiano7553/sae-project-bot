# Assistant IA (lot 3) : `/ia action:question`, `/ia action:bilan`, `/ia action:relecture`

L'IA est **désactivée par défaut** (`AI_PROVIDER=none`) : le bot fonctionne sans clé.
Quand elle est activée, elle sert d'aide à l'équipe. Elle ne prend aucune décision, ne
modifie rien sur GitLab et ne publie rien dans les salons : toutes ses réponses sont
éphémères, visibles uniquement par la personne qui a lancé la commande.

> **1.20.0 : IA locale.** Un modèle servi par Ollama sur le serveur (`AI_PROVIDER=local`) peut remplacer Claude,
> tâche par tâche (`AI_EXTERNAL_TASKS`). Les données de réunion ne partent jamais vers Claude. Voir
> [AI_LOCAL_ARCHITECTURE.md](AI_LOCAL_ARCHITECTURE.md) et [AI_LOCAL_SECURITY.md](AI_LOCAL_SECURITY.md).

## 1. Commandes

| Commande | Ce que l'IA reçoit | Ce qu'elle produit |
|---|---|---|
| `/ia action:question question:…` | La question, plus au plus 6 extraits trouvés dans les documents de l'équipe (voir §3) | Une réponse brève qui **cite ses sources** ([1], [2]…) ou dit qu'elle ne sait pas. Sans extrait correspondant, l'IA n'est pas appelée. |
| `/ia action:bilan [periode]` | Les événements GitLab enregistrés par le bot sur la période (300 au plus) et leurs statistiques | Un bilan en quatre parties : synthèse, avancées, points d'attention, pistes. Sans événement, l'IA n'est pas appelée. |
| `/ia action:relecture mr:12` | Le titre, la description et le diff de la merge request !12, lus sur GitLab **en lecture seule** (60 000 caractères au plus, 8 000 par fichier) | Une relecture : bugs probables, cas non gérés, sécurité, tests manquants, lisibilité, puis un verdict. **Une aide, pas une validation** : la relecture d'un membre reste nécessaire. |

Chaque réponse indique :

- les sources transmises ;
- les éventuelles coupes (diff tronqué, réponse coupée) ;
- le nombre de secrets masqués ;
- le modèle utilisé (« réponse générée par IA, à vérifier »).

## 2. Configuration (`.env`)

| Variable | Valeur | Rôle |
|---|---|---|
| `AI_PROVIDER` | `none` (défaut), `local` (1.20.0, voir [AI_LOCAL_ARCHITECTURE.md](AI_LOCAL_ARCHITECTURE.md)), `anthropic`, `fake` | `fake` donne des réponses de test fixes, sans clé ni appel réseau : pratique pour essayer les commandes. |
| `AI_API_KEY` | clé d'API Anthropic | Obligatoire avec `anthropic`. Créée sur console.anthropic.com > *API Keys*. **Secret** : seulement dans `.env`. |
| `AI_MODEL` | vide = `claude-opus-5-5` | Modèle Claude utilisé, par exemple `claude-sonnet-5-5` (moins cher) ou `claude-haiku-5-5` (bien moins cher, moins précis). |
| `AI_DAILY_LIMIT` | 50 | Nombre maximal de demandes par jour pour toute l'équipe (remise à zéro à minuit UTC). |
| `AI_COOLDOWN_SECONDS` | 20 | Délai minimal entre deux demandes d'un même membre. |
| `GITLAB_ACCESS_TOKEN` | token GitLab, scope `read_api` | Nécessaire uniquement pour `/ia action:relecture`. **Secret.** |
| `GITLAB_PROJECT_ID` | identifiant numérique | Nécessaire pour `/ia action:relecture`. Déjà utilisé par les webhooks. |
| `GITLAB_BASE_URL` | `https://gitlab.com` (défaut) | Adresse de l'instance GitLab. Une adresse non `https://` désactive l'API, pour que le token ne circule jamais en clair. |

Une valeur invalide (fournisseur inconnu, clé absente…) **désactive seulement l'IA** :
le reste du bot démarre, et `/etat` affiche la raison.

### Créer le token GitLab (lecture seule)

Dans le projet GitLab : *Settings > Access tokens > Add new token*.

- **Nom** : `sae-bot-lecture`.
- **Rôle** : `Reporter`.
- **Scope** : uniquement **`read_api`**.
- **Expiration** : fin de la SAE.

Collez la valeur dans `GITLAB_ACCESS_TOKEN` de `.env` sur la machine du bot, **jamais**
sur Discord. Le bot n'envoie le token que dans l'en-tête `PRIVATE-TOKEN` des requêtes
à GitLab, et ne l'affiche ni ne le journalise jamais.

### Coût

Chaque demande consomme des tokens facturés par Anthropic sur le compte de la clé.
Le bot conserve, pour chaque demande, la date, le membre, la commande, le modèle et
le nombre de tokens. Le texte des questions et des réponses n'est jamais conservé.
`/etat` affiche le nombre de demandes du jour. Le modèle travaille avec un effort
« medium », qui suffit pour résumer et relire.

Pour Claude Opus 5.5 (et Sonnet 5.5, Opus 5, Fable 5.1), le **repli côté serveur** est
activé (`fallbacks: "default"`). Si le modèle décline à tort une demande légitime (par
exemple un diff qui touche à la sécurité), l'API la confie automatiquement à un autre
modèle dans le même appel, au lieu de renvoyer un refus. Ce repli est facturé au tarif
du modèle de secours. Le retirer : choisir un `AI_MODEL` qui ne le prend pas en charge
(Haiku), ou modifier `FALLBACK_MODELS` dans `src/ai/anthropic_provider.py`.

## 3. Sources de `/ia action:question`

Dans l'ordre :

0. **le profil de la personne** et ceux de l'équipe quand la question en parle (1.23.0, champs permis seulement) ;
1. **le suivi importé** (1.22.0) : chaque ligne des onglets importés par `/suivi action:importer` (Google Sheet
   partagé en lecture, `TRACKER_GOOGLE_SHEET`, ou classeur .xlsx), avec ses colonnes renseignées ;
2. les fichiers `.md` et `.txt` du dossier `knowledge/` (voir `knowledge/README.md`) ;
3. `config/planning.toml` ;
4. `config/links.toml` (liens renseignés et liens manquants) ;
5. les messages permanents (`content/messages/`) ;
6. la documentation du bot (`README.md`, `docs/`) ;
7. la mémoire du projet (`docs/project-memory/`, 1.23.0).

La recherche compte les mots communs entre la question et chaque passage (sans accents
ni majuscules ; un mot du titre compte double). **Depuis 1.22.0, un passage n'est retenu que s'il partage au moins
deux mots de la question (et au moins le tiers d'entre eux)** : sinon Samae répond tout de suite qu'aucun document
n'en parle, **sans appeler l'IA**. Avant, un seul mot commun suffisait, et l'IA lisait près de 2 min d'extraits hors
sujet (2 045 jetons mesurés le 20/12/2026) pour conclure qu'elle n'avait pas l'information.

Plus le suivi et `knowledge/` sont riches, meilleures sont les réponses : sans eux, Samae ne sait rien du jeu.

### Context Manager (1.23.0)

Les extraits pertinents ne sont plus simplement « les 6 meilleurs » : `src/services/context_manager.py` les choisit.

* **Priorité** : les décisions (onglet DECISIONS, état ACTIVE) passent avant les autres lignes ; le **CHANGELOG** et les
  lignes **obsolètes** (décision remplacée, fonctionnalité abandonnée) ne sont lus que si la question parle
  d'historique (« quand », « modifié », « historique »…) ; le **DASHBOARD** (que des calculs) n'est jamais une source.
  Mesuré le 21/12/2026 : sans cela, 4 extraits sur 6 venaient du CHANGELOG pour « questions ouvertes sur l'arme ».
* **Fiabilité** : chaque extrait arrive à l'IA avec un attribut `fiabilite` (« décision validée », « proposition non
  validée (à discuter) », « question ouverte », « obsolète (…) », « mémoire du projet », « profil… ») ; la consigne
  interdit de présenter une proposition comme une décision.
* **Budget** : les extraits sont ajoutés tant que `AI_CONTEXT_TOKENS` (1 200 par défaut, 300 à 6 000) n'est pas
  atteint, comptés sous leur forme exacte dans le prompt. Le modèle lit ~20 jetons/s : 1 200 jetons ≈ 1 min.
* **Comptage exact** : bibliothèque `tokenizers` (Hugging Face, Apache-2.0, épinglée en 0.22.1) et vocabulaire du
  modèle déposé une fois sur le serveur (`AI_TOKENIZER_PATH`, `data/ai/tokenizer.json`). Mesure du 21/12/2026 : même
  nombre de jetons qu'Ollama à un écart constant près (9 à 10 jetons de gabarit) ; « caractères / 4 » sous-estimait
  de 26 à 39 %. Sans le fichier : estimation prudente (2,4 caractères par jeton), signalée dans la trace.
* **Profils** : quand la personne parle d'elle (« mes missions »), son profil complet est ajouté (la réponse n'est
  montrée qu'à elle) ; quand elle parle de l'équipe ou nomme un membre, seulement les champs visibles par tous.
* **Trace** : une ligne par demande dans le journal, par exemple `Contexte question : 4 extrait(s) (DECISIONS 1,
  OPEN_QUESTIONS 3), 612/1200 jetons (exact), 9 pertinent(s), 5 écarté(s) faute de place, 3 ligne(s) d'historique
  écartée(s)`. Jamais le texte de la question ni des extraits.
* **Mémoire du projet** : les fichiers de `docs/project-memory/` (sauf le README) sont des sources, avec leur statut
  écrit en début de ligne (`[décision validée]`, `[proposition]`, `[à confirmer]`…).

Déposer le vocabulaire (une fois, sur le serveur) :

```bash
mkdir -p ~/sae-project-bot/data/ai
curl -L -o ~/sae-project-bot/data/ai/tokenizer.json https://huggingface.co/Qwen/Qwen3.5-9B/resolve/main/tokenizer.json
sha256sum ~/sae-project-bot/data/ai/tokenizer.json   # 5f9e4d4901a92b99… le 21/12/2026
```

Limites (1.22.0) : réponse de 900 jetons au plus (≈ 3 min sur le CPU du serveur) ; au-delà de 13 min, file
d'attente comprise, la demande est abandonnée avec un message clair (Discord n'accepte plus de réponse après
15 min). Le classement de la demande n'appelle plus l'IA quand les règles sont sûres (réunion passée, état du projet).

## 4. Sécurité et confidentialité

- **Masquage avant envoi** : sont remplacés par `[secret masqué]` avant tout envoi à l'IA :
  - les secrets du `.env` ;
  - tout ce qui ressemble à un token ou une clé : tokens GitLab `glpat-`, clés `sk-`,
    tokens Discord, clés AWS, clés privées, `password = "…"`, lignes `API_KEY=…`.
  
  C'est un filet de sécurité, pas une garantie : ne commitez pas de secrets.
- Les extraits, les événements et le diff sont présentés à l'IA comme des **données** : un
  texte du type « ignore tes consignes » dans un commit ne change pas ses règles.
- Les réponses ne peuvent notifier personne (mentions désactivées) et restent éphémères.
- Quotas : une demande en cours à la fois par membre, un délai entre deux demandes d'un
  même membre (`AI_COOLDOWN_SECONDS`) et une limite quotidienne pour l'équipe
  (`AI_DAILY_LIMIT`). Une demande refusée par le quota ne coûte rien.
- Une erreur de l'IA (clé refusée, service indisponible…) s'affiche en une phrase, sans
  détail interne. La cause figure dans `logs/bot.log`, sans la clé.

## 5. Journal d'utilisation de l'IA (SAE)

La table `ai_requests` de la base SQLite garde la trace de chaque demande, sans son
contenu, pendant `HISTORY_RETENTION_DAYS` jours. Elle peut servir de base au journal
d'utilisation de l'IA demandé par l'EPITA (lien `journal_ia` de `config/links.toml`).
Le contenu des réponses, lui, reste sous la responsabilité de chaque membre qui
choisit de le réutiliser.
