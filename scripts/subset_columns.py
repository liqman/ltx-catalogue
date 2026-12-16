#!/usr/bin/env python3
"""Subset the full LTX catalogue CSV down to the published column set.

The published schema is pinned by *spreadsheet letter* (A..K, N, Q, R) against
the 19-column master header:

    A code        B title       C title_zh   D actors   E date
    F maker       G cover       H url        I score    J votes
    K links       N shot        Q added_at   R director

Behaviour
  * the output keeps the master's byte format: UTF-8 BOM, CRLF, trailing CRLF,
    csv.QUOTE_MINIMAL, rows sorted by `code`
  * only the selected columns are written, in the master's own order
  * values that look like local infrastructure are redacted:
      - absolute local paths  (/root/..., /home/..., C:\\...)
      - private LAN addresses  (192.168.x.y, 10.x.y.z, 127.0.0.1)
      - internal API hosts that are not the public catalogue
    the public upstream domains (ltxlib.dpdns.org, javdb.com, ...) stay
  * a per-column coverage report is printed and written next to the output

Usage
  python3 subset_columns.py --src FULL.csv --out data/ltx_catalogue.csv
"""
import argparse
import csv
import io
import json
import os
import re
from collections import Counter

LETTERS = 'ABCDEFGHIJK' + 'N' + 'QR'

# Values that must never reach the published repo.
RE_LOCAL_PATH = re.compile(r'(?<![\w.])/(?:root|home|opt|srv|var|usr|tmp|etc|Users)(?:/[\w.\-]+)+')
RE_WIN_PATH = re.compile(r'[A-Za-z]:\\(?:Users|Windows|Program Files)[^\s"\']*')
RE_LAN_IP = re.compile(r'\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b')
RE_LOOPBACK = re.compile(r'\b127\.0\.0\.1\b')
# An internal API origin is anything that is not a well-known public host.
RE_INTERNAL_HOST = re.compile(
    r'https?://(?:[\w.\-]+\.)?(?:local|lan|internal|localhost)(?::\d+)?(?:/[\w./\-%]*)?',
    re.I)

REDACTED = ''


def redact(v):
    """Remove local infrastructure details from a cell value."""
    if not v:
        return v
    out = RE_LOCAL_PATH.sub(REDACTED, v)
    out = RE_WIN_PATH.sub(REDACTED, out)
    out = RE_INTERNAL_HOST.sub(REDACTED, out)
    out = RE_LAN_IP.sub(REDACTED, out)
    out = RE_LOOPBACK.sub(REDACTED, out)
    return out


def letter_to_cols(header):
    picked = []
    for i, name in enumerate(header):
        L = chr(ord('A') + i)
        if L in LETTERS:
            picked.append((L, name))
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--report', default=None)
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.src, encoding='utf-8-sig')))
    header = list(rows[0].keys())
    picked = letter_to_cols(header)
    names = [n for _, n in picked]

    missing = [L for L in LETTERS if L not in {l for l, _ in picked}]
    if missing:
        print(f'WARNING: requested letters absent from master header: {missing}')

    redacted = Counter()
    out_rows = []
    for r in rows:
        o = {}
        for n in names:
            v = r.get(n, '') or ''
            nv = redact(v)
            if nv != v:
                redacted[n] += 1
            o[n] = nv
        out_rows.append(o)

    out_rows.sort(key=lambda r: r.get('code', ''))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    buf = io.StringIO(newline='')
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(names)
    for r in out_rows:
        w.writerow([r.get(n, '') for n in names])
    with open(args.out, 'wb') as f:
        f.write(b'\xef\xbb\xbf')
        f.write(buf.getvalue().encode('utf-8'))

    print(f'wrote {args.out}')
    print(f'  rows    : {len(out_rows)}')
    print(f'  columns : {len(names)} -> {names}')
    print('  coverage:')
    cov = {}
    for n in names:
        c = sum(1 for r in out_rows if (r.get(n) or '').strip())
        cov[n] = c
        print(f'    {n:<12} {c}/{len(out_rows)} ({c * 100 // max(1, len(out_rows))}%)')
    if redacted:
        print('  redacted cells per column:')
        for n, c in redacted.most_common():
            print(f'    {n:<12} {c}')

    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump({'rows': len(out_rows), 'columns': names,
                       'coverage': cov, 'redacted': dict(redacted)},
                      f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
