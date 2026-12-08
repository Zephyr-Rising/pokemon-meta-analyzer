"""The refresh must never deploy unless every build step passed and the page is dated today.

    python scripts/test_refresh_site.py
"""
import datetime as dt
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refresh_site as rs  # noqa: E402

TODAY = dt.date(2026, 12, 7)
PAGE_TODAY = '<span class="through">Data through 7 Dec 2026</span>'
PAGE_OLD = '<span class="through">Data through 6 Dec 2026</span>'


def harness(page=PAGE_TODAY, fail_at=None, live_fails=False):
    """Run the pipeline with fake steps; returns (ran step names, exception or None, state)."""
    ran, state = [], {}

    def run(name, args, log):
        ran.append(name)
        if name == fail_at:
            raise rs.StepFailed(f'{name} failed (exit 1)')
        if name == 'notebook' and page is not None:      # the notebook is what writes the page
            (rs.DIST / 'index.html').write_text(page, encoding='utf-8')

    def live(log):
        ran.append('live')
        if live_fails:
            raise rs.StepFailed('live check')

    with tempfile.TemporaryDirectory() as tmp:
        rs.DIST = Path(tmp)
        (rs.DIST / 'index.html').write_text(PAGE_TODAY, encoding='utf-8')   # yesterday's good build, same date
        try:
            rs.pipeline(io.StringIO(), today=TODAY, run=run, live=live, state=state)
            return ran, None, state
        except rs.StepFailed as e:
            return ran, e, state


def test_success_deploys_and_confirms():
    ran, err, state = harness()
    assert err is None and ran[-2:] == ['deploy', 'live'] and state['deployed'], ran


def test_any_failed_step_stops_before_deploy():
    for step, _ in rs.BUILD_STEPS:
        ran, err, state = harness(fail_at=step)
        assert err is not None and 'deploy' not in ran and not state.get('deployed'), (step, ran)
        assert ran[-1] == step, (step, ran)       # nothing after the failure ran


def test_stale_page_is_not_deployed():
    ran, err, _ = harness(page=PAGE_OLD)
    assert err is not None and 'freshness' in str(err) and 'deploy' not in ran, ran


def test_leftover_page_is_not_reused():
    # The notebook "succeeds" without writing a page: the old dist/index.html (dated today!)
    # must have been removed, so this fails instead of shipping it.
    ran, err, _ = harness(page=None)
    assert err is not None and 'missing' in str(err) and 'deploy' not in ran, ran


def test_live_failure_reports_deployed():
    ran, err, state = harness(live_fails=True)
    assert err is not None and state['deployed'], ran


def test_data_through_parse():
    assert rs.data_through(PAGE_TODAY) == TODAY
    assert rs.data_through('<b>no stamp</b>') is None


def test_confirm_live_matches_and_times_out():
    with tempfile.TemporaryDirectory() as tmp:
        rs.DIST = Path(tmp)
        for f in rs.LIVE_PAGES:
            (rs.DIST / f).write_bytes(f'build {f}'.encode())
        served = {rs.SITE + p: f'build {f}'.encode() for f, p in rs.LIVE_PAGES.items()}
        rs.confirm_live(io.StringIO(), wait_s=0, fetch=served.__getitem__)
        served[rs.SITE] = b'old build'
        try:
            rs.confirm_live(io.StringIO(), wait_s=0, fetch=served.__getitem__)
        except rs.StepFailed as e:
            assert 'index.html' in str(e)
        else:
            raise AssertionError('a stale live page passed')


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        t()
        print(f'ok  {t.__name__}')
    print(f'{len(tests)} passed')
