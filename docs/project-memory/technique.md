# Contexte technique

## Le jeu

- [décision validée] Moteur : Pygame, en Python (DEC-002).
- [à confirmer] Dépôt du code du jeu, version de Python et de Pygame, organisation du code : pas encore renseignés.

## Samae (bot Discord de l'équipe)

- [confirmé] Python 3.11 à 3.13, discord.py 2.7.1, base SQLite ; tourne sur un VPS Debian (6 vCPU, 11,7 Go de RAM, sans carte graphique).
- [confirmé] IA locale : Ollama, modèle `samae-qwen` (Qwen 3.5 9B, quantification Q4_K_M, fenêtre de 8 192 jetons), priorité basse (nice 10), joignable seulement depuis le serveur. Mesuré : lecture ~20 jetons/s, écriture ~5 jetons/s. Une question `/ia` prend environ 1 à 2 min.
- [confirmé] Si l'IA est arrêtée (`AI_PROVIDER=none`) ou injoignable, Samae fonctionne sans elle.
- [confirmé] Le Google Sheet est lu par son export public en lecture ; Samae n'a aucun droit d'écriture dessus.
