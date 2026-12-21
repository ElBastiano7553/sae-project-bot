"""Conversation continue avec Samae dans un fil Discord et propositions de modification du suivi (1.24.0).

Voir docs/conversation.md. Aucune dépendance à discord.py : le cog appelle ``ConversationService``.

Un message d'un fil ouvert par Samae suit toujours le même chemin :

1. le Context Manager choisit les extraits du projet utiles (suivi synchronisé, mémoire, profils) à partir du
   message **et** du sujet en cours (derniers messages), jamais toute la base ;
2. l'IA répond avec ces extraits, le résumé de la conversation, les faits notés et l'historique récent ;
3. si le message ressemble à une correction, une décision, une proposition ou une question (indices dans le texte),
   l'IA le classe (JSON vérifié ici : catégorie connue, identifiants existants) ; Samae prépare alors une
   **proposition** (lot de modifications du suivi en attente) ou demande une précision si c'est ambigu ;
4. au-delà de ``SUMMARY_TRIGGER`` messages, les anciens sont résumés ; les faits notés ne le sont jamais.

Une proposition n'est appliquée qu'après le clic d'un administrateur Discord (vérifié ici, pas par le bouton). Elle
est alors appliquée au suivi de Samae (copie locale) ; l'écriture dans le Google Sheet viendra avec la 1.25.0
(``sheet_write = non_ecrite`` d'ici là, annoncé comme tel).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from src.ai.base import AIError
from src.database.ai import AIConversationRepository, Conversation
from src.database.conversation_memory import ConversationMemoryRepository, Proposal
from src.services.ai_assistant import AIAssistant
from src.ai.gate import INTERACTIVE
from src.services.knowledge import Passage, normalize
from src.services.meetings import Actor, MeetingError, PermissionDenied
from src.services.tracker import TrackerError, TrackerService

log = logging.getLogger(__name__)

DECISIONS, IDEAS, OPEN_QUESTIONS, CHANGELOG = "DECISIONS", "IDEAS", "OPEN_QUESTIONS", "CHANGELOG"

# Catégories d'un message (mission 1.24.0, section 5).
CATEGORIES = {
    "information_nouvelle": "information nouvelle",
    "correction": "correction d'une information existante",
    "proposition": "proposition",
    "hypothese": "hypothèse",
    "decision_potentielle": "décision potentielle (annoncée, pas confirmée comme collective)",
    "decision_confirmee": "décision annoncée comme prise par le groupe",
    "question_ouverte": "question ouverte",
    "information_personnelle": "information personnelle d'un membre",
    "discussion": "simple discussion",
}
DECISION_CATEGORIES = ("correction", "decision_potentielle", "decision_confirmee")

# Indices qui justifient l'analyse (un appel d'IA de plus, ≈ 15 à 30 s en local) : sans eux, simple discussion.
CUES = re.compile(
    r"\b(decid\w*|decision\w*|change\w*|chang[ée]\w*|finalement|desormais|maintenant c|n'?est plus|plus comme ca|"
    r"remplac\w*|corrig\w*|correction|en fait|on avait dit|on a dit|officiel\w*|valid\w*|ajoute\w*|note[rz]?|"
    r"idee|propos\w*|je pensais|on pourrait|ca pourrait|hypothese|peut-etre|question|pas encore decide|"
    r"mon role|ma dispo\w*|mes dispo\w*|je suis dispo\w*)\b"
)
SUMMARY_TRIGGER = 16  # messages non résumés au-delà desquels on résume
KEEP_RECENT = 6  # messages gardés tels quels après un résumé
TOPIC_MESSAGES = 2  # messages précédents du membre ajoutés à la recherche (sujet en cours)
HISTORY_MESSAGES = 8  # messages récents transmis tels quels (les plus anciens sont dans le résumé)
ANALYSIS_SOURCES = 6
ANALYSIS_SOURCE_CHARS = 350

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "categorie": {"type": "string", "enum": list(CATEGORIES)},
        "certitude": {"type": "string", "enum": ["haute", "moyenne", "basse"]},
        "sujet": {"type": "string"},
        "ancienne_information": {"type": "string"},
        "nouvelle_information": {"type": "string"},
        "decisions_remplacees": {"type": "array", "items": {"type": "string"}},
        "questions_resolues": {"type": "array", "items": {"type": "string"}},
        "precision_a_demander": {"type": "string"},
    },
    "required": ["categorie", "certitude", "sujet", "nouvelle_information"],
}
ANALYSIS_SYSTEM = (
    "Tu analyses le DERNIER message d'un membre dans une conversation sur le projet de jeu LUNASTEH. Tu ne réponds "
    "pas au membre : tu classes son message et tu réponds UNIQUEMENT par un objet JSON.\n"
    "categorie : information_nouvelle, correction (il corrige une information existante du projet), proposition "
    "(une idée qu'il suggère), hypothese, decision_potentielle (il annonce une décision sans dire qu'elle est "
    "collective), decision_confirmee (il dit explicitement que le groupe l'a décidée : « on a décidé », « c'est "
    "validé en réunion »), question_ouverte, information_personnelle (sur lui ou un membre : disponibilités, rôle), "
    "discussion (rien à noter).\n"
    "Une phrase affirmative ne suffit PAS pour decision_confirmee. « C'est juste une idée » : proposition.\n"
    "certitude : haute, moyenne ou basse. sujet : 2 à 6 mots. ancienne_information : ce que disent les sources et "
    "qui change (vide sinon). nouvelle_information : la nouvelle information en une phrase complète, fidèle au membre. "
    "decisions_remplacees : identifiants DEC-… des <sources> que le message rend caducs (seulement s'ils y figurent). "
    "questions_resolues : identifiants Q-… des <sources> auxquels le message répond. precision_a_demander : la question "
    "à poser au membre si c'est ambigu (sinon vide). N'invente aucun identifiant."
)


@dataclass(frozen=True)
class Analysis:
    category: str
    certainty: str
    subject: str
    previous: str
    new: str
    replaced: tuple[str, ...] = ()
    resolved: tuple[str, ...] = ()
    clarification: str = ""


@dataclass
class ThreadTurn:
    """Ce que le cog publie après un message du fil."""
    answer: str
    sources: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    analysis: Analysis | None = None
    proposal: Proposal | None = None
    follow_up: str = ""  # précision demandée, ou explication (rien à proposer, profil…)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ProposalView:
    """Proposition prête à afficher : lignes lisibles (ancienne → nouvelle valeur) et état."""
    proposal: Proposal
    lines: tuple[str, ...]


class ConversationError(MeetingError):
    pass


class ConversationService:
    def __init__(
        self,
        conversations: AIConversationRepository,
        memory: ConversationMemoryRepository,
        assistant: AIAssistant,
        tracker: TrackerService,
        passages: Callable[[str, int | None], list[Passage]],
        *,
        freshness: Callable[[], str] = lambda: "",
    ) -> None:
        self.conversations = conversations
        self.memory = memory
        self.assistant = assistant
        self.tracker = tracker
        self.passages = passages
        self.freshness = freshness

    # --- Conversation -------------------------------------------------------------------

    def seed(self, conversation: Conversation, author: str, question: str, answer: str) -> None:
        """Contexte initial d'un fil ouvert depuis une réponse de /ia : la question et la réponse."""
        if question.strip():
            self.conversations.add(conversation.id, "user", f"{author} : {question.strip()}")
        if answer.strip():
            self.conversations.add(conversation.id, "assistant", answer.strip())

    def _search_text(self, conversation: Conversation, text: str) -> str:
        """Texte de recherche du Context Manager : le message et le sujet en cours (messages précédents des membres),
        pour qu'une suite courte (« il pourrait revenir automatiquement ») retrouve les bonnes sources."""
        previous = [t.split(" : ", 1)[-1] for role, t in self.conversations.history(conversation.id, limit=8) if role == "user"]
        return " ".join([text, *previous[-TOPIC_MESSAGES:]])[:1500]

    async def handle(self, conversation: Conversation, actor: Actor, message_id: int, text: str, *,
                     stream: Callable | None = None) -> ThreadTurn:
        text = " ".join(text.split())
        if not text:
            raise ConversationError("Message vide.")
        # Fil visible par l'équipe : jamais les champs privés d'un profil, même ceux de l'auteur (user_id=None).
        passages = self.passages(self._search_text(conversation, text), None)
        history = self.conversations.history(conversation.id, limit=HISTORY_MESSAGES)
        freshness = self.freshness()
        turn = ThreadTurn("")
        if freshness:
            turn.warnings.append(freshness)
        # Indice de correction, de décision ou d'idée : l'analyse passe d'abord. Si elle aboutit à une proposition ou
        # à une question, la réponse est un message fixe (pas de second appel d'IA, et jamais une réponse qui
        # ignorerait la proposition qui vient d'être préparée).
        if CUES.search(normalize(text)):
            await self._analyze_turn(turn, conversation, actor, message_id, text, passages, history)
        if not turn.answer:
            state = self.memory.state(conversation.id)
            answer = await self.assistant.converse(
                actor.user_id, actor.name, text, history, passages,
                summary=state.summary, notes=state.notes, freshness=freshness, stream=stream,
            )
            turn.answer, turn.sources, turn.notes = answer.text, answer.sources, answer.notes
        self.conversations.add(conversation.id, "user", f"{actor.name} : {text}")
        self.conversations.add(conversation.id, "assistant", turn.answer)
        await self._maybe_summarize(conversation, actor.user_id)
        return turn

    async def _analyze_turn(self, turn: ThreadTurn, conversation: Conversation, actor: Actor, message_id: int,
                            text: str, passages: list[Passage], history: list[tuple[str, str]]) -> None:
        try:
            analysis = await self.analyze(actor.user_id, text, passages, history)
        except AIError as exc:
            log.info("Analyse du message impossible (%s) : pas de proposition", type(exc).__name__)
            turn.warnings.append("Je n'ai pas pu analyser ce message pour préparer une mise à jour du suivi.")
            return
        turn.analysis = analysis
        try:
            self._decide_turn(turn, conversation, actor, message_id, analysis)
        finally:
            if turn.follow_up and not turn.answer:  # la question remplace la réponse : pas de second appel
                turn.answer, turn.follow_up = turn.follow_up, ""

    def _decide_turn(self, turn: ThreadTurn, conversation: Conversation, actor: Actor, message_id: int,
                     analysis: Analysis | None) -> None:
        if analysis is None or analysis.category in ("discussion", "hypothese"):
            return
        if analysis.category == "information_personnelle":
            turn.follow_up = ("Je ne note pas d'information personnelle dans le suivi. Pour ton profil, utilise "
                              "`/profil action:modifier` (tes disponibilités y restent privées).")
            return
        if analysis.clarification and analysis.certainty != "haute":
            turn.follow_up = f"Avant de préparer une mise à jour : {analysis.clarification}"
            return
        if analysis.category == "information_nouvelle":
            turn.follow_up = (analysis.clarification or "Est-ce une décision de l'équipe, une idée à noter ou une "
                              "simple information ? Dis-le-moi et je préparerai la mise à jour du suivi.")
            return
        try:
            turn.proposal = self.propose(conversation, actor, message_id, analysis)
        except (TrackerError, ConversationError) as exc:
            turn.warnings.append(f"Proposition impossible : {exc}")
            return
        turn.answer = self.proposal_reply(turn.proposal, analysis)
        if analysis.category in DECISION_CATEGORIES:
            self.memory.add_note(conversation.id, f"{actor.name} annonce : {analysis.new} (proposition "
                                 f"#{turn.proposal.id}, en attente de validation par un administrateur)")

    @staticmethod
    def proposal_reply(proposal: Proposal, analysis: Analysis) -> str:
        """Réponse fixe quand une proposition vient d'être préparée (mission 1.24.0, section 9)."""
        what = {
            "correction": "tu corriges une information du projet",
            "decision_confirmee": "tu annonces une décision prise par le groupe",
            "decision_potentielle": "tu annonces une décision (sans préciser qu'elle a été prise par le groupe)",
            "proposition": "tu proposes une idée : je la note comme idée, pas comme décision",
            "question_ouverte": "tu soulèves une question à garder ouverte",
        }.get(analysis.category, "tu apportes une information")
        current = (f"Information actuelle dans le suivi : {proposal.current_text.rstrip(' .')}." if proposal.current_text
                   else "Je n'ai pas trouvé d'information existante qui la contredise.")
        return (f"Je comprends que {what} : « {analysis.new.rstrip(' .')} ». J'ai vérifié le suivi. {current} "
                f"J'ai préparé la proposition de mise à jour #{proposal.id} ci-dessous : rien n'est modifié tant qu'un "
                "administrateur ne l'a pas validée.")

    async def analyze(self, user_id: int, text: str, passages: list[Passage],
                      history: list[tuple[str, str]]) -> Analysis | None:
        """Classe le message (JSON vérifié). ``None`` : réponse inexploitable (le message reste une discussion)."""
        provider = self.assistant.provider_for("discuter")
        if provider is None or not hasattr(provider, "complete_json"):
            raise AIError("Analyse indisponible sans fournisseur d'IA JSON.")
        # Seulement les lignes du suivi (celles qui ont un identifiant), en extraits courts : l'analyse n'a besoin
        # que de reconnaître ce qui change (moins de jetons à lire : ≈ 1 min de moins en local).
        rows = [p for p in passages if p.source.startswith("Suivi ›") and p.priority > 0][:ANALYSIS_SOURCES]
        sources = "\n".join(f'<source titre="{p.source}" fiabilite="{p.reliability}">{p.text[:ANALYSIS_SOURCE_CHARS]}</source>'
                             for p in rows)
        recent = "\n".join(f"[{'membre' if r == 'user' else 'Samae'}] {t[:200]}" for r, t in history[-2:])
        prompt = (f"<sources>\n{sources or '(aucune)'}\n</sources>\n\n<historique>\n{recent or '(aucun)'}\n</historique>\n\n"
                  f"<message>\n{text.replace('<', '‹').replace('>', '›')}\n</message>")
        gate = self.assistant.gate if getattr(provider, "name", "") == "local" else None
        try:
            if gate is not None:
                async with gate.slot(INTERACTIVE):
                    raw, response = await provider.complete_json(ANALYSIS_SYSTEM, prompt, schema=ANALYSIS_SCHEMA, max_tokens=400)
            else:
                raw, response = await provider.complete_json(ANALYSIS_SYSTEM, prompt, schema=ANALYSIS_SCHEMA, max_tokens=400)
        except AIError:
            self.assistant.usage.record(user_id, "analyse", getattr(provider, "model", ""), "error")
            raise
        self.assistant.usage.record(user_id, "analyse", response.model, "ok", response.input_tokens, response.output_tokens)
        return self.validate_analysis(raw, rows)

    def validate_analysis(self, raw: dict, passages: list[Passage]) -> Analysis | None:
        """Contrôle côté Samae : catégorie connue, textes bornés, identifiants présents dans le suivi ET dans les
        sources montrées à l'IA (jamais un identifiant inventé), décisions encore actives, questions encore ouvertes."""
        if not isinstance(raw, dict):
            return None
        category = str(raw.get("categorie") or "").strip().lower()
        if category not in CATEGORIES:
            return None
        certainty = str(raw.get("certitude") or "basse").strip().lower()
        certainty = certainty if certainty in ("haute", "moyenne", "basse") else "basse"
        new = " ".join(str(raw.get("nouvelle_information") or "").split())[:400]
        if category not in ("discussion", "hypothese", "information_personnelle") and not new:
            return None
        shown = " ".join(f"{p.source} {p.text}" for p in passages)
        replaced = self._existing(raw.get("decisions_remplacees"), DECISIONS, shown, wanted="active")
        resolved = self._existing(raw.get("questions_resolues"), OPEN_QUESTIONS, shown, wanted="open")
        return Analysis(
            category, certainty, " ".join(str(raw.get("sujet") or "").split())[:80],
            " ".join(str(raw.get("ancienne_information") or "").split())[:400], new, replaced, resolved,
            " ".join(str(raw.get("precision_a_demander") or "").split())[:300],
        )

    def _existing(self, values, sheet: str, shown: str, *, wanted: str) -> tuple[str, ...]:
        if not isinstance(values, list):
            return ()
        keys = []
        for value in values[:5]:
            key = str(value).strip().upper()
            row = self.tracker.repo.get_row(sheet, key)
            if row is None or key not in shown.upper() or key in keys:
                continue
            info = self.tracker.sheet_info(sheet)
            status = normalize(str(row.data.get(info.status_column) or "")) if info and info.status_column else ""
            if wanted == "active" and status not in ("", "active"):
                continue
            if wanted == "open" and status.startswith(("resolu", "abandon")):
                continue
            keys.append(key)
        return tuple(keys)

    async def _maybe_summarize(self, conversation: Conversation, user_id: int) -> None:
        state = self.memory.state(conversation.id)
        pending = self.conversations.messages_after(conversation.id, state.summarized_upto)
        if len(pending) <= SUMMARY_TRIGGER:
            return
        old = pending[:-KEEP_RECENT]
        try:
            summary = await self.assistant.summarize_conversation(user_id, state.summary, [(r, t) for _, r, t in old])
        except AIError as exc:  # pas de résumé : l'historique récent suffit, on réessaiera au prochain message
            log.info("Résumé de conversation impossible (%s)", type(exc).__name__)
            return
        if summary:
            self.memory.save_summary(conversation.id, summary, old[-1][0])

    # --- Propositions -------------------------------------------------------------------

    def propose(self, conversation: Conversation, actor: Actor, message_id: int, analysis: Analysis) -> Proposal:
        """Prépare le lot de modifications du suivi (toutes en attente : rien n'est appliqué ici)."""
        if self.tracker.info() is None:
            raise ConversationError("Aucun suivi importé : impossible de préparer une mise à jour.")
        origin = f"Fil Discord « IA », information de {actor.name}"
        change_ids: list[int] = []
        current = analysis.previous
        if analysis.category in DECISION_CATEGORIES:
            justification = ("Annoncée comme décidée par le groupe" if analysis.category == "decision_confirmee"
                             else "Annoncée dans un fil Discord, sans confirmation explicite d'une décision collective")
            change = self.tracker.propose_add(
                DECISIONS, actor, title=analysis.subject or analysis.new[:60], status="ACTIVE", direct=False,
                reason=f"Proposition de Samae (conversation) : {analysis.new}"[:300],
                extra={"Décision prise": analysis.new, "Justification": f"{justification} ({actor.name}).",
                       "Remplace (ID décision)": " ; ".join(analysis.replaced), "Source (provenance)": origin},
            )
            change_ids.append(change.id)
            for key in analysis.replaced:
                change_ids += self._update(DECISIONS, key, actor, "REMPLACÉE", f"Remplacée par la proposition : {analysis.new}")
                row = self.tracker.repo.get_row(DECISIONS, key)
                if row is not None and not current:
                    current = f"{key} : {row.data.get('Décision prise') or row.data.get('Sujet') or ''}"
            for key in analysis.resolved:
                change_ids += self._update(OPEN_QUESTIONS, key, actor, "RÉSOLUE", f"Résolue par : {analysis.new}")
        elif analysis.category == "proposition":
            change = self.tracker.propose_add(IDEAS, actor, title=analysis.subject or analysis.new[:60],
                                              description=analysis.new, status="PROPOSÉ", direct=False,
                                              reason="Idée proposée dans un fil Discord", extra={"Source": origin})
            change_ids.append(change.id)
        elif analysis.category == "question_ouverte":
            change = self.tracker.propose_add(OPEN_QUESTIONS, actor, title=analysis.new, status="OUVERTE", direct=False,
                                              reason="Question posée dans un fil Discord", extra={"Source": origin})
            change_ids.append(change.id)
        else:
            raise ConversationError("Rien à proposer pour ce type de message.")
        return self.memory.create_proposal(
            guild_id=conversation.guild_id, thread_id=conversation.thread_id, source_message_id=message_id,
            informant_id=actor.user_id, informant_name=actor.name, category=analysis.category,
            summary=analysis.subject, current_text=current, new_text=analysis.new, change_ids=change_ids,
        )

    def _update(self, sheet: str, key: str, actor: Actor, status: str, reason: str) -> list[int]:
        info = self.tracker.sheet_info(sheet)
        if info is None or not info.status_column:
            return []
        allowed = self.tracker.allowed_statuses(sheet)
        if allowed and status not in allowed:
            return []
        try:
            return [self.tracker.propose_update(sheet, key, actor, info.status_column, status, reason[:300]).id]
        except TrackerError:  # déjà dans cet état : rien à changer
            return []

    def describe(self, proposal: Proposal) -> ProposalView:
        """Lignes lisibles : chaque modification avec l'ancienne et la nouvelle valeur."""
        lines = []
        for change_id in proposal.change_ids:
            change = self.tracker.repo.change(change_id)
            if change is None:
                continue
            if change.kind == "add":
                key = change.row_key or self.tracker.next_key(change.sheet) or "nouvelle ligne"
                label = "attribué à la validation" if change.status == "pending" else "créée"
                main = next((v for k, v in change.payload.items() if v and k in ("Décision prise", "Question", "Description")), "")
                lines.append(f"➕ **{change.sheet}** · {key} ({label}) : {main or next(iter(v for v in change.payload.values() if v), '')}")
            else:
                for column, value in change.payload.items():
                    before = (change.before_data or {}).get(column) or "(vide)"
                    lines.append(f"✏️ **{change.sheet}** · {change.row_key} · {column} : {before} → **{value}**")
        return ProposalView(proposal, tuple(lines))

    def _require_admin(self, actor: Actor) -> None:
        if not actor.is_admin:
            raise PermissionDenied("Seul un administrateur Discord valide ou refuse une proposition de mise à jour.")

    def _pending(self, proposal_id: int) -> Proposal:
        proposal = self.memory.proposal(proposal_id)
        if proposal is None:
            raise ConversationError(f"Proposition #{proposal_id} introuvable.")
        if proposal.status not in ("pending", "clarify"):
            raise ConversationError(f"La proposition #{proposal_id} a déjà été traitée ({proposal.status}).")
        return proposal

    def approve(self, proposal_id: int, actor: Actor, *, thread_link: str = "") -> Proposal:
        """Validation par un administrateur : appliquée au suivi de Samae, CHANGELOG ajouté. Le changement d'état est
        réservé dans la base AVANT l'application : un second clic (ou un second admin) est refusé."""
        self._require_admin(actor)
        proposal = self._pending(proposal_id)
        if not self.memory.decide(proposal.id, "approved", actor.user_id, actor.name):
            raise ConversationError(f"La proposition #{proposal_id} vient d'être traitée par quelqu'un d'autre.")
        applied, failed = [], []
        for change_id in proposal.change_ids:
            try:
                change = self.tracker.approve(change_id, actor)
                applied.append(change)
            except (TrackerError, MeetingError) as exc:
                failed.append(f"#{change_id} : {exc}")
        if applied:
            self._changelog(proposal, applied, actor, thread_link)
        if failed:
            self.memory.add_decision_note(proposal.id, "Non appliquées : " + " ; ".join(failed))
        return self.memory.proposal(proposal.id)  # type: ignore[return-value]

    def _changelog(self, proposal: Proposal, applied, actor: Actor, thread_link: str) -> None:
        elements = ", ".join(f"{c.sheet} {c.row_key}" for c in applied if c.row_key)
        kind = "Remplacement" if any(c.kind == "update" and c.sheet == DECISIONS for c in applied) else (
            "Décision" if proposal.category in DECISION_CATEGORIES else "Ajout")
        origin = (f"Proposition Samae #{proposal.id} : information de {proposal.informant_name}, validée par "
                  f"{actor.name}" + (f" ; fil {thread_link}" if thread_link else ""))
        try:
            change = self.tracker.propose_add(
                CHANGELOG, actor, title=elements or proposal.summary, validated_by=actor,
                extra={"Type de modification": kind, "Ancienne information": proposal.current_text or "Aucune",
                       "Nouvelle information": proposal.new_text, "Origine de la modification": origin},
            )
            self.memory.append_change(proposal.id, change.id)
        except TrackerError as exc:  # le CHANGELOG manque : la validation reste valable, signalée
            self.memory.add_decision_note(proposal.id, f"CHANGELOG non ajouté : {exc}")

    def reject(self, proposal_id: int, actor: Actor, reason: str = "") -> Proposal:
        self._require_admin(actor)
        proposal = self._pending(proposal_id)
        if not self.memory.decide(proposal.id, "rejected", actor.user_id, actor.name, reason):
            raise ConversationError(f"La proposition #{proposal_id} vient d'être traitée par quelqu'un d'autre.")
        for change_id in proposal.change_ids:
            try:
                self.tracker.reject(change_id, actor)
            except (TrackerError, MeetingError):
                pass  # déjà traitée à part (/suivi) : la proposition reste refusée
        return self.memory.proposal(proposal.id)  # type: ignore[return-value]

    def ask_clarification(self, proposal_id: int, actor: Actor, question: str) -> Proposal:
        self._require_admin(actor)
        proposal = self._pending(proposal_id)
        if not self.memory.mark_clarify(proposal.id, actor.user_id, actor.name, question):
            raise ConversationError("Une précision est déjà demandée pour cette proposition.")
        return self.memory.proposal(proposal.id)  # type: ignore[return-value]
