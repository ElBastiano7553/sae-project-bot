"""Compte rendu hebdomadaire du salon #comptes-rendus (1.21.0) : fonctions pures, rédaction, migration, passage
complet avec un faux Discord (annonce, fil, MP, images, point de reprise) et commande /admin action:comptes_rendus."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import re

import discord
import pytest
from discord import app_commands

from src.ai.base import AIError, AIResponse, AIUnavailable
from src.config import Settings
from src.database import Database
from src.database.connection import MIGRATIONS
from src.database.weekly_reports import WeeklyReportRepository
from src.discord_bot import single_command
from src.discord_bot.bot import EXTENSIONS, SaeBot
from src.discord_bot.weekly_reports import INTENT_HELP, WeeklyReportRunner, find_channel
from src.services import weekly_reports as wr
from src.services.weekly_reports import ReportAttachment, ReportMessage, WeeklyReportWriter
from tests.test_command_handlers import FakeInteraction, embed_text

UTC = dt.UTC
GUILD_ID = 42
CHANNEL_ID = 900
ROMAIN = 123456789012345678


def utc(*args) -> dt.datetime:
    return dt.datetime(*args, tzinfo=UTC)


def msg(i: int, author: str = "Alice", text: str = "Le niveau 2 aura une zone de lave.", *, day: int = 3, images: int = 0,
        size: int = 1000) -> ReportMessage:
    attachments = tuple(ReportAttachment(f"croquis{i}-{k}.png", f"https://cdn.example/{i}/{k}.png", True, size) for k in range(images))
    return ReportMessage(i, author, utc(2026, 12, day, 10, i % 60), text, f"https://discord.com/channels/42/900/{i}", attachments)


# --- Heure de Paris et créneaux -------------------------------------------------------------------


def test_paris_offset_follows_european_summer_time():
    assert wr._eu_paris_offset(utc(2026, 12, 6, 12)) == dt.timedelta(hours=1)
    assert wr._eu_paris_offset(utc(2026, 7, 1, 12)) == dt.timedelta(hours=2)
    # 2026 : heure d'été du 29 mars 01:00 UTC au 25 octobre 01:00 UTC
    assert wr._eu_paris_offset(utc(2026, 3, 29, 0, 59)) == dt.timedelta(hours=1)
    assert wr._eu_paris_offset(utc(2026, 3, 29, 1, 0)) == dt.timedelta(hours=2)
    assert wr._eu_paris_offset(utc(2026, 10, 25, 1, 0)) == dt.timedelta(hours=1)


def test_fallback_without_tzdata_gives_the_same_paris_time(monkeypatch):
    moments = [utc(2026, 12, 6, 19), utc(2026, 7, 5, 18), utc(2026, 3, 29, 2)]
    expected = [wr.to_paris(m) for m in moments]
    monkeypatch.setattr(wr, "_PARIS", None)
    assert [wr.to_paris(m) for m in moments] == expected
    assert wr.to_paris(utc(2026, 12, 6, 19)) == dt.datetime(2026, 12, 6, 20)


def test_latest_slot_is_sunday_20h_paris():
    # mercredi 09/12/2026 → dimanche 06/12 20 h Paris = 19 h UTC (hiver)
    assert wr.latest_slot(utc(2026, 12, 9, 8), 6, 20) == utc(2026, 12, 6, 19)
    # dimanche 13/12 19 h 59 Paris : le créneau du jour n'est pas encore passé
    assert wr.latest_slot(utc(2026, 12, 13, 18, 59), 6, 20) == utc(2026, 12, 6, 19)
    assert wr.latest_slot(utc(2026, 12, 13, 19, 0), 6, 20) == utc(2026, 12, 13, 19)
    # été : 20 h Paris = 18 h UTC
    assert wr.latest_slot(utc(2026, 7, 8, 12), 6, 20) == utc(2026, 7, 5, 18)
    assert wr.next_slot(utc(2026, 12, 9, 8), 6, 20) == utc(2026, 12, 13, 19)


def test_due_slot_first_activation_catch_up_and_retries():
    now = utc(2026, 12, 9, 8)
    key = "2026-12-06 19:00:00"
    assert wr.due_slot(now, 6, 20, last_slot=None) is None  # première activation : prochain créneau
    assert wr.due_slot(now, 6, 20, last_slot="2026-11-29 19:00:00") == key
    # bot éteint deux semaines : un seul rattrapage, le dernier créneau
    assert wr.due_slot(now, 6, 20, last_slot="2026-11-22 19:00:00") == key
    assert wr.due_slot(now, 6, 20, last_slot=key) is None  # idempotent
    assert wr.due_slot(now, 6, 20, last_slot="2026-11-29 19:00:00", failures=3) is None
    assert wr.due_slot(now, 6, 20, last_slot="2026-11-29 19:00:00", failures=1, last_failure="2026-12-09 07:50:00") is None
    assert wr.due_slot(now, 6, 20, last_slot="2026-11-29 19:00:00", failures=1, last_failure="2026-12-09 07:00:00") == key


def test_window_start_first_pass_reads_seven_days():
    now = utc(2026, 12, 9, 8)
    assert wr.window_start(now, None) == utc(2026, 12, 2, 8)
    assert wr.window_start(now, 555) is None


# --- Textes, découpe, prompt --------------------------------------------------------------------


def test_announcement_counts_authors_and_images():
    messages = [msg(1, images=2), msg(2, "Bob"), msg(3)]
    text = wr.announcement_text(messages, utc(2026, 12, 1, 9), utc(2026, 12, 6, 19))
    assert text == ("📥 Samae a enregistré 3 nouveaux messages de la semaine (2 auteurs, 2 images), "
                    "du 01/12 au 06/12. Compte rendu ci-dessous.")
    assert wr.thread_title(utc(2026, 12, 1, 9)) == "Compte rendu semaine du 01/12"


def test_split_message_respects_the_discord_limit_and_keeps_the_text():
    text = "\n".join(f"- point {i} " + "mot " * 30 for i in range(200)) + "\n" + "x" * 4500
    parts = wr.split_message(text)
    assert all(0 < len(p) <= 2000 for p in parts)
    assert re.sub(r"\s", "", "".join(parts)) == re.sub(r"\s", "", text)
    assert wr.split_message("court") == ["court"]
    assert wr.split_message("") == []


def test_chunks_keep_whole_messages_in_order():
    messages = [msg(i, text="a" * 500) for i in range(40)]
    chunks = wr.chunk_messages(messages, 3000)
    assert len(chunks) > 1
    assert [m.id for c in chunks for m in c] == list(range(40))
    assert all(sum(len(wr.ai_line(m)) + 1 for m in c) <= 3000 for c in chunks)


def test_ai_line_marks_images_as_unread():
    line = wr.ai_line(msg(1, images=1))
    assert "[image non lue par l'IA : croquis1-0.png]" in line and "Alice" in line


def test_gdd_prompt_uses_the_template_and_every_message_in_full():
    messages = [msg(2, "Bob", "Idée {boss} : un golem\nsur deux lignes", images=1), msg(1)]
    prompt = wr.build_gdd_prompt(messages, utc(2026, 12, 1, 9), utc(2026, 12, 6, 19), "https://docs.google.com/spreadsheets/d/X/edit")
    assert prompt.startswith("Tu es l'archiviste game design de notre équipe (jeu LUNASTEH")
    assert "Base de données : https://docs.google.com/spreadsheets/d/X/edit" in prompt
    assert "## Nouveaux messages de #comptes-rendus (du 01/12 au 06/12)" in prompt
    assert "2 messages, 1 images jointes." in prompt
    assert "Idée {boss} : un golem\nsur deux lignes" in prompt  # texte entier, accolades comprises
    assert "### Message de Bob du 03/12/2026 à 11:02" in prompt and "Lien : https://discord.com/channels/42/900/2" in prompt
    assert "- croquis2-0.png" in prompt
    assert prompt.index("Message de Alice") < prompt.index("Message de Bob")  # ordre chronologique
    assert "Discord #comptes-rendus, message de <auteur> du <date>" in prompt
    for field in ("{sheet_url}", "{periode}", "{nb_messages}", "{nb_images}", "{messages}"):
        assert field not in prompt
    assert wr.prompt_filename(utc(2026, 12, 6, 19)) == "prompt-gdd-06-12.txt"


def test_fallback_report_groups_by_author_and_copies_text():
    report = wr.fallback_report([msg(1, "Bob", "Ligne 1\nLigne 2"), msg(2, "Alice", images=1)], "IA désactivée")
    assert report.startswith("**Compte rendu de secours**") and "(IA désactivée)" in report
    assert report.index("## Alice") < report.index("## Bob")
    assert "> Ligne 1\n> Ligne 2" in report and "[image : croquis2-0.png]" in report


def test_pick_images_and_batches():
    messages = [msg(i, images=1) for i in range(11)] + [msg(20, images=1, size=wr.MAX_IMAGE_BYTES + 1)]
    kept, links = wr.pick_images(messages)
    assert len(kept) == 10 and len(links) == 2
    assert wr.batch_files([5] * 12, max_files=10, max_bytes=1000) == [list(range(10)), [10, 11]]
    assert wr.batch_files([600, 600, 300], max_files=10, max_bytes=1000) == [[0], [1, 2]]


def test_dm_text_says_suggestions_are_to_check_or_explains_fallback():
    messages = [msg(1)]
    with_ai = wr.dm_text(messages, utc(2026, 12, 1), utc(2026, 12, 6), suggestions="**IDEAS**\n- golem (Bob)",
                         thread_url="https://t", reason=None)
    assert "suggestions de l'IA locale, à vérifier" in with_ai and "Samae n'écrit jamais dans le Sheet" in with_ai
    without = wr.dm_text(messages, utc(2026, 12, 1), utc(2026, 12, 6), suggestions=None, thread_url=None, reason="IA désactivée")
    assert "l'IA locale n'était pas disponible (IA désactivée)" in without


# --- Rédaction -----------------------------------------------------------------------------------


class ScriptedAI:
    name = "local"
    model = "qwen-test"

    SUGGESTIONS = {"suggestions": [{"categorie": "idee", "suggestion": "Zone de lave au niveau 2", "auteur": "Alice"}]}

    def __init__(self, *, fail: Exception | None = None, delay: float = 0, fail_after: int | None = None,
                 truncated: bool = False, suggestions: dict | Exception | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail
        self.delay = delay
        self.fail_after = fail_after  # nombre d'appels réussis avant ``fail``
        self.truncated = truncated
        self.suggestions = self.SUGGESTIONS if suggestions is None else suggestions

    async def complete(self, system: str, prompt: str, *, max_tokens: int) -> AIResponse:
        self.calls.append((system, prompt))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail and (self.fail_after is None or len(self.calls) > self.fail_after):
            raise self.fail
        n = len(self.calls)
        return AIResponse(f"## Zones et niveaux\n- Le niveau 2 aura une zone de lave (Alice)\n## Mécaniques\n- Point {n} (Bob)",
                          self.model, truncated=self.truncated)

    async def complete_json(self, system: str, prompt: str, *, schema: dict, max_tokens: int):
        self.calls.append((system, prompt))
        if isinstance(self.suggestions, Exception):
            raise self.suggestions
        return self.suggestions, AIResponse("{}", self.model)

    async def close(self) -> None:
        pass


async def test_writer_uses_the_local_ai_and_marks_the_draft():
    ai = ScriptedAI()
    writer = WeeklyReportWriter(lambda: ai)
    messages = [msg(1, images=1)]
    draft = await writer.write(messages)
    assert draft.ai_status == wr.AI_OK and draft.model == "qwen-test"
    assert "[image non lue par l'IA : croquis1-0.png]" in ai.calls[0][1]
    parts = wr.render_report(draft, messages)
    assert parts[0].startswith(wr.AI_DRAFT_NOTE)
    assert "Images de la semaine (non lues par l'IA)" in parts[-1] and "croquis1-0.png" in parts[-1]
    assert await writer.suggestions(draft) == "**IDEAS**\n- Zone de lave au niveau 2 (Alice)"


async def test_writer_splits_long_weeks_then_merges_in_code_without_an_extra_call():
    ai = ScriptedAI()
    writer = WeeklyReportWriter(lambda: ai, chunk_chars=2000)
    draft = await writer.write([msg(i, text="b" * 600) for i in range(10)])
    systems = [s for s, _ in ai.calls]
    assert len(systems) > 1 and set(systems) == {wr.SYSTEM_REPORT}  # pas d'appel de fusion
    assert draft.ai_status == wr.AI_OK and draft.reason is None
    # même titre fusionné une fois, point répété retiré, points de chaque partie gardés
    assert draft.text.count("## Zones et niveaux") == 1 and draft.text.count("zone de lave") == 1
    assert "Point 1 (Bob)" in draft.text and f"Point {len(systems)} (Bob)" in draft.text
    assert draft.text.index("## Zones et niveaux") < draft.text.index("## Mécaniques")


async def test_writer_keeps_the_parts_already_written_when_a_later_part_fails():
    ai = ScriptedAI(fail=AIUnavailable("moteur arrêté"), fail_after=1)
    writer = WeeklyReportWriter(lambda: ai, chunk_chars=2000)
    messages = [msg(i, text=f"note {i} " + "b" * 600) for i in range(10)]
    draft = await writer.write(messages)
    assert draft.ai_status == wr.AI_OK and "en partie seulement" in draft.reason
    assert "Point 1 (Bob)" in draft.text  # partie rédigée par l'IA gardée
    assert "Compte rendu de secours" in draft.text and "note 9" in draft.text  # le reste recopié
    assert "note 0" not in draft.text.split("Compte rendu de secours")[1]  # déjà résumé, pas recopié


async def test_writer_keeps_the_parts_already_written_when_the_budget_runs_out():
    ai = ScriptedAI(delay=0.03)
    writer = WeeklyReportWriter(lambda: ai, chunk_chars=2000, budget_seconds=0.05)
    draft = await writer.write([msg(i, text="b" * 600) for i in range(10)])
    assert draft.ai_status == wr.AI_OK and "IA trop lente" in draft.reason and "Compte rendu de secours" in draft.text


async def test_writer_refuses_a_truncated_report():
    draft = await WeeklyReportWriter(lambda: ScriptedAI(truncated=True)).write([msg(1)])
    assert draft.ai_status == wr.AI_FALLBACK and "coupée" in draft.reason and not draft.retryable


async def test_unreachable_engine_is_retryable_but_a_bad_answer_is_not():
    unreachable = await WeeklyReportWriter(lambda: ScriptedAI(fail=AIUnavailable("moteur arrêté"))).write([msg(1)])
    bad = await WeeklyReportWriter(lambda: ScriptedAI(fail=AIError("JSON invalide"))).write([msg(1)])
    assert unreachable.retryable and not bad.retryable


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"suggestions": [{"categorie": "ZONES_ET_NIVEAUX", "suggestion": "Catégorie inventée", "auteur": "A"}]}, None),
        ({"suggestions": [{"categorie": "idee", "suggestion": "Golem", "auteur": "Bob"},
                          {"categorie": "decision_annoncee", "suggestion": "  4  zones ", "auteur": ""},
                          {"categorie": "idee", "suggestion": "golem", "auteur": "Alice"}]},
         "**IDEAS**\n- Golem (Bob)\n\n**DECISIONS**\n- 4 zones (à confirmer par un admin)"),
        ({"pas_la_bonne_cle": []}, None),
        ("texte", None),
    ],
)
def test_suggestions_are_validated_by_samae(data, expected):
    assert wr.render_suggestions(data) == expected


def test_suggestions_are_capped():
    data = {"suggestions": [{"categorie": "idee", "suggestion": f"Idée numéro {i}", "auteur": "A"} for i in range(40)]}
    assert wr.render_suggestions(data).count("\n- ") == wr.MAX_SUGGESTIONS


async def test_invalid_suggestions_give_none_without_blocking():
    ai = ScriptedAI(suggestions=AIError("JSON invalide"))
    writer = WeeklyReportWriter(lambda: ai)
    draft = await writer.write([msg(1)])
    assert draft.ai_status == wr.AI_OK and await writer.suggestions(draft) is None


@pytest.mark.parametrize(
    ("provider", "reason"),
    [
        (lambda: None, "IA désactivée"),
        (lambda: ScriptedAI(fail=AIUnavailable("moteur arrêté")), "IA en échec : moteur arrêté"),
    ],
)
async def test_writer_falls_back_without_ai(provider, reason):
    writer = WeeklyReportWriter(provider)
    draft = await writer.write([msg(1)])
    assert draft.ai_status == wr.AI_FALLBACK and draft.reason == reason
    assert "Compte rendu de secours" in draft.text and "Le niveau 2 aura une zone de lave." in draft.text
    assert wr.AI_DRAFT_NOTE not in "\n".join(wr.render_report(draft, [msg(1)]))
    assert await writer.suggestions(draft) is None


async def test_writer_falls_back_when_the_ai_is_too_slow():
    writer = WeeklyReportWriter(lambda: ScriptedAI(delay=1), budget_seconds=0.05)
    draft = await writer.write([msg(1)])
    assert draft.ai_status == wr.AI_FALLBACK and draft.reason == "IA trop lente"


async def test_writer_masks_secrets_before_the_ai():
    ai = ScriptedAI()
    writer = WeeklyReportWriter(lambda: ai, secrets=["supersecretvalue123"])
    await writer.write([msg(1, text="token supersecretvalue123 à ne pas copier")])
    assert "supersecretvalue123" not in ai.calls[0][1]


def test_hebdo_task_never_goes_to_an_external_api():
    from src.ai.routing import SENSITIVE_TASKS, AIRouter

    assert "hebdo" in SENSITIVE_TASKS
    external = ScriptedAI()
    external.name = "anthropic"
    router = AIRouter(local=None, external=external, external_tasks=frozenset({"hebdo"}), external_by_default=True)
    assert router.for_task("hebdo") is None


# --- Configuration -------------------------------------------------------------------------------


def test_settings_defaults_disabled():
    s = Settings.from_env({}, require_token=False)
    assert not s.weekly_reports_enabled and s.weekly_reports_error is None
    assert (s.weekly_reports_channel, s.weekly_reports_day, s.weekly_reports_hour) == ("comptes-rendus", 6, 20)
    assert s.gdd_sheet_url.startswith("https://docs.google.com/spreadsheets/d/1-dr6HEmWGe1JS2kJgS9v5D-xTpDhehgA6QcQKGUChC8")


def test_settings_parse_day_hour_and_recipients():
    s = Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true", "WEEKLY_REPORTS_CHANNEL": "#notes", "WEEKLY_REPORTS_DAY": "Samedi",
                           "WEEKLY_REPORTS_HOUR": "9", "WEEKLY_REPORTS_DM_USER_IDS": f"{ROMAIN}, {ROMAIN}; 223456789012345678"},
                          require_token=False)
    assert s.weekly_reports_enabled and s.weekly_reports_channel == "notes"
    assert (s.weekly_reports_day, s.weekly_reports_hour) == (5, 9)
    assert s.weekly_reports_dm_user_ids == (ROMAIN, 223456789012345678)
    assert Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true", "WEEKLY_REPORTS_DAY": "7"}, require_token=False).weekly_reports_day == 6


def test_settings_destination_defaults_to_dm_and_accepts_channel():
    assert Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true"}, require_token=False).weekly_reports_destination == "mp"
    s = Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true", "WEEKLY_REPORTS_DESTINATION": " Salon "}, require_token=False)
    assert s.weekly_reports_enabled and s.weekly_reports_destination == "salon"


@pytest.mark.parametrize(
    ("env", "fragment"),
    [
        ({"WEEKLY_REPORTS_DAY": "dimanche soir"}, "WEEKLY_REPORTS_DAY"),
        ({"WEEKLY_REPORTS_HOUR": "24"}, "WEEKLY_REPORTS_HOUR"),
        ({"WEEKLY_REPORTS_DM_USER_IDS": "romain"}, "WEEKLY_REPORTS_DM_USER_IDS"),
        ({"GDD_SHEET_URL": "http://exemple.fr"}, "GDD_SHEET_URL"),
        ({"WEEKLY_REPORTS_DESTINATION": "partout"}, "WEEKLY_REPORTS_DESTINATION"),
    ],
)
def test_invalid_settings_disable_only_the_weekly_report(env, fragment):
    s = Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true", **env}, require_token=False)
    assert not s.weekly_reports_enabled and fragment in s.weekly_reports_error
    assert ("Compte rendu hebdomadaire", f"désactivée, configuration invalide : {s.weekly_reports_error}") in s.feature_summary()


# --- Migration et journal ------------------------------------------------------------------------


def test_migration_v20_only_creates_tables(tmp_path):
    assert len(MIGRATIONS) >= 20
    statements = [part.strip().split()[0].upper() for part in MIGRATIONS[19].split(";") if part.strip()]
    assert set(statements) == {"CREATE"}
    db = Database(tmp_path / "samae.sqlite3")
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"weekly_report_checkpoints", "weekly_report_runs"} <= tables
    db.close()


def test_checkpoint_never_goes_back_and_runs_are_journaled(db):
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(1, 2, last_message_id=50, last_run_at="2026-12-06 19:00:00", last_slot="2026-12-06 19:00:00")
    repo.save_checkpoint(1, 2, last_message_id=None, last_run_at=None, last_slot=None)
    repo.save_checkpoint(1, 2, last_message_id=40, last_run_at="2026-12-07 10:00:00", last_slot="2026-11-29 19:00:00")
    cp = repo.checkpoint(1, 2)
    assert (cp.last_message_id, cp.last_run_at, cp.last_slot) == (50, "2026-12-07 10:00:00", "2026-12-06 19:00:00")
    run = repo.start_run(1, 2, slot="2026-12-13 19:00:00", trigger="auto", triggered_by=None)
    assert repo.recover_interrupted() == 1 and repo.get(run).status == "interrupted"
    assert repo.failed_attempts(1, "2026-12-13 19:00:00")[0] == 1
    with pytest.raises(ValueError):
        repo.update_run(run, content="pas de contenu dans le journal")


# --- Passage complet avec un faux Discord ---------------------------------------------------------


class FakeAuthor:
    def __init__(self, name: str, bot: bool = False) -> None:
        self.display_name = self.name = name
        self.bot = bot


class FakeAttachment:
    def __init__(self, filename: str, size: int = 1000, content_type: str | None = "image/png") -> None:
        self.filename, self.size, self.content_type = filename, size, content_type
        self.url = f"https://cdn.discordapp.com/attachments/{filename}"


class FakeHistoryMessage:
    def __init__(self, id: int, author: FakeAuthor, content: str, created: dt.datetime, attachments=()) -> None:
        self.id, self.author, self.content, self.created_at = id, author, content, created
        self.attachments = list(attachments)
        self.webhook_id = None
        self.type = discord.MessageType.default
        self.jump_url = f"https://discord.com/channels/{GUILD_ID}/{CHANNEL_ID}/{id}"


class FakeThread:
    id = 5000
    jump_url = "https://discord.com/channels/42/5000"

    def __init__(self, name: str) -> None:
        self.name = name
        self.sent: list[str] = []
        self.files: list[tuple[str, bytes]] = []

    async def send(self, content=None, *, files=(), **kwargs):
        assert content is None or len(content) <= 2000
        self.sent.append(content)
        self.files.extend((f.filename, f.fp.read()) for f in files)


class FakeSent:
    def __init__(self, id: int, content: str, channel: FakeChannel) -> None:
        self.id, self.content, self.channel = id, content, channel
        self.jump_url = f"https://discord.com/channels/{GUILD_ID}/{CHANNEL_ID}/{id}"

    async def create_thread(self, *, name: str, auto_archive_duration: int):
        if self.channel.thread_error:
            raise discord.Forbidden(_Resp(403), "threads")
        self.channel.thread = FakeThread(name)
        return self.channel.thread


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "test"


class FakeChannel:
    def __init__(self, messages) -> None:
        self.id = CHANNEL_ID
        self.name = "📝・comptes-rendus"
        self.mention = f"<#{CHANNEL_ID}>"
        self.messages = list(messages)
        self.sent: list[FakeSent] = []
        self.thread: FakeThread | None = None
        self.thread_error = False
        self.send_error: int | None = None
        self.history_calls: list[dict] = []

    async def history(self, *, limit, after, oldest_first):
        self.history_calls.append({"after": after})
        for message in sorted(self.messages, key=lambda m: m.id):
            if isinstance(after, dt.datetime) and message.created_at <= after:
                continue
            if isinstance(after, discord.Object) and message.id <= after.id:
                continue
            yield message

    async def send(self, content=None, **kwargs):
        if self.send_error:
            raise discord.HTTPException(_Resp(self.send_error), "refusé")
        sent = FakeSent(10_000 + len(self.sent), content, self)
        self.sent.append(sent)
        return sent

    def permissions_for(self, member):
        return discord.Permissions.all()


class FakeTeamGuild:
    id = GUILD_ID
    me = None

    def __init__(self, channel: FakeChannel) -> None:
        self.text_channels = [channel]

    def get_channel(self, channel_id):
        return None


class FakeDMUser:
    def __init__(self, user_id: int, *, closed: bool = False) -> None:
        self.id = user_id
        self.closed = closed
        self.sent: list[dict] = []

    async def send(self, content=None, *, files=(), **kwargs):
        if self.closed:
            raise discord.Forbidden(_Resp(403), "MP fermés")
        self.sent.append({"content": content, "files": [(f.filename, f.fp.read()) for f in files]})


class FakeHTTP:
    def __init__(self) -> None:
        self.downloads: list[str] = []

    async def get_from_cdn(self, url: str) -> bytes:
        self.downloads.append(url)
        return b"PNG" + url.encode()


NOW = utc(2026, 12, 6, 19, 5)  # dimanche 20 h 05 à Paris


HISTORY_START = utc(2026, 12, 3, 10)


def history(n: int = 3, *, base: dt.datetime = HISTORY_START, start_id: int = 100):
    alice, bob, samae = FakeAuthor("Alice"), FakeAuthor("Bob"), FakeAuthor("Samae", bot=True)
    rows = []
    for i in range(n):
        author = alice if i % 2 == 0 else bob
        attachments = [FakeAttachment(f"croquis{i}.png")] if i == 0 else []
        rows.append(FakeHistoryMessage(start_id + i, author, f"Note {i} : boss de la zone {i}", base + dt.timedelta(hours=i), attachments))
    rows.append(FakeHistoryMessage(start_id + n, samae, "message du bot", base + dt.timedelta(hours=n)))
    return rows


@pytest.fixture
async def team(db):
    env = {"DISCORD_GUILD_ID": str(GUILD_ID), "WEEKLY_REPORTS_ENABLED": "true", "WEEKLY_REPORTS_DM_USER_IDS": str(ROMAIN)}
    instance = SaeBot(Settings.from_env(env, require_token=False), db)
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    channel = FakeChannel(history())
    guild = FakeTeamGuild(channel)
    user = FakeDMUser(ROMAIN)
    instance.get_guild = lambda gid: guild if gid == GUILD_ID else None
    instance.get_user = lambda uid: user if uid == ROMAIN else None
    real_http, instance.http = instance.http, FakeHTTP()
    runner = WeeklyReportRunner(instance, now=lambda: NOW)
    ai = ScriptedAI()
    runner.writer._provider = lambda: ai
    instance.weekly_reports = runner
    yield instance, runner, channel, user, ai
    runner.stop()
    instance.http = real_http
    await instance.close()


def test_bot_asks_for_message_content_only_when_enabled(db):
    off = SaeBot(Settings.from_env({}, require_token=False), db)
    on = SaeBot(Settings.from_env({"WEEKLY_REPORTS_ENABLED": "true"}, require_token=False), db)
    assert not off.intents.message_content and on.intents.message_content


def test_channel_found_by_name_with_prefix_or_by_id():
    channel = FakeChannel([])
    guild = FakeTeamGuild(channel)
    assert find_channel(guild, "comptes-rendus") is channel
    assert find_channel(guild, "rendus") is None
    assert find_channel(guild, "autre") is None


async def test_first_tick_only_records_the_starting_slot(team, db):
    _, runner, channel, user, _ = team
    assert await runner.tick() is None
    cp = WeeklyReportRepository(db).checkpoint(GUILD_ID, CHANNEL_ID)
    assert cp.last_slot == "2026-12-06 19:00:00" and cp.last_message_id is None
    assert channel.sent == [] and user.sent == []
    assert await runner.tick() is None  # même créneau : rien


async def test_due_slot_runs_announcement_thread_dm_and_checkpoint(team, db):
    _, runner, channel, user, ai = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=None, last_run_at=None, last_slot="2026-11-29 19:00:00")
    outcome = await runner.tick()
    assert outcome.status == "done"
    # lecture des 7 derniers jours au premier passage
    assert channel.history_calls[0]["after"] == NOW - dt.timedelta(days=7)
    assert channel.sent[0].content == ("📥 Samae a enregistré 3 nouveaux messages de la semaine (2 auteurs, 1 image), "
                                       "du 03/12 au 06/12. Compte rendu ci-dessous.")
    assert channel.thread.name == "Compte rendu semaine du 03/12"
    thread_text = "\n".join(channel.thread.sent)
    assert wr.AI_DRAFT_NOTE in thread_text and "croquis0.png" in thread_text
    assert all("message du bot" not in prompt for _, prompt in ai.calls)
    # message privé : suggestions, prompt joint, image ré-attachée
    texts = [s["content"] for s in user.sent if s["content"]]
    assert "Mises à jour suggérées pour le Google Sheet" in texts[0] and "Zone de lave" in texts[0]
    files = [f for s in user.sent for f in s["files"]]
    names = [name for name, _ in files]
    assert names == ["prompt-gdd-06-12.txt", "croquis0.png"]
    prompt = files[0][1].decode("utf-8")
    assert "Note 1 : boss de la zone 1" in prompt and "### Message de Bob" in prompt
    # point de reprise : dernier message lu (bot compris), créneau traité
    cp = repo.checkpoint(GUILD_ID, CHANNEL_ID)
    assert (cp.last_message_id, cp.last_slot) == (103, "2026-12-06 19:00:00")
    run = repo.recent(GUILD_ID, 1)[0]
    assert (run.status, run.message_count, run.author_count, run.image_count, run.ai_status) == ("done", 3, 2, 1, "ia")
    assert run.dm_status == "envoyé (1)" and run.thread_id == FakeThread.id and run.announce_message_id == channel.sent[0].id
    # idempotent : le créneau est traité
    assert await runner.tick() is None


async def test_a_run_on_another_channel_does_not_stop_the_automatic_slots(team, db):
    """Régression : un passage manuel sur un autre salon (essai) ne doit pas masquer le point de reprise du vrai salon."""
    _, runner, channel, _, _ = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=None, last_run_at=None, last_slot="2026-11-29 19:00:00")
    # salon d'essai : point de reprise plus récent, sans créneau (passage manuel)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID + 1, last_message_id=5, last_run_at="2026-12-05 10:00:00", last_slot=None)
    with repo._conn:
        repo._conn.execute("UPDATE weekly_report_checkpoints SET updated_at = '2099-01-01 00:00:00' WHERE channel_id = ?",
                           (CHANNEL_ID + 1,))
    assert repo.latest_checkpoint(GUILD_ID).channel_id == CHANNEL_ID + 1  # l'ancien code lisait celui-ci
    outcome = await runner.tick()
    assert outcome is not None and outcome.status == "done"
    assert repo.checkpoint(GUILD_ID, CHANNEL_ID).last_slot == "2026-12-06 19:00:00"


async def test_new_configured_channel_starts_from_the_current_slot(team, db):
    """Salon changé dans .env : le nouveau salon repart du créneau actuel au lieu d'hériter de l'ancien."""
    _, runner, channel, _, _ = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID + 1, last_message_id=5, last_run_at=None, last_slot="2026-11-29 19:00:00")
    assert await runner.tick() is None and channel.sent == []
    assert repo.checkpoint(GUILD_ID, CHANNEL_ID).last_slot == "2026-12-06 19:00:00"


async def test_next_pass_reads_only_new_messages_and_empty_week_posts_nothing(team, db):
    _, runner, channel, user, _ = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=103, last_run_at="2026-11-29 19:00:00", last_slot="2026-11-29 19:00:00")
    outcome = await runner.run(trigger="manual", actor_id=7)
    assert outcome.status == "empty" and channel.sent == [] and user.sent == []
    assert isinstance(channel.history_calls[0]["after"], discord.Object) and channel.history_calls[0]["after"].id == 103
    assert repo.recent(GUILD_ID, 1)[0].status == "empty"


async def test_announcement_failure_keeps_the_checkpoint_and_retries_later(team, db):
    _, runner, channel, user, _ = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=None, last_run_at=None, last_slot="2026-11-29 19:00:00")
    channel.send_error = 403
    outcome = await runner.tick()
    assert outcome.status == "failed" and "annonce impossible" in outcome.message
    cp = repo.checkpoint(GUILD_ID, CHANNEL_ID)
    assert cp.last_message_id is None and cp.last_slot == "2026-11-29 19:00:00"
    assert user.sent == []
    assert await runner.tick() is None  # nouvel essai seulement après RETRY_MINUTES
    runner._now = lambda: NOW + dt.timedelta(minutes=wr.RETRY_MINUTES + 1)
    channel.send_error = None
    assert (await runner.tick()).status == "done"


async def test_unreachable_ai_postpones_the_automatic_pass_then_publishes_the_fallback(team, db):
    """Ollama arrêté au créneau : pas de secours publié tout de suite (les messages seraient marqués comme lus et
    jamais relus par l'IA) ; nouvel essai 30 min plus tard ; au dernier essai, le secours est publié."""
    _, runner, channel, _, ai = team
    repo = WeeklyReportRepository(db)
    repo.save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=None, last_run_at=None, last_slot="2026-11-29 19:00:00")
    ai.fail = AIUnavailable("moteur arrêté")
    for attempt in range(wr.MAX_AUTO_ATTEMPTS - 1):
        runner._now = lambda a=attempt: NOW + dt.timedelta(minutes=(wr.RETRY_MINUTES + 1) * a)
        outcome = await runner.tick()
        assert outcome.status == "failed" and "reporté" in outcome.message
        assert channel.sent == []  # rien publié
        assert repo.checkpoint(GUILD_ID, CHANNEL_ID).last_message_id is None  # rien marqué comme lu
    runner._now = lambda: NOW + dt.timedelta(minutes=(wr.RETRY_MINUTES + 1) * (wr.MAX_AUTO_ATTEMPTS - 1))
    outcome = await runner.tick()
    assert outcome.status == "done" and "secours sans IA" in outcome.message
    assert repo.checkpoint(GUILD_ID, CHANNEL_ID).last_message_id == 103


async def test_manual_pass_with_unreachable_ai_publishes_the_fallback_at_once(team, db):
    _, runner, channel, _, ai = team
    ai.fail = AIUnavailable("moteur arrêté")
    outcome = await runner.run()
    assert outcome.status == "done" and "secours sans IA" in outcome.message


async def test_closed_dms_and_thread_failure_do_not_block(team, db):
    instance, runner, channel, _, _ = team
    closed = FakeDMUser(ROMAIN, closed=True)
    instance.get_user = lambda uid: closed
    channel.thread_error = True
    outcome = await runner.run()
    assert outcome.status == "done" and "fil impossible" in outcome.message
    assert len(channel.sent) > 1  # compte rendu publié dans le salon, après l'annonce
    run = WeeklyReportRepository(db).recent(GUILD_ID, 1)[0]
    assert "MP refusés" in run.dm_status and run.status == "done"
    assert WeeklyReportRepository(db).checkpoint(GUILD_ID, CHANNEL_ID).last_message_id == 103


def use_destination(instance, runner, destination: str, recipients: tuple[int, ...]) -> None:
    settings = dataclasses.replace(instance.settings, weekly_reports_destination=destination,
                                   weekly_reports_dm_user_ids=recipients)
    instance.settings = runner.settings = settings


async def test_destination_salon_posts_the_sheet_update_in_the_thread(team, db):
    instance, runner, channel, user, _ = team
    use_destination(instance, runner, "salon", ())
    outcome = await runner.run()
    assert outcome.status == "done" and "mise à jour du Sheet : publié dans le salon" in outcome.message
    thread_text = "\n".join(t for t in channel.thread.sent if t)
    assert wr.AI_DRAFT_NOTE in thread_text  # le compte rendu d'abord…
    assert "Mises à jour suggérées pour le Google Sheet" in thread_text  # … puis la mise à jour du Sheet
    assert "Compte rendu : https://" not in thread_text  # pas de lien vers le fil où l'on est déjà
    assert [name for name, _ in channel.thread.files] == ["prompt-gdd-06-12.txt", "croquis0.png"]
    assert user.sent == []
    run = WeeklyReportRepository(db).recent(GUILD_ID, 1)[0]
    assert run.dm_status == "publié dans le salon" and run.error is None
    assert ("Mise à jour du Sheet", "dans le fil du compte rendu") in runner.status_lines()


async def test_destination_salon_keeps_dms_and_falls_back_to_the_channel(team, db):
    instance, runner, channel, user, _ = team
    use_destination(instance, runner, "salon", (ROMAIN,))
    channel.thread_error = True
    outcome = await runner.run()
    assert outcome.status == "done"
    # pas de fil : compte rendu et mise à jour du Sheet dans le salon, après l'annonce
    assert any("Mises à jour suggérées pour le Google Sheet" in (m.content or "") for m in channel.sent[1:])
    assert [f for s in user.sent for f, _ in s["files"]] == ["prompt-gdd-06-12.txt", "croquis0.png"]
    run = WeeklyReportRepository(db).recent(GUILD_ID, 1)[0]
    assert run.dm_status == "publié dans le salon ; MP envoyé (1)"


async def test_fallback_report_when_no_ai_and_more_than_ten_images(team, db):
    _, runner, channel, user, _ = team
    channel.messages = [FakeHistoryMessage(200 + i, FakeAuthor("Alice"), f"croquis {i}", utc(2026, 12, 4, 10, i),
                                           [FakeAttachment(f"img{i}.png")]) for i in range(12)]
    runner.writer._provider = lambda: None
    outcome = await runner.run()
    assert outcome.status == "done" and "secours sans IA" in outcome.message
    thread_text = "\n".join(channel.thread.sent)
    assert "Compte rendu de secours" in thread_text and wr.AI_DRAFT_NOTE not in thread_text
    files = [name for s in user.sent for name, _ in s["files"]]
    assert files[0].startswith("prompt-gdd-") and len(files) == 11  # prompt + 10 images
    texts = "\n".join(s["content"] or "" for s in user.sent)
    assert "l'IA locale n'était pas disponible" in texts and "img10.png" in texts and "img11.png" in texts


async def test_recording_postpones_the_automatic_pass(team, db, monkeypatch):
    _, runner, channel, _, _ = team
    WeeklyReportRepository(db).save_checkpoint(GUILD_ID, CHANNEL_ID, last_message_id=None, last_run_at=None,
                                               last_slot="2026-11-29 19:00:00")
    monkeypatch.setattr(runner, "is_recording", lambda: True)
    assert await runner.tick() is None and channel.sent == []


async def test_manual_pass_during_recording_uses_the_fallback(team, monkeypatch):
    _, runner, channel, _, ai = team
    monkeypatch.setattr(runner, "is_recording", lambda: True)
    outcome = await runner.run()
    assert outcome.status == "done" and ai.calls == []
    assert "enregistrement vocal en cours" in "\n".join(channel.thread.sent)


async def test_never_two_passes_at_once(team):
    _, runner, channel, _, ai = team
    ai.delay = 0.05
    first, second = await asyncio.gather(runner.run(), runner.run())
    assert sorted([first.status, second.status]) == ["busy", "done"]
    assert len([s for s in channel.sent if s.content.startswith("📥")]) == 1


async def test_missing_message_content_intent_is_explained(team):
    instance, runner, channel, _, _ = team
    instance._connection._intents.message_content = False
    outcome = await runner.run()
    assert outcome.status == "failed" and INTENT_HELP in outcome.message and channel.sent == []


async def test_missing_channel_is_explained(team):
    instance, runner, channel, _, _ = team
    channel.name = "général"
    outcome = await runner.run()
    assert outcome.status == "failed" and "introuvable" in outcome.message


# --- /admin action:comptes_rendus ------------------------------------------------------------


@pytest.fixture
def as_admin(monkeypatch):
    monkeypatch.setattr(single_command, "_is_admin", lambda interaction: True)


async def test_admin_action_shows_state_and_launches_after_confirmation(team, as_admin):
    instance, runner, channel, _, _ = team
    admin = instance.get_cog("AdminCog")
    interaction = FakeInteraction(instance)
    interaction.guild = FakeTeamGuild(channel)
    await admin.admin.callback(admin, interaction, action=app_commands.Choice(name="comptes_rendus", value="comptes_rendus"))
    sent = interaction.response.sent[0]
    text = embed_text(sent["embed"])
    assert "activé" in text and "chaque dimanche à 20 h" in text and "1 destinataire" in text
    view = sent["view"]
    confirm = FakeInteraction(instance)

    async def edit_message(**kwargs):
        return None

    confirm.response.edit_message = edit_message
    await view._on_confirm(confirm)
    await asyncio.gather(*[t for t in instance._background if t.get_name() == "weekly-report-manual"])
    assert confirm.edits[-1]["content"].startswith("Compte rendu publié dans #📝・comptes-rendus : 3 message(s)")
    assert channel.sent[0].content.startswith("📥 Samae a enregistré 3")


async def test_admin_action_disabled_explains_how_to_enable(db, as_admin):
    instance = SaeBot(Settings.from_env({"DISCORD_GUILD_ID": str(GUILD_ID)}, require_token=False), db)
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    try:
        admin = instance.get_cog("AdminCog")
        interaction = FakeInteraction(instance)
        interaction.guild = FakeTeamGuild(FakeChannel([]))
        instance.get_guild = lambda gid: interaction.guild
        await admin.admin.callback(admin, interaction, action=app_commands.Choice(name="comptes_rendus", value="comptes_rendus"))
        sent = interaction.response.sent[0]
        assert "view" not in sent and "Message Content" in sent["content"]
    finally:
        await instance.close()
