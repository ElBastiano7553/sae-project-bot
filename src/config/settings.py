"""Variables d'environnement (fichier ``.env``) : secrets et réglages propres à chaque machine.

Tout est lu et validé par ``Settings.from_env`` ; aucune dépendance à Discord.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePath

from src.config.base import PROJECT_ROOT, ConfigError

_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_TRUE_VALUES = {"1", "true", "yes", "oui", "on"}
_FALSE_VALUES = {"0", "false", "no", "non", "off", ""}
# Longueur minimale du secret des webhooks GitLab : un secret court se devine.
MIN_WEBHOOK_SECRET_LENGTH = 16
# Conservation de l'historique : jamais moins que la durée pendant laquelle GitLab peut renvoyer un événement.
MIN_RETENTION_DAYS = 30
DEFAULT_RETENTION_DAYS = 365
AI_PROVIDERS = ("none", "local", "anthropic", "fake")
# IA locale (1.20.0, docs/AI_LOCAL_ARCHITECTURE.md) : moteur Ollama sur la même machine, jamais joint par le réseau.
DEFAULT_AI_LOCAL_URL = "http://127.0.0.1:11434/v1"
AI_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
DEFAULT_AI_LOCAL_TIMEOUT_SECONDS = 600
DEFAULT_AI_LOCAL_MAX_PROMPT_CHARS = 24_000
DEFAULT_AI_JOB_MAX_ATTEMPTS = 3
DEFAULT_AI_CONVERSATION_DAYS = 7
DEFAULT_AI_CONTEXT_TOKENS = 1_200
MAX_AI_CONTEXT_TOKENS = 6_000
DEFAULT_AI_TOKENIZER_PATH = "data/ai/tokenizer.json"
DEFAULT_BACKUP_KEEP = 14
DEFAULT_BACKUP_INTERVAL_HOURS = 24
DEFAULT_AI_DAILY_LIMIT = 50
DEFAULT_AI_COOLDOWN_SECONDS = 20
# Message d'accueil d'un nouveau membre : supprimé après ce délai (0 = jamais), une semaine au plus.
DEFAULT_WELCOME_DELETE_HOURS = 24
MAX_WELCOME_DELETE_HOURS = 168
# Variables contenant des secrets : leurs valeurs sont masquées dans tous les journaux.
# LAVALINK_PASSWORD n'est plus lu (musique retirée en 1.13.0) mais reste masqué : un ancien .env peut encore le contenir.
SECRET_ENV_VARS = (
    "DISCORD_BOT_TOKEN", "GITLAB_WEBHOOK_SECRET", "GITLAB_ACCESS_TOKEN", "AI_API_KEY", "ALERT_WEBHOOK_URL", "GITHUB_WEBHOOK_SECRET",
    "GITHUB_APP_WEBHOOK_SECRET", "GITHUB_APP_CLIENT_SECRET", "GITLAB_APP_CLIENT_SECRET", "LAVALINK_PASSWORD",
    "GITHUB_SYNC_TOKEN", "MEETING_VOICE_TOKEN",
)
# Webhooks GitHub hérités du .env (seulement si GITHUB_WEBHOOK_SECRET est rempli) : dépôt accepté par défaut,
# gardé pour l'installation existante de l'équipe. Une autre installation indique le sien dans
# GITHUB_WEBHOOK_REPOSITORY, ou mieux, utilise /projet action:ajouter (aucun dépôt à écrire dans .env).
DEFAULT_GITHUB_REPOSITORY = "ElBastiano7553/game-project"
DEFAULT_GITHUB_WEBHOOK_PORT = 8081
# Réception commune des projets enregistrés (multi-projets, étape B3) : interface locale seulement.
DEFAULT_PROJECTS_HTTP_PORT = 8090
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
# Pont vocal des réunions (1.18.0) : le moteur vocal (voice-engine/, sur le serveur depuis 1.19.0) s'y connecte (WebSocket + jeton). Jamais public :
# adresse locale (tunnel SSH) ou adresse Tailscale du serveur (100.64.0.0/10).
DEFAULT_MEETING_VOICE_PORT = 8095
MIN_MEETING_VOICE_TOKEN_LENGTH = 32
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
# Connexion des projets GitHub (étape B4) : nom court de la GitHub App et identifiant OAuth (publics).
_GITHUB_APP_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62})$")
_GITHUB_CLIENT_ID = re.compile(r"^[A-Za-z0-9.]{8,64}$")
_PUBLIC_URL = re.compile(r"^https://[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?$")
# Connexion des projets GitLab (étape B5) : identifiant (public) de l'application OAuth GitLab.
_GITLAB_CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_GITLAB_URL = re.compile(r"^https://[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?(?:/[a-z0-9._~-]+)*$")
_GITHUB_REPOSITORY = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
# Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0, docs/comptes-rendus-hebdo.md). Désactivé par défaut.
DEFAULT_WEEKLY_REPORTS_CHANNEL = "comptes-rendus"
DEFAULT_WEEKLY_REPORTS_DAY = 6  # 0 = lundi … 6 = dimanche
DEFAULT_WEEKLY_REPORTS_HOUR = 20  # heure de Paris
WEEKLY_REPORTS_DESTINATIONS = ("mp", "salon")
DEFAULT_WEEKLY_REPORTS_DESTINATION = "mp"
DEFAULT_GDD_SHEET_URL = "https://docs.google.com/spreadsheets/d/1-dr6HEmWGe1JS2kJgS9v5D-xTpDhehgA6QcQKGUChC8/edit"
WEEK_DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_WEEK_DAYS_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


# ---------------------------------------------------------------------------
# Variables d'environnement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """Réglages lus dans les variables d'environnement."""

    discord_token: str = field(repr=False)
    # Serveur principal FACULTATIF (DISCORD_GUILD_ID) : seulement pour l'espace d'équipe (messages permanents,
    # /refonte, /ia, /activite, webhooks du .env). None : choisi depuis Discord avec /setup serveur-principal,
    # ou aucun. Les réunions, /projet et /aide fonctionnent sur tous les serveurs sans lui.
    guild_id: int | None
    database_path: Path
    admin_role_name: str | None = None
    log_level: str = "INFO"
    auto_refresh_on_startup: bool = True
    pin_permanent_messages: bool = True
    auto_recreate_deleted: bool = True
    history_retention_days: int = DEFAULT_RETENTION_DAYS
    alerts_channel: str | None = None  # clé de salon (config/server.toml) ; None = alertes désactivées
    # Accueil des nouveaux membres (content/accueil.toml) : demande l'intent « Server Members » sur le portail.
    welcome_on_join: bool = False
    welcome_delete_hours: int = DEFAULT_WELCOME_DELETE_HOURS  # 0 = le message d'accueil reste
    # Assistant de projet (1.14.0) : répondre aussi quand on mentionne @Samae (aucun intent privilégié :
    # Discord transmet le texte des messages qui mentionnent le bot). Désactivé par défaut.
    assistant_on_mention: bool = False
    # Google Sheet du suivi (1.15.0, /suivi action:verifier) : identifiant, lu par son lien de partage. Vide = non utilisé.
    tracker_google_sheet: str = ""
    # Synchronisation automatique du Google Sheet (1.24.0) : vérification toutes les N minutes (0 = désactivée).
    tracker_sync_minutes: int = 10
    # Conversation continue dans les fils ouverts par Samae (1.24.0) : demande l'intent « Message Content ».
    ai_threads_enabled: bool = False
    # Copie locale du classeur (1.15.0) : lue, vérifiée et mise à jour par Samae, sans Internet. Vide = non utilisée.
    tracker_workbook_path: str = ""
    # Dépôt Git local du jeu (1.15.0) : lu par /suivi action:synchroniser, sans Internet. Prioritaire sur GitHub.
    game_repo_path: str = ""
    # Synchronisation avec le dépôt GitHub (1.15.0, /github synchroniser) : propriétaire/dépôt, jeton facultatif.
    github_sync_repository: str = ""
    github_sync_token: str = field(default="", repr=False)
    github_sync_interval_minutes: int = 0
    gitlab_webhook_secret: str = field(default="", repr=False)
    gitlab_project_id: int | None = None
    webhook_host: str = "127.0.0.1"
    webhook_port: int = 8080
    # Erreur dans les variables GITLAB_* / WEBHOOK_* : la V2 reste désactivée, la V1 démarre quand même.
    gitlab_config_error: str | None = None
    ai_provider: str = "none"  # "none" si l'IA est désactivée ou mal configurée
    ai_api_key: str = field(default="", repr=False)
    ai_model: str | None = None
    ai_daily_limit: int = DEFAULT_AI_DAILY_LIMIT  # demandes par jour, toute l'équipe
    ai_cooldown_seconds: int = DEFAULT_AI_COOLDOWN_SECONDS  # délai entre deux demandes d'un membre
    # Erreur dans les variables AI_* : l'IA reste désactivée, le reste du bot démarre.
    ai_config_error: str | None = None
    # IA locale (1.20.0) : modèle servi par Ollama sur 127.0.0.1 ; routage par tâche ; comptes-rendus.
    ai_local_url: str = DEFAULT_AI_LOCAL_URL
    ai_local_model: str | None = None
    ai_local_timeout_seconds: int = DEFAULT_AI_LOCAL_TIMEOUT_SECONDS
    ai_local_max_prompt_chars: int = DEFAULT_AI_LOCAL_MAX_PROMPT_CHARS
    ai_local_json_mode: str = "schema"
    ai_local_think: bool = False
    ai_external_tasks: tuple[str, ...] = ()
    ai_minutes_enabled: bool = False
    ai_job_max_attempts: int = DEFAULT_AI_JOB_MAX_ATTEMPTS
    ai_conversation_days: int = DEFAULT_AI_CONVERSATION_DAYS
    # Context Manager (1.23.0) : budget des extraits lus par l'IA, en jetons comptés avec le vocabulaire du modèle.
    ai_context_tokens: int = DEFAULT_AI_CONTEXT_TOKENS
    ai_tokenizer_path: str = DEFAULT_AI_TOKENIZER_PATH
    gitlab_base_url: str = "https://gitlab.com"
    gitlab_access_token: str = field(default="", repr=False)
    gitlab_api_error: str | None = None
    backup_dir: Path | None = None  # None : <dossier de la base>/backups
    backup_keep: int = DEFAULT_BACKUP_KEEP
    backup_interval_hours: int = DEFAULT_BACKUP_INTERVAL_HOURS  # 0 = pas de sauvegarde automatique
    heartbeat_path: Path | None = None  # fichier de vie lu par le contrôle de santé Docker
    # Webhooks GitHub (dépôt du jeu) : indépendants de GitLab, désactivés sans GITHUB_WEBHOOK_SECRET.
    github_webhook_secret: str = field(default="", repr=False)
    github_repository: str = DEFAULT_GITHUB_REPOSITORY
    github_webhook_host: str = "127.0.0.1"
    github_webhook_port: int = DEFAULT_GITHUB_WEBHOOK_PORT
    # Erreur dans les variables GITHUB_* : GitHub reste désactivé, le reste du bot démarre.
    github_config_error: str | None = None
    # Réception commune des projets enregistrés (étape B3) : désactivée par défaut, 127.0.0.1 seulement.
    projects_http_enabled: bool = False
    projects_http_host: str = "127.0.0.1"
    projects_http_port: int = DEFAULT_PROJECTS_HTTP_PORT
    github_app_webhook_secret: str = field(default="", repr=False)  # vide : chemin GitHub App fermé
    # Erreur dans les variables PROJECTS_HTTP_* / GITHUB_APP_WEBHOOK_SECRET : la réception reste désactivée.
    projects_http_error: str | None = None
    # Connexion des projets GitHub (étape B4) : GitHub App et vérification OAuth. Tout vide : désactivée.
    projects_public_url: str = ""  # adresse HTTPS publique (Nginx), sans chemin : https://samae.exemple.fr
    github_app_slug: str = ""
    github_app_client_id: str = ""
    github_app_client_secret: str = field(default="", repr=False)
    # Erreur dans PROJECTS_PUBLIC_URL / GITHUB_APP_SLUG / GITHUB_APP_CLIENT_*: seule la connexion est désactivée.
    github_app_error: str | None = None
    # Connexion des projets GitLab (étape B5) : application OAuth en lecture seule. Tout vide : désactivée.
    gitlab_app_url: str = ""  # instance GitLab de l'application OAuth : https://gitlab.com par défaut
    gitlab_app_client_id: str = ""
    gitlab_app_client_secret: str = field(default="", repr=False)
    # Erreur dans GITLAB_APP_* (ou PROJECTS_PUBLIC_URL) : seule la connexion GitLab est désactivée.
    gitlab_app_error: str | None = None
    # Enregistrement vocal des réunions (1.18.0) : pont vers le moteur vocal (voice-engine/). Désactivé par défaut.
    meeting_voice_enabled: bool = False
    meeting_voice_host: str = "127.0.0.1"
    meeting_voice_port: int = DEFAULT_MEETING_VOICE_PORT
    meeting_voice_token: str = field(default="", repr=False)
    # Erreur dans MEETING_VOICE_* : seul l'enregistrement des réunions est désactivé.
    meeting_voice_error: str | None = None
    # Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0). Demande l'intent « Message Content » sur le portail.
    weekly_reports_enabled: bool = False
    weekly_reports_channel: str = DEFAULT_WEEKLY_REPORTS_CHANNEL  # nom ou identifiant du salon (serveur principal)
    weekly_reports_day: int = DEFAULT_WEEKLY_REPORTS_DAY
    weekly_reports_hour: int = DEFAULT_WEEKLY_REPORTS_HOUR
    weekly_reports_dm_user_ids: tuple[int, ...] = ()
    # Où publier la mise à jour du Sheet (suggestions, prompt, images) : « mp » (destinataires ci-dessus) ou
    # « salon » (fil du compte rendu, les MP restant envoyés aux destinataires éventuels).
    weekly_reports_destination: str = DEFAULT_WEEKLY_REPORTS_DESTINATION
    gdd_sheet_url: str = DEFAULT_GDD_SHEET_URL
    # Erreur dans WEEKLY_REPORTS_* / GDD_SHEET_URL : seul le compte rendu hebdomadaire est désactivé.
    weekly_reports_error: str | None = None

    def feature_summary(self) -> list[tuple[str, str]]:
        """(fonction, état) de chaque fonction FACULTATIVE, pour le journal de démarrage. Aucun secret, aucune valeur.

        Seul DISCORD_BOT_TOKEN est obligatoire (vérifié par ``from_env``) ; chaque ligne ci-dessous peut être
        désactivée ou invalide sans empêcher le reste du bot de démarrer.
        """

        def state(enabled: bool, error: str | None, how: str) -> str:
            if error:
                return f"désactivée, configuration invalide : {error}"
            return "activée" if enabled else f"désactivée ({how})"

        home = (f"DISCORD_GUILD_ID = {self.guild_id}" if self.guild_id else
                "aucun dans .env (facultatif : /setup serveur-principal depuis Discord)")
        return [
            ("Serveur principal", home),
            ("IA", state(self.ai_enabled, self.ai_config_error, "AI_PROVIDER vide")),
            ("Webhooks GitLab", state(self.gitlab_webhooks_enabled, self.gitlab_config_error, "GITLAB_WEBHOOK_SECRET vide")),
            ("Webhooks GitHub", state(self.github_webhooks_enabled, self.github_config_error, "GITHUB_WEBHOOK_SECRET vide")),
            ("Réception des projets", state(self.projects_http_enabled, self.projects_http_error, "PROJECTS_HTTP_ENABLED=false")),
            ("Enregistrement des réunions", state(self.meeting_voice_enabled, self.meeting_voice_error,
                                                  "MEETING_VOICE_ENABLED=false")),
            ("Accueil des nouveaux membres", "activé" if self.welcome_on_join else "désactivé (WELCOME_ON_JOIN=false)"),
            ("Compte rendu hebdomadaire", state(self.weekly_reports_enabled, self.weekly_reports_error,
                                                "WEEKLY_REPORTS_ENABLED=false")),
            ("Conversation dans les fils", "activée" if self.conversation_threads_enabled else
             ("désactivée (IA non configurée)" if self.ai_threads_enabled else "désactivée (AI_THREADS_ENABLED=false)")),
            ("Synchronisation du Google Sheet", f"toutes les {self.tracker_sync_minutes} min" if self.tracker_sync_enabled else
             ("désactivée (TRACKER_GOOGLE_SHEET vide)" if self.tracker_sync_minutes else "désactivée (TRACKER_SYNC_MINUTES=0)")),
        ]

    @property
    def conversation_threads_enabled(self) -> bool:
        return self.ai_threads_enabled and self.ai_enabled

    @property
    def tracker_sync_enabled(self) -> bool:
        return bool(self.tracker_google_sheet) and self.tracker_sync_minutes > 0

    @property
    def message_content_needed(self) -> bool:
        """Intent privilégié « Message Content » : compte rendu hebdomadaire ou conversation dans les fils de Samae."""
        return self.weekly_reports_enabled or self.conversation_threads_enabled

    @property
    def ai_enabled(self) -> bool:
        return self.ai_provider != "none"

    @property
    def gitlab_api_enabled(self) -> bool:
        """API GitLab (lecture seule) : token et identifiant du projet nécessaires."""
        return bool(self.gitlab_access_token and self.gitlab_project_id)

    @property
    def gitlab_webhooks_enabled(self) -> bool:
        """La V2 (webhooks GitLab) n'est active que si un secret valide est défini."""
        return bool(self.gitlab_webhook_secret)

    @property
    def github_webhooks_enabled(self) -> bool:
        """Les webhooks GitHub ne sont actifs que si un secret valide est défini."""
        return bool(self.github_webhook_secret)

    @property
    def github_requested(self) -> bool:
        """Vrai si GitHub est configuré, même de façon invalide (affiché en erreur dans /etat)."""
        return self.github_webhooks_enabled or self.github_config_error is not None

    @property
    def github_app_enabled(self) -> bool:
        """Connexion des projets GitHub (/projet action:configurer, pages /github/setup et /github/callback)."""
        return bool(self.github_app_client_secret)

    @property
    def gitlab_app_enabled(self) -> bool:
        """Connexion des projets GitLab (/projet action:configurer projet:, page /gitlab/callback)."""
        return bool(self.gitlab_app_client_secret)

    @property
    def gitlab_requested(self) -> bool:
        """Vrai si la V2 est configurée, même de façon invalide (affiché en erreur dans /etat)."""
        return self.gitlab_webhooks_enabled or self.gitlab_config_error is not None

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        require_token: bool = True,
        project_root: Path = PROJECT_ROOT,
    ) -> Settings:
        """Construit les réglages et lève ``ConfigError`` avec un message clair si besoin."""
        env = os.environ if env is None else env
        errors: list[str] = []

        token = env.get("DISCORD_BOT_TOKEN", "").strip()
        if require_token and not token:
            errors.append(
                "DISCORD_BOT_TOKEN est vide : copiez le token du bot depuis le portail "
                "développeur Discord dans votre fichier .env."
            )

        guild_raw = env.get("DISCORD_GUILD_ID", "").strip()
        guild_id = None  # facultatif : le bot fonctionne sur n'importe quel serveur sans lui
        if guild_raw and not guild_raw.isdigit():
            errors.append(
                f"DISCORD_GUILD_ID doit contenir uniquement des chiffres, ou rester vide (valeur actuelle : {guild_raw!r})."
            )
        elif guild_raw:
            guild_id = int(guild_raw) or None

        log_level = env.get("LOG_LEVEL", "INFO").strip().upper() or "INFO"
        if log_level not in _VALID_LOG_LEVELS:
            errors.append(f"LOG_LEVEL doit valoir l'une de ces valeurs : {', '.join(sorted(_VALID_LOG_LEVELS))}.")

        auto_refresh = _parse_bool(env, "AUTO_REFRESH_ON_STARTUP", True, errors)
        pin_messages = _parse_bool(env, "PIN_PERMANENT_MESSAGES", True, errors)
        auto_recreate = _parse_bool(env, "AUTO_RECREATE_DELETED_MESSAGES", True, errors)
        welcome_on_join = _parse_bool(env, "WELCOME_ON_JOIN", False, errors)
        assistant_on_mention = _parse_bool(env, "ASSISTANT_ON_MENTION", False, errors)
        tracker_google_sheet = _parse_google_sheet(env, errors)
        tracker_sync_minutes = _parse_int(env, "TRACKER_SYNC_MINUTES", 10, 0, errors)
        ai_threads_enabled = _parse_bool(env, "AI_THREADS_ENABLED", False, errors)
        tracker_workbook_path = _parse_local_path(env, "TRACKER_WORKBOOK_PATH", errors, suffix=(".xlsx", ".xlsm"))
        game_repo_path = _parse_local_path(env, "GAME_REPO_PATH", errors)
        github_sync = _parse_github_sync(env, errors)
        welcome_delete_hours = _parse_int(env, "WELCOME_DELETE_AFTER_HOURS", DEFAULT_WELCOME_DELETE_HOURS, 0, errors)
        if welcome_delete_hours > MAX_WELCOME_DELETE_HOURS:
            errors.append(
                f"WELCOME_DELETE_AFTER_HOURS doit valoir au plus {MAX_WELCOME_DELETE_HOURS} heures "
                f"(valeur actuelle : {welcome_delete_hours})."
            )
        retention_raw = env.get("HISTORY_RETENTION_DAYS", "").strip() or str(DEFAULT_RETENTION_DAYS)
        retention = DEFAULT_RETENTION_DAYS
        if retention_raw.isdigit() and int(retention_raw) >= MIN_RETENTION_DAYS:
            retention = int(retention_raw)
        else:
            errors.append(
                f"HISTORY_RETENTION_DAYS doit être un nombre de jours ≥ {MIN_RETENTION_DAYS} (valeur actuelle : {retention_raw!r})."
            )

        # Les erreurs de la V2 sont rangées à part : elles désactivent la V2 sans empêcher la V1 de démarrer.
        gitlab_errors: list[str] = []
        webhook_secret = env.get("GITLAB_WEBHOOK_SECRET", "").strip()
        if webhook_secret and len(webhook_secret) < MIN_WEBHOOK_SECRET_LENGTH:
            gitlab_errors.append(
                f"GITLAB_WEBHOOK_SECRET est trop court (minimum {MIN_WEBHOOK_SECRET_LENGTH} caractères) : "
                "générez-en un avec la commande indiquée dans .env.example."
            )
        project_raw = env.get("GITLAB_PROJECT_ID", "").strip()
        project_id = None
        if project_raw:
            if project_raw.isdigit():
                project_id = int(project_raw)
            else:
                gitlab_errors.append(
                    "GITLAB_PROJECT_ID doit être l'identifiant numérique du projet "
                    f"(GitLab > page du projet > « Project ID »), valeur actuelle : {project_raw!r}."
                )
        webhook_host = env.get("WEBHOOK_HOST", "").strip() or "127.0.0.1"
        port_raw = env.get("WEBHOOK_PORT", "").strip() or "8080"
        webhook_port = 8080
        if port_raw.isdigit() and 1 <= int(port_raw) <= 65535:
            webhook_port = int(port_raw)
        else:
            gitlab_errors.append(f"WEBHOOK_PORT doit être un nombre entre 1 et 65535 (valeur actuelle : {port_raw!r}).")

        if not webhook_secret:
            gitlab_errors = []  # V2 non demandée : les autres variables GitLab ne comptent pas

        backup_keep = _parse_int(env, "BACKUP_KEEP", DEFAULT_BACKUP_KEEP, 1, errors)
        backup_interval = _parse_int(env, "BACKUP_INTERVAL_HOURS", DEFAULT_BACKUP_INTERVAL_HOURS, 0, errors)

        ai = _parse_ai(env)
        weekly = _parse_weekly_reports(env)
        github = _parse_github(env, gitlab_port=webhook_port if webhook_secret and not gitlab_errors else None)
        used_ports = {}
        if webhook_secret and not gitlab_errors:
            used_ports[webhook_port] = "WEBHOOK_PORT"
        if github["github_webhook_secret"]:
            used_ports[github["github_webhook_port"]] = "GITHUB_WEBHOOK_PORT"
        projects_http = _parse_projects_http(env, used_ports=used_ports, legacy_github_secret=github["github_webhook_secret"])
        github_app = _parse_github_app(env, projects_http)
        gitlab_app = _parse_gitlab_app(env, projects_http)
        if projects_http["projects_http_enabled"]:
            used_ports[projects_http["projects_http_port"]] = "PROJECTS_HTTP_PORT"
        meeting_voice = _parse_meeting_voice(env, used_ports=used_ports)
        if gitlab_app.pop("public_url"):
            github_app["projects_public_url"] = gitlab_app_public_url(env)
        gitlab_base_url = (env.get("GITLAB_BASE_URL", "").strip() or "https://gitlab.com").rstrip("/")
        gitlab_api_error = None
        if not gitlab_base_url.startswith("https://") or "@" in gitlab_base_url:
            # Le token ne doit jamais partir en clair : l'API GitLab reste désactivée.
            gitlab_api_error = f"GITLAB_BASE_URL doit être une adresse https:// sans identifiants (valeur actuelle : {gitlab_base_url!r})"

        if errors:
            raise ConfigError("Configuration invalide :\n- " + "\n- ".join(errors))

        db_path = resolve_path(env.get("DATABASE_PATH", "").strip() or "data/sae_bot.sqlite3", project_root)
        backup_dir = resolve_path(env.get("BACKUP_DIR", "").strip() or db_path.parent / "backups", project_root)

        return cls(
            discord_token=token,
            guild_id=guild_id,
            database_path=db_path,
            admin_role_name=env.get("ADMIN_ROLE_NAME", "").strip() or None,
            log_level=log_level,
            auto_refresh_on_startup=auto_refresh,
            pin_permanent_messages=pin_messages,
            auto_recreate_deleted=auto_recreate,
            history_retention_days=retention,
            alerts_channel=env.get("ALERTS_CHANNEL", "").strip() or None,
            welcome_on_join=welcome_on_join,
            welcome_delete_hours=welcome_delete_hours,
            assistant_on_mention=assistant_on_mention,
            tracker_google_sheet=tracker_google_sheet,
            tracker_sync_minutes=tracker_sync_minutes,
            ai_threads_enabled=ai_threads_enabled,
            tracker_workbook_path=tracker_workbook_path,
            game_repo_path=game_repo_path,
            **github_sync,
            gitlab_webhook_secret="" if gitlab_errors else webhook_secret,
            gitlab_config_error=" ; ".join(gitlab_errors) if gitlab_errors else None,
            gitlab_project_id=project_id,
            webhook_host=webhook_host,
            webhook_port=webhook_port,
            **ai,
            gitlab_base_url=gitlab_base_url,
            gitlab_access_token="" if gitlab_api_error else env.get("GITLAB_ACCESS_TOKEN", "").strip(),
            gitlab_api_error=gitlab_api_error,
            backup_dir=backup_dir,
            backup_keep=backup_keep,
            backup_interval_hours=backup_interval,
            heartbeat_path=db_path.parent / "heartbeat",
            **github,
            **projects_http,
            **github_app,
            **gitlab_app,
            **meeting_voice,
            **weekly,
        )


def resolve_path(raw: str | PurePath, project_root: PurePath = PROJECT_ROOT) -> PurePath:
    """Rattache un chemin relatif au dossier du projet ; garde tel quel un chemin ancré.

    ``is_absolute()`` ne suffit pas : sous Windows, ``/srv/sauvegardes`` a une racine
    mais pas de lecteur, donc n'est pas « absolu », et ``project_root / chemin`` lui
    collerait le lecteur du projet (``D:/srv/sauvegardes``). On teste donc l'ancrage
    (lecteur ou racine). Le type de chemin suit ``project_root``, ce qui permet de
    tester la sémantique Windows sous Linux avec ``PureWindowsPath``.
    """
    path = type(project_root)(raw)
    return path if path.anchor else project_root / path


def _parse_github(env: Mapping[str, str], *, gitlab_port: int | None) -> dict:
    """Réglages des webhooks GitHub. Une erreur désactive GitHub (``github_config_error``) sans bloquer le bot.

    ``gitlab_port`` : port déjà utilisé par les webhooks GitLab s'ils sont actifs (les deux serveurs
    ne peuvent pas écouter sur le même port).
    """
    secret = env.get("GITHUB_WEBHOOK_SECRET", "").strip()
    repository = env.get("GITHUB_WEBHOOK_REPOSITORY", "").strip() or DEFAULT_GITHUB_REPOSITORY
    host = env.get("GITHUB_WEBHOOK_HOST", "").strip() or "127.0.0.1"
    port_raw = env.get("GITHUB_WEBHOOK_PORT", "").strip() or str(DEFAULT_GITHUB_WEBHOOK_PORT)
    port = DEFAULT_GITHUB_WEBHOOK_PORT
    errors: list[str] = []
    if secret and len(secret) < MIN_WEBHOOK_SECRET_LENGTH:
        errors.append(
            f"GITHUB_WEBHOOK_SECRET est trop court (minimum {MIN_WEBHOOK_SECRET_LENGTH} caractères) : "
            "générez-en un avec la commande indiquée dans .env.example."
        )
    if not _GITHUB_REPOSITORY.match(repository):
        errors.append(f"GITHUB_WEBHOOK_REPOSITORY doit être de la forme propriétaire/dépôt (valeur actuelle : {repository!r}).")
    if port_raw.isdigit() and 1 <= int(port_raw) <= 65535:
        port = int(port_raw)
    else:
        errors.append(f"GITHUB_WEBHOOK_PORT doit être un nombre entre 1 et 65535 (valeur actuelle : {port_raw!r}).")
    if gitlab_port is not None and port == gitlab_port:
        errors.append(
            f"GITHUB_WEBHOOK_PORT ({port}) est déjà utilisé par les webhooks GitLab (WEBHOOK_PORT) : "
            f"choisissez un autre port, par exemple {DEFAULT_GITHUB_WEBHOOK_PORT}."
        )
    if not secret:
        errors = []  # GitHub non demandé : les autres variables GitHub ne comptent pas
    return {
        "github_webhook_secret": "" if errors else secret,
        "github_repository": repository,
        "github_webhook_host": host,
        "github_webhook_port": port,
        "github_config_error": " ; ".join(errors) if errors else None,
    }


def _parse_projects_http(env: Mapping[str, str], *, used_ports: Mapping[int, str], legacy_github_secret: str) -> dict:
    """Réception commune des projets (étape B3). Une erreur la désactive (``projects_http_error``) sans bloquer le bot.

    L'adresse d'écoute doit rester locale : l'exposition publique passe par un site Nginx
    ajouté par le propriétaire du serveur, jamais par Samae.
    """
    problems: list[str] = []
    flag_errors: list[str] = []
    enabled = _parse_bool(env, "PROJECTS_HTTP_ENABLED", False, flag_errors)
    host = env.get("PROJECTS_HTTP_HOST", "").strip() or "127.0.0.1"
    port_raw = env.get("PROJECTS_HTTP_PORT", "").strip() or str(DEFAULT_PROJECTS_HTTP_PORT)
    secret = env.get("GITHUB_APP_WEBHOOK_SECRET", "").strip()
    port = DEFAULT_PROJECTS_HTTP_PORT
    if host not in LOOPBACK_HOSTS:
        problems.append(
            f"PROJECTS_HTTP_HOST doit être une adresse locale ({', '.join(LOOPBACK_HOSTS)}) : "
            "l'accès depuis Internet passe par Nginx (voir docs/projets-reception.md)."
        )
    if port_raw.isdigit() and 1 <= int(port_raw) <= 65535:
        port = int(port_raw)
    else:
        problems.append(f"PROJECTS_HTTP_PORT doit être un nombre entre 1 et 65535 (valeur actuelle : {port_raw!r}).")
    if port in used_ports:
        problems.append(f"PROJECTS_HTTP_PORT ({port}) est déjà utilisé par {used_ports[port]} : choisissez un autre port, par exemple {DEFAULT_PROJECTS_HTTP_PORT}.")
    if secret and len(secret) < MIN_WEBHOOK_SECRET_LENGTH:
        problems.append(f"GITHUB_APP_WEBHOOK_SECRET est trop court (minimum {MIN_WEBHOOK_SECRET_LENGTH} caractères).")
    if secret and legacy_github_secret and secret == legacy_github_secret:
        problems.append("GITHUB_APP_WEBHOOK_SECRET doit être différent de GITHUB_WEBHOOK_SECRET (webhook historique).")
    if not enabled:
        problems = flag_errors  # réception non demandée : les autres variables ne comptent pas
    return {
        "projects_http_enabled": enabled and not problems,
        "projects_http_host": host,
        "projects_http_port": port,
        "github_app_webhook_secret": "" if problems else secret,
        "projects_http_error": " ; ".join(problems) if problems else None,
    }


def _parse_meeting_voice(env: Mapping[str, str], *, used_ports: Mapping[int, str]) -> dict:
    """Pont vocal des réunions (1.18.0). Une erreur le désactive (``meeting_voice_error``) sans bloquer le bot.

    Le pont n'écoute jamais sur une adresse publique : locale (le moteur passe par un tunnel SSH)
    ou Tailscale (100.64.0.0/10). Le jeton partagé avec le moteur fait au moins 32 caractères
    et ne sert à rien d'autre.
    """
    problems: list[str] = []
    flag_errors: list[str] = []
    enabled = _parse_bool(env, "MEETING_VOICE_ENABLED", False, flag_errors)
    host = env.get("MEETING_VOICE_HOST", "").strip() or "127.0.0.1"
    port_raw = env.get("MEETING_VOICE_PORT", "").strip() or str(DEFAULT_MEETING_VOICE_PORT)
    token = env.get("MEETING_VOICE_TOKEN", "").strip()
    port = DEFAULT_MEETING_VOICE_PORT
    if host not in LOOPBACK_HOSTS and not _is_tailscale(host):
        problems.append(
            f"MEETING_VOICE_HOST doit être une adresse locale ({', '.join(LOOPBACK_HOSTS)}) ou l'adresse Tailscale "
            "du serveur (100.64.0.0/10) : le pont vocal n'est jamais exposé sur Internet."
        )
    if port_raw.isdigit() and 1 <= int(port_raw) <= 65535:
        port = int(port_raw)
    else:
        problems.append(f"MEETING_VOICE_PORT doit être un nombre entre 1 et 65535 (valeur actuelle : {port_raw!r}).")
    if port in used_ports:
        problems.append(f"MEETING_VOICE_PORT ({port}) est déjà utilisé par {used_ports[port]} : choisissez un autre port, par exemple {DEFAULT_MEETING_VOICE_PORT}.")
    if len(token) < MIN_MEETING_VOICE_TOKEN_LENGTH:
        problems.append(
            f"MEETING_VOICE_TOKEN est vide ou trop court (minimum {MIN_MEETING_VOICE_TOKEN_LENGTH} caractères) : "
            "générez-en un avec la commande indiquée dans .env.example."
        )
    elif token in {env.get(var, "").strip() for var in SECRET_ENV_VARS if var != "MEETING_VOICE_TOKEN"}:
        problems.append("MEETING_VOICE_TOKEN doit être un secret à part, différent des autres secrets du .env.")
    if not enabled:
        problems = flag_errors  # enregistrement non demandé : les autres variables ne comptent pas
    return {
        "meeting_voice_enabled": enabled and not problems,
        "meeting_voice_host": host,
        "meeting_voice_port": port,
        "meeting_voice_token": "" if problems or not enabled else token,
        "meeting_voice_error": " ; ".join(problems) if problems else None,
    }


def _is_tailscale(host: str) -> bool:
    try:
        return ipaddress.ip_address(host) in _TAILSCALE_NET
    except ValueError:
        return False


GITHUB_APP_VARS = ("PROJECTS_PUBLIC_URL", "GITHUB_APP_SLUG", "GITHUB_APP_CLIENT_ID", "GITHUB_APP_CLIENT_SECRET")


def _parse_github_app(env: Mapping[str, str], projects_http: Mapping[str, object]) -> dict:
    """Connexion des projets GitHub (étape B4). Une erreur la désactive (``github_app_error``) sans rien bloquer d'autre.

    Il faut la réception des projets (B3) avec ``GITHUB_APP_WEBHOOK_SECRET``, l'adresse HTTPS publique
    (site Nginx ajouté par le propriétaire du serveur) et les informations publiques de la GitHub App,
    plus son secret OAuth (``GITHUB_APP_CLIENT_SECRET``, masqué dans les journaux). Aucune clé privée :
    Samae ne fait que lire, avec l'autorisation de la personne qui installe l'App, puis l'oublie.
    """
    values = {var: env.get(var, "").strip() for var in GITHUB_APP_VARS}
    disabled = {
        "projects_public_url": values["PROJECTS_PUBLIC_URL"].rstrip("/"),
        "github_app_slug": "",
        "github_app_client_id": "",
        "github_app_client_secret": "",
        "github_app_error": None,
    }
    if not any(values[var] for var in GITHUB_APP_VARS[1:]):
        return disabled  # connexion non demandée (PROJECTS_PUBLIC_URL peut servir à la seule connexion GitLab)
    problems: list[str] = []
    missing = [var for var, value in values.items() if not value]
    if missing:
        problems.append(f"{', '.join(missing)} manquant(s) : les quatre variables sont nécessaires (voir docs/github-app.md).")
    url = values["PROJECTS_PUBLIC_URL"].rstrip("/")
    if url and not _PUBLIC_URL.match(url.lower()):
        problems.append(
            f"PROJECTS_PUBLIC_URL doit être une adresse https:// sans chemin ni identifiants, par exemple "
            f"https://samae.exemple.fr (valeur actuelle : {url!r})."
        )
    slug = values["GITHUB_APP_SLUG"]
    if slug and not _GITHUB_APP_SLUG.match(slug):
        problems.append(f"GITHUB_APP_SLUG doit être le nom court de l'App, celui de son adresse github.com/apps/<nom> (valeur actuelle : {slug!r}).")
    client_id = values["GITHUB_APP_CLIENT_ID"]
    if client_id and not _GITHUB_CLIENT_ID.match(client_id):
        problems.append(f"GITHUB_APP_CLIENT_ID n'a pas le format d'un Client ID GitHub (valeur actuelle : {client_id!r}).")
    secret = values["GITHUB_APP_CLIENT_SECRET"]
    if secret and len(secret) < MIN_WEBHOOK_SECRET_LENGTH:
        problems.append(f"GITHUB_APP_CLIENT_SECRET est trop court (minimum {MIN_WEBHOOK_SECRET_LENGTH} caractères).")
    if secret and secret in (env.get("GITHUB_APP_WEBHOOK_SECRET", "").strip(), env.get("GITHUB_WEBHOOK_SECRET", "").strip()):
        problems.append("GITHUB_APP_CLIENT_SECRET doit être différent des secrets des webhooks.")
    if not projects_http["projects_http_enabled"] or not projects_http["github_app_webhook_secret"]:
        problems.append("la réception des projets doit être active avec GITHUB_APP_WEBHOOK_SECRET (voir docs/projets-reception.md).")
    if problems:
        return {**disabled, "github_app_error": " ; ".join(problems)}
    return {
        "projects_public_url": url.lower(),
        "github_app_slug": slug,
        "github_app_client_id": client_id,
        "github_app_client_secret": secret,
        "github_app_error": None,
    }


GITLAB_APP_VARS = ("GITLAB_APP_URL", "GITLAB_APP_CLIENT_ID", "GITLAB_APP_CLIENT_SECRET")


def gitlab_app_public_url(env: Mapping[str, str]) -> str:
    return env.get("PROJECTS_PUBLIC_URL", "").strip().rstrip("/").lower()


def _parse_gitlab_app(env: Mapping[str, str], projects_http: Mapping[str, object]) -> dict:
    """Connexion des projets GitLab (étape B5). Une erreur la désactive (``gitlab_app_error``) sans rien bloquer d'autre.

    Il faut la réception des projets (B3), l'adresse HTTPS publique ``PROJECTS_PUBLIC_URL`` (la même
    que pour GitHub) et une application OAuth GitLab (``GITLAB_APP_CLIENT_ID`` et son secret
    ``GITLAB_APP_CLIENT_SECRET``, masqué dans les journaux), sur l'instance ``GITLAB_APP_URL``
    (https://gitlab.com par défaut). Le webhook historique (``GITLAB_WEBHOOK_SECRET``) n'en dépend pas.
    ``public_url`` (retiré par l'appelant) : vrai si ``PROJECTS_PUBLIC_URL`` a été validée ici.
    """
    values = {var: env.get(var, "").strip() for var in GITLAB_APP_VARS}
    disabled = {"gitlab_app_url": "", "gitlab_app_client_id": "", "gitlab_app_client_secret": "", "gitlab_app_error": None, "public_url": False}
    if not values["GITLAB_APP_CLIENT_ID"] and not values["GITLAB_APP_CLIENT_SECRET"]:
        return disabled  # connexion non demandée (GITLAB_APP_URL seule ne suffit pas à la demander)
    problems: list[str] = []
    missing = [var for var in GITLAB_APP_VARS[1:] if not values[var]]
    if missing:
        problems.append(f"{', '.join(missing)} manquant(s) (voir docs/gitlab-app.md).")
    instance = (values["GITLAB_APP_URL"] or "https://gitlab.com").rstrip("/").lower()
    if not _GITLAB_URL.match(instance):
        problems.append(f"GITLAB_APP_URL doit être l'adresse https:// de l'instance GitLab, sans identifiants (valeur actuelle : {instance!r}).")
    public = gitlab_app_public_url(env)
    if not public:
        problems.append("PROJECTS_PUBLIC_URL manquante : GitLab doit pouvoir renvoyer la personne vers Samae (voir docs/gitlab-app.md).")
    elif not _PUBLIC_URL.match(public):
        problems.append(
            f"PROJECTS_PUBLIC_URL doit être une adresse https:// sans chemin ni identifiants, par exemple "
            f"https://samae.exemple.fr (valeur actuelle : {public!r})."
        )
    client_id = values["GITLAB_APP_CLIENT_ID"]
    if client_id and not _GITLAB_CLIENT_ID.match(client_id):
        problems.append(f"GITLAB_APP_CLIENT_ID n'a pas le format d'un « Application ID » GitLab (valeur actuelle : {client_id!r}).")
    secret = values["GITLAB_APP_CLIENT_SECRET"]
    if secret and len(secret) < MIN_WEBHOOK_SECRET_LENGTH:
        problems.append(f"GITLAB_APP_CLIENT_SECRET est trop court (minimum {MIN_WEBHOOK_SECRET_LENGTH} caractères).")
    others = {env.get(var, "").strip() for var in SECRET_ENV_VARS if var != "GITLAB_APP_CLIENT_SECRET"} - {""}
    if secret and secret in others:
        problems.append("GITLAB_APP_CLIENT_SECRET doit être différent des autres secrets du .env.")
    if not projects_http["projects_http_enabled"]:
        problems.append("la réception des projets doit être active (PROJECTS_HTTP_ENABLED=true, voir docs/projets-reception.md).")
    if problems:
        return {**disabled, "gitlab_app_error": " ; ".join(problems)}
    return {
        "gitlab_app_url": instance,
        "gitlab_app_client_id": client_id,
        "gitlab_app_client_secret": secret,
        "gitlab_app_error": None,
        "public_url": True,
    }


def _parse_ai(env: Mapping[str, str]) -> dict:
    """Réglages de l'IA. Une erreur désactive l'IA (``ai_config_error``) sans bloquer le démarrage.

    ``AI_PROVIDER`` choisit le fournisseur par défaut ; ``local`` : Ollama sur cette machine (AI_LOCAL_*).
    ``AI_EXTERNAL_TASKS`` autorise l'API externe pour certaines tâches seulement, jamais pour les réunions.
    """
    from urllib.parse import urlsplit

    from src.ai.routing import SENSITIVE_TASKS, TASKS

    provider = env.get("AI_PROVIDER", "none").strip().lower() or "none"
    key = env.get("AI_API_KEY", "").strip()
    model = env.get("AI_MODEL", "").strip() or None
    local_url = (env.get("AI_LOCAL_URL", "").strip() or DEFAULT_AI_LOCAL_URL).rstrip("/")
    local_model = env.get("AI_LOCAL_MODEL", "").strip() or None
    external = tuple(dict.fromkeys(t.strip().lower() for t in env.get("AI_EXTERNAL_TASKS", "").split(",") if t.strip()))
    json_mode = env.get("AI_LOCAL_JSON_MODE", "").strip().lower() or "schema"
    problems: list[str] = []
    if provider not in AI_PROVIDERS:
        problems.append(f"AI_PROVIDER doit valoir {', '.join(AI_PROVIDERS)} (valeur actuelle : {provider!r})")
    elif provider == "anthropic" and not key:
        problems.append("AI_API_KEY est vide alors que AI_PROVIDER=anthropic")
    elif provider == "local" and not local_model:
        problems.append("AI_LOCAL_MODEL est vide alors que AI_PROVIDER=local")
    if local_model or provider == "local":
        parts = urlsplit(local_url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "http" or host not in {h.strip("[]") for h in AI_LOCAL_HOSTS} or parts.username or parts.password:
            problems.append(
                "AI_LOCAL_URL doit désigner cette machine (http://127.0.0.1:PORT/v1) : le moteur d'IA local ne doit "
                f"jamais être joint par le réseau (valeur actuelle : {local_url!r})"
            )
    unknown = [t for t in external if t not in TASKS]
    if unknown:
        problems.append(f"AI_EXTERNAL_TASKS contient des tâches inconnues : {', '.join(unknown)} (connues : {', '.join(TASKS)})")
    forbidden = [t for t in external if t in SENSITIVE_TASKS]
    if forbidden:
        problems.append(
            f"AI_EXTERNAL_TASKS ne peut pas contenir {', '.join(forbidden)} : les données de réunion et les notes de l'équipe ne quittent jamais le serveur"
        )
    if external and not key:
        problems.append("AI_EXTERNAL_TASKS est rempli mais AI_API_KEY est vide")
    if json_mode not in ("schema", "object"):
        problems.append(f"AI_LOCAL_JSON_MODE doit valoir schema ou object (valeur actuelle : {json_mode!r})")
    limits = {}
    for name, var, default, minimum in (
        ("ai_daily_limit", "AI_DAILY_LIMIT", DEFAULT_AI_DAILY_LIMIT, 1),
        ("ai_cooldown_seconds", "AI_COOLDOWN_SECONDS", DEFAULT_AI_COOLDOWN_SECONDS, 0),
        ("ai_local_timeout_seconds", "AI_LOCAL_TIMEOUT_SECONDS", DEFAULT_AI_LOCAL_TIMEOUT_SECONDS, 10),
        ("ai_local_max_prompt_chars", "AI_LOCAL_MAX_PROMPT_CHARS", DEFAULT_AI_LOCAL_MAX_PROMPT_CHARS, 2000),
        ("ai_job_max_attempts", "AI_JOB_MAX_ATTEMPTS", DEFAULT_AI_JOB_MAX_ATTEMPTS, 1),
        ("ai_conversation_days", "AI_CONVERSATION_DAYS", DEFAULT_AI_CONVERSATION_DAYS, 1),
        ("ai_context_tokens", "AI_CONTEXT_TOKENS", DEFAULT_AI_CONTEXT_TOKENS, 300),
    ):
        raw = env.get(var, "").strip() or str(default)
        if raw.isdigit() and int(raw) >= minimum:
            limits[name] = int(raw)
        else:
            limits[name] = default
            problems.append(f"{var} doit être un nombre entier ≥ {minimum} (valeur actuelle : {raw!r})")
    if limits["ai_context_tokens"] > MAX_AI_CONTEXT_TOKENS:
        problems.append(f"AI_CONTEXT_TOKENS doit rester ≤ {MAX_AI_CONTEXT_TOKENS} : la fenêtre du modèle local est de 8 192 jetons")
        limits["ai_context_tokens"] = DEFAULT_AI_CONTEXT_TOKENS
    limits["ai_tokenizer_path"] = env.get("AI_TOKENIZER_PATH", "").strip() or DEFAULT_AI_TOKENIZER_PATH
    minutes_raw = env.get("AI_MINUTES_ENABLED", "").strip().lower() or "false"
    if minutes_raw not in _TRUE_VALUES and minutes_raw not in _FALSE_VALUES:
        problems.append(f"AI_MINUTES_ENABLED doit valoir true ou false (valeur actuelle : {minutes_raw!r})")
    minutes = minutes_raw in _TRUE_VALUES
    think_raw = env.get("AI_LOCAL_THINK", "").strip().lower() or "false"
    if think_raw not in _TRUE_VALUES and think_raw not in _FALSE_VALUES:
        problems.append(f"AI_LOCAL_THINK doit valoir true ou false (valeur actuelle : {think_raw!r})")
    if minutes and not local_model and provider != "fake":
        problems.append("AI_MINUTES_ENABLED=true demande un modèle local (AI_LOCAL_MODEL) : jamais d'API externe pour les réunions")
    if provider == "none":
        problems = []  # IA non demandée : les autres variables AI_* ne comptent pas
    if problems:
        return {"ai_provider": "none", "ai_config_error": " ; ".join(problems), **limits}
    return {
        "ai_provider": provider, "ai_api_key": key, "ai_model": model, "ai_local_url": local_url,
        "ai_local_model": local_model, "ai_local_json_mode": json_mode, "ai_external_tasks": external,
        "ai_local_think": think_raw in _TRUE_VALUES,
        "ai_minutes_enabled": minutes, **limits,
    }


def parse_week_day(raw: str) -> int | None:
    """Jour de la semaine : lundi … dimanche (ou en anglais), ou 1 … 7 (1 = lundi). None si inconnu."""
    value = raw.strip().lower()
    if value.isdigit() and 1 <= int(value) <= 7:
        return int(value) - 1
    for names in (WEEK_DAYS, _WEEK_DAYS_EN):
        if value in names:
            return names.index(value)
    return None


def _parse_weekly_reports(env: Mapping[str, str]) -> dict:
    """Compte rendu hebdomadaire. Une erreur le désactive (``weekly_reports_error``) sans bloquer le démarrage."""
    enabled_raw = env.get("WEEKLY_REPORTS_ENABLED", "").strip().lower() or "false"
    problems: list[str] = []
    if enabled_raw not in _TRUE_VALUES and enabled_raw not in _FALSE_VALUES:
        problems.append(f"WEEKLY_REPORTS_ENABLED doit valoir true ou false (valeur actuelle : {enabled_raw!r})")
    enabled = enabled_raw in _TRUE_VALUES
    channel = env.get("WEEKLY_REPORTS_CHANNEL", "").strip().lstrip("#") or DEFAULT_WEEKLY_REPORTS_CHANNEL
    day_raw = env.get("WEEKLY_REPORTS_DAY", "").strip()
    day = DEFAULT_WEEKLY_REPORTS_DAY
    if day_raw:
        parsed = parse_week_day(day_raw)
        if parsed is None:
            problems.append(f"WEEKLY_REPORTS_DAY doit être un jour (lundi … dimanche) ou un nombre de 1 à 7 (valeur actuelle : {day_raw!r})")
        else:
            day = parsed
    hour_raw = env.get("WEEKLY_REPORTS_HOUR", "").strip()
    hour = DEFAULT_WEEKLY_REPORTS_HOUR
    if hour_raw:
        if hour_raw.isdigit() and 0 <= int(hour_raw) <= 23:
            hour = int(hour_raw)
        else:
            problems.append(f"WEEKLY_REPORTS_HOUR doit être une heure de 0 à 23 (valeur actuelle : {hour_raw!r})")
    ids: list[int] = []
    for part in env.get("WEEKLY_REPORTS_DM_USER_IDS", "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if part.isdigit() and 15 <= len(part) <= 21:
            ids.append(int(part))
        else:
            problems.append(f"WEEKLY_REPORTS_DM_USER_IDS doit contenir des identifiants Discord séparés par des virgules ({part!r} n'en est pas un)")
    destination = env.get("WEEKLY_REPORTS_DESTINATION", "").strip().lower() or DEFAULT_WEEKLY_REPORTS_DESTINATION
    if destination not in WEEKLY_REPORTS_DESTINATIONS:
        problems.append(f"WEEKLY_REPORTS_DESTINATION doit valoir mp ou salon (valeur actuelle : {destination!r})")
    sheet = env.get("GDD_SHEET_URL", "").strip() or DEFAULT_GDD_SHEET_URL
    if not sheet.startswith("https://docs.google.com/spreadsheets/"):
        problems.append(f"GDD_SHEET_URL doit être l'adresse d'un Google Sheet (https://docs.google.com/spreadsheets/…), valeur actuelle : {sheet!r}")
    if not enabled:
        problems = []  # fonction non demandée : les autres variables ne comptent pas
    if problems:
        return {"weekly_reports_enabled": False, "weekly_reports_error": " ; ".join(problems)}
    return {
        "weekly_reports_enabled": enabled, "weekly_reports_channel": channel, "weekly_reports_day": day,
        "weekly_reports_hour": hour, "weekly_reports_dm_user_ids": tuple(dict.fromkeys(ids)),
        "weekly_reports_destination": destination, "gdd_sheet_url": sheet,
    }


def secret_values(env: Mapping[str, str] | None = None) -> list[str]:
    """Valeurs des secrets définis, pour les masquer dans les journaux (jamais affichées)."""
    env = os.environ if env is None else env
    return [value.strip() for key in SECRET_ENV_VARS if (value := env.get(key, "")).strip()]


def _parse_int(env: Mapping[str, str], key: str, default: int, minimum: int, errors: list[str]) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    if raw.isdigit() and int(raw) >= minimum:
        return int(raw)
    errors.append(f"{key} doit être un nombre entier ≥ {minimum} (valeur actuelle : {raw!r}).")
    return default


def _parse_bool(env: Mapping[str, str], key: str, default: bool, errors: list[str]) -> bool:
    raw = env.get(key)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    errors.append(f"{key} doit valoir true ou false (valeur actuelle : {raw!r}).")
    return default


def _parse_google_sheet(env: Mapping[str, str], errors: list[str]) -> str:
    """TRACKER_GOOGLE_SHEET : adresse ou identifiant du Google Sheet ; seul l'identifiant est gardé."""
    from src.tracker.google import GoogleSheetError, spreadsheet_id

    raw = env.get("TRACKER_GOOGLE_SHEET", "").strip()
    if not raw:
        return ""
    try:
        return spreadsheet_id(raw)
    except GoogleSheetError:
        errors.append("TRACKER_GOOGLE_SHEET doit être l'adresse https://docs.google.com/spreadsheets/d/… ou l'identifiant du classeur.")
        return ""


MAX_SYNC_INTERVAL_MINUTES = 7 * 24 * 60
MIN_SYNC_INTERVAL_MINUTES = 15


def _parse_github_sync(env: Mapping[str, str], errors: list[str]) -> dict:
    """GITHUB_SYNC_REPOSITORY (propriétaire/dépôt), GITHUB_SYNC_TOKEN (facultatif), GITHUB_SYNC_INTERVAL_MINUTES (0 = manuel)."""
    repository = env.get("GITHUB_SYNC_REPOSITORY", "").strip()
    if repository and not _GITHUB_REPOSITORY.match(repository):
        errors.append(f"GITHUB_SYNC_REPOSITORY doit être de la forme propriétaire/dépôt (valeur actuelle : {repository!r}).")
        repository = ""
    # GAME_REPO_SYNC_MINUTES : relecture automatique du dépôt LOCAL (jamais de GitHub). Ancien nom accepté.
    key = "GAME_REPO_SYNC_MINUTES" if "GAME_REPO_SYNC_MINUTES" in env else "GITHUB_SYNC_INTERVAL_MINUTES"
    interval = _parse_int(env, key, 0, 0, errors)
    if interval and not MIN_SYNC_INTERVAL_MINUTES <= interval <= MAX_SYNC_INTERVAL_MINUTES:
        errors.append(
            f"{key} doit valoir 0 (manuel) ou être entre {MIN_SYNC_INTERVAL_MINUTES} et {MAX_SYNC_INTERVAL_MINUTES}."
        )
        interval = 0
    return {
        "github_sync_repository": repository,
        "github_sync_token": env.get("GITHUB_SYNC_TOKEN", "").strip(),
        "github_sync_interval_minutes": interval,
    }


def _parse_local_path(env: Mapping[str, str], key: str, errors: list[str], *, suffix: tuple[str, ...] = ()) -> str:
    """Chemin local facultatif. Seule la forme est vérifiée ici : un fichier absent au démarrage (clé USB,
    dossier synchronisé pas encore prêt) n'empêche pas le bot de démarrer ; la commande concernée l'expliquera."""
    raw = env.get(key, "").strip().strip('"')
    if not raw:
        return ""
    if suffix and not raw.lower().endswith(suffix):
        errors.append(f"{key} doit désigner un fichier {' ou '.join(suffix)} (valeur actuelle : {raw!r}).")
        return ""
    if "\x00" in raw or len(raw) > 1000:
        errors.append(f"{key} : chemin invalide.")
        return ""
    return raw
