#!/usr/bin/env python3
"""Publish gate for the career sites.

Blocks the publish when the payload has duplicate job ids, duplicate links
after URL normalization, more than 500 rows, or any row with an empty company.
Warns (does not block) when the payload is below 300 rows or Egypt is under 80%.
"""
import json
import re
import sys
from urllib.parse import urlsplit, urlunsplit

MAX_ROWS = 500
MIN_ROWS = 300
EGYPT_MIN = 0.80
TRACKING_PREFIXES = ("utm_", "gclid", "fbclid", "mc_", "trk")
TRACKING_KEYS = ("ref", "source", "campaign")


def norm_url(url):
    p = urlsplit((url or "").strip())
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", p.path)
    keep = []
    for part in p.query.split("&"):
        if not part:
            continue
        key = part.split("=")[0].lower()
        if key in TRACKING_KEYS or any(key.startswith(t) for t in TRACKING_PREFIXES):
            continue
        keep.append(part)
    return urlunsplit(("https", host, path, "&".join(sorted(keep)), ""))


def main(path):
    payload = json.load(open(path, encoding="utf-8"))
    jobs = payload.get("jobs") or []
    errors, warnings = [], []

    id_counts = {}
    for j in jobs:
        id_counts[j.get("id")] = id_counts.get(j.get("id"), 0) + 1
    dup_ids = sorted(k for k, v in id_counts.items() if v > 1)
    if dup_ids:
        errors.append("duplicate job ids: %d (e.g. %s)" % (len(dup_ids), dup_ids[:3]))

    url_counts = {}
    for j in jobs:
        k = norm_url(j.get("url"))
        url_counts[k] = url_counts.get(k, 0) + 1
    dup_urls = sorted(k for k, v in url_counts.items() if v > 1)
    if dup_urls:
        errors.append("duplicate links after normalization: %d (e.g. %s)" % (len(dup_urls), dup_urls[:3]))

    if len(jobs) > MAX_ROWS:
        errors.append("payload has %d rows, above the %d cap" % (len(jobs), MAX_ROWS))

    empty = [j for j in jobs if not (j.get("company") or "").strip()]
    if empty:
        errors.append("rows with an empty company: %d" % len(empty))

    egypt = sum(1 for j in jobs if (j.get("region") or "") == "Egypt")
    share = (egypt / len(jobs)) if jobs else 0.0
    if len(jobs) < MIN_ROWS:
        warnings.append("only %d rows, below the %d target" % (len(jobs), MIN_ROWS))
    if share < EGYPT_MIN:
        warnings.append("Egypt share %.1f%%, below the 80%% target" % (100 * share))

    for w in warnings:
        print("::warning::" + w)
    for e in errors:
        print("::error::" + e)
    print("quality gate: %d rows, %d Egypt (%.1f%%), %d duplicate ids, %d duplicate links"
          % (len(jobs), egypt, 100 * share, len(dup_ids), len(dup_urls)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "pipeline/data-release/ai.json"))
