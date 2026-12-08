"""Gestionnaire de réunions (Samae 2.0, lot 1) : commandes /reunion et /rec (enregistrement vocal, 1.18.0) et boutons du panneau.

Ce cog ne décide rien : il identifie la personne (et si elle est administratrice du
bot), appelle ``services.meetings`` qui applique les règles, puis met à jour le
panneau **sur place**. Les réponses aux commandes sont éphémères ; seuls le panneau
et le compte rendu final sont publics, et aucune mention ne notifie personne.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections import defaultdict
from collections.abc import Callable

import discord
from discord import app_commands
from discord.ext import commands

from src.database.meetings import MeetingDetail
from src.discord_bot.bot import SaeBot, send_error
from src.discord_bot.embeds import error_embed, success_embed
from src.discord_bot.help_ui import HelpView, collect_commands, render_pages
from src.discord_bot.meeting_voice import RecordingOptOutButton, RecordingStopButton
from src.discord_bot.ai_minutes_ui import MinutesButton
from src.discord_bot.meeting_ui import (
    MeetingButton,
    PagesView,
    RecordingState,
    meeting_label,
    meeting_list_embed,
    panel_embed,
    panel_view,
    progress_embed,
    report_embeds,
)
from src.discord_bot.permissions import is_bot_admin
from src.discord_bot.single_command import Action, action_choices, run
from src.discord_bot.views import ConfirmView
from src.services import text_limits as limits
from src.services.help import MEETING_PAGES
from src.services.meeting_recording import render_transcript
from src.services.meetings import (
    CANCELLED,
    DECISION,
    DISAGREEMENT,
    FINISHED,
    OPEN_STATUSES,
    RESERVE,
    RUNNING,
    STATUS_LABELS,
    Actor,
    MeetingError,
    StalePanel,
    parse_mentions,
    parse_steps,
)

log = logging.getLogger(__name__)

# Salon du compte rendu final (clés de config/server.toml, dans l'ordre de préférence) ;
# à défaut, le salon du panneau. « decisions » reste accepté pour les serveurs d'avant /refonte.
REPORT_CHANNEL_KEYS = ("comptes_rendus", "decisions")
# Pages publiées au plus pour un compte rendu (le reste reste lisible avec /reunion action:compte-rendu).
MAX_REPORT_MESSAGES = 10
NO_MENTIONS = discord.AllowedMentions.none()

LIST_CHOICES = [
    app_commands.Choice(name="Prévues ou en cours", value="ouvertes"),
    app_commands.Choice(name="Terminées", value="terminees"),
    app_commands.Choice(name="Annulées", value="annulees"),
    app_commands.Choice(name="Toutes", value="toutes"),
]
LIST_STATUSES = {"ouvertes": OPEN_STATUSES, "terminees": (FINISHED,), "annulees": (CANCELLED,), "toutes": ()}
HELP_TOPICS = [app_commands.Choice(name=page.title, value=page.key) for page in MEETING_PAGES]
STEP_START, STEP_NEXT, STEP_PREVIOUS = "demarrer", "suivante", "precedente"
STEP_CHOICES = [
    app_commands.Choice(name="Démarrer", value=STEP_START),
    app_commands.Choice(name="Étape suivante", value=STEP_NEXT),
    app_commands.Choice(name="Étape précédente", value=STEP_PREVIOUS),
]
NOTE_CHOICES = [
    app_commands.Choice(name="Réserve", value=RESERVE),
    app_commands.Choice(name="Désaccord", value=DISAGREEMENT),
]


async def meeting_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    bot: SaeBot = interaction.client  # type: ignore[assignment]
    meetings = bot.meetings.repo.list(limit=25, search=current.strip() or None, guild_id=interaction.guild_id)
    return [
        app_commands.Choice(name=limits.truncate(f"{meeting_label(m)} ({STATUS_LABELS[m.status]})", 100), value=m.id)
        for m in meetings
    ]


def _member_name(member: discord.abc.User) -> str:
    return getattr(member, "display_name", None) or str(member)


REUNION_ACTIONS = {
    "creer": Action("creer", 'Créer une réunion et publier son panneau dans ce salon',
                    ("titre", "objectifs", "etapes", "responsable", "participants", "duree", "description"),
                    ("titre",)),
    "voir": Action("voir", 'Afficher une réunion (et, pour le responsable, déplacer son panneau ici)',
                   ("reunion", "publier")),
    "liste": Action("liste", 'Lister les réunions', ("statut",)),
    "rejoindre": Action("rejoindre", 'Rejoindre une réunion', ("reunion",)),
    "quitter": Action("quitter", 'Quitter une réunion', ("reunion",)),
    "inviter": Action("inviter", 'Ajouter un participant (responsable ou admin)', ("membre", "reunion"), ("membre",)),
    "animer": Action("animer", "Démarrer la réunion ou changer d'étape (responsable ou admin)",
                     ("etape", "reunion"), ("etape",)),
    "progression": Action("progression", 'Progression de la réunion : étapes, temps écoulé', ("reunion",)),
    "ajouter-point": Action("point", "Ajouter un point à l'ordre du jour (participants)", ("texte", "reunion"), ("texte",),
                            lengths=(("texte", 2, 100),)),
    "ajouter-decision": Action("decision", 'Enregistrer une décision (responsable ou admin, réunion en cours)',
                               ("texte", "motif", "reunion"),
                               ("texte",), lengths=(("texte", 3, 500),)),
    "ajouter-reserve": Action("reserve", 'Enregistrer une réserve ou un désaccord (participants, réunion en cours)',
                              ("texte", "type", "reunion"),
                              ("texte",), lengths=(("texte", 3, 500),)),
    "ajouter-action": Action("action", 'Ajouter une action à effectuer, avec son responsable (réunion en cours)',
                             ("description", "responsable", "echeance", "reunion"),
                             ("description", "responsable"), lengths=(("description", 3, 300),)),
    "terminer": Action("terminer", 'Terminer la réunion et publier le compte rendu (responsable ou admin)', ("reunion",)),
    "annuler": Action("annuler", 'Annuler une réunion prévue ou en cours (responsable ou admin)', ("reunion",)),
    "aide": Action("aide", 'Guide des réunions : créer, participer, animer, décisions, compte rendu', ("sujet",)),
    "compte-rendu": Action("compte_rendu", "Lire le compte rendu (aperçu si la réunion n'est pas terminée)",
                           ("reunion", "publier")),
}

# Enregistrement vocal (1.18.0) : commande /rec à part, et boutons du panneau et de l'annonce.
# Transcription locale sur le PC de l'équipe, aucun audio conservé.
REC_ACTIONS = {
    "enregistrer": Action("enregistrer", "Enregistrer et transcrire la réunion dans votre salon vocal (admin)",
                          ("reunion",), admin=True),
    "arreter": Action("arreter_enregistrement", "Arrêter l'enregistrement en cours (responsable ou admin)",
                      ("reunion",)),
    "transcription": Action("transcription", "Télécharger la transcription de la réunion (responsable ou admin)",
                            ("reunion",)),
    "supprimer-transcription": Action("supprimer_transcription",
                                      "Supprimer définitivement la transcription de la réunion (admin, confirmation)",
                                      ("reunion",), admin=True),
}
# Durée pendant laquelle le bouton « Supprimer la transcription » du message privé reste utilisable.
DELETE_BUTTON_TIMEOUT_S = 600


class TranscriptDeleteView(discord.ui.View):
    """Bouton « Supprimer la transcription » sous le fichier (message privé d'un administrateur) : ouvre la confirmation."""

    def __init__(self, cog: MeetingsCog, owner_id: int, meeting_id: int) -> None:
        super().__init__(timeout=DELETE_BUTTON_TIMEOUT_S)
        self.cog = cog
        self.owner_id = owner_id
        self.meeting_id = meeting_id

    @discord.ui.button(label="Supprimer la transcription", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Ce bouton est réservé à la personne qui a demandé la transcription.",
                                                    ephemeral=True)
            return
        await self.cog.supprimer_transcription(interaction, self.meeting_id)


class MeetingsCog(commands.Cog):
    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot
        self._panel_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


    @app_commands.command(
        name='reunion', description='Réunions : ordre du jour, décisions, actions et compte rendu',
        extras={"actions": REUNION_ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="Ce qu'il faut faire : creer, voir, animer, ajouter-decision, terminer…",
        titre='[creer] Titre de la réunion',
        objectifs='[creer] Objectifs (facultatif)',
        etapes='[creer] Ordre du jour : étapes séparées par « ; » (ex. : Bilan ; Démo ; Plan)',
        responsable="[creer] Responsable (vous par défaut) · [ajouter-action] qui s'en charge",
        participants='[creer] Participants : mentionnez-les avec @ (facultatif)',
        duree='[creer] Durée prévue en minutes (facultatif)',
        description="[creer] Description (facultatif) · [ajouter-action] ce qu'il faut faire",
        reunion='[sauf creer, liste, aide] Réunion (par défaut : celle de ce salon)',
        publier='[voir, compte-rendu] Republier le panneau ou le compte rendu ici (responsable ou admin)',
        statut='[liste] Réunions à afficher (prévues ou en cours par défaut)',
        membre='[inviter] Membre à ajouter',
        etape='[animer] Démarrer, étape suivante ou étape précédente',
        texte='[ajouter-point] Intitulé du point · [ajouter-decision, ajouter-reserve] texte',
        motif='[ajouter-decision] Motif de la décision (facultatif)',
        type='[ajouter-reserve] Réserve (par défaut) ou désaccord',
        echeance='[ajouter-action] Échéance (ex. : 2026-11-05 ou 05/11)',
        sujet='[aide] Ouvrir directement un sujet (Créer une réunion par défaut)',
    )
    @app_commands.choices(
        action=action_choices(REUNION_ACTIONS), statut=LIST_CHOICES, etape=STEP_CHOICES, type=NOTE_CHOICES, sujet=HELP_TOPICS
    )
    @app_commands.autocomplete(reunion=meeting_autocomplete)
    async def reunion(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        titre: app_commands.Range[str, 3, 100] | None = None,
        objectifs: app_commands.Range[str, 1, 1000] | None = None,
        etapes: app_commands.Range[str, 1, 2000] | None = None,
        responsable: discord.Member | None = None,
        participants: app_commands.Range[str, 1, 1500] | None = None,
        duree: app_commands.Range[int, 5, 600] | None = None,
        description: app_commands.Range[str, 1, 1000] | None = None,
        reunion: int | None = None,
        publier: bool | None = None,
        statut: app_commands.Choice[str] | None = None,
        membre: discord.Member | None = None,
        etape: app_commands.Choice[str] | None = None,
        texte: app_commands.Range[str, 2, 500] | None = None,
        motif: app_commands.Range[str, 1, 300] | None = None,
        type: app_commands.Choice[str] | None = None,
        echeance: app_commands.Range[str, 3, 20] | None = None,
        sujet: app_commands.Choice[str] | None = None,
    ) -> None:
        values = {"titre": titre, "objectifs": objectifs, "etapes": etapes, "responsable": responsable,
                  "participants": participants, "duree": duree, "description": description, "reunion": reunion,
                  "publier": publier, "statut": statut, "membre": membre, "etape": etape, "texte": texte,
                  "motif": motif, "type": type, "echeance": echeance, "sujet": sujet}
        await run(self, interaction, action.value, values, REUNION_ACTIONS)

    @app_commands.command(
        name="rec", description="Enregistrement vocal des réunions : lancer, arrêter, lire ou supprimer la transcription",
        extras={"actions": REC_ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="Ce qu'il faut faire : enregistrer, arreter, transcription, supprimer-transcription",
        reunion="Réunion (par défaut : celle de ce salon)",
    )
    @app_commands.choices(action=action_choices(REC_ACTIONS))
    @app_commands.autocomplete(reunion=meeting_autocomplete)
    async def rec(self, interaction: discord.Interaction, action: app_commands.Choice[str], reunion: int | None = None) -> None:
        await run(self, interaction, action.value, {"reunion": reunion}, REC_ACTIONS)

    async def cog_load(self) -> None:
        # Boutons persistants : reconnus d'après leur identifiant, même après un redémarrage.
        self.bot.add_dynamic_items(MeetingButton, RecordingOptOutButton, RecordingStopButton, MinutesButton)

    async def cog_unload(self) -> None:
        self.bot.remove_dynamic_items(MeetingButton, RecordingOptOutButton, RecordingStopButton, MinutesButton)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        voice = self.bot.meeting_voice
        if voice is not None:
            await voice.on_voice_state_update(member, before, after)

    @property
    def service(self):
        return self.bot.meetings

    # --- Outils ------------------------------------------------------------------

    def _actor(self, interaction: discord.Interaction) -> Actor:
        user = interaction.user
        admin = isinstance(user, discord.Member) and is_bot_admin(user, self.bot.settings.admin_role_name)
        # Le serveur de l'interaction : une réunion d'un autre serveur est inaccessible (comme inexistante).
        return Actor(user.id, _member_name(user)[:100], admin, interaction.guild_id)

    def _channel_id(self, interaction: discord.Interaction) -> int | None:
        return getattr(interaction, "channel_id", None)

    def _message_url(self, guild_id: int | None, channel_id: int | None, message_id: int | None) -> str | None:
        if not guild_id or not channel_id or not message_id:
            return None
        return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"

    def _report_url(self, detail: MeetingDetail) -> str | None:
        ids = detail.meeting.report_messages
        return self._message_url(detail.meeting.guild_id, detail.meeting.report_channel_id, ids[0]) if ids else None

    async def _fail(self, interaction: discord.Interaction, exc: MeetingError) -> None:
        await send_error(interaction, str(exc), title=exc.title, tone="warning")

    async def _channel(self, channel_id: int):
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.warning("Salon %s inaccessible pour une réunion", channel_id)
                return None
        return channel if hasattr(channel, "send") and hasattr(channel, "get_partial_message") else None

    async def _apply(self, interaction: discord.Interaction, operation: Callable[[], MeetingDetail], message: str) -> MeetingDetail | None:
        """Modification lancée par une commande : réponse éphémère, puis panneau actualisé sur place."""
        try:
            detail = operation()
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return None
        panel = self._message_url(detail.meeting.guild_id, detail.meeting.channel_id, detail.meeting.panel_message_id)
        suffix = f"\n[Voir le panneau]({panel})" if panel else ""
        await interaction.response.send_message(
            embed=success_embed(f"{message} (réunion {meeting_label(detail.meeting)}).{suffix}"), ephemeral=True
        )
        await self.refresh_panel(detail)
        return detail

    def _resolve(self, interaction: discord.Interaction, reunion: int | None) -> MeetingDetail:
        return self.service.resolve(reunion, self._actor(interaction), self._channel_id(interaction))

    # --- Panneau -------------------------------------------------------------------

    def _recording_state(self, meeting_id: int) -> RecordingState | None:
        """Ligne « enregistrement » du panneau : absente si la fonction est désactivée et la réunion jamais enregistrée."""
        repo = self.bot.meeting_recordings.repo
        recordings = repo.for_meeting(meeting_id)
        enabled = self.bot.meeting_voice is not None
        if not enabled and not recordings:
            return None
        return RecordingState(
            enabled=enabled,
            active=any(r.active for r in recordings),
            has_transcript=any(r.transcript_deleted_at is None and (r.active or repo.segment_count(r.id) > 0)
                               for r in recordings),
        )

    def _view(self, detail: MeetingDetail) -> discord.ui.View:
        return panel_view(detail, self._recording_state(detail.meeting.id))

    async def publish_panel(self, detail: MeetingDetail, channel) -> discord.Message | None:
        try:
            message = await channel.send(embed=panel_embed(detail), view=self._view(detail), allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Panneau de la réunion %s impossible à publier : %s", detail.meeting.id, getattr(exc, "status", exc))
            return None
        self.service.set_panel(detail.meeting.id, channel.id, message.id)
        return message

    async def refresh_panel(self, detail: MeetingDetail) -> bool:
        """Modifie le panneau existant ; s'il a été supprimé (réunion ouverte), le republie une seule fois."""
        meeting_id = detail.meeting.id
        async with self._panel_locks[meeting_id]:  # un seul rafraîchissement à la fois par réunion
            detail = self.service.get(meeting_id)  # état le plus récent (une autre action a pu passer)
            m = detail.meeting
            if not m.channel_id or not m.panel_message_id:
                return False
            channel = await self._channel(m.channel_id)
            if channel is None:
                return False
            try:
                await channel.get_partial_message(m.panel_message_id).edit(
                    embed=panel_embed(detail, report_url=self._report_url(detail)),
                    view=self._view(detail),
                    allowed_mentions=NO_MENTIONS,
                )
                return True
            except discord.NotFound:
                if m.status not in OPEN_STATUSES:
                    return False
                log.info("Panneau de la réunion %s supprimé : republication", meeting_id)
                return await self.publish_panel(detail, channel) is not None
            except discord.HTTPException as exc:
                log.warning("Panneau de la réunion %s non actualisé : %s", meeting_id, getattr(exc, "status", exc))
                return False

    # --- Compte rendu ---------------------------------------------------------------

    async def publish_report(self, detail: MeetingDetail) -> tuple[str | None, str | None]:
        """Publie le compte rendu figé (une fois). Retourne (lien, erreur)."""
        m = detail.meeting
        existing = m.report_messages
        if existing and m.report_channel_id:
            channel = await self._channel(m.report_channel_id)
            if channel is not None:
                try:
                    await channel.fetch_message(existing[0])
                    return self._message_url(m.guild_id, m.report_channel_id, existing[0]), None
                except discord.NotFound:
                    pass  # supprimé : on le republie
                except discord.HTTPException:
                    return None, "le salon du compte rendu est inaccessible"
        # Salon #comptes-rendus de l'espace d'équipe : seulement pour une réunion du serveur principal (jamais un
        # compte rendu publié sur un autre serveur que celui de la réunion) ; sinon, le salon de la réunion.
        team_space = m.guild_id is not None and self.bot.team_guild_error(m.guild_id) is None
        bindings = self.bot.bindings_repo.get_all() if team_space else {}
        channel_id = next((bindings[key] for key in REPORT_CHANNEL_KEYS if key in bindings), None) or m.channel_id
        channel = await self._channel(channel_id) if channel_id else None
        if channel is None:
            return None, "aucun salon disponible (associez #comptes-rendus avec /admin action:installer ou /refonte)"
        pages = report_embeds(self.service.report(m.id))
        ids: list[int] = []
        try:
            for page in pages[:MAX_REPORT_MESSAGES]:
                message = await channel.send(embed=page, allowed_mentions=NO_MENTIONS)
                ids.append(message.id)
        except discord.HTTPException as exc:
            log.warning("Compte rendu de la réunion %s non publié : %s", m.id, getattr(exc, "status", exc))
            if not ids:
                return None, "le bot ne peut pas écrire dans le salon du compte rendu"
        self.service.set_report_messages(m.id, channel.id, ids)
        note = None if len(pages) <= MAX_REPORT_MESSAGES else "compte rendu long : la suite est dans /reunion action:compte-rendu"
        return self._message_url(m.guild_id, channel.id, ids[0]), note

    async def show_report(self, interaction: discord.Interaction, meeting_id: int) -> None:
        pages = report_embeds(self.service.report(meeting_id, interaction.guild_id))
        if len(pages) == 1:
            await interaction.response.send_message(embed=pages[0], ephemeral=True)
            return
        view = PagesView(pages, interaction.user.id)
        view.original = interaction
        await interaction.response.send_message(embed=pages[0], view=view, ephemeral=True)

    # --- Clôture (avec confirmation) -------------------------------------------------

    async def ask_close(self, interaction: discord.Interaction, meeting_id: int, *, finish: bool) -> None:
        actor = self._actor(interaction)
        detail = self.service.get(meeting_id, interaction.guild_id)
        what = "terminer la réunion" if finish else "annuler la réunion"
        self.service.ensure_control(detail, actor, what, (RUNNING,) if finish else OPEN_STATUSES)
        done = sum(1 for s in detail.steps if s.status == "done")
        if finish:
            text = (
                f"**Terminer la réunion {meeting_label(detail.meeting)} ?**\n"
                f"Étapes traitées : {done}/{len(detail.steps)}. Le compte rendu sera figé puis publié ; "
                "la réunion ne pourra plus être modifiée. (Expiration : 2 minutes.)"
            )
        else:
            text = (
                f"**Annuler la réunion {meeting_label(detail.meeting)} ?**\n"
                "Son historique est conservé, mais elle ne pourra plus être démarrée ni modifiée. (Expiration : 2 minutes.)"
            )

        async def confirmed(confirm: discord.Interaction) -> None:
            await self._close(confirm, meeting_id, actor, finish=finish)

        view = ConfirmView(interaction.user.id, confirmed, command="/reunion action:terminer" if finish else "/reunion action:annuler")
        view.original = interaction
        await interaction.response.send_message(content=text, view=view, ephemeral=True)

    async def _close(self, interaction: discord.Interaction, meeting_id: int, actor: Actor, *, finish: bool) -> None:
        try:
            detail = (self.service.finish if finish else self.service.cancel)(meeting_id, actor)
        except MeetingError as exc:
            await interaction.edit_original_response(content=None, embed=error_embed(str(exc), title=exc.title, tone="warning"), view=None)
            return
        lines = [f"Réunion {meeting_label(detail.meeting)} {'terminée' if finish else 'annulée'}."]
        if self.bot.meeting_voice is not None:  # la réunion close arrête son enregistrement
            try:
                await self.bot.meeting_voice.on_meeting_closed(meeting_id, "terminée" if finish else "annulée")
            except Exception:
                log.exception("Arrêt de l'enregistrement de la réunion %s impossible", meeting_id)
        if finish:
            url, problem = await self.publish_report(self.service.get(meeting_id, interaction.guild_id))
            if url:
                lines.append(f"[Compte rendu publié]({url}).")
            if problem:
                lines.append(f"Attention, compte rendu : {problem}. Il reste consultable avec `/reunion action:compte-rendu`.")
        await self.refresh_panel(detail)
        await interaction.edit_original_response(content=None, embed=success_embed("\n".join(lines), "Réunion clôturée"), view=None)

    # --- Boutons du panneau ------------------------------------------------------------

    async def handle_button(self, interaction: discord.Interaction, meeting_id: int, action: str, revision: int) -> None:
        actor = self._actor(interaction)
        operations = {
            "join": lambda: self.service.join(meeting_id, actor),
            "leave": lambda: self.service.leave(meeting_id, actor),
            "start": lambda: self.service.start(meeting_id, actor, expected_revision=revision),
            "prev": lambda: self.service.previous_step(meeting_id, actor, expected_revision=revision),
            "next": lambda: self.service.next_step(meeting_id, actor, expected_revision=revision),
        }
        recording_buttons = {"rec": self.enregistrer, "recstop": self.arreter_enregistrement, "transcript": self.transcription}
        try:
            if action in recording_buttons:
                await recording_buttons[action](interaction, meeting_id)
                # Panneau à jour même si le clic a échoué (ex. : enregistrement déjà arrêté par Samae).
                await self.refresh_panel(self.service.get(meeting_id))
                return
            if action == "report":
                await self.show_report(interaction, meeting_id)
                return
            if action in ("finish", "cancel"):
                await self.ask_close(interaction, meeting_id, finish=action == "finish")
                return
            detail = operations[action]()
        except StalePanel as exc:
            await self._redraw(interaction, self.service.get(meeting_id, interaction.guild_id))
            await self._fail(interaction, exc)
            return
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._redraw(interaction, detail)
        message = getattr(interaction, "message", None)
        if message is None or message.id != detail.meeting.panel_message_id:
            await self.refresh_panel(detail)

    async def _redraw(self, interaction: discord.Interaction, detail: MeetingDetail) -> None:
        """Redessine le message dont le bouton a été cliqué (sans créer de nouveau message)."""
        try:
            await interaction.response.edit_message(
                embed=panel_embed(detail, report_url=self._report_url(detail)), view=self._view(detail)
            )
        except discord.HTTPException:
            log.info("Panneau de la réunion %s : interaction expirée, actualisation directe", detail.meeting.id)
            await self.refresh_panel(detail)

    # --- Commandes ----------------------------------------------------------------------

    async def creer(
        self,
        interaction: discord.Interaction,
        titre: app_commands.Range[str, 3, 100],
        objectifs: app_commands.Range[str, 1, 1000] | None = None,
        etapes: app_commands.Range[str, 1, 2000] | None = None,
        responsable: discord.Member | None = None,
        participants: app_commands.Range[str, 1, 1500] | None = None,
        duree: app_commands.Range[int, 5, 600] | None = None,
        description: app_commands.Range[str, 1, 1000] | None = None,
    ) -> None:
        actor = self._actor(interaction)
        if responsable is not None and responsable.bot:
            await send_error(interaction, "Le responsable doit être un membre de l'équipe, pas un bot.", tone="warning")
            return
        guild = interaction.guild
        invited = []
        for user_id in parse_mentions(participants):
            member = guild.get_member(user_id) if guild is not None else None
            if member is not None and member.bot:
                continue
            invited.append((user_id, _member_name(member)[:100] if member else f"membre {user_id}"))
        try:
            detail = self.service.create(
                actor,
                title=titre,
                description=description or "",
                objectives=objectifs or "",
                leader=(responsable.id, _member_name(responsable)[:100]) if responsable else None,
                participants=invited,
                steps=parse_steps(etapes),
                planned_minutes=duree,
                channel_id=self._channel_id(interaction),
            )
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        channel = interaction.channel
        message = await self.publish_panel(detail, channel) if channel is not None else None
        if message is None:
            text = (
                f"Réunion {meeting_label(detail.meeting)} créée, mais le panneau n'a pas pu être publié ici "
                "(permissions « Envoyer des messages » et « Intégrer des liens »). "
                "Utilisez `/reunion action:voir publier:True` dans un salon où le bot peut écrire."
            )
            await interaction.followup.send(embed=error_embed(text, title="Panneau non publié", tone="warning"), ephemeral=True)
            return
        url = self._message_url(interaction.guild_id, message.channel.id, message.id)
        link = f" [Voir le panneau]({url})" if url else ""
        await interaction.followup.send(
            embed=success_embed(f"Réunion {meeting_label(detail.meeting)} créée.{link}", "Réunion créée"),
            ephemeral=True,
        )

    async def voir(self, interaction: discord.Interaction, reunion: int | None = None, publier: bool = False) -> None:
        try:
            detail = self._resolve(interaction, reunion)
            if publier:
                self.service.ensure_control(detail, self._actor(interaction), "déplacer le panneau")
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        if not publier:
            await interaction.response.send_message(
                embed=panel_embed(detail, report_url=self._report_url(detail)), view=self._view(detail), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        old = (detail.meeting.channel_id, detail.meeting.panel_message_id)
        message = await self.publish_panel(detail, interaction.channel) if interaction.channel is not None else None
        if message is None:
            await interaction.followup.send(
                embed=error_embed("Le bot ne peut pas publier dans ce salon.", tone="warning"), ephemeral=True
            )
            return
        # Nouveau panneau publié avant de retirer l'ancien : jamais deux panneaux actifs, jamais aucun.
        if old[0] and old[1] and old[1] != message.id:
            channel = await self._channel(old[0])
            if channel is not None:
                try:
                    await channel.get_partial_message(old[1]).delete()
                except discord.HTTPException:
                    log.info("Ancien panneau de la réunion %s non supprimé", detail.meeting.id)
        await interaction.followup.send(embed=success_embed("Panneau publié dans ce salon.", "Panneau déplacé"), ephemeral=True)

    async def liste(self, interaction: discord.Interaction, statut: app_commands.Choice[str] | None = None) -> None:
        key = statut.value if statut else "ouvertes"
        meetings = self.service.repo.list(LIST_STATUSES[key], limit=20, guild_id=interaction.guild_id)
        label = statut.name if statut else LIST_CHOICES[0].name
        await interaction.response.send_message(embed=meeting_list_embed(meetings, f"Réunions · {label}"), ephemeral=True)

    async def rejoindre(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        await self._apply(interaction, lambda: self.service.join(self._resolve(interaction, reunion).meeting.id, actor), "Vous participez à la réunion")

    async def quitter(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        await self._apply(interaction, lambda: self.service.leave(self._resolve(interaction, reunion).meeting.id, actor), "Vous avez quitté la réunion")

    async def inviter(self, interaction: discord.Interaction, membre: discord.Member, reunion: int | None = None) -> None:
        if membre.bot:
            await send_error(interaction, "Un bot ne peut pas participer à une réunion.", tone="warning")
            return
        actor = self._actor(interaction)
        member = (membre.id, _member_name(membre)[:100])
        await self._apply(
            interaction,
            lambda: self.service.invite(self._resolve(interaction, reunion).meeting.id, actor, member),
            f"{membre.mention} ajouté(e)",
        )

    async def animer(self, interaction: discord.Interaction, etape: app_commands.Choice[str], reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        operations = {
            STEP_START: (self.service.start, "Réunion démarrée"),
            STEP_NEXT: (self.service.next_step, "Étape suivante"),
            STEP_PREVIOUS: (self.service.previous_step, "Retour à l'étape précédente"),
        }
        operation, label = operations[etape.value]
        await self._apply(interaction, lambda: operation(self._resolve(interaction, reunion).meeting.id, actor), label)

    async def progression(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        try:
            detail = self._resolve(interaction, reunion)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.send_message(embed=progress_embed(detail), ephemeral=True)

    async def point(self, interaction: discord.Interaction, texte: app_commands.Range[str, 2, 100], reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        await self._apply(interaction, lambda: self.service.add_step(self._resolve(interaction, reunion).meeting.id, actor, texte), "Point ajouté")

    async def decision(
        self,
        interaction: discord.Interaction,
        texte: app_commands.Range[str, 3, 500],
        motif: app_commands.Range[str, 1, 300] | None = None,
        reunion: int | None = None,
    ) -> None:
        actor = self._actor(interaction)
        await self._apply(
            interaction,
            lambda: self.service.add_note(self._resolve(interaction, reunion).meeting.id, actor, DECISION, texte, motif),
            "Décision enregistrée",
        )

    async def reserve(
        self,
        interaction: discord.Interaction,
        texte: app_commands.Range[str, 3, 500],
        type: app_commands.Choice[str] | None = None,
        reunion: int | None = None,
    ) -> None:
        actor = self._actor(interaction)
        kind = type.value if type else RESERVE
        await self._apply(
            interaction,
            lambda: self.service.add_note(self._resolve(interaction, reunion).meeting.id, actor, kind, texte),
            "Désaccord enregistré" if kind == DISAGREEMENT else "Réserve enregistrée",
        )

    async def action(
        self,
        interaction: discord.Interaction,
        description: app_commands.Range[str, 3, 300],
        responsable: discord.Member,
        echeance: app_commands.Range[str, 3, 20] | None = None,
        reunion: int | None = None,
    ) -> None:
        actor = self._actor(interaction)
        assignee = (responsable.id, _member_name(responsable)[:100])
        await self._apply(
            interaction,
            lambda: self.service.add_action(self._resolve(interaction, reunion).meeting.id, actor, description, assignee, echeance),
            f"Action ajoutée pour {responsable.mention}",
        )

    async def terminer(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        try:
            await self.ask_close(interaction, self._resolve(interaction, reunion).meeting.id, finish=True)
        except MeetingError as exc:
            await self._fail(interaction, exc)

    async def annuler(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        try:
            await self.ask_close(interaction, self._resolve(interaction, reunion).meeting.id, finish=False)
        except MeetingError as exc:
            await self._fail(interaction, exc)

    async def aide(self, interaction: discord.Interaction, sujet: app_commands.Choice[str] | None = None) -> None:
        user = interaction.user
        admin = isinstance(user, discord.Member) and is_bot_admin(user, self.bot.settings.admin_role_name)
        pages = render_pages(MEETING_PAGES, commands=collect_commands(self.bot.tree, interaction.guild_id), admin=admin, heading="Aide des réunions")
        view = HelpView(pages, user.id, home_label="Début")
        if sujet is not None:
            view.go_to_section(sujet.value)
        view.original = interaction
        await interaction.response.send_message(embed=view.embed, view=view, ephemeral=True)

    async def compte_rendu(self, interaction: discord.Interaction, reunion: int | None = None, publier: bool = False) -> None:
        try:
            detail = self._resolve(interaction, reunion)
            if publier:
                self.service.ensure_control(detail, self._actor(interaction), "publier le compte rendu", (FINISHED,))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        if not publier:
            await self.show_report(interaction, detail.meeting.id)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        url, problem = await self.publish_report(detail)
        if url is None:
            await interaction.followup.send(embed=error_embed(f"Compte rendu non publié : {problem}.", tone="warning"), ephemeral=True)
            return
        await self.refresh_panel(detail)
        text = f"[Compte rendu]({url})" + (f"\nAttention : {problem}" if problem else "")
        await interaction.followup.send(embed=success_embed(text, "Compte rendu publié"), ephemeral=True)


    # --- Enregistrement vocal (1.18.0) -------------------------------------------------

    def _voice_unavailable(self) -> str | None:
        if self.bot.meeting_voice is not None:
            return None
        if self.bot.meeting_voice_error:
            return f"L'enregistrement des réunions est désactivé ({self.bot.meeting_voice_error})."
        return "L'enregistrement des réunions n'est pas activé sur ce bot (MEETING_VOICE_ENABLED, voir docs/reunion-enregistrement.md)."

    async def enregistrer(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        if not self._actor(interaction).is_admin:  # aussi par le bouton du panneau, qui ne passe pas par /rec
            await send_error(interaction, "Seul un administrateur du bot peut lancer l'enregistrement d'une réunion.",
                             title="Accès refusé", tone="warning")
            return
        problem = self._voice_unavailable()
        member = interaction.user
        if problem is None and (not isinstance(member, discord.Member) or member.voice is None
                                or not isinstance(member.voice.channel, discord.VoiceChannel)):
            problem = "Rejoignez d'abord le salon vocal de la réunion (un salon vocal classique, pas une scène)."
        if problem:
            await send_error(interaction, problem, title="Enregistrement impossible", tone="warning")
            return
        voice = self.bot.meeting_voice
        assert voice is not None and isinstance(member, discord.Member) and member.voice is not None
        channel = member.voice.channel
        try:
            detail = self._resolve(interaction, reunion)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await voice.begin(detail, self._actor(interaction), channel, meeting_label(detail.meeting))  # type: ignore[arg-type]
        except MeetingError as exc:
            await interaction.followup.send(embed=error_embed(str(exc), title=exc.title, tone="warning"), ephemeral=True)
            return
        await interaction.followup.send(
            embed=success_embed(
                f"Enregistrement de la réunion {meeting_label(detail.meeting)} lancé dans {channel.mention}. "
                "L'annonce et le bouton « Ne pas m'enregistrer » sont dans le chat du salon vocal.\n"
                "Arrêt : bouton « Arrêter l'enregistrement » (panneau ou chat du salon vocal) ou `/rec action:arreter` ; "
                "automatique si le salon se vide ou si la réunion est close.",
                "Enregistrement lancé"),
            ephemeral=True)

    async def arreter_enregistrement(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        voice = self.bot.meeting_voice
        try:
            detail = self._resolve(interaction, reunion)
            recording = self.bot.meeting_recordings.active_for(detail.meeting.id)
            if recording is None:
                raise MeetingError(f"Aucun enregistrement en cours pour la réunion {meeting_label(detail.meeting)}.")
            actor = self._actor(interaction)
            if voice is None:  # pont arrêté entre-temps : on note seulement la fin
                self.bot.meeting_recordings.stop(recording, actor)
            else:
                await interaction.response.defer(ephemeral=True, thinking=True)
                await voice.stop_by(recording, actor)
        except MeetingError as exc:
            if interaction.response.is_done():
                await interaction.followup.send(embed=error_embed(str(exc), title=exc.title, tone="warning"), ephemeral=True)
            else:
                await self._fail(interaction, exc)
            return
        count = self.bot.meeting_recordings.repo.segment_count(recording.id)
        text = (f"Enregistrement arrêté : {count} prise(s) de parole transcrite(s). "
                "Lecture : bouton « Transcription » du panneau ou `/rec action:transcription`.")
        if interaction.response.is_done():
            await interaction.followup.send(embed=success_embed(text, "Enregistrement arrêté"), ephemeral=True)
        else:
            await interaction.response.send_message(embed=success_embed(text, "Enregistrement arrêté"), ephemeral=True)

    async def transcription(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        try:
            detail = self._resolve(interaction, reunion)
            transcripts = self.bot.meeting_recordings.transcripts(detail, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        if not transcripts:
            await send_error(interaction, f"La réunion {meeting_label(detail.meeting)} n'a jamais été enregistrée.",
                             title="Aucune transcription", tone="info")
            return
        text = render_transcript(detail, transcripts)
        file = discord.File(io.BytesIO(text.encode("utf-8")), filename=f"transcription-reunion-{detail.meeting.id}.txt")
        segments = sum(len(t.segments) for t in transcripts)
        actor = self._actor(interaction)
        try:  # bouton de suppression seulement pour un administrateur, s'il y a un texte supprimable
            self.bot.meeting_recordings.ensure_can_delete(detail, actor)
            extra = {"view": TranscriptDeleteView(self, actor.user_id, detail.meeting.id)}
        except MeetingError:
            extra = {}
        await interaction.response.send_message(
            f"Transcription de la réunion {meeting_label(detail.meeting)} : {len(transcripts)} enregistrement(s), "
            f"{segments} prise(s) de parole. Document réservé au responsable et aux administrateurs : ne le partagez "
            "pas sans l'accord des participants.",
            file=file, ephemeral=True, allowed_mentions=NO_MENTIONS, **extra)

    async def supprimer_transcription(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        try:
            detail = self._resolve(interaction, reunion)
            recordings = self.bot.meeting_recordings.ensure_can_delete(detail, actor)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        meeting_id = detail.meeting.id
        count = sum(self.bot.meeting_recordings.repo.segment_count(r.id) for r in recordings)

        async def confirmed(confirm: discord.Interaction) -> None:
            try:
                removed = self.bot.meeting_recordings.delete_transcripts(self.service.get(meeting_id, actor.guild_id), actor)
            except MeetingError as exc:
                await confirm.edit_original_response(content=None, embed=error_embed(str(exc), title=exc.title, tone="warning"), view=None)
                return
            log.info("Transcription de la réunion %s supprimée par l'administrateur %s (%d segments)", meeting_id, actor.user_id, removed)
            await self.refresh_panel(self.service.get(meeting_id))  # le bouton « Transcription » disparaît
            await confirm.edit_original_response(
                content=None,
                embed=success_embed(f"Transcription supprimée : {removed} prise(s) de parole effacée(s). Le journal de la "
                                    "réunion garde seulement qui l'a supprimée et quand.", "Transcription supprimée"),
                view=None)

        view = ConfirmView(interaction.user.id, confirmed, command="/rec action:supprimer-transcription")
        view.original = interaction
        await interaction.response.send_message(
            content=(f"**Supprimer définitivement la transcription de la réunion {meeting_label(detail.meeting)} ?**\n"
                     f"{count} prise(s) de parole dans {len(recordings)} enregistrement(s) seront effacées. "
                     "C'est irréversible (les sauvegardes automatiques de la base peuvent encore les contenir jusqu'à "
                     "leur rotation). (Expiration : 2 minutes.)"),
            view=view, ephemeral=True)


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(MeetingsCog(bot))
