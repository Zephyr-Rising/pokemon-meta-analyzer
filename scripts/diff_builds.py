"""Diff two dashboard builds for anything a display-only change must not touch.

    python scripts/diff_builds.py BASE_DIR NEW_DIR [--ignore-layout KEY ...] [--ignore-payload-key KEY ...]

Each dir is a `run_notebook.py --out` folder (snapshot.pkl + dashboard.html). Compared:
  * snapshot.pkl  -- every analysis frame and object, exactly
  * figures       -- every Plotly.newPlot call, in page order: trace data exactly, layout
                     exactly except the dotted keys given with --ignore-layout (a key
                     matches at any axis: 'ticklabelstandoff' covers yaxis2.ticklabelstandoff)
  * payloads      -- every `var x = {...};` JSON payload, minus dict keys named with
                     --ignore-payload-key
  * page text     -- the static HTML with scripts, tags and <img> removed

Plot div ids are random per build, so figures are matched by position. Exit 1 on any
difference, printing the first few.
"""
from __future__ import annotations

import argparse
import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_DEC = json.JSONDecoder()


def figures(html):
    """Embedded figures only: `Plotly.newPlot("<div id>", data, layout, config)`. The page's
    own scripts also call newPlot, with variables, and are not figures of the build."""
    out = []
    for m in re.finditer(r'Plotly\.newPlot\(\s*"[^"]*"\s*,', html):
        j = m.end()
        args = []
        for _ in range(3):                  # data, layout, config
            while html[j] in ' \n\r\t,':
                j += 1
            obj, j = _DEC.raw_decode(html, j)
            args.append(obj)
        out.append({'data': args[0], 'layout': args[1]})
    return out


def payloads(html):
    out = {}
    for m in re.finditer(r'\bvar (\w+) = (?=[\[{])', html):
        try:
            out[m.group(1)], _ = _DEC.raw_decode(html, m.end())
        except json.JSONDecodeError:
            pass
    return out


def page_text(html):
    html = re.sub(r'<script\b.*?</script>', ' ', html, flags=re.S)
    html = re.sub(r'<style\b.*?</style>', ' ', html, flags=re.S)
    html = re.sub(r'<[^>]+>', ' ', html)
    return re.sub(r'\s+', ' ', html).strip()


def strip(obj, keys, path=''):
    """Drop dict keys whose own name, or dotted path suffix, is in `keys`."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            p = f'{path}.{k}' if path else k
            bare = re.sub(r'axis\d+', 'axis', p)
            if k in keys or any(bare.endswith(x) for x in keys):
                continue
            out[k] = strip(v, keys, p)
        return out
    if isinstance(obj, list):
        return [strip(v, keys, path) for v in obj]
    return obj


def drop_empty_meta(layout):
    if layout.get('meta') == {}:
        layout = {k: v for k, v in layout.items() if k != 'meta'}
    return layout


def first_diff(a, b, path='$'):
    if type(a) is not type(b):
        return f'{path}: {type(a).__name__} != {type(b).__name__}'
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                return f'{path}.{k}: only in {"new" if k not in a else "base"}'
            d = first_diff(a[k], b[k], f'{path}.{k}')
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f'{path}: length {len(a)} != {len(b)}'
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f'{path}[{i}]')
            if d:
                return d
        return None
    return None if a == b else f'{path}: {str(a)[:80]!r} != {str(b)[:80]!r}'


def same_obj(a, b):
    if isinstance(a, pd.DataFrame) or isinstance(a, pd.Series):
        try:
            (pd.testing.assert_frame_equal if isinstance(a, pd.DataFrame)
             else pd.testing.assert_series_equal)(a, b)
            return True
        except AssertionError:
            return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_obj(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same_obj(x, y) for x, y in zip(a, b))
    if isinstance(a, np.ndarray):
        return isinstance(b, np.ndarray) and np.array_equal(a, b, equal_nan=True)
    try:
        r = a == b
        return bool(r) if not isinstance(r, np.ndarray) else bool(r.all())
    except Exception:
        return repr(a) == repr(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('base')
    ap.add_argument('new')
    ap.add_argument('--ignore-layout', nargs='*', default=[])
    ap.add_argument('--ignore-payload-key', nargs='*', default=[])
    args = ap.parse_args()
    base, new = Path(args.base), Path(args.new)
    problems = []

    sa = pickle.loads((base / 'snapshot.pkl').read_bytes())
    sb = pickle.loads((new / 'snapshot.pkl').read_bytes())
    for k in sorted(set(sa) | set(sb), key=str):
        if k not in sa or k not in sb or not same_obj(sa[k], sb[k]):
            problems.append(f'snapshot: {k} differs')

    ha = (base / 'dashboard.html').read_text(encoding='utf-8')
    hb = (new / 'dashboard.html').read_text(encoding='utf-8')

    fa, fb = figures(ha), figures(hb)
    if len(fa) != len(fb):
        problems.append(f'figures: {len(fa)} != {len(fb)}')
    ign = set(args.ignore_layout)
    for n, (x, y) in enumerate(zip(fa, fb)):
        d = first_diff(x['data'], y['data'], f'fig[{n}].data')
        if d:
            problems.append(d)
        d = first_diff(drop_empty_meta(strip(x['layout'], ign)),
                       drop_empty_meta(strip(y['layout'], ign)), f'fig[{n}].layout')
        if d:
            problems.append(d)

    pa, pb = payloads(ha), payloads(hb)
    ipk = set(args.ignore_payload_key)
    for k in sorted(set(pa) | set(pb)):
        if k not in pa or k not in pb:
            problems.append(f'payload {k}: only in {"new" if k not in pa else "base"}')
            continue
        d = first_diff(strip(pa[k], ipk), strip(pb[k], ipk), f'payload {k}')
        if d:
            problems.append(d)

    ta, tb = page_text(ha), page_text(hb)
    if ta != tb:
        i = next((i for i, (p, q) in enumerate(zip(ta, tb)) if p != q), min(len(ta), len(tb)))
        problems.append(f'page text differs at {i}: {ta[i-40:i+60]!r} vs {tb[i-40:i+60]!r}')

    print(f'{len(fa)} figures, {len(pa)} payloads, {len(sa)} snapshot entries compared')
    for p in problems[:15]:
        print('DIFF', p)
    if problems:
        print(f'{len(problems)} difference(s)')
        sys.exit(1)
    print('identical (within the ignored keys)')


if __name__ == '__main__':
    main()
