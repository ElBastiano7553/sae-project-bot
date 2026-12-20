"""Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0) : adaptateur Discord.

Règles métier et textes : ``src/services/weekly_reports.py``. Ici : lecture du salon, annonce, fil, messages
privés, images, et la tâche ``discord.ext.tasks`` qui vérifie le créneau toutes les 10 minutes.

* Idempotent : le créneau traité et le dernier message lu sont enregistrés (``weekly_report_checkpoints``) ;
  un créneau manqué (bot éteint) est rattrapé au démarrage ; jamais deux passages à la fois (verrou).
* Pas pendant un enregistrement vocal : le passage automatique attend la fin ; un passage lancé à la main
  pendant un enregistrement publie le compte rendu de secours (l'IA locale est laissée à la transcription).
* Le point de reprise n'avance qu'après la publication de l'annonce ; un message privé en échec est
  journalisé sans bloquer.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord
from discord.ext import tasks

from src.database.weekly_reports import DONE, EMPTY, FAILED, WeeklyReportRepository
from src.services import weekly_reports as wr
from src.services.weekly_reports import ReportMessage, WeeklyReportError, WeeklyReportWriter

if TYPE_CHECKING:
    from src.discord_bot.bot import SaeBot

log = logging.getLogger(__name__)

NO_MENTIONS = discord.AllowedMentions.none()
INTENT_HELP = (
    "Samae ne peut pas lire le texte des messages : l'intent « Message Content » n'est pas demandé. Mettez "
    "WEEKLY_REPORTS_ENABLED=true dans .env, activez « Message Content Intent » dans le portail développeur "
    "Discord (Bot > Privileged Gateway Intents), puis redémarrez Samae."
)


@dataclass
class RunOutcome:
    run_id: int | None
    status: str  # done, empty, failed, busy
    message: str  # résumé pour l'administrateur
    announce_url: str | None = None


def _matches(name: str, wanted: str) -> bool:
    """« comptes-rendus » reconnaît aussi « 📝・comptes-rendus » (salons renommés par /refonte)."""
    name, wanted = name.casefold(), wanted.casefold()
    if name == wanted:
        return True
    return name.endswith(wanted) and not (name[-len(wanted) - 1].isalnum() or name[-len(wanted) - 1] in "-_")


def find_channel(guild: discord.Guild, wanted: str) -> discord.TextChannel | None:
    if wanted.isdigit():
        channel = guild.get_channel(int(wanted))
        return channel if isinstance(channel, discord.TextChannel) else None
    for channel in guild.text_channels:
        if _matches(channel.name, wanted):
            return channel
    return None


def to_report_message(message: discord.Message) -> ReportMessage:
    attachments = tuple(
        wr.ReportAttachment(a.filename, a.url, wr.is_image(a.filename, a.content_type), int(a.size or 0))
        for a in message.attachments
    )
    author = getattr(message.author, "display_name", None) or message.author.name
    created = message.created_at if message.created_at.tzinfo else message.created_at.replace(tzinfo=dt.UTC)
    return ReportMessage(message.id, author, created, message.content or "", message.jump_url, attachments)


def _keep(message: discord.Message) -> bool:
    if message.author.bot or getattr(message, "webhook_id", None):
        return False
    return message.type in (discord.MessageType.default, discord.MessageType.reply)


class WeeklyReportRunner:
    def __init__(self, bot: SaeBot, *, now=lambda: dt.datetime.now(dt.UTC)) -> None:
        self.bot = bot
        self.settings = bot.settings
        self.repo = WeeklyReportRepository(bot.database)
        self.writer = WeeklyReportWriter(
            lambda: bot.ai_router.for_task(wr.AI_TASK), gate=bot.ai_gate, secrets=_secrets(),
        )
        self._now = now
        self.lock = asyncio.Lock()
        self.last_error: str | None = None
        self._loop = tasks.loop(minutes=wr.CHECK_MINUTES)(self._tick)
        self._loop.before_loop(self._before)
        self._loop.error(self._on_loop_error)

    # --- Cycle de vie -------------------------------------------------------------------------

    def start(self) -> None:
        interrupted = self.repo.recover_interrupted()
        if interrupted:
            log.warning("Compte rendu hebdomadaire : %d passage(s) interrompu(s) par un arrêt du bot", interrupted)
        if not self._loop.is_running():
            self._loop.start()

    def stop(self) -> None:
        self._loop.cancel()

    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    async def _on_loop_error(self, exc: BaseException) -> None:  # la boucle ne doit jamais mourir
        log.error("Compte rendu hebdomadaire : erreur inattendue dans la vérification du créneau", exc_info=exc)

    async def _tick(self) -> None:
        try:
            await self.tick()
        except Exception:
            log.exception("Compte rendu hebdomadaire : vérification du créneau impossible")

    # --- Créneau ------------------------------------------------------------------------------

    def _guild(self) -> discord.Guild | None:
        home = self.bot.home_guild_id
        return self.bot.get_guild(home) if home else None

    def is_recording(self) -> bool:
        try:
            return self.bot.meeting_recordings.active() is not None
        except Exception:
            return False

    def _checkpoint(self, guild_id: int, channel_id: int | None):
        """Point de reprise du salon configuré (pas celui d'un autre salon, essayé un jour par exemple)."""
        if channel_id is None:  # salon introuvable : le passage échouera et le notera
            return self.repo.latest_checkpoint(guild_id)
        return self.repo.checkpoint(guild_id, channel_id)

    def due(self, guild_id: int, channel_id: int | None = None) -> str | None:
        """Créneau à traiter. Première activation : le créneau actuel devient le point de départ (rien n'est dû)."""
        now = self._now()
        checkpoint = self._checkpoint(guild_id, channel_id)
        if checkpoint is None or checkpoint.last_slot is None:
            return None
        failures, last = self.repo.failed_attempts(guild_id, wr.fmt_utc(wr.latest_slot(now, self.settings.weekly_reports_day,
                                                                                         self.settings.weekly_reports_hour)))
        return wr.due_slot(now, self.settings.weekly_reports_day, self.settings.weekly_reports_hour,
                           last_slot=checkpoint.last_slot, failures=failures, last_failure=last)

    async def tick(self) -> RunOutcome | None:
        if not self.settings.weekly_reports_enabled or self.lock.locked():
            return None
        guild = self._guild()
        if guild is None:
            return None
        channel = find_channel(guild, self.settings.weekly_reports_channel)
        if channel is not None and self.repo.checkpoint(guild.id, channel.id) is None:
            now = self._now()
            slot = wr.latest_slot(now, self.settings.weekly_reports_day, self.settings.weekly_reports_hour)
            self.repo.save_checkpoint(guild.id, channel.id, last_message_id=None, last_run_at=None, last_slot=wr.fmt_utc(slot))
            log.info("Compte rendu hebdomadaire activé : premier passage au prochain créneau (%s UTC)",
                     wr.fmt_utc(wr.next_slot(now, self.settings.weekly_reports_day, self.settings.weekly_reports_hour)))
            return None
        slot = self.due(guild.id, channel.id if channel is not None else None)
        if slot is None:
            return None
        if self.is_recording():
            log.info("Compte rendu hebdomadaire reporté : enregistrement vocal en cours")
            return None
        return await self.run(trigger="auto", slot=slot)

    # --- Passage ------------------------------------------------------------------------------

    def check_channel(self, guild: discord.Guild | None) -> discord.TextChannel:
        if guild is None:
            raise WeeklyReportError("aucun serveur principal : lancez /setup serveur-principal.")
        if not self.bot.intents.message_content:
            raise WeeklyReportError(INTENT_HELP)
        channel = find_channel(guild, self.settings.weekly_reports_channel)
        if channel is None:
            raise WeeklyReportError(
                f"salon « {self.settings.weekly_reports_channel} » introuvable sur le serveur principal "
                "(WEEKLY_REPORTS_CHANNEL : nom ou identifiant du salon)."
            )
        me = guild.me
        if me is not None:
            perms = channel.permissions_for(me)
            missing = [label for ok, label in (
                (perms.view_channel, "Voir le salon"), (perms.read_message_history, "Lire l'historique des messages"),
                (perms.send_messages, "Envoyer des messages"),
            ) if not ok]
            if missing:
                raise WeeklyReportError(f"permissions manquantes dans #{channel.name} : {', '.join(missing)}.")
        return channel

    async def read_messages(self, channel: discord.TextChannel, last_message_id: int | None, now: dt.datetime
                            ) -> tuple[list[ReportMessage], int | None]:
        """(messages gardés, plus grand identifiant lu, bots compris)."""
        start = wr.window_start(now, last_message_id)
        after = discord.Object(id=last_message_id) if last_message_id else start
        kept: list[ReportMessage] = []
        highest = last_message_id
        try:
            async for message in channel.history(limit=wr.MAX_MESSAGES, after=after, oldest_first=True):
                highest = max(highest or 0, message.id)
                if _keep(message):
                    kept.append(to_report_message(message))
        except discord.Forbidden as exc:
            raise WeeklyReportError(f"lecture de #{channel.name} refusée : permission « Lire l'historique des messages » manquante.") from exc
        return kept, highest

    async def run(self, *, trigger: str = "manual", slot: str | None = None, actor_id: int | None = None) -> RunOutcome:
        if self.lock.locked():
            return RunOutcome(None, "busy", "Un passage est déjà en cours.")
        async with self.lock:
            return await self._run(trigger, slot, actor_id)

    async def _run(self, trigger: str, slot: str | None, actor_id: int | None) -> RunOutcome:
        guild = self._guild()
        now = self._now()
        channel_id = 0
        run_id = None
        try:
            channel = self.check_channel(guild)
            channel_id = channel.id
            run_id = self.repo.start_run(guild.id, channel.id, slot=slot, trigger=trigger, triggered_by=actor_id,
                                         started_at=wr.fmt_utc(self._now()))
            checkpoint = self.repo.checkpoint(guild.id, channel.id)
            last_id = checkpoint.last_message_id if checkpoint else None
            messages, highest = await self.read_messages(channel, last_id, now)
        except WeeklyReportError as exc:
            return self._fail(guild, channel_id, run_id, slot, trigger, actor_id, str(exc))

        if messages:
            period_start = min(m.created_at for m in messages)
        elif checkpoint and checkpoint.last_run_at:
            period_start = wr.parse_utc(checkpoint.last_run_at)
        else:
            period_start = now - dt.timedelta(days=wr.FIRST_WINDOW_DAYS)
        n, authors, images = wr.counts(messages)
        self.repo.update_run(run_id, period_start=wr.fmt_utc(period_start), period_end=wr.fmt_utc(now),
                             message_count=n, author_count=authors, image_count=images)
        if not messages:
            self.repo.save_checkpoint(guild.id, channel.id, last_message_id=highest, last_run_at=wr.fmt_utc(now), last_slot=slot)
            self.repo.update_run(run_id, ai_status=wr.AI_NONE)
            self.repo.finish_run(run_id, EMPTY)
            log.info("Compte rendu hebdomadaire : aucun nouveau message dans #%s", channel.name)
            self.last_error = None
            return RunOutcome(run_id, EMPTY, f"Aucun nouveau message dans #{channel.name} : rien n'a été publié.")

        skip = "enregistrement vocal en cours" if self.is_recording() else None
        draft = await self.writer.write(messages, skip_ai_reason=skip)
        self.repo.update_run(run_id, ai_status=draft.ai_status)
        if draft.retryable and trigger == "auto" and slot is not None:
            # Moteur d'IA arrêté ou injoignable : reporter plutôt que publier le secours, car le point de reprise
            # avancerait et l'IA ne relirait jamais ces messages. Au dernier essai, le secours est publié.
            failures, _ = self.repo.failed_attempts(guild.id, slot)
            if failures + 1 < wr.MAX_AUTO_ATTEMPTS:
                return self._fail(guild, channel.id, run_id, slot, trigger, actor_id,
                                  f"IA locale injoignable : passage reporté de {wr.RETRY_MINUTES} min "
                                  "(au dernier essai, le compte rendu de secours sera publié).")

        try:
            announce = await channel.send(wr.announcement_text(messages, period_start, now), allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            return self._fail(guild, channel.id, run_id, slot, trigger, actor_id,
                              f"annonce impossible dans #{channel.name} (HTTP {getattr(exc, 'status', '?')}).")
        self.repo.update_run(run_id, announce_message_id=announce.id)
        # L'annonce est publiée : le point de reprise avance, même si la suite échoue.
        self.repo.save_checkpoint(guild.id, channel.id, last_message_id=highest, last_run_at=wr.fmt_utc(now), last_slot=slot)

        thread_url, errors, target = await self._publish_report(run_id, channel, announce, draft, messages, period_start)
        if thread_url is None:
            thread_url = announce.jump_url
        dm_status = await self._send_sheet_update(messages, period_start, now, draft, thread_url, target, errors)
        self.repo.update_run(run_id, dm_status=dm_status, error=" ; ".join(errors) or None)
        self.repo.finish_run(run_id, DONE)
        self.last_error = None
        log.info("Compte rendu hebdomadaire publié (%d messages, IA : %s, mise à jour du Sheet : %s)", n, draft.ai_status, dm_status)
        summary = (f"Compte rendu publié dans #{channel.name} : {n} message(s), {authors} auteur(s), {images} image(s) ; "
                   f"rédaction : {'IA locale' if draft.ai_status == wr.AI_OK else 'secours sans IA'} ; mise à jour du Sheet : {dm_status}.")
        if errors:
            summary += " Problèmes : " + " ; ".join(errors)
        return RunOutcome(run_id, DONE, summary, announce.jump_url)

    def _fail(self, guild, channel_id: int, run_id: int | None, slot: str | None, trigger: str, actor_id: int | None,
              error: str) -> RunOutcome:
        self.last_error = error
        log.warning("Compte rendu hebdomadaire impossible : %s", error)
        if guild is not None:
            if run_id is None:
                run_id = self.repo.start_run(guild.id, channel_id, slot=slot, trigger=trigger, triggered_by=actor_id,
                                         started_at=wr.fmt_utc(self._now()))
            self.repo.finish_run(run_id, FAILED, error=error)
        return RunOutcome(run_id, FAILED, f"Passage impossible : {error}")

    async def _publish_report(self, run_id: int, channel: discord.TextChannel, announce: discord.Message, draft: wr.ReportDraft,
                              messages: list[ReportMessage], start: dt.datetime
                              ) -> tuple[str | None, list[str], discord.abc.Messageable]:
        """Fil sous l'annonce (ou, à défaut, le salon) : renvoie (lien du fil, problèmes, endroit de publication)."""
        errors: list[str] = []
        target: discord.abc.Messageable = channel
        thread_url = None
        try:
            thread = await announce.create_thread(name=wr.thread_title(start)[:100], auto_archive_duration=10080)
            target = thread
            thread_url = thread.jump_url
            self.repo.update_run(run_id, thread_id=thread.id)
        except discord.HTTPException as exc:
            errors.append(f"fil impossible (HTTP {getattr(exc, 'status', '?')}), compte rendu publié dans le salon")
        for part in wr.render_report(draft, messages):
            try:
                await target.send(part, allowed_mentions=NO_MENTIONS, suppress_embeds=True)
            except discord.HTTPException as exc:
                errors.append(f"compte rendu incomplet (HTTP {getattr(exc, 'status', '?')})")
                break
        return thread_url, errors, target

    # --- Mise à jour du Sheet : dans le fil du compte rendu et/ou en message privé -------------

    async def _download_images(self, kept) -> tuple[list[tuple[str, bytes]], list]:
        files, failed = [], []
        for attachment, message in kept:
            try:
                data = await self.bot.http.get_from_cdn(attachment.url)
            except (discord.HTTPException, discord.NotFound, ValueError):
                failed.append((attachment, message))
                continue
            if len(data) > wr.MAX_IMAGE_BYTES:
                failed.append((attachment, message))
                continue
            files.append((attachment.filename, data))
        return files, failed

    async def _send_sheet_update(self, messages: list[ReportMessage], start: dt.datetime, end: dt.datetime,
                                 draft: wr.ReportDraft, thread_url: str | None, target: discord.abc.Messageable,
                                 errors: list[str]) -> str:
        """Suggestions, prompt et images : dans le fil du compte rendu (``WEEKLY_REPORTS_DESTINATION=salon``) et
        en MP aux destinataires éventuels. Renvoie l'état noté dans le journal des passages."""
        in_channel = self.settings.weekly_reports_destination == "salon"
        recipients = self.settings.weekly_reports_dm_user_ids
        if not in_channel and not recipients:
            return "aucun destinataire"
        suggestions = await self.writer.suggestions(draft)
        prompt = wr.build_gdd_prompt(messages, start, end, self.settings.gdd_sheet_url)
        kept, links = wr.pick_images(messages)
        images, failed = await self._download_images(kept)
        filename = wr.prompt_filename(end)
        statuses = []
        if in_channel:
            # Publié sous le compte rendu : pas besoin de renvoyer vers lui.
            text = wr.dm_text(messages, start, end, suggestions=suggestions, thread_url=None,
                              reason=draft.reason, extra_images=[*failed, *links])
            try:
                await self._send_package(target, text, prompt, filename, images)
                statuses.append("publié dans le salon")
            except discord.HTTPException as exc:
                status = getattr(exc, "status", "?")
                log.warning("Compte rendu hebdomadaire : mise à jour du Sheet non publiée dans le salon (HTTP %s)", status)
                errors.append(f"mise à jour du Sheet non publiée dans le salon (HTTP {status})")
                statuses.append(f"salon : HTTP {status}")
        if recipients:
            text = wr.dm_text(messages, start, end, suggestions=suggestions, thread_url=thread_url,
                              reason=draft.reason, extra_images=[*failed, *links])
            results = [await self._send_dm(user_id, text, prompt, filename, images) for user_id in recipients]
            sent = sum(1 for r in results if r == "envoyé")
            if sent == len(results):
                statuses.append(f"envoyé ({sent})" if not in_channel else f"MP envoyé ({sent})")
            else:
                statuses.append(f"{sent}/{len(results)} MP envoyé(s) ; " + " ; ".join(r for r in results if r != "envoyé"))
        return " ; ".join(statuses)

    @staticmethod
    async def _send_package(dest: discord.abc.Messageable, text: str, prompt: str, filename: str,
                            images: list[tuple[str, bytes]]) -> None:
        """Texte (fichier du prompt joint au dernier morceau) puis images, par lots."""
        parts = wr.split_message(text)
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            files = [discord.File(io.BytesIO(prompt.encode("utf-8")), filename=filename)] if last else []
            await dest.send(part, files=files, allowed_mentions=NO_MENTIONS, suppress_embeds=True)
        for batch in wr.batch_files([len(data) for _, data in images]):
            await dest.send(files=[discord.File(io.BytesIO(images[i][1]), filename=images[i][0]) for i in batch],
                            allowed_mentions=NO_MENTIONS)

    async def _send_dm(self, user_id: int, text: str, prompt: str, filename: str, images: list[tuple[str, bytes]]) -> str:
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await self._send_package(user, text, prompt, filename, images)
        except discord.Forbidden:
            log.warning("Compte rendu hebdomadaire : MP refusé par %s", user_id)
            return f"{user_id} : MP refusés"
        except discord.NotFound:
            return f"{user_id} : utilisateur introuvable"
        except discord.HTTPException as exc:
            log.warning("Compte rendu hebdomadaire : MP à %s impossible (HTTP %s)", user_id, getattr(exc, "status", "?"))
            return f"{user_id} : HTTP {getattr(exc, 'status', '?')}"
        return "envoyé"

    # --- État (/admin action:comptes_rendus) -------------------------------------------------

    def status_lines(self) -> list[tuple[str, str]]:
        s = self.settings
        now = self._now()
        if s.weekly_reports_error:
            state = f"désactivé, configuration invalide : {s.weekly_reports_error}"
        elif s.weekly_reports_enabled:
            state = "activé"
        else:
            state = "désactivé (WEEKLY_REPORTS_ENABLED=false)"
        guild = self._guild()
        channel = find_channel(guild, s.weekly_reports_channel) if guild else None
        lines = [
            ("État", state),
            ("Salon", channel.mention if channel else f"« {s.weekly_reports_channel} » introuvable"),
            ("Créneau", f"chaque {wr_day(s.weekly_reports_day)} à {s.weekly_reports_hour} h (heure de Paris)"),
            ("Lecture des messages", "intent Message Content demandé" if self.bot.intents.message_content
             else "impossible : intent Message Content non demandé"),
            ("Mise à jour du Sheet", _destination_label(s.weekly_reports_destination, s.weekly_reports_dm_user_ids)),
            ("IA", "locale" if self.bot.ai_router.for_task(wr.AI_TASK) else "aucune : compte rendu de secours"),
        ]
        if s.weekly_reports_enabled:
            nxt = wr.to_paris(wr.next_slot(now, s.weekly_reports_day, s.weekly_reports_hour))
            lines.append(("Prochain créneau", nxt.strftime("%d/%m à %H:%M")))
        if guild is not None:
            checkpoint = self._checkpoint(guild.id, channel.id if channel is not None else None)
            if checkpoint and checkpoint.last_run_at:
                lines.append(("Dernier passage", wr.to_paris(wr.parse_utc(checkpoint.last_run_at)).strftime("%d/%m à %H:%M")))
            for run in self.repo.recent(guild.id, 3):
                started = wr.to_paris(wr.parse_utc(run.started_at)).strftime("%d/%m %H:%M")
                detail = f"{run.status} · {run.message_count} msg, {run.image_count} img · IA : {run.ai_status or '-'}"
                if run.dm_status:
                    detail += f" · Sheet : {run.dm_status}"
                if run.error:
                    detail += f" · {run.error[:150]}"
                lines.append((f"Passage #{run.id} ({started}, {'auto' if run.trigger == 'auto' else 'manuel'})", detail))
        return lines


def _destination_label(destination: str, recipients: tuple[int, ...]) -> str:
    dm = f"{len(recipients)} destinataire(s) en MP" if recipients else ""
    if destination == "salon":
        return "dans le fil du compte rendu" + (f" + {dm}" if dm else "")
    return dm or "aucun destinataire (WEEKLY_REPORTS_DM_USER_IDS ou WEEKLY_REPORTS_DESTINATION=salon)"


def wr_day(day: int) -> str:
    from src.config.settings import WEEK_DAYS

    return WEEK_DAYS[day]


def _secrets() -> list[str]:
    from src.config.settings import secret_values

    return secret_values()
