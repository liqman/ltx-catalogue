#!/usr/bin/env python3
"""De-duplicate rows that point at the same file, using the magnet/ed2k identity.

The catalogue can carry the same work under several 番号 spellings, because
different upstreams format the code differently:

    200GANA-2482   GANA-2482
    259LUXU-1024   LUXU-1024
    ABF-048        ABF-48
    428SUKE-065    SUKE-65

Those are not different works -- they point at the same file.  The file
identity is the ground truth:

    ed2k    -> (size, md4)
    magnet  -> btih hash

Rows that share a file identity are the same work, so they are merged into
one row.  The surviving row keeps the *richest* value of every column (the
non-empty one; on a tie the longer / better-formed one), and the links of
all merged rows are unioned.  The 番号 kept is the most specific one (the one
that carries a year prefix wins over the bare form), because that is the
form the upstream catalogue uses.

The result is sorted by the surviving 番号 and keeps the master's byte
format: UTF-8 BOM, CRLF, trailing CRLF, csv.QUOTE_MINIMAL.

Usage
  python3 dedupe_by_magnet.py --src data/ltx_catalogue.csv \
      --out data/ltx_catalogue.csv [--report data/dedupe_report.json]
"""
import argparse
import csv
import io
import json
import os
import re
from collections import defaultdict

RE_ED2K = re.compile(r'^ed2k://\|file\|([^|]*)\|(\d+)\|([0-9A-Fa-f]{32})')
RE_MAG = re.compile(r'btih:([0-9A-Za-z]{32,64})')
RE_YEAR_PREFIX = re.compile(r'^\d{2,3}(?=[A-Z])')
RE_NUM = re.compile(r'^(.*?)-(\d+)$')
KANA = re.compile(r'[ぁ-ゟァ-ヿ]')


def split_links(value):
    """Split a ` | ` joined cell into links.

    An ed2k URL is itself pipe-delimited, so split only on the separator that
    precedes the start of a new link.
    """
    if not value:
        return []
    return [p.strip() for p in
            re.split(r'\s*\|\s*(?=ed2k://|magnet:\?)', value) if p.strip()]


def identity(link):
    """File identity of a link: (kind, key...)."""
    m = RE_ED2K.match(link)
    if m:
        return ('ed2k', m.group(2), m.group(3).lower())
    m = RE_MAG.search(link)
    if m:
        return ('magnet', m.group(1).lower())
    return ('raw', link)


def norm_code(code):
    """Strip the year prefix and the zero padding from a 番号.

    `200GANA-2482` -> `GANA-2482`   `ABF-048` -> `ABF-48`
    """
    c = code.strip().upper()
    c = RE_YEAR_PREFIX.sub('', c)
    m = RE_NUM.match(c)
    if m:
        c = f'{m.group(1)}-{int(m.group(2))}'
    return c


def code_specificity(code):
    """Higher = more specific 番号 spelling (a year prefix makes it specific)."""
    c = code.strip().upper()
    return (1 if RE_YEAR_PREFIX.match(c) else 0, len(c))


def better(a, b):
    """Pick the better of two cell values.

    Non-empty wins.  On a tie the *Chinese* title wins over the Japanese one,
    because `title_zh` must stay Chinese: the same work often reaches the
    catalogue under two spellings, one of which still carries the Japanese
    original in that column.
    """
    if not (a or '').strip():
        return b
    if not (b or '').strip():
        return a
    ka = bool(KANA.search(a))
    kb = bool(KANA.search(b))
    if ka != kb:
        # the kana-free value is the better one
        return b if ka else a
    return a if len(a) >= len(b) else b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--report', default=None)
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.src, encoding='utf-8-sig')))
    header = list(rows[0].keys())
    n0 = len(rows)

    # ---- group rows by shared file identity ----------------------------
    # A row may expose several links; rows are grouped by any shared identity.
    parent = list(range(len(rows)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    ident_owner = {}
    row_idents = []
    for i, r in enumerate(rows):
        idents = []
        for lk in split_links(r.get('links') or ''):
            ident = identity(lk)
            idents.append(ident)
            if ident in ident_owner:
                union(i, ident_owner[ident])
            else:
                ident_owner[ident] = i
        row_idents.append(idents)

    groups = defaultdict(list)
    for i in range(len(rows)):
        groups[find(i)].append(i)

    # ---- merge each group ------------------------------------------------
    merged = []
    for _, idxs in groups.items():
        if len(idxs) == 1:
            merged.append(dict(rows[idxs[0]]))
            continue
        # the surviving 番号 is the most specific one in the group
        best_code = max((rows[i]['code'] for i in idxs),
                        key=lambda c: code_specificity(c))
        out = dict(rows[idxs[0]])
        out['code'] = best_code
        for col in header:
            if col in ('code', 'links'):
                continue
            for i in idxs:
                out[col] = better(out.get(col, ''), rows[i].get(col, ''))
        # union the links, keeping the order of first appearance
        seen = set()
        links = []
        for i in idxs:
            for lk in split_links(rows[i].get('links') or ''):
                k = identity(lk)
                if k in seen:
                    continue
                seen.add(k)
                links.append(lk)
        out['links'] = ' | '.join(links)
        merged.append(out)

    merged.sort(key=lambda r: r.get('code', ''))

    # ---- write ------------------------------------------------------------
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    buf = io.StringIO(newline='')
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(header)
    for r in merged:
        w.writerow([r.get(c, '') for c in header])
    with open(args.out, 'wb') as f:
        f.write(b'\xef\xbb\xbf')
        f.write(buf.getvalue().encode('utf-8'))

    dup_groups = {k: v for k, v in groups.items() if len(v) > 1}
    print(f'rows in      : {n0}')
    print(f'rows out     : {len(merged)}')
    print(f'merged away  : {n0 - len(merged)}')
    print(f'dupe groups  : {len(dup_groups)}')

    # report what was merged
    report = []
    for _, idxs in sorted(dup_groups.items()):
        codes = sorted(rows[i]['code'] for i in idxs)
        report.append({
            'codes': codes,
            'kept': max(codes, key=code_specificity),
            'normalised': sorted({norm_code(c) for c in codes}),
        })
    for r in report[:15]:
        print(f"  {r['kept']:<16} <- {', '.join(c for c in r['codes'] if c != r['kept'])}")
    if len(report) > 15:
        print(f'  ... and {len(report) - 15} more')

    # residual cross-row duplicates (same identity still on two rows)
    ids2 = defaultdict(set)
    for r in merged:
        for lk in split_links(r.get('links') or ''):
            ids2[identity(lk)].add(r['code'])
    residual = {k: v for k, v in ids2.items() if len(v) > 1}
    print(f'residual identities on >1 row: {len(residual)}')
    for k, v in list(residual.items())[:5]:
        print('  ', k[0], sorted(v))

    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump({'rows_in': n0, 'rows_out': len(merged),
                       'merged_groups': report,
                       'residual_duplicates': len(residual)},
                      f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
