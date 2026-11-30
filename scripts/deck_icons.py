"""Limitless Pokemon sprites for decks: where they come from and how charts carry them.

Trainer Hill names each deck's Limitless icons itself (`deck_icons` on matchup rows,
`icons` on the archetype breakdown), so nothing here lists Pokemon by hand. Sprites are
Limitless's own (r2.limitlesstcg.net), cached on disk and shipped beside the page as
`sprites/<name>.png`: one file per sprite, referenced by every chart and table, instead of
being inlined into 150 figures.

Charts: `tag_deck_axes(fig, icons_by_label)` marks each axis whose categories are decks,
records which sprites each category gets in `layout.meta.deckIcons`, and reserves room
beside the tick labels (`ticklabelstandoff`). The page script draws the sprites into that
room after every redraw, in pixels, so they follow resizes, tab switches and view toggles.
Nothing in a trace changes.
"""
from __future__ import annotations

import glob
import re
import json
import shutil
from pathlib import Path

SPRITE_URL = 'https://r2.limitlesstcg.net/pokemon/gen9/{}.png'
ICON_PX = 20          # sprite box on a deck axis, before the page shrinks it to fit a crowded axis
ICON_GAP = 2


def parse_icons(value):
    """Trainer Hill sends icons as a list, or sometimes as one space-separated string."""
    if not value:
        return []
    return value.split() if isinstance(value, str) else [str(v) for v in value]


def icons_from_api_cache(cache_dir):
    """{deck_id: [sprite name, ...]} from every cached Trainer Hill response in `cache_dir`.

    A deck's icons do not depend on the window or source, so the first non-empty list wins.
    """
    icons = {}

    def put(deck_id, value):
        ic = parse_icons(value)
        if deck_id and ic and deck_id not in icons:
            icons[deck_id] = ic

    for f in sorted(glob.glob(str(Path(cache_dir) / 'meta_matchups__*.json'))):
        res = json.loads(Path(f).read_text(encoding='utf-8')).get('result') or {}
        for d in res.get('matchups') or []:
            put(d.get('deck_id'), d.get('deck_icons'))
            for o in d.get('matchups') or []:
                put(o.get('deck_id'), o.get('deck_icons'))
    for f in sorted(glob.glob(str(Path(cache_dir) / 'deck_archetype_breakdown__*.json'))):
        res = json.loads(Path(f).read_text(encoding='utf-8')).get('result') or {}
        for a in res.get('archetypes') or []:
            put(a.get('id'), a.get('icons'))
    return icons


def ensure_sprites(names, sprite_dir, refresh=False):
    """Download any missing sprite into `sprite_dir`; return (available, missing) name sets.

    A name Limitless has no sprite for (e.g. `substitute`) lands in `missing`, so callers
    drop it rather than drawing a broken image.
    """
    import requests
    sprite_dir = Path(sprite_dir)
    sprite_dir.mkdir(parents=True, exist_ok=True)
    have, missing = set(), set()
    for n in sorted(set(names)):
        p = sprite_dir / f'{n}.png'
        if refresh or not p.exists():
            try:
                r = requests.get(SPRITE_URL.format(n), timeout=30)
            except requests.RequestException:
                r = None
            if r is None or r.status_code != 200 or not r.content.startswith(b'\x89PNG'):
                missing.add(n)
                continue
            p.write_bytes(r.content)
        have.add(n)
    return have, missing


def ship_sprites(names, sprite_dir, dest_dir):
    """Copy exactly these sprites into `dest_dir`; any other .png there is removed,
    so a sprite no deck uses any more never ships. Nothing but .png files is touched."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    keep = {f'{n}.png' for n in names}
    for p in dest_dir.glob('*.png'):
        if p.name not in keep:
            p.unlink()
    for n in sorted(set(names)):
        shutil.copy2(Path(sprite_dir) / f'{n}.png', dest_dir / f'{n}.png')
    return len(keep)


PAGE_CSS = """
.deck-ico { width: 20px; height: 20px; vertical-align: middle; margin-right: 2px;
            image-rendering: auto; flex: none; }
.deck-ico:last-of-type { margin-right: 6px; }
"""


def label_icon_map(decks, short_names, icons_by_deck, family_of, family_names, use_rate):
    """{label: [sprite, ...]} for every label a deck or deck family is shown under.

    A deck appears under its short name and its title-cased slug; a family under its
    display name, with the icons of the deck sharing the family's slug (Limitless names a
    family after that deck), else of its most-played member.

    Returns (map, clashes). Decks are placed first: a family label that equals a deck label
    with different icons keeps the deck's and is listed in `clashes` -- the label is the
    same text on the page, so it cannot carry two sets.
    """
    out, clashes = {}, []

    def put(label, icons):
        if not label or not icons:
            return
        if label in out:
            if out[label] != icons:
                clashes.append((label, out[label], icons))
            return
        out[label] = icons

    for d in decks:
        ic = icons_by_deck.get(d, [])
        put(short_names.get(d, d), ic)
        put(d.replace('-', ' ').title(), ic)
    members = {}
    for d in decks:
        members.setdefault(family_of.get(d, d), []).append(d)
    for fam, ms in members.items():
        lead = fam if fam in ms else max(ms, key=lambda d: (use_rate.get(d) or 0, d))
        put(family_names.get(fam, fam.replace('-', ' ').title()), icons_by_deck.get(lead, []))
    return out, clashes


# -- charts ------------------------------------------------------------------

def _axis_name(ref, letter):
    """'y2' -> 'yaxis2', None/'y' -> 'yaxis'."""
    ref = ref or letter
    return f'{letter}axis{ref[1:]}'


def _plain(label):
    """Tick text without markup, as the page script reads it back."""
    return re.sub(r'<[^>]+>', '', str(label)).strip()


def _category_values(trace, letter):
    """String category values a trace places on its x or y axis (empty if numeric)."""
    vals = getattr(trace, letter, None)
    if vals is None:
        return []
    try:
        vals = list(vals)
    except TypeError:
        return []
    if vals and isinstance(vals[0], (list, tuple)):       # multicategory: not a deck axis
        return []
    return [v for v in vals if isinstance(v, str)]


def _outer_axis(fig, ax):
    """True when `ax`'s labels face the figure margin, not a neighbouring subplot.

    Room for sprites is made by pushing the labels away from the axis; automargin can
    grow the outer margin for that, but an axis between two subplots would push its labels
    into its neighbour. Default sides only (y labels left, x labels below), which is what
    this dashboard uses.
    """
    letter = ax[0]
    other = 'x' if letter == 'y' else 'y'
    spec = fig.layout[ax]
    if spec.side not in (None, 'left' if letter == 'y' else 'bottom'):
        return False
    anchor = spec.anchor if spec.anchor not in (None, 'free') else other
    counter = fig.layout[_axis_name(anchor, other)]
    domain = counter.domain or (0, 1)
    return domain[0] <= 0.01


def tag_deck_axes(fig, icons_by_label, min_share=0.6):
    """Mark the deck axes of `fig` for the page's icon script; returns the axes tagged.

    An axis counts as a deck axis when at least `min_share` of its tick labels are deck
    labels: its string categories, or its `ticktext` when it labels numeric positions.
    Only labels with icons are recorded; the rest keep plain text. Deck names that are
    marker text or hover text (scatter labels) are not tick labels and are left alone.
    """
    per_axis = {}
    for tr in fig.data:
        if tr.type in ('table', 'pie', 'sankey', 'parcoords'):
            continue
        for letter in ('x', 'y'):
            ax = _axis_name(getattr(tr, f'{letter}axis', None), letter)
            per_axis.setdefault(ax, set()).update(_category_values(tr, letter))
    for ax, spec in fig.layout.to_plotly_json().items():
        if ax[:5] in ('xaxis', 'yaxis') and isinstance(spec, dict) and spec.get('ticktext'):
            per_axis[ax] = {_plain(t) for t in spec['ticktext']}

    tagged = {}
    for ax, cats in per_axis.items():
        if not cats or not _outer_axis(fig, ax):
            continue
        known = [c for c in cats if c in icons_by_label]
        if len(known) < min_share * len(cats):
            continue
        tagged[ax] = {c: icons_by_label[c] for c in known if icons_by_label[c]}
    tagged = {ax: m for ax, m in tagged.items() if m}
    if not tagged:
        return {}

    for ax, m in tagged.items():
        n = max(len(v) for v in m.values())
        fig.layout[ax].ticklabelstandoff = n * (ICON_PX + ICON_GAP) + 4
        fig.layout[ax].automargin = True
    fig.update_layout(meta={**(fig.layout.meta or {}), 'deckIcons': tagged})
    return tagged


def icon_html(sprites, cls='deck-ico'):
    """`<img>` tags for an HTML cell; empty when the deck has no sprites."""
    return ''.join(f'<img class="{cls}" src="sprites/{s}.png" alt="" loading="lazy">' for s in sprites)


# Drawn in the page. Positions come from Plotly's own axis objects (_offset, l2p,
# _categories), which this pinned Plotly (2.35.2) exposes; the reserved gap is the same
# formula as tag_deck_axes, so sprites sit between the labels and the axis line.
PAGE_JS = """
// Deck sprites on chart axes. scripts/deck_icons.py tags each deck axis in
// layout.meta.deckIcons = {axisName: {category: [sprite, ...]}} and reserves room beside
// its tick labels; this draws the sprites into that room after every redraw.
var DECK_ICON_PX = %(px)d, DECK_ICON_GAP = %(gap)d;
function drawDeckIcons(gd) {
  var cfg = gd.layout && gd.layout.meta && gd.layout.meta.deckIcons;
  var fl = gd._fullLayout;
  if (!cfg || !fl) return;
  gd.querySelectorAll('g.deck-icons').forEach(function(g) { g.remove(); });
  if (!gd.offsetParent) return;                   // hidden tab: drawn again when it opens
  var svg = gd.querySelector('.main-svg');
  var box = svg.getBoundingClientRect();
  var NS = 'http://www.w3.org/2000/svg';
  var layer = document.createElementNS(NS, 'g');
  layer.setAttribute('class', 'deck-icons');
  Object.keys(cfg).forEach(function(axName) {
    var ax = fl[axName], map = cfg[axName];
    if (!ax || !ax._offset) return;
    var isY = axName.charAt(0) === 'y';
    var isCat = ax.type === 'category' && ax._categories;
    // Tick spacing in px: one category, or the closest pair of labelled positions.
    var vals = isCat ? [0, 1] : (ax.tickvals || []).slice().sort(function(a, b) { return a - b; });
    var step = DECK_ICON_PX + 2;
    for (var k = 1; k < vals.length; k++) {
      var gap = Math.abs(ax.l2p(vals[k]) - ax.l2p(vals[k - 1]));
      if (gap > 0 && (k === 1 || gap < step)) step = gap;
    }
    var size = Math.max(8, Math.min(DECK_ICON_PX, step - 2));
    var most = 1;                                 // icons reserved per label on this axis
    Object.keys(map).forEach(function(c) { most = Math.max(most, map[c].length); });
    gd.querySelectorAll('g.' + ax._id + 'tick').forEach(function(tick) {
      var d = tick.__data__, text = tick.querySelector('text');
      if (!d || !text) return;
      var cat = isCat ? ax._categories[Math.round(d.x)] : String(d.text || '').replace(/<[^>]+>/g, '').trim();
      var sprites = map[cat];
      if (!sprites || !sprites.length) return;
      var r = text.getBoundingClientRect();
      if (!r.width) return;
      var c = ax._offset + ax.l2p(d.x);           // tick centre along the axis, in svg px
      sprites.forEach(function(s, i) {
        var img = document.createElementNS(NS, 'image');
        img.setAttribute('href', 'sprites/' + s + '.png');
        img.setAttribute('width', size);
        img.setAttribute('height', size);
        if (isY) {                                // left of the axis, right of the label
          img.setAttribute('x', r.right - box.left + 3 + i * (size + DECK_ICON_GAP));
          img.setAttribute('y', c - size / 2);
        } else {                                  // below the axis, above the label, stacked from the axis down
          img.setAttribute('x', c - size / 2);
          img.setAttribute('y', r.top - box.top - 3 - (most - i) * (size + DECK_ICON_GAP));
        }
        layer.appendChild(img);
      });
    });
  });
  svg.appendChild(layer);
}
function bindDeckIcons() {
  document.querySelectorAll('.js-plotly-plot').forEach(function(gd) {
    if (!gd.layout || !gd.layout.meta || !gd.layout.meta.deckIcons) return;
    if (!gd._iconBound) {
      gd._iconBound = true;
      gd.on('plotly_afterplot', function() { drawDeckIcons(gd); });
    }
    drawDeckIcons(gd);
  });
}
window.addEventListener('load', bindDeckIcons);
""" % {'px': ICON_PX, 'gap': ICON_GAP}
