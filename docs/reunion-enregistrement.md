# Enregistrement et transcription des réunions (1.18.0, sur le serveur depuis 1.19.0)

Samae peut rejoindre le salon vocal d'une réunion et en transcrire la parole, **personne par personne**.
La transcription se fait **sur le serveur de Samae** (faster-whisper, modèle « small » sur le processeur) :
aucun service externe, aucun audio conservé. Seul le texte arrive dans la base de Samae, et à la fin de
l'enregistrement **Samae envoie la transcription en message privé** à la personne qui l'a lancé et au
responsable de la réunion.

Désactivé par défaut (`MEETING_VOICE_ENABLED=false`) : sans configuration, rien ne change.

## Architecture

```
Discord ◄── Gateway (UNIQUE connexion du bot) ── Samae (VPS, Python)
   │                                               │ BridgeVoiceProtocol : relaie VOICE_STATE / VOICE_SERVER
   │ voix (UDP, chiffrement DAVE)                  ▼ pont WebSocket + jeton, 127.0.0.1:8095 seulement
   └──────────────────────────────────────► moteur vocal (même VPS, voice-engine/, Node) : @discordjs/voice +
                                             adaptateur, un flux par personne → faster-whisper → TEXTE seulement
```

- **Un seul bot, une seule application Discord, une seule connexion Gateway** : Samae. Le moteur vocal n'a
  pas de token Discord ; il reçoit seulement la session vocale que Samae lui relaie (comme Lavalink).
- Le moteur tourne **à côté de Samae, sur le VPS** : rien ne dépend d'un PC allumé. Le pont n'écoute que sur
  127.0.0.1. (Il reste possible de lancer le moteur sur un PC avec carte graphique, relié par Tailscale ou un
  tunnel SSH : voir « Moteur sur un PC » plus bas.)
- Vitesse mesurée sur le VPS (8 cœurs, sans carte graphique, 7/12/2026) : modèle `small` 3,7 fois plus rapide
  que le temps réel sur un fichier, 1,5 fois sur des morceaux de 5 s ; `large-v3-turbo` 2,6 fois **plus lent**
  que le temps réel en morceaux, d'où le choix de `small`. Le texte suit la réunion avec un léger retard.
- Validé en phase 0 (bot de test, 7/12/2026) : chiffrement DAVE, flux séparés sans mélange, transitions
  à plusieurs, reconnexion automatique du pont et reprise après redémarrage du moteur
  ([résultats](archives/phase0/RESULTATS-PHASE0.md)).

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

| Table | Contenu |
|---|---|
| `meeting_recordings` (v17, colonne `transcript_sent_at` en v18) | qui a lancé, salon, début, fin et raison, suppression éventuelle du texte, envoi en message privé |
| `meeting_transcript_segments` (v17) | une ligne par prise de parole : personne, heure, durée, langue, texte |
| `meeting_recording_optouts` (v17) | personnes ayant cliqué « Ne pas m'enregistrer » |

- **Aucun audio** sur le disque : le tampon audio est effacé après la transcription de chaque phrase.
- Le moteur garde chaque segment **en mémoire** jusqu'à l'accusé de Samae (renvoi après une coupure du pont) ;
  il n'écrit **rien** sur le disque. Son journal (`logs/voice-engine.log`) ne contient ni jeton, ni texte transcrit :
  seulement des états, des durées et la fin des identifiants Discord.
- Le journal de la réunion (`meeting_log`) trace le lancement, l'arrêt et la suppression.

### Transcription en message privé

Quand le moteur a transcrit et transmis toute la parole d'un enregistrement terminé, il l'annonce
(`recording_done`, protocole du pont v2). Samae envoie alors **une seule fois** le fichier .txt en message privé à
la personne qui a lancé l'enregistrement et au responsable de la réunion. Si le moteur s'arrête avant la fin, Samae
envoie le texte reçu 30 minutes après la fin de l'enregistrement. Messages privés fermés : rien n'est envoyé à
cette personne, le bouton **Transcription** reste disponible. Une transcription supprimée n'est jamais envoyée.

### Suppression et règle « aucune opération destructive »

La suppression de la transcription est une **exception voulue** à la règle du projet « aucune suppression de
données » : elle est demandée par la politique de confidentialité de la fonction (« prévoir une commande de
suppression des transcriptions »). Elle est encadrée : administrateur seulement, enregistrement terminé,
confirmation explicite, trace conservée (qui, quand, combien). Les **sauvegardes automatiques** de la base
peuvent encore contenir le texte jusqu'à leur rotation (`BACKUP_KEEP`).

## Mise en service (VPS)

Tout se fait dans le compte de Samae, sans sudo.

### 1. Node.js (une fois)

Node.js 22 ou plus. Sans sudo, dans `~/.local/node` : télécharger l'archive Linux x64 « LTS » depuis
nodejs.org **et vérifier son empreinte** avec `SHASUMS256.txt`, puis l'extraire dans `~/.local/node`. Le script du
moteur ajoute `~/.local/node/bin` au `PATH` tout seul.

### 2. Moteur vocal

```bash
cd ~/sae-project-bot
cp voice-engine/voice-engine.env.example voice-engine/voice-engine.env   # puis le jeton (étape 3)
bash deploy/voice-engine.sh installer     # npm ci, Python de la transcription, modèle « small » (~0,5 Go)
```

`installer` télécharge les dépendances (npm, PyPI) et le modèle (Hugging Face), une seule fois ; ensuite le
moteur fonctionne hors ligne. `deploy/update.sh` ne touche pas au moteur.

### 3. Jeton du pont (le même des deux côtés)

Dans le `.env` de Samae :

```
MEETING_VOICE_ENABLED=true
MEETING_VOICE_HOST=127.0.0.1
MEETING_VOICE_PORT=8095
MEETING_VOICE_TOKEN=<secret d'au moins 32 caractères>
```

et la même valeur dans `ENGINE_BRIDGE_TOKEN` de `voice-engine/voice-engine.env`. Générer le jeton sur le VPS :
`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`, sans jamais le coller dans Discord ni dans une
discussion. Le jeton doit être différent de tous les autres secrets.

### 4. Démarrage

Redémarrer Samae (le journal affiche « Enregistrement des réunions : activée »), puis :

```bash
bash deploy/voice-engine.sh demarrer      # session screen « samae-voice », journal logs/voice-engine.log
bash deploy/voice-engine.sh etat          # attendre « transcription locale prête » puis « pont connecté »
```

Le moteur se reconnecte seul si Samae redémarre. Après une mise à jour qui touche `voice-engine/` :
`arreter`, `installer`, `demarrer`. Après un redémarrage du VPS, relancer Samae puis le moteur.

### Moteur sur un PC (facultatif)

Avec une carte graphique NVIDIA, le moteur peut tourner sur un PC : `voice-engine/stt` avec `uv sync`
(pyproject.toml, CUDA), `ENGINE_STT_MODEL=large-v3-turbo`, et une liaison chiffrée vers le pont (Tailscale :
`MEETING_VOICE_HOST` = adresse Tailscale du VPS ; ou tunnel `ssh -N -L 8095:127.0.0.1:8095 samae@<vps>`).
Lancer depuis `voice-engine/` : `npm.cmd start` (sous Windows, `npm.cmd` et non `npm` : PowerShell bloque les
scripts `.ps1`). Un seul moteur à la fois : le plus récent remplace l'autre.

## Limites connues

- Le moteur doit être lancé sur le serveur (`bash deploy/voice-engine.sh etat`).
- Sur processeur, le texte arrive avec un léger retard ; une très longue réunion à plusieurs voix peut faire
  attendre la transcription quelques minutes après la fin.
- Un seul enregistrement à la fois (un seul moteur vocal).
- Pas encore d'analyse par Claude (résumé, décisions et tâches proposées) : prévu dans une phase suivante,
  toujours avec validation humaine avant toute décision officielle.
- Qualité de transcription : dépend du micro ; les noms propres peuvent être mal orthographiés.
- Bibliothèque vocale : un échec de déchiffrement DAVE détruit le flux d'une personne ; le moteur se réabonne
  au paquet suivant (constaté et corrigé en phase 0).

## Dépannage

| Symptôme | Cause probable |
|---|---|
| « Le moteur vocal n'est pas connecté » | moteur arrêté (`bash deploy/voice-engine.sh etat`), jeton différent des deux côtés (journal du moteur : « le pont a refusé le jeton ») |
| Pas de message privé à la fin | messages privés fermés pour les membres du serveur (le bouton **Transcription** reste), ou moteur arrêté avant la fin (envoi 30 min après) |
| « version du protocole refusée » dans le journal du moteur | moteur et Samae pas à la même version |
| « Samae ne peut pas écrire dans le chat de ce salon vocal » | permission « Envoyer des messages » manquante dans le salon vocal |
| Enregistrement en « échec » après 5 minutes | moteur arrêté pendant la réunion |
