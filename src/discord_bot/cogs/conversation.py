"""Conversation continue dans les fils ouverts par Samae (1.24.0, AI_THREADS_ENABLED=true, docs/conversation.md).

Un message n'est traité que s'il remplit TOUTES ces conditions : conversation activée, auteur humain (jamais un bot,
donc jamais Samae lui-même : pas de boucle), fil du serveur de l'équipe **créé par Samae** et enregistré comme
conversation active, message ordinaire avec du texte, pas encore réclamé (identifiant Discord gardé en base : jamais
traité deux fois, même après un redémarrage). Un verrou par fil garde les réponses dans l'ordre ; deux fils sont
traités en parallèle, chacun avec son propre historique.

Les messages modifiés ou supprimés ne sont pas retraités : la réponse porte sur le texte reçu.
"""

from __future__ import annotations

import asyncio
import logging
import time

import discord
from discord.ext import commands

from src.ai import AIError
from src.discord_bot.bot import SaeBot
from src.discord_bot.conversation_ui import NO_MENTIONS, proposal_embed, proposal_view
from src.discord_bot.embeds import ai_answer_embed
from src.discord_bot.permissions import is_bot_admin
from src.services.ai_assistant import AssistantAnswer, QuotaExceeded
from src.services.meetings import Actor

log = logging.getLogger(__name__)

STREAM_EDIT_SECONDS = 3.0
MESSAGE_TYPES = (discord.MessageType.default, discord.MessageType.reply)


class ConversationCog(commands.Cog):
    def __init__(self, bot: SaeBot) -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}

    async def cog_load(self) -> None:
        from src.discord_bot.conversation_ui import ProposalButton, ThreadButton

        # Boutons persistants : reconnus d'après leur identifiant, même après un redémarrage.
        self.bot.add_dynamic_items(ThreadButton, ProposalButton)

    async def cog_unload(self) -> None:
        from src.discord_bot.conversation_ui import ProposalButton, ThreadButton

        self.bot.remove_dynamic_items(ThreadButton, ProposalButton)

    def _conversation_for(self, message: discord.Message):
        """Conversation de ce message, ou ``None`` s'il ne concerne pas Samae (la plupart des messages)."""
        if self.bot.conversation is None or message.author.bot or message.webhook_id is not None:
            return None
        channel = message.channel
        if not isinstance(channel, discord.Thread) or message.guild is None or message.guild.id != self.bot.home_guild_id:
            return None
        me = self.bot.user
        if me is None or channel.owner_id != me.id:  # seulement les fils que Samae a lui-même ouverts
            return None
        if message.type not in MESSAGE_TYPES or not message.content.strip():
            return None
        return self.bot.ai_conversations.by_thread(channel.id, active_days=self.bot.settings.ai_conversation_days)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        conversation = self._conversation_for(message)
        if conversation is None:
            return
        memory = self.bot.conversation.memory
        if not memory.claim_message(message.id, conversation.id, message.author.id):
            return
        admin = isinstance(message.author, discord.Member) and is_bot_admin(message.author, self.bot.settings.admin_role_name)
        actor = Actor(message.author.id, (message.author.display_name or message.author.name)[:100], admin, message.guild.id)
        lock = self._locks.setdefault(message.channel.id, asyncio.Lock())
        async with lock:
            status = await self._reply(message, conversation, actor)
        memory.finish_message(message.id, status)

    async def _reply(self, message: discord.Message, conversation, actor: Actor) -> str:
        position = self.bot.assistant.queue_position("discuter") if self.bot.assistant else 0
        waiting = "💭 Samae réfléchit…" + (f" (position {position + 1} dans la file de l'IA)" if position else "")
        try:
            placeholder = await message.reply(waiting, mention_author=False, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:  # message supprimé entre-temps : on répond dans le fil
            try:
                placeholder = await message.channel.send(waiting, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                log.warning("Fil de conversation inaccessible (droits ?)", exc_info=True)
                return "erreur"
        last_edit = 0.0

        async def progress(text: str) -> None:
            nonlocal last_edit
            if time.monotonic() - last_edit >= STREAM_EDIT_SECONDS:
                last_edit = time.monotonic()
                try:
                    await placeholder.edit(content=text[:1900] + " ▌", allowed_mentions=NO_MENTIONS)
                except discord.HTTPException:
                    pass

        try:
            turn = await self.bot.conversation.handle(conversation, actor, message.id, message.content, stream=progress)
        except (QuotaExceeded, AIError) as exc:
            await self._safe_edit(placeholder, content=f"⚠️ L'IA n'a pas pu répondre : {exc}")
            return "erreur"
        except Exception:
            log.exception("Conversation : réponse impossible")
            await self._safe_edit(placeholder, content="⚠️ Erreur inattendue : réponse impossible (voir les journaux).")
            return "erreur"
        answer = AssistantAnswer(turn.answer, "", turn.sources, (*turn.notes, *turn.warnings))
        model = getattr(self.bot.assistant.provider_for("discuter"), "model", "") if self.bot.assistant else ""
        answer = AssistantAnswer(answer.text, model, answer.sources, answer.notes)
        await self._safe_edit(placeholder, content=None, embed=ai_answer_embed(answer, title="Samae"))
        if turn.follow_up:
            await self._safe_send(message.channel, content=f"❓ {turn.follow_up}")
        if turn.proposal is not None:
            view = self.bot.conversation.describe(turn.proposal)
            intro = ("Je comprends que tu corriges une information du projet. J'ai vérifié le suivi et préparé une "
                     "proposition de mise à jour ; un administrateur peut la valider, la refuser ou demander une précision.")
            panel = await self._safe_send(message.channel, content=intro, embed=proposal_embed(view),
                                          view=proposal_view(turn.proposal.id, turn.proposal.status))
            if panel is not None:
                self.bot.conversation.memory.set_panel(turn.proposal.id, panel.id)
        return "repondu"

    @staticmethod
    async def _safe_edit(message: discord.Message, **kwargs) -> None:
        try:
            await message.edit(allowed_mentions=NO_MENTIONS, **kwargs)
        except discord.HTTPException:
            log.warning("Réponse de conversation impossible à publier", exc_info=True)

    @staticmethod
    async def _safe_send(channel, **kwargs) -> discord.Message | None:
        kwargs = {k: v for k, v in kwargs.items() if v is not None}
        try:
            return await channel.send(allowed_mentions=NO_MENTIONS, **kwargs)
        except discord.HTTPException:
            log.warning("Message de conversation impossible à publier", exc_info=True)
            return None


async def setup(bot: SaeBot) -> None:
    await bot.add_cog(ConversationCog(bot))
