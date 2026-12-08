"""Refresh the published site end to end: fetch, build, check, deploy, confirm.

    python scripts/refresh_site.py              # what the daily scheduled task runs
    python scripts/refresh_site.py --no-deploy  # build and check only

Fail-closed: the steps run in order and the first failure stops the run, so the live
site keeps its last good build. Before deploying, the built page must say its data runs
through today; after deploying, the live pages must be byte-identical to the build.
A failure raises a Windows notification and leaves a log in logs/. It also refuses to
start while tracked code has uncommitted changes, so only committed code is built and shipped.

Runs fine from Task Scheduler, which has no conda PATH: children use this interpreter's
python.exe with its environment's folders prepended to PATH.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'dist'
LOGS = ROOT / 'logs'
KEEP_LOGS = 30
SITE = 'https://zephyr-rising.github.io/pokemon-meta-analyzer/'
LIVE_PAGES = {'index.html': '', 'matchups.html': 'matchups.html'}   # dist file -> path on the site
LIVE_WAIT_S = 15 * 60
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

BUILD_STEPS = [
    ('notebook', ['scripts/run_notebook.py']),
    ('phone page', ['scripts/build_phone_matchups.py']),
    ('site', ['scripts/build_site.py']),
    ('preflight', ['scripts/preflight.py']),
]
DEPLOY_STEP = ('deploy', ['scripts/deploy_pages.py'])


class StepFailed(Exception):
    pass


def child_env():
    """PATH that finds this conda env's DLLs and tools, plus the system's node / gh / git."""
    prefix = Path(sys.prefix)
    extra = [prefix, prefix / 'Scripts', prefix / 'Library' / 'bin']
    env = dict(os.environ)
    env['PATH'] = os.pathsep.join([*map(str, extra), env.get('PATH', '')])
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUNBUFFERED'] = '1'
    return env


def python_exe():
    """python.exe even when the task launched pythonw.exe (no console window)."""
    exe = Path(sys.executable)
    console = exe.with_name('python.exe')
    return str(console if console.exists() else exe)


def run_step(name, args, log):
    log.write(f'\n===== {name}: {" ".join(args)}  [{dt.datetime.now():%H:%M:%S}]\n')
    log.flush()
    t0 = time.time()
    rc = subprocess.run([python_exe(), *args], cwd=ROOT, env=child_env(), stdout=log,
                        stderr=subprocess.STDOUT, creationflags=NO_WINDOW).returncode
    log.write(f'----- {name}: exit {rc} after {time.time() - t0:.0f}s\n')
    log.flush()
    if rc:
        raise StepFailed(f'{name} failed (exit {rc})')


def data_through(html):
    """The page's own 'Data through 7 Dec 2026' stamp, as a date (None if absent)."""
    m = re.search(r'Data through (\d{1,2} [A-Z][a-z]{2} \d{4})', html)
    return dt.datetime.strptime(m.group(1), '%d %b %Y').date() if m else None


def check_fresh(index, today):
    if not index.exists():
        raise StepFailed('freshness: dist/index.html is missing')
    got = data_through(index.read_text(encoding='utf-8'))
    if got != today:
        raise StepFailed(f'freshness: page says data through {got}, expected {today}; not deploying')
    return got


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch(url):
    req = urllib.request.Request(f'{url}?v={time.time_ns()}', headers={'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def confirm_live(log, wait_s=LIVE_WAIT_S, fetch=fetch):
    """Poll until every live page equals its dist/ file (Pages build + CDN take a few minutes)."""
    want = {f: sha256((DIST / f).read_bytes()) for f in LIVE_PAGES}
    deadline = time.time() + wait_s
    while True:
        pending = []
        for f, path in LIVE_PAGES.items():
            try:
                if sha256(fetch(SITE + path)) != want[f]:
                    pending.append(f)
            except OSError as e:
                pending.append(f'{f} ({e})')
        if not pending:
            log.write('live: every page matches the build\n')
            return
        if time.time() > deadline:
            raise StepFailed(f'live check: still not the new build after {wait_s // 60} min: {pending}')
        time.sleep(30)


def notify(title, body):
    """Windows toast; never lets a notification problem mask the real result."""
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t = $x.GetElementsByTagName('text'); $t.Item(0).InnerText = $env:N_TITLE; $t.Item(1).InnerText = $env:N_BODY;"
        "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show("
        "[Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    try:
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps],
                       env={**os.environ, 'N_TITLE': title, 'N_BODY': body},
                       creationflags=NO_WINDOW, timeout=60, capture_output=True)
    except Exception:
        pass


def acquire_lock():
    """Exclusive lock held for the life of this process; the OS drops it if we die."""
    import msvcrt
    LOGS.mkdir(exist_ok=True)
    fh = open(LOGS / 'refresh.lock', 'a+')
    try:
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        fh.close()
        return None
    return fh


def prune_logs():
    logs = sorted(LOGS.glob('refresh-*.log'))
    for old in logs[:-KEEP_LOGS]:
        old.unlink()


def uncommitted_code():
    """Tracked files (scripts, notebook, ...) that differ from HEAD, so a run never builds or ships
    someone's half-finished edit under the last commit's name. Untracked files are ignored."""
    out = subprocess.run(['git', 'diff', '--name-only', 'HEAD', '--', '.', ':(exclude)tasks', ':(exclude)*.md'],
                         cwd=ROOT, capture_output=True, text=True, creationflags=NO_WINDOW)
    if out.returncode:
        raise StepFailed(f'git diff failed: {out.stderr.strip()}')
    return out.stdout.split()


def pipeline(log, deploy=True, today=None, steps=None, run=run_step, live=confirm_live, state=None):
    """Every step or nothing: returns the data date on success, raises StepFailed otherwise.

    `state['deployed']` turns True once the deploy step has run, so a later failure (the live
    check) is not reported as 'site unchanged'.
    """
    state = {} if state is None else state
    steps = BUILD_STEPS if steps is None else steps     # read at call time, not frozen at import
    today = today or dt.date.today()
    index = DIST / 'index.html'
    if index.exists():
        index.unlink()          # a run that dies before the dashboard cell must not ship yesterday's page
    for name, args in steps:
        run(name, args, log)
    through = check_fresh(index, today)
    log.write(f'freshness: data through {through}\n')
    if deploy:
        run(*DEPLOY_STEP, log)
        state['deployed'] = True
        live(log)
    return through


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--no-deploy', action='store_true', help='build and check, but do not publish')
    args = ap.parse_args(argv)

    lock = acquire_lock()
    if lock is None:
        print('another refresh is running; nothing done')
        return 0
    stamp = dt.datetime.now().strftime('%Y-%m-%d_%H%M')
    log_path = LOGS / f'refresh-{stamp}.log'
    status = {'started': dt.datetime.now().isoformat(timespec='seconds'), 'log': log_path.name,
              'deploy': not args.no_deploy}
    with open(log_path, 'w', encoding='utf-8') as log:
        try:
            dirty = uncommitted_code()
            if dirty:
                raise StepFailed(f'uncommitted changes to {", ".join(dirty)}; commit or stash them first')
            through = pipeline(log, deploy=not args.no_deploy, state=status)
            status.update(ok=True, data_through=through.isoformat())
            log.write(f'\nOK: data through {through}{"" if args.no_deploy else ", live"}\n')
        except Exception as e:      # StepFailed or anything unexpected: same outcome, nothing shipped
            status.update(ok=False, error=f'{type(e).__name__}: {e}')
            log.write(f'\nFAILED: {status["error"]}\n')
        status['finished'] = dt.datetime.now().isoformat(timespec='seconds')
    (LOGS / 'last-run.json').write_text(json.dumps(status, indent=1), encoding='utf-8')
    prune_logs()
    if not status['ok']:
        site = ('It was deployed, so check the live site.' if status.get('deployed')
                else 'The live site was not changed.')
        notify('Meta site refresh failed', f'{status["error"]}. {site} Log: logs/{log_path.name}')
        print(f'FAILED: {status["error"]}  (log: {log_path})')
        return 1
    print(f'OK: data through {status["data_through"]}  (log: {log_path})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
