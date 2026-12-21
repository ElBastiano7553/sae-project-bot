# Mémoire du projet LUNASTEH

Ces fichiers sont la **mémoire persistante** du projet, écrite pour l'équipe, pour les futures sessions de
travail et pour l'IA de Samae (`/ia`, `/samae`), qui les lit comme sources depuis la 1.23.0. Ce README n'est
pas lu par l'IA.

## Sources de vérité

| Sujet | Source de vérité | Ici |
|---|---|---|
| Game design (fonctionnalités, idées, gameplay, direction artistique) | [Google Sheet « GAME DESIGN DATABASE — LUNASTEH »](https://docs.google.com/spreadsheets/d/1-dr6HEmWGe1JS2kJgS9v5D-xTpDhehgA6QcQKGUChC8/edit), importé dans Samae (`/suivi action:importer`) | résumé et renvois vers les identifiants (FEAT-, GP-, ART-…) |
| Décisions officielles | onglet DECISIONS du Google Sheet | rappel des décisions actives, avec leur source |
| Questions ouvertes de game design | onglet OPEN_QUESTIONS | questions hors Sheet seulement |
| Équipe et rôles | profils Samae (`/profil`), en base sur le serveur | rôles connus et à confirmer, sans données personnelles |
| Code et fonctionnement de Samae | ce dépôt (`README.md`, `docs/`) | `technique.md`, `architecture.md` |

Le Google Sheet n'est pas recopié ici : Samae lit déjà ses lignes. Recopier ferait lire deux fois la même
information à l'IA et créerait des écarts.

## Statut de chaque information

Chaque affirmation porte un statut entre crochets, en début de ligne :

| Statut | Sens |
|---|---|
| `[décision validée]` | décision enregistrée dans DECISIONS (état ACTIVE) ou donnée comme prise par le chef de projet |
| `[confirmé]` | fait vérifié (mesure, code, document officiel) |
| `[déclaration]` | information donnée par un membre, non vérifiée par ailleurs |
| `[proposition]` | piste en discussion, **pas** une décision |
| `[hypothèse]` | déduction de l'IA ou d'un outil : à confirmer, jamais présentée comme un fait |
| `[à confirmer]` | information attendue, pas encore donnée |
| `[obsolète]` | remplacée ou abandonnée : gardée pour l'historique |

Une hypothèse ne devient jamais un fait sans qu'un humain le dise ; une proposition ne devient une décision
qu'après validation, principalement par Bastien V. (chef de projet) et Maxime.

## Mettre à jour

* chaque ligne cite sa source (onglet et identifiant, réunion, message, fichier) et sa date ;
* on ne supprime pas : une information dépassée passe en `[obsolète]` avec la date et ce qui la remplace ;
* rien de personnel ici (dépôt public) : ni identifiant Discord, ni disponibilités, ni coordonnées.

## Fichiers

`projet.md` · `game-design.md` · `decisions.md` · `equipe.md` · `missions.md` · `technique.md` ·
`architecture.md` · `questions-ouvertes.md`
