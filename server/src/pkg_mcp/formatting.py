"""Render a ContextGraph as compact Markdown an LLM can read in one pass."""

from __future__ import annotations

from datetime import UTC, datetime, tzinfo

from pkg_mcp.repository import ContextGraph, Profile
from pkg_mcp.schema import NoteRef, RelationRef

# Long notes (a verbatim cover letter can be 5,000 chars) are cut to this in
# get_context so one lookup does not cost thousands of tokens; get_note has the rest.
NOTE_PREVIEW_CHARS = 300

# get_profile is loaded into every session, so each value is cut short and only
# these keys of the user's own Person node are shown. Anything else on it (address,
# birth date, ...) stays reachable through get_context but never leaks into a digest.
PROFILE_VALUE_CHARS = 120
PROFILE_PERSON_KEYS = (
    "summary",
    "role",
    "primaryStack",
    "jobTargets",
    "department",
    "expectedGraduation",
    "githubHandle",
)


def local_time(timestamp: str | None, tz: tzinfo, fmt: str = "%Y-%m-%d %H:%M %Z") -> str:
    """Show a stored UTC timestamp in the user's time zone."""
    if not timestamp:
        return "?"
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError:
        return timestamp
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(tz).strftime(fmt)


def _fmt_note(note: NoteRef, center_label: str, tz: tzinfo, full: bool) -> str:
    others = [a for a in note.about if a != center_label]
    also = f" (also about {', '.join(others)})" if others else ""
    body = note.content
    if not full and len(body) > NOTE_PREVIEW_CHARS:
        body = (
            f"{body[:NOTE_PREVIEW_CHARS].rstrip()}… [{len(note.content)} chars, "
            "get_note for the full text]"
        )
    day = local_time(note.created_at, tz, "%Y-%m-%d")
    return f"- {day} [{note.source}] {body}{also} (note {note.id})"


def _fmt_value(value: object) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def _fmt_relation(rel: RelationRef, center_label: str) -> str:
    def side(label: str) -> str:
        return "**this**" if label == center_label else label

    props = ""
    if rel.properties:
        props = " {" + ", ".join(f"{k}: {_fmt_value(v)}" for k, v in rel.properties.items()) + "}"
    period = ""
    if rel.valid_to is not None:
        period = f" ({rel.valid_from or '?'} ~ {rel.valid_to}, ended)"
    elif rel.valid_from is not None:
        period = f" (since {rel.valid_from})"
    inferred = " [inferred]" if rel.provenance == "inferred" else ""
    return (
        f"- {side(rel.from_entity)} -{rel.type.value}{props}-> {side(rel.to_entity)}"
        f"{period}{inferred}"
    )


def render_context(graph: ContextGraph, tz: tzinfo = UTC, full_notes: bool = False) -> str:
    c = graph.center
    center_label = f"{c.type.value}:{c.name}"
    lines = [f"# {c.type.value}: {c.name}"]
    if c.aliases:
        lines.append(f"aliases: {', '.join(c.aliases)}")
    for key, value in sorted(c.properties.items()):
        lines.append(f"- {key}: {_fmt_value(value)}")
    if c.provenance == "inferred":
        lines.append("- (inferred by an assistant, not stated by the user)")
    lines.append(
        f"_created {local_time(c.created_at, tz)}, updated {local_time(c.updated_at, tz)}_"
    )

    direct = [e.relation for e in graph.edges if e.touches_center]
    indirect = [e.relation for e in graph.edges if not e.touches_center]
    lines += ["", f"## Relations ({len(direct)})"]
    lines += [_fmt_relation(r, center_label) for r in direct] or ["- none"]
    if indirect:
        lines += ["", f"## 2-hop relations ({len(indirect)})"]
        lines += [_fmt_relation(r, center_label) for r in indirect]
    if graph.truncated:
        lines.append("- … more relations omitted; ask about a neighbor directly.")

    total = max(graph.note_total, len(graph.notes))
    if graph.notes:
        shown = f"{len(graph.notes)} of {total}" if total > len(graph.notes) else f"{total}"
        lines += ["", f"## Notes ({shown}, newest first)"]
        lines += [_fmt_note(n, center_label, tz, full_notes) for n in graph.notes]
        if total > len(graph.notes):
            lines.append(f"- … {total - len(graph.notes)} older note(s); raise note_limit.")
    elif total:
        lines += ["", f"## Notes ({total}, not loaded; raise note_limit to see them)"]

    if graph.revisions:
        lines += ["", "## Property history"]
        for rev in graph.revisions:
            changes = "; ".join(
                f"{k}: {_fmt_value(v['before'])} -> {_fmt_value(v['after'])}"
                for k, v in rev["changes"].items()
            )
            lines.append(f"- {local_time(rev['changed_at'], tz, '%Y-%m-%d')} {changes}")

    return "\n".join(lines)


def _short(value: object, limit: int = PROFILE_VALUE_CHARS) -> str:
    text = " ".join(_fmt_value(value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def render_profile(profile: Profile) -> str:
    """A digest of the user to read once at session start; details come from get_context."""
    lines = ["# User profile (personal-kg)"]
    me = profile.me
    if me is None:
        lines.append("- No Person with isSelf=true yet.")
    else:
        aka = f" (aka {', '.join(me.aliases[:3])})" if me.aliases else ""
        lines.append(f"**{me.name}**{aka}")
        for key in PROFILE_PERSON_KEYS:
            if me.properties.get(key) not in (None, "", []):
                lines.append(f"- {key}: {_short(me.properties[key])}")

    if profile.affiliations:
        lines += ["", "## Organizations"]
        for a in profile.affiliations:
            props = ", ".join(f"{k}: {_short(v, 40)}" for k, v in a.properties.items())
            since = f" since {a.valid_from}" if a.valid_from else ""
            lines.append(
                f"- {a.relation.value} {a.organization.name}"
                f"{f' {{{props}}}' if props else ''}{since}"
            )

    if profile.projects:
        shown = len(profile.projects)
        lines += ["", f"## Projects ({shown} most recently updated of {profile.project_total})"]
        for p in profile.projects:
            status = p.properties.get("status")
            head = f"- {p.name}" + (f" [{_short(status, 60)}]" if status else "")
            summary = p.properties.get("summary")
            lines.append(f"{head}: {_short(summary)}" if summary else head)

    if profile.technologies:
        lines += ["", "## Main technologies (projects using it)"]
        lines.append(
            "- "
            + ", ".join(
                f"{t.name} ({t.project_count})" if t.project_count else f"{t.name} (knows)"
                for t in profile.technologies
            )
        )

    if profile.goals:
        lines += ["", "## Goals"]
        for g in profile.goals:
            status = g.properties.get("status")
            lines.append(f"- {g.name}" + (f" [{_short(status, 40)}]" if status else ""))

    if profile.decisions:
        lines += ["", "## Recent decisions"]
        for d in profile.decisions:
            where = f" ({', '.join(d.projects)})" if d.projects else ""
            lines.append(f"- {d.decision.name}{where}")

    if profile.events:
        lines += ["", "## Upcoming events"]
        for e in profile.events:
            about = f" -> {', '.join(e.concerns)}" if e.concerns else ""
            lines.append(f"- {e.date} {e.name}{about}")

    lines += [
        "",
        f"_{profile.entity_total} entities, {profile.note_total} notes in total. This is a "
        "digest: call search / get_context for details, history and notes._",
    ]
    return "\n".join(lines)
