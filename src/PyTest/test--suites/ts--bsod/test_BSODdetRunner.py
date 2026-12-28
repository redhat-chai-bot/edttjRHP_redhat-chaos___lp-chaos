'''
Opt-in passive BSOD Detector pipeline runner watch of one authorized VM.

Run it only on an authorized, disposable CUT, after reviewing the runner side
effects in `docs/guide--BSODdet.md`: select exactly its marker, name the
disposable test VM twice, as the target and as the `fxtBSODdet` opt-in, the
API server of its cluster (exactly the `server` of the current context of
the `KUBECONFIG` file) and its persistent evidence dir. (absolute, not a
symbolic link):
    IENG_PYTEST____TS__BSOD____RUNNER_TARGET='<ns>/<vm>' \\
    IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET='<ns>/<vm>' \\
    IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER='<API server URL>' \\
    BSOD_DET__EVIDENCE__MOUNT='<persistent evidence dir.>' \\
        python -m pytest -c pytest.ini test--suites/ -m bsod__runner

Any other selection skips the test in its autouse gate, before the Fixture is
set up. Nothing runs at import, collection or Fixture setup, and no VM is
discovered.
'''
import logging
import os
from pathlib import Path
import re
from typing import Any

import pytest

from fixtures.BSODdet import FxtObjBSODdet
from libs.CustomTypes import NamedDict


logs = logging.getLogger()
RUNNER_MARKER = 'bsod__runner'
# The target `<ns>/<vm>`, deliberately named for each run: no default.
TARGET_ENV = 'IENG_PYTEST____TS__BSOD____RUNNER_TARGET'
# The persistent evidence dir., passed per call (unresolved) as `artRoot`.
EVIDENCE_ENV = 'BSOD_DET__EVIDENCE__MOUNT'
DNS_LABEL_RE = re.compile(r'[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?')


def RunnerTarget(config: Any) -> tuple[str, str, Path]:
    '''
    The target of an explicitly selected run.

    :param config:
        The PyTest `config`.

    :return:
        `(ns, vmName, artRoot)` from `TARGET_ENV` and `EVIDENCE_ENV`.

    :raises pytest.skip.Exception:
        The mark expression is not exactly `RUNNER_MARKER`.
    :raises pytest.fail.Exception:
        The `TARGET_ENV` does not name `<ns>/<vm>` (DNS labels), or the
        `EVIDENCE_ENV` is not an absolute path.
    '''
    if ((config.getoption('markexpr') or '').strip() != RUNNER_MARKER):
        pytest.skip(f'Opt-in: select it with exactly `-m {RUNNER_MARKER}`.')
    (ns, sep, vmName) = os.environ.get(TARGET_ENV, '').partition('/')
    if not (sep and DNS_LABEL_RE.fullmatch(ns) and
            DNS_LABEL_RE.fullmatch(vmName)):
        pytest.fail(
            f'`{TARGET_ENV}` must name the authorized disposable test VM as '
            '`<namespace>/<vm>`.'
        )
    artRoot = Path(os.environ.get(EVIDENCE_ENV) or 'unset')
    if not artRoot.is_absolute():
        pytest.fail(
            f'`{EVIDENCE_ENV}` must be the absolute path of the persistent '
            'evidence dir.'
        )
    return (ns, vmName, artRoot)


@pytest.fixture(autouse=True, name='runnerTarget')
def RunnerTargetFxt(request: Any) -> tuple[str, str, Path]:
    '''
    The gate: autouse, so it runs before the other fixtures of the test.

    :return:
        `RunnerTarget(request.config)`.
    '''
    return RunnerTarget(request.config)


@pytest.mark.bsod__runner
def test_WatchByRunner_ObservesTheAuthorizedVMPassively(
    runnerTarget: tuple[str, str, Path],
    fxtBSODdet: FxtObjBSODdet,
) -> None:
    (ns, vmName, artRoot) = runnerTarget
    # Unresolved, so the Fixture refuses a symbolic link, as the runner does.
    run = fxtBSODdet.bsodDet.WatchByRunner(
        vmName,
        ns=ns,
        fxtInf=NamedDict(bsodDetCfg=NamedDict(artRoot=artRoot)),
    )
    logs.info(
        f'Runner exit {run.result.exitStat}, outcome `{run.outcome}`, run '
        f'`{run.runID}`, evidence `{run.outDir}`.'
    )
    # Only this run's verified verdict passes: a capture, which left the VM
    #   Stopped, or the end of the armed deadline without a capture
    #   decision, after the watcher armed. A startup (preflight or arming)
    #   failure, any other failure and any unverified result fail.
    assert (run.outcome in ('capture', 'noCrash')), (
        f'Runner outcome `{run.outcome}` (exit {run.result.exitStat}), see '
        f'`{run.outDir}`: ' + (run.result.stderr or '')[-4000:]
    )
