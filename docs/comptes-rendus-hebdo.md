# Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0)

L'équipe note ses idées de game design dans `#comptes-rendus` (texte et croquis annotés). Une fois par semaine,
Samae relit les nouveaux messages et prépare le travail de mise à jour de la base game design (Google Sheet).

## Ce qui se passe chaque semaine

1. **Lecture** des messages postés depuis le dernier passage (premier passage : les 7 derniers jours ; 500 au plus,
   le reste au passage suivant). Les messages des bots sont ignorés. Rien n'est publié s'il n'y a rien de nouveau.
2. **Annonce** dans le salon : « 📥 Samae a enregistré N nouveaux messages de la semaine (X auteurs, Y images),
   du JJ/MM au JJ/MM. Compte rendu ci-dessous. »
3. **Compte rendu** dans un fil « Compte rendu semaine du JJ/MM » sous l'annonce (dans le salon si le fil ne peut
   pas être créé), découpé en messages de 2 000 caractères au plus :
   - avec l'**IA locale** (Ollama, tâche `hebdo`, jamais d'API externe) : points rangés par thème (zones et niveaux,
     personnages et ennemis, mécaniques, direction artistique, questions ouvertes, autres), auteur cité, rien
     d'inventé, mention « Brouillon généré par IA, à vérifier ». Les semaines longues sont découpées en morceaux
     (contexte de 8 192 jetons), puis **fusionnées par le code** sous les mêmes titres (1.22.0, sans appel à
     l'IA). Si le budget de 30 min est épuisé ou qu'un morceau échoue, **les parties déjà rédigées sont gardées** et
     seuls les messages restants sont recopiés ; une réponse coupée par la limite de longueur est refusée ;
   - sans IA (`AI_PROVIDER=none`, moteur en panne, plus de 30 min de calcul, enregistrement vocal en cours) :
     **compte rendu de secours**, messages recopiés tels quels, regroupés par auteur puis par date ;
   - dans les deux cas, la liste des images (nom, auteur, lien du message), écrite par le code : l'IA ne lit pas
     les images, elle les marque « [image non lue par l'IA : nom] ».
4. **Mise à jour du Sheet**, dans le fil du compte rendu si `WEEKLY_REPORTS_DESTINATION=salon` (1.21.1 ; dans le
   salon si le fil ne peut pas être créé), et en **message privé** à chaque personne de `WEEKLY_REPORTS_DM_USER_IDS` :
   - les mises à jour **suggérées** du Google Sheet, rangées par onglet (FEATURES, IDEAS, DECISIONS, GAMEPLAY,
     UI_UX, ART_DIRECTION, OPEN_QUESTIONS), à vérifier ; sans IA, une phrase l'explique ;
   - le fichier `prompt-gdd-JJ-MM.txt` : le prompt prêt à coller dans une IA plus puissante qui a accès au Sheet
     (gabarit `src/services/templates/prompt_gdd.txt`, chaque message en entier avec auteur, date, lien et images) ;
   - jusqu'à 10 images du salon, ré-attachées (les liens d'images Discord expirent) ; au-delà, ou pour une image
     de plus de 8 Mo, le lien du message.

**Samae n'écrit jamais dans le Google Sheet** (aucun identifiant Google). La mise à jour passe par l'IA à qui l'on
colle le prompt : elle propose d'abord ses modifications, puis écrit après validation.

## Réglages (`.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `WEEKLY_REPORTS_ENABLED` | `false` | Active la fonction (et l'intent « Message Content ») |
| `WEEKLY_REPORTS_CHANNEL` | `comptes-rendus` | Nom ou identifiant du salon, sur le serveur principal (`📝・comptes-rendus` est reconnu) |
| `WEEKLY_REPORTS_DAY` | `dimanche` | Jour : `lundi` … `dimanche`, ou `1` … `7` |
| `WEEKLY_REPORTS_HOUR` | `20` | Heure de Paris (0 à 23) |
| `WEEKLY_REPORTS_DM_USER_IDS` | vide | Identifiants Discord des destinataires du MP, séparés par des virgules |
| `WEEKLY_REPORTS_DESTINATION` | `mp` | `salon` : suggestions, prompt et images publiés dans le fil du compte rendu, visibles par tout le salon (les MP éventuels partent aussi) |
| `GDD_SHEET_URL` | Sheet LUNASTEH | Adresse citée dans le prompt |

Une valeur invalide désactive seulement cette fonction (raison dans le journal de démarrage et `/admin action:comptes_rendus`).

### Intent « Message Content » (obligatoire)

Depuis 1.24.0, le même intent sert aussi à la conversation dans les fils ouverts par Samae (`AI_THREADS_ENABLED`) ;
activer l'une des deux fonctions n'active jamais l'autre.

Sans lui, Discord ne transmet ni le texte ni les pièces jointes des messages. Il est **privilégié** : l'activer dans
le portail développeur (Applications > Samae > Bot > Privileged Gateway Intents > **Message Content Intent**)
**avant** de mettre `WEEKLY_REPORTS_ENABLED=true`, sinon Discord refuse la connexion et Samae s'arrête avec un message
qui l'explique. Samae ne le demande que si la fonction est activée ; l'assistant `@Samae` continue de ne répondre
qu'aux messages qui le mentionnent.

### Permissions dans le salon

Voir le salon, Voir les anciens messages, Envoyer des messages, Créer des fils publics, Envoyer des messages dans
les fils. Une permission de lecture manquante arrête le passage avec un message clair ; sans fils, le compte rendu
est publié dans le salon.

## Créneau, rattrapage, sécurité

- La tâche vérifie le créneau toutes les 10 minutes. À la **première activation**, le créneau en cours devient le
  point de départ : le premier passage automatique a lieu au créneau suivant (`/admin action:comptes_rendus` permet
  de lancer tout de suite).
- Un créneau manqué (bot éteint) est **rattrapé** au démarrage, une seule fois, quelle que soit la durée d'arrêt.
- Jamais deux passages à la fois. Pas de passage automatique pendant un enregistrement vocal (il attend la fin).
- Le point de reprise (dernier message lu) n'avance qu'une fois l'annonce publiée. Si l'annonce échoue, nouvel essai
  30 minutes plus tard, 3 essais au plus par créneau. Un MP qui échoue (MP fermés) est noté sans rien bloquer.
- **IA injoignable au créneau** (1.22.0, Ollama arrêté) : le passage automatique est **reporté** de 30 min au lieu
  de publier le secours, car le point de reprise avancerait et l'IA ne relirait jamais ces messages. Au dernier des
  3 essais, le secours est publié. Un passage manuel publie le secours tout de suite.
- **Suggestions pour le Google Sheet** (1.22.0) : réponse JSON imposée par un schéma. L'IA choisit une catégorie en
  mots simples (idée, fonctionnalité, règle de jeu, interface, style visuel ou sonore, question ouverte, décision
  annoncée) que Samae traduit en onglet (IDEAS, FEATURES, GAMEPLAY, UI_UX, ART_DIRECTION, OPEN_QUESTIONS,
  DECISIONS) : avec les noms d'onglets, le modèle classait tout en DECISIONS (mesuré). 12 suggestions de 160
  caractères au plus, revalidées par Samae (catégorie inconnue ou doublon écarté) ; une décision est toujours
  marquée « (à confirmer par un admin) » ; 10 min au plus, sinon aucune suggestion.
- La base garde seulement des identifiants, dates, compteurs et états (migration v20 : `weekly_report_checkpoints`,
  `weekly_report_runs`), jamais le texte des messages. Les journaux ne contiennent aucun texte de message.

## Commande

`/admin action:comptes_rendus` (admins du bot, serveur principal) : état, prochain créneau, trois derniers passages,
puis **Confirmer** pour lancer un passage maintenant. Le résultat s'affiche dans la réponse (si le passage dure plus
de 15 minutes, Discord n'accepte plus la mise à jour : voir l'état).

## Code

- `src/services/weekly_reports.py` : créneau (heure de Paris, sans dépendance à `tzdata`), fenêtre, découpage,
  textes, prompt, rédaction IA ou secours (sans discord.py).
- `src/discord_bot/weekly_reports.py` : lecture du salon, annonce, fil, MP, images, tâche `discord.ext.tasks`.
- `src/database/weekly_reports.py` : point de reprise et journal.
- Tests : `tests/test_weekly_reports.py` (faux Discord, faux moteur d'IA).
