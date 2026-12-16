#!/usr/bin/env python3
"""Fetch javdb detail pages for the rows whose published fields are still empty.

Rows whose `url` is a javdb detail page give the video id directly (last
path segment).  Rows without a url can still be resolved from their `cover`
URL, because javdb cover images are named after the video id:

    https://c0.jdbstatic.com/covers/o2/O2dAy.jpg  ->  video id O2dAy

Only rows that still have an empty `title`, `title_zh`, `date`, `maker`,
`director`, `actors`, `cover` or `url` are requested, so the request count
stays proportional to the real gap.

The parser lives in `javdb_parser.py` and follows the page's own rule: the
visible `<h2>` is the Chinese title when javdb has one (Japanese original in
`<span class="origin-title">`), otherwise the Japanese original.

Usage
  python3 fetch_missing_javdb.py --csv data/ltx_catalogue.csv \
      --out cache/javdb_gap.json [--limit N] [--gap SECONDS]
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from javdb_parser import parse_detail  # noqa: E402

RE_VID = re.compile(r'/v/([A-Za-z0-9]+)')
RE_COVER_VID = re.compile(r'/covers/[0-9a-z]{2}/([A-Za-z0-9]+)\.jpg')

UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/152.0.0.0 Safari/537.36')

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--gap', type=float, default=1.4)
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.csv, encoding='utf-8-sig')))

    need = []
    for r in rows:
        gaps = [f for f in FILLABLE if not (r.get(f) or '').strip()]
        if not gaps:
            continue
        vid = vid_of(r)
        if vid:
            need.append((r['code'], vid, gaps))
    if args.limit:
        need = need[:args.limit]

    print(f'rows with gaps   : '
          f'{sum(1 for r in rows if any(not (r.get(f) or "").strip() for f in FILLABLE))}')
    print(f'to fetch         : {len(need)}')

    fetched = {}
    ok = 0
    for i, (code, vid, gaps) in enumerate(need, 1):
        url = f'https://javdb.com/v/{vid}'
        try:
            html = fetch(url)
        except Exception as e:
            print(f'  [{i}/{len(need)}] {code} FETCH ERROR {type(e).__name__}: {e}',
                  file=sys.stderr)
            time.sleep(args.gap)
            continue
        d = parse_detail(html, vid)
        d['code'] = d.get('code') or code
        d['_gaps'] = gaps
        fetched[vid] = d
        if d.get('title'):
            ok += 1
        if i % 20 == 0:
            json.dump(fetched, open(args.out, 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
            print(f'  [{i}/{len(need)}] parsed ok={ok}', file=sys.stderr)
        time.sleep(args.gap)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(fetched, open(args.out, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print(f'wrote {args.out}: {len(fetched)} entries, parsed ok={ok}')


if __name__ == '__main__':
    main()
