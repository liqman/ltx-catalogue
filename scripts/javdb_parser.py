#!/usr/bin/env python3
"""Parse a javdb detail page into the fields the published CSV needs.

The detail page (`https://javdb.com/v/<vid>`) renders its metadata as a
sequence of `<div class="panel-block">` entries inside
`nav.panel.movie-panel-info`.  Each block starts with a `<strong>` label and
carries the value in `<span class="value">`:

    <div class="panel-block">
      <strong>日期:</strong>
      &nbsp;<span class="value">2007-05-13</span>
    </div>

Labels seen on the page (traditional Chinese UI):
    番號  date 日期  時長  片商  發行  系列  評分  類別  演員  導演

The visible title is the `<h2>` block:
    <h2 class="title is-4">
      <strong>KRMV-279 </strong>          <- the 番号
      <strong class="current-title">…</strong>  <- the title
    </h2>
When javdb has a Chinese title the `<h2>` holds the Chinese one and the
Japanese original sits in `<span class="origin-title">`; when there is no
Chinese title the `<h2>` holds the Japanese original.  That is the same rule
the upstream site follows.

This module is import-safe: `parse_detail(html)` takes a page body and
returns a plain dict.
"""
import re

RE_TAG = re.compile(r'<[^>]+>')
RE_WS = re.compile(r'[\s　]+')

# The metadata panel: every "<strong>label:</strong> ... <span class="value">…"
RE_BLOCK = re.compile(
    r'<div class="panel-block">(.*?)</div>', re.S)
RE_LABEL = re.compile(r'<strong>\s*([^<:：]+)\s*[:：]?\s*</strong>(.*?)(?=<div class="panel-block"|$)',
                      re.S)
RE_VALUE = re.compile(r'<span class="value">(.*?)</span>', re.S)
RE_H2 = re.compile(r'<h2[^>]*>(.*?)</h2>', re.S)
RE_CURRENT = re.compile(r'<strong class="current-title">(.*?)</strong>', re.S)
RE_ORIGIN = re.compile(r'<span[^>]*class="[^"]*origin-title[^"]*"[^>]*>(.*?)</span>', re.S)
RE_CODE = re.compile(r'<strong>\s*([A-Z0-9]+-\d+)\s*</strong>')
RE_ACTOR = re.compile(r'<a class="actor-female"[^>]*>([^<]+)</a>')
RE_SCORE = re.compile(r'([\d.]+)\s*分')
RE_VOTES = re.compile(r'由\s*(\d+)\s*人評價')
RE_COVER = re.compile(r'<img class="video-cover"[^>]*src="([^"]+)"')
RE_DATE = re.compile(r'\b(\d{4}-\d{2}-\d{2})\b')


def _text(h):
    """Strip tags and collapse whitespace."""
    if not h:
        return ''
    t = RE_TAG.sub(' ', h)
    t = (t.replace('&nbsp;', ' ').replace('&amp;', '&')
          .replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"'))
    return RE_WS.sub(' ', t).strip()


def _blocks(html):
    """Return {label: raw_value_html} for every metadata panel block."""
    out = {}
    m = RE_BLOCK.search(html)
    region = html[m.start():] if m else html
    for bm in RE_BLOCK.finditer(region):
        chunk = bm.group(1)
        lm = RE_LABEL.search(chunk)
        if not lm:
            continue
        label = lm.group(1).strip()
        vm = RE_VALUE.search(lm.group(2))
        raw = vm.group(1) if vm else lm.group(2)
        out.setdefault(label, raw)
    return out


def parse_detail(html, vid=None):
    """Extract the publishable fields from a javdb detail page."""
    out = {}
    if not html:
        return out

    blocks = _blocks(html)

    # ---- title / title_zh -------------------------------------------
    h2 = RE_H2.search(html)
    h2raw = h2.group(1) if h2 else ''
    zh = RE_CURRENT.search(h2raw)
    origin = RE_ORIGIN.search(html)
    if origin:
        # javdb has a Chinese title: <h2> = Chinese, origin-title = Japanese
        out['title'] = _text(origin.group(1))
        out['title_zh'] = _text(zh.group(1)) if zh else _text(h2raw)
    elif zh:
        out['title'] = _text(zh.group(1))
        out['title_zh'] = ''
    else:
        out['title'] = _text(h2raw)
        out['title_zh'] = ''

    # the 番号 is the first <strong> of the h2
    cm = RE_CODE.search(h2raw)
    if cm:
        out['code'] = cm.group(1)

    # ---- panel values ----------------------------------------------
    for label, raw in blocks.items():
        val = _text(raw)
        if not val:
            continue
        if label.startswith('日期'):
            out['date'] = val
        elif label.startswith('片商'):
            out['maker'] = val
        elif label.startswith('導演'):
            out['director'] = val
        elif label.startswith('演員'):
            out['_actors_raw'] = raw

    if 'date' not in out:
        dm = RE_DATE.search(html)
        if dm:
            out['date'] = dm.group(1)

    acts = [_text(a) for a in RE_ACTOR.findall(html)]
    if acts:
        out['actors'] = acts

    sm = RE_SCORE.search(blocks.get('評分', ''))
    if sm:
        out['score'] = sm.group(1)
    vm = RE_VOTES.search(blocks.get('評分', ''))
    if vm:
        out['votes'] = vm.group(1)

    cm2 = RE_COVER.search(html)
    if cm2:
        out['cover'] = cm2.group(1)

    if vid:
        out['vid'] = vid
        out['url'] = f'https://javdb.com/v/{vid}'
    return out
