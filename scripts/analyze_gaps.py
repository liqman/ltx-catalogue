#!/usr/bin/env python3
"""Analyse the coverage gaps for the published column subset.

For every column in the target letter set, count how many rows are empty and
break the empties down by *why* they are empty, so a fill run can target the
real holes instead of blindly scraping.

Categories per empty cell:
  site-empty      the upstream site itself has no value for that field
  not-on-site     the row is not in the site catalogue at all (xlsx-only row)
  upstream-pending the site marks the row as pending / waiting
"""
import csv
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    HERE, '..', 'deliverables', 'ltxlib_20261219.csv')
SITE = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    HERE, '..', 'ltx', 'raw_items.json')

# A..K, N, Q, R  ->  code,title,title_zh,actors,date,maker,cover,url,score,
#                    votes,links,shot,added_at,director
LETTERS = 'ABCDEFGHIJK' + 'N' + 'QR'


def letter_set(header):
    """Map spreadsheet letters onto the columns that actually exist."""
    out = []
    for i, name in enumerate(header):
        L = chr(ord('A') + i)
        if L in LETTERS:
            out.append((L, name))
    return out


def main():
    rows = list(csv.DictReader(open(SRC, encoding='utf-8-sig')))
    header = list(rows[0].keys())
    site = {i['code']: i for i in json.load(open(SITE))}
    pairs = letter_set(header)

    print(f'source : {SRC}')
    print(f'rows   : {len(rows)}')
    print(f'site   : {len(site)} items')
    print()
    print(f'{"L":<3}{"column":<15}{"filled":>13}{"empty":>8}   reasons')
    report = {}
    for L, name in pairs:
        empty_rows = [r for r in rows if not (r[name] or '').strip()]
        reasons = Counter()
        for r in empty_rows:
            s = site.get(r['code'])
            if s is None:
                reasons['not-on-site'] += 1
                continue
            if s.get('pending') or s.get('waiting'):
                reasons['upstream-pending'] += 1
                continue
            if not str(s.get(name) or '').strip():
                reasons['site-empty'] += 1
            else:
                reasons['site-has-value(!)'] += 1
        report[name] = {
            'filled': len(rows) - len(empty_rows),
            'empty': len(empty_rows),
            'reasons': dict(reasons),
        }
        print(f'{L:<3}{name:<15}{len(rows)-len(empty_rows):>7}/{len(rows):<5}'
              f'{len(empty_rows):>8}   {dict(reasons)}')

    json.dump(report, open(os.path.join(HERE, 'gap_report.json'), 'w'),
              ensure_ascii=False, indent=1)
    print()
    print('wrote gap_report.json')


if __name__ == '__main__':
    main()
