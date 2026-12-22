#!/usr/bin/env python3
"""Normalise formats and fill the remaining holes in the published CSV.

Two jobs:

1. **Normalisation** — make every column presentable and machine-readable:
     * `date`     -> ISO `YYYY-MM-DD` (upstream sometimes gives `YYYY/MM/DD`
                    or `YYYY.MM.DD`; reject anything not a real date)
     * `added_at` -> ISO `YYYY-MM-DD` derived from the upstream epoch
                    milliseconds, because the raw epoch integer is not
                    readable in a published table
     * `score`    -> 2-decimal float string
     * `votes`    -> plain integer
     * `actors`   -> ` | ` separated
     * strip control characters / stray whitespace from every cell

2. **Filling** — for cells that are still empty, try external sources in
   order of trust:
     * the javdb detail cache harvested by the export pipeline
     * the live javdb search/detail page (only for rows whose `url` points at
       javdb and whose detail is not cached yet)
   Only ever fills an *empty* cell; a non-empty value is never overwritten.

Usage
  python3 fill_fields.py --src data/ltx_catalogue.csv --out data/ltx_catalogue.csv
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

RE_ANY_WS = re.compile(r'[\s　]+')
RE_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
RE_DATE_SEP = re.compile(r'^(\d{4})[/.年-](\d{1,2})[/.月-](\d{1,2})日?$')


def norm_date(v):
    """Return an ISO date string, or '' when the value is not a real date."""
    v = (v or '').strip()
    if not v:
        return ''
    if re.match(r'^\d{4}-\d{2}-\d{2}$', v):
        try:
            datetime.strptime(v, '%Y-%m-%d')
            return v
        except ValueError:
            return ''
    m = RE_DATE_SEP.match(v)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        try:
            return datetime(y, mo, d).strftime('%Y-%m-%d')
        except ValueError:
            return ''
    # epoch seconds / millis
    if re.match(r'^\d{10}$', v):
        return datetime.fromtimestamp(int(v), timezone.utc).strftime('%Y-%m-%d')
    if re.match(r'^\d{13}$', v):
        return datetime.fromtimestamp(int(v) / 1000, timezone.utc).strftime('%Y-%m-%d')
    return ''


def norm_added_at(v):
    """epoch millis (or iso) -> ISO date."""
    v = (v or '').strip()
    if not v:
        return ''
    if re.match(r'^\d{13}$', v):
        try:
            return datetime.fromtimestamp(int(v) / 1000, timezone.utc).strftime('%Y-%m-%d')
        except (ValueError, OSError):
            return ''
    return norm_date(v)


def norm_score(v):
    v = (v or '').strip()
    if not v:
        return ''
    try:
        return f'{float(v):.2f}'
    except ValueError:
        return ''


def norm_votes(v):
    v = (v or '').strip()
    if not v:
        return ''
    try:
        return str(int(float(v)))
    except ValueError:
        return ''


def clean(v):
    if v is None:
        return ''
    v = RE_CTRL.sub('', str(v))
    v = RE_ANY_WS.sub(' ', v)
    return v.strip()


def norm_actors(v):
    v = clean(v)
    if not v:
        return ''
    parts = [p.strip() for p in v.split('|')]
    return ' | '.join(p for p in parts if p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--javdb-detail', default=None,
                    help='javdb detail cache JSON (code -> fields)')
    ap.add_argument('--javdb-gap', default=None,
                    help='javdb detail cache produced by fetch_missing_javdb.py')
    ap.add_argument('--report', default=None)
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.src, encoding='utf-8-sig')))
    header = list(rows[0].keys())

    detail = {}
    for src in (args.javdb_detail, args.javdb_gap):
        if not src or not os.path.exists(src):
            continue
        part = json.load(open(src, encoding='utf-8'))
        detail.update(part)
        print(f'javdb cache {os.path.basename(src)}: {len(part)} entries')
    # The cache is keyed by javdb video id, but the CSV is keyed by 番号, so
    # index it by the video id found in each row's javdb url.  Without this
    # index the cache would never match a row.
    by_vid = {}
    by_code = {}
    for v in detail.values():
        if isinstance(v, dict) and v.get('vid'):
            by_vid[v['vid']] = v
        if isinstance(v, dict) and v.get('code'):
            by_code[v['code']] = v
    if by_vid:
        print(f'javdb vid index   : {len(by_vid)} entries  by code: {len(by_code)}')

    stats = {'normalised': {}, 'filled': {}}

    def bump(bucket, key):
        stats[bucket][key] = stats[bucket].get(key, 0) + 1

    RE_VID = re.compile(r'/v/([A-Za-z0-9]+)')

    for r in rows:
        code = r.get('code', '')
        m = RE_VID.search(r.get('url') or '')
        vid = m.group(1) if m else ''

        # ---- normalisation (in place) --------------------------------
        for col in header:
            before = r.get(col, '') or ''
            after = clean(before)
            if col == 'date':
                after = norm_date(after)
            elif col == 'added_at':
                after = norm_added_at(after)
            elif col == 'score':
                after = norm_score(after)
            elif col == 'votes':
                after = norm_votes(after)
            elif col == 'actors':
                after = norm_actors(after)
            r[col] = after
            if before != after and before.strip():
                bump('normalised', col)

        # ---- filling (empty cells only) -------------------------------
        # The cache is keyed by javdb video id, but a row that is still missing
        # its url has no video id yet — match on 番号 as well, otherwise the
        # rows with the most gaps could never take a cached value.
        d = by_vid.get(vid) or by_code.get(code)
        if d:
            mapping = {
                'title': d.get('title'),
                'title_zh': d.get('title_zh'),
                'date': d.get('date'),
                'maker': d.get('maker'),
                'director': d.get('director'),
                'url': d.get('url'),
                'cover': d.get('cover'),
            }
            if d.get('actors'):
                mapping['actors'] = ' | '.join(d['actors'])
            for col, val in mapping.items():
                if col in r and not (r[col] or '').strip() and val:
                    if col == 'date':
                        val = norm_date(val)
                    if val:
                        r[col] = val
                        bump('filled', col)

    out_rows = sorted(rows, key=lambda r: r.get('code', ''))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    buf = io.StringIO(newline='')
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(header)
    for r in out_rows:
        w.writerow([r.get(c, '') for c in header])
    with open(args.out, 'wb') as f:
        f.write(b'\xef\xbb\xbf')
        f.write(buf.getvalue().encode('utf-8'))

    print(f'wrote {args.out} ({len(out_rows)} rows)')
    print('  normalised:')
    for c, n in sorted(stats['normalised'].items(), key=lambda x: -x[1]):
        print(f'    {c:<12} {n}')
    print('  filled from external:')
    for c, n in sorted(stats['filled'].items(), key=lambda x: -x[1]):
        print(f'    {c:<12} {n}')
    print('  coverage after:')
    cov = {}
    for c in header:
        n = sum(1 for r in out_rows if (r.get(c) or '').strip())
        cov[c] = n
        print(f'    {c:<12} {n}/{len(out_rows)} ({n * 100 // max(1, len(out_rows))}%)')

    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump({'rows': len(out_rows), 'coverage': cov, **stats},
                      f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
