"""Checks for scripts/deck_icons.py.   python scripts/test_deck_icons.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import plotly.graph_objects as go  # noqa: E402
from plotly.subplots import make_subplots  # noqa: E402

from deck_icons import label_icon_map, parse_icons, tag_deck_axes  # noqa: E402

LAB = {'A': ['a'], 'B': ['b', 'c'], 'C': ['c']}


def test_parse_icons():
    assert parse_icons('dragapult dusknoir') == ['dragapult', 'dusknoir']
    assert parse_icons(['dragapult']) == ['dragapult']
    assert parse_icons(None) == [] and parse_icons('') == []


def test_outer_axes_only():
    """Two panels: the left ticktext axis is tagged, the inner category axis is not."""
    f = make_subplots(rows=1, cols=2)
    f.add_trace(go.Scatter(x=[1, 2, 3], y=[0, 1, 2]), 1, 1)
    f.update_yaxes(tickmode='array', tickvals=[0, 1, 2], ticktext=['A', '<b>B</b>', 'C'], row=1, col=1)
    f.add_trace(go.Bar(x=[1, 2, 3], y=['A', 'B', 'C'], orientation='h'), 1, 2)
    t = tag_deck_axes(f, LAB)
    assert sorted(t) == ['yaxis'] and t['yaxis']['B'] == ['b', 'c'], t
    assert f.layout.yaxis.ticklabelstandoff == 48 and f.layout.yaxis2.ticklabelstandoff is None


def test_heatmap_both_axes():
    g = go.Figure(go.Heatmap(z=[[1, 2], [3, 4]], x=['A', 'C'], y=['A', 'B']))
    assert sorted(tag_deck_axes(g, LAB)) == ['xaxis', 'yaxis']


def test_non_deck_figures_untouched():
    h = go.Figure(go.Bar(x=['x1', 'x2', 'x3'], y=[1, 2, 3]))
    assert tag_deck_axes(h, LAB) == {} and h.layout.meta is None
    s = go.Figure(go.Scatter(x=[1, 2], y=[3, 4], text=['A', 'B'], mode='markers+text'))
    assert tag_deck_axes(s, LAB) == {} and s.layout.meta is None


def test_existing_meta_kept():
    g = go.Figure(go.Bar(x=[1, 2], y=['A', 'B'], orientation='h'))
    g.update_layout(meta={'deckClick': True})
    tag_deck_axes(g, LAB)
    assert g.layout.meta['deckClick'] is True and 'deckIcons' in g.layout.meta


def test_label_map_family_and_clash():
    decks = ['drag-ex', 'drag-dusk', 'other-x']
    short = {'drag-ex': 'Drag', 'drag-dusk': 'Drag-Dusk', 'other-x': 'Other-X'}
    icons = {'drag-ex': ['dragapult'], 'drag-dusk': ['dragapult', 'dusknoir'], 'other-x': ['x']}
    fam = {'drag-ex': 'drag-ex', 'drag-dusk': 'drag-ex', 'other-x': 'other-x'}
    names = {'drag-ex': 'Dragapult', 'other-x': 'Drag'}      # second family's name clashes with a deck
    use = {'drag-ex': 1.0, 'drag-dusk': 5.0, 'other-x': 1.0}
    m, clashes = label_icon_map(decks, short, icons, fam, names, use)
    # The family named after drag-ex takes drag-ex's icons, not its more-played member's.
    assert m['Dragapult'] == ['dragapult'], m
    assert m['Drag'] == ['dragapult'] and clashes == [('Drag', ['dragapult'], ['x'])], clashes


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok', name)
