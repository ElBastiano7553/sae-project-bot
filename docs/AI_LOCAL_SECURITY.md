# IA locale : confidentialité et sécurité (1.20.0)

## 1. Ce qui ne quitte jamais le serveur

| Donnée | Où elle va | Garantie dans le code |
| --- | --- | --- |
| Transcriptions de réunion | moteur local (127.0.0.1) seulement | `SENSITIVE_TASKS` (routage), refus de configuration, refus dans `MeetingMinutesService.generate` |
| Comptes rendus (brouillons, validés) | base SQLite locale, salon Discord après validation | tâche `reunion` routée en local seulement |
| Questions `/ia` | local par défaut ; Claude seulement si la tâche est dans `AI_EXTERNAL_TASKS` ou `AI_PROVIDER=anthropic` | `AIRouter.for_task` |

Seul trafic sortant prévu : le téléchargement initial des poids du modèle (fait à la main, une fois).

## 2. Exposition réseau

- `AI_LOCAL_URL` refusée si l'hôte n'est pas `127.0.0.1`, `::1` ou `localhost`, ou si le schéma n'est pas
  `http` (pas de TLS sur une boucle locale), ou si l'adresse contient des identifiants. Erreur → IA désactivée,
  Samae démarre quand même.
- Client HTTP sans proxy système (`trust_env=False`).
- Ollama lié à `127.0.0.1:11434` (son défaut, écrit explicitement) ; contrôle `ss -ltnp` dans la procédure.
- Le banc d'essai refuse lui aussi tout moteur qui n'est pas local.

## 3. Permissions

| Action | Qui |
| --- | --- |
| `/ia` (toutes actions) | tout membre, quotas existants (`AI_DAILY_LIMIT`, `AI_COOLDOWN_SECONDS`, une demande à la fois) |
| Recevoir le brouillon de compte rendu | responsable de la réunion (message privé) |
| Valider, corriger, rejeter un brouillon | responsable de la réunion ou administrateur du bot (vérifié au clic, sur le serveur de la réunion) |
| Relancer un compte rendu (`MeetingMinutesService.request`) | responsable ou administrateur (pas encore de bouton) |
| `/ia action:reunion` | tout membre, mais seulement sur les comptes rendus **officiels** et **validés** ; jamais la transcription brute (réservée au responsable et aux admins) ni un brouillon |

Les décisions officielles restent créées uniquement par `/reunion` (responsable ou admin). L'IA n'a aucun
outil d'écriture : elle ne modifie aucune donnée de Samae.

## 4. Injections de consignes

Une transcription (ou une question, un historique de fil) est une **donnée non fiable**. Défenses en couches :

1. **Séparation** : données entre balises (`<transcription>`, `<historique>`, `<sources>`), consignes système
   qui disent explicitement de ne jamais suivre une consigne trouvée dedans ; `<`/`>` neutralisés dans les
   tours de parole et les noms (impossible de fermer la balise).
2. **Sortie contrainte** : JSON par schéma, relu et validé par le code (types, longueurs, nombre d'éléments).
3. **Vérification indépendante du modèle** : citation retrouvée mot pour mot et horodatage cohérent, sinon rejet.
4. **Filtre d'injection** : une citation ou un texte qui ressemble à une consigne adressée à l'IA est rejeté et
   **signalé** dans le brouillon (« passage ressemblant à une consigne… ignoré »).
5. **Plafond de conséquence** : même une injection qui passerait ne peut produire qu'une ligne « à confirmer »
   dans un **brouillon** relu par un humain ; jamais une décision officielle, jamais une publication directe.
6. Rendu Markdown échappé et `@` neutralisés ; `allowed_mentions` désactivées partout.

## 5. Journaux et données conservées

- Journaux : identifiants, états, durées, tokens, types d'erreur. **Jamais** de transcription, question,
  réponse ni historique (testé : `test_logs_never_contain_prompt_or_answer`).
- `ai_jobs.error` : messages techniques courts (300 caractères), sans contenu.
- `ai_requests` : comme avant (qui, quelle commande, modèle, tokens), purgé selon `HISTORY_RETENTION_DAYS`.
- `ai_conversations` : 10 derniers messages lus, tout effacé après `AI_CONVERSATION_DAYS` jours d'inactivité.
- `ai_meeting_minutes` : brouillon d'origine conservé à côté de la version corrigée (jeu d'évaluation futur).
- Durée de conservation des transcriptions brutes après validation : **décision d'équipe en attente** (l'étude
  propose 30 jours) ; rien n'est supprimé automatiquement aujourd'hui (suppression manuelle par un admin).
- `mask_secrets` s'applique aussi aux demandes envoyées au modèle local.

## 6. Risques restants

Voir [AI_LOCAL_IMPLEMENTATION.md § Risques](AI_LOCAL_IMPLEMENTATION.md#risques-encore-présents).
