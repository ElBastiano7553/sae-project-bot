# Enregistrement et transcription des réunions (1.18.0)

Samae peut rejoindre le salon vocal d'une réunion et en transcrire la parole, **personne par personne**.
La transcription se fait **localement**, sur le PC de l'équipe (carte graphique, faster-whisper) : aucun
service externe, aucun audio conservé. Seul le texte arrive dans la base de Samae.

Désactivé par défaut (`MEETING_VOICE_ENABLED=false`) : sans configuration, rien ne change.

## Architecture

```
Discord ◄── Gateway (UNIQUE connexion du bot) ── Samae (VPS, Python)
   │                                               │ BridgeVoiceProtocol : relaie VOICE_STATE / VOICE_SERVER
   │ voix (UDP, chiffrement DAVE)                  ▼ pont WebSocket + jeton (MEETING_VOICE_*), jamais public
   └──────────────────────────────────────► moteur vocal (PC, Node) : @discordjs/voice + adaptateur,
                                             un flux par personne → faster-whisper → TEXTE seulement
```

- **Un seul bot, une seule application Discord, une seule connexion Gateway** : Samae. Le moteur vocal n'a
  pas de token Discord ; il reçoit seulement la session vocale que Samae lui relaie (comme Lavalink).
- C'est **le PC qui se connecte au pont** (aucun port ouvert sur le PC). Le pont écoute sur une adresse
  locale (tunnel SSH) ou Tailscale (100.64.0.0/10), jamais sur Internet.
- Validé en phase 0 (bot de test, 7/12/2026) : chiffrement DAVE, flux séparés sans mélange, transitions
  à plusieurs, reconnexion automatique du pont et reprise après redémarrage du moteur.

## Accord des participants

Règle choisie par l'équipe : **le lancement par un administrateur du bot vaut accord pour la réunion.**
Garde-fous toujours actifs :

- annonce dans le chat du salon vocal au lancement (si Samae ne peut pas l'écrire, l'enregistrement est annulé) ;
- avis à chaque personne qui arrive en cours d'enregistrement ;
- bouton **Ne pas m'enregistrer** (et **Annuler mon refus**) : la voix de la personne n'est plus écoutée,
  et un segment déjà en cours de transcription au moment du clic n'est pas gardé ;
- les bots ne sont jamais écoutés ;
- quitter le salon suffit aussi.

## Boutons et commande `/rec`

Le plus simple, ce sont les **boutons** (les droits sont vérifiés à chaque clic) :

| Où | Bouton | Qui |
|---|---|---|
| Panneau de la réunion (réunion prévue ou en cours) | **Enregistrer** : rejoint **votre** salon vocal (rejoignez-le d'abord) | admin |
| Panneau, pendant l'enregistrement | **Arrêter l'enregistrement** | responsable ou admin |
| Annonce dans le chat du salon vocal | **Ne pas m'enregistrer** / **Annuler mon refus** · **Arrêter l'enregistrement** | chacun · responsable ou admin |
| Panneau, dès qu'il y a du texte | **Transcription** : fichier texte, visible par vous seul | responsable ou admin |
| Sous le fichier de transcription | **Supprimer la transcription** (confirmation) | admin |

Le panneau se met à jour tout seul quand l'enregistrement démarre ou s'arrête. La commande `/rec` fait la même
chose, en secours (panneau supprimé, autre salon) :

| Action | Qui | Effet |
|---|---|---|
| `enregistrer [reunion]` | admin | Rejoint **votre** salon vocal et lance l'enregistrement (réunion prévue ou en cours, un seul enregistrement à la fois). |
| `arreter [reunion]` | responsable ou admin | Arrête l'enregistrement et quitte le salon. |
| `transcription [reunion]` | responsable ou admin | Fichier texte de la transcription (réponse éphémère). |
| `supprimer-transcription [reunion]` | admin | Supprime définitivement le texte, après confirmation. |

Arrêt automatique : salon vocal vide depuis 1 minute, réunion terminée ou annulée, Samae retiré du salon,
moteur vocal injoignable depuis 5 minutes (état « échec »). Si Samae redémarre pendant un enregistrement,
celui-ci est noté « interrompu » au démarrage (relancez avec le bouton **Enregistrer**).

## Données

| Table (migration v17, création seulement) | Contenu |
|---|---|
| `meeting_recordings` | qui a lancé, salon, début, fin et raison, suppression éventuelle du texte (qui, quand) |
| `meeting_transcript_segments` | une ligne par prise de parole : personne, heure, durée, langue, texte |
| `meeting_recording_optouts` | personnes ayant cliqué « Ne pas m'enregistrer » |

- **Aucun audio** : ni sur le VPS, ni sur le PC (le tampon audio est effacé après la transcription).
- Le moteur garde chaque segment **en mémoire** jusqu'à l'accusé de Samae (renvoi après une coupure du pont) ;
  rien n'est écrit sur le disque du PC, sauf les mesures techniques (`data/poc/<date>/mesures.json` : identifiants,
  compteurs, aucun texte).
- Le journal de la réunion (`meeting_log`) trace le lancement, l'arrêt et la suppression.

### Suppression et règle « aucune opération destructive »

La suppression de la transcription est une **exception voulue** à la règle du projet « aucune suppression de
données » : elle est demandée par la politique de confidentialité de la fonction (« prévoir une commande de
suppression des transcriptions »). Elle est encadrée : administrateur seulement, enregistrement terminé,
confirmation explicite, trace conservée (qui, quand, combien). Les **sauvegardes automatiques** de la base
peuvent encore contenir le texte jusqu'à leur rotation (`BACKUP_KEEP`).

## Mise en service

Rien ici ne se fait automatiquement : Romain fusionne et déploie (`bash deploy/update.sh`).

### 1. Samae (VPS)

Dans le `.env` de Samae :

```
MEETING_VOICE_ENABLED=true
MEETING_VOICE_HOST=127.0.0.1        # ou l'adresse Tailscale du VPS (100.x.y.z)
MEETING_VOICE_PORT=8095
MEETING_VOICE_TOKEN=<secret d'au moins 32 caractères>
```

Générer le jeton sur le VPS : `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. Ne jamais le coller dans Discord.
Le jeton doit être différent de tous les autres secrets. Redémarrer Samae : le journal de démarrage affiche
« Enregistrement des réunions : activée ». Le service systemd n'a besoin d'aucun changement (TCP local).

### 2. Liaison PC → VPS (au choix)

- **Tailscale** (recommandé) : `MEETING_VOICE_HOST` = adresse Tailscale du VPS ; sur le PC,
  `ENGINE_BRIDGE_URL=ws://100.x.y.z:8095/voice-bridge`.
- **Tunnel SSH** : `MEETING_VOICE_HOST=127.0.0.1` ; sur le PC, garder ouvert
  `ssh -N -L 8095:127.0.0.1:8095 samae@<vps>` et `ENGINE_BRIDGE_URL=ws://127.0.0.1:8095/voice-bridge`.

Le trafic du pont n'est pas chiffré par lui-même : Tailscale et SSH le chiffrent. Ne jamais exposer le port sur Internet.

### 3. Moteur vocal (PC)

Dans `claude-meeting-assistant` : copier `voice-engine.env.example` en `voice-engine.env`, mettre la même valeur de
jeton dans `ENGINE_BRIDGE_TOKEN`, puis :

```powershell
cd D:\developpement\projets\claude-meeting-assistant\bot ; npx.cmd tsx src/poc/engine.ts
```

`npx.cmd` et non `npx` : sous Windows, PowerShell bloque le script `npx.ps1` (politique d'exécution).
Attendre « transcription locale prête » puis « pont connecté ». Le moteur se reconnecte seul si Samae redémarre.

## Limites connues

- Le PC doit être allumé, le moteur lancé et la liaison active pendant la réunion.
- Un seul enregistrement à la fois (un seul moteur vocal).
- Pas encore d'analyse par Claude (résumé, décisions et tâches proposées) : prévu dans une phase suivante,
  toujours avec validation humaine avant toute décision officielle.
- Qualité de transcription : dépend du micro ; les noms propres peuvent être mal orthographiés.
- Bibliothèque vocale : un échec de déchiffrement DAVE détruit le flux d'une personne ; le moteur se réabonne
  au paquet suivant (constaté et corrigé en phase 0).

## Dépannage

| Symptôme | Cause probable |
|---|---|
| « Le moteur vocal du PC n'est pas connecté » | moteur arrêté, tunnel/Tailscale coupé, jeton différent (journal du moteur : « le pont a refusé le jeton ») |
| « version du protocole refusée » dans le journal du moteur | moteur et Samae pas à la même version |
| « Samae ne peut pas écrire dans le chat de ce salon vocal » | permission « Envoyer des messages » manquante dans le salon vocal |
| Enregistrement en « échec » après 5 minutes | moteur ou PC arrêté pendant la réunion |
