#!/usr/bin/env python3
"""Make sure `title_zh` is Chinese for every row that has a title.

`title_zh` is the Chinese column.  Upstream only supplies a Chinese title for
part of the catalogue; the rest is either the Japanese original or empty.  A
Japanese string in that column is a defect, not a translation.

This script therefore:

  * drops a Japanese `title_zh` (the original belongs in `title`)
  * fills an empty `title_zh` with a Chinese translation of `title`
  * only writes a translation that contains Han characters and no kana

Translations come from a cache file (filled by the MT pipeline) and, when
needed, from the Bing/Google engines used elsewhere in this project.

Usage
  python3 ensure_chinese_titles.py --csv data/ltx_catalogue.csv \
      --cache cache/mt_zh.json [--mt-cache /path/mt_cache.json]
"""
import argparse
import csv
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

KANA = re.compile(r'[ぁ-ゟァ-ヿ]')
HAN = re.compile(r'[一-鿿]')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--cache', required=True,
                    help='cache file this script may write into')
    ap.add_argument('--mt-cache', default=None,
                    help='existing translation cache to reuse')
    ap.add_argument('--mt-work', default=None,
                    help='MT helper in the workspace (translate_cn.py)')
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.csv, encoding='utf-8-sig')))
    header = list(rows[0].keys())

    cache = {}
    if os.path.exists(args.cache):
        cache = json.load(open(args.cache, encoding='utf-8'))
    mt_cache = {}
    if args.mt_cache and os.path.exists(args.mt_cache):
        mt_cache = json.load(open(args.mt_cache))

    # ---- 1. drop a Japanese title_zh -----------------------------------
    dropped = 0
    for r in rows:
        if KANA.search(r.get('title_zh') or ''):
            r['title_zh'] = ''
            dropped += 1

    # ---- 2. fill the empty ones -----------------------------------------
    need = [r for r in rows
            if not (r['title_zh'] or '').strip() and (r['title'] or '').strip()]
    translated = 0
    failed = []

    if need:
        translate_one = None
        names = None
        if args.mt_work:
            sys.path.insert(0, args.mt_work)
            try:
                from translate_cn import translate_one as _t, load_names
                translate_one, names = _t, load_names()
            except Exception as e:
                print(f'  MT helper unavailable ({e}); cache only', file=sys.stderr)

        for r in need:
            code = r['code']
            cand = None
            if code in cache and not KANA.search(cache[code]):
                cand = cache[code]
            elif code in mt_cache and not KANA.search(mt_cache[code]):
                cand = mt_cache[code]
            elif translate_one:
                try:
                    cand = translate_one(r['title'].strip(), names)
                except Exception:
                    cand = None
            if cand and not KANA.search(cand) and HAN.search(cand):
                r['title_zh'] = cand
                cache[code] = cand
                translated += 1
            else:
                failed.append(code)

    # ---- 3. write --------------------------------------------------------
    rows.sort(key=lambda r: r.get('code', ''))
    buf = io.StringIO(newline='')
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(header)
    for r in rows:
        w.writerow([r.get(c, '') for c in header])
    os.makedirs(os.path.dirname(os.path.abspath(args.csv)), exist_ok=True)
    with open(args.csv, 'wb') as f:
        f.write(b'\xef\xbb\xbf')
        f.write(buf.getvalue().encode('utf-8'))

    os.makedirs(os.path.dirname(os.path.abspath(args.cache)), exist_ok=True)
    with open(args.cache, 'w', encoding='utf-8') as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)

    kana_left = sum(1 for r in rows if KANA.search(r.get('title_zh') or ''))
    empty_left = sum(1 for r in rows if not (r.get('title_zh') or '').strip())
    print(f'  japanese title_zh dropped : {dropped}')
    print(f'  title_zh filled          : {translated}')
    print(f'  title_zh still Japanese  : {kana_left}')
    print(f'  title_zh still empty     : {empty_left}'
          f'{" (no title at all: " + str(len(failed)) + ")" if failed else ""}')


if __name__ == '__main__':
    main()
