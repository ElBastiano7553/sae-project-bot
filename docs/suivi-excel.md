# Suivi du projet : le classeur « GAME DESIGN DATABASE — LUNASTEH » dans Samae (1.14.0)

## État au 21/12/2026

Le vrai Google Sheet « GAME DESIGN DATABASE — LUNASTEH » est partagé en lecture par lien, configuré
(`TRACKER_GOOGLE_SHEET`) et **importé le 21/12/2026** : 108 lignes (FEATURES 12, IDEAS 5, DECISIONS 6, GAMEPLAY 6,
ART_DIRECTION 3, OPEN_QUESTIONS 18, CHANGELOG 24, DASHBOARD 34), sauvegarde de la base faite juste avant.
L'import depuis Discord par le Google Sheet échouait jusqu'à la 1.23.0 (« Classeur illisible (BadZipFile) » :
fichier lu tronqué) ; l'import du 21/12 a été fait avec le même code d'import, à partir d'une copie téléchargée.

## Synchronisation automatique (1.24.0)

Avec `TRACKER_GOOGLE_SHEET` configuré, Samae vérifie le Google Sheet toutes les `TRACKER_SYNC_MINUTES` (10 par
défaut ; `0` la désactive). Le Google Sheet reste la source de vérité ; la copie locale accélère les réponses.

- **Détection** : l'export .xlsx complet est téléchargé et lu ; l'**empreinte SHA-256 de son contenu** (lignes,
  en-têtes, formules, listes de statuts) est comparée à celle de la dernière version importée. Identique : rien
  n'est réimporté ni recalculé (le résultat « inchangé » est noté). L'empreinte du fichier lui-même ne sert pas :
  Google produit un fichier différent à chaque export (constaté le 21/12/2026).
- **Changement** : le fichier est lu hors de la boucle Discord, puis importé dans une transaction par le même code
  que `/suivi action:importer` (sauvegarde de la base avant, jamais de suppression, lignes modifiées par Samae
  gardées). Le Context Manager lit aussitôt les nouvelles lignes.
- **Erreurs** : réseau, Google indisponible, fichier tronqué ou illisible : refusés **avant** toute écriture, la
  dernière copie valide reste utilisée. Après un échec, l'attente double (10, 20, 40 min…, au plus 1 h) et revient
  à 10 min dès qu'une vérification réussit. Une seule synchronisation à la fois (verrou).
- **Fraîcheur** : sans vérification réussie depuis plus d'une heure, les réponses dans les fils de conversation
  préviennent que les informations ne sont peut-être pas à jour. Le journal note la version des données utilisée
  à chaque sélection du Context Manager (`Context Manager : suivi version …, synchronisé le …`).
- **Propositions validées pas encore dans le Sheet** (conversation, [conversation.md](conversation.md)) : leurs
  lignes gardent la version Samae ; une fois reportées à la main dans le Sheet, elles sont reconnues.
- **État** : `/suivi action:google` (admins) vérifie tout de suite et affiche la dernière vérification réussie,
  le dernier import, l'empreinte, le nombre de lignes, les échecs et l'accès (lecture seule).

## Écrire dans le Google Sheet

Samae **lit** le Google Sheet (export public) et ne peut rien y écrire. Les modifications du 21/12/2026 (DEC-002 à
DEC-006, FEAT-012, Q-015 à Q-018, GP-002, Q-008, CHANGELOG) ont été faites par Claude avec le compte Google du chef
de projet, et tracées dans l'onglet CHANGELOG.

Pour que Samae écrive lui-même (par exemple appliquer une proposition validée), il faudrait :

1. un projet Google Cloud avec l'API Google Sheets activée (gratuit) ;
2. un **compte de service** et sa clé JSON, déposée sur le serveur seulement (jamais dans Git), chemin dans `.env` ;
3. partager le Google Sheet en **éditeur** avec l'adresse du compte de service ;
4. du code d'écriture (bibliothèque Google ou API REST) : prévu en 1.25.0 ; la 1.24.0 prépare les propositions
   validées (`ai_proposals`, `sheet_write = non_ecrite`) que ce code écrira.

Tant que ce n'est pas fait, le chemin validé reste : proposition dans Samae, validation par un administrateur,
puis report dans le Google Sheet par un humain (ou par Claude à sa demande).

## État au 27/11/2026

Le classeur **n'était pas accessible** depuis l'environnement de travail (ni pièce jointe, ni fichier
du projet, ni PC joignable). Rien n'a donc été inventé à sa place : le système est construit pour
**découvrir lui-même** la structure du vrai classeur (onglets, ligne d'en-tête, colonnes, formules,
identifiants, statuts, listes déroulantes) et il a été testé sur un classeur de **test** de même
forme (`tests/tracker_fixture.py`, clairement marqué comme tel).

Pour aller plus loin, il faut l'une de ces deux actions (voir « Mise en route ») :

1. lancer `python -m src.tracker.inspect "GAME DESIGN DATABASE — LUNASTEH.xlsx"` sur le PC, qui
   produit l'analyse complète **sans modifier le fichier** ;
2. ou importer le fichier dans Discord avec `/suivi action:importer` (aperçu avant toute écriture).

## Choix de l'architecture : une seule source de vérité

| Option | Avantages | Problèmes | Verdict |
|---|---|---|---|
| **Excel direct** (le bot écrit dans le .xlsx) | rien à importer | fichier verrouillé quand il est ouvert dans Excel ; conflits si quelqu'un l'édite en même temps ; openpyxl perd graphiques et images à l'enregistrement ; risque d'écraser l'original | écarté |
| **Synchronisation bidirectionnelle** | chacun garde son outil | deux sources de vérité, conflits impossibles à trancher automatiquement, risque de perte | écarté |
| **Base centralisée (SQLite de Samae) + import/export** | une seule source de vérité, transactions, historique, sauvegardes déjà en place, validation humaine possible | il faut importer une fois, puis exporter pour avoir un .xlsx à jour | **retenu** |

Après l'import, **la base de Samae fait référence**. Le classeur n'est jamais modifié : on obtient un
.xlsx à jour par `/suivi action:exporter`, qui écrit une **nouvelle copie** à partir de l'original.

## Ce que fait chaque étape

- **Analyse** (`src/tracker/workbook.py`, `inspect_workbook`) : pour chaque onglet, ligne d'en-tête
  (la plus remplie des 15 premières lignes), colonnes, nombre de valeurs, colonnes à formule (avec un
  exemple), colonne d'identifiant (« ID », « Réf », « Code »…), de titre, de statut, valeurs de statut
  observées et **listes déroulantes** (validation de données), motif des identifiants (« F-### »),
  doublons, références entre onglets (le DASHBOARD qui cite FEATURES…), plages fusionnées, tableaux,
  graphiques et images.
- **Import** (`/suivi action:importer`, administrateurs) : aperçu (lignes nouvelles, modifiées, identiques,
  absentes du fichier, gardées), **sauvegarde de la base** (`backups/suivi/`), copie de l'original
  dans `data/tracker/originals/<empreinte>.xlsx` (jamais réécrite), puis écriture. **Rien n'est
  supprimé** : une ligne absente du nouveau fichier reste dans Samae. Une ligne modifiée par Samae
  depuis le dernier import **garde la version de Samae** (la base fait référence).
- **Formules** : pour les colonnes calculées, Samae lit le résultat mis en cache par Excel et ne les
  modifie **jamais** (une proposition sur une colonne à formule est refusée).
- **Consultation** (tout membre) : `/suivi action:progression`, `chercher`, `fonctionnalites` (restantes par
  défaut), `decisions`, `idees`, `questions`, `voir`.
- **Modifications** :
  - ajout dans **IDEAS** ou **OPEN_QUESTIONS** : direct (peu risqué), historisé ;
  - tout le reste (statut d'une ligne, ajout d'une décision, d'une fonctionnalité…) : **proposition
    en attente** ; un administrateur l'applique avec `/suivi action:valider` (bouton de confirmation,
    sauvegarde avant) ou la refuse ;
  - une **décision officielle n'est jamais ajoutée ou modifiée sans validation humaine**, même
    proposée par un administrateur ; seule exception, une décision de débat déjà confirmée par un
    administrateur (`/debat action:confirmer`) est enregistrée comme validée ;
  - un statut doit appartenir à la liste déroulante de la colonne (ou aux valeurs déjà présentes) ;
  - si la ligne a changé entre la proposition et la validation, la validation est refusée.
- **Identifiants** : une nouvelle ligne reçoit l'identifiant suivant selon le motif détecté
  (« F-003 » → « F-004 ») ; sans motif, « SAMAE-1 », « SAMAE-2 »…
- **Historique** : chaque proposition (auteur, date, valeur avant, valeur après, validateur) est
  conservée (`/suivi action:historique`) ; l'export ajoute ces modifications au **CHANGELOG** de la copie.
- **Export** (`/suivi action:exporter`, administrateurs) : nouvelle copie `data/tracker/exports/…-samae-<date>.xlsx`
  envoyée dans Discord. Seules les cellules de données modifiées ou ajoutées sont écrites ; les
  cellules à formule restent intactes ; les formules des nouvelles lignes sont recopiées de la ligne du
  dessus avec des références décalées ; Excel recalcule tout à l'ouverture (DASHBOARD compris).

### Limite connue

openpyxl ne recopie pas les **graphiques, images et tableaux croisés dynamiques** dans une copie.
L'analyse et l'export le signalent. L'original n'étant jamais modifié, il reste la référence visuelle
du DASHBOARD ; les formules du DASHBOARD, elles, sont conservées dans l'export.

## Mise en route (Romain)

1. Sur le PC (PowerShell, dans le dossier du dépôt, environnement virtuel activé) :
   `pip install -r requirements.txt` puis
   `python -m src.tracker.inspect "C:\chemin\GAME DESIGN DATABASE — LUNASTEH.xlsx" --markdown analyse.md`.
   Le rapport `analyse.md` montre ce que Samae a compris de chaque onglet. Il ne contient que la
   structure et quelques valeurs de statut, pas les lignes.
2. Si une colonne n'est pas reconnue (identifiant, titre ou statut), le plus simple est de renommer
   son en-tête dans Excel (« ID », « Titre », « Statut ») ; sinon, signalez-la pour ajuster les
   synonymes dans `src/tracker/workbook.py`.
3. Après le déploiement de la 1.14.0 : `/suivi action:importer` avec le fichier en pièce jointe, vérifier
   l'aperçu, confirmer. Puis `/suivi action:progression` et `/samae demande:Quelles fonctionnalités restent à développer ?`.

## Fichiers et sécurité

- Taille maximale : 10 Mio. Le fichier est lu en mémoire ; aucune macro n'est exécutée (openpyxl ne
  les exécute jamais).
- Dossiers : `data/tracker/originals/`, `data/tracker/exports/` (non suivis par Git), sauvegardes dans
  `<BACKUP_DIR>/suivi/` (30 gardées). Couverts par `ReadWritePaths` du service systemd.
- Tables : `tracker_imports`, `tracker_rows` (une ligne Excel = un JSON « en-tête → valeur »),
  `tracker_changes` (propositions et historique).

## Copie locale du classeur (1.15.0, Samae local)

Avec `TRACKER_WORKBOOK_PATH`, Samae travaille directement sur la copie du classeur présente sur la
machine, sans Internet :

- `/suivi action:importer` sans pièce jointe lit cette copie ;
- `/suivi action:verifier` la vérifie ;
- `/suivi action:enregistrer` (admins, aperçu puis confirmation) écrit dedans les modifications **validées**
  (statuts proposés par la synchronisation, lignes ajoutées avec `/suivi action:ajouter`…) et complète le CHANGELOG ;
- hors ligne, sans Discord : `python -m src.tracker.feat liste | voir FEAT-002 | ajouter … | statut FEAT-002 "EN COURS" | modifier …`.

Cette règle remplace « le classeur n'est jamais modifié » pour la copie locale, à la demande de Romain
(28/11/2026). Le Google Sheet, lui, n'est jamais modifié. Garanties de l'écriture :

| Risque | Protection |
|---|---|
| Perdre le graphique du DASHBOARD, les formules, la mise en forme | Seules les cellules concernées sont réécrites dans le XML de leur onglet ; tout le reste du fichier est recopié octet pour octet (`src/tracker/xlsx_patch.py`) ; une cellule à formule n'est jamais remplacée |
| Fichier absent (disque, dossier synchronisé indisponible) | Message avec le chemin attendu, rien n'est écrit |
| Fichier ouvert dans Excel ou LibreOffice | Fichier verrou `~$…` ou `.~lock.…#` détecté, ou écriture refusée par le système : rien n'est écrit, « fermez-le puis réessayez » |
| Fichier en cours d'enregistrement ou de téléchargement (iCloud, OneDrive) | Contenu incomplet reconnu : traité comme verrouillé |
| Modifié en même temps par quelqu'un d'autre | L'écriture vérifie l'empreinte du fichier lu au départ ; s'il a changé, rien n'est écrit et il faut réimporter (les modifications validées dans Samae sont gardées) |
| Coupure pendant l'écriture | Fichier temporaire dans le même dossier, vérifié, puis substitué d'un coup : l'ancien reste intact |
| Erreur humaine | Sauvegarde horodatée de la version remplacée (30 gardées), dans `<BACKUP_DIR>/suivi/classeur/` (ou `.samae-sauvegardes/` à côté du fichier pour la ligne de commande) |

Après une écriture, les compteurs du DASHBOARD gardent leurs anciennes valeurs jusqu'à la prochaine
ouverture dans Excel ou LibreOffice (recalcul demandé à l'ouverture) ; `/suivi action:verifier` le signale en
simple information.

## Vérification du classeur (1.15.0)

`/suivi action:verifier` (tout le monde, réponse privée) et `python -m src.tracker.verify` contrôlent la
**cohérence** du classeur, sans rien modifier. Le classeur vérifié est, dans l'ordre :

1. le fichier .xlsx joint à la commande ;
2. sinon le Google Sheet indiqué dans `TRACKER_GOOGLE_SHEET` (.env) ;
3. sinon la copie du dernier classeur importé avec `/suivi action:importer`.

### Lire le Google Sheet sans clé d'API

Le Google Sheet doit être partagé en lecture : « Partager » → « Accès général » → « Tous les
utilisateurs disposant du lien » (Lecteur). Samae télécharge alors la copie .xlsx que Google propose
(`https://docs.google.com/spreadsheets/d/<identifiant>/export?format=xlsx`) : aucune clé, aucun compte,
aucun droit d'écriture. Seules les adresses `docs.google.com` sont acceptées. Un classeur privé donne
un message qui explique comment le partager.

### Ce qui est contrôlé

| Code | Gravité | Contrôle |
|---|---|---|
| `onglet`, `entete`, `colonne` | erreur / avertissement | Les 9 onglets, la ligne d'en-tête (ligne 2) et les colonnes attendues. |
| `id-manquant`, `id-double`, `id-format`, `id-trou` | erreur / information | Identifiants présents, uniques, sur le modèle `FEAT-001`, `IDEA-001`, `DEC-001`, `GP-001`, `ART-001`, `Q-001` ; numérotation continue. |
| `liste` | erreur / avertissement | Statuts, catégories, priorités, domaines, types et états conformes aux listes déroulantes. Une variante (« Proposé » au lieu de « PROPOSÉ ») est signalée : les compteurs du DASHBOARD l'ignorent. |
| `obligatoire` | avertissement | Nom, catégorie, statut, date d'ajout… remplis. |
| `date-format`, `date-future`, `date-ordre` | erreur / avertissement | Dates JJ/MM/AAAA, pas dans le futur, validation après l'ajout. |
| `renvoi` | avertissement (erreur dans « Remplace », « Décision liée », « Fonctionnalités concernées ») | Tout identifiant cité existe, plages comprises (« FEAT-001 à FEAT-008 »). |
| `decision-absente` | avertissement | Un élément VALIDÉ, EN COURS ou TERMINÉ est cité par une décision ACTIVE du registre DECISIONS. |
| `decision-remplacee`, `question-reponse` | avertissement | Décision REMPLACÉE avec sa remplaçante ; question RÉSOLUE avec sa réponse. |
| `dashboard` | avertissement | Chaque compteur et la répartition par catégorie sont recalculés à partir des onglets. |
| `changelog-absent`, `changelog-ordre` | avertissement / information | Chaque élément apparaît dans le CHANGELOG ; historique chronologique. |

Les listes de référence sont celles du Google Sheet de l'équipe (lues le 28/11/2026) ; elles sont dans
`src/tracker/checks.py`. Code de sortie de la ligne de commande : 0 sans erreur, 1 avec des erreurs,
2 si le classeur est illisible.

```powershell
python -m src.tracker.verify --google "https://docs.google.com/spreadsheets/d/<identifiant>/edit" --markdown verification.md
```
