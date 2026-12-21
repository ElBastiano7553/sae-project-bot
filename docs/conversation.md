# Conversation continue avec Samae et propositions de mise à jour (1.24.0)

Samae peut tenir une vraie conversation dans un fil Discord. Il s'appuie sur l'état actuel du projet : suivi
synchronisé, décisions, questions, mémoire du projet et profils. Quand un membre annonce une correction ou une
décision, Samae prépare une **proposition de mise à jour du suivi**, qu'un administrateur valide ou refuse.

## Activer

| Variable | Défaut | Effet |
|---|---|---|
| `AI_THREADS_ENABLED` | `false` | Conversation dans les fils ouverts par Samae. Il faut aussi une IA (`AI_PROVIDER` différent de `none`). |
| `TRACKER_SYNC_MINUTES` | `10` | Vérification automatique du Google Sheet (`0` : désactivée ; il faut `TRACKER_GOOGLE_SHEET`). |
| `AI_CONVERSATION_DAYS` | `7` | Après ce nombre de jours sans message, une conversation est oubliée (historique, résumé, faits notés effacés). |

### Intent « Message Content »

Pour lire le texte des messages d'un fil, Samae a besoin de l'intent privilégié **Message Content**. La règle
est désormais la suivante : cet intent est demandé si le compte rendu hebdomadaire **ou** la conversation dans les
fils est activé (`Settings.message_content_needed`). Activer l'un n'active jamais l'autre. `AI_MINUTES_ENABLED`
reste indépendant. Avec `AI_PROVIDER=none`, l'intent n'est pas demandé pour les fils.

L'intent doit aussi être coché sur le portail développeur : Applications > Samae > Bot > Privileged Gateway
Intents > **Message Content Intent**. Sans lui, Discord refuse la connexion du bot.

### Permissions dans le salon

Pour ouvrir le fil et répondre, Samae a besoin de : voir le salon, **créer des fils publics**, **envoyer des
messages dans les fils** et **lire l'historique**. Le bouton « Continuer dans un fil » vérifie ces permissions et
nomme celles qui manquent.

## Utilisation

1. `/ia demande:…` (une question sur le projet) donne la réponse habituelle, avec un bouton
   **« Continuer dans un fil »**. Le bouton apparaît dans un salon textuel du serveur de l'équipe, sous les
   catégories « question » et « état du projet ». Une demande comprise comme « discussion » ouvre directement un fil.
2. Le bouton ouvre un fil public. La question et la réponse y sont copiées comme point de départ. Seule la
   personne qui a posé la question peut l'ouvrir, et le fil est visible par l'équipe.
3. Dans le fil, chacun écrit normalement, sans `/ia`. Samae répond à chaque message et tient compte de toute la
   conversation : un message court (« et dans ce cas ? ») prolonge le sujet en cours.

## Ce que Samae traite (et ne traite pas)

Un message est traité seulement si toutes ces conditions sont réunies :

- la conversation est activée ;
- l'auteur est un humain : jamais un bot ni un webhook, donc jamais Samae lui-même, ce qui évite les boucles ;
- le fil est sur le serveur de l'équipe et **a été créé par Samae** (propriétaire du fil) ;
- le fil est enregistré comme conversation active (table `ai_conversations`). Les fils de réunion ou ouverts par
  un membre sont ignorés ;
- le message est un message ordinaire (ou une réponse) qui contient du texte.

Un message n'est jamais traité deux fois. Son identifiant Discord est réservé en base (`ai_thread_messages`) avant
le traitement, même s'il arrive deux fois ou après un redémarrage. Un verrou par fil garde les réponses dans
l'ordre. Deux fils sont traités en parallèle, chacun avec son historique. Les appels à l'IA locale passent par la
file habituelle.

Les messages **modifiés** ou **supprimés** ne sont pas retraités : la réponse porte sur le texte reçu. Un message
supprimé avant la réponse reçoit sa réponse dans le fil, sans lien vers lui.

## Contexte donné à l'IA à chaque message

À chaque message, le **Context Manager** (voir [ai.md](ai.md)) choisit les extraits utiles dans un budget de jetons,
jamais toute la base. Il cherche à partir du message et des deux messages précédents des membres, donc du sujet en
cours. L'IA reçoit :

- les extraits du suivi synchronisé (décisions, questions, fonctionnalités…), avec leur fiabilité : « décision
  validée », « remplacée », « proposition non validée »… Une décision remplacée n'est jamais présentée comme
  actuelle ;
- la mémoire du projet (`docs/project-memory/`) et les champs **visibles par l'équipe** des profils. Le fil est
  public : les champs privés ne sont jamais utilisés, même ceux de l'auteur ;
- le **résumé** des échanges anciens et les **faits notés** (corrections et décisions annoncées dans le fil) ;
- les 10 derniers messages ;
- un avertissement si le suivi n'a pas pu être relu depuis plus d'une heure.

### Conversations longues

Au-delà de 16 messages non résumés, les plus anciens (sauf les 6 derniers) sont résumés par l'IA, en distinguant
ce qui a été décidé de ce qui a été proposé. Les **faits notés ne sont jamais résumés** : ils restent tels quels,
pour ne pas perdre une correction (`ai_conversation_state`).

## Corrections et nouvelles informations

Quand un message contient un indice (« on a décidé », « finalement », « ce n'est plus comme ça », « ajoute »,
« c'est juste une idée », « question »…), l'IA le classe dans l'une de ces catégories : information nouvelle,
correction, proposition, hypothèse, décision potentielle, décision confirmée par le groupe, question ouverte,
information personnelle ou simple discussion. Cette analyse est un appel d'IA supplémentaire (environ 15 à 30 s en
local), fait seulement quand un indice est présent.

La réponse de l'IA est un objet JSON **vérifié par Samae** : catégorie connue, textes bornés. Un identifiant (DEC-…,
Q-…) n'est retenu que s'il existe dans le suivi, figure dans les sources montrées à l'IA et a le bon état : une
décision encore ACTIVE, une question encore ouverte. Une réponse invalide ne crée rien.

| Catégorie | Ce que fait Samae |
|---|---|
| correction, décision potentielle, décision confirmée | Proposition : nouvelle décision, anciennes décisions concernées en REMPLACÉE, questions résolues en RÉSOLUE |
| proposition | Proposition d'ajouter une idée (IDEAS, statut PROPOSÉ), **jamais une décision** |
| question ouverte | Proposition d'ajouter la question (OPEN_QUESTIONS, OUVERTE) |
| information nouvelle | Demande s'il s'agit d'une décision, d'une idée ou d'une simple information |
| information personnelle | N'écrit rien dans le suivi et renvoie vers `/profil action:modifier` |
| hypothèse, discussion | Rien |

Une phrase affirmative ne suffit pas pour une « décision confirmée ». S'il y a une ambiguïté (certitude moyenne ou
basse avec une précision à demander), Samae **pose la question** au lieu de préparer une proposition.

### Ordre des appels et durée

Quand un indice est présent, l'analyse passe **avant** la réponse. Si elle aboutit à une proposition ou à une
question, Samae répond par un message fixe (« Je comprends que tu corriges… J'ai préparé la proposition #n ») : un
seul appel d'IA. Sinon, il répond normalement. L'analyse ne lit que les lignes du suivi (6 au plus, extraits
courts) et compte dans l'usage de l'IA (`analyse`).

Mesures du 21/12/2026 (VPS, `samae-qwen`, copie de la base, sans Discord) :

| Message | Ce qui s'est passé | Durée |
|---|---|---|
| « On a finalement décidé en réunion que l'arme serait un couteau lançable » | décision confirmée ; DEC-007 proposée, DEC-005 → REMPLACÉE, Q-009, Q-010, Q-018 → RÉSOLUE (1 104 jetons lus) | 88 s |
| « Il pourrait revenir automatiquement après utilisation » | simple suite, réponse générée, reste sur le couteau (1 613 jetons lus) | 138 s |
| « C'est juste une idée : … l'arbre de compétences » | proposition ; IDEA-006 proposée, aucune décision (1 305 jetons lus) | 75 s |

Une première version, qui générait la réponse avant l'analyse, prenait 260 s et 211 s pour les messages 1 et 3.
L'appréciation de l'IA (par exemple, Q-010 jugée résolue) reste à contrôler par l'administrateur qui valide.

## Propositions

Une proposition (`ai_proposals`) regroupe les modifications du suivi préparées, toutes **en attente** dans la file
existante `tracker_changes`. Même une idée ou une question, qui serait ajoutée directement par `/suivi`, attend ici
une validation. Le panneau dans le fil montre :

- le type de message et le sujet ;
- l'information actuelle et la nouvelle ;
- chaque modification, avec l'ancienne et la nouvelle valeur : « DEC-002 · État de la décision : ACTIVE →
  REMPLACÉE » ; « DEC-007 (attribué à la validation) » ;
- la source : l'auteur et le lien vers son message ;
- l'état.

Les identifiants sont ceux du suivi réel : le prochain numéro libre est attribué à la validation.

### Validation

Les boutons sont **Valider**, **Refuser** (motif facultatif) et **Demander une précision** (question publiée dans
le fil). Ils sont réservés aux **administrateurs Discord** : permission Administrateur, « Gérer le serveur » ou rôle
d'administration du bot. Le rôle de chef de projet ne compte pas en tant que tel. Le droit est vérifié à chaque clic
à partir des permissions réelles du membre, puis de nouveau par le service : le bouton seul ne donne aucun droit.

- **Valider** : l'état passe à « validée » dans la base **avant** toute application. Un second clic ou un second
  administrateur est refusé, et rien n'est appliqué deux fois. Les modifications sont ensuite appliquées au suivi
  de Samae, avec une sauvegarde de la base avant chacune. L'ancienne décision est conservée en REMPLACÉE, jamais
  supprimée. Une ligne de **CHANGELOG** est ajoutée, avec la date, le type, les éléments concernés, l'ancienne et
  la nouvelle information, l'auteur de l'information, l'administrateur qui valide et le lien du message. Les
  identifiants Discord restent dans la base de Samae, pas dans le classeur.
- **Refuser** : la proposition et ses modifications sont gardées comme refusées, avec l'auteur du refus, la date
  et le motif. Rien n'est modifié.

### Google Sheet : pas encore écrit (1.25.0)

Une proposition validée est appliquée au **suivi de Samae** (copie locale), **pas encore au Google Sheet** :
`sheet_write = non_ecrite`. Samae le dit explicitement après la validation et dans `/suivi action:google`. D'ici
la 1.25.0 :

- la synchronisation automatique ne défait pas une proposition validée : ses lignes gardent leur version Samae
  tant que le Sheet ne les contient pas ;
- quand un humain reporte la modification dans le Sheet, la synchronisation suivante le reconnaît et note la
  proposition « reportée à la main ».

Pour la 1.25.0, le plan est d'ajouter un rédacteur Google (compte de service, API Sheets) qui écrit les
propositions `non_ecrite` puis les note `ecrite`. Le reste (propositions, validation, synchronisation) ne change
pas. Procédure d'accès : [suivi-excel.md](suivi-excel.md#écrire-dans-le-google-sheet).

## Code

- `src/services/conversation.py` : conversation, analyse, propositions, validation (sans discord.py) ;
- `src/database/conversation_memory.py` : messages réservés, résumé et faits notés, propositions (migration v22) ;
- `src/discord_bot/cogs/conversation.py` : lecture des messages des fils ;
- `src/discord_bot/conversation_ui.py` : boutons persistants et panneau ;
- `src/services/tracker_sync.py` : synchronisation du Google Sheet ([suivi-excel.md](suivi-excel.md)) ;
- tests : `tests/test_conversation.py`, `tests/test_conversation_discord.py`, `tests/test_tracker_sync.py`
  (données fictives).
