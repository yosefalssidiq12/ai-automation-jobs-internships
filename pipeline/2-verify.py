#!/usr/bin/env python3
"""Career pipeline verifier — the ONLY module allowed to set last_verified.
Methods, recorded per record in 'verification':
  1. jobicy official status endpoint (free, documented; authoritative for jobicy IDs)
  2. himalayas official job API check (free, documented; authoritative for himalayas guids):
     HTTP 200 = open, 410 = closed. Never a bare-200 claim from a scraped page.
  3. bounded listing content check (arbeitnow/remotive): HTTP 200 AND title words present AND
     no expiry notice. Never a bare-200 claim (directive: 200 alone is not verification).
Bounded and manual per run: caps + pacing, respects 429/Retry-After. No standing enablement."""
import json, re, time, urllib.request, urllib.error, datetime, sys, os

OUT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(OUT, "pipeline-state.json")
STAGED_STATE = STATE + ".next"  # chained with collect.py: read staged when present, write staged; refresh.py promotes post-gate
NOW = datetime.datetime.now(datetime.timezone.utc).isoformat()
CONTENT_CHECK_CAP = {"arbeitnow": 30, "remotive": 15}
HIMALAYAS_CHECK_CAP = int(os.environ.get("CAREER_HIMALAYAS_CHECK_CAP", "350"))  # per run; one API call per guid
HIMALAYAS_PACE = float(os.environ.get("CAREER_HIMALAYAS_PACE", "0.7"))  # seconds between calls

EXPIRY = ["no longer available", "job has expired", "position has been filled",
          "this job is no longer", "job is closed", "nicht mehr verfügbar", "nicht mehr verfuegbar"]

def fetch(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status, r.read().decode("utf-8", "replace")

ACTIVE_STATUSES = {"active", "true", "1"}
STATUS_ERRORS = []  # status-endpoint batch errors; propagated to collected.json errors

def jobicy_status(ids):
    status = {}
    for i in range(0, len(ids), 100):
        batch = ids[i:i+100]
        url = "https://jobicy.com/api/jobs/status?ids=" + ",".join(batch)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "career-pipeline-local-test/0.2"})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode())
            for s in d.get("jobs", d.get("statuses", [])):
                status[str(s.get("id"))] = s.get("status")
        except Exception as e:
            print("jobicy status ERR", e, file=sys.stderr)
            STATUS_ERRORS.append({"stage": "jobicy_status", "error": type(e).__name__ + ": " + str(e)[:160]})
        time.sleep(1)
    missing = [str(i) for i in ids if str(i) not in status]
    if missing:
        # requested IDs absent from the status map (partial or whole) are a structured
        # incomplete-status error: the run must not silently treat them as verified-or-not
        STATUS_ERRORS.append({"stage": "jobicy_status",
                              "error": f"incomplete status map: {len(missing)}/{len(ids)} requested IDs missing"})
    return status

def himalayas_url(guid):
    """guid is the listing URL: https://himalayas.app/companies/<company>/jobs/<slug>.
    The documented per-job check lives under /jobs/api/companies/<company>/jobs/<slug>."""
    m = re.match(r"https://himalayas\.app/companies/([^/]+)/jobs/([^/?#]+)", guid or "")
    if not m:
        return None
    return "https://himalayas.app/jobs/api/companies/" + m.group(1) + "/jobs/" + m.group(2)

def himalayas_check(j):
    """Official Himalayas job check: 200 open, 410 closed, anything else inconclusive."""
    u = himalayas_url(j.get("source_id") or j.get("url"))
    if not u:
        return False, "himalayas check: unparseable guid (inconclusive)", False
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "career-pipeline/0.3"})
            with urllib.request.urlopen(req, timeout=25) as r:
                r.read()
                return True, "himalayas job API check: HTTP 200 open", False
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 410:
                return False, "himalayas job API check: HTTP 410 closed", True
            if e.code not in (429, 500, 502, 503, 504):
                return False, f"himalayas job API check: HTTP {e.code} (inconclusive)", False
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            last = e
            time.sleep(3 * (attempt + 1))
    return False, f"himalayas job API check: {type(last).__name__} (inconclusive)", False

def content_check(j):
    try:
        code, html = fetch(j["url"])
    except urllib.error.HTTPError as e:
        return False, f"content check: HTTP {e.code} (inconclusive, not marked closed)", False
    except Exception as e:
        return False, f"content check: fetch error {type(e).__name__} (inconclusive)", False
    low = html.lower()
    words = [w for w in re.findall(r"[a-z\u00C0-\u024F]{4,}", j["title"].lower())][:4]
    found = sum(1 for w in words if w in low)
    expired = any(p in low for p in EXPIRY)
    ok = code == 200 and found >= max(1, len(words) // 2) and not expired
    return ok, f"content check: HTTP {code}, title words {found}/{len(words)}, expiry-notice {expired}", expired

def main():
    d = json.load(open(os.path.join(OUT, "collected.json")))
    act = d["jobs"]
    # F6b (QA 2026-11-22): transient current-run verdict flags are verify.py's own output -
    # never trust a copied input flag. Reset them on every active row at entry, before caps,
    # skips and checks, so a stale copied expiry/verified/inactive claim cannot survive a run
    # that 403s, errors, or skips the row. Historical timestamps/notes (last_verified,
    # verification) are NOT touched here; they are preserved state.
    for j in act:
        j.pop("expired_this_run", None)
        j.pop("verified_this_run", None)
        j.pop("jobicy_inactive", None)
    # 1. jobicy official status for every jobicy record
    jids = [j["source_id"] for j in act if j["source"] == "jobicy" and j["source_id"]
            and j.get("primary_site")]
    st = jobicy_status(jids)
    n1 = 0
    for j in act:
        if j["source"] == "jobicy" and j["source_id"] in st:
            sraw = st[j["source_id"]]
            j["verification"] = "jobicy official status endpoint: " + str(sraw)
            # F2 (QA 2026-11-22): only an EXPLICIT active status marks a row fresh.
            # closed/expired/unknown/other statuses are recorded and the row must
            # not publish (refresh.py archives it); absent-from-map stays untouched.
            if str(sraw).lower() in ACTIVE_STATUSES:
                j["last_verified"] = NOW
                j["verified_this_run"] = True   # explicit current-run success evidence
                n1 += 1
            else:
                j["jobicy_inactive"] = str(sraw).lower() or "(empty status)"  # falsy statuses still block publication
    # 1b. himalayas official job API check (capped, paced, newest first)
    n1b = 0
    hpool = [j for j in act if j["source"] == "himalayas" and j.get("primary_site")]
    hpool.sort(key=lambda j: (j.get("source_posted") or "", j["id"]), reverse=True)
    for j in hpool[:HIMALAYAS_CHECK_CAP]:
        ok, note, closed = himalayas_check(j)
        j["verification"] = note
        if closed:
            j["expired_this_run"] = True
        if ok:
            j["last_verified"] = NOW
            j["verified_this_run"] = True
            n1b += 1
        time.sleep(HIMALAYAS_PACE)

    # 2. bounded content checks for the other sources
    n2 = 0
    for src, cap in CONTENT_CHECK_CAP.items():
        pool = [j for j in act if j["source"] == src and j.get("primary_site")]
        attempted = 0
        for j in pool:
            if attempted >= cap: break
            # F6 (QA 2026-11-22): no cross-run 403 suppression - a transient bot block must not
            # suppress re-verification forever. Exactly one attempt per canonical URL per run
            # (existing cap + 1s pacing unchanged); a fresh 403 stays inconclusive, never closed.
            attempted += 1
            ok, note, expired = content_check(j)
            j["verification"] = note
            if expired and not ok:
                j["expired_this_run"] = True  # structured current-run provenance: positive closure signal
            if ok:
                j["last_verified"] = NOW
                j["verified_this_run"] = True   # explicit current-run success evidence
                n2 += 1
            time.sleep(1)
    # persist verification into cross-run state
    _sp = STAGED_STATE if os.path.exists(STAGED_STATE) else STATE
    state = json.load(open(_sp)) if os.path.exists(_sp) else {}
    for j in act:
        if j["id"] in state:
            state[j["id"]]["last_verified"] = j.get("last_verified")
            state[j["id"]]["verification"] = j.get("verification")
    json.dump(state, open(STAGED_STATE, "w"), ensure_ascii=False, indent=1)  # staged, not accepted
    if STATUS_ERRORS:
        d.setdefault("errors", []).extend(STATUS_ERRORS)
    json.dump(d, open(os.path.join(OUT, "collected.json"), "w"), ensure_ascii=False, indent=1)
    total = sum(1 for j in act if j.get("last_verified"))
    print(f"verified: jobicy-status {n1}, himalayas {n1b}, content-check {n2}, total {total}/{len(act)}")

if __name__ == "__main__":
    main()

