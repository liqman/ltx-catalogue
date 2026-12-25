#!/usr/bin/env python3
"""Fill the remaining empty cells of the published catalogue from the web.

The upstream catalogue is not complete: a newly indexed work can still be
missing its release date, its studio, its cast, its director, its cover or
its upstream URL.  Those cells are filled here by searching public sources.

Strategy, cheapest source first:

  1. **javdb detail page** — the page carries the 番号, date, studio, cast,
     cover and the upstream URL.  It is the same source the catalogue itself
     mirrors, so a hit is high confidence.
  2. **javdb search** — for rows that have no javdb video id at all, the
     番号 is searched directly, which resolves the video id first.

Only empty cells are ever written.  A non-empty cell is never overwritten,
and the original values are kept in a side-car report so the change is
auditable.

The script is deliberately rate-limited and never blocks: a failing source
logs and is skipped.

Usage
  python3 fill_missing_web.py --csv data/ltx_catalogue.csv \
      --out data/ltx_catalogue.csv --report data/web_fill_report.json
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from javdb_parser import parse_detail  # noqa: E402

UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/152.0.0.0 Safari/537.36')

RE_VID = re.compile(r'/v/([A-Za-z0-9]+)')
RE_COVER_VID = re.compile(r'/covers/[0-9a-z]{2}/([A-Za-z0-9]+)\.jpg')
RE_SEARCH = re.compile(r'/v/([A-Za-z0-9]+)"', re.S)
# one search-result card: the link to the detail page and the 番号 badge
RE_SEARCH_CARD = re.compile(
    r'<a href="/v/([A-Za-z0-9]+)"[^>]*>.*?'
    r'<div class="video-title"><strong>([^<]+)</strong>', re.S)
FULL_CODE = re.compile(r'^[A-Z0-9]+-\d+$')
KANA = re.compile(r'[ぁ-ゟァ-ヿ]')

FILLABLE = ['title', 'title_zh', 'date', 'maker', 'director', 'actors',
            'cover', 'url']


def fetch(url, timeout=30):
    rq = urllib.request.Request(url, headers={
        'User-Agent': UA,
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Accept': 'text/html,application/xhtml+xml',
    })
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def vid_of(row):
    m = RE_VID.search(row.get('url') or '')
    if m:
        return m.group(1)
    m = RE_COVER_VID.search(row.get('cover') or '')
    if m:
        return m.group(1)
    return ''


def norm_code(c):
    """Normalise a 番号 for comparison: drop a year prefix, strip zero padding."""
    c = (c or '').strip().upper()
    c = re.sub(r'^\d{2,3}(?=[A-Z])', '', c)
    m = re.match(r'^(.*?)-(\d+)$', c)
    if m:
        c = f'{m.group(1)}-{int(m.group(2))}'
    return c


def search_vid(code):
    """Resolve a 番号 to a javdb video id via the site search."""
    url = 'https://javdb.com/search?q=' + urllib.parse.quote(code)
    try:
        html = fetch(url)
    except Exception:
        return ''
    m = RE_SEARCH.search(html)
    return m.group(1) if m else ''


def search_vids(code):
    """Search javdb and return (vid, 番号) for every result card.

    A search whose 番号 is not indexed answers with *related* works
    (`FLAB-004` → FLAB-014, FLAB-009, …).  The caller must require an exact
    番号 match; taking the first link attached another work's cast to the row.
    """
    url = 'https://javdb.com/search?q=' + urllib.parse.quote(code)
    try:
        html = fetch(url)
    except Exception:
        return []
    return RE_SEARCH_CARD.findall(html)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--report', default=None)
    ap.add_argument('--gap', type=float, default=1.4)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--budget', type=float, default=0,
                    help='stop after this many seconds (0 = no limit)')
    ap.add_argument('--cache', default=None,
                    help='persistent javdb detail cache (vid -> fields): read '
                         'for rows already resolved, written back for every '
                         'row fetched so the daily budget advances')
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.csv, encoding='utf-8-sig')))
    header = list(rows[0].keys())

    todo = []
    for r in rows:
        gaps = [f for f in FILLABLE if not (r.get(f) or '').strip()]
        if gaps:
            todo.append((r, gaps))
    if args.limit:
        todo = todo[:args.limit]
    print(f'rows with fillable gaps: {len(todo)}')

    stats = {}
    resolved = 0
    t0 = time.time()

    # ---- persistent resolution cache ------------------------------------
    # Without it every run refetches the same head of the queue: the filled
    # cells live only in the published CSV, which the next run rebuilds from
    # the master base, so the values vanish and the budget never reaches the
    # tail.  Cache the parsed detail page per video id (and index it by 番号
    # too — rows still missing their url have no video id yet).
    cache = {}
    if args.cache and os.path.exists(args.cache):
        try:
            cache = json.load(open(args.cache, encoding='utf-8'))
        except Exception:
            cache = {}
    cache_by_code = {}
    for _k, _v in cache.items():
        if isinstance(_v, dict) and _v.get('code'):
            cache_by_code[_v['code']] = _k
    # javdb records the 番号 in its own spelling (no year prefix, unpadded
    # number), while a row can carry `261ARA-186` / `ABF-048`.  Without an
    # alias index the cached value is missed and the cell stays blank (or is
    # refetched every day) — `261ARA-186` was lost this way once.
    def _norm_code(c):
        return norm_code(c)

    cache_by_norm = {}
    for _k, _v in cache.items():
        if isinstance(_v, dict) and _v.get('code'):
            cache_by_norm.setdefault(_norm_code(_v['code']), _k)
    if args.cache:
        print(f'javdb cache      : {len(cache)} entries '
              f'({len(cache_by_code)} by code, {len(cache_by_norm)} by normalised code)')

    def flush_cache():
        if not args.cache:
            return
        tmp = args.cache + '.tmp'
        os.makedirs(os.path.dirname(os.path.abspath(tmp)), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, args.cache)

    def apply_fields(r, gaps, d):
        for col in gaps:
            val = d.get(col)
            if col == 'actors':
                val = ' | '.join(d.get('actors') or []) if d.get('actors') else ''
            if not val:
                continue
            val = str(val).strip()
            # javdb has no Chinese title for most works, so its visible title
            # is the Japanese original.  It must not be copied into title_zh:
            # that column is the Chinese one.  The Japanese original stays in
            # `title`.
            if col == 'title_zh' and KANA.search(val):
                continue
            r[col] = val
            stats[col] = stats.get(col, 0) + 1

    cached_hits = 0

    def out_of_budget():
        return args.budget and (time.time() - t0) > args.budget

    def flush(rows, header, path):
        """Write the current state out.

        Checkpointing matters: a full sweep is thousands of requests, and a
        crash at minute 50 must not throw away the first 50 minutes.
        """
        out_rows = sorted(rows, key=lambda r: r.get('code', ''))
        buf = io.StringIO(newline='')
        w = csv.writer(buf, lineterminator='\r\n')
        w.writerow(header)
        for r in out_rows:
            w.writerow([r.get(c, '') for c in header])
        tmp = path + '.tmp'
        os.makedirs(os.path.dirname(os.path.abspath(tmp)), exist_ok=True)
        with open(tmp, 'wb') as f:
            f.write(b'\xef\xbb\xbf')
            f.write(buf.getvalue().encode('utf-8'))
        os.replace(tmp, path)

    for i, (r, gaps) in enumerate(todo, 1):
        vid = vid_of(r)
        own_vid = bool(vid)          # from the row's own url/cover: authoritative
        if not vid:
            vid = cache_by_code.get(r['code'], '')
        if not vid:
            # alias spelling: `261ARA-186` -> `ARA-186`
            vid = cache_by_norm.get(_norm_code(r['code']), '')
        cached = cache.get(vid) if vid else None
        if cached and not own_vid:
            ec = str(cached.get('code') or '').strip().upper()
            # a search-resolved cache entry from an earlier run may belong to
            # a different work (the search answers with related 番号 when the
            # exact one is not indexed) — never reuse it for this row
            if FULL_CODE.match(ec) and norm_code(ec) != norm_code(r['code']):
                cached = None
        if cached:
            # already resolved on an earlier run: fill for free, no request,
            # no budget spent — this is what advances the queue frontier
            cached_hits += 1
            apply_fields(r, gaps, cached)
            continue
        if out_of_budget():
            print(f'  time budget reached after {i} rows '
                  f'({time.time() - t0:.0f}s) — the rest is left for tomorrow',
                  file=sys.stderr)
            break
        if not vid:
            want = norm_code(r['code'])
            cands = [v for v, c in search_vids(r['code'])
                     if norm_code(c) == want]
            time.sleep(args.gap)
            if not cands:
                continue
            vid = cands[0]
        resolved += 1
        try:
            html = fetch(f'https://javdb.com/v/{vid}')
        except Exception:
            continue
        d = parse_detail(html, vid)
        if not own_vid:
            got = norm_code(d.get('code') or '')
            if got != norm_code(r['code']):
                print(f'  skip {r["code"]}: vid {vid} is {d.get("code")}',
                      file=sys.stderr)
                continue
        entry = {'vid': vid, 'code': d.get('code') or r['code'], '_gaps': gaps}
        for k in FILLABLE + ['score', 'votes']:
            if d.get(k) not in (None, '', []):
                entry[k] = d.get(k)
        cache[vid] = entry
        if r['code'] not in cache_by_code:
            cache_by_code[r['code']] = vid
        cache_by_norm.setdefault(_norm_code(r['code']), vid)
        apply_fields(r, gaps, entry)
        if i % 20 == 0:
            print(f'  [{i}/{len(todo)}] resolved={resolved} '
                  f'filled={sum(stats.values())}', file=sys.stderr)
            flush(rows, header, args.out)
            flush_cache()
        time.sleep(args.gap)

    flush(rows, header, args.out)
    flush_cache()
    print(f'  from cache    : {cached_hits} rows (no request)')

    out_rows = sorted(rows, key=lambda r: r.get('code', ''))
    buf = io.StringIO(newline='')
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(header)
    for r in out_rows:
        w.writerow([r.get(c, '') for c in header])
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'wb') as f:
        f.write(b'\xef\xbb\xbf')
        f.write(buf.getvalue().encode('utf-8'))

    print(f'wrote {args.out}: {len(out_rows)} rows')
    print(f'  resolved vids : {resolved}')
    print(f'  cells filled  : {sum(stats.values())}')
    for c, n in sorted(stats.items(), key=lambda x: -x[1]):
        print(f'    {c:<12} {n}')

    if args.report:
        cov = {c: sum(1 for r in out_rows if (r.get(c) or '').strip())
               for c in header}
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump({'rows': len(out_rows), 'filled': stats, 'coverage': cov},
                      f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
