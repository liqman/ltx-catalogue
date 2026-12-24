#!/usr/bin/env python3
"""Validate the published dataset before it is committed.

Checks (all must pass, otherwise the exit code is non-zero and the scheduled
job does not publish):

  1. file format   UTF-8 BOM, CRLF line endings, trailing CRLF, header order
  2. key integrity 番号 unique, non-empty, sorted ascending
  3. column set    exactly the published letters, nothing else
  4. value sanity  date / added_at really are ISO dates and inside a sane
                   range, score in [0,5], votes a non-negative integer,
                   links parse as ed2k/magnet, no control characters
  5. coverage      every published column has a non-trivial fill rate
  6. no secrets    no credential-shaped strings and no local infrastructure
                   details in the published file

Usage
  python3 validate_dataset.py --csv data/ltx_catalogue.csv
"""
import argparse
import csv
import io
import os
import re
import sys
from datetime import date

LETTERS = 'ABCDEFGHIJK' + 'N' + 'QR'

RE_ISO = re.compile(r'^\d{4}-\d{2}-\d{2}$')
RE_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
RE_KANA = re.compile(r'[ぁ-ゟァ-ヿ]')
RE_ED2K = re.compile(
    r'^ed2k://\|file\|[^|]*\|\d+\|[0-9A-Fa-f]{32}(?:\|h=[A-Za-z0-9]+)?\|[/]?$')
RE_MAGNET = re.compile(r'^magnet:\?')
RE_SECRET = re.compile(
    r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}'
    r'|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,})')
RE_LOCAL_PATH = re.compile(r'(?<![\w.])/(?:root|home|opt|srv|var|usr|tmp|etc)(?:/[\w.\-]+)+')
RE_LAN_IP = re.compile(r'\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b')

MIN_DATE = date(1980, 1, 1)
MAX_DATE = date(2035, 12, 31)

# A column whose fill rate drops below this is considered broken.
# `links` is 100% except for the handful of works the upstream has indexed
# but not yet published a file for (pending upstream), so the threshold sits
# just below that.
# `score`: the upstream only gives a rating to a work that has votes — 1444
# of 10376 site items carry rawScore=None with votes=0, so the source ceiling
# is ~86%.  The published file sits above that only because already-rated
# rows keep their value.  Verified: every CSV row whose site item has a
# rawScore is filled (0 gaps), so the shortfall is the source's, not a
# mapping bug.  Threshold sits just below the real ceiling.
MIN_COVERAGE = {
    'code': 1.0, 'title': 0.95, 'title_zh': 0.95, 'actors': 0.93,
    'date': 0.95, 'maker': 0.95, 'cover': 0.93, 'url': 0.95, 'score': 0.85,
    'votes': 0.97, 'links': 0.999, 'shot': 0.75, 'added_at': 0.90,
    'director': 0.70,
}


def split_links(value):
    """Split a ` | ` joined link cell into individual links.

    An ed2k URL is itself pipe-delimited:
        ed2k://|file|name.mp4|123456|0123456789ABCDEF0123456789ABCDEF|
    so a naive `split(' | ')` breaks it apart.  Split only on the separator
    that precedes the start of a new link.
    """
    if not value:
        return []
    return [p.strip() for p in re.split(r'\s*\|\s*(?=ed2k://|magnet:\?)', value)
            if p.strip()]


def fail(msg):
    print(f'  FAIL {msg}')
    return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    args = ap.parse_args()

    errors = 0

    # ---- 1. file format -------------------------------------------------
    print('=== 1. FILE FORMAT ===')
    raw = open(args.csv, 'rb').read()
    if not raw.startswith(b'\xef\xbb\xbf'):
        errors += fail('missing UTF-8 BOM')
    else:
        print('  OK  UTF-8 BOM')
    body = raw[3:] if raw.startswith(b'\xef\xbb\xbf') else raw
    if b'\r\n' not in body:
        errors += fail('no CRLF line endings')
    else:
        print('  OK  CRLF line endings')
    if body.endswith(b'\r\n'):
        print('  OK  trailing CRLF')
    else:
        errors += fail('missing trailing CRLF')
    lone_lf = re.sub(rb'\r\n', b'', body)
    if b'\n' in lone_lf:
        errors += fail('bare LF found')
    else:
        print('  OK  no bare LF')

    text = body.decode('utf-8')
    rows = list(csv.DictReader(io.StringIO(text, newline='')))
    header = list(rows[0].keys()) if rows else []
    if not rows:
        print('  FAIL no data rows')
        return 1
    print(f'  OK  {len(rows)} rows, {len(header)} columns')

    # ---- 2. key integrity ----------------------------------------------
    print('=== 2. KEY INTEGRITY ===')
    codes = [r['code'] for r in rows]
    if len(set(codes)) != len(codes):
        errors += fail('duplicate 番号')
    else:
        print('  OK  番号 unique')
    if any(not c.strip() for c in codes):
        errors += fail('empty 番号')
    else:
        print('  OK  番号 non-empty')
    if codes != sorted(codes):
        errors += fail('rows not sorted by 番号')
    else:
        print('  OK  sorted ascending')

    # ---- 3. column set ---------------------------------------------------
    print('=== 3. COLUMN SET ===')
    # The published file must contain exactly the pinned columns, in order.
    EXPECTED = ['code', 'title', 'title_zh', 'actors', 'date', 'maker',
                'cover', 'url', 'score', 'votes', 'links', 'shot',
                'added_at', 'director']
    if header == EXPECTED:
        print(f'  OK  exactly the published columns ({len(EXPECTED)})')
    else:
        errors += fail(f'column set mismatch:\n      got      {header}\n'
                       f'      expected {EXPECTED}')

    # ---- 4. value sanity -------------------------------------------------
    print('=== 4. VALUE SANITY ===')
    bad_date = [r['code'] for r in rows
                if (r.get('date') or '').strip()
                and not (RE_ISO.match(r['date'])
                         and MIN_DATE.isoformat() <= r['date'] <= MAX_DATE.isoformat())]
    if bad_date:
        errors += fail(f'{len(bad_date)} bad date values, e.g. {bad_date[:5]}')
    else:
        print('  OK  date values are sane ISO dates')

    bad_added = [r['code'] for r in rows
                 if (r.get('added_at') or '').strip()
                 and not (RE_ISO.match(r['added_at'])
                          and MIN_DATE.isoformat() <= r['added_at'] <= MAX_DATE.isoformat())]
    if bad_added:
        errors += fail(f'{len(bad_added)} bad added_at values, e.g. {bad_added[:5]}')
    else:
        print('  OK  added_at values are sane ISO dates')

    bad_score = [r['code'] for r in rows
                 if (r.get('score') or '').strip()
                 and not (r['score'].replace('.', '', 1).isdigit()
                          and 0 <= float(r['score']) <= 5)]
    if bad_score:
        errors += fail(f'{len(bad_score)} out-of-range score values, e.g. {bad_score[:5]}')
    else:
        print('  OK  score in [0,5]')

    bad_votes = [r['code'] for r in rows
                 if (r.get('votes') or '').strip() and not r['votes'].isdigit()]
    if bad_votes:
        errors += fail(f'{len(bad_votes)} bad votes values, e.g. {bad_votes[:5]}')
    else:
        print('  OK  votes are non-negative integers')

    bad_links = []
    for r in rows:
        for lk in split_links(r.get('links') or ''):
            lk = lk.strip()
            if not lk:
                continue
            if not (RE_ED2K.match(lk) or RE_MAGNET.match(lk)):
                bad_links.append((r['code'], lk[:40]))
    if bad_links:
        errors += fail(f'{len(bad_links)} unparsable links, e.g. {bad_links[:3]}')
    else:
        print('  OK  all links parse as ed2k / magnet')

    ctrl = [r['code'] for r in rows
            if any(RE_CTRL.search(r.get(c) or '') for c in header)]
    if ctrl:
        errors += fail(f'{len(ctrl)} rows contain control characters, e.g. {ctrl[:5]}')
    else:
        print('  OK  no control characters')

    # title_zh is the Chinese column: it must not carry a Japanese title.
    kana = [r['code'] for r in rows
            if RE_KANA.search(r.get('title_zh') or '')]
    if kana:
        errors += fail(f'{len(kana)} rows have Japanese kana in title_zh, '
                       f'e.g. {kana[:5]}')
    else:
        print('  OK  title_zh carries no Japanese kana')

    # ---- 5. coverage ------------------------------------------------------
    print('=== 5. COVERAGE ===')
    n = len(rows)
    for c in header:
        cov = sum(1 for r in rows if (r.get(c) or '').strip()) / n
        need = MIN_COVERAGE.get(c, 0.0)
        flag = 'OK ' if cov >= need else 'FAIL'
        if cov < need:
            errors += fail(f'{c} coverage {cov:.1%} below required {need:.1%}')
        else:
            print(f'  OK  {c:<12} {cov:.1%} (min {need:.1%})')

    # ---- 6. no secrets ----------------------------------------------------
    print('=== 6. NO SECRETS / LOCAL DETAILS ===')
    if RE_SECRET.search(text):
        errors += fail('credential-shaped string found in the published file')
    else:
        print('  OK  no credential-shaped strings')
    if RE_LOCAL_PATH.search(text) or RE_LAN_IP.search(text):
        errors += fail('local infrastructure details found in the published file')
    else:
        print('  OK  no local paths or LAN addresses')

    print()
    if errors:
        print(f'VALIDATION FAILED with {errors} problem(s)')
        return 1
    print('VALIDATION PASSED')
    return 0


if __name__ == '__main__':
    sys.exit(main())
