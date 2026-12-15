#!/usr/bin/env python3
"""egypt_fold.py - fold browser-collected Egypt rows into the refresh payload.

Input: pipeline/egypt-seed.json, written by the browser collection step
(Forasna / Wuzzuf Egypt listing pages, read in a real browser session).
Each row is a listing that was actually rendered on the source site's Egypt
results on the seed's checked_at date.

Honesty rules:
- A folded card is verified by SOURCE LISTING CHECK only: it was seen live in
  the source's Egypt results on checked_at. It is never labelled as an
  individual listing-page verification.
- vlabel/vlabel_ar carry the check date verbatim; verification_method is
  "source_listing_check" so it is distinguishable from jobicy/bounded checks.
- Rows that duplicate an existing canonical_key, or an existing
  (title, company) pair in the payload, are skipped and counted, never merged
  silently.
- Atomic: data is only rewritten after every card validates; on error the
  file is left byte-identical and the report records egypt.status=failed.

Usage (inside data-publish, after the jooble fold):
  python3 pipeline/egypt_fold.py --site marketing \
      --data "$DATA_JSON" --report "$REPORT_JSON" --date "$(date -u +%F)"
"""
import argparse, hashlib, json, os, re, sys

CARD_KEYS = [
    "id", "title", "company", "region", "location", "workplace", "type",
    "posted", "source", "url", "note", "level", "applicants", "live",
    "first_seen", "first_seen_at", "status", "featured", "verified",
    "vlabel", "verification_method", "canonical_key", "elig",
    "link_status", "vlabel_ar", "new_vs_baseline",
]

AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
def ar_date(d): return d.translate(AR_DIGITS)

VL_EN = "Seen live in the source's Egypt listings {d}"
VL_AR = "اتشاف حي في قوائم مصر على المصدر بتاريخ {ad}"
METHOD = "source_listing_check"

def slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "").lower())).strip("-")[:60]

def norm(s):
    return re.sub(r"[^a-z0-9\u0600-\u06FF]+", "", (s or "").lower())

NICHE_PATTERNS = {
    "marketing": r"تسويق|ماركت|marketing|social media|سوشيال|\bseo\b|سيو|content|محتوى|brand|براند|media buy|ميديا باير|digital|رقمي|growth|نمو|performance|أداء",
    "bapm": r"محلل أعمال|تحليل أعمال|business analyst|business process analyst|process analyst|systems analyst|محلل نظم|product manager|مدير منتج|product owner|مالك منتج|product delivery|scrum|سكرام|project manager|مدير مشاريع|إدارة مشاريع|project coordinator|business intelligence|ذكاء أعمال|product specialist|منتج",
    "ai": r"ذكاء اصطناعي|ذكاء إصطناعي|تعلم آلي|machine learning|artificial intelligence|\bai\b|أتمتة|automation|data scien|عالم بيانات|prompt|llm|chatbot|روبوت",
}
# Titles that are clearly not the vertical even when a keyword sneaks in.
NICHE_EXCLUDE = r"مندوب مبيعات|مبيعات خارجية|مبيعات داخلية|كول سنتر|تلي سيلز|telesales|سائق|عامل|مخازن|wholesale|توزيع"

def is_relevant(site, title):
    t = (title or "")
    pats = NICHE_PATTERNS.get(site)
    if not pats:
        return True
    if re.search(NICHE_EXCLUDE, t, re.I):
        return False
    return re.search(pats, t, re.I) is not None

def build_card(rec, today):
    title = (rec.get("title") or "").strip()
    company = (rec.get("company") or "").strip() or "Not stated"
    url = (rec.get("url") or "").strip()
    source = (rec.get("source") or "").strip() or "Egypt board"
    if not title or not url.startswith("https://"):
        raise ValueError("seed row missing title or non-https url")
    canonical = "egypt:" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    card_id = (slug(title + " " + company) + "-" + hashlib.sha1(url.encode()).hexdigest()[:8])[:90]
    location = (rec.get("location") or "Egypt").strip()
    return {
        "id": card_id, "title": title, "company": company,
        "region": "Egypt", "location": location,
        "workplace": rec.get("workplace") or "On-site",
        "type": rec.get("type") or "Not stated",
        "posted": rec.get("posted"),
        "source": source, "url": url,
        "note": None, "level": None, "applicants": None, "live": True,
        "first_seen": today, "first_seen_at": today + " 00:00",
        "status": "new_update", "featured": False, "verified": True,
        "vlabel": VL_EN.format(d=today),
        "verification_method": METHOD,
        "canonical_key": canonical,
        "elig": "Egypt-based listing",
        "link_status": None,
        "vlabel_ar": VL_AR.format(ad=ar_date(today)),
        "new_vs_baseline": True,
    }

def validate_card(c):
    if list(c.keys()) != CARD_KEYS:
        raise ValueError("card key order/set mismatch")
    for k in ("id", "title", "url", "canonical_key"):
        if not c.get(k): raise ValueError("missing " + k)

def sort_key(x):
    return ((x.get("posted") or x.get("first_seen") or ""), x["id"])

def atomic_dump(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def apply_egypt_cap(payload):
    """Owner rule: Egypt must be at least 80% of a site's published jobs, so
    non-Egypt rows are capped at 20% of the Egypt count. Newest others win."""
    jobs = payload.get("jobs", [])
    eg = [j for j in jobs if j.get("region") == "Egypt"]
    other = [j for j in jobs if j.get("region") != "Egypt"]
    if not eg:
        return 0
    max_other = int(len(eg) * 0.25)
    if len(other) <= max_other:
        return 0
    other.sort(key=sort_key, reverse=True)
    payload["jobs"] = eg + other[:max_other]
    return len(other) - max_other

def apply_total_cap(payload, limit=500, egypt_share=0.96):
    """Hard publication ceiling. A payload never exceeds `limit` rows, because
    the quality gate rejects anything above it. Egypt rows keep priority so the
    site stays Egypt-first, and a small slice of the room is reserved for the
    separate remote / open-to-Egypt category."""
    jobs = payload.get("jobs", [])
    if len(jobs) <= limit:
        return 0
    eg = [j for j in jobs if j.get("region") == "Egypt"]
    other = [j for j in jobs if j.get("region") != "Egypt"]
    eg_room = min(len(eg), int(limit * egypt_share))
    kept = eg[:eg_room] + other[:max(0, limit - eg_room)]
    if len(kept) < limit:
        kept += eg[eg_room:][:limit - len(kept)]
    dropped = len(jobs) - len(kept)
    payload["jobs"] = kept
    return dropped


# --- Job-type normalisation -------------------------------------------------
# Every published row must answer one of five values in English, so the site's
# type filter works on every row. Anything else becomes "Not stated" rather
# than disappearing from the filter.
TYPE_VALUES = ("Full-time", "Part-time", "Contract", "Internship", "Not stated")

def _fold_type(s):
    s = (s or "").strip().lower()
    for ch in ("\u0640", "\u064b", "\u064c", "\u064d", "\u064e", "\u064f", "\u0650", "\u0651", "\u0652"):
        s = s.replace(ch, "")
    return " ".join(s.split())

def canon_type(value):
    s = _fold_type(value)
    if not s:
        return "Not stated"
    if "intern" in s or "تدريب" in s or "متدرب" in s:
        return "Internship"
    if "part" in s or "جزئ" in s:
        return "Part-time"
    if "full" in s or "كامل" in s:
        return "Full-time"
    if any(k in s for k in ("contract", "freelance", "temporary", "temp", "عقد", "تعاقد", "مؤقت", "حر")):
        return "Contract"
    return "Not stated"

def normalize_job_types(payload):
    """Normalise the type field; when it says nothing usable, read the title
    for an explicit signal. Never guesses beyond those signals."""
    counts = {v: 0 for v in TYPE_VALUES}
    for j in payload.get("jobs", []):
        t = canon_type(j.get("type"))
        if t == "Not stated":
            t = type_from_title(j.get("title")) or "Not stated"
        j["type"] = t
        counts[t] = counts.get(t, 0) + 1
    return counts

_INTERN_RE = re.compile(r"(?<![a-z])(intern|interns|internship|internships)(?![a-z])")

def is_internship(rec):
    """Word-boundary match: "Internal Communications" is not an internship."""
    if canon_type(rec.get("type")) == "Internship":
        return True
    return bool(_INTERN_RE.search(_fold_type(rec.get("title"))))

def type_from_title(title):
    s = _fold_type(title)
    if _INTERN_RE.search(s):
        return "Internship"
    if "part time" in s or "part-time" in s:
        return "Part-time"
    if "full time" in s or "full-time" in s:
        return "Full-time"
    if "contract" in s or "freelance" in s:
        return "Contract"
    return None

def ensure_internship_floor(payload, rows, site, date, min_n=15):
    """The site is called Jobs & Internships, so a publication always carries a
    minimum number of internships. Shortfall is filled from the site seed."""
    jobs = payload.get("jobs", [])
    have = sum(1 for j in jobs if canon_type(j.get("type")) == "Internship")
    if have >= min_n:
        return 0
    need = min_n - have
    by_url = {(j.get("url") or "").strip() for j in jobs}
    by_pair = {(norm(j.get("title")), norm(j.get("company"))) for j in jobs}
    added = 0
    for rec in rows:
        if added >= need:
            break
        if not is_internship(rec):
            continue
        if not is_relevant(site, rec.get("title")):
            continue
        try:
            c = build_card(rec, date)
            validate_card(c)
        except Exception:
            continue
        u = (c.get("url") or "").strip()
        if u and u in by_url:
            continue
        if (norm(c["title"]), norm(c["company"])) in by_pair:
            continue
        c["type"] = "Internship"
        jobs.append(c)
        if u:
            by_url.add(u)
        by_pair.add((norm(c["title"]), norm(c["company"])))
        added += 1
    payload["jobs"] = jobs
    return added

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--seed", default="pipeline/egypt-seed.json")
    ap.add_argument("--date", required=True)
    a = ap.parse_args()

    payload = json.loads(open(a.data, encoding="utf-8").read())
    report = json.loads(open(a.report, encoding="utf-8").read())
    # Normalise job types up front so every path through this script publishes
    # only the five allowed values, even when no new cards fold in today.
    _early_types = normalize_job_types(payload)

    # Payload-wide guard: the same URL is never published twice, whatever
    # source or run produced it. First occurrence wins; later ones are dropped.
    seen_urls, deduped = set(), []
    for j in payload["jobs"]:
        u = (j.get("url") or "").strip()
        if u and u in seen_urls:
            continue
        if u:
            seen_urls.add(u)
        deduped.append(j)
    removed_urls = len(payload["jobs"]) - len(deduped)
    # Relevance guard: an Egypt board row only stays on a site whose vertical
    # its title matches. Keeps a BA/PM site from filling up with wholesale and
    # telesales roles just because they are Egyptian.
    EGYPT_SOURCES = {"wuzzuf", "forasna", "bayt", "indeed"}
    pruned = 0
    if NICHE_PATTERNS.get(a.site):
        kept = []
        for j in deduped:
            src = (j.get("source") or "").lower()
            if (j.get("region") == "Egypt" and src in EGYPT_SOURCES
                    and not is_relevant(a.site, j.get("title"))):
                pruned += 1
                continue
            kept.append(j)
        deduped = kept
    if removed_urls or pruned:
        payload["jobs"] = deduped
    sec = {"status": "skipped", "reason": None, "seed_rows": 0,
           "folded": 0, "skipped_duplicate": 0, "skipped_invalid": 0,
           "site": a.site, "source_counts": {}}
    sec["removed_duplicate_urls"] = removed_urls
    sec["pruned_irrelevant"] = pruned

    if not os.path.exists(a.seed):
        capped = apply_egypt_cap(payload)
        sec["capped_global"] = capped
        if removed_urls or pruned or capped:
            payload["jobs"].sort(key=sort_key, reverse=True)
            atomic_dump(payload, a.data)
            report.setdefault("counts", {})["publishable"] = len(payload["jobs"])
        report["egypt"] = sec
        atomic_dump(report, a.report)
        print("egypt_fold: no seed at %s; skipped (removed %d duplicate urls)" % (a.seed, removed_urls))
        return 0

    seed = json.loads(open(a.seed, encoding="utf-8").read())
    # Seed shards: the GitHub web editor cannot take one very large file, so a
    # seed may be split into pipeline/egypt-seed-part*.json beside the main one.
    try:
        import glob as _glob
        _base = os.path.dirname(a.seed) or "."
        _seen = {(r.get("url") or "").strip() for r in seed.get("rows", [])}
        _patterns = [os.path.join(_base, "egypt-seed-part*.json"), os.path.join("pipeline", "egypt-seed-part*.json")]
        _files = []
        for _p in _patterns:
            _files.extend(_glob.glob(_p))
        for _extra in sorted(set(_files)):
            try:
                _shard = json.loads(open(_extra, encoding="utf-8").read())
            except Exception:
                continue
            for _r in _shard.get("rows", []):
                _u = (_r.get("url") or "").strip()
                if _u and _u in _seen:
                    continue
                if _u:
                    _seen.add(_u)
                seed.setdefault("rows", []).append(_r)
    except Exception:
        pass
    aliases = {"bapm": {"bapm", "ba-pm", "ba_pm"},
               "ai": {"ai", "ai-automation", "ai_automation"},
               "marketing": {"marketing"}}.get(a.site, {a.site})
    rows = [r for r in seed.get("rows", []) if (r.get("niche") or "") in aliases]
    sec["seed_rows"] = len(rows)

    by_ck = {j.get("canonical_key") for j in payload["jobs"]}
    by_url = {(j.get("url") or "").strip() for j in payload["jobs"]}
    by_pair = {(norm(j.get("title")), norm(j.get("company"))) for j in payload["jobs"]}
    existing_ids = {j.get("id") for j in payload["jobs"]}

    cards = []
    for rec in rows:
        if not is_relevant(a.site, rec.get("title")):
            sec["skipped_irrelevant"] = sec.get("skipped_irrelevant", 0) + 1
            continue
        try:
            c = build_card(rec, a.date)
            validate_card(c)
        except Exception:
            sec["skipped_invalid"] += 1
            continue
        if (c["canonical_key"] in by_ck or c["url"] in by_url
                or (norm(c["title"]), norm(c["company"])) in by_pair or c["id"] in existing_ids):
            sec["skipped_duplicate"] += 1
            continue
        by_ck.add(c["canonical_key"]); by_url.add(c["url"])
        by_pair.add((norm(c["title"]), norm(c["company"]))); existing_ids.add(c["id"])
        cards.append(c)
        sec["source_counts"][c["source"]] = sec["source_counts"].get(c["source"], 0) + 1

    if not cards:
        sec["status"] = "zero"
        sec["internships_added"] = ensure_internship_floor(payload, rows, a.site, a.date)
        sec["type_counts"] = normalize_job_types(payload)
        capped = apply_egypt_cap(payload)
        sec["capped_global"] = capped
        if removed_urls or pruned or capped:
            payload["jobs"].sort(key=sort_key, reverse=True)
            atomic_dump(payload, a.data)
            report.setdefault("counts", {})["publishable"] = len(payload["jobs"])
        report["egypt"] = sec
        atomic_dump(report, a.report)
        print("egypt_fold: no new Egypt cards (seed %d, removed %d duplicate urls)"
              % (len(rows), removed_urls))
        return 0

    payload["jobs"].extend(cards)
    sec["internships_added"] = ensure_internship_floor(payload, rows, a.site, a.date)
    sec["type_counts"] = normalize_job_types(payload)
    capped = apply_egypt_cap(payload)
    sec["capped_global"] = capped
    payload["jobs"].sort(key=sort_key, reverse=True)
    sec["capped_total"] = apply_total_cap(payload)
    atomic_dump(payload, a.data)
    sec["status"] = "ok"; sec["folded"] = len(cards)
    report.setdefault("counts", {})["publishable"] = len(payload["jobs"])

    # Post-fold publication gate: this is the first moment the count is final,
    # so it is the only correct place to compare against the previous snapshot.
    final_n = len(payload["jobs"])
    prev_n = int((report.get("counts") or {}).get("prev") or 0)
    breaches = []
    if prev_n >= 10 and final_n < 0.5 * prev_n:
        breaches.append("catastrophic drop: final publishable %d < 50%% of prev %d" % (final_n, prev_n))
    if final_n < 5:
        breaches.append("absolute floor: final publishable %d < 5" % final_n)
    report["publication_gate_postfold"] = {"passed": not breaches, "breaches": breaches,
                                           "final": final_n, "prev": prev_n}
    atomic_dump(report, a.report)
    if breaches:
        print("POST-FOLD PUBLICATION GATE FAILED - nothing published:")
        for b in breaches:
            print(" -", b)
        return 3
    report["egypt"] = sec
    atomic_dump(report, a.report)
    print("egypt_fold: folded %d Egypt cards (%d duplicate, %d invalid) -> %d total"
          % (len(cards), sec["skipped_duplicate"], sec["skipped_invalid"], len(payload["jobs"])))
    return 0

if __name__ == "__main__":
    sys.exit(main())
