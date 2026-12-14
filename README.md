# AI Applications, Automation & Vibe Coding Jobs & Internships

AI applications, automation and vibe coding jobs and internships in Egypt, the Gulf and beyond.

**Status: work in progress.** This repository mirrors the current working build of the site (snapshot of 2026-11-08). It is not a finished release: listings are a point-in-time snapshot, and in-page verification labels are being rebuilt. Files are updated here as the project progresses.

- `index.html` - the full site, self-contained (open it in any browser).


## Sources registry

`pipeline/sources.json` is the single registry of every job platform we know about.
Each entry carries: `source_id`, `name`, `region`, `kind`, `access` (api_rss / ats / method),
`egypt_jobs`, `trust_listed`, `status`, `reason`, `last_checked`.

Status values:
- `verified` — we checked it ourselves and it may feed the pipeline.
- `unverified` — recorded only. It never feeds the pipeline.
- `blocked` — checked and unavailable (HTTP 403/404, empty feed, or a standing policy ban).

### Adding a source
1. Append an entry with a unique `source_id` (kebab-case), `status: "unverified"` and a short `reason`.
2. Check it from a real browser session (server-side requests are usually blocked by Cloudflare).
   Record what you actually saw: status code, item count, whether the listing exposes title, company,
   location, job type and level.
3. Only when that check passed, flip `status` to `verified`, fill `access.method`
   (`api` | `rss` | `ats` | `browser`) and set `last_checked` to the check date (UTC).
4. Blocked sources keep `status: "blocked"` with the observed reason. Never delete the entry —
   a re-check later should be able to flip it.

### How verification status is maintained
- `last_checked` is the date of the most recent real check, never a guess.
- A source whose check fails is moved to `blocked` with the new reason and date; it is not silently dropped.
- The pipeline only reads sources with `status: "verified"`.
