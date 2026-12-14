"""Turn a short chat message into a job-search profile without calling a model.

Nebius still parses the same message when NEBIUS_API_KEY is set. This parser
keeps the sandbox scoring path moving while that call is in flight, and it is
the offline path when no key is configured.
"""

from __future__ import annotations

import re

PLACES = {
    "lagos",
    "abuja",
    "port harcourt",
    "portharcourt",
    "ibadan",
    "kano",
    "enugu",
    "benin",
    "nigeria",
    "accra",
    "nairobi",
    "remote",
    "africa",
    "london",
    "berlin",
    "nuremberg",
    "worldwide",
}

YEAR_RE = re.compile(
    r"\b(\d+)\s*\+?\s*(?:years|year|yrs|yr|yoe)\b",
    re.IGNORECASE,
)
LEVEL_JUNIOR = re.compile(r"\b(junior|entry|graduate|new grad|intern)\b", re.I)
LEVEL_SENIOR = re.compile(r"\b(senior|staff|principal|lead)\b", re.I)


def parse_profile(text: str) -> dict:
    raw = (text or "").strip()
    years = None
    year_match = YEAR_RE.search(raw)
    if year_match:
        years = int(year_match.group(1))

    chunks = re.split(r",|\band\b|;", raw)
    skills: list[str] = []
    location = ""
    for chunk in chunks:
        piece = chunk.strip(" .")
        if not piece:
            continue
        if YEAR_RE.search(piece):
            continue
        lowered = piece.lower()
        if lowered in PLACES or any(lowered.endswith(" " + place) for place in PLACES):
            location = piece
            continue
        in_place = re.match(r"^(?:in|based in|from)\s+(.+)$", piece, re.I)
        if in_place:
            location = in_place.group(1).strip()
            continue
        skill = re.sub(r"^(?:i know|skills?:?|with)\s+", "", piece, flags=re.I).strip()
        if skill and not skill.isdigit():
            skills.append(skill)

    if years is not None and years <= 2:
        level = "junior"
    elif years is not None and years <= 4:
        level = "mid"
    elif years is not None:
        level = "senior"
    else:
        level = "junior"
    if LEVEL_SENIOR.search(raw) and not LEVEL_JUNIOR.search(raw):
        level = "senior"
    elif LEVEL_JUNIOR.search(raw):
        level = "junior"

    return {
        "skills": _unique(skills),
        "years": years,
        "location": location,
        "level": level,
        "raw": raw,
    }


def normalize_profile(data: dict, fallback: dict) -> dict:
    """Keep a model-parsed profile only where it actually has fields."""
    skills = data.get("skills") if isinstance(data, dict) else None
    if not isinstance(skills, list) or not [s for s in skills if str(s).strip()]:
        skills = fallback.get("skills") or []
    clean_skills = _unique([str(s).strip() for s in skills if str(s).strip()])
    years = data.get("years") if isinstance(data, dict) else None
    if isinstance(years, str) and years.isdigit():
        years = int(years)
    if not isinstance(years, int):
        years = fallback.get("years")
    location = ""
    if isinstance(data, dict) and isinstance(data.get("location"), str):
        location = data["location"].strip()
    if not location:
        location = fallback.get("location") or ""
    level = ""
    if isinstance(data, dict) and data.get("level") in {"junior", "mid", "senior"}:
        level = data["level"]
    if not level:
        level = fallback.get("level") or "junior"
    return {
        "skills": clean_skills,
        "years": years,
        "location": location,
        "level": level,
        "raw": fallback.get("raw") or "",
    }


def profiles_differ(left: dict, right: dict) -> bool:
    def skills(profile: dict) -> list[str]:
        return [str(s).lower() for s in profile.get("skills") or []]

    return (
        skills(left) != skills(right)
        or (left.get("level") or "") != (right.get("level") or "")
        or (left.get("location") or "").lower() != (right.get("location") or "").lower()
    )


TECH_HINT = re.compile(
    r"\b(python|django|react|javascript|typescript|node|java|golang|rust|php|laravel|"
    r"vue|angular|sql|aws|flutter|kotlin|android|ios|next\.?js|developer|engineer)\b",
    re.I,
)


def has_search_signal(profile: dict) -> bool:
    if profile.get("years") is not None:
        return True
    blob = " ".join(str(skill) for skill in profile.get("skills") or [])
    return bool(TECH_HINT.search(blob))


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out
