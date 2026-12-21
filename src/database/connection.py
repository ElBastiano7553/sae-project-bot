"""Connexion SQLite et migrations du schéma.

Le schéma est versionné avec ``PRAGMA user_version`` : chaque entrée de
``MIGRATIONS`` est appliquée une seule fois, dans l'ordre. Pour faire évoluer
la base (par exemple en V2 pour les événements GitLab déjà traités), on ajoute
une nouvelle migration à la fin de la liste, sans modifier les précédentes.

SQLite est utilisé de façon synchrone : les requêtes du bot sont minuscules
(quelques lignes) et durent bien moins d'une milliseconde, ce qui ne bloque
pas la boucle asynchrone de Discord de façon perceptible.

Avant toute migration d'une base existante, une sauvegarde vérifiée est créée
(``data/backups/sae_bot-…-avantvN.sqlite3``) ; si elle échoue, la migration n'a
pas lieu et le bot ne démarre pas, plutôt que de modifier la base sans filet.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # Version 1 : messages permanents, associations de salons, état clé/valeur.
    """
    CREATE TABLE managed_messages (
        key          TEXT PRIMARY KEY,
        channel_id   INTEGER NOT NULL,
        message_id   INTEGER NOT NULL,
        content_hash TEXT    NOT NULL,
        updated_at   TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE channel_bindings (
        key        TEXT PRIMARY KEY,
        channel_id INTEGER NOT NULL,
        updated_at TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE kv_store (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # Version 2 : événements GitLab déjà reçus (évite les notifications en double).
    """
    CREATE TABLE gitlab_events (
        event_key   TEXT PRIMARY KEY,
        event_type  TEXT NOT NULL,
        status      TEXT NOT NULL DEFAULT 'queued',
        received_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX gitlab_events_received_at ON gitlab_events (received_at);
    """,
    # Version 3 : contenu de la notification, pour la renvoyer après un arrêt du bot.
    """
    ALTER TABLE gitlab_events ADD COLUMN notification TEXT;
    """,
    # Version 4 : suivi de l'état des messages permanents, résumé consultable des événements
    # GitLab (avec empreinte anti-doublon) et journal des actions d'administration.
    # Uniquement des ajouts : aucune donnée existante n'est modifiée ni supprimée.
    """
    ALTER TABLE managed_messages ADD COLUMN last_action TEXT;
    ALTER TABLE managed_messages ADD COLUMN last_error TEXT;
    ALTER TABLE managed_messages ADD COLUMN last_checked_at TEXT;

    ALTER TABLE gitlab_events ADD COLUMN dedup_key TEXT;
    ALTER TABLE gitlab_events ADD COLUMN action TEXT;
    ALTER TABLE gitlab_events ADD COLUMN ref TEXT;
    ALTER TABLE gitlab_events ADD COLUMN title TEXT;
    ALTER TABLE gitlab_events ADD COLUMN url TEXT;
    ALTER TABLE gitlab_events ADD COLUMN author TEXT;
    ALTER TABLE gitlab_events ADD COLUMN occurred_at TEXT;
    CREATE UNIQUE INDEX gitlab_events_dedup ON gitlab_events (dedup_key) WHERE dedup_key IS NOT NULL;
    CREATE INDEX gitlab_events_type_received ON gitlab_events (event_type, received_at);
    -- Les événements déjà reçus en V2 gardent leur titre et leur lien dans l'historique.
    UPDATE gitlab_events
       SET title = json_extract(notification, '$.title'), url = json_extract(notification, '$.url')
     WHERE notification IS NOT NULL AND json_valid(notification);

    CREATE TABLE admin_actions (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        at        TEXT    NOT NULL DEFAULT (datetime('now')),
        user_id   INTEGER NOT NULL,
        user_name TEXT    NOT NULL,
        action    TEXT    NOT NULL,
        target    TEXT    NOT NULL DEFAULT '',
        outcome   TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX admin_actions_at ON admin_actions (at);
    """,
    # Version 5 : historique exploitable pour les statistiques (lot 2). Tous les événements
    # authentifiés utiles sont conservés, même ceux qui ne sont pas notifiés (statut « recorded »).
    # Uniquement des ajouts ; les lignes existantes reçoivent une date d'événement calculée.
    """
    ALTER TABLE gitlab_events ADD COLUMN source TEXT NOT NULL DEFAULT 'webhook';
    ALTER TABLE gitlab_events ADD COLUMN event_at TEXT;
    ALTER TABLE gitlab_events ADD COLUMN user_id INTEGER;
    ALTER TABLE gitlab_events ADD COLUMN subject_id INTEGER;
    ALTER TABLE gitlab_events ADD COLUMN subject_author_id INTEGER;
    ALTER TABLE gitlab_events ADD COLUMN commit_count INTEGER;
    ALTER TABLE gitlab_events ADD COLUMN environment TEXT;
    UPDATE gitlab_events SET event_at = COALESCE(datetime(occurred_at), received_at);
    CREATE INDEX gitlab_events_type_event_at ON gitlab_events (event_type, event_at);
    CREATE INDEX gitlab_events_user ON gitlab_events (user_id, event_at);

    CREATE TABLE gitlab_users (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        username   TEXT,
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE bot_errors (
        fingerprint TEXT PRIMARY KEY,
        source      TEXT NOT NULL,
        message     TEXT NOT NULL,
        first_at    TEXT NOT NULL DEFAULT (datetime('now')),
        last_at     TEXT NOT NULL DEFAULT (datetime('now')),
        count       INTEGER NOT NULL DEFAULT 1,
        alerted_at  TEXT
    );
    CREATE INDEX bot_errors_last_at ON bot_errors (last_at);
    """,
    # v6 (lot 3) : journal des demandes à l'IA (quotas, suivi des coûts, journal IA du SAE).
    # Le texte des questions et des réponses n'est pas conservé.
    """
    CREATE TABLE ai_requests (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        at            TEXT NOT NULL DEFAULT (datetime('now')),
        user_id       INTEGER NOT NULL,
        command       TEXT NOT NULL,
        model         TEXT,
        input_tokens  INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        status        TEXT NOT NULL
    );
    CREATE INDEX ai_requests_at ON ai_requests (at);
    CREATE INDEX ai_requests_user ON ai_requests (user_id, at);
    """,
    # v7 (Samae 2.0, lot 1) : réunions, participants, ordre du jour, décisions, réserves,
    # actions et historique. Uniquement des créations de tables : rien d'existant n'est modifié.
    # ``revision`` augmente à chaque modification : un bouton d'un panneau périmé est refusé.
    """
    CREATE TABLE meetings (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        title              TEXT    NOT NULL,
        description        TEXT    NOT NULL DEFAULT '',
        objectives         TEXT    NOT NULL DEFAULT '',
        leader_id          INTEGER NOT NULL,
        leader_name        TEXT    NOT NULL,
        status             TEXT    NOT NULL DEFAULT 'planned'
                                   CHECK (status IN ('planned', 'running', 'finished', 'cancelled')),
        planned_minutes    INTEGER,
        channel_id         INTEGER,
        panel_message_id   INTEGER,
        report             TEXT,
        report_channel_id  INTEGER,
        report_message_ids TEXT,
        revision           INTEGER NOT NULL DEFAULT 0,
        created_by         INTEGER NOT NULL,
        created_at         TEXT    NOT NULL DEFAULT (datetime('now')),
        started_at         TEXT,
        ended_at           TEXT,
        updated_at         TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX meetings_status ON meetings (status, id);
    CREATE INDEX meetings_channel ON meetings (channel_id, status);

    CREATE TABLE meeting_participants (
        meeting_id INTEGER NOT NULL REFERENCES meetings (id),
        user_id    INTEGER NOT NULL,
        user_name  TEXT    NOT NULL,
        joined_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (meeting_id, user_id)
    );
    CREATE INDEX meeting_participants_user ON meeting_participants (user_id);

    CREATE TABLE meeting_steps (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id INTEGER NOT NULL REFERENCES meetings (id),
        position   INTEGER NOT NULL,
        title      TEXT    NOT NULL,
        status     TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'current', 'done')),
        added_by   INTEGER NOT NULL,
        created_at TEXT    NOT NULL DEFAULT (datetime('now')),
        started_at TEXT,
        done_at    TEXT,
        UNIQUE (meeting_id, position)
    );
    -- Au plus une étape en cours par réunion, garanti par la base elle-même.
    CREATE UNIQUE INDEX meeting_steps_current ON meeting_steps (meeting_id) WHERE status = 'current';

    CREATE TABLE meeting_notes (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id    INTEGER NOT NULL REFERENCES meetings (id),
        kind          TEXT    NOT NULL CHECK (kind IN ('decision', 'reserve', 'disagreement')),
        content       TEXT    NOT NULL,
        rationale     TEXT,
        step_position INTEGER,
        author_id     INTEGER NOT NULL,
        author_name   TEXT    NOT NULL,
        created_at    TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX meeting_notes_meeting ON meeting_notes (meeting_id, id);

    CREATE TABLE meeting_actions (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id    INTEGER NOT NULL REFERENCES meetings (id),
        description   TEXT    NOT NULL,
        assignee_id   INTEGER NOT NULL,
        assignee_name TEXT    NOT NULL,
        due_date      TEXT,
        status        TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
        created_by    INTEGER NOT NULL,
        created_at    TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX meeting_actions_meeting ON meeting_actions (meeting_id, id);
    CREATE INDEX meeting_actions_assignee ON meeting_actions (assignee_id, status);

    CREATE TABLE meeting_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id INTEGER NOT NULL REFERENCES meetings (id),
        at         TEXT    NOT NULL DEFAULT (datetime('now')),
        user_id    INTEGER NOT NULL,
        user_name  TEXT    NOT NULL,
        action     TEXT    NOT NULL,
        detail     TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX meeting_log_meeting ON meeting_log (meeting_id, id);
    """,
    # v8 : livraisons des webhooks GitHub (dépôt du jeu). Table séparée de gitlab_events :
    # /activite vue:Stats, /activite vue:Contributions, /activite vue:Résumé et le tableau de bord ne lisent que des données GitLab.
    # Uniquement une création de table : rien d'existant n'est modifié.
    """
    CREATE TABLE github_deliveries (
        delivery_key TEXT PRIMARY KEY,  -- « <événement>:<X-GitHub-Delivery> »
        event_type   TEXT NOT NULL,
        status       TEXT NOT NULL,
        dedup_key    TEXT,              -- empreinte du fait GitHub (même fait livré deux fois)
        notification TEXT,              -- JSON, pour renvoyer après un redémarrage
        title        TEXT,
        url          TEXT,
        received_at  TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE UNIQUE INDEX github_deliveries_dedup ON github_deliveries (dedup_key) WHERE dedup_key IS NOT NULL;
    CREATE INDEX github_deliveries_received_at ON github_deliveries (received_at);
    """,
    # v9 : projets suivis (multi-projets, étape B1). Chaque projet appartient à UN serveur Discord
    # (guild_id) et à un fournisseur (github ou gitlab). Aucun token ni secret n'est stocké ici.
    # Les projets configurés dans .env (« historiques ») ne sont pas copiés : ils restent lus du .env.
    # Uniquement des créations de tables : rien d'existant n'est modifié.
    """
    CREATE TABLE projects (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id     INTEGER NOT NULL,
        provider     TEXT    NOT NULL CHECK (provider IN ('github', 'gitlab')),
        external_id  TEXT    NOT NULL,             -- « owner/depot » (GitHub) ou numéro du projet (GitLab)
        instance_url TEXT    NOT NULL DEFAULT '',  -- adresse de l'instance GitLab ; vide pour GitHub
        name         TEXT    NOT NULL,
        status       TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
        created_by   INTEGER NOT NULL,
        created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
        updated_at   TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    -- Un même dépôt ne peut être suivi qu'une fois par serveur (mais par plusieurs serveurs).
    CREATE UNIQUE INDEX projects_unique ON projects (guild_id, provider, instance_url, external_id);
    CREATE INDEX projects_lookup ON projects (provider, instance_url, external_id);

    CREATE TABLE project_routes (
        project_id INTEGER NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        category   TEXT    NOT NULL CHECK (category IN ('code', 'revues', 'tickets', 'ci', 'versions', 'deploiements')),
        channel_id INTEGER NOT NULL,
        filters    TEXT    NOT NULL DEFAULT '{}',  -- JSON : branches suivies, actions notifiées…
        updated_at TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (project_id, category)
    );
    """,
    # v10 : réception commune des événements des projets enregistrés (multi-projets, étape B3).
    # provider_links : ce qui relie un projet à son fournisseur, sans aucun token ni secret en clair
    # (GitHub : numéro d'installation de l'App ; GitLab : identifiant public du webhook et empreinte
    # SHA-256 de son secret). Ces liens seront créés par les étapes B4 et B5 : sans lien, un projet
    # ne reçoit rien. project_deliveries : anti-doublons et file d'envoi, par projet.
    # Uniquement des créations de tables : rien d'existant n'est modifié.
    """
    CREATE TABLE provider_links (
        project_id      INTEGER PRIMARY KEY REFERENCES projects (id) ON DELETE CASCADE,
        provider        TEXT    NOT NULL CHECK (provider IN ('github', 'gitlab')),
        installation_id INTEGER,   -- GitHub : installation de la GitHub App
        hook_id         TEXT UNIQUE,  -- GitLab : identifiant public du webhook (/gitlab/webhook/<hook_id>)
        secret_hash     TEXT,      -- GitLab : SHA-256 hexadécimal du secret du webhook, jamais le secret
        created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        CHECK (
            (provider = 'github' AND installation_id IS NOT NULL AND hook_id IS NULL AND secret_hash IS NULL)
            OR (provider = 'gitlab' AND installation_id IS NULL AND hook_id IS NOT NULL AND length(secret_hash) = 64)
        )
    );
    CREATE INDEX provider_links_installation ON provider_links (installation_id) WHERE installation_id IS NOT NULL;

    CREATE TABLE project_deliveries (
        project_id   INTEGER NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        guild_id     INTEGER NOT NULL,  -- serveur du projet : le salon est revérifié dans CE serveur avant l'envoi
        delivery_key TEXT    NOT NULL,  -- « <fournisseur>:<événement>:<identifiant de livraison> »
        dedup_key    TEXT,              -- empreinte du fait (même fait livré sous un autre identifiant)
        category     TEXT    NOT NULL,
        channel_id   INTEGER,
        status       TEXT    NOT NULL,
        notification TEXT,              -- JSON, pour renvoyer après un redémarrage
        received_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        updated_at   TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (project_id, delivery_key)
    );
    CREATE UNIQUE INDEX project_deliveries_dedup ON project_deliveries (project_id, dedup_key) WHERE dedup_key IS NOT NULL;
    CREATE INDEX project_deliveries_received_at ON project_deliveries (received_at);
    """,
    # v11 : connexion des projets GitHub par la GitHub App (multi-projets, étape B4).
    # github_setup_states : liens d'installation et d'autorisation en attente, à usage unique et
    # limités dans le temps ; seule l'empreinte SHA-256 du jeton est gardée, et la ligne est
    # supprimée dès son utilisation (réussie ou non) ou son expiration. github_installations : installations
    # dont l'accès a été vérifié auprès de GitHub pour CE serveur Discord, avec la liste des dépôts
    # lue à ce moment-là. Aucun token GitHub n'est enregistré. Uniquement des créations de tables.
    """
    CREATE TABLE github_setup_states (
        token_hash      TEXT    PRIMARY KEY CHECK (length(token_hash) = 64),
        step            TEXT    NOT NULL CHECK (step IN ('install', 'oauth')),
        guild_id        INTEGER NOT NULL,
        user_id         INTEGER NOT NULL,
        installation_id INTEGER,  -- étape « oauth » : installation à vérifier
        expires_at      TEXT    NOT NULL,
        CHECK ((step = 'install' AND installation_id IS NULL) OR (step = 'oauth' AND installation_id IS NOT NULL))
    );
    CREATE INDEX github_setup_states_expires_at ON github_setup_states (expires_at);

    CREATE TABLE github_installations (
        guild_id        INTEGER NOT NULL,
        installation_id INTEGER NOT NULL CHECK (installation_id > 0),
        account         TEXT    NOT NULL,  -- compte GitHub où l'App est installée
        repositories    TEXT    NOT NULL,  -- JSON : dépôts « propriétaire/depot » que la personne administre, lus à la vérification
        authorized_by   INTEGER NOT NULL,  -- administrateur Discord qui a lancé la connexion
        authorized_at   TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (guild_id, installation_id)
    );
    """,
    # v12 : connexion des projets GitLab par une application OAuth (multi-projets, étape B5).
    # gitlab_setup_states : liens d'autorisation en attente, à usage unique et limités dans le temps,
    # chacun lié à un serveur Discord, une personne et UN projet GitLab de ce serveur ; seule
    # l'empreinte SHA-256 du jeton est gardée, la ligne est supprimée dès son utilisation. Aucun token
    # GitLab n'est enregistré ; le secret du webhook n'est gardé que sous forme d'empreinte, dans
    # provider_links (v10). Uniquement une création de table.
    """
    CREATE TABLE gitlab_setup_states (
        token_hash TEXT    PRIMARY KEY CHECK (length(token_hash) = 64),
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        project_id INTEGER NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        expires_at TEXT    NOT NULL
    );
    CREATE INDEX gitlab_setup_states_expires_at ON gitlab_setup_states (expires_at);
    """,
    # v13 : musique (docs/music.md). music_history : titres réellement lancés, par serveur, oubliés
    # après MUSIC_HISTORY_RETENTION_DAYS ; music_favorites : favoris d'une personne DANS un serveur
    # (pas de doublon : clé « source:identifiant ») ; music_guild_settings : volume de chaque serveur.
    # Seul le nécessaire à l'affichage est gardé (aucun nom de membre : l'identifiant Discord suffit).
    # La file d'attente n'est pas enregistrée : elle repart vide après un redémarrage.
    # Uniquement des créations de tables : rien d'existant n'est modifié.
    # 1.13.0 : musique retirée. Ces tables restent (migrations figées, aucune donnée supprimée) mais ne sont plus lues.
    """
    CREATE TABLE music_history (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id     INTEGER NOT NULL,
        track_key    TEXT    NOT NULL,             -- « source:identifiant »
        uri          TEXT,                         -- lien public de la piste, s'il existe
        title        TEXT    NOT NULL,
        author       TEXT    NOT NULL DEFAULT '',
        source       TEXT    NOT NULL,
        length_ms    INTEGER NOT NULL DEFAULT 0 CHECK (length_ms >= 0),
        requested_by INTEGER NOT NULL,
        played_at    TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX music_history_guild ON music_history (guild_id, played_at);
    CREATE INDEX music_history_played_at ON music_history (played_at);

    CREATE TABLE music_favorites (
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        track_key  TEXT    NOT NULL,
        uri        TEXT    NOT NULL,               -- sans lien, une piste ne peut pas être rejouée : pas de favori
        title      TEXT    NOT NULL,
        author     TEXT    NOT NULL DEFAULT '',
        source     TEXT    NOT NULL,
        length_ms  INTEGER NOT NULL DEFAULT 0 CHECK (length_ms >= 0),
        created_at TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (guild_id, user_id, track_key)
    );

    CREATE TABLE music_guild_settings (
        guild_id   INTEGER PRIMARY KEY,
        volume     INTEGER NOT NULL CHECK (volume BETWEEN 0 AND 100),
        updated_at TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # v14 (multi-serveurs, docs/installation.md) : réglages choisis depuis Discord pour CHAQUE serveur
    # (/setup), et serveur de chaque réunion. Ajouts seulement : aucune donnée existante n'est modifiée ni
    # supprimée. Les réunions déjà créées gardent guild_id NULL jusqu'à ce que le bot connaisse son serveur
    # principal (elles lui sont alors rattachées, voir MeetingRepository.adopt_orphans) ; d'ici là, elles ne
    # sont visibles nulle part, plutôt que sur un mauvais serveur.
    # 1.13.0 : guild_settings (seul réglage : le rôle DJ de la musique) n'est plus lue ; la table reste.
    """
    CREATE TABLE guild_settings (
        guild_id         INTEGER PRIMARY KEY,
        music_dj_role_id INTEGER,
        updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
    );

    ALTER TABLE meetings ADD COLUMN guild_id INTEGER;
    CREATE INDEX meetings_guild ON meetings (guild_id, status, id);
    """,
    # v15 (1.14.0, gestionnaire de réunions et suivi du projet, docs/meeting-manager.md et docs/suivi-excel.md).
    # Uniquement des créations de tables : aucune donnée existante n'est modifiée ni supprimée.
    # * ideas : catalogue d'idées par serveur (au plus 5 idées actives par membre, vérifié dans la transaction) ;
    # * tierlists : classements S/A/B/C/D/F à votes masqués, validés par chaque votant ;
    # * debates : idées controversées, arguments, votes de départage, décision confirmée par un humain ;
    # * tracker_* : copie du classeur « GAME DESIGN DATABASE » (une ligne = une ligne Excel), propositions
    #   de modifications en attente de validation humaine et historique complet.
    """
    CREATE TABLE ideas (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id    INTEGER,
        author_id   INTEGER NOT NULL,
        author_name TEXT    NOT NULL,
        name        TEXT    NOT NULL,
        play_style  TEXT    NOT NULL DEFAULT '',
        genre       TEXT    NOT NULL DEFAULT '',
        description TEXT    NOT NULL DEFAULT '',
        status      TEXT    NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'retained', 'rejected', 'withdrawn')),
        group_id    INTEGER REFERENCES ideas (id),
        meeting_id  INTEGER REFERENCES meetings (id),
        created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        updated_at  TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX ideas_guild ON ideas (guild_id, status, id);
    CREATE INDEX ideas_author ON ideas (guild_id, author_id, status);

    CREATE TABLE idea_history (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        idea_id   INTEGER NOT NULL REFERENCES ideas (id),
        at        TEXT    NOT NULL DEFAULT (datetime('now')),
        user_id   INTEGER NOT NULL,
        user_name TEXT    NOT NULL,
        action    TEXT    NOT NULL,
        detail    TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX idea_history_idea ON idea_history (idea_id, id);

    CREATE TABLE tierlists (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id    INTEGER,
        title       TEXT    NOT NULL,
        meeting_id  INTEGER REFERENCES meetings (id),
        status      TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
        created_by  INTEGER NOT NULL,
        created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        closed_at   TEXT,
        results     TEXT
    );
    CREATE INDEX tierlists_guild ON tierlists (guild_id, status, id);

    CREATE TABLE tierlist_items (
        tierlist_id INTEGER NOT NULL REFERENCES tierlists (id),
        idea_id     INTEGER NOT NULL REFERENCES ideas (id),
        position    INTEGER NOT NULL,
        PRIMARY KEY (tierlist_id, idea_id)
    );

    CREATE TABLE tierlist_votes (
        tierlist_id INTEGER NOT NULL REFERENCES tierlists (id),
        idea_id     INTEGER NOT NULL REFERENCES ideas (id),
        voter_id    INTEGER NOT NULL,
        tier        TEXT    NOT NULL CHECK (tier IN ('S', 'A', 'B', 'C', 'D', 'F')),
        updated_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (tierlist_id, idea_id, voter_id)
    );

    CREATE TABLE tierlist_voters (
        tierlist_id  INTEGER NOT NULL REFERENCES tierlists (id),
        voter_id     INTEGER NOT NULL,
        voter_name   TEXT    NOT NULL,
        validated_at TEXT,
        PRIMARY KEY (tierlist_id, voter_id)
    );

    CREATE TABLE debates (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id             INTEGER,
        title                TEXT    NOT NULL,
        idea_id              INTEGER REFERENCES ideas (id),
        tierlist_id          INTEGER REFERENCES tierlists (id),
        meeting_id           INTEGER REFERENCES meetings (id),
        status               TEXT    NOT NULL DEFAULT 'open'
                                     CHECK (status IN ('open', 'voting', 'proposed', 'decided', 'cancelled')),
        created_by           INTEGER NOT NULL,
        created_at           TEXT    NOT NULL DEFAULT (datetime('now')),
        proposal             TEXT,
        proposal_idea_status TEXT,
        proposed_by          INTEGER,
        decision             TEXT,
        decided_by           INTEGER,
        decided_at           TEXT
    );
    CREATE INDEX debates_guild ON debates (guild_id, status, id);

    CREATE TABLE debate_entries (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        debate_id   INTEGER NOT NULL REFERENCES debates (id),
        kind        TEXT    NOT NULL CHECK (kind IN ('pour', 'contre', 'objection')),
        content     TEXT    NOT NULL,
        author_id   INTEGER NOT NULL,
        author_name TEXT    NOT NULL,
        created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX debate_entries_debate ON debate_entries (debate_id, id);

    CREATE TABLE debate_options (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        debate_id INTEGER NOT NULL REFERENCES debates (id),
        label     TEXT    NOT NULL
    );

    CREATE TABLE debate_votes (
        debate_id INTEGER NOT NULL REFERENCES debates (id),
        voter_id  INTEGER NOT NULL,
        option_id INTEGER NOT NULL REFERENCES debate_options (id),
        voted_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (debate_id, voter_id)
    );

    CREATE TABLE tracker_imports (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        source_name  TEXT    NOT NULL,
        source_hash  TEXT    NOT NULL,
        imported_by  INTEGER NOT NULL,
        imported_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        report       TEXT    NOT NULL DEFAULT '{}'
    );

    CREATE TABLE tracker_rows (
        sheet      TEXT    NOT NULL,
        row_key    TEXT    NOT NULL,
        excel_row  INTEGER,
        data       TEXT    NOT NULL,
        origin     TEXT    NOT NULL DEFAULT 'excel' CHECK (origin IN ('excel', 'samae')),
        updated_at TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (sheet, row_key)
    );

    CREATE TABLE tracker_changes (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        kind         TEXT    NOT NULL CHECK (kind IN ('add', 'update')),
        sheet        TEXT    NOT NULL,
        row_key      TEXT,
        payload      TEXT    NOT NULL,
        reason       TEXT    NOT NULL DEFAULT '',
        status       TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'rejected')),
        proposed_by  INTEGER NOT NULL,
        proposer     TEXT    NOT NULL,
        proposed_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        decided_by   INTEGER,
        decider      TEXT,
        decided_at   TEXT,
        before_data  TEXT
    );
    CREATE INDEX tracker_changes_status ON tracker_changes (status, id);
    """,
    # v16 (1.15.0, synchronisation avec le dépôt GitHub, docs/synchronisation-depot.md). Création seulement.
    # repo_sync_items : commits et pull requests lus par /suivi action:synchroniser (un par dépôt, type et référence),
    # avec les éléments du suivi qu'ils citent (FEAT-002…). Sert à /suivi action:code et à ne rien proposer deux fois.
    """
    CREATE TABLE repo_sync_items (
        repository  TEXT    NOT NULL,
        kind        TEXT    NOT NULL CHECK (kind IN ('commit', 'pull')),
        ref         TEXT    NOT NULL,
        title       TEXT    NOT NULL,
        author      TEXT    NOT NULL DEFAULT '',
        url         TEXT,
        state       TEXT    NOT NULL DEFAULT '',
        occurred_at TEXT,
        refs        TEXT    NOT NULL DEFAULT '[]',
        seen_at     TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (repository, kind, ref)
    );
    CREATE INDEX repo_sync_items_seen ON repo_sync_items (repository, seen_at);
    """,
    # v17 (1.18.0, enregistrement et transcription des réunions, docs/reunion-enregistrement.md). Création seulement.
    # * meeting_recordings : un enregistrement vocal rattaché à une réunion (lancé par un administrateur : le
    #   lancement vaut accord pour la réunion) ; aucun audio n'est jamais stocké, seulement l'état ;
    # * meeting_transcript_segments : texte transcrit sur le PC (faster-whisper), un segment par prise de parole,
    #   numéroté par le moteur (seq) pour ignorer un renvoi après une coupure du pont ;
    # * meeting_recording_optouts : personnes qui ont cliqué « Ne pas m'enregistrer » (jamais écoutées ensuite).
    """
    CREATE TABLE meeting_recordings (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id            INTEGER NOT NULL REFERENCES meetings (id),
        guild_id              INTEGER,
        voice_channel_id      INTEGER NOT NULL,
        started_by            INTEGER NOT NULL,
        started_by_name       TEXT    NOT NULL,
        status                TEXT    NOT NULL DEFAULT 'starting'
                                      CHECK (status IN ('starting', 'recording', 'stopped', 'failed', 'interrupted')),
        stop_reason           TEXT,
        started_at            TEXT    NOT NULL DEFAULT (datetime('now')),
        ended_at              TEXT,
        transcript_deleted_at TEXT,
        transcript_deleted_by INTEGER
    );
    CREATE INDEX meeting_recordings_meeting ON meeting_recordings (meeting_id);
    CREATE INDEX meeting_recordings_status ON meeting_recordings (status);
    CREATE TABLE meeting_transcript_segments (
        recording_id INTEGER NOT NULL REFERENCES meeting_recordings (id),
        seq          INTEGER NOT NULL,
        user_id      INTEGER NOT NULL,
        speaker_name TEXT    NOT NULL,
        started_at   TEXT    NOT NULL,
        duration_ms  INTEGER NOT NULL,
        language     TEXT,
        text         TEXT    NOT NULL,
        received_at  TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (recording_id, seq)
    );
    CREATE TABLE meeting_recording_optouts (
        recording_id INTEGER NOT NULL REFERENCES meeting_recordings (id),
        user_id      INTEGER NOT NULL,
        created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (recording_id, user_id)
    );
    """,
    # v18 (1.19.0, moteur vocal sur le serveur, transcription envoyée en message privé). Ajout de colonne seulement :
    # date d'envoi de la transcription en message privé (une seule fois par enregistrement, même après un redémarrage).
    """
    ALTER TABLE meeting_recordings ADD COLUMN transcript_sent_at TEXT;
    """,
    # v19 (1.20.0, IA locale, docs/AI_LOCAL_ARCHITECTURE.md). Création seulement :
    # * ai_jobs : file de tâches d'IA persistante (un calcul à la fois, reprise après redémarrage). L'index unique
    #   partiel interdit deux tâches non terminées avec la même clé (pas de doublon, même en cas de course) ;
    # * ai_meeting_minutes : comptes rendus rédigés par l'IA, à part du compte rendu officiel figé (jamais modifié) ;
    #   brouillon → validé / corrigé / rejeté par le responsable → publié ;
    # * ai_conversations / ai_conversation_messages : historique court de /ia action:discuter (un fil Discord).
    """
    CREATE TABLE ai_jobs (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        kind            TEXT    NOT NULL,
        dedup_key       TEXT    NOT NULL,
        meeting_id      INTEGER REFERENCES meetings (id),
        payload         TEXT    NOT NULL DEFAULT '{}',
        status          TEXT    NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending', 'running', 'completed', 'failed')),
        priority        INTEGER NOT NULL DEFAULT 10,
        attempts        INTEGER NOT NULL DEFAULT 0,
        max_attempts    INTEGER NOT NULL DEFAULT 3,
        progress        TEXT,
        result_ref      TEXT,
        error           TEXT,
        created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        updated_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        not_before      TEXT    NOT NULL DEFAULT (datetime('now')),
        started_at      TEXT,
        finished_at     TEXT
    );
    CREATE UNIQUE INDEX ai_jobs_active_key ON ai_jobs (dedup_key) WHERE status IN ('pending', 'running');
    CREATE INDEX ai_jobs_status ON ai_jobs (status, priority, id);
    CREATE TABLE ai_meeting_minutes (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        meeting_id      INTEGER NOT NULL REFERENCES meetings (id),
        job_id          INTEGER REFERENCES ai_jobs (id),
        status          TEXT    NOT NULL DEFAULT 'draft'
                                CHECK (status IN ('draft', 'validated', 'rejected', 'published')),
        model           TEXT,
        content_json    TEXT    NOT NULL,
        draft_markdown  TEXT    NOT NULL,
        final_markdown  TEXT,
        stats_json      TEXT    NOT NULL DEFAULT '{}',
        created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        reviewed_by     INTEGER,
        reviewed_by_name TEXT,
        reviewed_at     TEXT,
        review_note     TEXT,
        corrected       INTEGER NOT NULL DEFAULT 0,
        dm_sent_at      TEXT,
        published_at    TEXT,
        published_channel_id INTEGER,
        published_message_ids TEXT
    );
    CREATE INDEX ai_meeting_minutes_meeting ON ai_meeting_minutes (meeting_id);
    CREATE TABLE ai_conversations (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id       INTEGER NOT NULL UNIQUE,
        guild_id        INTEGER,
        user_id         INTEGER NOT NULL,
        created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        last_activity_at TEXT   NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE ai_conversation_messages (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES ai_conversations (id),
        role            TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
        content         TEXT    NOT NULL,
        created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX ai_conversation_messages_conv ON ai_conversation_messages (conversation_id, id);
    """,
    # v20 (1.21.0, compte rendu hebdomadaire du salon #comptes-rendus, docs/comptes-rendus-hebdo.md). Création seulement :
    # point de reprise par salon (dernier message lu) et journal des passages (aucun contenu de message stocké).
    """
    CREATE TABLE weekly_report_checkpoints (
        guild_id        INTEGER NOT NULL,
        channel_id      INTEGER NOT NULL,
        last_message_id INTEGER,
        last_run_at     TEXT,
        last_slot       TEXT,
        updated_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (guild_id, channel_id)
    );
    CREATE TABLE weekly_report_runs (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id        INTEGER NOT NULL,
        channel_id      INTEGER NOT NULL,
        slot            TEXT,
        trigger         TEXT    NOT NULL DEFAULT 'auto' CHECK (trigger IN ('auto', 'manual')),
        triggered_by    INTEGER,
        status          TEXT    NOT NULL DEFAULT 'running'
                                CHECK (status IN ('running', 'done', 'empty', 'failed', 'interrupted')),
        period_start    TEXT,
        period_end      TEXT,
        message_count   INTEGER NOT NULL DEFAULT 0,
        author_count    INTEGER NOT NULL DEFAULT 0,
        image_count     INTEGER NOT NULL DEFAULT 0,
        ai_status       TEXT,
        dm_status       TEXT,
        announce_message_id INTEGER,
        thread_id       INTEGER,
        error           TEXT,
        started_at      TEXT    NOT NULL DEFAULT (datetime('now')),
        finished_at     TEXT
    );
    CREATE INDEX weekly_report_runs_channel ON weekly_report_runs (guild_id, channel_id, id);
    CREATE INDEX weekly_report_runs_slot ON weekly_report_runs (slot);
    """,
    # v21 (1.23.0, profils des membres, docs/profils.md). Création seulement. L'identifiant Discord est la référence
    # (jamais le pseudonyme). Champs officiels (rôle, responsabilités, missions) : administrateurs ; champs déclarés
    # (compétences, intérêts, disponibilités) : le membre lui-même. Chaque changement garde l'ancienne valeur.
    """
    CREATE TABLE member_profiles (
        user_id          INTEGER PRIMARY KEY,
        display_name     TEXT    NOT NULL DEFAULT '',
        role             TEXT    NOT NULL DEFAULT '',
        role_status      TEXT    NOT NULL DEFAULT 'à confirmer' CHECK (role_status IN ('confirmé', 'à confirmer')),
        responsibilities TEXT    NOT NULL DEFAULT '',
        missions_current TEXT    NOT NULL DEFAULT '',
        missions_done    TEXT    NOT NULL DEFAULT '',
        skills           TEXT    NOT NULL DEFAULT '',
        interests        TEXT    NOT NULL DEFAULT '',
        availability     TEXT    NOT NULL DEFAULT '',
        visibility       TEXT    NOT NULL DEFAULT 'prive' CHECK (visibility IN ('prive', 'equipe')),
        created_at       TEXT    NOT NULL DEFAULT (datetime('now')),
        updated_at       TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE member_profile_history (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL,
        field           TEXT    NOT NULL,
        old_value       TEXT,
        new_value       TEXT,
        changed_by      INTEGER NOT NULL,
        changed_by_name TEXT    NOT NULL DEFAULT '',
        changed_at      TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX member_profile_history_user ON member_profile_history (user_id, id);
    """,
    # v22 (1.24.0, conversation continue dans un fil et propositions de modification du suivi, docs/conversation.md).
    # Création seulement. ai_thread_messages : chaque message d'un fil n'est traité qu'une fois (clé = id Discord).
    # ai_conversation_state : résumé et faits notés d'une conversation longue. ai_proposals : propositions préparées
    # par l'IA (lot de modifications du suivi), validées ou refusées par un administrateur ; jamais supprimées.
    """
    CREATE TABLE ai_thread_messages (
        message_id      INTEGER PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES ai_conversations (id),
        author_id       INTEGER NOT NULL,
        status          TEXT    NOT NULL DEFAULT 'en_cours' CHECK (status IN ('en_cours', 'repondu', 'erreur', 'ignore')),
        received_at     TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE ai_conversation_state (
        conversation_id  INTEGER PRIMARY KEY REFERENCES ai_conversations (id),
        summary          TEXT    NOT NULL DEFAULT '',
        notes            TEXT    NOT NULL DEFAULT '',
        summarized_upto  INTEGER NOT NULL DEFAULT 0,
        updated_at       TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE ai_proposals (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id          INTEGER,
        thread_id         INTEGER NOT NULL,
        source_message_id INTEGER NOT NULL,
        informant_id      INTEGER NOT NULL,
        informant_name    TEXT    NOT NULL DEFAULT '',
        category          TEXT    NOT NULL,
        summary           TEXT    NOT NULL DEFAULT '',
        current_text      TEXT    NOT NULL DEFAULT '',
        new_text          TEXT    NOT NULL DEFAULT '',
        change_ids        TEXT    NOT NULL DEFAULT '[]',
        status            TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'clarify')),
        decided_by        INTEGER,
        decider           TEXT,
        decided_at        TEXT,
        decision_note     TEXT    NOT NULL DEFAULT '',
        sheet_write       TEXT    NOT NULL DEFAULT 'non_ecrite'
                                  CHECK (sheet_write IN ('non_ecrite', 'ecrite', 'reportee_a_la_main')),
        panel_message_id  INTEGER,
        created_at        TEXT    NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX ai_proposals_status ON ai_proposals (status, id);
    CREATE INDEX ai_proposals_thread ON ai_proposals (thread_id, id);
    """,
]


# Sauvegardes faites avant une migration : conservées plus longtemps que les sauvegardes régulières.
PRE_MIGRATION_KEEP = 30


class Database:
    """Petite enveloppe autour de ``sqlite3`` qui applique les migrations à l'ouverture."""

    def __init__(self, path: Path | str, *, backup_dir: Path | None = None) -> None:
        self.path = str(path)
        self.in_memory = self.path == ":memory:"
        if not self.in_memory:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = backup_dir or (None if self.in_memory else Path(self.path).parent / "backups")
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Une écriture concurrente (sauvegarde, outil externe) attend au lieu d'échouer aussitôt.
        self.conn.execute("PRAGMA busy_timeout = 5000")
        if not self.in_memory:
            # WAL : lectures pendant les écritures, meilleure résistance à un arrêt brutal.
            self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        current = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if current > len(MIGRATIONS):
            raise RuntimeError(
                f"La base {self.path} est en version {current}, plus récente que ce bot ({len(MIGRATIONS)}) : "
                "mettez le bot à jour au lieu d'utiliser une ancienne version."
            )
        if 0 < current < len(MIGRATIONS) and self.backup_dir is not None:
            from src.services.backup import create_backup  # import local : pas de dépendance circulaire

            info = create_backup(self.conn, self.backup_dir, keep=PRE_MIGRATION_KEEP, reason=f"avantv{len(MIGRATIONS)}")
            log.info("Sauvegarde avant migration (v%d → v%d) : %s", current, len(MIGRATIONS), info.path)
        for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
            log.info("Migration de la base de données vers la version %d", version)
            # Une migration est appliquée entièrement ou pas du tout : en cas d'erreur, la base
            # reste dans sa version précédente, intacte, et la migration sera retentée au démarrage.
            try:
                self.conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;")
            except sqlite3.Error:
                if self.conn.in_transaction:
                    self.conn.rollback()
                log.exception("Échec de la migration vers la version %d : base laissée en version %d", version, version - 1)
                raise

    @property
    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def integrity_ok(self) -> bool:
        """Vérification rapide de la base (``PRAGMA quick_check``), faite au démarrage."""
        try:
            result = self.conn.execute("PRAGMA quick_check").fetchone()[0]
        except sqlite3.Error:
            log.exception("Vérification de la base impossible")
            return False
        if result != "ok":
            log.error("La base %s est endommagée (%s) : restaurez une sauvegarde (docs/deployment-linux.md)", self.path, result)
        return result == "ok"

    def ping(self) -> bool:
        """Vérifie que la base répond (utilisé par /etat)."""
        try:
            self.conn.execute("SELECT 1").fetchone()
        except sqlite3.Error:
            log.exception("La base de données ne répond pas")
            return False
        return True

    def close(self) -> None:
        self.conn.close()
