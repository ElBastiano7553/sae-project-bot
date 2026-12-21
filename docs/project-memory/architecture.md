# Architecture

## Le jeu

- [à confirmer] Architecture du code du jeu (boucle Pygame, scènes, entités, sauvegarde) : rien n'est encore décrit.

## Samae

- [confirmé] Couches : `src/services` (logique sans Discord), `src/database` (seul endroit avec du SQL, migrations en ajout seulement), `src/discord_bot/cogs` (commandes). Détails : `README.md` et `docs/`.
- [confirmé] Contexte de l'IA (1.23.0) : le Context Manager choisit, pour chaque question, les extraits utiles (décisions d'abord, historique seulement si on le demande) dans un budget de jetons comptés avec le vocabulaire du modèle. Voir `docs/ai.md`.
- [confirmé] Mémoire : le Google Sheet (game design), ces fichiers (faits et décisions, avec statut), les profils (`/profil`).
