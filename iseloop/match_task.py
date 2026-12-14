"""Fetch public job posts and score them.

This file uses only the Python standard library so a Luxor Sandbox can run it
with the guest's python3. No API keys belong in this process.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

USER_AGENT = "Iseloop/0.1 (Merry Shipmas job matcher; +https://github.com/Josephjbassey/iseloop)"
TOP_N = 3
FETCH_BUDGET_SECONDS = 7

REMOTIVE_URL = "https://remotive.com/api/remote-jobs?category=software-dev"
REMOTEOK_URL = "https://remoteok.com/api"
ARBEITNOW_URL = "https://www.arbeitnow.com/api/job-board-api?page=1"

TECH_RE = re.compile(
    r"\b(python|django|react|javascript|typescript|node|java|golang|rust|"
    r"php|laravel|vue|angular|sql|aws|devops|frontend|backend|full[\s-]?stack|"
    r"software|engineer|developer|mobile|flutter|kotlin|android|ios|next\.?js)\b",
    re.I,
)
NON_TECH_TITLE_RE = re.compile(
    r"\b(partnerships|sales|marketing|recruiter|recruiting|account executive|"
    r"customer success|customer service|support|copywriter)\b",
    re.I,
)
UNPAID_RE = re.compile(
    r"\bunpaid\b|\bvolunteer\b|\bno pay\b|\bwithout pay\b|\bequity only\b",
    re.I,
)
INTERN_RE = re.compile(r"\bintern(ship)?\b|\bpraktikum\b", re.I)
SENIOR_RE = re.compile(
    r"\b(senior|staff|principal|lead|head of|director)\b|\b([5-9]|\d{2})\+\s*years\b",
    re.I,
)
JUNIOR_RE = re.compile(
    r"\b(junior|entry|graduate|associate|early career|new grad|intern)\b|\b[0-2]\s*[-–]\s*[0-3]\s*years\b",
    re.I,
)
NIGERIA_RE = re.compile(r"\b(nigeria|lagos|abuja|ibadan|port harcourt)\b", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def run_match(
    profile: dict,
    *,
    cache_path: str | None = None,
    ttl_seconds: int = 600,
    fixture: str | None = None,
    score_only: bool = False,
) -> dict:
    started = time.perf_counter()
    fixture = fixture if fixture is not None else os.environ.get("ISELOOP_JOB_FIXTURE") or None
    cache_path = cache_path or os.environ.get("ISELOOP_CACHE") or ""
    ttl_seconds = int(os.environ.get("JOB_CACHE_TTL_SECONDS") or ttl_seconds)

    cached = False
    fetch_ms = 0
    errors: list[str] = []
    counts: dict[str, int] = {}
    if fixture:
        jobs = _load_fixture(fixture)
        counts = {"fixture": len(jobs)}
    else:
        pool = None
        if score_only and cache_path:
            pool = _read_cache(cache_path, ttl_seconds)
            cached = pool is not None
        if pool is None:
            fetch_started = time.perf_counter()
            jobs, counts, errors = fetch_jobs()
            fetch_ms = int((time.perf_counter() - fetch_started) * 1000)
            if cache_path and jobs:
                _write_cache(cache_path, jobs)
        else:
            jobs = pool

    score_started = time.perf_counter()
    ranked, skipped_unpaid = score_jobs(profile, jobs)
    score_ms = int((time.perf_counter() - score_started) * 1000)
    return {
        "jobs": ranked[:TOP_N],
        "fetched": len(jobs),
        "considered": len(ranked),
        "skipped_unpaid": skipped_unpaid,
        "counts": counts,
        "errors": errors,
        "cached": cached,
        "fetch_ms": fetch_ms,
        "score_ms": score_ms,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def fetch_jobs() -> tuple[list[dict], dict[str, int], list[str]]:
    sources = {
        "remotive": (_fetch_remotive, REMOTIVE_URL),
        "remoteok": (_fetch_remoteok, REMOTEOK_URL),
        "arbeitnow": (_fetch_arbeitnow, ARBEITNOW_URL),
    }
    jobs: list[dict] = []
    counts: dict[str, int] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fn): name for name, (fn, _url) in sources.items()}
        done, pending = wait(futures, timeout=FETCH_BUDGET_SECONDS)
        for future in pending:
            name = futures[future]
            future.cancel()
            errors.append(f"{name}: timed out after {FETCH_BUDGET_SECONDS}s")
        for future in done:
            name = futures[future]
            try:
                batch = future.result()
            except Exception as exc:  # noqa: BLE001 - one feed must not sink the others
                errors.append(f"{name}: {type(exc).__name__}")
                continue
            counts[name] = len(batch)
            jobs.extend(batch)
    return _dedupe(jobs), counts, errors


def score_jobs(profile: dict, jobs: list[dict]) -> tuple[list[dict], int]:
    skills = [str(s).lower() for s in profile.get("skills") or []]
    skipped = 0
    ranked: list[dict] = []
    for job in jobs:
        if not job.get("paid", True):
            skipped += 1
            continue
        if not job.get("url") or not job.get("title"):
            continue
        headline = _headline(job)
        title = str(job.get("title") or "")
        if NON_TECH_TITLE_RE.search(title) and not TECH_RE.search(title):
            continue
        skill_in_headline = any(_has_skill(headline, skill) for skill in skills)
        if skills and not skill_in_headline and not TECH_RE.search(headline):
            continue
        if not skills and not TECH_RE.search(headline):
            continue
        scored = dict(job)
        hits = _skill_hits(skills, job)
        scored["score"] = _score(profile, job, headline, hits)
        scored["reason_facts"] = {
            "skill_hits": hits["title"] + hits["tags"] + hits["body"],
            "senior": bool(SENIOR_RE.search(headline)),
            "junior": bool(JUNIOR_RE.search(headline)),
        }
        ranked.append(scored)
    ranked.sort(key=lambda item: (-int(item["score"]), item["title"].lower()))
    return ranked, skipped


def _score(profile: dict, job: dict, headline: str, hits: dict[str, list[str]]) -> int:
    skills = [str(s).lower() for s in profile.get("skills") or []]
    if skills:
        skill_score = min(55, 30 * len(hits["title"]) + 18 * len(hits["tags"]) + 6 * len(hits["body"]))
    else:
        skill_score = 15

    senior = bool(SENIOR_RE.search(headline))
    junior = bool(JUNIOR_RE.search(headline))
    level = profile.get("level") or "junior"
    if level == "junior":
        if junior and not senior:
            level_score = 20
        elif senior and not junior:
            level_score = 0
        else:
            level_score = 10
    elif level == "senior":
        level_score = 20 if senior else 8
    else:
        level_score = 12

    location = (job.get("location") or "").lower()
    user_location = (profile.get("location") or "").lower()
    description = str(job.get("description") or "")[:500]
    nigeria = bool(NIGERIA_RE.search(location) or NIGERIA_RE.search(description))
    remote = bool(job.get("remote")) or any(
        word in location for word in ("remote", "worldwide", "anywhere", "global")
    )
    if user_location and user_location in location:
        loc_score = 15
    elif nigeria:
        loc_score = 15
    elif remote:
        loc_score = 12
    else:
        loc_score = 3
    paid_score = 10 if job.get("paid", True) else 0
    return max(0, min(100, skill_score + level_score + loc_score + paid_score))


def _fetch_remotive() -> list[dict]:
    payload = _get_json(REMOTIVE_URL)
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        return []
    out = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        title = str(job.get("title") or "").strip()
        description = _plain(job.get("description") or "")
        salary = str(job.get("salary") or "")
        location = str(job.get("candidate_required_location") or "")
        out.append(
            _job(
                source="Remotive",
                job_id=job.get("id"),
                title=title,
                company=str(job.get("company_name") or "").strip(),
                url=str(job.get("url") or ""),
                location=location,
                remote=True,
                tags=_tags(job.get("tags")),
                description=description,
                paid=_is_paid(title, description, str(job.get("job_type") or ""), salary),
            )
        )
    return out


def _fetch_remoteok() -> list[dict]:
    payload = _get_json(REMOTEOK_URL)
    if not isinstance(payload, list):
        return []
    out = []
    for job in payload:
        if not isinstance(job, dict) or not job.get("position"):
            continue
        title = str(job.get("position") or "").strip()
        description = _plain(job.get("description") or "")
        salary_max = job.get("salary_max") or 0
        salary_min = job.get("salary_min") or 0
        try:
            salary_value = max(int(salary_min), int(salary_max))
        except (TypeError, ValueError):
            salary_value = 0
        out.append(
            _job(
                source="Remote OK",
                job_id=job.get("id"),
                title=title,
                company=str(job.get("company") or "").strip(),
                url=str(job.get("url") or job.get("apply_url") or ""),
                location=str(job.get("location") or "Remote"),
                remote=True,
                tags=_tags(job.get("tags")),
                description=description,
                paid=_is_paid(title, description, " ".join(_tags(job.get("tags"))), salary_value),
            )
        )
    return out


def _fetch_arbeitnow() -> list[dict]:
    payload = _get_json(ARBEITNOW_URL)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for job in rows:
        if not isinstance(job, dict):
            continue
        location = str(job.get("location") or "")
        remote = bool(job.get("remote"))
        blob = f"{location} {job.get('title') or ''}"
        if not remote and not NIGERIA_RE.search(blob):
            continue
        title = str(job.get("title") or "").strip()
        description = _plain(job.get("description") or "")
        types = " ".join(str(item) for item in (job.get("job_types") or []))
        out.append(
            _job(
                source="Arbeitnow",
                job_id=job.get("slug"),
                title=title,
                company=str(job.get("company_name") or "").strip(),
                url=str(job.get("url") or ""),
                location=location or ("Remote" if remote else ""),
                remote=remote,
                tags=_tags(job.get("tags")),
                description=description,
                paid=_is_paid(title, description, types, ""),
            )
        )
    return out


def _job(
    *,
    source: str,
    job_id: object,
    title: str,
    company: str,
    url: str,
    location: str,
    remote: bool,
    tags: list[str],
    description: str,
    paid: bool,
) -> dict:
    return {
        "id": str(job_id or ""),
        "source": source,
        "title": title,
        "company": company,
        "url": url,
        "location": location.strip(),
        "remote": remote,
        "tags": tags[:12],
        "description": description[:1500],
        "paid": paid,
    }


def _is_paid(title: str, description: str, job_type: str, salary: object) -> bool:
    blob = f"{title} {job_type} {description[:500]}"
    if UNPAID_RE.search(blob):
        return False
    has_salary = False
    if isinstance(salary, (int, float)) and salary > 0:
        has_salary = True
    elif isinstance(salary, str) and re.search(r"\d", salary) and "unpaid" not in salary.lower():
        has_salary = True
    if INTERN_RE.search(blob) and not has_salary:
        return False
    return True


def _get_json(url: str) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=6) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _plain(value: object) -> str:
    text = TAG_RE.sub(" ", str(value or ""))
    text = (
        text.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&nbsp;", " ")
        .replace("&#39;", "'")
        .replace("&quot;", '"')
    )
    return re.sub(r"\s+", " ", text).strip()


def _tags(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _headline(job: dict) -> str:
    tags = " ".join(job.get("tags") or [])
    return f"{job.get('title', '')} {tags}".lower()


def _has_skill(text: str, skill: str) -> bool:
    return re.search(rf"\b{re.escape(skill)}\b", text, re.I) is not None


def _skill_hits(skills: list[str], job: dict) -> dict[str, list[str]]:
    title = str(job.get("title") or "").lower()
    tags = " ".join(job.get("tags") or []).lower()
    body = str(job.get("description") or "").lower()
    title_hits = [skill for skill in skills if _has_skill(title, skill)]
    tag_hits = [skill for skill in skills if _has_skill(tags, skill) and skill not in title_hits]
    body_hits = [
        skill
        for skill in skills
        if _has_skill(body, skill) and skill not in title_hits and skill not in tag_hits
    ]
    return {"title": title_hits, "tags": tag_hits, "body": body_hits}


def _dedupe(jobs: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for job in jobs:
        key = (job.get("url") or "").strip().lower() or f"{job.get('title')}|{job.get('company')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(job)
    return out


def _load_fixture(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    jobs = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(jobs, list):
        raise ValueError("fixture must be a list of jobs or an object with a jobs list")
    return [job for job in jobs if isinstance(job, dict)]


def _read_cache(path: str, ttl_seconds: int) -> list[dict] | None:
    file = Path(path)
    if not file.is_file():
        return None
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
        saved = float(payload.get("saved_at") or 0)
    except (OSError, ValueError, TypeError):
        return None
    if time.time() - saved > ttl_seconds:
        return None
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        return None
    return jobs


def _write_cache(path: str, jobs: list[dict]) -> None:
    file = Path(path)
    if file.parent and str(file.parent) not in {"", "."}:
        file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps({"saved_at": time.time(), "jobs": jobs}),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m iseloop.match_task profile.json [--score-only]", file=sys.stderr)
        return 2
    profile = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    result = run_match(profile, score_only="--score-only" in args)
    print("ISELOOP_JSON_START")
    print(json.dumps(result))
    print("ISELOOP_JSON_END")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
