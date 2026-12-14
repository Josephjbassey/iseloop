"""Render the chat reply. Nebius latency is included only after a real call."""

from __future__ import annotations

from iseloop.nebius_client import format_badge
from iseloop.pipeline import Outcome


def render(outcome: Outcome) -> str:
    if outcome.kind == "help":
        return HELP_TEXT
    if outcome.kind == "error":
        return (
            "Iseloop could not finish that search.\n"
            f"{outcome.error or 'Try again in a moment.'}\n"
            "Example: Django, React, 1 year, Lagos\n"
        )
    if outcome.kind == "empty" or not outcome.jobs:
        lines = [
            "Iseloop did not find a paid tech role that fits that profile in the current public feeds.",
            "Try a broader skill list, for example: Django, React, 1 year, Lagos",
        ]
        lines.extend(_proof_lines(outcome))
        return "\n".join(line for line in lines if line)

    profile = outcome.profile or {}
    skills = ", ".join(profile.get("skills") or []) or "your skills"
    years = profile.get("years")
    year_bit = f"{years} year" if years == 1 else (f"{years} years" if years is not None else "experience not specified")
    place = profile.get("location") or "location not specified"
    lines = [
        f"Iseloop. Paid roles for a {profile.get('level') or 'junior'} developer "
        f"({skills}, {year_bit}, {place}).",
        "",
    ]
    for index, job in enumerate(outcome.jobs, start=1):
        reason = ""
        if index - 1 < len(outcome.reasons):
            reason = outcome.reasons[index - 1]
        if not reason:
            reason = template_reason(profile, job)
        company = job.get("company") or "the company"
        where = job.get("location") or ("Remote" if job.get("remote") else "")
        place_bit = f" ({where})" if where else ""
        lines.append(
            f"{index}. {job.get('title')} at {company}{place_bit}. Fit {job.get('score')}/100."
        )
        lines.append(reason)
        lines.append(str(job.get("url") or ""))
        lines.append(f"Source: {job.get('source')}")
        lines.append("")
    pitch = outcome.pitch or template_pitch(profile, outcome.jobs[0])
    lines.append("Pitch for the best match, ready to send:")
    lines.append(pitch)
    lines.append("")
    lines.extend(_proof_lines(outcome))
    return "\n".join(lines).strip() + "\n"


def template_reason(profile: dict, job: dict) -> str:
    hits = (job.get("reason_facts") or {}).get("skill_hits") or []
    if not hits:
        blob_skills = ", ".join(profile.get("skills") or []) or "general software work"
        overlap = blob_skills
    else:
        overlap = ", ".join(hits)
    where = "remote" if job.get("remote") else (job.get("location") or "onsite")
    senior = (job.get("reason_facts") or {}).get("senior")
    level = "marked senior" if senior else "open to earlier-career applicants"
    return f"Overlaps {overlap}, is {where}, and is {level}."


def template_pitch(profile: dict, job: dict) -> str:
    skills = _english_list(profile.get("skills") or []) or "software development"
    years = profile.get("years")
    if years is None:
        experience = "building software"
    elif years == 1:
        experience = "1 year of experience"
    else:
        experience = f"{years} years of experience"
    place = profile.get("location") or "Nigeria"
    company = job.get("company") or "your team"
    title = job.get("title") or "this role"
    return (
        f"Hello {company} team, I am a junior developer in {place} with {experience} "
        f"in {skills}. I am applying for {title}. I can contribute to the stack in the "
        f"posting and I am ready to start. Thank you for reading."
    )


def _english_list(items: list) -> str:
    values = [str(item) for item in items if str(item).strip()]
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return f"{values[0]} and {values[1]}"
    return ", ".join(values[:-1]) + f", and {values[-1]}"


def _proof_lines(outcome: Outcome) -> list[str]:
    lines: list[str] = []
    meta = outcome.match_meta or {}
    fetched = meta.get("fetched")
    skipped = meta.get("skipped_unpaid")
    if fetched is not None:
        skipped_n = int(skipped or 0)
        skipped_word = "listing" if skipped_n == 1 else "listings"
        lines.append(f"Checked {fetched} listings. Skipped {skipped_n} unpaid {skipped_word}.")
    counts = meta.get("counts") or {}
    if counts:
        named = ", ".join(f"{name} {count}" for name, count in counts.items())
        lines.append(f"Feeds: {named}.")
    errors = meta.get("errors") or []
    if errors:
        lines.append("Feed notes: " + "; ".join(str(item) for item in errors) + ".")
    if outcome.pitch_source == "template" and outcome.calls:
        lines.append("Pitch used the offline template after Nebius did not return one.")
    elif outcome.pitch_source == "template":
        lines.append("Pitch and reasons used the offline template because Nebius was not called.")
    badge = format_badge(outcome.calls)
    if badge:
        lines.append(badge.strip())
    runner = meta.get("runner")
    if runner == "luxor" and meta.get("sandbox_id"):
        mode = meta.get("network_mode") or "unspecified"
        reason = meta.get("network_restriction_reason") or ""
        extra = f", restriction {reason}" if reason and reason not in {"", "UNSPECIFIED"} else ""
        lines.append(
            f"Luxor sandbox {meta['sandbox_id']} ran job fetch and fit scoring in "
            f"{meta.get('sandbox_seconds')}s (network_mode={mode}{extra})."
        )
    elif runner == "local":
        lines.append(
            f"Local fallback scored listings in {meta.get('sandbox_seconds')}s. "
            "Set LUXOR_API_KEY and leave ISELOOP_LOCAL_FALLBACK unset to run this "
            "inside a Luxor Sandbox."
        )
    return lines


HELP_TEXT = (
    "Iseloop finds paid tech jobs for junior developers, scores the fit, and writes "
    "one pitch for the best match.\n"
    "Send skills, experience, and city. Example: Django, React, 1 year, Lagos"
)

TIMEOUT_TEXT = (
    "Iseloop could not finish the live search within the time limit. "
    "Send skills, years, and city again. Example: Django, React, 1 year, Lagos"
)
