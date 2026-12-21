# Plan de test manuel sur un serveur Discord de test

Les tests automatiques (`python -m pytest`) utilisent de faux objets Discord : ils
prouvent la logique, **pas** le comportement réel de Discord (permissions, limites,
affichage mobile, délais). Ce plan se fait sur un **serveur de test**, jamais sur le
serveur de l'équipe. `/refonte` ne doit être lancée sur le vrai serveur qu'après ce plan,
et avec l'accord du responsable.

## 0. Préparer l'environnement de test (une fois)

1. **Serveur de test** : Discord > « + » > Créer un serveur. Recréez-y l'ancienne
   structure (au moins « 01 · ACCUEIL & ORGANISATION » avec `annonces`, et
   « 03 · DÉVELOPPEMENT » avec `developpement-python`), avec quelques messages écrits à
   la main dans chaque salon : ils serviront à vérifier que rien n'est supprimé.
2. **Bot de test** : portail développeur Discord > New Application « Samae Test » >
   Bot > Reset Token. N'utilisez **pas** le token du vrai bot : deux programmes avec le
   même token répondent tous les deux.
3. Invitez le bot de test (OAuth2 > URL Generator : `bot` + `applications.commands`,
   permissions : Gérer les salons, Gérer les rôles, Envoyer des messages, Intégrer des
   liens, Lire l'historique, Gérer les messages, Épingler).
4. Sur votre PC, dans une **copie séparée** du projet : `.env` avec le token de test,
   `DISCORD_GUILD_ID` du serveur de test, `DATABASE_PATH=data/test.sqlite3`. Lancez
   `python -m src.main`.
5. Créez un deuxième compte Discord (ou demandez à un coéquipier) **sans** droit
   d'administration, pour les tests « membre ».

Cochez chaque case et notez l'heure de tout résultat inattendu (le journal
`logs/bot.log` donne le détail à cette heure-là).

## 1. Démarrage et état

- [ ] Le journal affiche « N commandes slash synchronisées », puis « Connecté en tant que ».
- [ ] Arrêt (Ctrl+C) puis relance : « Commandes slash inchangées … rien à envoyer » ; les commandes restent utilisables.
- [ ] Lancer une deuxième fois `python -m src.main` dans un autre terminal : refus immédiat « une autre instance du bot tourne déjà ». Le premier bot continue.
- [ ] `/etat` : réponse visible par vous seul, en moins de 2 secondes, ligne « Réactivité ».
- [ ] `/etat` depuis le téléphone : lisible sans défilement horizontal.

## 2. Aide

- [ ] `/aide` : 6 pages, boutons Précédente/Suivante, menu de sections ; réponse éphémère.
- [ ] `/aide section:Réunions` ouvre directement la bonne page.
- [ ] Compte membre : les pages d'administration détaillées n'apparaissent pas.
- [ ] Le compte membre ne peut pas cliquer sur les boutons de **votre** aide (message « réservé »).
- [ ] Après 10 minutes, les boutons sont désactivés, sans message d'erreur.
- [ ] `/reunion action:aide` : aide des réunions sur plusieurs pages ; aucune fonction non développée (sondages, tier lists, rôles automatiques, validation des propositions de décision) n'est présentée comme disponible.

## 3. Configuration et messages permanents

- [ ] `/admin action:installer` : aperçu « rien n'a encore été modifié » ; **Annuler** : « rien n'a été modifié ».
- [ ] `/admin action:installer` puis **Confirmer** : messages permanents publiés et épinglés ; deux clics rapides sur Confirmer n'appliquent qu'une fois.
- [ ] `/admin action:installer` sans cliquer pendant 2 minutes : « Délai de confirmation expiré ».
- [ ] Compte membre : `/admin action:installer`, `/admin action:actualiser`, `/refonte` invisibles ou refusés (« Accès refusé »).
- [ ] Supprimer à la main un message permanent : il est recréé au bout de quelques secondes.
- [ ] `/admin action:actualiser` : « N message(s) modifié(s) » ; un second `/admin action:actualiser` : 0 modifié.
- [ ] `/admin action:sauvegarde` : « Sauvegarde créée … vérifiée » (la réponse peut d'abord afficher « réfléchit… »).

## 4. Réunions

- [ ] `/reunion action:creer titre:Test etapes:Bilan ; Démo ; Plan participants:@membre duree:30` : panneau publié dans le salon, lien dans la réponse éphémère.
- [ ] Le compte membre clique « Rejoindre » puis « Quitter » : le panneau se met à jour sur place, sans nouveau message.
- [ ] Le membre clique « Démarrer » : refusé avec une explication (réservé au responsable ou à un admin).
- [ ] Vous : « Démarrer », « Étape suivante » × 2, « Étape précédente » : l'étape en cours suit.
- [ ] Cliquer très vite deux fois sur « Étape suivante » : une seule avance, ou un message « panneau pas à jour » puis le panneau actualisé.
- [ ] `/reunion action:ajouter-decision` (responsable) : la décision apparaît comme **décision**. Le membre ne peut pas enregistrer de décision.
- [ ] `/reunion action:ajouter-action` avec responsable et échéance : visible sur le panneau et dans le compte rendu.
- [ ] Redémarrer le bot pendant la réunion : les boutons du panneau fonctionnent encore après le redémarrage.
- [ ] « Terminer » puis confirmer : compte rendu publié **une seule fois** dans `#comptes-rendus` (ou `#decisions` si le salon n'existe pas), lien dans la réponse ; objectif, étapes, participants, décisions, actions (responsable, échéance) lisibles.
- [ ] `/reunion action:compte-rendu` : même contenu, paginé si long.
- [ ] Retirer au bot la permission d'écrire dans `#comptes-rendus`, terminer une autre réunion : message « Attention, compte rendu : … », la réunion est bien terminée, rien n'est présenté comme publié.

## 5. Refonte (`/refonte action:lancer`, `/refonte action:retour`) — le plus important

À faire **uniquement sur un serveur de test** qui ressemble au vrai (anciennes catégories
numérotées, quelques salons personnels, quelques rôles, des messages écrits à la main).
Avant : notez les catégories, salons, rôles et quelques messages.

Accès et aperçu :

- [ ] Compte membre : `/refonte action:lancer` refusé.
- [ ] Admin **sans** « Gérer les salons » : refusé avec explication.
- [ ] `/refonte action:lancer` : analyse, menus « Profil du serveur » et « Style d'affichage » ; changer de style recalcule le plan ; rien n'a changé sur le serveur.
- [ ] « Prévisualiser » : structure cible avec emojis, rôles avec couleurs, renommages, déplacements, permissions, ordre, éléments inconnus conservés, risques ; aucune suppression parmi les actions.
- [ ] Un autre compte admin clique sur les boutons : refusé.
- [ ] « Annuler » : rien n'a changé. Ne rien cliquer pendant 10 minutes : vue expirée, rien n'a changé.
- [ ] Retirer au bot « Gérer les salons » : « Appliquer les changements » désactivé (point bloquant affiché). Rendre la permission.
- [ ] Retirer au bot « Gérer les rôles » : rôles et permissions passent en « à faire à la main ». Rendre la permission.
- [ ] Placer un rôle de la cible (ex. Testeur) au-dessus du rôle de Samae : signalé, non modifié.
- [ ] Prévisualiser > Appliquer, puis créer ou renommer un salon à la main **avant** de confirmer > Confirmer : « Le serveur a changé depuis l'aperçu », différences, rien appliqué.

Application :

- [ ] Appliquer > **Confirmer l'application** (double-clic rapide) : une seule exécution ; rapport avec réussites, échecs éventuels avec raison, étapes manuelles, vérification finale.
- [ ] Catégories et salons renommés avec emojis, dans l'ordre de `config/server.toml` ; historique des salons intact ; salons personnels toujours là.
- [ ] Rôles créés avec leurs couleurs, dans le bon ordre sous le rôle de Samae ; aucun rôle n'a Administrateur.
- [ ] Compte membre : ne peut pas écrire dans `#📢・annonces`, `#👋・bienvenue`, `#✅・décisions` ; ne voit pas « 🛡️ ADMINISTRATION ».
- [ ] Une permission posée à la main pour un autre rôle sur un salon : toujours là.
- [ ] Samae peut toujours écrire dans `#🧾・bot-logs` et les salons en lecture seule (`/admin action:diagnostic`).
- [ ] `data/backups/` contient une sauvegarde `…avantrefonte…` et `data/refonte/` un journal JSON ; `/refonte action:journal` l'affiche.
- [ ] `/admin action:actualiser` : les messages permanents citent les salons avec leurs nouveaux noms ; panneau d'une réunion ouverte avant la refonte toujours fonctionnel ; notifications GitLab/GitHub toujours reçues.
- [ ] Deuxième `/refonte action:lancer` : aucune action proposée (hors associations).
- [ ] Serveur Communauté : `#📢・annonces` devient un vrai salon d'annonces ; avec `facultatifs:True`, forum et conférence créés.

Suppressions :

- [ ] `/refonte action:lancer suppressions:True` : la catégorie « 04 · GITLAB AUTOMATISÉ » vidée est proposée **à part** ; un salon personnel avec messages n'est **pas** proposé.
- [ ] « Examiner les suppressions » puis « Annuler » : rien n'est supprimé.
- [ ] Recommencer jusqu'à « Confirmer les suppressions » : seuls les éléments listés disparaissent.

Retour arrière :

- [ ] Renommer un salon à la main, écrire dans un salon créé par la refonte, puis `/refonte action:retour` : l'aperçu les signale comme laissés tels quels et affiche les limites.
- [ ] Confirmer : noms, catégories, permissions, couleurs et ordre d'avant rétablis (au mieux pour l'ordre).
- [ ] « Examiner les suppressions » du retour : seuls les éléments créés **vides** sont proposés ; confirmer ; le serveur ressemble à celui d'avant.
- [ ] Sur téléphone : aperçu et rapport lisibles.

## 6. Après le test

Notez les cases non cochées et les heures des anomalies. Le test d'un serveur de test ne
garantit pas le résultat sur le vrai serveur (salons, rôles et permissions différents) :
sur le vrai serveur, lisez attentivement l'aperçu de `/refonte action:lancer` avant de confirmer.


## 1.4.0 : commandes regroupées, choix des rôles, accueil

À faire sur le serveur de test avant le vrai serveur. Guide : [accueil-et-roles.md](accueil-et-roles.md).

- [ ] Après redémarrage, taper `/` : seules `/aide`, `/etat`, `/roles`, `/activite`, `/ia`, `/reunion`, `/admin`, `/refonte` apparaissent (Ctrl+R si d'anciens noms restent).
- [ ] `/reunion action:animer etape:Démarrer` puis `etape:Étape suivante` : même effet que les boutons du panneau.
- [ ] `/reunion action:ajouter-decision texte:Test` (responsable) ; un membre non responsable est refusé.
- [ ] `/admin action:actualiser` : le règlement est **modifié** dans `#annonces` (pas de second message) ; pied de page « Message géré par Samae ».
- [ ] Créer `#règlement` (`/refonte action:lancer facultatifs:True`), puis `/admin action:installer` : le règlement apparaît dans `#règlement` et disparaît de `#annonces`.
- [ ] Le panneau « Choisir mes rôles » est publié (dans `#rôles` ou `#bienvenue`) ; relancer `/admin action:actualiser` ne crée aucun doublon.
- [ ] Compte membre : bouton **Choisir mes rôles** → menu privé coché avec ses rôles ; cocher Développement et Art & Design : les deux rôles sont ajoutés ; décocher l'un : il est retiré.
- [ ] Le menu ne propose jamais Responsable projet ni Modérateur ; le rôle de staff d'un membre n'est jamais retiré.
- [ ] Donner « Mentionner @everyone » au rôle Testeur : il disparaît du menu et `/admin action:diagnostic` explique pourquoi. Retirer la permission.
- [ ] Placer le rôle de Samae sous Développement : `/admin action:diagnostic` le signale ; remettre l'ordre.
- [ ] Redémarrer le bot : le bouton **Choisir mes rôles** d'un ancien message fonctionne toujours.
- [ ] (Si `WELCOME_ON_JOIN=true` et l'intent activé) un compte de test rejoint : message « Bienvenue @… » dans `#bienvenue`, avec le bouton ; il quitte : le message disparaît. Avec `WELCOME_DELETE_AFTER_HOURS=1`, le message disparaît après une heure (vérification toutes les 10 minutes) et aucun autre message du salon n'est touché.

## 1.5.0 : projets suivis (`/projet`, multi-projets étape B1)

Guide : [projets.md](projets.md). Faire d'abord une copie de la base, ou vérifier que la sauvegarde `…-avantv9.sqlite3` est créée au démarrage.

- [ ] Au démarrage, le journal indique « Migration de la base de données vers la version 9 » ; `/etat` affiche « schéma v9 ».
- [ ] `/projet action:liste` sans webhook configuré : « Aucun projet n'est suivi sur ce serveur ».
- [ ] Avec `GITHUB_WEBHOOK_SECRET` (et/ou `GITLAB_WEBHOOK_SECRET`) dans `.env` : `/projet action:liste` montre le projet historique (`env-github`, `env-gitlab`) ; aucun secret n'apparaît.
- [ ] `/projet action:details projet:env-github` en administrateur : salons des notifications et ligne « Configuration » (.env, port).
- [ ] Même commande avec un compte membre qui ne voit pas l'un des salons : ce salon n'est pas nommé, « salon(s) masqué(s) » est indiqué ; pas de ligne « Configuration ».
- [ ] `/projet action:details projet:999` : « Projet introuvable sur ce serveur ».
- [ ] Les notifications GitHub et GitLab existantes arrivent comme avant (rien n'a changé dans leur configuration).

## 1.6.0 : salons et filtres par projet (`/projet action:modifier`, étape B2)

Ajouter d'abord un projet avec `/projet action:ajouter` (section 1.7.0 ci-dessous).

- [ ] Compte membre : `/projet action:modifier` est refusé (« réservée aux administrateurs ») et n'apparaît pas dans `/aide` > Commandes.
- [ ] `/projet action:modifier projet:env-github …` : « Projet historique », rien n'est changé ; les notifications GitHub arrivent comme avant.
- [ ] `/projet action:modifier projet:<n> categorie:Code (commits) salon:#activité-git` puis `branches:main, develop` : la réponse montre « Avant » / « Maintenant » ; `/projet action:details` affiche le filtre.
- [ ] Un salon où Samae ne peut pas écrire est refusé avec la permission manquante ; un salon vocal est refusé.
- [ ] `filtre:explose` : message listant les valeurs possibles, rien n'est modifié.
- [ ] `retirer:True` : la catégorie disparaît de `/projet action:details` ; `/admin action:historique` montre chaque modification.

## 1.7.0 : ajouter un projet (`/projet action:ajouter`)

- [ ] Compte membre : `/projet action:ajouter` est refusé.
- [ ] `/projet action:ajouter url:https://github.com/<equipe>/<depot>` : récapitulatif privé (GitHub, nom, nom du serveur, « Surveillance : pas encore ») ; rien dans `/projet action:liste` avant confirmation.
- [ ] « Annuler » ou attendre 2 minutes : rien n'est enregistré ; un autre compte qui clique est refusé.
- [ ] « Confirmer » : le projet apparaît dans `/projet action:liste` avec « pas encore connecté : aucune notification » ; `/admin action:historique` montre l'ajout.
- [ ] Relancer avec la même adresse en majuscules : « Projet déjà suivi ».
- [ ] Adresse du dépôt du `.env` (`GITHUB_WEBHOOK_REPOSITORY`) : refusée (projet historique).
- [ ] `url:http://…`, `url:https://bitbucket.org/a/b`, `url:https://nom:motdepasse@github.com/a/b` : message clair, l'adresse fautive n'est pas répétée.
- [ ] Adresse GitLab (`https://gitlab.com/groupe/projet`) : fournisseur GitLab détecté.
- [ ] Puis `/projet action:modifier` sur ce projet (section 1.6.0).

## 1.7.1 : projets masqués aux membres

Préparer deux projets : « Public » avec un salon que tout le monde voit, « Privé » avec un salon qu'un compte membre de test ne voit pas, plus un projet sans salon.

- [ ] Compte membre : `/projet action:liste` ne montre que « Public » (« 1 projet sur ce serveur »).
- [ ] Compte membre : `/projet action:details projet:<référence de Privé>` répond « Projet introuvable », comme `/projet action:details projet:999`.
- [ ] Compte membre : en tapant `/projet action:details projet:`, l'autocomplétion ne propose que « Public » ; `/projet action:modifier projet:` ne propose rien.
- [ ] Compte administrateur : les trois projets apparaissent dans la liste, les détails et l'autocomplétion.
- [ ] Donner au membre l'accès au salon de « Privé » : le projet apparaît pour lui sans redémarrage.

## 1.8.0 : réception commune des événements (étape B3)

Guide : [projets-reception.md](projets-reception.md). Faire d'abord une copie de la base, ou vérifier que la sauvegarde `…-avantv10.sqlite3` est créée au démarrage. Aucune manipulation Nginx n'est nécessaire.

- [ ] Sans rien changer au `.env` : au démarrage, le journal indique « Migration de la base de données vers la version 10 » puis « Réception des projets désactivée » ; `/etat` affiche « schéma v10 » et « Réception des projets : désactivée ».
- [ ] Les notifications GitHub (8081) et GitLab (8080) du `.env` arrivent comme avant.
- [ ] `PROJECTS_HTTP_ENABLED=true` puis redémarrage : `/etat` affiche « écoute locale sur http://127.0.0.1:8090, GitHub App fermée ».
- [ ] Sur le serveur qui héberge Samae : `curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8090/gitlab/webhook/essai-0000000000000` affiche `401` ; `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/` affiche `404`.
- [ ] Depuis un autre ordinateur, `http://<adresse du VPS>:8090/` ne répond pas (le port n'écoute qu'en local).
- [ ] `PROJECTS_HTTP_HOST=0.0.0.0` : `/etat` affiche une erreur « adresse locale », le reste du bot fonctionne.
- [ ] `/projet action:liste` : les projets ajoutés restent « enregistré, pas encore connecté : aucune notification » (la connexion arrive en B4/B5).

## 1.9.0 : connexion des projets GitHub (`/projet action:configurer`, étape B4)

Guide : [github-app.md](github-app.md). Sauvegarde `…-avantv11.sqlite3` créée au démarrage.

Sans configuration (rien à faire sur le VPS) :

- [ ] Au démarrage : « Migration de la base de données vers la version 11 » ; `/etat` affiche « schéma v11 ».
- [ ] `/projet action:configurer` (admin) : « connexion GitHub n'est pas encore activée », rien n'est créé.
- [ ] Compte membre : `/projet action:configurer` n'apparaît pas, ou est refusée ; l'option `depot` ne propose rien.
- [ ] Les notifications des webhooks du `.env` (8080, 8081) arrivent comme avant.

Avec la GitHub App de test (après accord du propriétaire du VPS : DNS, certificat, site Nginx) :

- [ ] `/etat` : « connexion GitHub active ».
- [ ] `/projet action:configurer` : réponse visible par vous seul, boutons « Installer sur GitHub » et « Choisir le dépôt », aucun secret affiché.
- [ ] Installation sur le **seul dépôt de test**, autorisation demandée par GitHub, page « Installation vérifiée ».
- [ ] Le même lien ouvert une seconde fois : page « Lien expiré » (usage unique).
- [ ] « Choisir le dépôt » : seul le dépôt de test est proposé ; confirmation ; état « connecté : notifications actives ».
- [ ] `/projet action:modifier` : salon pour Code (`branches:main`), Revues et Tickets ; « Envoyer un message de test » (si le bouton a expiré, `/projet action:configurer depot:<dépôt>` le propose à nouveau) ou `python -m src.providers.check … --filtre` : tout ✅, un seul message.
- [ ] Push sur `main` du dépôt de test : notification dans le salon Code. Push sur une autre branche : rien.
- [ ] Pull request ouverte, ticket ouvert : notifications dans leurs salons.
- [ ] GitHub > App > Advanced > Recent Deliveries > Redeliver d'une livraison déjà reçue : réponse `duplicate`, aucun second message.
- [ ] Un compte GitHub sans accès au dépôt de test suit un lien de `/projet action:configurer` : page « Accès refusé », rien de relié.
- [ ] Un compte GitHub avec seulement le rôle Read ou Write sur le dépôt de test : page « Droits insuffisants », rien de relié.
- [ ] Ouvrir le même lien d'installation dans deux onglets en même temps : un seul aboutit, l'autre affiche « Lien expiré ».
- [ ] Journal `logs/bot.log` et journal Nginx du site : aucun `code=`, `state=`, token ni secret.

### `/projet action:diagnostic` (audit d'avant B5)

- [ ] Compte membre : `/projet action:diagnostic` n'apparaît pas, ou est refusée.
- [ ] Projet connecté qui n'a encore rien reçu : quatre lignes, la dernière en ⚠️, piste « Recent deliveries ».
- [ ] Retirer à Samae « Envoyer des messages » dans le salon Code : ligne « Salons » en ❌ qui nomme la permission.
- [ ] Après un push : « 1 publiée(s) ». Avec un filtre de branche qui l'écarte : « écartée(s) par les filtres ».
- [ ] `/projet action:diagnostic projet:env-github` : « introuvable », renvoi vers `/admin action:diagnostic`. Aucun secret affiché nulle part.

## 1.10.0 : connexion des projets GitLab (`/projet action:configurer projet:`, étape B5)

Guide : [gitlab-app.md](gitlab-app.md). Sauvegarde `…-avantv12.sqlite3` créée au démarrage.

Sans configuration :

- [ ] `/etat` : « connexion GitLab non configurée » ; webhook GitLab historique inchangé (un push du `.env` arrive comme avant).
- [ ] `/projet action:configurer projet:<projet GitLab>` (admin) : « connexion GitLab n'est pas encore activée », rien n'est créé.

Avec l'application OAuth de test (section 3 du guide) et l'adresse HTTPS :

- [ ] `/etat` : « connexion GitLab active ». Une variable fausse : « connexion GitLab refusée (raison) », le reste démarre.
- [ ] Compte membre : l'option `projet` ne propose rien, la commande est refusée.
- [ ] `/projet action:ajouter url:<projet GitLab de test>`, `/projet action:modifier` (salon Code), puis `/projet action:configurer projet:<réf>` : réponse visible par vous seul, bouton « Se connecter avec GitLab ».
- [ ] Autoriser avec un compte Maintainer : page « Projet relié » avec l'URL et le jeton secret. Recharger : « Lien expiré », le secret n'apparaît plus.
- [ ] Créer le webhook dans GitLab (Push, MR, Pipeline, Deployment, SSL activé) → « Tester » → « Événements de poussée » : une notification dans le salon Code. « Tester » une seconde fois avec le même événement : une notification de plus seulement si GitLab envoie un nouvel identifiant de livraison.
- [ ] Compte Developer du projet : page « Droits insuffisants », rien de relié. Compte sans accès : « Accès refusé ».
- [ ] Annuler sur GitLab : « Autorisation annulée ». Lien de plus de 15 minutes : « Lien expiré ».
- [ ] Relancer la connexion d'un projet relié : avertissement « nouveau secret » dans Discord ; l'ancien secret donne 401 dans « Événements récents », le nouveau fonctionne.
- [ ] `logs/bot.log`, journal Nginx, `sqlite3 data/sae_bot.sqlite3 .dump` : ni le secret du webhook, ni token, ni `code=`/`state=`.
- [ ] Projet du `.env` (`GITLAB_PROJECT_ID`) : refusé avec « env-gitlab ».


## 1.11.0 : musique (`/musique`)

Retirée en 1.13.0 : plus rien à tester.


## 1.12.0 : multi-serveurs, `/setup`

À faire sur un **serveur Discord de test** avec un **bot de test**. Guide :
[installation.md](installation.md). (Les tests de musique de 1.12.0 n'ont plus lieu d'être : musique retirée en 1.13.0.) Sauvegarde `…-avantv14.sqlite3` créée au démarrage.

- [ ] Journal au démarrage : liste des fonctions facultatives et leur état ; aucun secret.
- [ ] `/setup etat` sur le serveur principal et sur un second serveur de test ; aucun secret affiché.
- [ ] Second serveur : `/reunion` et `/projet action:liste` ne montrent que les données de ce serveur ; `/admin`, `/refonte`, `/ia`, `/activite`, `/roles` absents.
- [ ] `/setup serveur-principal` par un admin qui n'est pas le propriétaire du bot : refus.
- [ ] Installation de zéro sur une autre machine en suivant [installation.md](installation.md), avec seulement `DISCORD_BOT_TOKEN` dans `.env`.


## 1.13.0 : musique retirée

À faire sur un **serveur Discord de test** avec un **bot de test**, avec un `.env` qui contient encore les anciennes
variables `MUSIC_*` / `LAVALINK_*` (elles doivent être ignorées).

- [ ] `pip install -r requirements.txt` dans un environnement neuf : ni `wavelink` ni `async-timeout` installés.
- [ ] Le bot démarre sans Lavalink ; journal : aucune ligne « Musique » ni « Lavalink » ; aucun secret.
- [ ] Commandes : `/play`, `/search`, `/join`, `/audiocheck`, `/skip`, `/queue`… ont disparu (redémarrer Discord si besoin) ; `/setup` ne propose plus que `etat` et `serveur-principal`.
- [ ] `/aide` : plus de catégorie « Musique » ; `/etat` et `/setup etat` : plus de ligne « Musique ».
- [ ] `/reunion`, `/projet action:liste`, `/admin action:config`, `/etat` fonctionnent comme avant.


## 1.14.0 : idées, tier lists, débats, suivi Excel, `/samae`

À faire sur un **serveur Discord de test** avec un **bot de test** et un deuxième compte non admin.
Sauvegarde `…-avantv15.sqlite3` créée au démarrage ; `pip install -r requirements.txt` installe openpyxl.

- [ ] `/idee action:proposer` : le formulaire s'ouvre sur ordinateur **et sur téléphone** ; l'idée est ajoutée ; une deuxième idée proche affiche « Idées proches ».
- [ ] Sixième idée en attente d'un même membre : refusée.
- [ ] `/tierlist action:creer` (admin), puis `/tierlist action:voter` avec deux comptes : menus S à F, pages, « Valider mon bulletin » grisé tant que tout n'est pas classé.
- [ ] `/tierlist action:progression` : aucun vote visible ; `/tierlist action:cloturer` : résultats publiés sans aucun nom de votant.
- [ ] `/debat action:ouvrir`, `argument`, `departage` (admin), `voter`, `proposer`, puis `confirmer` (admin) : rien ne change avant le clic sur le bouton.
- [ ] `/reunion action:terminer` sur une réunion liée à une tier list : sections « Tier lists », « Idées retenues », « Décisions issues des débats ».
- [ ] `/suivi action:importer` avec **une copie** du vrai classeur : aperçu cohérent (onglets, nombre de lignes), puis import ; `/suivi action:analyse` : colonnes ID, titre et statut reconnues dans chaque onglet.
- [ ] `/suivi action:progression` et `/suivi action:fonctionnalites` : chiffres identiques au DASHBOARD du classeur.
- [ ] `/suivi action:ajouter onglet:DECISIONS` par un membre : « en attente de validation humaine » ; `/suivi action:valider` par un admin.
- [ ] `/suivi action:exporter` : la copie s'ouvre dans Excel, formules et DASHBOARD recalculés ; l'original est inchangé.
- [ ] `/samae demande:Quelles fonctionnalités restent à développer ?` et « Prépare notre prochaine réunion. » : réponses cohérentes ; « Ajoute cette idée : … » ouvre un formulaire prérempli et n'enregistre rien sans validation.
- [ ] Second serveur : `/suivi` et `/samae` absents ; `/idee` ne montre que les idées de ce serveur.


## 1.15.0 : socle, vérification du classeur, synchronisation GitHub

Sauvegarde `…-avantv16.sqlite3` créée au démarrage (migration v16 : une table ajoutée, rien de modifié).

- [ ] Arrêt du bot (`sudo systemctl stop samae`) pendant qu'une notification part : au redémarrage, elle n'est pas publiée une deuxième fois.
- [ ] `/etat` : webhooks GitLab, GitHub et réception des projets « en écoute » comme avant.
- [ ] `TRACKER_GOOGLE_SHEET` rempli, Google Sheet partagé par lien : `/suivi action:verifier` donne le même résultat que la ligne de commande sur le PC ; aujourd'hui, 5 avertissements attendus (FEAT-002, 003, 004, 007, 008 VALIDÉ sans décision, voir Q-014).
- [ ] Google Sheet repassé en privé : `/suivi action:verifier` explique comment le partager (puis le remettre en partage par lien).
- [ ] `/suivi action:verifier fichier:` avec un .xlsx dont un statut est faux : erreur située (onglet, identifiant, cellule).
- [ ] `GITHUB_SYNC_REPOSITORY` rempli : `/suivi action:synchroniser` (admin) lit les commits ; un commit « FEAT-00X : … » sur une ligne VALIDÉ donne une proposition EN COURS dans `/suivi action:en-attente` ; le classeur ne change qu'après `/suivi action:valider`.
- [ ] Deuxième `/suivi action:synchroniser` aussitôt : aucune nouvelle proposition.
- [ ] `/suivi action:code cle:FEAT-00X` : le commit apparaît, avec son lien.
- [ ] Membre non admin : `/suivi action:synchroniser` refusé ; `/suivi action:verifier` et `/suivi action:code` autorisés.


## 1.16.0 : `/activite` en une seule commande

Après redémarrage (synchronisation des commandes), Ctrl+R dans Discord si `/activite resume` & co. restent affichés.

- [ ] Taper `/activite` : plus de sous-commandes, mais les options `vue`, `periode`, `type`, `recherche`, `details`.
- [ ] `/activite` sans option : même résumé qu'avant (`/activite resume`).
- [ ] `/activite vue:Événements type:Pipelines periode:tout l'historique conservé recherche:main` : même liste qu'avant.
- [ ] `/activite vue:Stats periode:30 derniers jours` et `/activite vue:Contributions details:True` : mêmes chiffres qu'avant.
- [ ] `/activite vue:Stats recherche:main` : statistiques affichées, avec la note « l'option `recherche` ne s'applique qu'à la vue Événements ».
- [ ] Membre non admin : `/activite vue:Événements type:Erreurs du bot` refusé.
- [ ] Le tableau de bord de `#activité-git` cite les nouvelles formes (`/admin action:actualiser` si besoin).


## 1.24.0 : synchronisation du Google Sheet, conversation dans un fil, propositions

Avant : `AI_THREADS_ENABLED=true` dans `.env`, intent « Message Content » coché sur le portail, `AI_MINUTES_ENABLED`
toujours `false`. Faire les essais dans un salon de test, sur une ligne fictive, puis refuser la proposition.

- [ ] Journal au démarrage : pas d'erreur ; après environ 30 s, `Synchronisation du suivi : importé…` ou une
      vérification « inchangé ».
- [ ] `/suivi action:google` (admin) : « Google Sheet inchangé… », dernière vérification à l'instant, empreinte,
      accès « lecture seule ». Un membre non admin est refusé.
- [ ] Modifier une cellule de test dans le Google Sheet, puis `/suivi action:google` : « importé : 0 nouvelle(s),
      1 modifiée(s) ». Remettre la cellule.
- [ ] `/ia demande:Quelle est la mécanique de notre arme ?` : la réponse porte le bouton « Continuer dans un fil ».
      Un autre membre ne peut pas l'utiliser.
- [ ] Le bouton ouvre un fil avec la question et la réponse ; écrire « elle pourrait revenir automatiquement »
      sans `/ia` : Samae répond sur l'arme.
- [ ] Deux membres dans deux fils en même temps : réponses dans le bon fil, chacun avec son historique.
- [ ] Un message d'un autre bot ou dans un fil ouvert par un membre : aucune réponse.
- [ ] « C'est juste une idée : un couteau aimanté » : proposition d'**idée** (IDEAS), pas de décision.
- [ ] « On a décidé en réunion que l'arme serait un couteau lançable » : panneau avec ancienne et nouvelle valeur
      (décision ACTIVE → REMPLACÉE, nouveau numéro, questions résolues). Rien n'a changé dans `/suivi action:decisions`.
- [ ] Un membre non admin clique sur Valider : refusé. Un admin clique sur **Refuser** (motif) : état « refusée »,
      suivi inchangé. Un second clic : « déjà traitée ».
- [ ] Message ambigu (« maintenant c'est un arc ») : Samae demande une précision, pas de proposition.
- [ ] « Mes dispos changent » : rien dans le suivi, renvoi vers `/profil`.

## 1.23.1 : filtre par sujet

- [ ] `/ia demande:Quelles sont les questions ouvertes sur l'arme du joueur ?` : titre « Questions ouvertes sur « arme » (4) »
      (Q-009, Q-010, Q-011, Q-018), réponse immédiate.
- [ ] `/samae demande:Quelles décisions sur l'ambiance ?` : DEC-004 seulement.
- [ ] `/samae demande:Quelles questions restent ouvertes ?` : toutes les questions, comme avant.

## 1.23.0 : mémoire du projet, profils, Context Manager

Après le déploiement (le vocabulaire `data/ai/tokenizer.json` est déposé) :

- [ ] Journal au démarrage : aucune erreur ; à la première question, une ligne `Contexte question : … jetons (exact)`.
- [ ] `/ia demande:Quel est le moteur du jeu ?` : « Pygame », citant DEC-002 ; trace avec `DECISIONS 1`.
- [ ] `/ia demande:Quelles sont les questions ouvertes sur l'arme du joueur ?` : Q-009, Q-010 et Q-018, sans
      ligne du CHANGELOG dans les sources ; FEAT-010 présentée comme une proposition, pas une décision.
- [ ] `/ia demande:Qu'est-ce qui a été modifié dans le suivi le 21/12 ?` : cette fois le CHANGELOG est lu.
- [ ] `/samae demande:Quelles décisions avons-nous prises ?` : DEC-001 à DEC-006.
- [ ] `/profil action:voir` (chacun) : son profil ; `/profil action:equipe` : 5 membres, 3 rôles « à confirmer ».
- [ ] `/profil action:modifier champ:disponibilites valeur:…` puis un autre membre fait `/profil action:voir membre:@…` :
      les disponibilités n'apparaissent pas (« champs privés »).
- [ ] Membre non admin : `/profil action:definir` refusé ; admin : `/profil action:modifier champ:role` refusé
      (champ officiel), `/profil action:definir champ:competences` refusé (champ déclaré).
- [ ] `/suivi action:importer` sans fichier (Google Sheet) : aperçu affiché, plus d'erreur BadZipFile.
- [ ] Ollama arrêté (`screen -S ollama -X quit`, relancé par la crontab sous 5 min) : `/ia` répond par un message
      d'indisponibilité clair, le reste du bot fonctionne.

## 1.21.0 : compte rendu hebdomadaire de #comptes-rendus

Préparation (serveur de test, bot de test) : « Message Content Intent » activé dans le portail développeur du bot,
puis dans le `.env` : `WEEKLY_REPORTS_ENABLED=true`, `WEEKLY_REPORTS_DM_USER_IDS=<votre identifiant>`, et un salon
`comptes-rendus` avec quelques messages de 2 ou 3 personnes, dont des images (croquis).

- [ ] Démarrage : `logs/bot.log` indique « Compte rendu hebdomadaire activé » ; `/etat` ne signale pas d'erreur.
  Sans l'intent sur le portail : Samae refuse de démarrer avec un message qui cite « Message Content ».
- [ ] `/admin action:comptes_rendus` (admin) : état, salon reconnu, « chaque dimanche à 20 h », prochain créneau.
  Un membre non admin : refus.
- [ ] **Confirmer** : dans le salon, « 📥 Samae a enregistré N nouveaux messages… » avec les bons nombres
  (auteurs, images, dates) ; un fil « Compte rendu semaine du JJ/MM » sous l'annonce, aucune mention qui notifie.
- [ ] Avec l'IA locale : « Brouillon généré par IA, à vérifier », points rangés par thème avec l'auteur, rien
  d'inventé, images marquées « non lues par l'IA » et listées avec le lien du message.
  Sans IA (`AI_PROVIDER=none`) : « Compte rendu de secours », messages recopiés par auteur.
- [ ] MP : suggestions par onglet (ou explication sans IA), fichier `prompt-gdd-JJ-MM.txt` (gabarit complet, chaque
  message en entier avec auteur, date, lien), puis les images (10 au plus, au-delà des liens).
- [ ] Coller le prompt et les images dans une IA qui a accès au Sheet : elle propose les modifications avant d'écrire.
- [ ] Relancer **Confirmer** aussitôt : « Aucun nouveau message », rien n'est publié.
- [ ] MP fermés chez le destinataire : l'annonce et le fil sont publiés quand même ; l'état indique « MP refusés ».
- [ ] 1.21.1, `WEEKLY_REPORTS_DESTINATION=salon` sans destinataire : dans le fil, après le compte rendu, les
  suggestions (ou l'explication sans IA), le fichier `prompt-gdd-JJ-MM.txt` puis les images ; aucun MP ; l'état
  `/admin action:comptes_rendus` indique « Mise à jour du Sheet : dans le fil du compte rendu » et « Sheet : publié dans le salon ».
- [ ] Mettre `WEEKLY_REPORTS_DAY`/`HOUR` sur le créneau qui vient de passer, redémarrer : le passage a lieu dans les
  10 minutes (rattrapage), une seule fois.
- [ ] `logs/bot.log` : aucun texte de message.

## 1.20.0 : IA locale (seulement après le banc d'essai et l'accord de Romain)

Préparation : Ollama installé et modèle créé sur le serveur (docs/AI_LOCAL_DEPLOYMENT.md), puis dans le `.env` :
`AI_PROVIDER=local`, `AI_LOCAL_MODEL=…`, et pour les comptes rendus `AI_MINUTES_ENABLED=true`.

- [ ] `/etat` : IA activée ; `ss -ltnp | grep 11434` sur le serveur ne montre que `127.0.0.1:11434`.
- [ ] `/ia action:question`, `bilan`, `relecture` : mêmes réponses qu'avant (modèle local), message d'attente.
- [ ] `/ia action:discuter question:Bonjour` dans un salon : un fil s'ouvre, la réponse s'affiche progressivement ;
  relancer `/ia action:discuter` dans le fil : la suite tient compte de l'échange précédent.
- [ ] `/ia action:reunion question:Qu'a-t-on décidé ?` : réponse avec sources « compte rendu officiel » ; jamais de
  citation d'une transcription brute.
- [ ] Réunion enregistrée puis close : aucun calcul pendant l'enregistrement ; 10 à 25 min après la fin, le
  responsable reçoit le brouillon (fichier .md + boutons). Chaque élément cite une phrase réellement dite.
- [ ] **Valider et publier** : le texte arrive dans le salon du compte rendu officiel, sans mention qui notifie ;
  le compte rendu officiel est inchangé. **Corriger** : le texte corrigé est publié. **Rejeter** : rien n'est publié.
- [ ] Un membre qui n'est ni responsable ni admin clique sur un bouton du brouillon : refus.
- [ ] Redémarrer Samae pendant un compte rendu : la tâche reprend au redémarrage, un seul brouillon arrive.
- [ ] `logs/bot.log` : aucune phrase de transcription, de question ni de réponse.

## 1.19.0 : moteur vocal sur le serveur, transcription en message privé

Préparation : moteur installé et lancé sur le serveur (`bash deploy/voice-engine.sh installer` puis `demarrer`,
voir [reunion-enregistrement.md](reunion-enregistrement.md)), `MEETING_VOICE_*` dans le `.env` de Samae.

- [ ] `bash deploy/voice-engine.sh etat` : « transcription locale prête » puis « pont connecté ».
- [ ] Moteur arrêté, bouton **Enregistrer** : « Le moteur vocal n'est pas connecté : un administrateur… ».
- [ ] Enregistrer une courte réunion à deux, l'arrêter : quelques secondes ou minutes après, la personne qui a
  lancé et le responsable reçoivent en message privé le fichier .txt ; une seule fois chacun.
- [ ] Le texte du message privé est le même que celui du bouton **Transcription**.
- [ ] Messages privés fermés pour l'un des deux : l'autre reçoit quand même le fichier, Samae ne plante pas.
- [ ] Arrêter le moteur juste après la fin d'un enregistrement : le message privé arrive 30 min après la fin.
- [ ] Transcription supprimée avant l'envoi : aucun message privé.
- [ ] Aucun fichier dans `voice-engine/` à part `models/` et `stt/.venv` ; `logs/voice-engine.log` sans jeton ni phrase transcrite.

## 1.18.0 : enregistrement et transcription des réunions

Préparation : `MEETING_VOICE_*` dans le `.env` de Samae, `voice-engine.env` sur le PC, moteur lancé
(voir [reunion-enregistrement.md](reunion-enregistrement.md)). Deux personnes prévenues, dans un salon vocal de test.

- [ ] Démarrage de Samae : « Enregistrement des réunions : activée » ; moteur : « pont connecté ».
- [ ] Le panneau de la réunion a une ligne **Enregistrer** ; `/rec` existe, `/reunion` n'a plus d'action d'enregistrement.
- [ ] Membre non admin : bouton **Enregistrer** (et `/rec action:enregistrer`) refusé.
- [ ] Admin hors salon vocal : « Rejoignez d'abord le salon vocal… ».
- [ ] Moteur arrêté : « Le moteur vocal n'est pas connecté ».
- [ ] Admin dans le salon, réunion créée, bouton **Enregistrer** : annonce + boutons (dont **Arrêter l'enregistrement**) dans le chat du salon vocal, Samae rejoint le salon (muet), le panneau montre **Arrêter l'enregistrement** et **Transcription**.
- [ ] Chacun parle ; un nouvel arrivant reçoit l'avis avec les boutons.
- [ ] « Ne pas m'enregistrer » puis parler : rien de cette personne dans la transcription ; « Annuler mon refus » : de nouveau transcrite.
- [ ] Un bot (s'il y en a un) dans le salon : jamais transcrit.
- [ ] Couper la liaison (tunnel ou Tailscale) 30 s pendant qu'on parle, puis la rétablir : le moteur revient, aucune phrase perdue ni en double.
- [ ] `Ctrl+C` puis relance du moteur pendant la réunion : Samae se reconnecte au salon dans les 30 s.
- [ ] Bouton **Arrêter l'enregistrement** du panneau (responsable), puis une autre fois celui de l'annonce : Samae quitte le salon, message de fin dans le chat, le panneau remontre **Enregistrer** ; un simple participant est refusé.
- [ ] Bouton **Transcription** (responsable) : fichier texte lisible, noms et heures ; refusé pour un simple participant.
- [ ] Relancer l'enregistrement, quitter tous le salon : arrêt automatique après 1 minute.
- [ ] Relancer, puis terminer la réunion : l'enregistrement s'arrête.
- [ ] Bouton **Supprimer la transcription** sous le fichier (admin) : confirmation, puis transcription vide, le bouton **Transcription** disparaît du panneau ; le journal de la réunion garde la trace.
- [ ] Redémarrer Samae pendant un enregistrement : au démarrage, l'enregistrement est « interrompu » et Samae ne reste pas dans le salon.
- [ ] Aucun fichier audio sur le PC ni sur le VPS ; aucun jeton dans `logs/`.

## 1.17.0 : une seule commande par système (option `action`)

Après redémarrage (synchronisation des commandes), Ctrl+R dans Discord si les anciennes sous-commandes restent affichées.

- [ ] Taper `/admin`, `/refonte`, `/ia`, `/projet`, `/idee`, `/tierlist`, `/debat`, `/reunion`, `/suivi` : plus de sous-commandes, une option `action` dont les choix sont les anciens noms.
- [ ] `/reunion action:creer titre:Test` puis `/reunion action:ajouter-point texte:Démo` : même panneau et mêmes réponses qu'avant.
- [ ] `/reunion action:ajouter-decision` sans `texte` : message « Option manquante » qui cite `texte`.
- [ ] `/reunion action:voir duree:30` : réponse normale, puis la note « l'option `duree` ne sert qu'à l'action creer ».
- [ ] Membre non admin : `/projet action:ajouter`, `/idee action:statut`, `/tierlist action:creer`, `/debat action:confirmer`, `/suivi action:valider` refusés ; `/admin` et `/refonte` toujours invisibles pour lui.
- [ ] Autocomplétion : `/projet action:details projet:` (projets visibles), `/suivi action:voir onglet:FEATURES cle:` (lignes de l'onglet), `/suivi action:code cle:` (lignes avec avancement).
- [ ] `/suivi action:ajouter onglet:CHANGELOG texte:x` : refusé avec « Onglet non modifiable ».
- [ ] `/idee action:statut idee:1 nouveau_statut:Retenue` (admin) et `/suivi action:statut … nouveau_statut:…` : mêmes effets qu'avant.
- [ ] `/aide` page Commandes : chaque action apparaît sous la forme `/commande action:nom`, les actions admin seulement pour les admins.
