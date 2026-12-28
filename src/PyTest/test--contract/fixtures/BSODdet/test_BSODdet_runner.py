'''
Offline contract tests of the opt-in `fxtBSODdet` pipeline runner watch, not
isolated Python units.

They run the real Fixture, `BSODdet.WatchByRunner`, `NamedDict` merges,
`CmdExec` and the summary parsing on a synthetic install whose runner holds an
inert excerpt of the passive runner of RedHatQE/OpenShift-LP-QE--Tools pull
request #24 (commit `fbb53b7`); it is never run. Only the process boundary is
replaced: `subprocess.run`, as `libs.Utils.CmdExec` looks it up, is an inert
stand-in that records the call and writes fabricated evidence, if any, into a
runner-style run dir. The process start functions of `subprocess` and `os`
fail the test (`processGuard` of `conftest.py`). A synthetic kubeconfig (no
credentials) names the cluster the approval is checked against, and
fabricated runner evidence drives the outcome classification. They also
check the gate and the verdict of the explicitly selected live test,
`test--suites/ts--bsod/test_BSODdetRunner.py`, with stand-ins.
No runner, watcher, network, cluster or VM is used, and nothing is crashed.
'''
from collections.abc import Callable
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest import mock

import pytest
import yaml

from fixtures import BSODdet
from libs.CustomTypes import NamedDict
from libs.Utils import CmdExec as CmdExecModule


# Register the real Fixture in this module: `pytest--contract.ini` keeps the
#   root `conftest.py`, which registers it otherwise, out (`--confcutdir`).
FxtBSODdet = BSODdet.FxtBSODdet
PYTEST_ROOT = Path(__file__).parents[3]
LIVE_TEST = PYTEST_ROOT / 'test--suites/ts--bsod/test_BSODdetRunner.py'
NS = 'synthetic-ns'
VM_NAME = 'synthetic-vm'
KCFG = '/synthetic/kubeconfig'
RUN_ID = '20261225T000000Z-watch-4242-17'
EARLIER_RUN_ID = '20261224T000000Z-watch-7-1'
EVIDENCE = '/synthetic/evidence'
SERVER = 'https://api.synthetic.example:6443'
# A synthetic kubeconfig: no credentials, never used to reach a cluster.
KUBECONFIG_TEXT = '''\
apiVersion: v1
kind: Config
current-context: synthetic-ctx
contexts:
- name: synthetic-ctx
  context: {cluster: synthetic-cluster, user: synthetic-user}
clusters:
- name: synthetic-cluster
  cluster: {server: 'https://api.synthetic.example:6443'}
users:
- name: synthetic-user
  user: {}
'''
# Lines of the passive runner (Tools pull request #24, commit `fbb53b7`):
#   never run.
RUNNER_EXCERPT_LINES = (
    '#!/bin/false',
    '# Inert stand-in of bsod-runner.sh: never run.',
    'Nothing is injected and existing guest crash dumps are not deleted.',
    '    bsod-runner.sh [--mode watch]',
    'typeset vm="${BSOD_DET__VM__NAME:-}" ns="${BSOD_DET__NAMESPACE:-}"',
    'typeset armedTimeout="${BSOD_DET__ARMED__TIMEOUT:-}"',
    'typeset evidenceRoot="${BSOD_DET__EVIDENCE__DIR:-}"',
    'typeset evidenceKind="${BSOD_EVIDENCE_VOLUME_KIND:-pvc}"',
    ('typeset evidenceId='
     '"${BSOD_DET__EVIDENCE__STORAGE_ID:-shared-bsod-evidence}"'),
    'typeset memoryPvc="${BSOD_DET__MEMORY__DUMP_PVC:-${vm}-memdump}"',
    ('typeset snapClass='
     '"${BSOD_DET__SNAPSHOT__CLASS:-ocs-storagecluster-rbdplugin-snapclass}"'),
    'typeset readyTimeout="${BSOD_DET__READY__TIMEOUT:-300}"',
    'typeset preflightTimeout="${BSOD_DET__PREFLIGHT__TIMEOUT:-1800}"',
    '[ -z "${BSOD_DET__GUEST_FS__CTR_IMG:-}" ] ||',
    ("typeset runId=''; "
     'runId="$(date -u +%Y%m%dT%H%M%SZ)-watch-$$-${RANDOM}"'),
    'typeset outDir="${evidenceRoot}/${runId}"',
    '',
)
RUNNER_EXCERPT = '\n'.join(RUNNER_EXCERPT_LINES)
FXT_PARAM = {
    'ns': NS,
    'kCfg': KCFG,
    'fxtInf': NamedDict(bsodDetCfg=NamedDict(
        bsodDetEnv={'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass'},
    )),
}
parametrizeFxt = pytest.mark.parametrize(
    'fxtBSODdet', [FXT_PARAM], ids=['synthetic'], indirect=True,
)
Evidence = Callable[[Path], None]


def WriteRun(evidenceDir: Path, runID: str = RUN_ID) -> None:
    '''Evidence: a runner-style run dir. with a JSON object summary.'''
    outDir = evidenceDir / runID
    outDir.mkdir()
    (outDir / 'evidence-summary.json').write_text(
        json.dumps({'ok': False, 'mode': 'natural-rhov', 'runId': runID}),
        encoding='utf-8',
    )


class RunnerStandIn:
    '''
    Inert stand-in for `subprocess.run`, as `libs.Utils.CmdExec` looks it up.

    Each call records its arguments and plays the next queued outcome: an
    exception to raise, or `(exitStat, evidence)`. `evidence(evidenceDir)`,
    unless `None`, writes the fabricated evidence of a runner run into the
    `BSOD_DET__EVIDENCE__DIR` of the call. `onCall(env)`, unless `None`,
    runs first, e.g. to inspect the files of the call. It starts nothing.
    '''

    def __init__(self) -> None:
        self.calls = []
        self.outcomes = []
        self.onCall = None

    def Play(self, *outcomes: tuple[int, Evidence | None] | Exception) -> None:
        self.outcomes.extend(outcomes)

    def __call__(
        self,
        command: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), kwargs))
        if (self.onCall is not None): self.onCall(kwargs['env'])
        if not self.outcomes: pytest.fail('Unexpected runner call.')
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception): raise outcome
        (exitStat, evidence) = outcome
        if (evidence is not None):
            evidence(Path(kwargs['env']['BSOD_DET__EVIDENCE__DIR']))
        return subprocess.CompletedProcess(
            command, exitStat, stdout='synthetic runner output\n', stderr='',
        )


@pytest.fixture(name='runnerStandIn')
def RunnerStandInFxt(
    processGuard: None,
    monkeypatch: pytest.MonkeyPatch,
) -> RunnerStandIn:
    '''Replace the process boundary of `CmdExec`, and refuse other starts.'''
    standIn = RunnerStandIn()
    monkeypatch.setattr(CmdExecModule, 'subprocess', SimpleNamespace(
        run=standIn, SubprocessError=subprocess.SubprocessError,
    ))
    return standIn


@pytest.fixture(name='install')
def Install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    '''
    A synthetic detector install with the inert runner excerpt (mode 0755),
    an empty artifact root, a synthetic kubeconfig (`kCfg`) whose current
    context targets `SERVER`, the opt-in for `NS/VM_NAME` and the approval
    of `SERVER`, and inherited detector, bash startup and cluster fallback
    settings that must not reach the runner.
    '''
    tmpPath = tmp_path.resolve()
    bsodDet = tmpPath / 'bsodDet'
    runner = bsodDet / BSODdet._BD__RUNNER_SCR
    runner.parent.mkdir(parents=True)
    runner.write_text(RUNNER_EXCERPT, encoding='utf-8')
    runner.chmod(0o755)
    artRoot = tmpPath / 'evidence'
    artRoot.mkdir()
    kCfg = tmpPath / 'kubeconfig'
    kCfg.write_text(KUBECONFIG_TEXT, encoding='utf-8')
    monkeypatch.setenv(BSODdet._BD__RUNNER_OPT_IN_ENV, f'{NS}/{VM_NAME}')
    monkeypatch.setenv(BSODdet._BD__RUNNER_CLUSTER_OPT_IN_ENV, SERVER)
    for (name, value) in (
        ('BSOD_DET__VALIDATE__CRASH_SETTINGS', '/inherited/validator.ps1'),
        ('BSOD_DET__EVIDENCE__MIN_FREE_GIB', '0'),
        ('BSOD_DET__ARMED__TIMEOUT', '1'),
        ('BASH_ENV', '/inherited/startup.sh'),
        ('KUBERNETES_SERVICE_HOST', 'inherited.synthetic.example'),
        ('KUBERNETES_SERVICE_PORT', '443'),
        ('KUBERNETES_MASTER', 'https://inherited.synthetic.example'),
    ):
        monkeypatch.setenv(name, value)
    return SimpleNamespace(
        bsodDet=bsodDet, runner=runner, artRoot=artRoot, kCfg=str(kCfg),
    )


def WatchByRunner(
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    **bsodDetCfg: Any,
) -> NamedDict:
    '''Call `WatchByRunner` with the `install` and the extra overrides.'''
    return fxtBSODdet.bsodDet.WatchByRunner(
        VM_NAME,
        kCfg=install.kCfg,
        fxtInf=NamedDict(
            rootPath=NamedDict(bsodDet=install.bsodDet),
            bsodDetCfg=NamedDict(artRoot=install.artRoot, **bsodDetCfg),
        ),
    )


@pytest.fixture(name='liveMarker', scope='module')
def LiveMarker(pytestconfig: pytest.Config) -> None:
    '''
    Register the live test marker once, as `pytest.ini` registers it
    (`--strict-markers`): this suite does not read that file.
    '''
    [markerLine] = re.findall(
        r'^    (bsod__runner: .*)$',
        (PYTEST_ROOT / 'pytest.ini').read_text(encoding='utf-8'),
        re.MULTILINE,
    )
    if (markerLine not in pytestconfig.getini('markers')):
        pytestconfig.addinivalue_line('markers', markerLine)


def LoadLiveTest() -> ModuleType:
    '''A fresh copy of the live runner test module.'''
    spec = importlib.util.spec_from_file_location(
        'bsoddet_runner_live_test_copy', LIVE_TEST,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name='liveTest', scope='module')
def LiveTest(liveMarker: None) -> ModuleType:
    '''A copy of the live runner test module, shared by this module.'''
    return LoadLiveTest()


def Config(markexpr: str | None) -> SimpleNamespace:
    '''A stand-in PyTest `config` with this mark expression.'''
    return SimpleNamespace(getoption=lambda name: {'markexpr': markexpr}[name])


@parametrizeFxt
def test_WatchByRunner_DispatchesTheInstalledRunnerWithOnlyItsSettings(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
) -> None:
    # An earlier run in the same artifact root is never taken for this one.
    WriteRun(install.artRoot, EARLIER_RUN_ID)
    environ = dict(os.environ)
    runnerStandIn.Play((1, WriteRun))
    run = WatchByRunner(fxtBSODdet, install)
    [(command, kwargs)] = runnerStandIn.calls
    assert (command == [str(install.runner), '--mode', 'watch'])
    assert ((kwargs['shell'], 'timeout' in kwargs) == (False, False))
    env = kwargs['env']
    # Only the explicit runner settings: no inherited detector setting.
    assert ({name: value for (name, value) in env.items()
             if name.startswith('BSOD_')} == {
        'BSOD_DET__NAMESPACE': NS,
        'BSOD_DET__VM__NAME': VM_NAME,
        'BSOD_DET__ARMED__TIMEOUT': '3600',
        'BSOD_DET__EVIDENCE__DIR': str(install.artRoot),
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
    })
    assert ('BASH_ENV' not in env)
    # No inherited cluster fallback.
    assert ([name for name in BSODdet._BD__RUNNER_KUBE_ENV_DROP
             if name in env] == [])
    # Only the per-run kubeconfig: nothing names the kubeconfig whose
    #   cluster was checked, so no call can fall back to it.
    pinFile = Path(env['KUBECONFIG'])
    assert ((os.pathsep in env['KUBECONFIG'], pinFile.name) ==
            (False, 'kubeconfig'))
    assert ([name for (name, value) in env.items()
             if (install.kCfg in value)] == [])
    assert not pinFile.parent.exists()
    assert (dict(os.environ) == environ)
    assert ((run.result.exitStat, run.runID, run.outDir) ==
            (1, RUN_ID, install.artRoot / RUN_ID))
    assert (run.summary == {'ok': False, 'mode': 'natural-rhov',
                            'runId': RUN_ID})
    assert (run.summaryErr is None)
    # No ready file and a summary without its target: not verified.
    assert ((run.isReady, run.outcome) == (False, 'failure'))


def DropOptIn(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(BSODdet._BD__RUNNER_OPT_IN_ENV)


def InstallOtherRunner(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install.runner.write_text(
        RUNNER_EXCERPT.replace('[--mode watch]', '[--mode watch|inject]'),
        encoding='utf-8',
    )


def MakeRunnerNotExecutable(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install.runner.chmod(0o644)


def LinkTheArtRoot(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = install.artRoot.with_name('evidence-link')
    link.symlink_to(install.artRoot)
    install.artRoot = link


def DropClusterApproval(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(BSODdet._BD__RUNNER_CLUSTER_OPT_IN_ENV)


def ApproveAnotherCluster(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        BSODdet._BD__RUNNER_CLUSTER_OPT_IN_ENV,
        'https://api.other.example:6443',
    )


def RemoveTheKubeconfig(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Path(install.kCfg).unlink()


def DuplicateTheCurrentContext(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Path(install.kCfg).write_text(KUBECONFIG_TEXT.replace(
        'clusters:\n',
        '- name: synthetic-ctx\n  context: {cluster: other-cluster}\n'
        'clusters:\n',
    ), encoding='utf-8')


def ListTwoKubeconfigs(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install.kCfg = f'{install.kCfg}{os.pathsep}{install.kCfg}'


def UseARelativeKubeconfig(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(Path(install.kCfg).parent)
    install.kCfg = Path(install.kCfg).name


def UseAnAuthProvider(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Path(install.kCfg).write_text(KUBECONFIG_TEXT.replace(
        'user: {}', 'user: {auth-provider: {name: oidc}}',
    ), encoding='utf-8')


def DropTheUser(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Path(install.kCfg).write_text(KUBECONFIG_TEXT.replace(
        '- name: synthetic-user\n  user: {}\n', '',
    ), encoding='utf-8')


def KeepOnlyTheWatcher(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watcher = install.bsodDet / BSODdet._BD__WATCH_SCR
    watcher.parent.mkdir(parents=True)
    install.runner.rename(watcher)


NO_RUNNER = 'No compatible executable passive runner at '
NO_SERVER = 'names no single cluster server for its current context'
NO_PATH = 'The `kCfg` must be one absolute kubeconfig path: '
NO_PIN = 'does not support (e.g. `auth-provider`)'


@parametrizeFxt
@pytest.mark.parametrize(('prepare', 'bsodDetCfg', 'message'), [
    pytest.param(DropOptIn, {}, 'must be exactly', id='noOptIn'),
    pytest.param(InstallOtherRunner, {}, NO_RUNNER, id='otherRunner'),
    pytest.param(
        MakeRunnerNotExecutable, {}, NO_RUNNER, id='notExecutable',
    ),
    # The runner refuses a symbolic link as its evidence dir.
    pytest.param(
        LinkTheArtRoot, {}, 'Not an existing, non-symlink',
        id='artRootSymlink',
    ),
    # The watcher alone is no fallback.
    pytest.param(KeepOnlyTheWatcher, {}, NO_RUNNER, id='watcherOnly'),
    pytest.param(
        None, {'watchOpts': ['--interval', '10']}, 'no watcher option',
        id='watchOpts',
    ),
    # The cluster the runner reaches must be the approved one.
    pytest.param(
        DropClusterApproval, {}, 'must name the approved cluster',
        id='noClusterApproval',
    ),
    pytest.param(
        ApproveAnotherCluster, {}, 'does not target the approved cluster',
        id='otherCluster',
    ),
    pytest.param(RemoveTheKubeconfig, {}, NO_SERVER, id='noKubeconfig'),
    pytest.param(
        DuplicateTheCurrentContext, {}, NO_SERVER, id='ambiguousContext',
    ),
    pytest.param(ListTwoKubeconfigs, {}, NO_PATH, id='kubeconfigList'),
    pytest.param(
        UseARelativeKubeconfig, {}, NO_PATH, id='relativeKubeconfig',
    ),
    # The per-run kubeconfig needs one user and supported settings.
    pytest.param(UseAnAuthProvider, {}, NO_PIN, id='authProvider'),
    pytest.param(DropTheUser, {}, NO_PIN, id='noUser'),
])
def test_WatchByRunner_RefusesBeforeAnyStart(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    prepare: Callable[[SimpleNamespace, pytest.MonkeyPatch], None] | None,
    bsodDetCfg: dict[str, Any],
    message: str,
) -> None:
    if (prepare is not None): prepare(install, monkeypatch)
    with pytest.raises(BSODdet.RunnerWatchRefused, match=re.escape(message)):
        WatchByRunner(fxtBSODdet, install, **bsodDetCfg)
    assert (runnerStandIn.calls == [])
    assert (list(install.artRoot.iterdir()) == [])


@parametrizeFxt
def test_WatchByRunner_AcceptsTheInstalledRunner(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
) -> None:
    # The detector installed at the default `fxtInf.rootPath.bsodDet`, if any.
    bsodDet = fxtBSODdet.fxtInf.rootPath.bsodDet
    if not (bsodDet / BSODdet._BD__RUNNER_SCR).is_file():
        pytest.skip(f'No installed BSOD Detector runner under `{bsodDet}`.')
    runnerStandIn.Play((1, None))
    run = fxtBSODdet.bsodDet.WatchByRunner(
        VM_NAME,
        kCfg=install.kCfg,
        fxtInf=NamedDict(bsodDetCfg=NamedDict(artRoot=install.artRoot)),
    )
    # Its install check passed: the call reached the process boundary.
    [(command, _)] = runnerStandIn.calls
    assert (command == [str(bsodDet.resolve() / BSODdet._BD__RUNNER_SCR),
                        '--mode', 'watch'])
    assert ((run.runID, run.summary) == (None, None))


SECRET = 'synthetic-secret-token'


@parametrizeFxt
@pytest.mark.parametrize('kubeconfigText', [
    pytest.param(
        KUBECONFIG_TEXT.replace(SERVER, 'https://api.other.example:6443')
        .replace('user: {}', f'user: {{token: {SECRET}}}'),
        id='otherCluster',
    ),
    pytest.param(f'current-context: [\n  token: {SECRET}\n', id='notYAML'),
    # Refused when the per-run kubeconfig would be written.
    pytest.param(
        KUBECONFIG_TEXT.replace(
            'user: {}', f'user: {{auth-provider: {{name: {SECRET}}}}}',
        ),
        id='authProvider',
    ),
])
def test_WatchByRunner_RefusesWithoutShowingTheKubeconfig(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    kubeconfigText: str,
) -> None:
    Path(install.kCfg).write_text(kubeconfigText, encoding='utf-8')
    with pytest.raises(BSODdet.RunnerWatchRefused) as raised:
        WatchByRunner(fxtBSODdet, install)
    # Neither file content nor a server URL is shown, nor any error chained.
    assert ([text for text in (
        SECRET, 'api.synthetic.example', 'api.other.example',
    ) if text in str(raised.value)] == [])
    assert ((raised.value.__cause__, raised.value.__context__) == (None, None))
    # No Fixture frame of the refusal holds it either (e.g. `pytest -l`).
    assert ([
        name for entry in raised.traceback
        if (Path(str(entry.path)).name == 'BSODdet.py')
        for (name, value) in entry.frame.f_locals.items()
        if (SECRET in repr(value))
    ] == [])
    assert (runnerStandIn.calls == [])


DEADLINE_ERR = {
    'stage': 'detection',
    'error': 'armed observation phase exceeded 3600s without a crash',
    'at': '2026-12-25T01:00:00Z',
}
ARMING_ERR = {
    'stage': 'preflight',
    'error': 'bridge--host-guest.py ping failed before arming',
    'at': '2026-12-25T00:01:00Z',
}


def WriteOutcome(
    isReady: bool,
    ok: bool | None,
    *stageErrors: dict[str, str],
    runId: str = RUN_ID,
    raw: bytes | None = None,
) -> Evidence:
    '''
    Evidence: a runner-style run dir. with the watcher's ready file, if
    `isReady`, and its summary (of the run `runId`), unless `ok` is `None`,
    or the `raw` summary bytes.
    '''
    def Write(evidenceDir: Path) -> None:
        outDir = evidenceDir / RUN_ID
        outDir.mkdir()
        if isReady:
            (outDir / 'watcher-ready').write_text(
                f'{RUN_ID}\n', encoding='utf-8',
            )
        summaryFile = outDir / 'evidence-summary.json'
        if (raw is not None):
            summaryFile.write_bytes(raw)
        elif (ok is not None):
            summaryFile.write_text(json.dumps({
                'ok': ok, 'mode': 'natural-rhov', 'vm': VM_NAME,
                'namespace': NS, 'runId': runId, 'artifacts': [],
                'stageErrors': list(stageErrors), 'invalidArtifacts': [],
                'missingRequiredArtifactTypes': [],
            }), encoding='utf-8')
    return Write


@parametrizeFxt
@pytest.mark.parametrize(
    ('exitStat', 'evidence', 'armed', 'isReady', 'outcome'), [
        pytest.param(
            0, WriteOutcome(True, True), None, True, 'capture', id='capture',
        ),
        pytest.param(
            1, WriteOutcome(True, False, DEADLINE_ERR), None, True, 'noCrash',
            id='noCrashDeadline',
        ),
        pytest.param(
            1, WriteOutcome(True, False, {
                **DEADLINE_ERR,
                'error': (
                    'armed observation phase exceeded 900s without a crash'
                ),
            }), '900', True, 'noCrash', id='noCrashConfiguredDeadline',
        ),
        pytest.param(
            1, WriteOutcome(False, False, ARMING_ERR), None, False,
            'startupFailure', id='armingFailure',
        ),
        # Fail closed: no positive evidence of a verified outcome.
        pytest.param(2, None, None, False, 'failure', id='noRunDir'),
        # E.g. a runner preflight failure or readiness timeout.
        pytest.param(
            1, WriteOutcome(False, None), None, False, 'failure',
            id='noSummary',
        ),
        pytest.param(
            1, WriteOutcome(True, None, raw=b'{"ok": fal'), None, True,
            'failure', id='invalidSummary',
        ),
        pytest.param(
            1, WriteOutcome(True, False, DEADLINE_ERR, runId=EARLIER_RUN_ID),
            None, True, 'failure', id='otherRunSummary',
        ),
        pytest.param(
            1, WriteOutcome(False, False, DEADLINE_ERR), None, False,
            'failure', id='deadlineWithoutReadyFile',
        ),
        pytest.param(
            1, WriteOutcome(True, False, DEADLINE_ERR), '900', True,
            'failure', id='otherDeadline',
        ),
        pytest.param(
            1, WriteOutcome(True, False), None, True, 'failure',
            id='genericNonZero',
        ),
        pytest.param(
            1, WriteOutcome(True, False, {
                'stage': 'detection',
                'error': 'ambiguous or unavailable crash evidence',
            }), None, True, 'failure', id='ambiguousEvidence',
        ),
        pytest.param(
            143, WriteOutcome(True, False, {
                'stage': 'interrupted',
                'error': 'received signal; exiting with status 143',
            }), None, True, 'failure', id='interrupted',
        ),
        pytest.param(
            0, WriteOutcome(False, True), None, False, 'failure',
            id='captureWithoutReadyFile',
        ),
    ],
)
def test_WatchByRunner_ClassifiesOnlyVerifiedOutcomes(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    exitStat: int,
    evidence: Evidence | None,
    armed: str | None,
    isReady: bool,
    outcome: str,
) -> None:
    runnerStandIn.Play((exitStat, evidence))
    run = WatchByRunner(
        fxtBSODdet, install,
        bsodDetEnv=({} if (armed is None) else
                    {'BSOD_DET__ARMED__TIMEOUT': armed}),
    )
    [(_, kwargs)] = runnerStandIn.calls
    # The inherited deadline (`1`) never applies.
    assert (kwargs['env']['BSOD_DET__ARMED__TIMEOUT'] == (armed or '3600'))
    assert ((run.isReady, run.outcome) == (isReady, outcome))


@parametrizeFxt
def test_WatchByRunner_FailsARunWhoseClusterChangedDuringIt(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
) -> None:
    deadlineEvidence = WriteOutcome(True, False, DEADLINE_ERR)

    pinned = []

    def SwitchCluster(env: dict[str, str]) -> None:
        '''E.g. an `oc login` to another cluster during the watch.'''
        Path(install.kCfg).write_text(KUBECONFIG_TEXT.replace(
            SERVER, 'https://api.other.example:6443',
        ), encoding='utf-8')
        # The per-run kubeconfig, the only one, still names the approved
        #   cluster.
        pinned.append(Pinned(env))

    runnerStandIn.onCall = SwitchCluster
    runnerStandIn.Play((1, deadlineEvidence))
    run = WatchByRunner(fxtBSODdet, install)
    assert ([pin['clusters'][0]['cluster']['server'] for pin in pinned] ==
            [SERVER])
    # The evidence alone would be `noCrash`; the cluster changed under it.
    assert ((run.runID, run.isReady, run.outcome) == (RUN_ID, True, 'failure'))
    assert ([record.getMessage() for record in caplog.records
             if (record.levelname == 'WARNING')] == [(
        f'The current context of the kubeconfig `{install.kCfg}` no longer '
        'targets the approved cluster after the runner exited: its outcome '
        'is not verified.'
    )])


def PinFile(env: dict[str, str]) -> Path:
    '''The per-run kubeconfig of a call: its only `KUBECONFIG`.'''
    return Path(env['KUBECONFIG'])


def Pinned(env: dict[str, str]) -> dict[str, Any]:
    '''The parsed per-run kubeconfig of a call.'''
    return yaml.safe_load(PinFile(env).read_text(encoding='utf-8'))


@parametrizeFxt
@pytest.mark.parametrize(('caFile', 'pinnedCaFile'), [
    pytest.param(None, None, id='noFile'),
    # A rel. path is made absolute against the dir. of `kCfg`.
    pytest.param(
        'ca.crt', lambda kCfg: str(kCfg.with_name('ca.crt')), id='relative',
    ),
    pytest.param(
        '../pki/ca.crt',
        lambda kCfg: str(kCfg.parent.parent.joinpath('pki', 'ca.crt')),
        id='relativeUp',
    ),
    pytest.param(
        '/synthetic/pki/ca.crt', lambda kCfg: '/synthetic/pki/ca.crt',
        id='absolute',
    ),
])
def test_WatchByRunner_BindsTheRunToOnePerRunKubeconfig(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    caFile: str | None,
    pinnedCaFile: Callable[[Path], str] | None,
) -> None:
    kubeconfigText = KUBECONFIG_TEXT.replace(
        'user: {}',
        f'user: {{token: {SECRET}, client-certificate: certs/client.crt}}',
    )
    if (caFile is not None):
        kubeconfigText = kubeconfigText.replace(
            f"server: '{SERVER}'", f"server: '{SERVER}', "
            f'certificate-authority: {caFile}',
        )
    Path(install.kCfg).write_text(kubeconfigText, encoding='utf-8')
    seen = []

    def Inspect(env: dict[str, str]) -> None:
        pinFile = PinFile(env)
        seen.append((
            pinFile,
            stat.S_IMODE(pinFile.parent.stat().st_mode),
            stat.S_IMODE(pinFile.stat().st_mode),
            pinFile.read_text(encoding='utf-8'),
            Pinned(env),
        ))

    runnerStandIn.onCall = Inspect
    runnerStandIn.Play((1, WriteOutcome(True, False, DEADLINE_ERR)))
    run = WatchByRunner(fxtBSODdet, install)
    [(pinFile, dirMode, fileMode, pinText, pinned)] = seen
    # Private to the user, as it holds the (synthetic) credentials.
    assert ((dirMode, fileMode) == (0o700, 0o600))
    assert (pinText.count(SECRET) == 1)
    cluster = {'server': SERVER}
    if (pinnedCaFile is not None):
        cluster['certificate-authority'] = pinnedCaFile(Path(install.kCfg))
    assert (pinned == {
        'apiVersion': 'v1',
        'kind': 'Config',
        'current-context': 'synthetic-ctx',
        'contexts': [{'name': 'synthetic-ctx', 'context': {
            'cluster': 'synthetic-cluster', 'user': 'synthetic-user',
        }}],
        'clusters': [{'name': 'synthetic-cluster', 'cluster': cluster}],
        # A rel. path is made absolute against the dir. of `kCfg`.
        'users': [{'name': 'synthetic-user', 'user': {
            'token': SECRET, 'client-certificate': str(
                Path(install.kCfg).parent / 'certs' / 'client.crt',
            ),
        }}],
    })
    assert (run.outcome == 'noCrash')
    # The private dir. is removed once the runner exited.
    assert not pinFile.parent.exists()


@parametrizeFxt
@pytest.mark.parametrize('tamper', [
    pytest.param('remove', id='removed'),
    pytest.param('rewrite', id='rewritten'),
])
def test_WatchByRunner_FailsARunWhosePinChangedDuringIt(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
    tamper: str,
) -> None:
    def Tamper(env: dict[str, str]) -> None:
        pinFile = PinFile(env)
        if (tamper == 'remove'): pinFile.unlink()
        else: pinFile.write_text(KUBECONFIG_TEXT.replace(
            SERVER, 'https://api.other.example:6443',
        ), encoding='utf-8')

    runnerStandIn.onCall = Tamper
    runnerStandIn.Play((1, WriteOutcome(True, False, DEADLINE_ERR)))
    run = WatchByRunner(fxtBSODdet, install)
    assert ((run.isReady, run.outcome) == (True, 'failure'))
    assert ([record.getMessage() for record in caplog.records
             if (record.levelname == 'WARNING')] == [(
        'The per-run kubeconfig that bound the runner to the approved '
        'cluster changed or became unavailable during the run: its outcome '
        'is not verified.'
    )])


def Environ() -> dict[str, str]:
    '''The environment, without the variable PyTest sets per test phase.'''
    return {
        name: value for (name, value) in os.environ.items()
        if (name != 'PYTEST_CURRENT_TEST')
    }


def test_LiveRunnerTest_ImportStartsNothing(
    runnerStandIn: RunnerStandIn,
    liveMarker: None,
) -> None:
    environ = Environ()
    # Loaded with the process start functions refused, it ran nothing.
    module = LoadLiveTest()
    assert (Environ() == environ)
    assert (runnerStandIn.calls == [])
    test = module.test_WatchByRunner_ObservesTheAuthorizedVMPassively
    assert ([mark.name for mark in test.pytestmark] == ['bsod__runner'])
    assert (module.RUNNER_MARKER == 'bsod__runner')


def test_LiveRunnerTest_GatesInAnAutouseFixture(
    liveTest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Autouse fixtures run before the other fixtures of their scope, so a
    #   skip comes before `fxtBSODdet` is set up.
    [gate] = [
        node for node in ast.walk(ast.parse(LIVE_TEST.read_text('utf-8')))
        if isinstance(node, ast.FunctionDef) and
        (node.name == 'RunnerTargetFxt')
    ]
    [decorator] = gate.decorator_list
    assert (ast.unparse(decorator) == (
        "pytest.fixture(autouse=True, name='runnerTarget')"
    ))
    monkeypatch.setenv(liveTest.TARGET_ENV, f'{NS}/{VM_NAME}')
    monkeypatch.setenv(liveTest.EVIDENCE_ENV, EVIDENCE)
    with pytest.raises(pytest.skip.Exception):
        liveTest.RunnerTargetFxt.__wrapped__(
            SimpleNamespace(config=Config('')),
        )
    assert (liveTest.RunnerTargetFxt.__wrapped__(SimpleNamespace(
        config=Config('bsod__runner'),
    )) == (NS, VM_NAME, Path(EVIDENCE)))


@pytest.mark.parametrize('markexpr', [
    pytest.param(None, id='none'),
    pytest.param('', id='broadDiscovery'),
    pytest.param('bsod', id='bsod'),
    pytest.param('not bsod__runner', id='negated'),
    pytest.param('bsod__runner or bsod', id='combined'),
    pytest.param('(bsod__runner)', id='parenthesized'),
    pytest.param('bsod__runner and bsod__runner', id='repeated'),
])
def test_RunnerTarget_SkipsUnlessTheMarkerIsTheWholeExpression(
    liveTest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    markexpr: str | None,
) -> None:
    monkeypatch.setenv(liveTest.TARGET_ENV, f'{NS}/{VM_NAME}')
    monkeypatch.setenv(liveTest.EVIDENCE_ENV, EVIDENCE)
    with pytest.raises(pytest.skip.Exception):
        liveTest.RunnerTarget(Config(markexpr))


@pytest.mark.parametrize(('target', 'evidence'), [
    pytest.param(None, EVIDENCE, id='unset'),
    pytest.param('', EVIDENCE, id='empty'),
    pytest.param(VM_NAME, EVIDENCE, id='vmOnly'),
    pytest.param(f'{NS}/', EVIDENCE, id='noVM'),
    pytest.param(f'/{VM_NAME}', EVIDENCE, id='noNamespace'),
    pytest.param(f'{NS}/{VM_NAME}/x', EVIDENCE, id='extraPart'),
    pytest.param(f'Synthetic-NS/{VM_NAME}', EVIDENCE, id='upperCase'),
    pytest.param(f'{NS}/{VM_NAME} ', EVIDENCE, id='trailingSpace'),
    pytest.param(f'{NS}/{VM_NAME}', None, id='evidenceUnset'),
    pytest.param(f'{NS}/{VM_NAME}', '', id='evidenceEmpty'),
    pytest.param(f'{NS}/{VM_NAME}', 'relative/evidence', id='evidenceRel'),
])
def test_RunnerTarget_FailsWithoutANamedTarget(
    liveTest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    target: str | None,
    evidence: str | None,
) -> None:
    for (name, value) in (
        (liveTest.TARGET_ENV, target), (liveTest.EVIDENCE_ENV, evidence),
    ):
        monkeypatch.delenv(name, raising=False)
        if (value is not None): monkeypatch.setenv(name, value)
    with pytest.raises(pytest.fail.Exception):
        liveTest.RunnerTarget(Config(liveTest.RUNNER_MARKER))


@pytest.mark.parametrize('markexpr', [
    pytest.param('bsod__runner', id='exact'),
    pytest.param(' bsod__runner ', id='spaced'),
])
def test_RunnerTarget_ReturnsTheNamedTarget(
    liveTest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    markexpr: str,
) -> None:
    monkeypatch.setenv(liveTest.TARGET_ENV, f'{NS}/{VM_NAME}')
    monkeypatch.setenv(liveTest.EVIDENCE_ENV, EVIDENCE)
    assert (liveTest.RunnerTarget(Config(markexpr)) ==
            (NS, VM_NAME, Path(EVIDENCE)))


def Run(outcome: object, exitStat: int = 1) -> SimpleNamespace:
    '''A synthetic `WatchByRunner` result with this `outcome`.'''
    return SimpleNamespace(
        result=SimpleNamespace(
            exitStat=exitStat, stderr='synthetic stderr',
        ),
        runID=RUN_ID,
        outDir=(Path(EVIDENCE) / RUN_ID),
        outcome=outcome,
    )


# The live test passes only the verified outcomes the Fixture classifies.
@pytest.mark.parametrize(('run', 'isPassed'), [
    pytest.param(Run('capture', 0), True, id='capture'),
    pytest.param(Run('noCrash'), True, id='noCrash'),
    pytest.param(Run('startupFailure'), False, id='startupFailure'),
    pytest.param(Run('failure'), False, id='failure'),
    pytest.param(Run(None), False, id='noOutcome'),
])
def test_LiveRunnerTest_DispatchesOnlyTheRunner(
    liveTest: ModuleType,
    tmp_path: Path,
    run: SimpleNamespace,
    isPassed: bool,
) -> None:
    # A symbolic link evidence dir., to show it reaches the Fixture as named.
    evidenceLink = tmp_path.resolve() / 'evidence-link'
    evidenceLink.symlink_to(tmp_path.resolve())
    bsodDet = mock.Mock(spec=['Watch', 'WatchByRunner'])
    bsodDet.WatchByRunner.return_value = run
    test = liveTest.test_WatchByRunner_ObservesTheAuthorizedVMPassively
    target = (NS, VM_NAME, evidenceLink)
    if isPassed:
        test(target, SimpleNamespace(bsodDet=bsodDet))
    else:
        with pytest.raises(AssertionError):
            test(target, SimpleNamespace(bsodDet=bsodDet))
    # The named target only, through the runner: never the watcher. The
    #   evidence dir. is not resolved, so the Fixture can refuse the link.
    bsodDet.WatchByRunner.assert_called_once_with(
        VM_NAME,
        ns=NS,
        fxtInf=NamedDict(bsodDetCfg=NamedDict(artRoot=evidenceLink)),
    )
    bsodDet.Watch.assert_not_called()


@pytest.mark.parametrize(('ini', 'testPath'), [
    pytest.param('pytest--unit.ini', 'test--unit', id='unit'),
    pytest.param('pytest--contract.ini', 'test--contract', id='contract'),
])
def test_CIConfigs_NeverCollectTheLiveSuites(ini: str, testPath: str) -> None:
    workflow = (
        PYTEST_ROOT.parents[1] / '.github/workflows/PR-Gate--PyTest.yml'
    ).read_text(encoding='utf-8')
    runSteps = [
        line.strip() for line in workflow.splitlines()
        if line.strip().startswith('run:')
    ]
    assert (f'run: python -m pytest -c {ini} {testPath}/' in runSteps)
    assert ([step for step in runSteps if ('test--suites' in step)] == [])
    assert (re.search(
        rf'^testpaths = {testPath}$',
        (PYTEST_ROOT / ini).read_text(encoding='utf-8'),
        re.MULTILINE,
    ))
