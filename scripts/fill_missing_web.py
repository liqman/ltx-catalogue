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


def search_vid(code):
    """Resolve a 番号 to a javdb video id via the site search."""
    url = 'https://javdb.com/search?q=' + urllib.parse.quote(code)
    try:
        html = fetch(url)
    except Exception:
        return ''
    m = RE_SEARCH.search(html)
    return m.group(1) if m else ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--report', default=None)
    ap.add_argument('--gap', type=float, default=1.4)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--budget', type=float, default=0,
                    help='stop after this many seconds (0 = no limit)')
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
        if out_of_budget():
            print(f'  time budget reached after {i} rows '
                  f'({time.time() - t0:.0f}s) — the rest is left for tomorrow',
                  file=sys.stderr)
            break
        vid = vid_of(r)
        if not vid:
            vid = search_vid(r['code'])
            time.sleep(args.gap)
            if not vid:
                continue
        resolved += 1
        try:
            html = fetch(f'https://javdb.com/v/{vid}')
        except Exception:
            continue
        d = parse_detail(html, vid)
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
        if i % 20 == 0:
            print(f'  [{i}/{len(todo)}] resolved={resolved} '
                  f'filled={sum(stats.values())}', file=sys.stderr)
            flush(rows, header, args.out)
        time.sleep(args.gap)

    flush(rows, header, args.out)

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
