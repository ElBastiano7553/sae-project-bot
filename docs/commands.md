# Commandes du bot et permissions

Toutes les réponses sont **éphémères** : seule la personne qui lance la commande
les voit (exceptions : le panneau et le compte rendu des réunions, publics). Aucune commande ne peut notifier `@everyone`, un rôle ou un membre :
les mentions sont désactivées pour tous les messages du bot (seul le message d'accueil notifie le nouveau membre lui-même).

## Organisation des commandes (1.4.0)

Depuis la version 1.4.0, les commandes sont regroupées par système : **8 commandes** au premier
niveau au lieu de 16, chacune avec ses sous-commandes. Taper `/reunion` montre tout ce qui concerne
les réunions, `/admin` tout ce qui concerne l'administration, etc.

| Commande | Pour | Actions (option `action` depuis 1.17.0, sous-commandes avant) |
|---|---|---|
| `/aide` | tous | (commande simple) |
| `/etat` | tous | (commande simple) |
| `/roles` | tous | (commande simple) |
| `/activite` | tous | commande simple depuis 1.16.0, option `vue` : Résumé (défaut), Événements, Stats, Contributions |
| `/projet` *(1.5.0)* | tous ; `modifier`, `ajouter`, `configurer`, `diagnostic` : admins | `liste`, `details`, `modifier` (1.6.0), `ajouter` (1.7.0), `configurer` (1.9.0, [github-app.md](github-app.md) ; GitLab avec `projet:` en 1.10.0, [gitlab-app.md](gitlab-app.md)), `diagnostic` ([projets.md](projets.md#2-bis-un-projet-ne-reçoit-pas-ses-notifications-projet-diagnostic)) ; voir [projets.md](projets.md) |
| `/ia` | tous | `question`, `bilan`, `relecture` |
| `/reunion` | tous | `aide`, `creer`, `voir`, `liste`, `rejoindre`, `quitter`, `inviter`, `animer`, `progression`, `ajouter-point`, `ajouter-decision`, `ajouter-reserve`, `ajouter-action`, `terminer`, `annuler`, `compte-rendu` |
| `/rec` *(1.18.0)* | tous ; `enregistrer`, `supprimer-transcription` : admins | `enregistrer`, `arreter`, `transcription`, `supprimer-transcription` (aussi par les boutons du panneau de la réunion) ; voir [reunion-enregistrement.md](reunion-enregistrement.md) |
| `/admin` | admins | `installer`, `actualiser`, `reconstruire`, `messages`, `annonce`, `config`, `diagnostic`, `historique`, `sauvegarde` |
| `/refonte` | admins | `lancer`, `retour`, `journal` |

La version 1.5.0 ajoute une 9ᵉ commande, `/projet`, demandée pour le suivi de plusieurs projets.
La version 1.14.0 ajoute `/idee`, `/tierlist`, `/debat` (globales) et `/suivi`, `/samae` (serveur principal).
La version 1.15.0 ajoute `/suivi action:verifier`, `/suivi action:synchroniser` et `/suivi action:code`.

Choix retenus :

* noms en français, comme le reste du serveur ;
* un groupe par système, pas de commande en double : `/health` (ancien nom de `/status`) disparaît ;
* `/reunion action:animer etape:…` remplace `demarrer`, `suivante` et `precedente` (les boutons du panneau
  restent le moyen le plus simple) ; ce qu'on note pendant une réunion passe par les actions `ajouter-…` de `/reunion` (1.17.0) ;
* `terminer` et `annuler` restent des sous-commandes séparées : ce sont des actions définitives, avec confirmation ;
* `/refonte` était déjà un groupe (`lancer`, `retour`, `journal`) : inchangé.

Aucune fonction n'a été retirée. Les boutons existants (panneaux de réunion, aide, confirmations) ne
dépendent pas des noms de commandes et continuent de fonctionner.

### Anciens noms

| Avant 1.4.0 | Nom actuel |
|---|---|
| `/help` | `/aide` |
| `/status`, `/health` | `/etat` |
| `/project` | `/activite vue:Résumé` |
| `/events` · `/stats` · `/leaderboard` | `/activite vue:Événements` · `/activite vue:Stats` · `/activite vue:Contributions` |
| `/ask` · `/summary` · `/review` | `/ia action:question` · `/ia action:bilan` · `/ia action:relecture` |
| `/setup` · `/refresh` · `/config` · `/announce` | `/admin action:installer` · `/admin action:actualiser` · `/admin action:config` · `/admin action:annonce` |
| `/admin rebuild` · `/admin history` · `/admin backup` | `/admin action:reconstruire` · `/admin action:historique` · `/admin action:sauvegarde` |
| `/reunion help` | `/reunion action:aide` |
| `/reunion demarrer` · `suivante` · `precedente` | `/reunion action:animer etape:Démarrer` · `Étape suivante` · `Étape précédente` |
| `/reunion point` · `decision` · `reserve` · `action` | `/reunion action:ajouter-point` · `ajouter-decision` · `ajouter-reserve` · `ajouter-action` |

| Avant 1.17.0 | Depuis 1.17.0 |
|---|---|
| `/admin installer` (et chaque sous-commande de `/admin`) | `/admin action:installer` |
| `/refonte lancer` · `retour` · `journal` | `/refonte action:lancer` · `action:retour` · `action:journal` |
| `/ia question` · `bilan` · `relecture` | `/ia action:question` · `action:bilan` · `action:relecture` |
| `/projet liste` (et chaque sous-commande de `/projet`) | `/projet action:liste` |
| `/idee voir` (et chaque sous-commande de `/idee`) | `/idee action:voir` |
| `/idee statut idee statut:…` | `/idee action:statut idee nouveau_statut:…` (`statut` reste le filtre de `catalogue`) |
| `/tierlist voter` (et chaque sous-commande de `/tierlist`) | `/tierlist action:voter` |
| `/debat ouvrir` (et chaque sous-commande de `/debat`) | `/debat action:ouvrir` |
| `/reunion creer` (et chaque sous-commande de `/reunion`) | `/reunion action:creer` |
| `/reunion ajouter point` · `decision` · `reserve` · `action` | `/reunion action:ajouter-point` · `ajouter-decision` · `ajouter-reserve` · `ajouter-action` |
| `/suivi progression` (et chaque sous-commande de `/suivi`) | `/suivi action:progression` |
| `/suivi statut onglet cle statut:…` | `/suivi action:statut onglet cle nouveau_statut:…` |

Les autres options gardent leur nom. Discord ne peut plus imposer une option propre à une action ni masquer
une action d'administration : le bot vérifie les options obligatoires (message qui liste ce qui manque), refuse
les actions d'administration aux autres membres, et signale par une note éphémère une option sans effet sur
l'action choisie. Chaque option propre à certaines actions l'annonce dans sa description : « [ouvrir] … ».

| Avant 1.16.0 | Depuis 1.16.0 |
|---|---|
| `/activite resume` · `evenements` · `stats` · `contributions` | `/activite vue:Résumé` · `vue:Événements` · `vue:Stats` · `vue:Contributions` (les autres options sont inchangées) |

Discord met à jour la liste au redémarrage du bot (synchronisation automatique). Si d'anciens noms
s'affichent encore, rechargez Discord (Ctrl+R).

« Admins du bot » : membres ayant la permission Discord **Gérer le serveur**, ou
le rôle indiqué dans `ADMIN_ROLE_NAME`. Les commandes d'administration sont
protégées deux fois :

1. Discord les masque par défaut aux membres sans « Gérer le serveur »
   (un administrateur du serveur peut changer cette visibilité dans
   *Paramètres du serveur > Intégrations*) ;
2. le bot **revérifie** les droits à chaque appel, quelle que soit la visibilité.

## Consultation (tous les membres)

| Commande | Effet |
|---|---|
| `/aide [section]` | Centre d'aide en 6 pages (Accueil, Réunions, Commandes, Organisation, Administration, Dépannage) avec menu de sections, boutons Précédent / Accueil / Suivant et indicateur de page. La page « Commandes » est générée à partir des commandes enregistrées dans Discord. Les commandes et sections d'administration n'apparaissent que pour les admins du bot. Les boutons ne servent qu'à la personne qui a ouvert l'aide et disparaissent après 10 minutes. |
| `/etat` | État mesuré à l'instant : connexion Discord (latence), base SQLite (version du schéma), serveur Discord et salons, messages permanents (publiés, en erreur, liens à compléter), webhooks GitLab (écoute locale ; l'accès depuis Internet n'est **pas** vérifié), IA (fournisseur, modèle, demandes du jour ; la clé n'est pas testée pour ne pas consommer de demande), historique, alertes, dernière erreur (une ligne, sans trace d'appel ni secret), version et durée de fonctionnement. Répondre à `/etat` ne prouve pas que le bot est disponible en continu. |
| `/roles` | Choix de ses rôles : menu privé à choix multiples, déjà coché avec vos rôles ; valider ajoute et retire les rôles en une fois. Seuls les rôles proposés (domaines de travail, notifications) peuvent changer. Aussi par le bouton **Choisir mes rôles** des messages de bienvenue et du salon des rôles. Guide : [accueil-et-roles.md](accueil-et-roles.md). |
| `/activite` (ou `vue:Résumé`) | Liens configurés (et nombre de liens à compléter), branche principale d'après le dernier webhook reçu, dernier pipeline sur cette branche, dernières merge requests, derniers pipelines et derniers pushs **reçus par le bot**. Aucun statut global n'est calculé. |

## Activité des dépôts : `/activite` (tous les membres)

Une seule commande, `/activite`, dont l'option `vue` choisit l'affichage (Résumé par défaut, décrit
ci-dessus). `periode` vaut 7 jours par défaut (30 jours pour Contributions) et n'a pas d'effet sur Résumé ;
`type` et `recherche` ne servent qu'à Événements, `details` qu'à Contributions. Une option donnée à une vue
qui ne l'utilise pas est ignorée, et la réponse le signale. Calculs détaillés et limites :
[history-and-stats.md](history-and-stats.md).

| Commande | Effet |
|---|---|
| `/activite vue:Événements [type] [periode] [recherche]` | 15 derniers événements GitLab reçus, filtrés par type (pushs, MR, pipelines, déploiements), période (24 h à tout l'historique, 7 jours par défaut) et texte (titre, branche, auteur). Le type « Erreurs du bot » est réservé aux admins du bot. |
| `/activite vue:Stats [periode]` | Commits, pushs, MR ouvertes et fusionnées, pipelines terminés, déploiements, écart avec la période précédente quand l'historique la couvre. |
| `/activite vue:Contributions [periode] [details]` | Contributions par membre : MR fusionnées, approbations, jours actifs. Les commits ne comptent pas. Pas de classement sans assez de données. |

## Assistant IA : `/ia` (tous les membres, si `AI_PROVIDER` est configuré)

Configuration, coûts et sécurité : [ai.md](ai.md).

| Commande | Effet |
|---|---|
| `/ia demande` | **Une seule option depuis 1.20.0.** L'IA locale range la demande dans une catégorie et l'indique (« 🧭 Compris comme : … ») : question sur le projet (documents), état du projet (comme `/samae`), bilan GitLab (24 h, 7 j par défaut, 30 j selon la phrase), relecture (numéro écrit dans la demande, « relis !12 », jamais deviné), réunions passées (comptes rendus officiels et validés, IA locale seulement), discussion (fil ; `/ia` relancée dans le fil continue sans classement). Sans modèle local, des mots-clés choisissent ; le classement ne passe jamais par une API externe. |

**Conversation continue (1.24.0, `AI_THREADS_ENABLED=true`)** : les réponses « question » et « état du projet »
portent un bouton **Continuer dans un fil**. Dans un fil ouvert par Samae, on écrit normalement, sans `/ia` ;
une correction ou une décision annoncée produit une proposition de mise à jour (boutons Valider, Refuser,
Demander une précision, réservés aux administrateurs). Voir [conversation.md](conversation.md).

Quotas : `AI_DAILY_LIMIT` demandes par jour pour l'équipe, `AI_COOLDOWN_SECONDS` entre
deux demandes d'un membre, une demande en cours par membre.

## Réunions : `/reunion` (Samae 2.0, lot 1)

Guide complet : [meetings.md](meetings.md). L'option `reunion` est facultative : par
défaut, la réunion prévue ou en cours de ce salon (ou celle dont vous êtes participant).

| Commande | Qui | Effet |
|---|---|---|
| `/reunion action:aide [sujet]` | tous | Aide des réunions en 6 pages : créer, participer, animer, décisions et réserves, terminer, qui peut faire quoi. |
| `/reunion action:creer titre [objectifs] [etapes] [responsable] [participants] [duree] [description]` | tous | Crée la réunion et publie son panneau dans le salon courant. Étapes séparées par « ; », participants mentionnés avec `@`. |
| `/reunion action:voir [reunion] [publier]` | tous ; `publier` : responsable ou admin | Affiche la réunion ; `publier:True` déplace le panneau dans ce salon (nouveau panneau publié avant la suppression de l'ancien). |
| `/reunion action:liste [statut]` | tous | Réunions prévues ou en cours, terminées, annulées ou toutes. |
| `/reunion action:rejoindre` · `quitter` | tous | Rejoindre ou quitter (aussi par les boutons du panneau). |
| `/reunion action:inviter membre` | responsable ou admin | Ajoute un participant. |
| `/reunion action:animer etape [reunion]` | responsable ou admin | Démarrer, étape suivante ou étape précédente (aussi par les boutons du panneau). |
| `/reunion action:progression` | tous | Étapes traitées, étape en cours, temps écoulé et durée prévue. |
| `/reunion action:ajouter-point texte` | participants | Ajoute un point à la fin de l'ordre du jour. |
| `/reunion action:ajouter-decision texte [motif]` | responsable ou admin | Enregistre une décision (réunion en cours). |
| `/reunion action:ajouter-reserve texte [type]` | participants | Enregistre une réserve ou un désaccord (réunion en cours). |
| `/reunion action:ajouter-action description responsable [echeance]` | participants | Ajoute une action à faire et son responsable (réunion en cours). |
| `/reunion action:terminer` · `annuler` | responsable ou admin | Clôture après confirmation (2 min) ; `terminer` fige et publie le compte rendu. |
| `/reunion action:compte-rendu [reunion] [publier]` | tous ; `publier` : responsable ou admin | Compte rendu paginé (aperçu provisoire avant la fin) ; `publier:True` republie un compte rendu supprimé. |

### Enregistrement vocal : `/rec` (1.18.0)

Le plus simple : les boutons **Enregistrer**, **Arrêter l'enregistrement** et **Transcription** du panneau de la
réunion. `/rec` fait la même chose. Guide : [reunion-enregistrement.md](reunion-enregistrement.md).

| Commande | Qui | Effet |
|---|---|---|
| `/rec action:enregistrer [reunion]` | admins | Rejoint votre salon vocal et transcrit la réunion (transcription locale sur le PC de l'équipe, aucun audio conservé, bouton « Ne pas m'enregistrer »). |
| `/rec action:arreter [reunion]` | responsable ou admin | Arrête l'enregistrement (aussi par le bouton de l'annonce ; automatique si le salon se vide ou si la réunion est close). |
| `/rec action:transcription [reunion]` | responsable ou admin | Transcription en fichier texte (réponse éphémère ; bouton de suppression pour un admin). |
| `/rec action:supprimer-transcription [reunion]` | admins | Supprime définitivement le texte transcrit, après confirmation. |

## Idées, tier lists et débats : `/idee`, `/tierlist`, `/debat` (1.14.0)

Guide complet : [meeting-manager.md](meeting-manager.md). Données isolées par serveur.

| Commande | Qui | Effet |
|---|---|---|
| `/idee action:proposer` | tous | Formulaire : nom, style de jeu, genre de gameplay, description facultative. 5 idées en attente au plus par membre ; signale les idées proches. |
| `/idee action:catalogue [statut]` · `voir idee` · `chercher texte` · `mes-idees` | tous | Catalogue par genre et par famille, détail, recherche, vos idées. |
| `/idee action:modifier idee` · `retirer idee` | auteur ou admin | Modifier (formulaire) ou retirer une idée en attente. |
| `/idee action:regrouper idee avec` | auteur de l'une ou admin | Range deux idées proches dans la même famille. |
| `/idee action:statut idee nouveau_statut` | admins | Retenue, écartée ou de nouveau en attente. |
| `/tierlist action:creer titre [idees] [reunion]` · `cloturer` | admins | Crée une tier list (25 idées au plus) ; clôture après confirmation et publie les résultats agrégés. |
| `/tierlist action:voter` · `classer` · `valider` | tous | Bulletin privé S à F, modifiable jusqu'à la validation. |
| `/tierlist action:progression` · `resultats` · `liste` | tous | Qui a validé (jamais les votes), résultats après clôture, liste. |
| `/debat action:controverses tierlist` · `ouvrir` · `voir` · `liste` · `argument` · `voter` · `proposer` | tous | Idées qui divisent, débat, arguments pour/contre/objections, vote de départage, proposition de décision. |
| `/debat action:departage options` · `confirmer` | admins | Vote de départage (2 à 5 options) ; confirmation de la décision (bouton). |
| `/debat action:annuler` | auteur ou admin | Annule un débat. |

## Suivi du projet et assistant : `/suivi`, `/samae` (1.14.0, serveur principal)

Guides : [suivi-excel.md](suivi-excel.md) et [assistant.md](assistant.md).

| Commande | Qui | Effet |
|---|---|---|
| `/suivi action:importer [fichier]` | admins | Sans fichier : la copie locale (`TRACKER_WORKBOOK_PATH`). Aperçu du classeur .xlsx (lignes nouvelles, modifiées, gardées), puis import après confirmation, sauvegarde avant ; l'original n'est jamais modifié. |
| `/suivi action:analyse` · `exporter` | admins | Structure du classeur importé (fichier .md) ; nouvelle copie .xlsx à jour, formules conservées. |
| `/suivi action:progression` · `chercher` · `fonctionnalites` · `decisions` · `idees` · `questions` · `voir` | tous | Consultation du suivi. |
| `/suivi action:ajouter onglet texte` · `action:statut onglet cle nouveau_statut` | tous | Ajout direct dans IDEAS et OPEN_QUESTIONS ; le reste devient une proposition en attente. |
| `/suivi action:en-attente` · `historique` | tous | Propositions en attente ; historique des modifications. |
| `/suivi action:verifier [fichier]` | tous | Vérifie le classeur (fichier joint, sinon la copie locale, sinon le Google Sheet de `TRACKER_GOOGLE_SHEET`, sinon le dernier import) : statuts, renvois, décisions, DASHBOARD ; rapport .md joint, rien n'est modifié (1.15.0). |
| `/suivi action:google` | admins | Vérifie le Google Sheet tout de suite (importé seulement s'il a changé) et montre l'état de la synchronisation automatique : dernière réussite, dernier import, empreinte, erreurs (1.24.0). |
| `/suivi action:synchroniser` | admins | Relit le dépôt Git local du jeu (`GAME_REPO_PATH`, sans Internet) et propose EN COURS ou TERMINÉ pour les lignes citées (1.15.0). |
| `/suivi action:enregistrer` | admins | Écrit les modifications validées dans la copie locale du classeur : cellules ciblées, graphiques conservés, sauvegarde avant, refus si le fichier est ouvert ou a changé (1.15.0). |
| `/suivi action:code cle` | tous | Commits qui citent une ligne du suivi, par exemple `FEAT-002` (1.15.0). |
| `/suivi action:valider proposition` | admins | Applique une proposition (sauvegarde puis confirmation). |
| `/suivi action:refuser proposition` | admin ou auteur | Refuse une proposition. |
| `/profil action:voir` · `equipe` · `modifier` · `historique` | tous (chacun ne voit que ce qui lui est permis) | profil d'un membre : rôle, responsabilités, missions ; vos compétences, intérêts et disponibilités ([guide](profils.md)) |
| `/profil action:definir` | admins | rôle, statut du rôle, responsabilités ou missions d'un membre (historisé) |
| `/samae demande` | tous | Questions sur le projet (bilan, fonctionnalités restantes, décisions, préparer une réunion…) ; ne modifie jamais rien sans validation. |

## Configuration depuis Discord : `/setup` (1.12.0, admins de CE serveur)

| Commande | Effet |
|---|---|
| `/setup etat` | Ce qui fonctionne sur ce serveur (réunions, projets, espace d'équipe, salons invisibles pour le bot) et comment régler ce qui manque. Aucun secret. |
| `/setup serveur-principal [reinitialiser]` | **Propriétaire du bot seulement** : fait de ce serveur le serveur principal (espace d'équipe). Refusé si `DISCORD_GUILD_ID` désigne un autre serveur. Confirmation (2 min). |

Les commandes de l'**espace d'équipe** (`/admin`, `/refonte`, `/ia`, `/activite`, `/roles`, `/suivi`, `/samae`) ne sont envoyées
qu'au serveur principal ; le bot les refuse aussi ailleurs. Toutes les autres sont globales.

## Administration : `/admin` et `/refonte` (admins du bot)

| Commande | Effet | Confirmation |
|---|---|---|
| `/refonte action:lancer [profil] [style] [facultatifs] [roles] [permissions] [suppressions]` | Compare le serveur à `config/server.toml` et le transforme : renomme au style choisi (emojis), déplace, corrige sujets, permissions et ordre, crée les catégories, salons et rôles colorés manquants, garde les éléments personnalisés et inconnus. Sauvegarde la base avant, journal détaillé, vérification finale. Les suppressions (doublons vides, catégories vidées, éléments déclarés obsolètes) ne sont proposées qu'avec `suppressions:True`, dans une liste séparée. Exige que l'admin ait lui-même « Gérer les salons » (et « Gérer les rôles » pour les rôles et permissions). Guide : [refonte.md](refonte.md). | Analyse → aperçu → **Appliquer les changements** → **Confirmer l'application** (10 min) ; suppressions : **Examiner** → **Supprimer ces éléments** → **Confirmer les suppressions** |
| `/refonte action:retour [journal]` | Rétablit ce qu'une refonte a changé, d'après son journal : noms, catégories, permissions, rôles, positions, associations. Ce qui a changé depuis est laissé tel quel ; les éléments créés sont proposés à la suppression séparément ; les messages supprimés ne reviennent jamais. | Aperçu + **Confirmer l'application** |
| `/refonte action:journal` | Dernières refontes, suppressions et retours (état, réussites, échecs, auteur). | — |
| `/admin action:installer` | Compare `config/server.toml` au serveur, puis enregistre les salons reconnus et publie ou met à jour les messages permanents. Ne crée ni ne supprime aucun salon. | Prévisualisation + bouton **Confirmer** (2 min) |
| `/admin action:actualiser [message]` | Met à jour les messages permanents **sur place** (même lien, réactions conservées) et recrée ceux qui ont été supprimés. `message` limite l'actualisation à un seul message. | Non (aucune perte possible) |
| `/admin action:config` | Réglages (sans aucun secret), salons associés, liens vers les messages gérés. | — |
| `/admin action:annonce` | Formulaire pour rédiger l'annonce en cours. Le message « Annonce en cours » du salon des annonces est **modifié**, jamais republié. | Prévisualisation + **Confirmer** |
| `/admin action:messages` | État de chaque message permanent : lien, dernière action, dernière vérification, dernière erreur, liens à compléter. | — |
| `/admin action:reconstruire message` | Publie un nouveau message puis supprime l'ancien (le lien et les réactions sont perdus). À réserver aux messages qui ne peuvent plus être modifiés. | Avertissement + **Confirmer** |
| `/admin action:diagnostic` | Permissions du bot dans chaque salon utilisé (messages permanents, notifications GitLab et GitHub), rôles proposés dans `/roles` (et pourquoi un rôle est écarté), accueil des nouveaux membres, état des intégrations. | — |
| `/admin action:historique` | 15 dernières actions d'administration (qui, quoi, quand, résultat). | — |
| `/admin action:sauvegarde` | Sauvegarde vérifiée de la base, tout de suite (nom, taille, nombre de sauvegardes conservées). Rien n'est supprimé hors des anciennes sauvegardes du bot. | — |
| `/admin action:comptes_rendus` | **1.21.0.** Compte rendu hebdomadaire de `#comptes-rendus` : état (salon, créneau, prochain passage, mise à jour du Sheet dans le fil et/ou destinataires des MP, IA), trois derniers passages, puis **Confirmer** pour lancer un passage maintenant (annonce, fil, prompt du Google Sheet dans le fil ou en MP selon `WEEKLY_REPORTS_DESTINATION`). Les messages déjà traités ne sont pas relus. Guide : [comptes-rendus-hebdo.md](comptes-rendus-hebdo.md). | Bouton **Confirmer** (2 min) |

## Permissions Discord nécessaires au bot

Le bot n'a **pas** besoin de la permission Administrateur. Il n'utilise aucun intent privilégié, sauf
« Server Members » si l'accueil des nouveaux membres est activé (`WELCOME_ON_JOIN=true`, voir
[accueil-et-roles.md](accueil-et-roles.md)), et « Message Content » si le compte rendu hebdomadaire est activé
(`WEEKLY_REPORTS_ENABLED=true`, voir [comptes-rendus-hebdo.md](comptes-rendus-hebdo.md)) **ou** la conversation
dans les fils (`AI_THREADS_ENABLED=true`, voir [conversation.md](conversation.md) ; l'un n'active pas l'autre).
La conversation demande aussi, dans le salon : créer des fils publics, envoyer des messages dans les fils, lire
l'historique. Le choix des rôles demande **Gérer les rôles**, avec le rôle
de Samae placé au-dessus des rôles proposés.

Noms des salons : avant / après `/refonte` (par exemple `#decisions-et-comptes-rendus` devient `#✅・décisions`,
et les comptes rendus vont dans le nouveau `#📝・comptes-rendus`). Le bot les retrouve par identifiant.

`/refonte` demande en plus **Gérer les salons** et, pour les rôles et les permissions des salons, **Gérer les rôles**,
avec un rôle du bot placé au-dessus des rôles qu'il gère. Le bot doit aussi avoir lui-même chaque permission qu'il
pose sur un salon (voir le détail dans [refonte.md](refonte.md#7-permissions-nécessaires)).

| Salons | Permissions |
|---|---|
| Salons des messages permanents (`#bienvenue`, `#règlement` ou à défaut `#annonces`, `#annonces`, `#rôles` ou à défaut `#bienvenue`, `#planning`, `#décisions`, `#réunions`, `#documentation-et-preuves`, `#activité-git`) | Voir le salon, Envoyer des messages, Intégrer des liens, Voir les anciens messages, Épingler des messages (si `PIN_PERMANENT_MESSAGES=true`) |
| Salons des notifications GitLab (`#gitlab-activite`, `#builds-et-tests`) | Voir le salon, Envoyer des messages, Intégrer des liens (et Voir les anciens messages, Épingler pour le tableau de bord de `#gitlab-activite`) |
| Salon des alertes (`ALERTS_CHANNEL`, facultatif) | Voir le salon, Envoyer des messages, Intégrer des liens |
| `#comptes-rendus` pour le compte rendu hebdomadaire (1.21.0) | Voir le salon, Voir les anciens messages, Envoyer des messages, Créer des fils publics, Envoyer des messages dans les fils |
| Salons où sont créées les réunions, et `#comptes-rendus` (ou, avant la refonte, `#decisions-et-comptes-rendus`) pour les comptes rendus | Voir le salon, Envoyer des messages, Intégrer des liens, Voir les anciens messages (pour modifier le panneau) |

`/admin action:diagnostic` indique, salon par salon, les permissions qui manquent.
