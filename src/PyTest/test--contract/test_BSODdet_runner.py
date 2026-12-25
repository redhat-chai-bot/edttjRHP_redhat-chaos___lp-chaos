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
fail the test (`processGuard` of `conftest.py`). They also check the gate of
the explicitly selected
live test, `test--suites/ts--bsod/test_BSODdetRunner.py`, with stand-ins.
No runner, watcher, network, cluster or VM is used, and nothing is crashed.
'''
from collections.abc import Callable
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest import mock

import pytest

from fixtures import BSODdet
from libs.CustomTypes import NamedDict
from libs.Utils import CmdExec as CmdExecModule


# Register the real Fixture in this module: `pytest--contract.ini` keeps the
#   root `conftest.py`, which registers it otherwise, out (`--confcutdir`).
FxtBSODdet = BSODdet.FxtBSODdet
PYTEST_ROOT = Path(__file__).parents[1]
LIVE_TEST = PYTEST_ROOT / 'test--suites/ts--bsod/test_BSODdetRunner.py'
NS = 'synthetic-ns'
VM_NAME = 'synthetic-vm'
KCFG = '/synthetic/kubeconfig'
RUN_ID = '20261225T000000Z-watch-4242-17'
EARLIER_RUN_ID = '20261224T000000Z-watch-7-1'
EVIDENCE = '/synthetic/evidence'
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
    `BSOD_DET__EVIDENCE__DIR` of the call. It starts nothing.
    '''

    def __init__(self) -> None:
        self.calls = []
        self.outcomes = []

    def Play(self, *outcomes: tuple[int, Evidence | None] | Exception) -> None:
        self.outcomes.extend(outcomes)

    def __call__(
        self,
        command: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), kwargs))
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
    an empty artifact root, the opt-in for `NS/VM_NAME`, and inherited
    detector and bash startup settings that must not reach the runner.
    '''
    tmpPath = tmp_path.resolve()
    bsodDet = tmpPath / 'bsodDet'
    runner = bsodDet / BSODdet._BD__RUNNER_SCR
    runner.parent.mkdir(parents=True)
    runner.write_text(RUNNER_EXCERPT, encoding='utf-8')
    runner.chmod(0o755)
    artRoot = tmpPath / 'evidence'
    artRoot.mkdir()
    monkeypatch.setenv(BSODdet._BD__RUNNER_OPT_IN_ENV, f'{NS}/{VM_NAME}')
    for (name, value) in (
        ('BSOD_DET__VALIDATE__CRASH_SETTINGS', '/inherited/validator.ps1'),
        ('BSOD_DET__EVIDENCE__MIN_FREE_GIB', '0'),
        ('BSOD_DET__ARMED__TIMEOUT', '1'),
        ('BASH_ENV', '/inherited/startup.sh'),
    ):
        monkeypatch.setenv(name, value)
    return SimpleNamespace(bsodDet=bsodDet, runner=runner, artRoot=artRoot)


def WatchByRunner(
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    **bsodDetCfg: Any,
) -> NamedDict:
    '''Call `WatchByRunner` with the `install` and the extra overrides.'''
    return fxtBSODdet.bsodDet.WatchByRunner(
        VM_NAME,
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
    assert (env['KUBECONFIG'] == KCFG)
    assert (dict(os.environ) == environ)
    assert ((run.result.exitStat, run.runID, run.outDir) ==
            (1, RUN_ID, install.artRoot / RUN_ID))
    assert (run.summary == {'ok': False, 'mode': 'natural-rhov',
                            'runId': RUN_ID})
    assert (run.summaryErr is None)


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


def KeepOnlyTheWatcher(
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watcher = install.bsodDet / BSODdet._BD__WATCH_SCR
    watcher.parent.mkdir(parents=True)
    install.runner.rename(watcher)


@parametrizeFxt
@pytest.mark.parametrize(('prepare', 'bsodDetCfg'), [
    pytest.param(DropOptIn, {}, id='noOptIn'),
    pytest.param(InstallOtherRunner, {}, id='otherRunner'),
    pytest.param(MakeRunnerNotExecutable, {}, id='notExecutable'),
    # The runner refuses a symbolic link as its evidence dir.
    pytest.param(LinkTheArtRoot, {}, id='artRootSymlink'),
    # The watcher alone is no fallback.
    pytest.param(KeepOnlyTheWatcher, {}, id='watcherOnly'),
    pytest.param(None, {'watchOpts': ['--interval', '10']}, id='watchOpts'),
])
def test_WatchByRunner_RefusesBeforeAnyStart(
    runnerStandIn: RunnerStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    install: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    prepare: Callable[[SimpleNamespace, pytest.MonkeyPatch], None] | None,
    bsodDetCfg: dict[str, Any],
) -> None:
    if (prepare is not None): prepare(install, monkeypatch)
    with pytest.raises(BSODdet.RunnerWatchRefused):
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
        fxtInf=NamedDict(bsodDetCfg=NamedDict(artRoot=install.artRoot)),
    )
    # Its install check passed: the call reached the process boundary.
    [(command, _)] = runnerStandIn.calls
    assert (command == [str(bsodDet.resolve() / BSODdet._BD__RUNNER_SCR),
                        '--mode', 'watch'])
    assert ((run.runID, run.summary) == (None, None))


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


def Run(
    exitStat: int,
    summary: dict[str, Any] | None,
    summaryErr: Exception | None = None,
    runID: str | None = RUN_ID,
) -> SimpleNamespace:
    '''A synthetic `WatchByRunner` result.'''
    return SimpleNamespace(
        result=SimpleNamespace(exitStat=exitStat, stderr='synthetic stderr'),
        runID=runID,
        outDir=(None if (runID is None) else (Path(EVIDENCE) / runID)),
        summary=summary,
        summaryErr=summaryErr,
    )


@pytest.mark.parametrize(('run', 'isPassed'), [
    pytest.param(Run(0, {'ok': True, 'runId': RUN_ID}), True, id='capture'),
    pytest.param(Run(1, {'ok': False, 'runId': RUN_ID}), True, id='noCrash'),
    pytest.param(Run(2, None, runID=None), False, id='noRunDir'),
    pytest.param(Run(1, None), False, id='noSummary'),
    pytest.param(
        Run(1, {'ok': True, 'runId': RUN_ID}), False, id='okWithoutPass',
    ),
    pytest.param(
        Run(0, {'ok': False, 'runId': RUN_ID}), False, id='passWithoutOk',
    ),
    pytest.param(
        Run(1, {'ok': False, 'runId': 'other-run'}), False, id='otherRunID',
    ),
    pytest.param(
        Run(1, None, ValueError('synthetic')), False, id='summaryErr',
    ),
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
