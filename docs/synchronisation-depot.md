# Synchronisation du suivi avec le dépôt du jeu (1.15.0, Samae local)

Samae relie le code du jeu aux lignes du classeur de suivi (FEAT-xxx, GP-xxx…) en lisant le **dépôt Git
local** du jeu, sur la machine où il tourne. Aucune connexion Internet n'est nécessaire et GitHub n'est
plus une dépendance : aucune synchronisation distante n'est faite automatiquement.

## Fonctionnement

`/suivi action:synchroniser` (administrateurs), ou automatiquement toutes les `GAME_REPO_SYNC_MINUTES` :

1. Samae lance des commandes Git **de lecture seule** sur `GAME_REPO_PATH` (`rev-parse`, `log`), sans shell,
   avec un délai maximal, sans `fetch` ni `pull` (c'est l'équipe qui met son dépôt à jour) et sans prendre
   le verrou de l'index (`GIT_OPTIONAL_LOCKS=0`) : un `git commit` en même temps n'est pas gêné ;
2. il lit les commits de la branche courante depuis la dernière synchronisation (30 jours la première
   fois, 200 au plus) et les enregistre (table `repo_sync_items`, migration v16) avec les identifiants
   qu'ils citent : `FEAT-002` dans le message, ou `feat-002` dans un nom de branche fusionnée
   (« Merge branch 'feat-002-inventaire' ») ;
3. pour les lignes de FEATURES, GAMEPLAY, UI_UX et ART_DIRECTION citées, Samae **propose** un statut :
   - du code arrive sur une ligne **VALIDÉ** → proposition **EN COURS** ;
   - un commit annonce la fin (« termine FEAT-002 », « Closes FEAT-002 », « fix GP-003 ») d'une ligne
     VALIDÉ ou EN COURS → proposition **TERMINÉ** ;
4. un administrateur valide (`/suivi action:valider`) ou refuse (`/suivi action:refuser`) ; puis `/suivi action:enregistrer`
   écrit les modifications validées dans la copie locale du classeur (voir [suivi-excel.md](suivi-excel.md)).

Garde-fous : rien n'est proposé pour une ligne non validée par l'équipe (PROPOSÉ, À DISCUTER, À CLARIFIER),
ni pour une ligne TERMINÉ ou ABANDONNÉ ; un commit n'est lu qu'une fois ; une proposition identique déjà
en attente n'est pas refaite ; un identifiant absent du suivi est signalé ; la synchronisation automatique
n'écrit rien sur Discord.

`/suivi action:code cle:FEAT-002` liste les commits qui citent une ligne.

## Cas particuliers

| Situation | Comportement |
|---|---|
| `GAME_REPO_PATH` vide | `/suivi action:synchroniser` explique quoi remplir ; le reste du bot fonctionne |
| Dossier absent (disque débranché, chemin changé) | Message « Dépôt du jeu introuvable » ; rien n'est modifié |
| Dossier qui n'est pas un dépôt Git | Message explicite |
| Git non installé | Message explicite |
| Dépôt sans commit | Rien à lire, pas d'erreur |
| Git ne répond pas (disque lent) | Abandon après 20 s, réessayable |

## Configuration (.env)

| Variable | Rôle |
|---|---|
| `GAME_REPO_PATH` | Dossier du dépôt Git du jeu sur cette machine, par exemple `D:\Desktop\claude\lunasteh`. |
| `GAME_REPO_SYNC_MINUTES` | 0 (défaut) : seulement à la demande. Sinon entre 15 et 10080. Ne concerne que le dépôt local. (Ancien nom accepté : `GITHUB_SYNC_INTERVAL_MINUTES`.) |
| `GITHUB_SYNC_REPOSITORY`, `GITHUB_SYNC_TOKEN` | Facultatif, ancien mode : lecture de l'API GitHub, **seulement** si `GAME_REPO_PATH` est vide, et **seulement** à la demande (jamais automatiquement). Les webhooks GitHub ne déclenchent plus aucune lecture de GitHub. |

## Convention pour l'équipe

Citer l'identifiant dans les messages de commit, ou nommer la branche avec lui :

```
FEAT-004 : première version de l'arbre de compétences
Termine FEAT-002 : inventaire jouable
git switch -c feat-009-charms
```

## Fichiers

`src/tracker/game_repo.py` (lecture du dépôt local), `src/services/repo_sync.py` (lien avec le suivi),
`src/github/repo_sync.py` (mise en forme commune, et lecture GitHub facultative), `src/database/repo_sync.py`,
commandes dans `src/discord_bot/cogs/tracker.py`, tests dans `tests/test_local_mode.py` et `tests/test_repo_sync.py`.
