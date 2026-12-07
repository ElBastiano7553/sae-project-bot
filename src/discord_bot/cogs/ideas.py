"""Gestionnaire de réunions (1.14.0) : /idee, /tierlist et /debat (une commande chacune, option action, depuis 1.17.0).

Comme le cog des réunions, ce cog ne décide rien : il identifie la personne (et si elle est
administratrice du bot), appelle ``services.ideas`` qui applique les règles, puis répond de façon
éphémère. Seules les publications explicites (résultats, décision confirmée) sont visibles de tous,
sans aucune mention qui notifie.
"""

from __future__ import annotations

import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from src.discord_bot.bot import SaeBot, send_error
from src.discord_bot.embeds import make_embed, success_embed
from src.discord_bot.ideas_ui import (
    BallotView,
    IdeaModal,
    OptionVoteView,
    catalogue_pages,
    debate_embed,
    idea_embed,
    idea_line,
    results_embeds,
    tierlist_embed,
)
from src.discord_bot.meeting_ui import PagesView
from src.discord_bot.permissions import is_bot_admin
from src.discord_bot.single_command import Action, action_choices, run
from src.discord_bot.views import ConfirmView
from src.services import text_limits as limits
from src.services.design import escape_markdown as _md
from src.services.ideas import (
    ACTIVE,
    DEBATE_STATUS_LABELS,
    IDEA_STATUS_LABELS,
    REJECTED,
    RETAINED,
    WITHDRAWN,
    IdeaError,
)
from src.services.meetings import Actor, MeetingError

log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()

TIER_CHOICES = [app_commands.Choice(name=f"{t} ({s})", value=t) for t, s in zip("SABCDF", (6, 5, 4, 3, 2, 1), strict=True)]
STATUS_CHOICES = [
    app_commands.Choice(name="Retenue", value=RETAINED),
    app_commands.Choice(name="Écartée", value=REJECTED),
    app_commands.Choice(name="De nouveau en attente", value=ACTIVE),
]
CATALOGUE_CHOICES = [
    app_commands.Choice(name="En attente et retenues", value="courantes"),
    app_commands.Choice(name="Retenues", value=RETAINED),
    app_commands.Choice(name="Écartées", value=REJECTED),
    app_commands.Choice(name="Retirées", value=WITHDRAWN),
    app_commands.Choice(name="Toutes", value="toutes"),
]
CATALOGUE_STATUSES = {"courantes": (ACTIVE, RETAINED), RETAINED: (RETAINED,), REJECTED: (REJECTED,),
                      WITHDRAWN: (WITHDRAWN,), "toutes": (ACTIVE, RETAINED, REJECTED, WITHDRAWN)}
ENTRY_CHOICES = [
    app_commands.Choice(name="Argument pour", value="pour"),
    app_commands.Choice(name="Argument contre", value="contre"),
    app_commands.Choice(name="Objection", value="objection"),
]
PROPOSAL_STATUS_CHOICES = [
    app_commands.Choice(name="Retenir l'idée", value=RETAINED),
    app_commands.Choice(name="Écarter l'idée", value=REJECTED),
]


def _bot(interaction: discord.Interaction) -> SaeBot:
    return interaction.client  # type: ignore[return-value]


async def idea_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    bot = _bot(interaction)
    ideas = bot.ideas_repo.list(interaction.guild_id, statuses=(ACTIVE, RETAINED, REJECTED), limit=500)
    text = current.strip().casefold()
    matches = [i for i in reversed(ideas) if not text or text in i.name.casefold() or text == str(i.id)]
    return [app_commands.Choice(name=limits.truncate(f"#{i.id} {i.name} ({IDEA_STATUS_LABELS[i.status]})", 100), value=i.id)
            for i in matches[:25]]


async def tierlist_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    bot = _bot(interaction)
    text = current.strip().casefold()
    lists = [t for t in bot.tierlists_repo.list(interaction.guild_id, limit=50) if not text or text in t.title.casefold()]
    states = {"open": "ouverte", "closed": "clôturée", "cancelled": "annulée"}
    return [app_commands.Choice(name=limits.truncate(f"#{t.id} {t.title} ({states[t.status]})", 100), value=t.id) for t in lists[:25]]


async def debate_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
    bot = _bot(interaction)
    text = current.strip().casefold()
    debates = [d for d in bot.debates_repo.list(interaction.guild_id, limit=50) if not text or text in d.title.casefold()]
    return [app_commands.Choice(name=limits.truncate(f"#{d.id} {d.title} ({DEBATE_STATUS_LABELS[d.status]})", 100), value=d.id)
            for d in debates[:25]]


def parse_ids(text: str | None) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", text or "")]


IDEE_ACTIONS = {
    "proposer": Action("idea_propose", 'Proposer une idée de jeu (formulaire : nom, style, genre, description)',
                       ("reunion",)),
    "catalogue": Action("idea_catalogue", 'Catalogue collectif des idées, regroupées par famille et par genre',
                        ("statut",)),
    "voir": Action("idea_show", "Détail d'une idée, idées proches et historique", ("idee",), ("idee",)),
    "chercher": Action("idea_search", 'Rechercher une idée (nom, style, genre, description)', ("texte",), ("texte",)),
    "mes-idees": Action("idea_mine", "Vos idées et le nombre d'idées en attente qu'il vous reste"),
    "modifier": Action("idea_edit", "Modifier votre idée tant qu'elle est en attente",
                       ("idee", "nom", "style", "genre", "description"), ("idee",)),
    "retirer": Action("idea_withdraw", "Retirer votre idée (elle reste dans l'historique)", ("idee",), ("idee",)),
    "regrouper": Action("idea_group", 'Regrouper deux idées proches dans la même famille',
                        ("idee", "avec"), ("idee", "avec")),
    "statut": Action("idea_status", 'Admins : déclarer une idée retenue, écartée ou de nouveau en attente',
                     ("idee", "nouveau_statut", "motif"), ("idee", "nouveau_statut"), admin=True),
}

TIERLIST_ACTIONS = {
    "creer": Action("tl_create", 'Admins : créer une tier list (toutes les idées en attente, ou une liste)',
                    ("titre", "idees", "reunion"), ("titre",), admin=True),
    "voter": Action("tl_vote", 'Ouvrir votre bulletin (un menu S à F par idée, votes masqués)',
                    ("tierlist",), ("tierlist",)),
    "classer": Action("tl_rank", 'Classer une idée sans ouvrir le bulletin (modifiable avant validation)',
                      ("tierlist", "idee", "rang"), ("tierlist", "idee", "rang")),
    "valider": Action("tl_validate", 'Valider votre bulletin (il ne sera plus modifiable)',
                      ("tierlist",), ("tierlist",)),
    "progression": Action("tl_progress", "Qui a validé son bulletin (aucun vote n'est montré)",
                          ("tierlist",), ("tierlist",)),
    "cloturer": Action("tl_close", 'Admins : clôturer la tier list et publier les résultats agrégés',
                       ("tierlist",), ("tierlist",), admin=True),
    "resultats": Action("tl_results", "Résultats d'une tier list clôturée : moyennes, égalités, désaccords",
                        ("tierlist",), ("tierlist",)),
    "liste": Action("tl_list", 'Tier lists ouvertes et clôturées'),
}

DEBAT_ACTIONS = {
    "controverses": Action("debate_controversial", "Idées controversées ou à égalité d'une tier list clôturée",
                           ("tierlist",), ("tierlist",)),
    "ouvrir": Action("debate_open", 'Ouvrir un débat sur une idée ou sur un sujet libre',
                     ("sujet", "idee", "tierlist", "reunion")),
    "voir": Action("debate_show", "Arguments, objections, départage et décision d'un débat", ("debat",), ("debat",)),
    "liste": Action("debate_list", 'Débats ouverts, en vote et décidés'),
    "argument": Action("debate_argument", 'Ajouter un argument pour, contre, ou une objection',
                       ("debat", "type", "texte"), ("debat", "type", "texte")),
    "departage": Action("debate_tiebreak", 'Admins : lancer un vote de départage (2 à 5 options séparées par « ; »)',
                        ("debat", "options"), ("debat", "options"), admin=True),
    "voter": Action("debate_vote", "Voter au départage d'un débat (modifiable tant que le vote est ouvert)",
                    ("debat",), ("debat",)),
    "proposer": Action("debate_propose", "Proposer la décision d'un débat (un administrateur devra la confirmer)",
                       ("debat", "decision", "idee_statut"), ("debat", "decision")),
    "confirmer": Action("debate_confirm", 'Admins : confirmer la décision proposée (elle devient officielle)',
                        ("debat",), ("debat",), admin=True),
    "annuler": Action("debate_cancel", 'Annuler un débat (auteur ou administrateur) ; son contenu est conservé',
                      ("debat",), ("debat",)),
}


class IdeasCog(commands.Cog):
    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot

    @app_commands.command(
        name='idee', description='Idées de jeu : proposer, consulter, regrouper (5 idées en attente par membre)',
        extras={"actions": IDEE_ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="Ce qu'il faut faire : proposer, catalogue, voir, chercher, modifier, regrouper, statut…",
        reunion="[proposer] Numéro de la réunion à laquelle rattacher l'idée (facultatif)",
        statut='[catalogue] Idées à afficher (en attente et retenues par défaut)',
        idee='[voir, modifier, retirer, regrouper, statut] Idée concernée',
        texte='[chercher] Texte cherché (nom, style, genre, description)',
        nom="[modifier] Nouveau nom de l'idée",
        style='[modifier] Nouveau style',
        genre='[modifier] Nouveau genre',
        description='[modifier] Nouvelle description',
        avec='[regrouper] Idée à regrouper avec la première',
        nouveau_statut='[statut] Nouveau statut : retenue, écartée ou de nouveau en attente',
        motif="[statut] Motif (facultatif, visible dans l'historique)",
    )
    @app_commands.choices(action=action_choices(IDEE_ACTIONS), statut=CATALOGUE_CHOICES, nouveau_statut=STATUS_CHOICES)
    @app_commands.autocomplete(idee=idea_autocomplete, avec=idea_autocomplete)
    async def idee(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        reunion: int | None = None,
        statut: app_commands.Choice[str] | None = None,
        idee: int | None = None,
        texte: app_commands.Range[str, 2, 100] | None = None,
        nom: str | None = None,
        style: str | None = None,
        genre: str | None = None,
        description: str | None = None,
        avec: int | None = None,
        nouveau_statut: app_commands.Choice[str] | None = None,
        motif: str | None = None,
    ) -> None:
        values = {"reunion": reunion, "statut": statut, "idee": idee, "texte": texte, "nom": nom,
                  "style": style, "genre": genre, "description": description, "avec": avec,
                  "nouveau_statut": nouveau_statut, "motif": motif}
        await run(self, interaction, action.value, values, IDEE_ACTIONS)

    @app_commands.command(
        name='tierlist', description='Tier lists S à F à votes masqués, résultats et désaccords',
        extras={"actions": TIERLIST_ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="Ce qu'il faut faire : creer, voter, classer, valider, progression, cloturer, resultats, liste",
        titre='[creer] Titre de la tier list',
        idees='[creer] Numéros des idées séparés par des virgules (défaut : toutes les idées en attente)',
        reunion='[creer] Réunion à laquelle rattacher la tier list (compte rendu)',
        tierlist='[voter, classer, valider, progression, cloturer, resultats] Tier list concernée',
        idee='[classer] Idée à classer',
        rang='[classer] Rang de S (meilleur) à F',
    )
    @app_commands.choices(action=action_choices(TIERLIST_ACTIONS), rang=TIER_CHOICES)
    @app_commands.autocomplete(tierlist=tierlist_autocomplete, idee=idea_autocomplete)
    async def tierlist(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        titre: app_commands.Range[str, 1, 100] | None = None,
        idees: str | None = None,
        reunion: int | None = None,
        tierlist: int | None = None,
        idee: int | None = None,
        rang: app_commands.Choice[str] | None = None,
    ) -> None:
        values = {"titre": titre, "idees": idees, "reunion": reunion, "tierlist": tierlist, "idee": idee,
                  "rang": rang}
        await run(self, interaction, action.value, values, TIERLIST_ACTIONS)

    @app_commands.command(
        name='debat', description='Débats : arguments, objections, départage et décision confirmée',
        extras={"actions": DEBAT_ACTIONS},
    )
    @app_commands.guild_only()
    @app_commands.describe(
        action="Ce qu'il faut faire : ouvrir, voir, liste, argument, voter, proposer, confirmer…",
        tierlist="[controverses] Tier list clôturée · [ouvrir] tier list d'origine (facultatif)",
        sujet="[ouvrir] Sujet libre (sinon l'idée choisie)",
        idee='[ouvrir] Idée débattue',
        reunion='[ouvrir] Réunion à laquelle rattacher le débat (facultatif)',
        debat='[voir, argument, departage, voter, proposer, confirmer, annuler] Débat concerné',
        type='[argument] Argument pour, contre, ou objection',
        texte="[argument] Texte de l'argument",
        options='[departage] 2 à 5 options séparées par « ; »',
        decision='[proposer] Décision proposée',
        idee_statut="[proposer] Retenir ou écarter l'idée débattue (facultatif)",
    )
    @app_commands.choices(action=action_choices(DEBAT_ACTIONS), type=ENTRY_CHOICES, idee_statut=PROPOSAL_STATUS_CHOICES)
    @app_commands.autocomplete(tierlist=tierlist_autocomplete, idee=idea_autocomplete, debat=debate_autocomplete)
    async def debat(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        tierlist: int | None = None,
        sujet: app_commands.Range[str, 1, 150] | None = None,
        idee: int | None = None,
        reunion: int | None = None,
        debat: int | None = None,
        type: app_commands.Choice[str] | None = None,
        texte: app_commands.Range[str, 1, 500] | None = None,
        options: app_commands.Range[str, 3, 450] | None = None,
        decision: app_commands.Range[str, 1, 500] | None = None,
        idee_statut: app_commands.Choice[str] | None = None,
    ) -> None:
        values = {"tierlist": tierlist, "sujet": sujet, "idee": idee, "reunion": reunion, "debat": debat,
                  "type": type, "texte": texte, "options": options, "decision": decision,
                  "idee_statut": idee_statut}
        await run(self, interaction, action.value, values, DEBAT_ACTIONS)

    def _actor(self, interaction: discord.Interaction) -> Actor:
        user = interaction.user
        admin = isinstance(user, discord.Member) and is_bot_admin(user, self.bot.settings.admin_role_name)
        name = getattr(user, "display_name", None) or str(user)
        return Actor(user.id, name[:100], admin, interaction.guild_id)

    async def _fail(self, interaction: discord.Interaction, exc: MeetingError) -> None:
        await send_error(interaction, str(exc), title=exc.title, tone="warning")

    async def _ok(self, interaction: discord.Interaction, text: str, *, embed: discord.Embed | None = None) -> None:
        embeds = [success_embed(text)] + ([embed] if embed else [])
        if interaction.response.is_done():
            await interaction.followup.send(embeds=embeds, ephemeral=True)
        else:
            await interaction.response.send_message(embeds=embeds, ephemeral=True)

    async def _pages(self, interaction: discord.Interaction, pages: list[discord.Embed]) -> None:
        if len(pages) == 1:
            await interaction.response.send_message(embed=pages[0], ephemeral=True)
            return
        view = PagesView(pages, interaction.user.id)
        await interaction.response.send_message(embed=pages[0], view=view, ephemeral=True)
        view.original = interaction

    # --- /idee -------------------------------------------------------------------------

    async def idea_propose(self, interaction: discord.Interaction, reunion: int | None = None) -> None:
        await interaction.response.send_modal(self.idea_modal(reunion=reunion))

    def idea_modal(self, *, reunion: int | None = None, name: str = "", description: str = "") -> IdeaModal:
        async def submit(modal_interaction: discord.Interaction, values: dict[str, str]) -> None:
            actor = self._actor(modal_interaction)
            try:
                if reunion is not None:
                    self.bot.meetings.get(reunion, actor.guild_id)
                idea, similar = self.bot.ideas.propose(actor, meeting_id=reunion, **values)
            except MeetingError as exc:
                await self._fail(modal_interaction, exc)
                return
            await self._ok(modal_interaction, f"Idée #{idea.id} ajoutée au catalogue.", embed=idea_embed(idea, similar))

        return IdeaModal(submit, name=name, description=description)

    async def idea_catalogue(self, interaction: discord.Interaction, statut: app_commands.Choice[str] | None = None) -> None:
        key = statut.value if statut else "courantes"
        families = self.bot.ideas.catalogue(self._actor(interaction), statuses=CATALOGUE_STATUSES[key])
        await self._pages(interaction, catalogue_pages(families, f"Catalogue des idées · {statut.name if statut else 'en attente et retenues'}"))

    async def idea_show(self, interaction: discord.Interaction, idee: int) -> None:
        actor = self._actor(interaction)
        try:
            idea = self.bot.ideas.get(idee, actor)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        embed = idea_embed(idea, self.bot.ideas.similar_to(idea), self.bot.ideas_repo.history(idea.id))
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def idea_search(self, interaction: discord.Interaction, texte: app_commands.Range[str, 2, 100]) -> None:
        ideas = self.bot.ideas.search(self._actor(interaction), texte)
        lines = [idea_line(i) for i in ideas] or ["Aucune idée ne correspond."]
        await interaction.response.send_message(embed=make_embed(f"Recherche « {texte} »", "\n".join(lines)), ephemeral=True)

    async def idea_mine(self, interaction: discord.Interaction) -> None:
        actor = self._actor(interaction)
        ideas = self.bot.ideas_repo.list(actor.guild_id, author_id=actor.user_id)
        active = sum(1 for i in ideas if i.status == ACTIVE)
        lines = [idea_line(i, with_author=False) for i in ideas] or ["Aucune idée : `/idee action:proposer`."]
        embed = make_embed(f"Mes idées · {active}/5 en attente", "\n".join(lines))
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def idea_edit(
        self, interaction: discord.Interaction, idee: int, nom: str | None = None, style: str | None = None,
        genre: str | None = None, description: str | None = None,
    ) -> None:
        try:
            idea = self.bot.ideas.edit(idee, self._actor(interaction), name=nom, play_style=style, genre=genre, description=description)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Idée #{idea.id} modifiée.", embed=idea_embed(idea))

    async def idea_withdraw(self, interaction: discord.Interaction, idee: int) -> None:
        try:
            idea = self.bot.ideas.withdraw(idee, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Idée #{idea.id} retirée : elle reste visible dans `/idee action:catalogue statut:Retirées`.")

    async def idea_group(self, interaction: discord.Interaction, idee: int, avec: int) -> None:
        try:
            self.bot.ideas.group(idee, avec, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Idée #{idee} regroupée avec l'idée #{avec}.")

    async def idea_status(self, interaction: discord.Interaction, idee: int, nouveau_statut: app_commands.Choice[str],
                          motif: str | None = None) -> None:
        try:
            idea = self.bot.ideas.set_status(idee, self._actor(interaction), nouveau_statut.value, motif or "")
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Idée #{idea.id} : {IDEA_STATUS_LABELS[idea.status]}.")

    # --- /tierlist ---------------------------------------------------------------------

    async def tl_create(self, interaction: discord.Interaction, titre: app_commands.Range[str, 1, 100],
                        idees: str | None = None, reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        try:
            if reunion is not None:
                self.bot.meetings.get(reunion, actor.guild_id)
            tl = self.bot.tierlists.create(actor, titre, idea_ids=parse_ids(idees) or None, meeting_id=reunion)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        items = self.bot.tierlists.items(tl)
        embed = tierlist_embed(tl, items, self.bot.tierlists.progress(tl.id, actor))
        await interaction.response.send_message(
            content=f"Tier list #{tl.id} ouverte : chacun vote avec `/tierlist action:voter tierlist:{tl.id}`.",
            embed=embed, allowed_mentions=NO_MENTIONS,
        )

    async def tl_vote(self, interaction: discord.Interaction, tierlist: int) -> None:
        actor = self._actor(interaction)
        try:
            tl = self.bot.tierlists.get(tierlist, actor)
            ballot, validated = self.bot.tierlists.my_ballot(tl.id, actor)
            if tl.status != "open":
                raise IdeaError("Cette tier list est clôturée : consultez `/tierlist action:resultats`.")
            if validated:
                raise IdeaError("Votre bulletin est déjà validé : il n'est plus modifiable.")
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        view = BallotView(
            actor.user_id, tl.id, self.bot.tierlists.items(tl), ballot,
            on_vote=lambda idea_id, tier: self.bot.tierlists.vote(tl.id, actor, idea_id, tier),
            on_validate=lambda: self.bot.tierlists.validate(tl.id, actor),
        )
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)
        view.original = interaction

    async def tl_rank(self, interaction: discord.Interaction, tierlist: int, idee: int, rang: app_commands.Choice[str]) -> None:
        try:
            ballot = self.bot.tierlists.vote(tierlist, self._actor(interaction), idee, rang.value)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        total = len(self.bot.tierlists_repo.item_ids(tierlist))
        await self._ok(interaction, f"Idée #{idee} classée **{rang.value}** ({len(ballot)}/{total} idées classées). "
                       "Validez avec `/tierlist action:valider` quand tout est classé.")

    async def tl_validate(self, interaction: discord.Interaction, tierlist: int) -> None:
        try:
            self.bot.tierlists.validate(tierlist, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Bulletin de la tier list #{tierlist} validé. Merci !")

    async def tl_progress(self, interaction: discord.Interaction, tierlist: int) -> None:
        actor = self._actor(interaction)
        try:
            tl = self.bot.tierlists.get(tierlist, actor)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        embed = tierlist_embed(tl, self.bot.tierlists.items(tl), self.bot.tierlists.progress(tl.id, actor))
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def tl_close(self, interaction: discord.Interaction, tierlist: int) -> None:
        actor = self._actor(interaction)
        try:
            tl = self.bot.tierlists.get(tierlist, actor)
            progress = self.bot.tierlists.progress(tl.id, actor)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return

        async def confirmed(confirm_interaction: discord.Interaction) -> None:
            try:
                closed = self.bot.tierlists.close(tl.id, actor)
            except MeetingError as exc:
                await confirm_interaction.edit_original_response(content=str(exc), embeds=[], view=None)
                return
            await confirm_interaction.edit_original_response(content="Tier list clôturée.", embeds=[], view=None)
            channel = confirm_interaction.channel
            for embed in results_embeds(closed, closed.results_data or {"ideas": []}):
                await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)

        warning = f" {len(progress['started'])} bulletin(s) non validé(s) ne seront pas comptés." if progress["started"] else ""
        view = ConfirmView(interaction.user.id, confirmed, command="/tierlist action:cloturer")
        await interaction.response.send_message(
            f"Clôturer la tier list #{tl.id} ? {len(progress['validated'])} bulletin(s) validé(s).{warning} "
            "Les résultats agrégés (sans aucun vote individuel) seront publiés dans ce salon.",
            view=view, ephemeral=True,
        )
        view.original = interaction

    async def tl_results(self, interaction: discord.Interaction, tierlist: int) -> None:
        actor = self._actor(interaction)
        try:
            data = self.bot.tierlists.results(tierlist, actor)
            tl = self.bot.tierlists.get(tierlist, actor)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._pages(interaction, results_embeds(tl, data))

    async def tl_list(self, interaction: discord.Interaction) -> None:
        lists = self.bot.tierlists_repo.list(interaction.guild_id, limit=20)
        states = {"open": "votes en cours", "closed": "clôturée", "cancelled": "annulée"}
        lines = [f"#{t.id} **{_md(t.title)}** · {states[t.status]} · {t.created_at[:10]}" for t in lists] or [
            "Aucune tier list : un administrateur en crée une avec `/tierlist action:creer`."]
        await interaction.response.send_message(embed=make_embed("Tier lists", "\n".join(lines)), ephemeral=True)

    # --- /debat ------------------------------------------------------------------------

    async def debate_controversial(self, interaction: discord.Interaction, tierlist: int) -> None:
        try:
            rows = self.bot.debates.controversial(tierlist, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        lines = [
            f"#{r['idea_id']} **{_md(r['name'])}** · {r['tier']} ({r['mean']:.2f}) · écart type {r['stdev']:.2f}"
            + (" · désaccord" if r.get("disagreement") else "") + (f" · {len(r['extremes'])} avis extrême(s)" if r.get("extremes") else "")
            for r in rows if r.get("mean") is not None
        ] or ["Aucune idée controversée : le classement fait consensus."]
        lines.append(f"\nOuvrir un débat : `/debat action:ouvrir idee:<numéro> tierlist:{tierlist}`")
        await interaction.response.send_message(embed=make_embed(f"À débattre · tier list #{tierlist}", "\n".join(lines)), ephemeral=True)

    async def debate_open(self, interaction: discord.Interaction, sujet: app_commands.Range[str, 1, 150] | None = None,
                          idee: int | None = None, tierlist: int | None = None, reunion: int | None = None) -> None:
        actor = self._actor(interaction)
        try:
            if sujet is None and idee is None:
                raise IdeaError("Indiquez un sujet ou une idée.")
            if reunion is not None:
                self.bot.meetings.get(reunion, actor.guild_id)
            debate = self.bot.debates.open(actor, title=sujet, idea_id=idee, tierlist_id=tierlist, meeting_id=reunion)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.send_message(
            content="Débat ouvert : ajoutez vos arguments avec `/debat action:argument`.",
            embed=self._debate_embed(debate), allowed_mentions=NO_MENTIONS,
        )

    def _debate_embed(self, debate) -> discord.Embed:
        idea = self.bot.ideas_repo.get(debate.idea_id) if debate.idea_id else None
        tally = self.bot.debates.tally(debate) if debate.status != "open" else None
        return debate_embed(debate, self.bot.debates_repo.entries(debate.id), tally, idea)

    async def debate_show(self, interaction: discord.Interaction, debat: int) -> None:
        try:
            debate = self.bot.debates.get(debat, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.send_message(embed=self._debate_embed(debate), ephemeral=True)

    async def debate_list(self, interaction: discord.Interaction) -> None:
        debates = self.bot.debates_repo.list(interaction.guild_id, limit=20)
        lines = [f"#{d.id} **{_md(d.title)}** · {DEBATE_STATUS_LABELS[d.status]}" for d in debates] or ["Aucun débat."]
        await interaction.response.send_message(embed=make_embed("Débats", "\n".join(lines)), ephemeral=True)

    async def debate_argument(self, interaction: discord.Interaction, debat: int, type: app_commands.Choice[str],
                              texte: app_commands.Range[str, 1, 500]) -> None:
        try:
            self.bot.debates.add_entry(debat, self._actor(interaction), type.value, texte)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"{type.name} ajouté au débat #{debat}.")

    async def debate_tiebreak(self, interaction: discord.Interaction, debat: int, options: app_commands.Range[str, 3, 450]) -> None:
        try:
            debate = self.bot.debates.start_vote(debat, self._actor(interaction), re.split(r"[;|]", options))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await interaction.response.send_message(
            content=f"Vote de départage ouvert : votez avec `/debat action:voter debat:{debate.id}` (un vote par membre, modifiable).",
            embed=self._debate_embed(debate), allowed_mentions=NO_MENTIONS,
        )

    async def debate_vote(self, interaction: discord.Interaction, debat: int) -> None:
        actor = self._actor(interaction)
        try:
            debate = self.bot.debates.get(debat, actor)
            if debate.status != "voting":
                raise IdeaError("Aucun vote de départage en cours pour ce débat.")
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        options = self.bot.debates_repo.options(debate.id)
        view = OptionVoteView(actor.user_id, options, self.bot.debates_repo.my_vote(debate.id, actor.user_id),
                              lambda option_id: self.bot.debates.vote(debate.id, actor, option_id))
        await interaction.response.send_message(f"Départage du débat #{debate.id} : {debate.title}", view=view, ephemeral=True)

    async def debate_propose(self, interaction: discord.Interaction, debat: int, decision: app_commands.Range[str, 1, 500],
                             idee_statut: app_commands.Choice[str] | None = None) -> None:
        try:
            debate = self.bot.debates.propose(debat, self._actor(interaction), decision, idee_statut.value if idee_statut else None)
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Décision proposée pour le débat #{debate.id} : un administrateur doit la confirmer "
                       f"avec `/debat action:confirmer debat:{debate.id}`.", embed=self._debate_embed(debate))

    async def debate_confirm(self, interaction: discord.Interaction, debat: int) -> None:
        actor = self._actor(interaction)
        try:
            debate = self.bot.debates.get(debat, actor)
            if debate.status != "proposed" or not debate.proposal:
                raise IdeaError("Aucune décision proposée pour ce débat : `/debat action:proposer` d'abord.")
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        proposal = debate.proposal

        async def confirmed(confirm_interaction: discord.Interaction) -> None:
            try:
                decided = self.bot.debates.confirm(debate.id, actor, proposal)
            except MeetingError as exc:
                await confirm_interaction.edit_original_response(content=str(exc), embeds=[], view=None)
                return
            await confirm_interaction.edit_original_response(content="Décision confirmée.", embeds=[], view=None)
            await confirm_interaction.channel.send(
                content=f"Décision officielle du débat #{decided.id}.", embed=self._debate_embed(decided), allowed_mentions=NO_MENTIONS
            )

        view = ConfirmView(interaction.user.id, confirmed, command="/debat action:confirmer")
        status = {RETAINED: " L'idée sera déclarée retenue.", REJECTED: " L'idée sera déclarée écartée."}.get(debate.proposal_idea_status or "", "")
        await interaction.response.send_message(
            content=f"Confirmer cette décision officielle ?{status} Elle sera aussi ajoutée aux DECISIONS du suivi si le classeur est importé.",
            embed=self._debate_embed(debate), view=view, ephemeral=True,
        )
        view.original = interaction

    async def debate_cancel(self, interaction: discord.Interaction, debat: int) -> None:
        try:
            self.bot.debates.cancel(debat, self._actor(interaction))
        except MeetingError as exc:
            await self._fail(interaction, exc)
            return
        await self._ok(interaction, f"Débat #{debat} annulé (arguments conservés).")


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(IdeasCog(bot))
