# Historique des versions

Format : une entrée par version, la plus récente d'abord. Détail de chaque version dans les guides de
`docs/` et dans l'historique Git. « Non déployé » : fusionné ou proposé, pas encore en service.

## 1.24.0 (21/12/2026, branche `claude/conversation-1.24`, **non déployé**)

Synchronisation du Google Sheet, conversation continue dans un fil et propositions de mise à jour.
Guide : [docs/conversation.md](docs/conversation.md).

- **Synchronisation automatique du Google Sheet** (`TRACKER_SYNC_MINUTES`, 10 min par défaut) : empreinte SHA-256,
  réimport seulement si le contenu a changé, fichier lu hors de la boucle puis importé dans une transaction ;
  panne ou fichier tronqué : dernière copie valide conservée, attente doublée jusqu'à 1 h ; verrou contre les
  synchronisations simultanées. `/suivi action:google` (admins) : vérification immédiate et état (dernière réussite,
  dernier import, empreinte, erreurs). Le Context Manager journalise la version des données lues.
- **Conversation continue** (`AI_THREADS_ENABLED`, désactivée par défaut) : bouton « Continuer dans un fil » sous
  les réponses de `/ia` ; dans les fils ouverts par Samae, on écrit sans `/ia`. Chaque message passe par le Context
  Manager (sujet en cours compris, profils limités aux champs visibles par l'équipe), avec résumé glissant des
  conversations longues et faits notés jamais résumés. Seuls les fils créés par Samae, jamais les bots, jamais deux
  fois le même message (identifiant réservé en base), un verrou par fil. Une discussion `/ia` lit maintenant le
  projet.
- **Corrections et propositions** : les messages qui annoncent un changement sont classés (9 catégories, JSON
  vérifié, identifiants contrôlés) ; correction ou décision : proposition (nouvelle décision, ancienne en REMPLACÉE,
  questions en RÉSOLUE) ; idée : IDEAS seulement ; ambigu : question posée. Boutons Valider, Refuser, Demander une
  précision réservés aux administrateurs Discord (vérifiés à chaque clic et dans le service), double validation
  impossible, CHANGELOG ajouté à la validation. Appliqué au suivi de Samae ; **pas encore écrit dans le Google
  Sheet** (1.25.0), et dit comme tel.
- **Intent « Message Content »** : demandé si le compte rendu hebdomadaire **ou** la conversation est activé ;
  l'un n'active pas l'autre.
- Correction : une ligne ajoutée au CHANGELOG par Samae n'écrase plus « Nouvelle information » par un numéro (la
  détection prenait cette colonne pour un identifiant « No… »).
- Migration v22 (création de tables seulement) : `ai_thread_messages`, `ai_conversation_state`, `ai_proposals`.

## 1.23.1 (21/12/2026, déployé le 21/12/2026 sur le VPS)

- **Filtre par sujet** pour `/samae` et `/ia` (demandes rangées « état du projet ») : « questions ouvertes sur
  l'arme », « décisions sur l'ambiance », « idées sur le mana », « fonctionnalités restantes pour la carte » ne
  listent plus tout le classeur mais les lignes qui en parlent, toujours sans IA et instantanément. Les mots de la
  demande elle-même sont ignorés, ainsi que les mots trop courants pour trier (présents dans plus de 25 % des
  lignes du suivi, comme « joueur » ou « jeu ») ; les pluriels sont rapprochés (« arme » / « armes »). Sans sujet,
  rien ne change. Constat du 21/12/2026 : « questions ouvertes sur l'arme du joueur » renvoyait les 17 questions.
  Vérifié sur une copie du vrai suivi : Q-009, Q-010, Q-011, Q-018.

## 1.23.0 (21/12/2026, déployé le 21/12/2026 sur le VPS)

Mémoire du projet, profils des membres et Context Manager.

- **Import du Google Sheet corrigé** : `StreamReader.read(n)` d'aiohttp rend au plus n octets ; Samae ne gardait
  que le premier morceau du classeur (288 Kio) et `/suivi action:importer` depuis le Google Sheet échouait
  toujours (« Classeur illisible (BadZipFile) »). Même défaut corrigé pour les réponses de l'API GitLab
  (`src/http_body.py`, test qui reproduit l'envoi en plusieurs morceaux).
- **Context Manager** (`src/services/context_manager.py`, [guide](docs/ai.md#3-sources-de-ia-actionquestion)) : pour
  chaque question de `/ia` et `/samae`, les extraits sont choisis par pertinence puis priorité (décisions d'abord,
  historique du CHANGELOG seulement si la question en parle, DASHBOARD jamais), dans un budget de jetons
  (`AI_CONTEXT_TOKENS`, 1 200 par défaut) compté avec le vocabulaire du modèle (`tokenizers` 0.22.1 et
  `AI_TOKENIZER_PATH`) ; sans vocabulaire, estimation prudente. Trace dans le journal (origines, jetons,
  méthode, écartés), jamais le texte.
- **Fiabilité des sources** : chaque extrait porte une fiabilité (« décision validée », « proposition non
  validée (à discuter) », « question ouverte », « obsolète »…) tirée de son statut ; l'IA a pour consigne de ne
  jamais présenter une proposition comme une décision.
- **Profils des membres** (`/profil`, migration v21, [guide](docs/profils.md)) : rôle, responsabilités et missions
  (administrateurs), compétences, intérêts et disponibilités (le membre seul) ; privés par défaut,
  disponibilités jamais montrées aux autres ; historique de chaque changement ; aucun classement. `/ia` lit le
  profil de la personne quand elle parle d'elle, et les champs publics de l'équipe quand elle parle de l'équipe.
- **Mémoire du projet** (`docs/project-memory/`) : projet, game design, décisions, équipe, missions, technique,
  architecture, questions ouvertes ; chaque information porte son statut et sa source. Lue par l'IA.

Mesures sur le VPS (21/12/2026) : comptage `tokenizers` = jetons d'Ollama moins un écart constant de 9 à 10 ;
« caractères / 4 » sous-estimait de 26 à 39 % ; chargement du vocabulaire 0,9 s et ~130 Mo, 9 ms pour
6 000 caractères.

## 1.22.0 (21/12/2026, déployé le 21/12/2026 sur le VPS)

Fiabilisation de l'IA locale, d'après l'audit du 20/12/2026 et les mesures sur le VPS.

- **`/ia` : fin des réponses longues et inutiles.** La recherche documentaire exige au moins deux mots communs
  (et le tiers des mots de la question) ; sinon, réponse immédiate sans appel à l'IA. Avant, un seul mot commun
  ramenait 6 extraits hors sujet que l'IA lisait ~2 min pour répondre « pas assez d'informations ».
- **`/ia` lit le suivi importé** (`/suivi action:importer`, Google Sheet ou classeur) : FEATURES, DECISIONS,
  OPEN_QUESTIONS… deviennent des sources citables. Aussi pour `/samae`.
- **`/ia` bornée** : réponse de 900 jetons au plus (8 000 avant, plus que le contexte de 8 192), abandon propre
  après 13 min (file comprise) au lieu d'une réponse perdue après les 15 min de Discord ; classement sans IA quand
  les règles sont sûres (≈ 15 s de gagnées). Contexte d'équipe : « le jeu vidéo LUNASTEH » (et non « en Python »).
- **Compte rendu hebdomadaire** : fusion des morceaux par le code (un appel de moins, ~5 min) ; parties déjà
  rédigées gardées si le budget est épuisé ou qu'un morceau échoue ; réponse coupée refusée ; passage automatique
  reporté si l'IA est injoignable (au lieu de marquer les messages comme lus) ; suggestions du Google Sheet en JSON
  imposé et revalidé (catégories traduites en onglets réels, décision toujours « à confirmer par un admin »),
  10 min au plus. Mesuré sur le VPS (messages fictifs) : 187 s, réponse complète, répartie sur 6 onglets ; avant :
  266 s, onglets inventés, réponse coupée.
- Aucune migration, aucun nouveau réglage `.env`.

## 1.21.2 (20/12/2026, déployé le 20/12/2026 sur le VPS)

- **Correctif** : les passages automatiques du compte rendu hebdomadaire lisent le point de reprise **du salon
  configuré**, et non le plus récent du serveur. Avant, un passage manuel sur un autre salon (essai) les arrêtait
  sans aucun message. Un nouveau salon configuré repart du créneau actuel au lieu d'hériter de l'ancien.
- Documentation de l'IA locale réellement installée sur le VPS (`docs/AI_LOCAL_DEPLOYMENT.md`) : Ollama 0.40.25,
  `samae-qwen`, 6 fils, `nice`, crontab, mesures et tests réellement faits, désactivation.

## 1.21.1 (20/12/2026, déployé le 20/12/2026 sur le VPS)

- **Mise à jour du Google Sheet publiée dans le salon** (`WEEKLY_REPORTS_DESTINATION=salon`) : les suggestions par
  onglet, le fichier `prompt-gdd-JJ-MM.txt` et les images ré-attachées sont publiés dans le fil du compte rendu
  (dans le salon si le fil ne peut pas être créé), au lieu d'un MP. `mp` reste la valeur par défaut ; les
  destinataires de `WEEKLY_REPORTS_DM_USER_IDS` reçoivent toujours le MP dans les deux cas.
- Un échec de publication dans le salon est noté dans le passage sans bloquer les MP ; `/admin action:comptes_rendus`
  affiche « Mise à jour du Sheet » (fil et/ou nombre de destinataires). Aucune migration.

## 1.21.0 (09/12/2026, déployé le 20/12/2026 sur le VPS)

- **Compte rendu hebdomadaire du salon `#comptes-rendus`** (désactivé par défaut, `WEEKLY_REPORTS_*`) : chaque
  semaine (dimanche 20 h, heure de Paris, par défaut), Samae relit les nouveaux messages (premier passage : 7 jours),
  annonce le nombre de messages, d'auteurs et d'images, puis publie un compte rendu dans un fil sous l'annonce.
- Rédaction par l'**IA locale** (tâche `hebdo`, jamais vers une API externe), par morceaux puis fusion, consignes
  strictes (rien d'inventé, thèmes, auteur cité, images « non lues par l'IA ») et mention « Brouillon généré par IA,
  à vérifier » ; **compte rendu de secours** sans IA (absente, en échec, trop lente, enregistrement vocal en cours).
- **Message privé** (`WEEKLY_REPORTS_DM_USER_IDS`) : mises à jour du Google Sheet **suggérées** par onglet, fichier
  `prompt-gdd-JJ-MM.txt` (prompt complet pour une IA qui a accès au Sheet, `GDD_SHEET_URL`) et jusqu'à 10 images
  ré-attachées (les liens Discord expirent). Samae n'écrit jamais dans le Sheet.
- Tâche vérifiée toutes les 10 min : idempotente, rattrape un créneau manqué, un seul passage à la fois, pas pendant un
  enregistrement vocal ; point de reprise avancé seulement après l'annonce ; MP en échec journalisé sans bloquer.
- `/admin action:comptes_rendus` : état, derniers passages, lancement manuel après confirmation.
- Demande l'intent privilégié **Message Content** quand la fonction est activée (message clair si Discord le refuse).
- Migration v20 (créations seulement) : `weekly_report_checkpoints`, `weekly_report_runs` (aucun texte de message
  stocké). Essayée sur une copie de la base de production (v18 → v20, données intactes).

## 1.20.1 (09/12/2026, déployé sur le nouveau VPS)

- **Contrôle de structure selon le profil** : au démarrage (et dans `/admin`), un salon réservé à un autre profil
  que celui de `[refonte] profile` (« projet » par défaut) n'est plus signalé absent. Fin des fausses alertes
  « présentations » et « modération » sur un serveur refondu en « Projet d'équipe ». Le journal compte les salons
  du profil : « Structure : 32/32 salons utilisables (profil projet) ».

## 1.20.0 (08/12/2026, déployé le 09/12/2026 sur le nouveau VPS)

- **IA locale préparée** (aucune installation faite sur le VPS) : fournisseur `local` (Ollama sur 127.0.0.1,
  API compatible OpenAI, `AI_LOCAL_*`), adresse refusée si elle n'est pas locale ; erreurs, délai, réponses
  tronquées, JSON invalide et réponses trop longues gérés ; journaux sans texte. Guides : `docs/AI_LOCAL_*.md`.
- **Routage par tâche** (`src/ai/routing.py`) : local par défaut ; API externe seulement pour les tâches listées
  dans `AI_EXTERNAL_TASKS` (ou toutes avec `AI_PROVIDER=anthropic`, comme avant) ; `reunion` et `compte_rendu`
  ne peuvent **jamais** partir vers l'extérieur.
- **File de tâches persistante** `ai_jobs` et **worker IA** : une tâche à la fois, jamais pendant un
  enregistrement, nouveaux essais (1, 5, 15 min), reprise après redémarrage ; créneau de calcul unique où `/ia`
  passe avant les tâches de fond.
- **Comptes rendus de réunion par l'IA** (désactivés par défaut, `AI_MINUTES_ENABLED`) : extraction par morceaux
  en JSON, citations et horodatages **vérifiés par le code**, responsables et échéances « non précisé » s'ils ne
  sont pas prononcés, « décisions » au conditionnel rétrogradées, consignes injectées ignorées et signalées,
  gabarit Python ; brouillon en message privé au responsable (Valider / Corriger / Rejeter), publication après
  validation seulement. Les décisions officielles viennent uniquement de `/reunion`. Compte rendu officiel intact.
- **`/ia demande:…`** : une seule option ; l'IA locale classe la demande (question, état du projet, bilan GitLab, relecture « !12 », réunions passées, discussion) et l'annonce ; mots-clés de secours ; numéro de MR jamais deviné. Remplace `/ia action:… question/periode/mr`.
- Testé sur PC avec Ollama : `AI_LOCAL_THINK=false` (Qwen3.5 répondait vide), citations vérifiées même avec « [heure] Nom : » recopié, consignes de `/ia` sans avancement inventé.
- Banc d'essai : `python -m src.ai.bench exporter|mesurer` (export pseudonymisé, mesures, fidélité).
- Migration v19 (créations seulement) : `ai_jobs`, `ai_meeting_minutes`, `ai_conversations`,
  `ai_conversation_messages`.

## 1.19.0 (08/12/2026, branche `feature/moteur-vocal-vps`)

- **Le moteur vocal tourne sur le serveur**, à côté de Samae : plus besoin d'un PC allumé ni d'une carte
  graphique pendant les réunions. Il rejoint le dépôt dans `voice-engine/` (Node, @discordjs/voice, aucun
  client Gateway ni token Discord), repris du dépôt `claude-meeting-assistant` (commit `d8c7498`) sans la
  partie analyse ni l'outillage de la phase 0 (archivée dans `docs/archives/phase0/`).
- Transcription sur le processeur du VPS : faster-whisper, modèle `small` par défaut (mesuré 3,7 fois plus
  rapide que le temps réel sur le VPS ; `large-v3-turbo` trop lent sans carte graphique). Rien d'écrit sur le
  disque par le moteur, journal sans jeton ni texte transcrit.
- **Transcription envoyée en message privé** à la fin de l'enregistrement (fichier .txt, une seule fois) à la
  personne qui l'a lancé et au responsable de la réunion ; envoi de secours 30 min après la fin si le moteur
  s'est arrêté. Messages privés fermés : rien d'envoyé, le bouton **Transcription** reste.
- Protocole du pont **v2** : `recording_done` (moteur → Samae, renvoyé jusqu'à l'accusé) et `done_ack`.
  Le moteur et Samae doivent être mis à jour ensemble.
- Migration v18 (ajout d'une colonne seulement) : `meeting_recordings.transcript_sent_at`.
- Script `deploy/voice-engine.sh` (`installer`, `demarrer`, `arreter`, `etat`), sans sudo ; test de contrat
  qui lance le vrai moteur contre le vrai pont (`tests/test_voice_engine_contract.py`).

## 1.18.0 (07/12/2026, branche `feature/reunion-enregistrement`, fusionnée dans `main`)

- **Enregistrement et transcription des réunions** (désactivé par défaut, `MEETING_VOICE_*`) :
  commande `/rec` (`enregistrer` admin, `arreter` responsable ou admin, `transcription` responsable ou admin,
  fichier texte, `supprimer-transcription` admin avec confirmation) et surtout des **boutons** : ligne
  « Enregistrer / Arrêter l'enregistrement / Transcription » sur le panneau de la réunion (mise à jour toute
  seule), « Arrêter l'enregistrement » sur l'annonce du salon vocal, « Supprimer la transcription » sous le
  fichier (admin, confirmation). Guide : `docs/reunion-enregistrement.md`.
- Validé sur Discord avec le bot de test (lancement, arrêt, transcription) ; départ en double du salon après un
  arrêt plus signalé comme une erreur.
- Architecture validée en phase 0 : Samae garde l'unique connexion Gateway et relaie sa session vocale
  (`BridgeVoiceProtocol`) au moteur vocal du PC par un pont WebSocket authentifié (protocole v1, adresse
  locale ou Tailscale seulement) ; transcription locale faster-whisper, aucun audio conservé, texte acquitté
  segment par segment (aucune perte ni doublon après une coupure du pont).
- Accord : le lancement par un administrateur vaut accord pour la réunion ; annonce dans le chat du salon,
  avis aux arrivants, bouton persistant « Ne pas m'enregistrer » / « Annuler mon refus », bots jamais écoutés.
- Arrêt automatique : salon vide (1 min), réunion close, Samae retiré du salon, moteur absent (5 min) ;
  enregistrement resté actif noté « interrompu » au redémarrage.
- Migration v17 (création de tables seulement) : `meeting_recordings`, `meeting_transcript_segments`,
  `meeting_recording_optouts`. La suppression de transcription est une exception encadrée à la règle
  « aucune suppression de données » (admin, confirmation, trace).

## 1.17.0 (07/12/2026, branche `claude/commandes-uniques`, non fusionnée)

- `/admin`, `/refonte`, `/ia`, `/projet`, `/idee`, `/tierlist`, `/debat`, `/reunion` et `/suivi` deviennent
  chacune **une seule commande** : l'option `action` (nom de l'ancienne sous-commande) remplace les
  sous-commandes. Correspondance dans `docs/commands.md`. Même rendu qu'avant pour chaque action.
- Renommages : `/reunion ajouter point|decision|reserve|action` → actions `ajouter-point`, `ajouter-decision`,
  `ajouter-reserve`, `ajouter-action` ; nouveau statut de `/idee action:statut` et `/suivi action:statut` :
  option `nouveau_statut`. `/suivi action:ajouter` refuse l'onglet CHANGELOG.
- Tableau d'actions commun (`src/discord_bot/single_command.py`) : actions d'administration refusées aux
  autres membres, options obligatoires et longueurs propres à chaque action vérifiées par le bot, note
  éphémère pour une option sans effet. L'autocomplétion d'une option partagée suit l'action choisie.
- `/aide` liste toujours chaque action (options, accès) sous la forme `/commande action:nom`.
- Test des limites Discord pour toutes les commandes : 25 options, 25 choix par option, descriptions ≤ 100.

## 1.16.0 (07/12/2026, branche `claude/activite-unique`, non fusionnée)

- `/activite` devient une seule commande : l'option `vue` (Résumé par défaut, Événements, Stats,
  Contributions) remplace les sous-commandes `resume`, `evenements`, `stats`, `contributions`.
  Options `periode`, `type`, `recherche`, `details` inchangées ; une option sans effet sur la vue
  choisie est ignorée et signalée dans la réponse. Contenu des vues identique.
- Aide, tableau de bord et documentation mis à jour (correspondance dans `docs/commands.md`).

## 1.15.0 (28/11/2026, branche `claude/socle-1.15`, non fusionnée)

Socle :
- File de notifications commune (`src/notifications.py`) pour GitLab, GitHub et les projets.
- Arrêt propre : l'envoi en cours se termine, plus de notification renvoyée en double au redémarrage.
- Notifications en attente remises en file avant l'ouverture des ports.
- Erreur passagère de Discord sur le salon d'un projet : nouvel essai au lieu d'un abandon.
- Limite de débit GitHub présentée comme passagère, plus comme un refus d'accès.
- `src/config.py` devient le paquet `src/config/` (importations inchangées).
- ruff (règles F, E9, B) dans la CI ; imports et variables inutiles retirés.
- Suivi : VALIDÉ n'est plus compté comme terminé ; les lignes ABANDONNÉ ne sont plus « restantes ».

Outils :
- `/suivi verifier` et `python -m src.tracker.verify` : vérification du classeur (Google Sheet par son
  lien de partage, fichier, ou dernier import). `TRACKER_GOOGLE_SHEET`.
- `/suivi synchroniser` et `/suivi code` : commits et PR GitHub reliés au suivi, propositions de statut
  validées par un admin. `GITHUB_SYNC_REPOSITORY`, `GITHUB_SYNC_TOKEN`, `GITHUB_SYNC_INTERVAL_MINUTES`.
  Migration v16.

Samae en local :
- Copie locale du classeur (`TRACKER_WORKBOOK_PATH`) : import sans pièce jointe, vérification, et
  `/suivi enregistrer` pour y écrire les modifications validées (cellules ciblées, graphique conservé,
  verrou, conflit, sauvegarde) ; `python -m src.tracker.feat` pour les FEAT-xxx hors ligne.
- `/suivi synchroniser` lit le dépôt Git local du jeu (`GAME_REPO_PATH`) ; GitHub n'est plus utilisé
  implicitement ni automatiquement (`GAME_REPO_SYNC_MINUTES`).

Claude Code : skills `samae-project-context`, `samae-game-design`, `samae-discord-ux`,
`samae-quality-assurance`, `async-python-patterns`.

## 1.14.0 (27/11/2026, PR #26, non fusionnée)

Idées (`/idee`), tier lists (`/tierlist`), débats (`/debat`), suivi du classeur Excel (`/suivi`),
assistant `/samae`, sections ajoutées au compte rendu des réunions. Migration v15.

## 1.13.0

Retrait complet de la musique (`/musique`, Lavalink).

## 1.12.0

Installation sur n'importe quel serveur (`/setup`), multi-serveurs ; refonte de la musique.

## 1.11.0

Musique dans les salons vocaux avec Lavalink 4 (retirée en 1.13.0).

## 1.10.0

Connexion des projets GitLab par une application OAuth (étape B5) ; `/projet diagnostic` ; pas de
nouvel essai quand Discord refuse définitivement un envoi.

## 1.9.0

Connexion des projets GitHub par la GitHub App (étape B4), contrôles de sécurité du parcours.

## 1.8.0

Réception commune des événements des projets (étape B3).

## 1.7.0 et 1.7.1

`/projet ajouter` à partir de l'adresse du dépôt ; projets masqués aux membres qui ne voient aucun
de leurs salons.

## 1.6.0

Salons et filtres par projet (étape B2), `/projet modifier`.

## 1.5.0

Socle multi-projets (étape B1), `/projet liste` et `details`, pagination.

## 1.4.0

Commandes regroupées, choix des rôles, message d'accueil, règlement à sa place.

## 1.3.0

Refonte complète de `/refonte` (permissions sensibles réservées au staff, retour arrière).

## 1.2.0 et 1.2.1

Refonte du serveur, centre d'aide, identité visuelle ; hébergement VPS avec systemd ; notifications
GitHub du dépôt du jeu (webhooks signés, port séparé).

## Avant 1.2.0

- Samae 2.0, lot 1 : gestionnaire de réunions (`/reunion`).
- Lots 1 à 4 : embeds et messages permanents fiables, historique GitLab, statistiques, classement,
  tableau de bord, alertes, assistant IA et API GitLab en lecture seule, sauvegardes SQLite, Docker.
- V2 : notifications GitLab par webhooks sécurisés. V1 : messages permanents.
