# Profils des membres (`/profil`, 1.23.0)

Chaque membre a un profil repéré par son **identifiant Discord** (un pseudonyme peut changer). Les profils sont
en base sur le serveur (tables `member_profiles` et `member_profile_history`, migration v21), jamais dans le
dépôt, qui est public.

## Champs

| Champ (`champ:`) | Qui l'écrit | Qui le voit |
|---|---|---|
| `nom`, `role`, `statut_role` (confirmé / à confirmer), `responsabilites`, `missions_en_cours`, `missions_terminees` | administrateurs du bot (`/profil action:definir`) | toute l'équipe |
| `competences`, `interets` | le membre seul (`/profil action:modifier`) | le membre ; l'équipe seulement s'il choisit `visibilite:equipe` |
| `disponibilites` | le membre seul | **le membre seul** (même un administrateur ne voit pas leur valeur dans l'historique) |
| `visibilite` (`prive` par défaut, ou `equipe`) | le membre seul | le membre |

Règles :

* personne n'écrit les champs déclarés à la place du membre ; Samae ne déduit aucune compétence ;
* un rôle reste « à confirmer » tant qu'un administrateur ne passe pas `statut_role` à `confirmé` ;
* chaque modification garde l'ancienne valeur (`/profil action:historique`) ; rien n'est supprimé ;
* aucun classement, aucune statistique de productivité, aucun profilage : le profil ne contient que ce qui a été
  écrit par le membre ou par un administrateur.

## Commandes

* `/profil action:voir [membre:@…]` : votre profil, ou celui d'un membre (champs permis seulement) ;
* `/profil action:equipe` : rôles et responsabilités de tous ;
* `/profil action:modifier champ:competences valeur:Pygame, pixel art` : vos champs (valeur vide = effacer) ;
* `/profil action:definir membre:@… champ:role valeur:…` (admins) : crée le profil au besoin ;
* `/profil action:historique [membre:@…]` : le vôtre, ou celui d'un membre pour les administrateurs.

## Avec l'IA

`/ia` et `/samae` ajoutent au contexte votre profil complet quand vous parlez de vous (« quelles sont mes
missions ? »), et seulement les champs visibles par tous quand vous parlez de l'équipe ou d'un membre. Une
information d'un membre n'est donc jamais montrée à un autre sans son accord (visibilité).

## Mise en place (21/12/2026)

Les cinq profils ont été créés sur le serveur à partir des identifiants Discord transmis par le chef de projet :
Bastien V. (chef de projet, confirmé), Maxime (principal contributeur et interlocuteur, rédaction et validation,
confirmé), Arthur, Bastien C. et Mathias (rôles à confirmer). Les identifiants ne sont pas écrits dans le dépôt.
