"""Registre de l'aide (/aide, /reunion action:aide), sans dépendance à discord.py.

Deux sources, sans duplication :

* **Discord (le code des commandes)** : nom, description courte et paramètres
  (obligatoires ou facultatifs) sont lus dans l'arbre des commandes enregistrées
  (``discord_bot.help_ui.collect_commands``) au moment d'afficher l'aide ;
* **ce registre** : ce qui ne se déduit pas du code, c'est-à-dire la catégorie,
  l'explication pédagogique, un exemple et les pages de guide.

Des tests vérifient que ce registre ne devient pas obsolète en silence : chaque
commande enregistrée a une entrée (et inversement), chaque exemple utilise une
commande et des paramètres qui existent (obligatoires compris), et chaque
``/commande`` citée dans les pages de guide existe vraiment.

Documenter une nouvelle commande : ajouter une ligne ``HelpEntry`` ci-dessous
(catégorie, explication, exemple) ; ses paramètres s'affichent tout seuls.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class HelpEntry:
    command: str  # nom complet, ex. "admin diagnostic"
    category: str
    description: str
    example: str = ""
    admin: bool = False


CATEGORIES = {
    "consultation": "Consulter",
    "accueil": "Accueil et rôles",
    "activite": "Activité des dépôts",
    "projets": "Projets suivis",
    "ia": "Assistant IA",
    "reunions": "Réunions",
    "idees": "Idées, tier lists et débats",
    "suivi": "Suivi du projet et assistant",
    "administration": "Administrer",
}

HELP_ENTRIES: tuple[HelpEntry, ...] = (
    HelpEntry("aide", "consultation", "Centre d'aide paginé : présentation, réunions, commandes, organisation, dépannage.", "/aide section:Dépannage"),
    HelpEntry("etat", "consultation", "État du bot : Discord, base de données, webhooks GitLab et GitHub, IA, dernière erreur.", "/etat"),
    HelpEntry(
        "roles",
        "accueil",
        "Choisir ses domaines de travail (Développement, Art & Design…) et ses notifications ; modifiable à tout moment.",
        "/roles",
    ),
    HelpEntry(
        "activite",
        "activite",
        "Activité des dépôts, selon l'option vue : Résumé (liens, branche principale, derniers événements GitLab ; par défaut), "
        "Événements (historique filtrable par type, période et texte ; type « erreurs » : admins), Stats (commits, MR, "
        "pipelines, déploiements et évolution) ou Contributions (MR fusionnées, approbations, jours actifs).",
        "/activite vue:Événements type:Pipelines periode:7 derniers jours recherche:main",
    ),
    HelpEntry(
        "projet liste",
        "projets",
        "Projets GitHub et GitLab suivis sur ce serveur, avec leur état (y compris ceux configurés dans .env).",
        "/projet action:liste",
    ),
    HelpEntry(
        "projet details",
        "projets",
        "Détails d'un projet : dépôt suivi, état, salons des notifications (seulement ceux que vous pouvez voir).",
        "/projet action:details projet:env-github",
    ),
    HelpEntry(
        "projet ajouter",
        "projets",
        "Enregistrer un projet GitHub ou GitLab à partir de l'adresse de son dépôt (récapitulatif, puis confirmation).",
        "/projet action:ajouter url:https://github.com/equipe/jeu",
        admin=True,
    ),
    HelpEntry(
        "projet modifier",
        "projets",
        "Salon et filtres (branches, actions, statuts) d'une catégorie de notifications d'un projet enregistré.",
        "/projet action:modifier projet:1 categorie:Code (commits) branches:main, develop",
        admin=True,
    ),
    HelpEntry(
        "projet configurer",
        "projets",
        "Connecter un dépôt GitHub (GitHub App : installation, vérification, choix du dépôt) ou, avec projet:, un projet GitLab "
        "(autorisation GitLab, rôle Maintainer, secret du webhook affiché une fois). Aucun token dans Discord.",
        "/projet action:configurer",
        admin=True,
    ),
    HelpEntry(
        "projet diagnostic",
        "projets",
        "Pourquoi un projet ne reçoit pas ses notifications : réception, connexion, salons, livraisons des 7 derniers jours, et la piste à suivre.",
        "/projet action:diagnostic projet:1",
        admin=True,
    ),
    HelpEntry("ia", "ia", "Demandez ce que vous voulez en une phrase : l'IA locale comprend s'il s'agit d'une question sur le projet, de l'avancement, d'un bilan GitLab, d'une relecture de MR (« !12 »), d'une réunion passée ou d'une discussion (fil). Dans un fil /ia, la commande continue la discussion.", "/ia demande:Qu'a-t-on décidé pour le moteur à la dernière réunion ?"),
    HelpEntry(
        "reunion creer",
        "reunions",
        "Crée une réunion (titre, objectifs, ordre du jour séparé par « ; », responsable, participants, durée) et publie son panneau.",
        "/reunion action:creer titre:Point sprint 3 etapes:Bilan ; Démo ; Planning participants:@Bob @Chloé duree:45",
    ),
    HelpEntry("reunion voir", "reunions", "Affiche une réunion ; `publier:True` déplace son panneau dans ce salon (responsable).", "/reunion action:voir reunion:3"),
    HelpEntry("reunion liste", "reunions", "Liste les réunions prévues, en cours, terminées ou annulées.", "/reunion action:liste statut:Terminées"),
    HelpEntry("reunion rejoindre", "reunions", "Rejoint une réunion prévue ou en cours (aussi : bouton « Rejoindre »).", "/reunion action:rejoindre"),
    HelpEntry("reunion quitter", "reunions", "Quitte une réunion (le responsable ne peut pas quitter la sienne).", "/reunion action:quitter"),
    HelpEntry("reunion inviter", "reunions", "Ajoute un participant (responsable ou admin).", "/reunion action:inviter membre:@Bob"),
    HelpEntry(
        "reunion animer",
        "reunions",
        "Démarre la réunion, passe à l'étape suivante ou revient à la précédente (responsable ou admin ; aussi par les boutons du panneau).",
        "/reunion action:animer etape:Étape suivante",
    ),
    HelpEntry("reunion progression", "reunions", "Étapes traitées, étape en cours, temps écoulé par rapport à la durée prévue.", "/reunion action:progression"),
    HelpEntry("reunion ajouter-point", "reunions", "Ajoute un point à la fin de l'ordre du jour (participants).", "/reunion action:ajouter-point texte:Choix du moteur audio"),
    HelpEntry(
        "reunion ajouter-decision",
        "reunions",
        "Enregistre une décision, avec un motif facultatif (responsable ou admin, réunion en cours).",
        "/reunion action:ajouter-decision texte:On garde Pygame motif:déjà maîtrisé",
    ),
    HelpEntry(
        "reunion ajouter-reserve",
        "reunions",
        "Enregistre une réserve ou un désaccord, conservé dans le compte rendu (participants).",
        "/reunion action:ajouter-reserve texte:Risque sur les délais type:Désaccord",
    ),
    HelpEntry(
        "reunion ajouter-action",
        "reunions",
        "Ajoute une action à effectuer avec son responsable et une échéance facultative.",
        "/reunion action:ajouter-action description:Écrire le README responsable:@Bob echeance:05/11",
    ),
    HelpEntry("reunion terminer", "reunions", "Termine la réunion après confirmation, fige et publie le compte rendu (responsable ou admin).", "/reunion action:terminer"),
    HelpEntry("reunion annuler", "reunions", "Annule une réunion prévue ou en cours, après confirmation ; l'historique est conservé.", "/reunion action:annuler reunion:4"),
    HelpEntry("reunion compte-rendu", "reunions", "Compte rendu paginé (aperçu provisoire si la réunion n'est pas terminée).", "/reunion action:compte-rendu reunion:3"),
    HelpEntry(
        "rec enregistrer", "reunions",
        "Enregistre et transcrit la réunion dans votre salon vocal (texte seulement, transcription locale, aucun audio conservé ; "
        "chacun peut refuser avec le bouton « Ne pas m'enregistrer »). Aussi par le bouton « Enregistrer » du panneau.",
        "/rec action:enregistrer", admin=True,
    ),
    HelpEntry("rec arreter", "reunions", "Arrête l'enregistrement en cours (responsable ou admin ; aussi par les boutons ; automatique si le salon se vide ou si la réunion est close).", "/rec action:arreter"),
    HelpEntry("rec transcription", "reunions", "Télécharge la transcription de la réunion en fichier texte (responsable ou admin ; aussi par le bouton « Transcription » du panneau).", "/rec action:transcription reunion:3"),
    HelpEntry("rec supprimer-transcription", "reunions", "Supprime définitivement la transcription de la réunion, après confirmation.", "/rec action:supprimer-transcription reunion:3", admin=True),
    HelpEntry("reunion aide", "reunions", "Guide pas à pas des réunions : créer, participer, animer, décisions, compte rendu, dépannage.", "/reunion action:aide sujet:Terminer"),
    HelpEntry("idee proposer", "idees", "Propose une idée de jeu par un formulaire (nom, style, genre, description) ; 5 idées en attente au plus par membre.", "/idee action:proposer"),
    HelpEntry("idee catalogue", "idees", "Catalogue collectif : idées regroupées par famille et par genre, filtrables par statut.", "/idee action:catalogue statut:Retenues"),
    HelpEntry("idee voir", "idees", "Détail d'une idée, idées proches déjà au catalogue et historique.", "/idee action:voir idee:3"),
    HelpEntry("idee chercher", "idees", "Recherche dans le nom, le style, le genre et la description des idées.", "/idee action:chercher texte:roguelike"),
    HelpEntry("idee mes-idees", "idees", "Vos idées et le nombre d'idées en attente qu'il vous reste.", "/idee action:mes-idees"),
    HelpEntry("idee modifier", "idees", "Modifie votre idée tant qu'elle est en attente (auteur ou admin).", "/idee action:modifier idee:3 genre:Plateforme"),
    HelpEntry("idee retirer", "idees", "Retire votre idée (elle reste dans l'historique et libère une place).", "/idee action:retirer idee:3"),
    HelpEntry("idee regrouper", "idees", "Regroupe deux idées proches dans la même famille du catalogue.", "/idee action:regrouper idee:3 avec:5"),
    HelpEntry("idee statut", "idees", "Déclare une idée retenue, écartée ou de nouveau en attente (jamais automatique).", "/idee action:statut idee:3 nouveau_statut:Retenue", admin=True),
    HelpEntry("tierlist creer", "idees", "Crée une tier list S à F (toutes les idées en attente, ou une liste), rattachable à une réunion.", "/tierlist action:creer titre:Concepts de jeu reunion:2", admin=True),
    HelpEntry("tierlist voter", "idees", "Ouvre votre bulletin : un menu S à F par idée, votes masqués, modifiables jusqu'à la validation.", "/tierlist action:voter tierlist:1"),
    HelpEntry("tierlist classer", "idees", "Classe une seule idée sans ouvrir le bulletin.", "/tierlist action:classer tierlist:1 idee:3 rang:A (5)"),
    HelpEntry("tierlist valider", "idees", "Valide votre bulletin : il est verrouillé et compté à la clôture.", "/tierlist action:valider tierlist:1"),
    HelpEntry("tierlist progression", "idees", "Qui a validé son bulletin (aucun vote n'est jamais montré).", "/tierlist action:progression tierlist:1"),
    HelpEntry("tierlist cloturer", "idees", "Clôture et publie les résultats agrégés : moyennes, égalités, avis extrêmes, désaccords.", "/tierlist action:cloturer tierlist:1", admin=True),
    HelpEntry("tierlist resultats", "idees", "Résultats d'une tier list clôturée ; une idée classée F n'est jamais éliminée d'office.", "/tierlist action:resultats tierlist:1"),
    HelpEntry("tierlist liste", "idees", "Tier lists ouvertes et clôturées.", "/tierlist action:liste"),
    HelpEntry("debat controverses", "idees", "Idées controversées ou à égalité d'une tier list clôturée, à mettre en débat.", "/debat action:controverses tierlist:1"),
    HelpEntry("debat ouvrir", "idees", "Ouvre un débat sur une idée ou un sujet libre.", "/debat action:ouvrir idee:3 tierlist:1"),
    HelpEntry("debat voir", "idees", "Arguments pour et contre, objections, départage et décision d'un débat.", "/debat action:voir debat:1"),
    HelpEntry("debat liste", "idees", "Débats ouverts, en vote et décidés.", "/debat action:liste"),
    HelpEntry("debat argument", "idees", "Ajoute un argument pour, contre, ou une objection.", "/debat action:argument debat:1 type:Objection texte:Trop long à développer"),
    HelpEntry("debat departage", "idees", "Lance un vote de départage (2 à 5 options séparées par « ; »).", "/debat action:departage debat:1 options:Garder ; Simplifier ; Abandonner", admin=True),
    HelpEntry("debat voter", "idees", "Vote au départage (un vote par membre, modifiable tant que le vote est ouvert).", "/debat action:voter debat:1"),
    HelpEntry("debat proposer", "idees", "Propose la décision d'un débat ; elle ne devient officielle qu'après confirmation d'un admin.", "/debat action:proposer debat:1 decision:On garde une version simplifiée"),
    HelpEntry("debat confirmer", "idees", "Confirme la décision proposée (officielle, ajoutée aux DECISIONS du suivi).", "/debat action:confirmer debat:1", admin=True),
    HelpEntry("debat annuler", "idees", "Annule un débat (auteur ou admin) ; son contenu reste consultable.", "/debat action:annuler debat:1"),
    HelpEntry("profil voir", "suivi", "Votre profil (ou celui d'un membre) : rôle, responsabilités, missions ; compétences et intérêts si le membre les partage, disponibilités jamais.", "/profil action:voir membre:@Maxime"),
    HelpEntry("profil equipe", "suivi", "Rôles et responsabilités de l'équipe ; un rôle reste « à confirmer » tant qu'un administrateur ne l'a pas confirmé.", "/profil action:equipe"),
    HelpEntry("profil modifier", "suivi", "Renseignez vos compétences, intérêts, disponibilités (toujours privées) et la visibilité (prive ou equipe) ; personne ne les écrit à votre place.", "/profil action:modifier champ:competences valeur:Pygame, pixel art"),
    HelpEntry("profil definir", "suivi", "Rôle, statut du rôle, responsabilités ou missions d'un membre ; l'ancienne valeur est gardée dans l'historique.", "/profil action:definir membre:@Arthur champ:role valeur:Développeur gameplay", admin=True),
    HelpEntry("profil historique", "suivi", "Modifications d'un profil : le vôtre, ou celui d'un membre pour les administrateurs.", "/profil action:historique"),
    HelpEntry("suivi importer", "suivi", "Importe le classeur Excel du projet : aperçu, sauvegarde, confirmation ; l'original n'est jamais modifié.", "/suivi action:importer fichier:LUNASTEH.xlsx", admin=True),
    HelpEntry("suivi analyse", "suivi", "Rapport de structure du classeur importé : colonnes, formules, identifiants, statuts.", "/suivi action:analyse", admin=True),
    HelpEntry("suivi verifier", "suivi", "Vérifie le classeur (Google Sheet, fichier ou dernier import) : statuts, renvois, décisions, DASHBOARD ; ne modifie rien.", "/suivi action:verifier"),
    HelpEntry("suivi google", "suivi", "Vérifie le Google Sheet tout de suite (importé seulement s'il a changé) et montre l'état de la synchronisation automatique.", "/suivi action:google", admin=True),
    HelpEntry("suivi synchroniser", "suivi", "Relit le dépôt GitHub (commits, PR) et propose EN COURS ou TERMINÉ pour les lignes citées ; un admin valide.", "/suivi action:synchroniser", admin=True),
    HelpEntry("suivi code", "suivi", "Commits et pull requests GitHub qui citent une ligne du suivi.", "/suivi action:code cle:FEAT-002"),
    HelpEntry("suivi enregistrer", "suivi", "Écrit les modifications validées dans le classeur local (sauvegarde avant ; rien si le fichier est ouvert ou a changé).", "/suivi action:enregistrer", admin=True),
    HelpEntry("suivi exporter", "suivi", "Nouvelle copie Excel à jour (formules conservées, CHANGELOG complété).", "/suivi action:exporter", admin=True),
    HelpEntry("suivi progression", "suivi", "Fonctionnalités terminées, répartition par statut, questions ouvertes.", "/suivi action:progression"),
    HelpEntry("suivi chercher", "suivi", "Recherche dans tout le classeur ou dans un onglet.", "/suivi action:chercher texte:inventaire"),
    HelpEntry("suivi fonctionnalites", "suivi", "Fonctionnalités restantes (par défaut), toutes, ou d'un statut.", "/suivi action:fonctionnalites restantes:True"),
    HelpEntry("suivi decisions", "suivi", "Décisions officielles du classeur, les plus récentes d'abord.", "/suivi action:decisions"),
    HelpEntry("suivi idees", "suivi", "Idées enregistrées dans le classeur.", "/suivi action:idees"),
    HelpEntry("suivi questions", "suivi", "Questions encore ouvertes.", "/suivi action:questions"),
    HelpEntry("suivi voir", "suivi", "Toutes les colonnes d'une ligne du classeur.", "/suivi action:voir onglet:FEATURES cle:F-001"),
    HelpEntry("suivi ajouter", "suivi", "Ajoute une ligne : direct pour IDEAS et OPEN_QUESTIONS, validation d'un admin pour le reste.", "/suivi action:ajouter onglet:IDEAS texte:Mode photo"),
    HelpEntry("suivi statut", "suivi", "Propose un nouveau statut pour une ligne (appliqué après validation d'un admin).", "/suivi action:statut onglet:FEATURES cle:F-002 nouveau_statut:Terminé"),
    HelpEntry("suivi en-attente", "suivi", "Propositions de modification en attente de validation.", "/suivi action:en-attente"),
    HelpEntry("suivi historique", "suivi", "Dernières modifications appliquées ou refusées, avec leurs auteurs.", "/suivi action:historique"),
    HelpEntry("suivi valider", "suivi", "Applique une proposition après confirmation (sauvegarde automatique avant).", "/suivi action:valider proposition:4", admin=True),
    HelpEntry("suivi refuser", "suivi", "Refuse (admins) ou retire (son auteur) une proposition en attente.", "/suivi action:refuser proposition:4"),
    HelpEntry("samae", "suivi", "Demande en français : bilan, fonctionnalités restantes, décisions, idées en attente, préparer la réunion…", "/samae demande:Fais-moi le bilan de notre avancement"),
    HelpEntry("setup etat", "administration", "Ce qui fonctionne sur CE serveur, ce qui manque et comment le régler (sans aucun secret).", "/setup etat", True),
    HelpEntry(
        "setup serveur-principal",
        "administration",
        "Fait de ce serveur le serveur principal (messages permanents, /refonte, /ia, /activite) ; propriétaire du bot seulement.",
        "/setup serveur-principal",
        True,
    ),
    HelpEntry(
        "admin installer",
        "administration",
        "Prévisualise la structure du serveur et les messages permanents, puis associe les salons et publie après confirmation.",
        "/admin action:installer",
        True,
    ),
    HelpEntry("admin actualiser", "administration", "Met à jour les messages permanents sur place (tous, ou un seul).", "/admin action:actualiser message:liens", True),
    HelpEntry(
        "admin reconstruire",
        "administration",
        "Reconstruit un message permanent (nouveau message puis suppression de l'ancien), après confirmation.",
        "/admin action:reconstruire message:bienvenue",
        True,
    ),
    HelpEntry("admin messages", "administration", "État de chaque message permanent : lien, dernière action, erreur, liens à compléter.", "/admin action:messages", True),
    HelpEntry("admin annonce", "administration", "Rédige ou modifie l'annonce en cours du salon des annonces (prévisualisation puis confirmation).", "/admin action:annonce", True),
    HelpEntry("admin config", "administration", "Réglages du bot (sans aucun secret), salons associés et rôles proposés au choix.", "/admin action:config", True),
    HelpEntry("admin diagnostic", "administration", "Vérifie les permissions du bot dans chaque salon utilisé et pour les rôles à choisir.", "/admin action:diagnostic", True),
    HelpEntry("admin historique", "administration", "Journal des dernières actions d'administration.", "/admin action:historique", True),
    HelpEntry("admin sauvegarde", "administration", "Sauvegarde immédiate et vérifiée de la base de données (rotation automatique).", "/admin action:sauvegarde", True),
    HelpEntry("admin comptes_rendus", "administration", "Compte rendu hebdomadaire de #comptes-rendus : état, derniers passages, bouton pour lancer un passage maintenant (annonce, fil, MP avec le prompt du Google Sheet).", "/admin action:comptes_rendus", True),
    HelpEntry(
        "refonte lancer",
        "administration",
        "Réorganise le serveur selon la structure cible : rôles colorés, catégories, salons, permissions, ordre ; "
        "aperçu puis confirmation. Suppressions seulement sur demande, confirmées à part.",
        "/refonte action:lancer profil:projet style:projet",
        True,
    ),
    HelpEntry(
        "refonte retour",
        "administration",
        "Rétablit ce qu'une refonte a changé, d'après son journal (aperçu puis confirmation).",
        "/refonte action:retour",
        True,
    ),
    HelpEntry("refonte journal", "administration", "Dernières refontes, suppressions et retours arrière.", "/refonte action:journal", True),
)

# Qui peut utiliser chaque commande de réunion (règles appliquées par services.meetings).
MEETING_CONTROL = {"inviter", "animer", "ajouter-decision", "terminer", "annuler"}
MEETING_CONTRIBUTION = {"ajouter-point", "ajouter-reserve", "ajouter-action"}


def permission_label(entry: HelpEntry) -> str:
    if entry.admin:
        return "administrateurs du bot"
    parts = entry.command.split()
    if parts[0] == "reunion" and len(parts) > 1:
        if parts[-1] in MEETING_CONTROL:
            return "responsable de la réunion ou administrateur"
        if parts[-1] in MEETING_CONTRIBUTION:
            return "participants de la réunion"
    return "tous les membres"


def entry_for(command: str) -> HelpEntry | None:
    return next((e for e in HELP_ENTRIES if e.command == command), None)


# --- Commandes réelles (lues dans discord.py par discord_bot.help_ui) -----------------------


@dataclass(frozen=True)
class ParamInfo:
    name: str
    description: str
    required: bool


@dataclass(frozen=True)
class CommandInfo:
    name: str  # nom complet, ex. "reunion creer"
    description: str
    params: tuple[ParamInfo, ...] = ()
    admin: bool = False  # masquée par défaut (« Gérer le serveur ») ou action d'administration
    display: str = ""  # forme à taper : « admin action:installer » pour une action de commande unique

    @property
    def usage(self) -> str:
        return self.display or self.name

    @property
    def required(self) -> list[str]:
        return [p.name for p in self.params if p.required]

    @property
    def optional(self) -> list[str]:
        return [p.name for p in self.params if not p.required]


def command_lines(commands: Iterable[CommandInfo], *, include_admin: bool) -> list[tuple[str, list[str]]]:
    """Page « Commandes » : description, paramètres, exemple et permission de chaque commande, par catégorie."""
    by_name = {c.name: c for c in commands}
    grouped: dict[str, list[str]] = {key: [] for key in CATEGORIES}
    for entry in HELP_ENTRIES:
        info = by_name.get(entry.command)
        if info is None or (entry.admin and not include_admin):
            continue
        lines = [f"**`/{info.usage}`** — {entry.description or info.description}"]
        details = []
        if info.required:
            details.append("obligatoire : " + ", ".join(f"`{n}`" for n in info.required))
        if info.optional:
            details.append("facultatif : " + ", ".join(f"`{n}`" for n in info.optional))
        details.append(f"accès : {permission_label(entry)}")
        lines.append("  " + " · ".join(details))
        if entry.example and entry.example != f"/{info.usage}":
            lines.append(f"  ex. `{entry.example}`")
        grouped[entry.category].append("\n".join(lines))
    return [(CATEGORIES[key], items) for key, items in grouped.items() if items]


# --- Vérification des exemples --------------------------------------------------------------

_OPTION = re.compile(r"(?:^|\s)([a-z_-]+):")


def check_example(example: str, commands: Iterable[CommandInfo]) -> list[str]:
    """Problèmes d'un exemple ``/commande option:valeur …`` (liste vide : exemple valide)."""
    if not example.startswith("/"):
        return [f"« {example} » ne commence pas par /"]
    by_name = {c.usage: c for c in commands}
    words = example[1:].split()
    info = None
    rest = ""
    for size in (3, 2, 1):
        name = " ".join(words[:size])
        if name in by_name:
            info = by_name[name]
            rest = example[1 + len(name):]
            break
    if info is None:
        return [f"« {example} » : commande inconnue"]
    used = _OPTION.findall(rest)
    known = {p.name for p in info.params}
    problems = [f"« {example} » : option « {name} » inconnue" for name in used if name not in known]
    problems += [f"« {example} » : option obligatoire « {name} » absente" for name in info.required if name not in used]
    if info.display and example[1:].split()[1:2] != info.display.split()[1:2]:
        problems.append(f"« {example} » : forme attendue « /{info.display} »")
    return problems


# Une commande citée dans un texte d'aide : « /etat », « /reunion action:creer », « /reunion action:ajouter-point »
# (pas « config/server.toml »).
_MENTIONED = re.compile(
    r"(?:^|(?<=[\s`(«*]))/([a-z][a-z-]*)(?: action:([a-z][a-z-]*)| ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?)?(?![a-z:-])"
)


def mentioned_commands(text: str, group_names: Iterable[str]) -> set[str]:
    """Commandes citées dans un texte : « reunion creer » pour un groupe, « reunion ajouter point » pour un
    sous-groupe, « etat » sinon. ``group_names`` contient les groupes (« reunion ») et les sous-groupes
    (« reunion ajouter »)."""
    groups = set(group_names)
    found = set()
    for first, action, second, third in _MENTIONED.findall(text):
        name = first
        if action:  # commande unique : « /admin action:installer » → « admin installer »
            name = f"{first} {action}"
        elif first in groups and second:
            name = f"{first} {second}"
            if name in groups and third:
                name = f"{name} {third}"
        found.add(name)
    return found


# --- Pages de guide (texte pédagogique, centralisé ici) ---------------------------------------


@dataclass(frozen=True)
class HelpSection:
    title: str
    body: str
    audience: str = "all"  # "all", "member" (non-administrateurs) ou "admin"


@dataclass(frozen=True)
class HelpPage:
    key: str
    title: str
    summary: str  # une ligne, affichée dans le menu déroulant (100 caractères au plus)
    intro: str = ""
    sections: tuple[HelpSection, ...] = ()
    generated: str | None = None  # "commands" : liste construite depuis les commandes réelles


def visible_sections(page: HelpPage, *, admin: bool) -> list[HelpSection]:
    allowed = {"all", "admin" if admin else "member"}
    return [section for section in page.sections if section.audience in allowed]


GUIDE_PAGES: tuple[HelpPage, ...] = (
    HelpPage(
        "accueil",
        "Accueil",
        "Ce que fait Samae et comment utiliser cette aide",
        "Samae est l'assistant de l'équipe : il anime les réunions, suit l'activité GitLab, tient à jour les "
        "messages importants du serveur et répond aux questions sur le projet. Les réponses de l'aide ne sont "
        "visibles que par vous.",
        (
            HelpSection(
                "Ce que Samae fait aujourd'hui",
                "• **Réunions** : ordre du jour, décisions officielles, réserves, actions et compte rendu (`/reunion`).\n"
                "• **Activité des dépôts** : notifications GitLab (pushs, merge requests, pipelines) et GitHub (pull "
                "requests du jeu) si les webhooks sont configurés ; `/activite` : résumé, événements, statistiques, "
                "contributions.\n"
                "• **Assistant IA**, s'il est activé : `/ia demande:…` (une phrase suffit).\n"
                "• **Rôles** : chacun choisit ses domaines de travail et ses notifications avec `/roles`.\n"
                "• **Messages permanents** : bienvenue, règlement, annonces, rôles, planning, liens, tableau de bord.\n"
                "• **État** : `/etat` pour le bot, `/activite vue:Résumé` pour les liens et l'activité récente.",
            ),
            HelpSection(
                "Pour commencer",
                "• `/roles` : choisir vos domaines de travail (Développement, Art & Design…).\n"
                "• `/reunion action:aide` : le guide des réunions, pas à pas.\n"
                "• `/activite vue:Résumé` : liens du projet (dépôt, sujet, documents).\n"
                "• `/etat` : vérifier que Samae et ses intégrations fonctionnent.",
            ),
            HelpSection(
                "Naviguer",
                "Boutons **Précédent**, **Suivant** et **Accueil**, ou le menu pour aller directement à une section. "
                "`/aide section:Commandes` ouvre directement une section.",
            ),
        ),
    ),
    HelpPage(
        "reunions",
        "Réunions",
        "Organiser une réunion, de l'ordre du jour au compte rendu",
        "Une réunion a un responsable, des participants et un ordre du jour en étapes. Elle produit un compte "
        "rendu figé à la clôture. Tout est enregistré : un redémarrage du bot ne perd rien.",
        (
            HelpSection(
                "En cinq étapes",
                "1. `/reunion action:creer titre:… etapes:Bilan ; Démo ; Planning` publie le panneau dans le salon.\n"
                "2. Les participants cliquent sur **Rejoindre**.\n"
                "3. Le responsable clique sur **Démarrer**, puis **Étape suivante** au fil de la réunion.\n"
                "4. Pendant la réunion : `/reunion action:ajouter-decision` (responsable), `/reunion action:ajouter-reserve`, `/reunion action:ajouter-action`, "
                "`/reunion action:ajouter-point` (participants).\n"
                "5. **Terminer** : le compte rendu est figé puis publié dans le salon des comptes rendus.",
            ),
            HelpSection(
                "Guide complet",
                "`/reunion action:aide` détaille chaque étape avec des exemples vérifiés, les permissions et les solutions "
                "aux problèmes courants.",
            ),
        ),
    ),
    HelpPage("commandes", "Commandes", "Toutes les commandes, leurs options et un exemple", generated="commands"),
    HelpPage(
        "organisation",
        "Organisation",
        "Rôles, idées, votes, décisions, tâches et ressources : ce qui existe",
        "Ce qui est disponible aujourd'hui, et ce qui est seulement prévu.",
        (
            HelpSection(
                "Disponible",
                "• **Décisions officielles** : enregistrées pendant une réunion par le responsable ou un "
                "administrateur (`/reunion action:ajouter-decision`), conservées dans le compte rendu.\n"
                "• **Actions** : décidées en réunion, avec un responsable et une échéance (`/reunion action:ajouter-action`).\n"
                "• **Réunions** : voir la page Réunions et `/reunion action:aide`.\n"
                "• **Suivi du code** : `/activite vue:Événements`, `/activite vue:Stats`, `/activite vue:Contributions` et le tableau de bord GitLab.\n"
                "• **Ressources** : les liens du projet sont dans le message « Liens utiles » et `/activite vue:Résumé`.\n"
                "• **Rôles de domaine** (Développement, Game Design, Art & Design, Testeur) et rôles de notification : "
                "chacun les choisit avec `/roles` ou le bouton « Choisir mes rôles », plusieurs à la fois, et peut "
                "changer quand il veut. Ils indiquent qui fait quoi et ne donnent aucun droit.\n"
                "• **Rôles de responsabilité** (Responsable projet, Modérateur…) : attribués par un administrateur, "
                "jamais par le choix des rôles.",
            ),
            HelpSection(
                "Idées, tier lists, débats et suivi",
                "• **Idées** : `/idee action:proposer` ouvre un formulaire (5 idées en attente par membre), `/idee action:catalogue` "
                "regroupe les idées proches.\n"
                "• **Tier lists** S à F à votes masqués : `/tierlist action:voter`, puis `/tierlist action:resultats` (moyennes, égalités, "
                "désaccords ; une idée classée F n'est jamais éliminée d'office).\n"
                "• **Débats** : `/debat action:argument`, `/debat action:voter`, `/debat action:proposer` ; une décision ne devient officielle "
                "qu'après la confirmation d'un administrateur.\n"
                "• **Suivi du projet** (classeur Excel) : `/suivi action:progression`, `/suivi action:chercher`, `/suivi action:ajouter` ; "
                "les changements importants attendent la validation d'un administrateur.\n"
                "• **Assistant** : `/samae demande:Quelles idées sont en attente ?`",
            ),
            HelpSection(
                "Pas encore disponible",
                "• **Sondages et catalogue de ressources** : prévus.\n"
                "• **Proposer une décision** pendant une réunion pour validation par le responsable : prévu ; aujourd'hui, "
                "seuls le responsable et les administrateurs enregistrent une décision de réunion (les débats, eux, "
                "acceptent des propositions).\n"
                "• **Suivi des tâches hors réunion** (marquer une action comme faite) : pas encore ; les tâches "
                "officielles restent dans les Issues GitLab ou le classeur de suivi.",
            ),
        ),
    ),
    HelpPage(
        "administration",
        "Administration",
        "Commandes réservées, permissions, configuration et refonte",
        "",
        (
            HelpSection(
                "Réservé aux administrateurs",
                "Certaines commandes sont réservées aux administrateurs du bot : réorganisation du serveur, "
                "messages permanents, sauvegardes, diagnostic. Elles n'apparaissent pas pour vous. Pour un nouveau "
                "salon, un rôle ou une correction du serveur, demandez à un administrateur.",
                audience="member",
            ),
            HelpSection(
                "Qui est administrateur du bot ?",
                "Toute personne avec la permission « Gérer le serveur » (ou « Administrateur »), ou le rôle défini "
                "dans `ADMIN_ROLE_NAME`. Samae le revérifie à chaque commande et à chaque clic.",
            ),
            HelpSection(
                "Commandes",
                "• `/admin action:installer` : retrouve les salons existants et publie les messages permanents (ne crée rien).\n"
                "• Rôles proposés aux membres : `self_assignable = true` dans `config/server.toml` ; vérification "
                "avec `/admin action:diagnostic`. Message d'arrivée : `WELCOME_ON_JOIN` (voir la documentation).\n"
                "• `/admin action:actualiser`, `/admin action:annonce` : messages permanents et annonce en cours.\n"
                "• `/admin action:config`, `/admin action:diagnostic`, `/admin action:messages`, `/admin action:historique` : état, permissions, journal.\n"
                "• `/admin action:sauvegarde` : sauvegarde immédiate de la base. `/admin action:reconstruire` : reconstruit un message.\n"
                "• `/refonte action:lancer` : réorganise le serveur selon la structure cible ; `/refonte action:retour` l'annule ; "
                "`/refonte action:journal` liste les refontes.",
                audience="admin",
            ),
            HelpSection(
                "Refonte du serveur",
                "1. `/refonte action:lancer` analyse le serveur sans rien modifier ; choisissez le profil et le style.\n"
                "2. **Prévisualiser** : structure cible, rôles et couleurs, créations, renommages, déplacements, "
                "permissions, ordre, éléments personnalisés ou inconnus (conservés), doublons, risques.\n"
                "3. **Appliquer les changements** puis **Confirmer** : Samae revérifie vos droits, les siens et "
                "l'état du serveur, sauvegarde sa base, relève le serveur, applique, puis vérifie.\n"
                "4. Suppressions : seulement avec `suppressions:True`, après **Examiner les suppressions** et une "
                "confirmation distincte.\n"
                "Relancer la commande sur un serveur conforme ne change rien.",
                audience="admin",
            ),
            HelpSection(
                "Permissions nécessaires",
                "• Vous : administrateur du bot, plus « Gérer les salons » pour `/refonte action:lancer` ; « Gérer les "
                "rôles » pour les rôles et les permissions (sinon, ils sont listés comme impossibles).\n"
                "• Le bot : « Gérer les salons » et « Gérer les rôles », son rôle placé au-dessus des rôles qu'il gère ; "
                "« Voir les salons », « Envoyer des messages », « Intégrer des liens », « Voir les anciens messages » "
                "et « Épingler » dans les salons qu'il utilise (`/admin action:diagnostic`).",
                audience="admin",
            ),
            HelpSection(
                "Configuration et précautions",
                "La structure cible est dans `config/server.toml` : profils, styles, catégories, salons (emoji, type, "
                "sujet, accès), rôles (couleur, permissions), niveaux d'accès. Samae retient les identifiants Discord : "
                "un salon renommé à la main reste reconnu. Chaque refonte laisse une sauvegarde (`data/backups`) et un "
                "journal (`data/refonte`), base de `/refonte action:retour`.",
                audience="admin",
            ),
        ),
    ),
    HelpPage(
        "depannage",
        "Dépannage",
        "Solutions aux problèmes courants",
        "",
        (
            HelpSection(
                "Le bot ne répond pas",
                "Essayez `/etat`. Sans réponse du tout, Samae est arrêté ou déconnecté : prévenez la personne qui "
                "l'héberge (le détail est dans `logs/bot.log`).",
            ),
            HelpSection(
                "Une commande n'apparaît pas",
                "Les commandes sont synchronisées au démarrage du bot. Rechargez Discord (Ctrl+R sur ordinateur, "
                "ou fermez puis rouvrez l'application). Les commandes d'administration ne s'affichent que pour les "
                "administrateurs du bot.",
            ),
            HelpSection(
                "Un bouton ne fonctionne plus, ou l'interaction a expiré",
                "Les boutons des panneaux de réunion fonctionnent même après un redémarrage. Les autres boutons "
                "expirent : 10 minutes pour l'aide et la refonte, 2 minutes pour une confirmation. Relancez la "
                "commande. « Panneau périmé » signifie que la réunion a changé : le panneau vient d'être actualisé, "
                "recliquez.",
            ),
            HelpSection(
                "Panneau de réunion introuvable",
                "`/reunion action:liste`, puis `/reunion action:voir reunion:<numéro>`. Le responsable peut le republier dans le "
                "salon courant avec `/reunion action:voir publier:True`. Un panneau supprimé est aussi republié à la "
                "prochaine action sur une réunion ouverte.",
            ),
            HelpSection(
                "Compte rendu non publié",
                "Il reste lisible avec `/reunion action:compte-rendu reunion:<numéro>`. Le responsable peut réessayer avec "
                "`publier:True` une fois que le bot peut écrire dans le salon des comptes rendus.",
            ),
            HelpSection(
                "Permission manquante",
                "« Le bot n'a pas la permission nécessaire » : le rôle de Samae n'a pas le droit d'agir dans ce "
                "salon. Prévenez un administrateur.",
                audience="member",
            ),
            HelpSection(
                "Permission manquante",
                "`/admin action:diagnostic` liste, salon par salon, les permissions qui manquent au bot. Corrigez-les dans "
                "les paramètres du salon ou du rôle du bot.",
                audience="admin",
            ),
            HelpSection(
                "Une refonte échoue",
                "Lisez le rapport : chaque échec a sa raison. « Permission refusée » : rôle du bot trop bas ou "
                "permission retirée. « Délai dépassé » : l'opération a pu aboutir. Dans tous les cas, relancez "
                "`/refonte action:lancer` : elle ne refait que ce qui manque encore. `/refonte action:retour` rétablit l'état d'avant.",
                audience="admin",
            ),
        ),
    ),
)

EXAMPLE_CREATE = "/reunion action:creer titre:Point sprint 3 etapes:Bilan ; Démo ; Planning participants:@Bob @Chloé duree:45"

MEETING_PAGES: tuple[HelpPage, ...] = (
    HelpPage(
        "creer",
        "Créer une réunion",
        "Commande, paramètres, ordre du jour, participants, durée",
        "`/reunion action:creer` publie le **panneau** de la réunion dans le salon où vous la lancez (de préférence "
        "le salon des réunions). Le panneau est mis à jour à chaque action.",
        (
            HelpSection("Obligatoire", "`titre` : 3 à 100 caractères."),
            HelpSection(
                "Facultatif",
                "• `etapes` : l'ordre du jour, étapes séparées par « ; » (25 au plus).\n"
                "• `participants` : mentionnez-les avec @ dans le texte ; vous pourrez en ajouter ensuite.\n"
                "• `responsable` : vous par défaut ; il fait partie des participants.\n"
                "• `duree` : en minutes, de 5 à 600.\n"
                "• `objectifs`, `description` : textes libres.",
            ),
            HelpSection("Exemple", f"`{EXAMPLE_CREATE}`"),
            HelpSection("Bon à savoir", "Chaque membre peut créer 5 réunions par heure. Le numéro de la réunion (#3…) sert à la désigner ensuite."),
        ),
    ),
    HelpPage(
        "participer",
        "Participer",
        "Voir les réunions, rejoindre, quitter, suivre la progression",
        "",
        (
            HelpSection("Voir les réunions", "`/reunion action:liste` (prévues ou en cours ; option `statut` pour les autres), puis `/reunion action:voir reunion:3` pour afficher un panneau en privé."),
            HelpSection(
                "Rejoindre ou quitter",
                "Boutons **Rejoindre** et **Quitter** du panneau, ou `/reunion action:rejoindre` et `/reunion action:quitter`. "
                "Le responsable ne peut pas quitter sa propre réunion.",
            ),
            HelpSection("Suivre la progression", "`/reunion action:progression` : étapes traitées, étape en cours, temps écoulé par rapport à la durée prévue."),
            HelpSection("Identifier le responsable", "Il est indiqué sur le panneau, dans le champ « Responsable »."),
            HelpSection(
                "L'option reunion",
                "Facultative partout : sans elle, Samae prend la réunion ouverte de ce salon (ou la vôtre). S'il y en "
                "a plusieurs, il vous demande de préciser le numéro ; Discord propose la liste pendant la saisie.",
            ),
        ),
    ),
    HelpPage(
        "animer",
        "Animer",
        "Démarrer, changer d'étape, gérer les participants",
        "Réservé au **responsable** de la réunion et aux **administrateurs du bot**.",
        (
            HelpSection(
                "Démarrer",
                "Bouton **Démarrer** ou `/reunion action:animer etape:Démarrer` : la réunion passe « en cours » et la première étape commence.",
            ),
            HelpSection(
                "Changer d'étape",
                "Boutons **Étape suivante** et **Étape précédente**, ou `/reunion action:animer` avec l'option `etape`. "
                "L'étape quittée est marquée traitée.",
            ),
            HelpSection("Gérer les participants", "`/reunion action:inviter membre:@Bob` ajoute un participant. Chacun peut aussi rejoindre ou quitter seul."),
            HelpSection(
                "Panneau périmé",
                "Si quelqu'un a modifié la réunion juste avant votre clic, le clic est refusé et le panneau "
                "actualisé : on ne saute jamais deux étapes par erreur. Recliquez.",
            ),
        ),
    ),
    HelpPage(
        "informations",
        "Décisions et actions",
        "Notes, décisions officielles, réserves, actions et échéances",
        "Pendant une réunion **en cours**. Chaque élément est rattaché à l'étape en cours et repris dans le compte rendu.",
        (
            HelpSection(
                "Décision officielle",
                "`/reunion action:ajouter-decision texte:On garde Pygame motif:déjà maîtrisé`\n"
                "Réservée au responsable et aux administrateurs : c'est la décision adoptée par l'équipe.",
            ),
            HelpSection(
                "Proposer une décision",
                "Il n'existe **pas encore** de proposition de décision dans Samae (prévu : proposition par un "
                "participant, validation par le responsable). Aujourd'hui, proposez-la oralement ; le responsable "
                "l'enregistre s'il l'adopte. Pour garder une trace d'un avis différent, utilisez une réserve.",
            ),
            HelpSection(
                "Réserves et désaccords",
                "`/reunion action:ajouter-reserve texte:Risque sur les délais type:Désaccord` (participants). Sans `type`, c'est une réserve.",
            ),
            HelpSection(
                "Actions, responsables et échéances",
                "`/reunion action:ajouter-action description:Écrire le README responsable:@Bob echeance:05/11` (participants). "
                "Échéance au format 2026-11-05, 05/11/2026 ou 05/11.",
            ),
            HelpSection(
                "Points et notes",
                "`/reunion action:ajouter-point texte:Choix du moteur audio` ajoute un point à la fin de l'ordre du jour, avant ou "
                "pendant la réunion (participants).",
            ),
        ),
    ),
    HelpPage(
        "terminer",
        "Terminer",
        "Clôture, compte rendu, publication et récupération",
        "",
        (
            HelpSection(
                "Terminer la réunion",
                "Bouton **Terminer** ou `/reunion action:terminer`, puis **Confirmer** (2 minutes). Responsable ou "
                "administrateur. Pour abandonner une réunion : `/reunion action:annuler` (son historique est conservé).",
            ),
            HelpSection("L'étape en cours", "Elle est marquée traitée ; les étapes non abordées apparaissent « non traitée » dans le compte rendu."),
            HelpSection(
                "Le compte rendu",
                "Il est figé à la clôture (il ne change plus) puis publié dans le salon des comptes rendus "
                "(à défaut celui des décisions, sinon le salon du panneau), en 10 messages au plus.",
            ),
            HelpSection(
                "Consulter",
                "Bouton **Compte rendu** du panneau ou `/reunion action:compte-rendu reunion:3`. Avant la clôture, c'est un "
                "aperçu provisoire.",
            ),
            HelpSection(
                "Récupérer un compte rendu supprimé",
                "`/reunion action:compte-rendu reunion:3 publier:True` (responsable ou administrateur) le republie, sans "
                "doublon s'il existe encore.",
            ),
        ),
    ),
    HelpPage(
        "permissions",
        "Permissions et dépannage",
        "Qui peut faire quoi, erreurs courantes",
        "",
        (
            HelpSection(
                "Qui peut faire quoi",
                "• **Tous les membres** : voir, lister, progression, compte rendu, rejoindre, quitter.\n"
                "• **Participants** : ajouter un point, une réserve, un désaccord, une action.\n"
                "• **Responsable ou administrateur** : démarrer, changer d'étape, décision officielle, inviter, "
                "terminer, annuler, déplacer le panneau, republier le compte rendu.\n"
                "Administrateur du bot : « Gérer le serveur » ou rôle `ADMIN_ROLE_NAME`.",
            ),
            HelpSection(
                "Messages d'erreur",
                "• « Accès refusé » : action réservée au responsable ou aux administrateurs.\n"
                "• « Rejoignez d'abord la réunion » : cliquez sur Rejoindre.\n"
                "• « Impossible de … : la réunion est prévue / terminée » : l'action n'est pas possible dans cet état "
                "(une décision demande une réunion démarrée).\n"
                "• « Plusieurs réunions possibles » : précisez l'option `reunion`.\n"
                "• « Trop de demandes » : 30 actions par minute au plus, patientez quelques secondes.",
            ),
        ),
    ),
)
