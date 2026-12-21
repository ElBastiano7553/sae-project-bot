"""Client Discord principal : connexion, synchronisation des commandes, événements."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import signal
import threading
from dataclasses import asdict
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from src.ai import build_router
from src.ai.gate import InferenceGate
from src.config import ConfigError, Settings, load_link_catalog, load_planning, load_server_layout, secret_values
from src.config.base import PROJECT_ROOT
from src.database import (
    AdminActionRepository,
    AIRequestRepository,
    BotErrorRepository,
    ChannelBindingRepository,
    Database,
    GitLabEventRepository,
    KeyValueRepository,
    ManagedMessageRepository,
    MeetingRepository,
)
from src.discord_bot.alerts import send_alert
from src.discord_bot.embeds import error_embed
from src.discord_bot.gateway import DiscordMessageGateway
from src.discord_bot.gitlab_sender import DiscordNotificationSender
from src.discord_bot.meeting_voice import MeetingVoice
from src.discord_bot.snapshot import snapshot_guild
from src.discord_bot.weekly_reports import WeeklyReportRunner
from src.database.github import GitHubDeliveryRepository
from src.database.project_deliveries import ProjectDeliveryRepository
from src.database.github_setup import GithubSetupRepository
from src.database.gitlab_setup import GitlabSetupRepository
from src.database.projects import ProjectRepository
from src.tracker.game_repo import LocalGitRepo, RepoSourceError
from src.github.dispatcher import GitHubDispatcher
from src.github.webhook import GitHubWebhookServer, create_github_app
from src.gitlab.api import GitLabAPI
from src.gitlab.dispatcher import DEFAULT_BRANCH_KEY, NotificationDispatcher
from src.notifications import NotificationQueue
from src.gitlab.rules import load_gitlab_rules
from src.gitlab.webhook import GitLabWebhookServer, create_webhook_app
from src.providers.dispatcher import ChannelLookupError, ProjectDispatcher
from src.providers.github_app import GitHubSetupFlow, build_flow
from src.providers.gitlab_oauth import GitLabSetupFlow, build_gitlab_flow
from src.providers.server import ProjectsHttpServer, create_projects_app
from src.services.ai_assistant import AIAssistant
from src.services.ai_worker import AIWorker
from src.services.meeting_minutes import JOB_KIND as MINUTES_JOB, MeetingMinutesService
from src.database.ai import AIConversationRepository, AIJobRepository, AIMinutesRepository
from src.database.conversation_memory import ConversationMemoryRepository
from src.services.alerts import Alert, AlertManager
from src.services.backup import BackupError, BackupInfo, create_backup, list_backups
from src.services.content import Announcement, EmbedField, MessagePayload, load_message_templates, render_message
from src.database.ideas import DebateRepository, IdeaRepository, TierListRepository
from src.database.meeting_recordings import MeetingRecordingRepository
from src.services.ideas import DebateService, IdeaService, TierListService, meeting_sections
from src.services.meeting_recording import MeetingRecordingService
from src.services.meetings import MeetingService
from src.services.project_assistant import ProjectAssistant
from src.services.repo_sync import RepoSyncService
from src.services.conversation import ConversationService
from src.services.tracker import DECISIONS, TrackerError, TrackerService
from src.services.tracker_sync import TrackerSync
from src.tracker.google import download_xlsx
from src.database.profiles import ProfileRepository
from src.services.context_manager import ContextManager, TokenCounter
from src.services.profiles import ProfileService
from src.services.dashboard import DASHBOARD_KEY, collect_dashboard, dashboard_fields
from src.services.monitoring import ErrorRecord, InteractionStats, RecentErrors
from src.services.permanent_messages import PermanentMessageService, SyncAction
from src.services.self_roles import SelfRoleCatalog, build_catalog
from src.services.server_structure import StructureReport, resolve_structure
from src.systemd_notify import notify as systemd_notify

log = logging.getLogger(__name__)

SETUP_CONFIRMED_KEY = "setup_confirmed_at"
ANNOUNCEMENT_KEY = "announcement"
# Identifiants des catégories retrouvées ou créées par /refonte (JSON « clé → identifiant »).
CATEGORY_BINDINGS_KEY = "category_bindings"
# Identifiants des rôles de la cible retrouvés ou créés par /refonte (JSON « clé → identifiant »),
# pour les futurs systèmes (votes, réunions, notifications, auto-attribution).
ROLE_BINDINGS_KEY = "role_bindings"
# Empreintes des commandes slash déjà envoyées à Discord (évite une synchronisation à chaque redémarrage) :
# commandes globales (tous les serveurs), puis commandes de l'espace d'équipe (serveur principal seulement).
COMMANDS_SYNC_GLOBAL_KEY = "commands_sync_hash:global"
COMMANDS_SYNC_HOME_KEY = "commands_sync_hash:home"
# Serveur où les commandes de l'espace d'équipe ont été envoyées la dernière fois (à retirer s'il change).
COMMANDS_HOME_GUILD_KEY = "commands_home_guild"
# Serveur principal choisi depuis Discord (/setup serveur-principal) quand DISCORD_GUILD_ID est vide.
HOME_GUILD_KEY = "home_guild_id"
# Serveur sur lequel l'espace d'équipe (/admin action:installer, /refonte) a été installé.
TEAM_SPACE_GUILD_KEY = "team_space_guild_id"
# Commandes de l'espace d'équipe : elles lisent ou modifient des données d'UN seul serveur (messages
# permanents, structure, projet GitLab du .env, documents de l'équipe). Elles ne sont envoyées à Discord
# que pour le serveur principal ; partout ailleurs, elles n'apparaissent pas.
HOME_ONLY_COMMANDS = ("admin", "refonte", "ia", "activite", "roles", "suivi", "samae", "profil")
EXTENSIONS = (
    "src.discord_bot.cogs.general",
    "src.discord_bot.cogs.activity",
    "src.discord_bot.cogs.ai",
    "src.discord_bot.cogs.meetings",
    "src.discord_bot.cogs.admin",
    "src.discord_bot.cogs.redesign",
    "src.discord_bot.cogs.welcome",
    "src.discord_bot.cogs.projects",
    "src.discord_bot.cogs.setup",
    "src.discord_bot.cogs.ideas",
    "src.discord_bot.cogs.tracker",
    "src.discord_bot.cogs.assistant",
    "src.discord_bot.cogs.profiles",
    "src.discord_bot.cogs.conversation",
)
# Délai avant de recréer un message permanent supprimé (regroupe les suppressions en rafale).
RECREATE_DELAY_SECONDS = 5.0
# Délai entre un événement GitLab et l'actualisation du tableau de bord (regroupe les rafales).
DASHBOARD_DEBOUNCE_SECONDS = 15.0
# Vérification périodique du tableau de bord (les statistiques « 7 jours » glissent avec le temps).
DASHBOARD_REFRESH_SECONDS = 30 * 60
# Nettoyage de l'historique (durée : HISTORY_RETENTION_DAYS).
PURGE_INTERVAL_SECONDS = 24 * 60 * 60
# Fichier de vie (contrôle de santé Docker) : réécrit à cet intervalle.
HEARTBEAT_SECONDS = 60


class SaeBot(commands.Bot):
    def __init__(self, settings: Settings, database: Database, *, errors: RecentErrors | None = None) -> None:
        # Intents par défaut : ni contenu des messages, ni présences. Le seul intent privilégié possible est
        # « membres », demandé uniquement si l'accueil des nouveaux membres est activé (WELCOME_ON_JOIN).
        intents = discord.Intents.default()
        intents.members = settings.welcome_on_join
        # Messages des salons (intent NON privilégié) : sans « contenu des messages », Discord ne transmet que le
        # texte des messages qui mentionnent le bot, ce qui suffit à l'assistant (ASSISTANT_ON_MENTION).
        intents.guild_messages = True
        # Intent privilégié « Message Content » (à activer aussi sur le portail), dans deux cas seulement :
        # compte rendu hebdomadaire (1.21.0, salon #comptes-rendus) et conversation continue dans les fils ouverts par
        # Samae (1.24.0, AI_THREADS_ENABLED=true). L'un n'active jamais l'autre.
        intents.message_content = settings.message_content_needed
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            # Protection globale : aucun message du bot ne peut notifier @everyone, un rôle ou un membre.
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.database = database
        self.messages_repo = ManagedMessageRepository(database)
        self.bindings_repo = ChannelBindingRepository(database)
        self.state_repo = KeyValueRepository(database)
        self.admin_log = AdminActionRepository(database)
        self._home_commands: dict[str, app_commands.Command | app_commands.Group] = {}
        self.gateway = DiscordMessageGateway(self)
        self.gitlab_events_repo = GitLabEventRepository(database)
        self.bot_errors_repo = BotErrorRepository(database)
        self.alerts = AlertManager(self.bot_errors_repo)
        self.ai_requests_repo = AIRequestRepository(database)
        # Gestionnaire de réunions (1.14.0) : idées, tier lists, débats (règles dans services.ideas).
        self.ideas_repo = IdeaRepository(database)
        self.tierlists_repo = TierListRepository(database)
        self.debates_repo = DebateRepository(database)
        self.ideas = IdeaService(self.ideas_repo)
        self.tierlists = TierListService(self.tierlists_repo, self.ideas_repo)
        self.debates = DebateService(self.debates_repo, self.ideas_repo, self.tierlists_repo, on_decided=self._record_debate_decision)
        # Suivi du projet (classeur Excel) : fichiers dans <dossier de la base>/tracker, sauvegardes dans backups/suivi.
        self.tracker = TrackerService(database, settings.database_path.parent / "tracker", backup_dir=settings.backup_dir,
                                      workbook_path=settings.tracker_workbook_path or None)
        # Profils des membres et Context Manager (1.23.0) : ce que l'IA lit est choisi dans un budget de jetons.
        self.profiles = ProfileService(ProfileRepository(database))
        tokenizer = Path(settings.ai_tokenizer_path)
        self.context = ContextManager(TokenCounter(tokenizer if tokenizer.is_absolute() else PROJECT_ROOT / tokenizer),
                                      settings.ai_context_tokens)
        # Synchronisation du suivi avec le dépôt du jeu (1.15.0) : le dépôt Git local (GAME_REPO_PATH, sans Internet) ;
        # à défaut, et seulement à la demande, l'API GitHub (GITHUB_SYNC_REPOSITORY). Jamais de GitHub implicite.
        self.repo_sync = RepoSyncService(
            database, self.tracker,
            "" if settings.game_repo_path else settings.github_sync_repository,
            token=settings.github_sync_token, guild_id=lambda: self.home_guild_id,
            source=LocalGitRepo(settings.game_repo_path) if settings.game_repo_path else None,
        )
        # Samae 2.0 : réunions (règles et permissions dans services.meetings) ; le compte rendu reprend
        # les idées, tier lists et débats rattachés à la réunion.
        self.meetings = MeetingService(
            MeetingRepository(database),
            extra_sections=lambda detail: meeting_sections(
                detail.meeting.id, detail.meeting.guild_id, self.ideas_repo, self.tierlists_repo, self.debates_repo
            ),
        )
        # Enregistrement vocal des réunions (1.18.0) : règles dans services.meeting_recording ; pont vers le moteur
        # vocal (voice-engine/) démarré dans setup_hook (None si MEETING_VOICE_ENABLED n'est pas à true ou en cas d'erreur).
        self.meeting_recordings = MeetingRecordingService(MeetingRecordingRepository(database), self.meetings)
        self.meeting_voice: MeetingVoice | None = None
        self.meeting_voice_error: str | None = None
        # IA (lot 3, IA locale 1.20.0) : un fournisseur par tâche (src/ai/routing.py), local par défaut, jamais
        # d'API externe pour les réunions. Aucun appel n'est fait au démarrage.
        self.ai_router = build_router(settings)
        self.ai_gate = InferenceGate()  # un seul calcul local à la fois, /ia avant les tâches de fond
        self.ai_provider = self.ai_router.for_task("question") if self.ai_router.enabled else None
        self.assistant = (
            AIAssistant(
                self.ai_provider,
                self.ai_requests_repo,
                daily_limit=settings.ai_daily_limit,
                cooldown_seconds=settings.ai_cooldown_seconds,
                secrets=secret_values(),
                router=self.ai_router,
                gate=self.ai_gate,
            )
            if self.ai_router.enabled
            else None
        )
        # File de tâches IA et comptes rendus de réunion (1.20.0) : worker démarré seulement si AI_MINUTES_ENABLED=true.
        self.ai_jobs_repo = AIJobRepository(database)
        self.ai_minutes_repo = AIMinutesRepository(database)
        self.ai_conversations = AIConversationRepository(database)
        # Conversation continue dans les fils et synchronisation du Google Sheet (1.24.0, docs/conversation.md).
        self.conversation_memory = ConversationMemoryRepository(database)
        self.tracker_sync = TrackerSync(
            self.tracker, self.state_repo, self.conversation_memory,
            lambda: download_xlsx(settings.tracker_google_sheet), interval_minutes=settings.tracker_sync_minutes or 10,
        )
        self.conversation = (
            ConversationService(self.ai_conversations, self.conversation_memory, self.assistant, self.tracker,
                                self.knowledge_passages, freshness=self.tracker_sync.freshness_note)
            if self.assistant is not None and settings.conversation_threads_enabled else None
        )
        self.meeting_minutes = MeetingMinutesService(
            self.meetings, self.meeting_recordings.repo, self.ai_minutes_repo, self.ai_jobs_repo,
            lambda: self.ai_router.for_task("compte_rendu"), gate=self.ai_gate,
            max_attempts=settings.ai_job_max_attempts, secrets=secret_values(),
        )
        self.ai_worker: AIWorker | None = None
        # Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0) : tâche démarrée seulement si WEEKLY_REPORTS_ENABLED=true.
        self.weekly_reports = WeeklyReportRunner(self)
        # Assistant de projet (/samae) : fonctionne sans IA ; l'IA, si configurée, ne sert qu'aux questions libres.
        self.project_assistant = ProjectAssistant(
            meetings=self.meetings.repo, ideas=self.ideas_repo, tierlists=self.tierlists_repo, debates=self.debates_repo,
            tracker=self.tracker, ai=self.assistant, passages=self.knowledge_passages,
        )
        # API GitLab en lecture seule (/ia action:relecture) : None sans GITLAB_ACCESS_TOKEN et GITLAB_PROJECT_ID.
        self.gitlab_api = (
            GitLabAPI(settings.gitlab_base_url, settings.gitlab_access_token, settings.gitlab_project_id)
            if settings.gitlab_api_enabled
            else None
        )
        self.gitlab_server: GitLabWebhookServer | None = None
        self.gitlab_error: str | None = None
        # Webhooks GitHub (dépôt du jeu) : indépendants de GitLab.
        self.github_deliveries_repo = GitHubDeliveryRepository(database)
        self.github_server: GitHubWebhookServer | None = None
        self.github_error: str | None = None
        # Projets suivis (/projet) : un serveur Discord ne voit que les siens.
        self.projects_repo = ProjectRepository(database)
        # Réception commune des projets enregistrés (étape B3) : désactivée sans PROJECTS_HTTP_ENABLED.
        self.project_deliveries_repo = ProjectDeliveryRepository(database)
        self.projects_server: ProjectsHttpServer | None = None
        self.projects_error: str | None = None
        self._projects_task: asyncio.Task | None = None
        # Connexion des projets GitHub (étape B4) : None tant que la GitHub App n'est pas configurée.
        self.github_setup_repo = GithubSetupRepository(database)
        self.github_setup: GitHubSetupFlow | None = (
            build_flow(settings, self.github_setup_repo) if settings.github_app_enabled else None
        )
        # Connexion des projets GitLab (étape B5) : None tant que l'application OAuth GitLab n'est pas configurée.
        self.gitlab_setup_repo = GitlabSetupRepository(database)
        self.gitlab_setup: GitLabSetupFlow | None = (
            build_gitlab_flow(
                settings, self.gitlab_setup_repo, self.projects_repo, on_linked=self.record_gitlab_link, home_guild_id=lambda: self.home_guild_id
            )
            if settings.gitlab_app_enabled
            else None
        )
        self._github_task: asyncio.Task | None = None
        self.errors = errors or RecentErrors()
        self.errors.add_listener(self._on_error)
        self.interaction_stats = InteractionStats()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None
        self._dashboard_task: asyncio.Task | None = None
        self._maintenance_task: asyncio.Task | None = None
        self._alert_tasks: set[asyncio.Task] = set()
        self._background: list[asyncio.Task] = []
        # Un seul verrou pour toutes les opérations sur les messages permanents (voir permanent_messages).
        self.messages_lock = asyncio.Lock()
        # Une seule refonte du serveur à la fois (/refonte).
        self.redesign_lock = asyncio.Lock()
        self._recreate_tasks: dict[str, asyncio.Task] = {}
        self._gitlab_task: asyncio.Task | None = None
        # Files d'envoi des notifications : gardées pour les arrêter proprement (close).
        self._gitlab_queue: NotificationQueue | None = None
        self._github_queue: NotificationQueue | None = None
        self._projects_queue: NotificationQueue | None = None
        self.started_at = dt.datetime.now(dt.UTC)
        self._startup_done = False

    def _record_debate_decision(self, debate, actor) -> None:
        """Décision confirmée par un administrateur : ajoutée aux DECISIONS du suivi (déjà validée par un humain)."""
        if debate.guild_id is None or debate.guild_id != self.home_guild_id:
            return
        try:
            self.tracker.propose_add(
                DECISIONS, actor, title=debate.decision or "", description=f"Débat Samae #{debate.id} : {debate.title}",
                reason=f"débat #{debate.id}", validated_by=actor,
            )
        except TrackerError:
            log.info("Décision du débat %s non reportée au suivi (classeur non importé ou onglet absent)", debate.id)
        except Exception:
            log.exception("Impossible de reporter la décision du débat %s au suivi", debate.id)

    # --- Cycle de vie ------------------------------------------------------

    async def setup_hook(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop_thread = threading.get_ident()
        self._install_signal_handlers()
        self.purge_history()
        self._background.append(asyncio.create_task(self._heartbeat_loop(), name="heartbeat"))
        if self.assistant is not None:  # vocabulaire du modèle chargé une fois, hors de la boucle (~1 s)
            self._background.append(asyncio.create_task(asyncio.to_thread(self.context.counter.load), name="vocabulaire"))
        if self.settings.backup_interval_hours:
            self._background.append(asyncio.create_task(self._backup_loop(), name="backups"))
        if self.settings.tracker_sync_enabled:
            self._background.append(asyncio.create_task(self._tracker_sync_loop(), name="synchro-suivi"))
        for extension in EXTENSIONS:
            await self.load_extension(extension)
        await self.sync_commands()
        await self.start_gitlab_webhooks()
        await self.start_github_webhooks()
        await self.start_project_reception()
        await self.start_meeting_voice()
        self.start_ai_worker()
        self.start_weekly_reports()

    def commands_fingerprint(self, guild: discord.abc.Snowflake | None) -> str:
        """Empreinte de ce qui serait envoyé à Discord : change dès qu'une commande, une option ou un texte change."""
        payload = [command.to_dict(self.tree) for command in self.tree.get_commands(guild=guild)]
        raw = json.dumps({"app": self.application_id, "guild": guild.id if guild else None, "commands": payload}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def split_commands(self) -> dict[str, app_commands.Command | app_commands.Group]:
        """Range les commandes de l'espace d'équipe à part : elles ne sont envoyées qu'au serveur principal."""
        for name in HOME_ONLY_COMMANDS:
            command = self.tree.get_command(name)
            if command is not None:
                self.tree.remove_command(name)
                self._home_commands[name] = command
        home = self.home_guild_id
        if home is not None:
            target = discord.Object(id=home)
            self.tree.clear_commands(guild=target)
            for command in self._home_commands.values():
                self.tree.add_command(command, guild=target)
        return self._home_commands

    async def sync_commands(self, *, force: bool = False) -> int | None:
        """Synchronise les commandes slash avec Discord, seulement si elles ont changé.

        * Commandes **globales** (réunions, /projet, /aide, /etat, /setup) : visibles sur tous les
          serveurs où le bot est invité, sans aucun identifiant à configurer.
        * Commandes de l'**espace d'équipe** (HOME_ONLY_COMMANDS) : envoyées au serveur principal seulement
          (et retirées de l'ancien serveur principal s'il a changé).

        Discord limite le nombre de synchronisations : chaque envoi n'a lieu que si l'empreinte a changé
        (jamais à chaque démarrage). Retourne le nombre de commandes envoyées, 0 si rien n'a changé,
        ``None`` en cas d'échec (les commandes déjà enregistrées restent alors utilisables).
        """
        self.split_commands()
        home = self.home_guild_id
        sent = 0
        try:
            fingerprint = self.commands_fingerprint(None)
            if force or self.state_repo.get(COMMANDS_SYNC_GLOBAL_KEY) != fingerprint:
                synced = await self.tree.sync()
                self.state_repo.set(COMMANDS_SYNC_GLOBAL_KEY, fingerprint)
                sent += len(synced)
                log.info("%d commandes slash globales synchronisées (tous les serveurs)", len(synced))
            previous = self.state_repo.get(COMMANDS_HOME_GUILD_KEY)
            if previous and previous.isdigit() and int(previous) != home:
                old = discord.Object(id=int(previous))
                self.tree.clear_commands(guild=old)
                await self.tree.sync(guild=old)  # liste vide : l'ancien serveur principal perd l'espace d'équipe
                self.state_repo.set(COMMANDS_HOME_GUILD_KEY, "")
                self.state_repo.set(COMMANDS_SYNC_HOME_KEY, "")
                log.info("Commandes de l'espace d'équipe retirées de l'ancien serveur principal %s", previous)
            if home is not None:
                target = discord.Object(id=home)
                fingerprint = self.commands_fingerprint(target)
                if force or self.state_repo.get(COMMANDS_SYNC_HOME_KEY) != fingerprint or previous != str(home):
                    synced = await self.tree.sync(guild=target)
                    self.state_repo.set(COMMANDS_SYNC_HOME_KEY, fingerprint)
                    self.state_repo.set(COMMANDS_HOME_GUILD_KEY, str(home))
                    sent += len(synced)
                    log.info("%d commandes de l'espace d'équipe synchronisées sur le serveur principal %s", len(synced), home)
        except discord.HTTPException as exc:
            log.error(
                "Synchronisation des commandes slash impossible (HTTP %s) : les commandes déjà connues de Discord "
                "restent utilisables, nouvel essai au prochain démarrage.",
                getattr(exc, "status", "?"),
            )
            return None
        if not sent:
            log.info("Commandes slash inchangées depuis la dernière synchronisation : rien à envoyer à Discord")
        return sent

    async def start_gitlab_webhooks(self) -> None:
        """Démarre la V2 si elle est configurée. Une erreur ici n'empêche jamais la V1 de fonctionner."""
        if self.settings.gitlab_config_error:
            self.gitlab_error = f"configuration invalide : {self.settings.gitlab_config_error}"
            log.error("Webhooks GitLab désactivés, %s", self.gitlab_error)
            return
        if not self.settings.gitlab_webhooks_enabled:
            log.info("Webhooks GitLab désactivés : GITLAB_WEBHOOK_SECRET n'est pas défini.")
            return
        try:
            await self._start_gitlab_webhooks()
        except ConfigError as exc:
            self.gitlab_error = str(exc)
            log.error("Webhooks GitLab désactivés : %s", exc)
        except Exception as exc:
            self.gitlab_error = f"erreur inattendue au démarrage ({type(exc).__name__}), voir logs/bot.log"
            log.exception("Webhooks GitLab désactivés : erreur inattendue au démarrage")
        if self.gitlab_error and self.gitlab_server is not None:
            await self.gitlab_server.stop()

    async def _start_gitlab_webhooks(self) -> None:
        rules = load_gitlab_rules(channel_keys=load_server_layout().channels.keys())
        dispatcher = NotificationDispatcher(
            self.gitlab_events_repo,
            rules,
            DiscordNotificationSender(self),
            self.bindings_repo.get_all,
            wait_until_ready=self.wait_until_ready,
            state=self.state_repo,
            on_event=self.schedule_dashboard_refresh,
        )
        app = create_webhook_app(
            secret=self.settings.gitlab_webhook_secret,
            project_id=self.settings.gitlab_project_id,
            dispatcher=dispatcher,
        )
        # Remise en file AVANT d'ouvrir le port : un webhook reçu entre les deux serait sinon mis en file deux fois.
        dispatcher.restore_pending()
        self.gitlab_server = GitLabWebhookServer(app, self.settings.webhook_host, self.settings.webhook_port)
        if not await self.gitlab_server.start():
            self.gitlab_error = self.gitlab_server.error
            return
        self._gitlab_queue = dispatcher
        self._gitlab_task = asyncio.create_task(dispatcher.run(), name="gitlab-notifications")
        self._gitlab_task.add_done_callback(self._on_gitlab_task_done)

    def _on_gitlab_task_done(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self.gitlab_error = "la tâche d'envoi des notifications s'est arrêtée, voir logs/bot.log"
            log.error("Tâche des notifications GitLab arrêtée", exc_info=task.exception())

    async def start_github_webhooks(self) -> None:
        """Démarre les webhooks GitHub s'ils sont configurés. Une erreur ici n'arrête jamais le reste du bot."""
        if self.settings.github_config_error:
            self.github_error = f"configuration invalide : {self.settings.github_config_error}"
            log.error("Webhooks GitHub désactivés, %s", self.github_error)
            return
        if not self.settings.github_webhooks_enabled:
            log.info("Webhooks GitHub désactivés : GITHUB_WEBHOOK_SECRET n'est pas défini.")
            return
        try:
            await self._start_github_webhooks()
        except Exception as exc:
            self.github_error = f"erreur inattendue au démarrage ({type(exc).__name__}), voir logs/bot.log"
            log.exception("Webhooks GitHub désactivés : erreur inattendue au démarrage")
        if self.github_error and self.github_server is not None:
            await self.github_server.stop()

    async def _start_github_webhooks(self) -> None:
        dispatcher = GitHubDispatcher(
            self.github_deliveries_repo,
            DiscordNotificationSender(self),
            self.bindings_repo.get_all,
            wait_until_ready=self.wait_until_ready,
        )
        app = create_github_app(
            secret=self.settings.github_webhook_secret,
            repository=self.settings.github_repository,
            dispatcher=dispatcher,
        )
        dispatcher.restore_pending()  # avant d'ouvrir le port (voir _start_gitlab_webhooks)
        self.github_server = GitHubWebhookServer(app, self.settings.github_webhook_host, self.settings.github_webhook_port)
        if not await self.github_server.start():
            self.github_error = self.github_server.error
            return
        self._github_queue = dispatcher
        self._github_task = asyncio.create_task(dispatcher.run(), name="github-notifications")
        self._github_task.add_done_callback(self._on_github_task_done)

    def _on_github_task_done(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self.github_error = "la tâche d'envoi des notifications GitHub s'est arrêtée, voir logs/bot.log"
            log.error("Tâche des notifications GitHub arrêtée", exc_info=task.exception())

    async def start_project_reception(self) -> None:
        """Démarre la réception commune des projets (127.0.0.1). Une erreur ici n'arrête jamais le reste du bot."""
        if self.settings.projects_http_error:
            self.projects_error = f"configuration invalide : {self.settings.projects_http_error}"
            log.error("Réception des projets désactivée, %s", self.projects_error)
            return
        if not self.settings.projects_http_enabled:
            log.info("Réception des projets désactivée : PROJECTS_HTTP_ENABLED n'est pas à true.")
            return
        try:
            dispatcher = ProjectDispatcher(
                self.projects_repo,
                self.project_deliveries_repo,
                DiscordNotificationSender(self),
                self.channel_guild_id,
                wait_until_ready=self.wait_until_ready,
            )
            app = create_projects_app(
                github_secret=self.settings.github_app_webhook_secret,
                projects=self.projects_repo,
                dispatcher=dispatcher,
                github_setup=self.github_setup,
                gitlab_setup=self.gitlab_setup,
            )
            dispatcher.restore_pending()  # avant d'ouvrir le port (voir _start_gitlab_webhooks)
            self.projects_server = ProjectsHttpServer(app, self.settings.projects_http_host, self.settings.projects_http_port)
            if not await self.projects_server.start():
                self.projects_error = self.projects_server.error
                return
            self._projects_queue = dispatcher
            self._projects_task = asyncio.create_task(dispatcher.run(), name="project-notifications")
            self._projects_task.add_done_callback(self._on_projects_task_done)
        except Exception as exc:
            self.projects_error = f"erreur inattendue au démarrage ({type(exc).__name__}), voir logs/bot.log"
            log.exception("Réception des projets désactivée : erreur inattendue au démarrage")
            if self.projects_server is not None:
                await self.projects_server.stop()

    async def start_meeting_voice(self) -> None:
        """Démarre le pont vocal des réunions. Une erreur ici n'arrête jamais le reste du bot."""
        # Un enregistrement resté actif ne l'est plus : Samae a redémarré, sa session vocale est perdue.
        for recording in self.meeting_recordings.interrupt_leftovers():
            log.warning("Enregistrement %s (réunion %s) marqué interrompu : Samae a redémarré", recording.id, recording.meeting_id)
        if self.settings.meeting_voice_error:
            self.meeting_voice_error = f"configuration invalide : {self.settings.meeting_voice_error}"
            log.error("Enregistrement des réunions désactivé, %s", self.meeting_voice_error)
            return
        if not self.settings.meeting_voice_enabled:
            log.info("Enregistrement des réunions désactivé : MEETING_VOICE_ENABLED n'est pas à true.")
            return
        voice = MeetingVoice(self, self.meeting_recordings, host=self.settings.meeting_voice_host,
                             port=self.settings.meeting_voice_port, token=self.settings.meeting_voice_token)
        try:
            started = await voice.start()
        except Exception as exc:
            self.meeting_voice_error = f"erreur inattendue au démarrage ({type(exc).__name__}), voir logs/bot.log"
            log.exception("Enregistrement des réunions désactivé : erreur inattendue au démarrage du pont vocal")
            return
        if not started:
            self.meeting_voice_error = voice.bridge.error
            return
        self.meeting_voice = voice

    def start_ai_worker(self) -> None:
        """Worker des comptes rendus IA (1.20.0) : seulement si AI_MINUTES_ENABLED=true et un modèle local configuré."""
        if not self.settings.ai_minutes_enabled or self.ai_router.for_task("compte_rendu") is None:
            log.info("Comptes rendus IA désactivés (AI_MINUTES_ENABLED=false ou pas de modèle local).")
            return
        from src.discord_bot.ai_minutes_ui import deliver_draft, deliver_pending_drafts

        async def minutes(job, progress):
            return f"minutes:{await self.meeting_minutes.generate(job, progress)}"

        async def done(job, result):
            if result and result.startswith("minutes:"):
                await deliver_draft(self, int(result.split(":", 1)[1]))

        self.ai_worker = AIWorker(
            self.ai_jobs_repo, {MINUTES_JOB: minutes},
            is_recording=lambda: self.meeting_recordings.active() is not None,
            scan=self.meeting_minutes.enqueue_ready, on_done=done,
        )
        self.ai_worker.start()
        self._background.append(asyncio.create_task(deliver_pending_drafts(self), name="ai-minutes-pending"))
        log.info("Comptes rendus IA activés (modèle local %s).", self.settings.ai_local_model or self.settings.ai_model)

    def start_weekly_reports(self) -> None:
        """Compte rendu hebdomadaire (1.21.0) : vérification du créneau toutes les 10 minutes, une fois le bot prêt."""
        if not self.settings.weekly_reports_enabled:
            if self.settings.weekly_reports_error:
                log.warning("Compte rendu hebdomadaire désactivé : %s", self.settings.weekly_reports_error)
            return
        try:
            self.weekly_reports.start()
        except Exception:
            log.exception("Compte rendu hebdomadaire : démarrage impossible (le reste du bot fonctionne)")
            return
        log.info("Compte rendu hebdomadaire activé (salon %s).", self.settings.weekly_reports_channel)

    def _on_projects_task_done(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self.projects_error = "la tâche d'envoi des notifications des projets s'est arrêtée, voir logs/bot.log"
            log.error("Tâche des notifications des projets arrêtée", exc_info=task.exception())

    async def channel_guild_id(self, channel_id: int) -> int | None:
        """Serveur Discord d'un salon (None s'il est introuvable) : revérifié avant chaque envoi d'un projet."""
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.InvalidData):
                return None
            except discord.HTTPException as exc:
                # Erreur passagère (Discord indisponible, limite de débit) : à réessayer, pas « salon introuvable ».
                raise ChannelLookupError(f"salon {channel_id} : HTTP {exc.status}") from exc
        guild = getattr(channel, "guild", None)
        return getattr(guild, "id", None)

    async def close(self) -> None:
        tasks = [*self._recreate_tasks.values(), *self._alert_tasks, *self._background, self._dashboard_task, self._maintenance_task]
        for task in tasks:
            if task is not None:
                task.cancel()
        self._recreate_tasks.clear()
        self._alert_tasks.clear()
        self._background.clear()
        self._dashboard_task = self._maintenance_task = None
        self.weekly_reports.stop()  # un passage coupé sera noté « interrupted » au démarrage suivant
        if self.ai_worker is not None:  # une tâche coupée reste « running » et sera reprise au redémarrage
            await self.ai_worker.stop()
            self.ai_worker = None
        if self.meeting_voice is not None:  # quitte le salon vocal et note l'enregistrement interrompu
            try:
                await self.meeting_voice.stop()
            except Exception:
                log.warning("Arrêt du pont vocal incomplet", exc_info=True)
            self.meeting_voice = None
        # Ports fermés d'abord (plus aucun nouvel événement), puis files arrêtées en laissant finir l'envoi
        # en cours : un message déjà parti sur Discord mais pas encore noté « sent » serait renvoyé au redémarrage.
        for server in (self.gitlab_server, self.github_server, self.projects_server):
            if server is not None:
                await server.stop()
        await asyncio.gather(
            *(
                _stop_queue(queue, task)
                for queue, task in (
                    (self._gitlab_queue, self._gitlab_task),
                    (self._github_queue, self._github_task),
                    (self._projects_queue, self._projects_task),
                )
            )
        )
        self._gitlab_task = self._github_task = self._projects_task = None
        for client in (*self.ai_router.providers(), self.gitlab_api):
            if client is not None:
                try:
                    await client.close()
                except Exception:
                    log.warning("Fermeture d'un client externe impossible", exc_info=True)
        await super().close()

    async def on_ready(self) -> None:
        log.info("Connecté en tant que %s (id %s)", self.user, self.user.id if self.user else "?")
        if self._startup_done:
            return  # on_ready peut être appelé plusieurs fois (reconnexions)
        self._startup_done = True
        self._maintenance_task = asyncio.create_task(self._maintenance_loop(), name="maintenance")
        guilds = list(self.guilds)
        log.info("Bot présent sur %d serveur(s) : %s", len(guilds), ", ".join(f"{g.name} ({g.id})" for g in guilds[:10]) or "aucun")
        if not guilds:
            log.warning("Le bot n'est sur aucun serveur : invitez-le avec le lien de docs/installation.md (étape 2).")
        home = self.home_guild_id
        if home is None:
            log.info(
                "Aucun serveur principal : les réunions, /projet et /aide fonctionnent partout. Pour l'espace "
                "d'équipe (messages permanents, /refonte, /ia), le propriétaire du bot peut lancer /setup serveur-principal."
            )
            return
        self.adopt_orphan_meetings()
        guild = self.target_guild
        if guild is None:
            log.error(
                "Le bot n'est pas présent sur son serveur principal %s (DISCORD_GUILD_ID ou /setup serveur-principal) : "
                "invitez-le, ou videz DISCORD_GUILD_ID. Le reste du bot fonctionne normalement.",
                home,
            )
            return
        conflict = self.team_space_conflict
        if conflict is not None:
            log.error(
                "L'espace d'équipe a été installé sur le serveur %s, qui n'est plus le serveur principal (%s) : rien n'est "
                "actualisé automatiquement. Lancez /setup serveur-principal reinitialiser:True sur le nouveau serveur.",
                conflict, home,
            )
            return
        try:
            report = self.resolve_structure(guild)
        except ConfigError as exc:
            log.error("%s", exc)
            return
        for problem in report.problems:
            log.warning("Salon « %s » : %s", problem.spec.name, problem.note or problem.status)
        for missing in report.missing_categories:
            log.warning("Catégorie « %s » : %s", missing.spec.name, missing.note)
        expected = [res for res in report.channels if report.in_profile(res.spec)]
        log.info(
            "Structure : %d/%d salons utilisables (profil %s)",
            sum(1 for res in expected if res.usable), len(expected), report.profile or "unique",
        )
        if self.settings.auto_refresh_on_startup and self.setup_confirmed_at:
            await self._refresh_on_startup(report)
        if self.settings.alerts_channel and self.settings.alerts_channel not in report.bindings:
            log.warning(
                "Alertes désactivées : le salon ALERTS_CHANNEL=%s n'est pas associé (clé de config/server.toml, puis /admin action:installer).",
                self.settings.alerts_channel,
            )

    async def _refresh_on_startup(self, report: StructureReport) -> None:
        try:
            results = await self.build_message_service().sync(report.bindings)
        except ConfigError as exc:
            log.error("Messages permanents non actualisés : %s", exc)
            return
        changed = [r for r in results if r.action is not SyncAction.UNCHANGED]
        log.info("Actualisation au démarrage : %d message(s) modifié(s) sur %d", len(changed), len(results))

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        self.handle_deleted_messages([payload.message_id])

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        self.handle_deleted_messages(payload.message_ids)

    def handle_deleted_messages(self, message_ids) -> list[str]:
        """Recrée (après un court délai) les messages permanents supprimés à la main.

        Les suppressions faites par le bot lui-même (déplacement, reconstruction) ne déclenchent rien :
        la base désigne déjà le nouveau message au moment où l'ancien est supprimé.
        """
        keys = []
        for message_id in message_ids:
            managed = self.messages_repo.get_by_message_id(message_id)
            if managed is None:
                continue
            keys.append(managed.key)
            if not (self.settings.auto_recreate_deleted and self.setup_confirmed_at):
                log.warning("Le message permanent « %s » a été supprimé. Utilisez /admin action:actualiser pour le recréer.", managed.key)
                continue
            if managed.key in self._recreate_tasks and not self._recreate_tasks[managed.key].done():
                continue
            log.warning("Le message permanent « %s » a été supprimé : il va être recréé.", managed.key)
            task = asyncio.create_task(self._recreate_later(managed.key), name=f"recreate-{managed.key}")
            self._recreate_tasks[managed.key] = task
        return keys

    async def _recreate_later(self, key: str) -> None:
        try:
            await asyncio.sleep(RECREATE_DELAY_SECONDS)
            guild = self.target_guild
            if guild is None:
                return
            report = self.resolve_structure(guild)
            results = await self.build_message_service().sync(report.bindings, keys=[key])
            for result in results:
                log.info("Message permanent %s après suppression : %s %s", key, result.action, result.detail)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Impossible de recréer le message permanent %s", key)
        finally:
            self._recreate_tasks.pop(key, None)

    # --- Tableau de bord ------------------------------------------------------

    def schedule_dashboard_refresh(self, delay: float = DASHBOARD_DEBOUNCE_SECONDS) -> bool:
        """Actualise le tableau de bord après ``delay`` secondes ; une rafale d'événements = une seule mise à jour."""
        if self._dashboard_task is not None and not self._dashboard_task.done():
            return False
        self._dashboard_task = asyncio.create_task(self._refresh_dashboard_later(delay), name="dashboard-refresh")
        return True

    async def _refresh_dashboard_later(self, delay: float) -> None:
        await asyncio.sleep(delay)
        await self.refresh_dashboard()

    async def refresh_dashboard(self) -> str | None:
        """Met à jour le message du tableau de bord sur place. Retourne l'action effectuée, ou ``None``."""
        if not self.setup_confirmed_at or self.target_guild is None:
            return None
        try:
            report = self.resolve_structure(self.target_guild)
            results = await self.build_message_service().sync(report.bindings, keys=[DASHBOARD_KEY])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Impossible d'actualiser le tableau de bord")
            return None
        for result in results:
            if result.action is not SyncAction.UNCHANGED:
                log.info("Tableau de bord : %s %s", result.action, result.detail)
        return str(results[0].action) if results else None

    def dashboard_fields(self) -> list[EmbedField]:
        data = collect_dashboard(
            self.gitlab_events_repo,
            default_branch=self.state_repo.get(DEFAULT_BRANCH_KEY),
            gitlab_enabled=self.settings.gitlab_webhooks_enabled,
        )
        return dashboard_fields(data)

    # --- Maintenance -------------------------------------------------------------

    async def _maintenance_loop(self) -> None:
        elapsed = 0
        since_sync = 0
        sync_every = self.settings.github_sync_interval_minutes * 60
        while True:
            await asyncio.sleep(DASHBOARD_REFRESH_SECONDS)
            elapsed += DASHBOARD_REFRESH_SECONDS
            since_sync += DASHBOARD_REFRESH_SECONDS
            try:
                if elapsed >= PURGE_INTERVAL_SECONDS:
                    elapsed = 0
                    self.purge_history()
                if sync_every and since_sync >= sync_every and self.repo_sync.local and not self.repo_sync.running:
                    since_sync = 0
                    await self._periodic_sync()
                await self.refresh_dashboard()
            except asyncio.CancelledError:
                raise
            except Exception:  # la boucle de maintenance ne doit jamais s'arrêter
                log.exception("Erreur pendant la maintenance périodique")

    async def _periodic_sync(self) -> None:
        """Synchronisation automatique du dépôt LOCAL (GITHUB_SYNC_INTERVAL_MINUTES) : silencieuse, jamais distante ;
        les propositions attendent /suivi action:valider."""
        try:
            result = await self.repo_sync.sync()
        except RepoSourceError as exc:
            log.warning("Synchronisation automatique du dépôt impossible : %s", exc)
            return
        if result.proposals:
            log.info("Synchronisation du dépôt : %d proposition(s) de statut à valider (/suivi action:en-attente)", len(result.proposals))

    def purge_history(self) -> dict[str, int]:
        """Oublie l'historique plus ancien que HISTORY_RETENTION_DAYS (jamais moins de 30 jours)."""
        days = self.settings.history_retention_days
        purged: dict[str, int] = {}
        for label, repository in (
            ("événement(s) GitLab", self.gitlab_events_repo),
            ("livraison(s) GitHub", self.github_deliveries_repo),
            ("livraison(s) des projets", self.project_deliveries_repo),
            ("action(s) d'administration", self.admin_log),
            ("erreur(s)", self.bot_errors_repo),
            ("demande(s) à l'IA", self.ai_requests_repo),
        ):
            try:
                purged[label] = repository.purge_older_than(days)
            except Exception:  # un nettoyage raté ne doit pas empêcher le bot de démarrer
                log.exception("Nettoyage de l'historique impossible (%s)", label)
                continue
            if purged[label]:
                log.info("Historique : %d %s de plus de %d jours oublié(s)", purged[label], label, days)
        try:  # conversations /ia discuter : historique court, effacé après AI_CONVERSATION_DAYS d'inactivité
            purged["conversation(s) IA"] = self.ai_conversations.purge_inactive(self.settings.ai_conversation_days)
        except Exception:
            log.exception("Nettoyage des conversations IA impossible")
        return purged

    # --- Fiabilité : arrêt propre, fichier de vie, sauvegardes ------------------------

    def _install_signal_handlers(self) -> None:
        """SIGTERM (``docker stop``, systemd) : arrêt propre au lieu d'une interruption brutale."""
        try:
            self._loop.add_signal_handler(signal.SIGTERM, self._on_sigterm)
        except (NotImplementedError, RuntimeError, AttributeError):  # Windows : Ctrl+C suffit
            pass

    def _on_sigterm(self) -> None:
        log.info("Signal d'arrêt reçu : fermeture propre du bot")
        asyncio.get_running_loop().create_task(self.close(), name="shutdown")

    def write_heartbeat(self) -> None:
        """Écrit l'état courant dans le fichier de vie (lu par ``python -m src.healthcheck``)."""
        path = self.settings.heartbeat_path
        if path is None:
            return
        data = {"at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "ready": self.is_ready(), "pid": os.getpid()}
        temporary = path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(data), encoding="utf-8")
            temporary.replace(path)
        except OSError as exc:
            log.warning("Fichier de vie %s impossible à écrire : %s", path, exc.strerror)

    async def _heartbeat_loop(self) -> None:
        while True:
            self.write_heartbeat()
            # Chien de garde systemd : prouve que la boucle du bot n'est pas bloquée (sans effet hors systemd).
            systemd_notify("WATCHDOG=1")
            await asyncio.sleep(HEARTBEAT_SECONDS)

    def run_backup(self, reason: str = "") -> BackupInfo:
        """Sauvegarde vérifiée de la base, avec rotation (BACKUP_KEEP). Lève ``BackupError``."""
        if self.database.in_memory:
            raise BackupError("la base est en mémoire (tests) : rien à sauvegarder")
        info = create_backup(self.database.conn, self.settings.backup_dir, keep=self.settings.backup_keep, reason=reason)
        log.info("Sauvegarde de la base : %s (%d octets)", info.path.name, info.size)
        return info

    def last_backup(self) -> BackupInfo | None:
        backups = list_backups(self.settings.backup_dir) if self.settings.backup_dir else []
        return backups[0] if backups else None

    async def _tracker_sync_loop(self) -> None:
        """Synchronisation automatique du Google Sheet (1.24.0) : toutes les TRACKER_SYNC_MINUTES, attente croissante
        après un échec. Une erreur n'arrête jamais la boucle ni le bot ; la dernière copie valide reste utilisée."""
        await asyncio.sleep(30)  # laisse le démarrage se terminer
        while True:
            try:
                await self.tracker_sync.run_once()
            except Exception:
                log.exception("Synchronisation du suivi : erreur inattendue")
            await asyncio.sleep(self.tracker_sync.next_delay_seconds())

    async def _backup_loop(self) -> None:
        interval = dt.timedelta(hours=self.settings.backup_interval_hours)
        while True:
            last = self.last_backup()
            due = last is None or dt.datetime.now(dt.UTC) - last.created_at >= interval
            if due:
                try:
                    self.run_backup()
                except BackupError as exc:
                    log.error("Sauvegarde automatique échouée : %s", exc)
                except Exception:
                    log.exception("Sauvegarde automatique échouée")
            await asyncio.sleep(min(interval.total_seconds(), 3600))

    # --- Réactivité des commandes ------------------------------------------------------

    async def on_app_command_completion(self, interaction: discord.Interaction, command) -> None:
        self.record_interaction(interaction, ok=True)

    def record_interaction(self, interaction: discord.Interaction, *, ok: bool) -> None:
        """Mesure une commande slash terminée ; une réponse lente est signalée dans les journaux (sans contenu)."""
        command = interaction.command
        name = command.qualified_name if command is not None else "?"
        created = getattr(interaction, "created_at", None)
        if created is None:
            return
        duration_ms = (discord.utils.utcnow() - created).total_seconds() * 1000
        if self.interaction_stats.record(name, duration_ms, ok=ok):
            log.warning("Commande /%s lente : %d ms (Discord attend une première réponse en moins de 3 s)", name, duration_ms)

    # --- Erreurs et alertes --------------------------------------------------------

    def _on_error(self, record: ErrorRecord) -> None:
        """Appelé pour chaque erreur journalisée : historique en base et, si besoin, alerte."""
        if self._loop is None or self._loop.is_closed():
            return
        if threading.get_ident() == self._loop_thread:
            self.handle_error(record)
        else:  # erreur journalisée depuis un autre fil : SQLite n'est utilisé que depuis la boucle
            self._loop.call_soon_threadsafe(self.handle_error, record)

    def handle_error(self, record: ErrorRecord) -> Alert | None:
        alert = self.alerts.observe(record.source, record.message)
        if alert is None:
            return None
        channel_id = self.bindings_repo.get_all().get(self.settings.alerts_channel or "")
        if channel_id is None:
            return alert  # alertes désactivées : l'erreur reste visible avec /activite vue:Événements type:erreurs
        task = asyncio.get_running_loop().create_task(send_alert(self, channel_id, alert), name="alert")
        self._alert_tasks.add(task)
        task.add_done_callback(self._alert_tasks.discard)
        return alert

    # --- Services ----------------------------------------------------------

    # --- Serveur principal (espace d'équipe) -------------------------------------------

    @property
    def home_guild_id(self) -> int | None:
        """Serveur principal : DISCORD_GUILD_ID s'il est rempli, sinon celui choisi avec /setup serveur-principal."""
        if self.settings.guild_id:
            return self.settings.guild_id
        raw = self.state_repo.get(HOME_GUILD_KEY)
        return int(raw) if raw and raw.isdigit() else None

    @property
    def home_guild_source(self) -> str:
        if self.settings.guild_id:
            return "DISCORD_GUILD_ID (.env)"
        return "/setup serveur-principal" if self.home_guild_id else "aucun"

    def set_home_guild(self, guild_id: int) -> None:
        """Mémorise le serveur principal choisi depuis Discord (quand DISCORD_GUILD_ID est vide)."""
        self.state_repo.set(HOME_GUILD_KEY, str(int(guild_id)))
        self.adopt_orphan_meetings()

    @property
    def target_guild(self) -> discord.Guild | None:
        home = self.home_guild_id
        return self.get_guild(home) if home else None

    @property
    def team_space_guild_id(self) -> int | None:
        """Serveur où l'espace d'équipe a été installé (avant 1.12 : le serveur de DISCORD_GUILD_ID)."""
        raw = self.state_repo.get(TEAM_SPACE_GUILD_KEY)
        if raw and raw.isdigit():
            return int(raw)
        return self.settings.guild_id if self.state_repo.get(SETUP_CONFIRMED_KEY) else None

    @property
    def team_space_conflict(self) -> int | None:
        """Serveur de l'espace d'équipe s'il n'est PAS le serveur principal actuel (rien n'est alors fait automatiquement)."""
        team, home = self.team_space_guild_id, self.home_guild_id
        if self.state_repo.get(SETUP_CONFIRMED_KEY) and team is not None and team != home:
            return team
        return None

    def team_guild_error(self, guild_id: int | None) -> str | None:
        """Pourquoi l'espace d'équipe est indisponible sur ce serveur (``None`` : disponible)."""
        home = self.home_guild_id
        if home is None:
            return (
                "Cette commande fait partie de l'espace d'équipe, qui n'est activé sur aucun serveur. Le propriétaire du bot "
                "peut faire de ce serveur le serveur principal avec `/setup serveur-principal`."
            )
        if guild_id != home:
            return "Cette commande fait partie de l'espace d'équipe : elle n'est disponible que sur le serveur principal du bot."
        if self.team_space_conflict is not None:
            return (
                "L'espace d'équipe a été installé sur un autre serveur. Pour l'installer ici, le propriétaire du bot doit "
                "lancer `/setup serveur-principal reinitialiser:True` (les messages déjà publiés là-bas ne sont pas supprimés)."
            )
        return None

    def reset_team_space(self) -> None:
        """Oublie l'installation de l'espace d'équipe (associations de salons, messages suivis) SANS rien supprimer
        sur Discord : les messages déjà publiés restent où ils sont, le bot ne les modifie plus."""
        self.bindings_repo.replace_all({})
        self.messages_repo.forget_all()
        for key in (SETUP_CONFIRMED_KEY, CATEGORY_BINDINGS_KEY, ROLE_BINDINGS_KEY, TEAM_SPACE_GUILD_KEY):
            self.state_repo.set(key, "")

    def adopt_orphan_meetings(self) -> int:
        """Réunions d'avant le multi-serveurs : rattachées au serveur principal (une seule fois, sans risque)."""
        home = self.home_guild_id
        if home is None:
            return 0
        try:
            count = self.meetings.repo.adopt_orphans(home)
        except Exception:
            log.exception("Réunions existantes non rattachées au serveur principal")
            return 0
        if count:
            log.info("%d réunion(s) existante(s) rattachée(s) au serveur principal %s", count, home)
        return count

    @property
    def setup_confirmed_at(self) -> str | None:
        """Date de l'installation confirmée de l'espace d'équipe, sur le serveur principal actuel seulement."""
        if self.team_space_conflict is not None:
            return None  # installé sur un autre serveur : aucune action automatique ici
        return self.state_repo.get(SETUP_CONFIRMED_KEY) or None

    def mark_setup_confirmed(self) -> None:
        self.state_repo.set(SETUP_CONFIRMED_KEY, dt.datetime.now().strftime("%d/%m/%Y %H:%M"))
        if self.home_guild_id is not None:
            self.state_repo.set(TEAM_SPACE_GUILD_KEY, str(self.home_guild_id))

    def resolve_structure(self, guild: discord.Guild) -> StructureReport:
        """Relit config/server.toml et compare avec le serveur (aucune modification)."""
        layout = load_server_layout()
        return resolve_structure(layout, snapshot_guild(guild), self.bindings_repo.get_all(), self.category_bindings)

    @property
    def category_bindings(self) -> dict[str, int]:
        return self._json_bindings(CATEGORY_BINDINGS_KEY, "catégories")

    def save_category_bindings(self, bindings: dict[str, int]) -> None:
        self.state_repo.set(CATEGORY_BINDINGS_KEY, json.dumps(dict(sorted(bindings.items()))))

    @property
    def role_bindings(self) -> dict[str, int]:
        return self._json_bindings(ROLE_BINDINGS_KEY, "rôles")

    def save_role_bindings(self, bindings: dict[str, int]) -> None:
        self.state_repo.set(ROLE_BINDINGS_KEY, json.dumps(dict(sorted(bindings.items()))))

    def _json_bindings(self, key: str, label: str) -> dict[str, int]:
        raw = self.state_repo.get(key)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): int(v) for k, v in data.items()}
        except (TypeError, ValueError, AttributeError):
            log.error("Associations de %s illisibles : elles sont ignorées", label)
            return {}

    def build_message_service(self) -> PermanentMessageService:
        """Relit les fichiers de contenu à chaque appel : /admin action:actualiser prend en compte les modifications."""
        templates = load_message_templates()
        catalog = load_link_catalog()
        planning = load_planning()
        announcement = self.announcement
        dashboard = self.dashboard_fields()
        channels = self.channel_mentions()
        roles = self.self_role_catalog()
        return PermanentMessageService(
            self.messages_repo,
            self.gateway,
            templates,
            lambda template: render_message(
                template, catalog, planning, announcement=announcement, dashboard=dashboard, channels=channels,
                self_roles=roles,
            ),
            pin_messages=self.settings.pin_permanent_messages,
            lock=self.messages_lock,
            fallbacks=self.channel_fallbacks(),
        )

    def channel_fallbacks(self) -> dict[str, str]:
        """Salons de repli (« fallback » de config/server.toml) : « regles » → « annonces »…"""
        return {key: spec.fallback for key, spec in load_server_layout().channels.items() if spec.fallback}

    def channel_id_for(self, key: str, bindings: dict[str, int] | None = None) -> int | None:
        """Salon associé à une fonction, ou à défaut son salon de repli."""
        bindings = self.bindings_repo.get_all() if bindings is None else bindings
        if key in bindings:
            return bindings[key]
        fallback = self.channel_fallbacks().get(key)
        return bindings.get(fallback) if fallback else None

    def self_role_catalog(self) -> SelfRoleCatalog | None:
        """Rôles que les membres peuvent choisir eux-mêmes ; ``None`` si le serveur n'est pas accessible."""
        guild = self.target_guild
        if guild is None:
            return None
        return build_catalog(load_server_layout(), snapshot_guild(guild), self.role_bindings)

    def render_permanent(self, key: str, *, announcement: Announcement | None = None) -> MessagePayload:
        """Contenu d'un message permanent, pour une prévisualisation (rien n'est publié)."""
        template = next((t for t in load_message_templates() if t.key == key), None)
        if template is None:
            raise ConfigError(f"content/messages/{key}.toml est introuvable.")
        return render_message(
            template,
            load_link_catalog(),
            load_planning(),
            announcement=announcement or self.announcement,
            dashboard=self.dashboard_fields() if template.dynamic == "dashboard" else None,
            channels=self.channel_mentions(),
            self_roles=self.self_role_catalog(),
        )

    def channel_mentions(self) -> dict[str, str]:
        """{{#cle}} des messages permanents : mention du salon associé (nom réel, même après un renommage),
        ou de son salon de repli : « {{#regles}} » désigne le salon des annonces tant que #règlement n'existe pas."""
        bindings = self.bindings_repo.get_all()
        channels = load_server_layout().channels
        mentions = {}
        for key, spec in channels.items():
            channel_id = bindings.get(key) or (bindings.get(spec.fallback) if spec.fallback else None)
            mentions[key] = f"<#{channel_id}>" if channel_id else f"#{spec.name}"
        return mentions

    # --- Annonce en cours (/admin action:annonce) ------------------------------------------

    @property
    def announcement(self) -> Announcement | None:
        raw = self.state_repo.get(ANNOUNCEMENT_KEY)
        if not raw:
            return None
        try:
            return Announcement(**json.loads(raw))
        except (TypeError, ValueError):
            log.error("Annonce enregistrée illisible : elle est ignorée")
            return None

    def save_announcement(self, announcement: Announcement) -> None:
        self.state_repo.set(ANNOUNCEMENT_KEY, json.dumps(asdict(announcement), ensure_ascii=False))

    # --- Journal d'administration -------------------------------------------------

    def record_gitlab_link(self, guild_id: int, user_id: int, project_id: int, replaced: bool) -> None:
        """Connexion GitLab terminée dans le navigateur (pas d'interaction Discord) : notée au nom de la personne."""
        self.admin_log.record(user_id, f"{user_id} (via GitLab)", "projet configurer", str(project_id), "gitlab, secret remplacé" if replaced else "gitlab")

    def knowledge_passages(self, question: str, user_id: int | None = None) -> list:
        """Extraits pour /ia et /samae, choisis par le Context Manager (profil de la personne compris si utile)."""
        try:
            pinned = self.profiles.context_passages(question, user_id)
        except Exception:  # un profil illisible ne doit pas empêcher la réponse
            log.exception("Profils illisibles pour l'assistant")
            pinned = []
        passages = _knowledge_passages(question, self.tracker, context=self.context, pinned=pinned)
        state = self.tracker_sync.state()  # version des données lues (1.24.0)
        log.info("Context Manager : suivi version %s, synchronisé le %s", state.sha256[:12] or "?",
                 (state.last_success_at or state.last_import_at or "jamais")[:19])
        return passages

    def record_admin_action(self, interaction: discord.Interaction, action: str, target: str = "", outcome: str = "") -> None:
        try:
            self.admin_log.record(interaction.user.id, str(interaction.user), action, target, outcome)
        except Exception:  # le journal ne doit jamais empêcher l'action elle-même
            log.exception("Impossible d'enregistrer l'action d'administration %s", action)


def _knowledge_passages(question: str, tracker=None, *, context: ContextManager | None = None, pinned=()) -> list:
    """Extraits pertinents pour /ia et /samae : documents, mémoire du projet et suivi importé (1.22.0). Avec un
    Context Manager (1.23.0) : sélection par priorité dans le budget de jetons ; sinon, les plus pertinents."""
    from src.services.content import load_message_templates
    from src.services.knowledge import PROJECT_MEMORY_DIR, load_passages, search, tracker_passages

    try:
        passages = load_passages(planning=load_planning(), catalog=load_link_catalog(), templates=load_message_templates(),
                                 memory_dir=PROJECT_MEMORY_DIR)
    except Exception:  # documents illisibles : l'assistant répond quand même, avec le suivi s'il existe
        log.exception("Documents de l'équipe illisibles pour l'assistant")
        passages = []
    if tracker is not None:
        try:
            passages = tracker_passages(tracker.all_views()) + passages
        except Exception:
            log.exception("Suivi illisible pour l'assistant")
    if context is None:
        return search(passages, question)
    return context.select(question, passages, pinned=list(pinned)).passages


class TeamSpaceOnly(app_commands.CheckFailure):
    """Commande de l'espace d'équipe utilisée hors du serveur principal (message destiné à l'utilisateur)."""


def require_team_space(interaction: discord.Interaction) -> bool:
    """Vérification des cogs de l'espace d'équipe (``interaction_check``) : lève ``TeamSpaceOnly`` hors du serveur principal."""
    client = interaction.client
    problem = client.team_guild_error(interaction.guild_id) if isinstance(client, SaeBot) else None
    if problem:
        raise TeamSpaceOnly(problem)
    return True


async def send_error(interaction: discord.Interaction, message: str, *, title: str = "Action impossible", tone: str = "failure") -> None:
    """Répond à l'utilisateur, que l'interaction ait déjà reçu une réponse ou non."""
    embed = error_embed(message, title=title, tone=tone)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.HTTPException:
        log.warning("Impossible d'afficher le message d'erreur à l'utilisateur", exc_info=True)


def install_error_handler(tree: app_commands.CommandTree) -> None:
    @tree.error
    async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        original = getattr(error, "original", error)
        name = interaction.command.qualified_name if interaction.command else "?"
        client = interaction.client
        if isinstance(client, SaeBot):
            client.record_interaction(interaction, ok=isinstance(error, app_commands.CheckFailure))
        if isinstance(error, app_commands.NoPrivateMessage):
            await send_error(interaction, "Cette commande s'utilise sur un serveur, pas en message privé.")
        elif isinstance(error, TeamSpaceOnly):
            await send_error(interaction, str(error), title="Espace d'équipe", tone="warning")
        elif isinstance(error, app_commands.CheckFailure):
            await send_error(
                interaction,
                "Cette commande est réservée aux administrateurs du bot (permission « Gérer le serveur » "
                "ou rôle défini dans ADMIN_ROLE_NAME).",
                title="Accès refusé",
            )
        elif isinstance(original, ConfigError):
            await send_error(interaction, str(original), title="Problème de configuration", tone="warning")
        elif isinstance(original, discord.Forbidden):
            log.error("Permission Discord manquante pendant /%s : %s", name, original.text)
            await send_error(interaction, "Le bot n'a pas la permission nécessaire. Un administrateur peut lancer `/admin action:diagnostic`.")
        else:
            log.error("Erreur pendant /%s : %s", name, type(original).__name__, exc_info=original)
            await send_error(interaction, "Une erreur inattendue est survenue. Les administrateurs en trouveront le détail dans les journaux du bot.")


async def _stop_queue(queue: NotificationQueue | None, task: asyncio.Task | None) -> None:
    """Arrête une file d'envoi (ou annule seulement sa tâche si la file n'a jamais démarré)."""
    if queue is not None:
        await queue.stop(task)
    elif task is not None:
        task.cancel()
