#!/usr/bin/env python3
"""Collect Egypt-based postings from public ATS job-board APIs.

Sources: Greenhouse, Lever, SmartRecruiters, Workable. All public JSON
endpoints intended for job boards; no scraping, no HTML parsing.

Output: pipeline/ats-seed.json in the same row schema as egypt-seed.json
(niche, title, company, location, url, posted, source, type, workplace,
checked_at). Rows without a company name are dropped.
"""
import json, re, sys, urllib.request, datetime

UA = {'User-Agent': 'Mozilla/5.0 (compatible; jobfeed/1.0)'}
EG = re.compile(r'egypt|cairo|giza|alexandria|jizah|new cairo|maadi|nasr city|'
                r'6th of october|القاهرة|مصر|الجيزة|الاسكندرية', re.I)
NICHE = {
    'ai': r'\b(ai|a\.i|machine learning|ml|data scien|data analy|data engineer|nlp|'
          r'computer vision|llm|genai|generative|automation|prompt|deep learning|mlops|'
          r'business intelligence|bi)\b',
    'bapm': r'\b(product manager|product owner|business analyst|project manager|'
            r'program manager|scrum|pmo|delivery manager|operations analyst|'
            r'business systems|systems analyst|product lead)\b',
    'marketing': r'\b(marketing|seo|content|social media|growth|brand|performance marketing|'
                 r'media buyer|copywriter|communications|digital)\b',
}

def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=timeout))

def rows_greenhouse(tok):
    d = get('https://boards-api.greenhouse.io/v1/boards/%s/jobs?content=true' % tok)
    for j in d.get('jobs', []):
        loc = (j.get('location') or {}).get('name') or ''
        if EG.search(loc):
            yield {'company': j.get('company_name') or tok, 'title': j.get('title'),
                   'location': loc, 'url': j.get('absolute_url'),
                   'posted': (j.get('updated_at') or '')[:10], 'source': 'Greenhouse'}

def rows_lever(tok):
    d = get('https://api.lever.co/v0/postings/%s?mode=json' % tok)
    for p in d:
        loc = (p.get('categories') or {}).get('location') or ''
        if not EG.search(loc):
            continue
        ts = p.get('createdAt')
        posted = datetime.datetime.utcfromtimestamp(ts / 1000).strftime('%Y-%m-%d') if ts else ''
        yield {'company': tok, 'title': p.get('text'), 'location': loc,
               'url': p.get('hostedUrl'), 'posted': posted, 'source': 'Lever'}

def rows_smartrecruiters(tok):
    d = get('https://api.smartrecruiters.com/v1/companies/%s/postings?limit=100' % tok)
    for j in d.get('content', []):
        loc = j.get('location') or {}
        city = loc.get('city') or ''
        if (loc.get('country') or '').lower() != 'eg' and not EG.search(city):
            continue
        yield {'company': tok, 'title': j.get('name'),
               'location': ', '.join(x for x in [city, loc.get('country')] if x),
               'url': 'https://jobs.smartrecruiters.com/%s/%s' % (tok, j.get('id')),
               'posted': (j.get('releasedDate') or '')[:10], 'source': 'SmartRecruiters'}

FETCHERS = {'greenhouse': rows_greenhouse, 'lever': rows_lever, 'smartrecruiters': rows_smartrecruiters}

def classify(title):
    for niche, pat in NICHE.items():
        if re.search(pat, title or '', re.I):
            return niche
    return None

def main(boards_path, out_path, today=None):
    today = today or datetime.date.today().isoformat()
    boards = json.load(open(boards_path, encoding='utf-8'))
    out, seen, stats = [], set(), {}
    for ats, tokens in boards.items():
        fn = FETCHERS.get(ats)
        if not fn:
            continue
        for tok in tokens:
            try:
                got = list(fn(tok))
            except Exception as e:
                stats['%s:%s' % (ats, tok)] = 'error: %s' % e
                continue
            kept = 0
            for r in got:
                niche = classify(r['title'])
                if not niche:
                    continue
                url = (r['url'] or '').split('?')[0].rstrip('/')
                if not url or url in seen:
                    continue
                if not (r.get('company') or '').strip():
                    continue
                seen.add(url)
                kept += 1
                out.append({'niche': niche, 'title': r['title'].strip(),
                            'company': r['company'].strip(), 'location': r['location'],
                            'url': url, 'posted': r['posted'], 'source': r['source'],
                            'type': '', 'workplace': '', 'checked_at': today})
            stats['%s:%s' % (ats, tok)] = kept
    json.dump({'generated_at': datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
               'checked_at': today, 'rows': out}, open(out_path, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('ats_collect: %d rows' % len(out))
    for k, v in stats.items():
        print('  %s -> %s' % (k, v))

def merge_into_seed(ats_seed_path, seed_path, niche_map=None):
    """Merge the ATS rows into an existing egypt-seed.json in place.

    Rows are matched on the URL with the query string and trailing slash
    removed, so the same posting never lands twice. Only rows whose niche
    matches the site are merged.
    """
    seed = json.load(open(seed_path, encoding='utf-8'))
    rows = seed.get('rows') or []
    have = {(r.get('url') or '').split('?')[0].rstrip('/') for r in rows}
    added = 0
    for r in json.load(open(ats_seed_path, encoding='utf-8'))['rows']:
        if niche_map and r['niche'] not in niche_map:
            continue
        u = (r['url'] or '').split('?')[0].rstrip('/')
        if not u or u in have:
            continue
        have.add(u)
        rows.append(r)
        added += 1
    seed['rows'] = rows
    json.dump(seed, open(seed_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('ats_collect: merged %d new rows into %s (%d total)' % (added, seed_path, len(rows)))
    return added


if __name__ == '__main__':
    args = sys.argv[1:]
    boards = args[0] if args else 'pipeline/ats-boards.json'
    out = args[1] if len(args) > 1 else 'pipeline/ats-seed.json'
    main(boards, out)
    if '--merge-into' in args:
        seed_path = args[args.index('--merge-into') + 1]
        niches = args[args.index('--niches') + 1].split(',') if '--niches' in args else None
        merge_into_seed(out, seed_path, niches)
