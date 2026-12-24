#!/usr/bin/env python3
"""Generate the project overview README from the published CSV.

Every number in the README is computed from the file that is actually being
published, so the overview can never drift from the artifact it describes.

Usage
  python3 gen_readme.py --csv data/ltx_catalogue.csv --out README.md
"""
import argparse
import csv
import hashlib
import io
import os
import re
from collections import Counter
from datetime import datetime, timezone

COLUMN_DESC = {
    'code': '作品番号（唯一主键）',
    'title': '作品原名（日文或中文，取决于上游）',
    'title_zh': '中文标题',
    'actors': '女优，` | ` 分隔',
    'date': '发行日期，ISO `YYYY-MM-DD`',
    'maker': '片商 / 发行商',
    'cover': '封面图 URL',
    'url': '上游详情页 URL',
    'score': '评分（0–5，两位小数）',
    'votes': '评分人数',
    'links': '下载链接（ed2k / magnet，` | ` 分隔）',
    'shot': '预览截图 URL',
    'added_at': '收录进库日期，ISO `YYYY-MM-DD`',
    'director': '导演',
    'genres': '分类标签',
}

RE_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--source-name', default='Jasna-LTX 资源库')
    ap.add_argument('--source-url', default='https://ltxlib.dpdns.org/')
    args = ap.parse_args()

    rows = list(csv.DictReader(open(args.csv, encoding='utf-8-sig')))
    header = list(rows[0].keys())
    n = len(rows)

    cov = {c: sum(1 for r in rows if (r.get(c) or '').strip()) for c in header}

    dates = sorted(r['date'] for r in rows
                   if RE_DATE.match(r.get('date') or ''))
    dmin = dates[0] if dates else '—'
    dmax = dates[-1] if dates else '—'

    added = sorted(r['added_at'] for r in rows
                   if RE_DATE.match(r.get('added_at') or ''))
    amin = added[0] if added else '—'
    amax = added[-1] if added else '—'

    makers = Counter(r['maker'] for r in rows if (r.get('maker') or '').strip())

    col_table = '\n'.join(
        f'| {i + 1} | `{c}` | {COLUMN_DESC.get(c, "")} | {cov[c]}/{n} '
        f'({cov[c] * 100 // max(1, n)}%) |'
        for i, c in enumerate(header))

    cov_table = '\n'.join(
        f'| `{c}` | {cov[c]} | {n - cov[c]} | {cov[c] * 100 // max(1, n)}% |'
        for c in header)

    top_makers = ', '.join(f'{m} ({k})' for m, k in makers.most_common(8))

    score_empty = n - cov.get('score', 0)
    score_votes0 = sum(1 for r in rows
                       if not (r.get('score') or '').strip()
                       and (r.get('votes') or '').strip() in ('0', ''))

    digest = sha256(args.csv)
    size = os.path.getsize(args.csv)
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')

    md = f"""# LTX 作品目录数据集

Jasna-LTX 资源库作品清单的每日全量快照，按作品番号索引。

> 本文件由定时任务自动生成并推送，最近一次更新 **{now}**。
> 数据来源：{args.source_name} — {args.source_url}

## 这是什么

一个持续维护的作品元数据表：每行一部作品，涵盖番号、标题、发行日期、
片商、女优、导演、评分、封面、预览图与下载链接。仓库每天自动从上游站点
抓取一次全量目录，与上一版做增量合并后重新发布。

数据仅包含作品公开元数据与下载链接索引，不托管任何媒体文件。

## 数据

- **文件**：`{os.path.basename(args.csv)}`
- **行数**：{n}
- **列数**：{len(header)}
- **文件大小**：{size:,} bytes
- **发行日期范围**：{dmin} → {dmax}
- **收录日期范围**：{amin} → {amax}
- **SHA-256**：`{digest}`

### 列说明

| # | 列 | 含义 | 填充率 |
|---|---|---|---|
{col_table}

## 覆盖率明细

| 列 | 非空 | 空值 | 填充率 |
|---|---|---|---|
{cov_table}

### 关于空值

空值分两类，都在下面的分布里如实说明，不做任何编造填充：

- **上游尚未收录**：新作品刚进库时，上游还没抓到这部作品的元数据，
  随每日更新逐步补齐。
- **上游本身没有该字段**：`director` 的空值绝大多数属于这一类——上游
  目录与 javdb 详情页都没有为该作品登记导演，已抽样核对确认，不是抓取
  失败。`score` 同理：上游只给已有投票的作品评分，该列 {score_empty} 个空值里
  {score_votes0} 个的 `votes` 为 0（即上游本来就没有评分）。这类单元格会一直留空。

## 主要片商

{top_makers}

## 重新生成

```bash
python3 scripts/subset_columns.py --src <full.csv> --out data/{os.path.basename(args.csv)}
python3 scripts/fill_fields.py     --src <full.csv> --out data/{os.path.basename(args.csv)}
python3 scripts/gen_readme.py       --csv data/{os.path.basename(args.csv)} --out README.md
```

定时任务每天 08:00 跑一次全量更新，仅在数据实际发生变化时才提交。

## 说明

- `date` 与 `added_at` 统一为 ISO `YYYY-MM-DD` 格式
- `score` 保留两位小数，`votes` 为整数
- 多值字段（`actors`、`links`）以 ` | ` 分隔
- `title_zh` 全部为中文，日文原题保留在 `title`
- 下载链接为 `ed2k://` 与 `magnet:` 两种协议，可能一部作品对应多个文件

## 声明

本仓库仅收录公开作品元数据与第三方链接索引。所有作品版权归各自权利人
所有，本仓库不作任何形式的分发或托管。数据使用者需自行承担相应责任，
并遵守所在地区的法律法规。

数据来源为公开索引站点，转载与使用请注明出处。
"""
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(md)
    print(f'wrote {args.out}')
    print(f'  rows={n} cols={len(header)} sha256={digest}')


if __name__ == '__main__':
    main()
