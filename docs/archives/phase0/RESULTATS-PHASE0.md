# Phase 0 — résultats du test réel (7 décembre 2026, 18:58 → 19:07)

Conditions : bot de TEST « Ethan » sur le serveur de test, PC seul (Samae, VPS et base non touchés),
**un seul participant humain** (…4000). Aucun audio écrit ; aucun secret trouvé dans les 25 fichiers de
journaux et de mesures (vérification automatique : token du bot, jeton du pont, jeton vocal).

## Mesures

| Mesure | Résultat |
|---|---|
| Relais VOICE_STATE / VOICE_SERVER par le VoiceProtocol | ✅ op 4 → VOICE_STATE (146 ms) → VOICE_SERVER (138 ms) → voix prête (166 ms) |
| Connexion vocale ouverte depuis le PC (adaptateur personnalisé, sans discord.js) | ✅ 5 connexions établies, toutes « ready » |
| Chiffrement DAVE | ✅ protocole v1 à chaque connexion |
| Échecs de déchiffrement DAVE | **0** sur toute la session |
| Paquets reçus / livrés (runs mesurés) | 1 647/1 647 · 403/403 · 196/196 → **100 % livrés** |
| Pertes réseau réelles | **0** (les 30,5 % du run 2 sont un artefact de mesure, corrigé : parole pendant le retrait d'accord) |
| Départs / retours (2 allers-retours) | ✅ 2 nouvelles époques + 2 transitions DAVE, 0 échec, voix transcrite 8 s après le retour |
| Coupure volontaire du pont | ✅ reconnexion automatique en **1,2 s**, voix non interrompue |
| Redémarrage du bot (= Samae redémarre) | ✅ le moteur s'est reconnecté seul en ~6 s |
| Plantage du moteur (arrêt forcé) | ✅ reprise automatique en **7,1 s** (moteur 5,3 s + voix 1,9 s) après correction ; 43 s avant |
| Retrait du consentement | ✅ aucun segment transcrit pendant le retrait ; reprise dès le nouvel accord |
| Client gateway | ✅ un seul (bot Python) ; le moteur n'a ni client ni token |
| Transcription (RTX 3070, large-v3-turbo) | ✅ 29 segments, 0 échec ; FR détecté à 100 % ; segments ≥ 5 s : ×2,5 à ×25,6 le temps réel (médiane ×13,9) |

## Problèmes trouvés

1. **Interblocage du pont à la reprise** (mon code) : la reprise attendait la connexion vocale avant de lire
   les messages du moteur → 30 s perdues. Corrigé (`bridge_server.py`, tâche séparée) et revérifié : 7,1 s.
2. **Paquets encore chiffrés au tout début d'une connexion** : au retour du moteur, 1 flux a été détruit
   (« compressed data is corrupted » côté décodeur Opus) — @discordjs/voice laisse passer un paquet non
   déchiffré tant que la session DAVE n'est pas prête (même famille que le ticket #11419). Effet mesuré :
   une fraction de seconde ; le réabonnement automatique a récupéré le flux.
3. **Mesures** : suivi des numéros de séquence limité aux personnes consentantes (fausse perte de 30,5 %) et
   bilan écrit seulement à la fin (perdu au plantage). Corrigés (suivi pour tous, écriture toutes les 15 s).

## Test à deux (19:14 → 19:17, run 20261207-181404)

| Mesure | …4000 | …2313 |
|---|---|---|
| Paquets RTP reçus / perdus / livrés | 4 916 / 0 / 4 916 | 4 674 / 0 / 4 674 |
| Couverture audio | 100 % | 100 % |
| Segments transcrits / parole | 19 / 96,6 s | 22 / 90,4 s |

- Parole simultanée mesurée : **40,7 s**, chaque SSRC n'a jamais appartenu qu'à une personne.
- Changement de participant à plusieurs (départ puis retour de …4000) : 3 transitions DAVE par propositions
  et commits MLS (le groupe est modifié, pas recréé), **0 échec de déchiffrement, 0 flux détruit** ; le
  segment de 20,1 s de …2313 qui couvre le départ et le retour est arrivé entier.
- Transcription : 41 segments, 0 échec, ×8,7 le temps réel en moyenne.
- Limite : un seul aller-retour à deux (2 changements), et seulement 2 personnes.

## Critères de réussite

| Critère | État |
|---|---|
| Chaque participant possède un flux distinct | ✅ |
| Les conversations ne sont jamais mélangées | ✅ (40,7 s de parole simultanée) |
| Transcription exploitable | ⏳ à juger sur `data/poc/*/transcription.jsonl` |
| Pertes audio mesurées | ✅ 0 % réseau, 0 % DAVE |
| Changements de participants sans corruption persistante | ✅ seul et à deux |
| Reconnexion au pont sans intervention | ✅ (1,2 s ; plantage du moteur 7,1 s) |
| Aucun client gateway concurrent | ✅ |
