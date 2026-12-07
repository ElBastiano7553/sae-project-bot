# Phase 0 — test réel du pont vocal (bot de TEST, PC uniquement)

Samae de production n'est pas touché : ni son code, ni sa base, ni le VPS, ni son token.

```
Discord ◄── gateway (seul client) ── bridge_bot.py (Python, joue le rôle de Samae)
   │                                        │ VoiceProtocol : relaie VOICE_STATE / VOICE_SERVER
   │ voix UDP + DAVE                        ▼ pont WebSocket local + jeton
   └──────────────────────────────► engine.ts (Node) : @discordjs/voice + adaptateur perso,
                                     un flux par personne → faster-whisper (RTX 3070)
```

## 1. Bot de test (5 minutes, à faire vous-même)

Utilisez un bot de **test** existant, ou créez une application séparée sur
<https://discord.com/developers/applications> (par exemple « Samae Test »). **Pas le bot Samae.**

- Bot → Reset Token → copiez-le directement dans `poc-bridge\.env` (`POC_DISCORD_TOKEN`).
- Les intents privilégiés restent désactivés.
- Invitez-le **sur le serveur de test seulement** (remplacez `APPLICATION_ID`) :
  `https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot+applications.commands&permissions=1051648`
  (voir les salons, envoyer des messages, se connecter au vocal ; rien d'autre).

## 2. Compléter `poc-bridge\.env`

Le fichier existe déjà et `POC_BRIDGE_TOKEN` est déjà généré : ne le changez pas. Complétez :

| Clé | Valeur |
|---|---|
| `POC_DISCORD_TOKEN` | token du bot de **test** |
| `POC_GUILD_ID` | identifiant du serveur de **test** |
| `POC_ALLOWED_USER_IDS` | votre identifiant (et celui des autres testeurs si besoin) |
| `POC_FORBIDDEN_BOT_IDS` | identifiant de Samae (clic droit sur Samae → Copier l'identifiant) : sécurité anti-erreur |

## 3. Lancer (deux terminaux PowerShell)

Terminal 1, moteur vocal (attendez « transcription locale prête », environ 20 s) :

```powershell
cd D:\developpement\projets\claude-meeting-assistant\bot ; npx tsx src/poc/engine.ts
```

Terminal 2, bot de test :

```powershell
cd D:\developpement\projets\claude-meeting-assistant\poc-bridge ; .venv\Scripts\python.exe bridge_bot.py
```

Le terminal 1 doit afficher « pont connecté ».

## Consentement (modèle changé le 7/12/2026)

Le lancement de l'enregistrement par un administrateur vaut accord pour toute la réunion : il n'y a plus de
bouton « J'accepte ». Restent : l'annonce dans le chat du salon au lancement, un avis à chaque arrivée en cours
de réunion, un bouton individuel **Ne pas m'enregistrer** (réversible), et les bots ne sont jamais écoutés.

## 4. Scénario (environ 15 minutes, 2 ou 3 personnes, toutes prévenues)

| # | Action | Ce que ça vérifie |
|---|---|---|
| 1 | Tout le monde dans un salon vocal de test, prévenu. Un administrateur lance `/poc action:démarrer l'enregistrement` : ça vaut accord pour la réunion | pont, VoiceProtocol, adaptateur, connexion depuis le PC, DAVE |
| 2 | Chacun parle **seul** environ 1 minute (une partie en français, une partie en anglais) | flux séparés, transcription FR/EN |
| 3 | Deux personnes parlent **en même temps** pendant environ 30 s | pas de mélange |
| 4 | `/poc action:état et mesures en direct` | mesures en direct |
| 5 | Une personne **quitte puis revient** dans le salon, 2 fois ; tout le monde reparle après chaque retour | transitions et époques DAVE, renouvellement des clés, récupération |
| 6 | `/poc action:test : couper le pont`, puis on continue de parler 30 s ; `/poc action:état…` | reconnexion automatique du pont, voix ininterrompue |
| 7 | Terminal 1 : `Ctrl+C`, puis relancez la même commande ; reparlez quand « connexion vocale prête » s'affiche | redémarrage du moteur, reprise automatique |
| 8 | Une personne clique **Ne pas m'enregistrer** puis parle (puis **Annuler mon refus**) | elle ne doit plus être transcrite |
| 9 | `/poc action:arrêter l'enregistrement`, puis `Ctrl+C` dans les deux terminaux | bilan écrit |

## 5. Bilan

```powershell
cd D:\developpement\projets\claude-meeting-assistant\poc-bridge ; .venv\Scripts\python.exe bilan.py
```

L'étape 7 crée un second dossier de mesures (un par lancement du moteur) : `bilan.py` lit le
plus récent, `bilan.py data\poc\<date>` lit un dossier précis. J'analyserai les deux.

Le bilan est dans `data\poc\<date>\` : `mesures.json`, `transcription.jsonl` (texte seulement) et
`bilan.md`. Les journaux sont dans `logs\poc-*.log` (tokens masqués). Aucun fichier audio n'est jamais écrit.

Après l'analyse, supprimez le dossier `data\poc\<date>\` : il contient ce que les participants ont dit.
