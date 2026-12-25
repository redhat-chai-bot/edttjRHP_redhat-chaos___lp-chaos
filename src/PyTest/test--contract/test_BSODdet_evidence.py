'''
Offline evidence contract tests for the `fxtBSODdet` Fixture, not isolated
Python units.

These tests drive the real Fixture (indirect parametrization), `BSODdet.Watch`,
`NamedDict` merges, `CmdExec`, path resolution and JSON parsing together. Only
the process boundary is replaced: `subprocess.run`, as `libs.Utils.CmdExec`
looks it up, is an inert stand-in that records the call and writes fabricated
evidence, if any, where the watcher would write it. The detector install path
holds no watcher, and the process start functions of `subprocess` and `os`
(`GUARDED`) fail the test. No watcher, network, cluster or VM is used, and
nothing is crashed.
'''
from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest

from fixtures import BSODdet
from libs.CustomTypes import NamedDict
from libs.Utils import CmdExec as CmdExecModule


# Register the real Fixture in this module: `pytest--contract.ini` keeps the
#   root `conftest.py`, which registers it otherwise, out (`--confcutdir`).
FxtBSODdet = BSODdet.FxtBSODdet
NS = 'synthetic-ns'
VM_NAME = 'synthetic-vm'
KCFG = '/synthetic/kubeconfig'
FXT_PARAM = {
    'ns': NS,
    'kCfg': KCFG,
    'fxtInf': NamedDict(bsodDetCfg=NamedDict(
        watchOpts=['--interval', '10'],
        bsodDetEnv={'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass'},
    )),
    'testPars': NamedDict(vmName=VM_NAME),
}
# Lower-case, it is a DNS label: the watcher derives a VirtualMachineExport
#   name from it.
RUN_ID_RE = re.compile(r'[0-9]{8}T[0-9]{6}Z--[0-9a-f]{8}')
WATCHER_STDOUT = 'synthetic watcher output\n'
# Variables the Fixture sets for the watcher over the inherited environment.
FXT_ENV = ('BSOD_DET__SNAPSHOT__CLASS', 'BSOD_DET__ARMED__TIMEOUT',
           'KUBECONFIG', 'BSOD_DET__NS')
# The process start functions refused for the whole test, besides the
#   stand-in. The other `os.exec*` and `os.spawn*` functions use these.
GUARDED = (
    (subprocess, 'Popen'), (os, 'system'), (os, 'posix_spawn'),
    (os, 'posix_spawnp'), (os, 'fork'), (os, 'forkpty'), (os, 'execv'),
    (os, 'execve'),
)
parametrizeFxt = pytest.mark.parametrize(
    'fxtBSODdet', [FXT_PARAM], ids=['synthetic'], indirect=True,
)
Evidence = Callable[[Path, str], None]


def Summary(runID: str, ok: bool, **fields: Any) -> dict[str, Any]:
    '''A fabricated `evidence-summary.json` object of a `natural-rhov` run.'''
    return {
        'ok': ok,
        'mode': 'natural-rhov',
        'runId': runID,
        'stageErrors': [],
        'invalidArtifacts': [],
        'missingRequiredArtifactTypes': [],
        **fields,
    }


def WriteSummaryBytes(data: bytes | None) -> Evidence:
    '''Evidence: a run dir. with `watcher.log` and the raw summary, if any.'''
    def Write(outDir: Path, runID: str) -> None:
        outDir.mkdir()
        (outDir / 'watcher.log').write_text(
            'synthetic watcher log\n', encoding='utf-8',
        )
        if (data is not None):
            (outDir / 'evidence-summary.json').write_bytes(data)
    return Write


def WriteSummary(ok: bool, **fields: Any) -> Evidence:
    '''Evidence: a run dir. with `watcher.log` and a JSON object summary.'''
    def Write(outDir: Path, runID: str) -> None:
        WriteSummaryBytes(
            json.dumps(Summary(runID, ok, **fields)).encode('utf-8'),
        )(outDir, runID)
    return Write


def WriteSummaryDir(outDir: Path, runID: str) -> None:
    '''Evidence: a run dir. whose `evidence-summary.json` is a dir.'''
    WriteSummaryBytes(None)(outDir, runID)
    (outDir / 'evidence-summary.json').mkdir()


def WriteUnreadableSummary(outDir: Path, runID: str) -> None:
    '''Evidence: a run dir. whose summary has no permission bits.'''
    WriteSummary(True)(outDir, runID)
    (outDir / 'evidence-summary.json').chmod(0)


def NoModeFileIsReadable(tmpPath: Path) -> bool:
    '''Whether a file without permission bits can be read, e.g. by root.'''
    probe = tmpPath / 'probe'
    probe.write_bytes(b'')
    probe.chmod(0)
    try:
        probe.read_bytes()
    except PermissionError:
        return False
    finally:
        probe.chmod(0o600)
        probe.unlink()
    return True


class WatcherStandIn:
    '''
    Inert stand-in for `subprocess.run`, as `libs.Utils.CmdExec` looks it up.

    Each call records its arguments and plays the next queued outcome: an
    exception to raise, or `(exitStat, evidence)`. `evidence(outDir, runID)`,
    unless `None`, writes the fabricated evidence of a watcher run into the
    run dir. named by the `--out` and `--run-id` options of the call. It
    starts nothing.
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
        if not self.outcomes: pytest.fail('Unexpected watcher call.')
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception): raise outcome
        (exitStat, evidence) = outcome
        if (evidence is not None):
            runID = command[command.index('--run-id') + 1]
            evidence(Path(command[command.index('--out') + 1]) / runID, runID)
        return subprocess.CompletedProcess(
            command, exitStat, stdout=WATCHER_STDOUT, stderr='',
        )


def RefuseProcess(*args: Any, **kwargs: Any) -> NoReturn:
    '''Fail the test on a process start that bypasses the stand-in.'''
    pytest.fail('A real process start was attempted.')


@pytest.fixture(name='watcherStandIn')
def WatcherStandInFxt(monkeypatch: pytest.MonkeyPatch) -> WatcherStandIn:
    '''Replace the process boundary of `CmdExec`, and refuse other starts.'''
    standIn = WatcherStandIn()
    for (module, name) in GUARDED:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, RefuseProcess)
    monkeypatch.setattr(CmdExecModule, 'subprocess', SimpleNamespace(
        run=standIn, SubprocessError=subprocess.SubprocessError,
    ))
    # The default armed deadline applies unless a test sets one.
    monkeypatch.delenv('BSOD_DET__ARMED__TIMEOUT', raising=False)
    return standIn


@pytest.fixture(name='paths')
def Paths(tmp_path: Path) -> SimpleNamespace:
    '''
    An existing, empty artifact root and a detector install path that holds
    no watcher, both under `tmp_path`.
    '''
    tmpPath = tmp_path.resolve()
    artRoot = tmpPath / 'evidence'
    artRoot.mkdir()
    return SimpleNamespace(
        artRoot=artRoot, bsodDet=tmpPath / 'bsodDet', tmpPath=tmpPath,
    )


def Watch(
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    watchOpts: list[str] | None = None,
    bsodDetEnv: dict[str, str] | None = None,
    **fxtCfgArgs: Any,
) -> NamedDict:
    '''Call `Watch` with the `paths` and the extra per-call overrides.'''
    return fxtBSODdet.bsodDet.Watch(
        fxtBSODdet.testPars.vmName,
        fxtInf=NamedDict(
            rootPath=NamedDict(bsodDet=paths.bsodDet),
            bsodDetCfg=NamedDict(
                artRoot=paths.artRoot,
                watchOpts=(watchOpts or []),
                bsodDetEnv=(bsodDetEnv or {}),
            ),
        ),
        **fxtCfgArgs,
    )


def Snapshot(path: Path) -> list[str]:
    '''Every path under `path`, to show what was created.'''
    return sorted(str(item.relative_to(path)) for item in path.rglob('*'))


@parametrizeFxt
def test_FxtBSODdet_MergesParametrizationAndStartsNothing(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
) -> None:
    detCfg = fxtBSODdet.fxtInf.bsodDetCfg
    assert (fxtBSODdet.ns == NS)
    assert (fxtBSODdet.testPars == {'vmName': VM_NAME})
    # The default empty list and dict merge with the parametrized ones.
    assert (detCfg.watchOpts == ['--interval', '10'])
    assert (detCfg.bsodDetEnv == {
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
    })
    assert isinstance(detCfg.artRoot, Path)
    assert (fxtBSODdet.bsodDet.iPars.fxtCfgObj.kCfg == KCFG)
    assert (watcherStandIn.calls == [])


@parametrizeFxt
@pytest.mark.parametrize(('exitStat', 'ok', 'stageErrors'), [
    pytest.param(0, True, [], id='evidenceVerified'),
    pytest.param(
        1, False,
        [{'stage': 'detection', 'error': 'synthetic: no capture decision'}],
        id='noCaptureDecision',
    ),
])
def test_Watch_ReturnsThisRunsFabricatedSummaryUnjudged(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
    exitStat: int,
    ok: bool,
    stageErrors: list[dict[str, str]],
) -> None:
    artRoot = paths.artRoot
    # Earlier runs in the same artifact root are never taken for this one.
    earlier = artRoot / '20261201T000000Z--0123abcd'
    WriteSummary(True)(earlier, earlier.name)
    before = (earlier / 'evidence-summary.json').read_bytes()
    environ = dict(os.environ)
    watcherStandIn.Play((exitStat, WriteSummary(ok, stageErrors=stageErrors)))
    caplog.set_level(logging.INFO)
    run = Watch(fxtBSODdet, paths)
    [(command, kwargs)] = watcherStandIn.calls
    assert RUN_ID_RE.fullmatch(run.runID)
    assert (command == [
        str(paths.bsodDet / BSODdet._BD__WATCH_SCR),
        '--ns', NS,
        '--vm', VM_NAME,
        '--out', str(artRoot),
        '--evidence-mount', str(artRoot),
        '--run-id', run.runID,
        '--interval', '10',
    ])
    # A list command without a shell, and no time limit: `Watch` blocks
    #   until the watcher exits.
    assert ((kwargs['shell'], 'timeout' in kwargs) == (False, False))
    env = kwargs['env']
    assert ({name: env[name] for name in FXT_ENV} == {
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
        'BSOD_DET__ARMED__TIMEOUT': '3600',
        'KUBECONFIG': KCFG,
        'BSOD_DET__NS': NS,
    })
    assert ({name: value for (name, value) in env.items()
             if name not in FXT_ENV} ==
            {name: value for (name, value) in environ.items()
             if name not in FXT_ENV})
    assert (dict(os.environ) == environ)
    assert ((run.result.exitStat, run.result.success, run.result.stdout) ==
            (exitStat, (exitStat == 0), WATCHER_STDOUT))
    assert (run.outDir == (artRoot / run.runID))
    # The parsed summary of this run, unchanged: the Fixture does not judge.
    assert (run.summary ==
            Summary(run.runID, ok, stageErrors=stageErrors))
    assert (run.summaryErr is None)
    assert ((earlier / 'evidence-summary.json').read_bytes() == before)
    assert (Snapshot(artRoot) == sorted([
        earlier.name, f'{earlier.name}/evidence-summary.json',
        f'{earlier.name}/watcher.log', run.runID,
        f'{run.runID}/evidence-summary.json', f'{run.runID}/watcher.log',
    ]))
    assert ([record.levelno for record in caplog.records] == [logging.INFO])


@parametrizeFxt
@pytest.mark.parametrize('linkPaths', [
    pytest.param(False, id='relative'),
    pytest.param(True, id='symlink'),
])
def test_Watch_ResolvesItsPathsForTheWatcherAndOutDir(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    linkPaths: bool,
) -> None:
    if linkPaths:
        (paths.tmpPath / 'evidence-link').symlink_to(paths.artRoot)
        (paths.tmpPath / 'bsodDet-link').symlink_to(paths.bsodDet)
        callPaths = SimpleNamespace(
            artRoot=(paths.tmpPath / 'evidence-link'),
            bsodDet=(paths.tmpPath / 'bsodDet-link'),
        )
    else:
        # A rel. path is resolved against CWD at the time it is used.
        monkeypatch.chdir(paths.tmpPath)
        callPaths = SimpleNamespace(
            artRoot=Path('evidence'), bsodDet=Path('bsodDet'),
        )
    watcherStandIn.Play((0, WriteSummary(True)))
    run = Watch(fxtBSODdet, callPaths)
    [(command, _)] = watcherStandIn.calls
    assert (command[0] == str(paths.bsodDet / BSODdet._BD__WATCH_SCR))
    assert (command[command.index('--out') + 1] == str(paths.artRoot))
    assert (command[command.index('--evidence-mount') + 1] ==
            str(paths.artRoot))
    assert (run.outDir == (paths.artRoot / run.runID))
    assert (run.summary == Summary(run.runID, True))


@parametrizeFxt
@pytest.mark.parametrize('evidence', [
    pytest.param(None, id='noRunDir'),
    pytest.param(WriteSummaryBytes(None), id='runDirWithoutSummary'),
])
def test_Watch_ReturnsNoSummaryWhenTheWatcherWroteNone(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
    evidence: Evidence | None,
) -> None:
    # E.g. a preflight failure, before or after the run dir. is created.
    watcherStandIn.Play((1, evidence))
    run = Watch(fxtBSODdet, paths)
    assert ((run.result.exitStat, run.result.success) == (1, False))
    assert (run.outDir == (paths.artRoot / run.runID))
    assert (run.summary is None)
    # An absent summary is not an error.
    assert (run.summaryErr is None)
    assert ([record for record in caplog.records
             if (record.levelno >= logging.WARNING)] == [])


@parametrizeFxt
@pytest.mark.parametrize(('evidence', 'errType', 'errText'), [
    pytest.param(
        WriteSummaryBytes(b'\xff{}'), UnicodeDecodeError, None, id='notUTF8',
    ),
    pytest.param(
        WriteSummaryBytes(b'{"ok": tru'), json.JSONDecodeError, None,
        id='notJSON',
    ),
    pytest.param(
        WriteSummaryBytes(b'[' * 100000), RecursionError, None, id='tooDeep',
    ),
    pytest.param(
        WriteSummaryBytes(b'null'), ValueError,
        'Not a JSON object: `NoneType`.', id='null',
    ),
    pytest.param(
        WriteSummaryBytes(b'[{"ok": true}]'), ValueError,
        'Not a JSON object: `list`.', id='array',
    ),
    pytest.param(WriteSummaryDir, IsADirectoryError, None, id='directory'),
    pytest.param(
        WriteUnreadableSummary, PermissionError, None, id='unreadable',
    ),
])
def test_Watch_KeepsTheRunWithSummaryErrForAnUnusableSummary(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
    evidence: Evidence,
    errType: type[Exception],
    errText: str | None,
) -> None:
    if (errType is PermissionError) and NoModeFileIsReadable(paths.tmpPath):
        pytest.skip('A file without permission bits is readable here.')
    watcherStandIn.Play((1, evidence))
    run = Watch(fxtBSODdet, paths)
    summaryFile = paths.artRoot / run.runID / 'evidence-summary.json'
    assert (type(run.summaryErr) is errType)
    if (errText is not None): assert (str(run.summaryErr) == errText)
    assert (run.summary is None)
    # The run result stays available for inspection.
    assert ((run.result.exitStat, run.result.stdout) == (1, WATCHER_STDOUT))
    assert (run.outDir == summaryFile.parent)
    assert ([(record.levelno, record.getMessage())
             for record in caplog.records
             if (record.levelno >= logging.WARNING)] == [(
        logging.WARNING,
        (f'Unreadable or invalid evidence summary `{summaryFile}`: '
         f'{run.summaryErr!r}.'),
    )])


@parametrizeFxt
@pytest.mark.parametrize('startErr', [
    pytest.param(FileNotFoundError('synthetic: no watcher'), id='notFound'),
    pytest.param(
        PermissionError('synthetic: not executable'), id='notExecutable',
    ),
])
def test_Watch_ReturnsTheRunWhenTheWatcherCannotStart(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    startErr: Exception,
) -> None:
    # E.g. no detector at the install path, as before its installer is run.
    watcherStandIn.Play(startErr)
    run = Watch(fxtBSODdet, paths)
    assert (len(watcherStandIn.calls) == 1)
    assert ((run.result.exitStat, run.result.success, run.result.stderr) ==
            (-2, False, str(startErr)))
    assert ((run.summary, run.summaryErr) == (None, None))
    assert (Snapshot(paths.artRoot) == [])


@parametrizeFxt
def test_Watch_AppliesCallOverridesToThatCallOnly(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
) -> None:
    fxtCfgObj = fxtBSODdet.bsodDet.iPars.fxtCfgObj
    environ = dict(os.environ)
    watcherStandIn.Play((1, None), (1, None))
    runs = [
        Watch(
            fxtBSODdet, paths,
            watchOpts=['--miss', '3'],
            bsodDetEnv={'BSOD_DET__ARMED__TIMEOUT': '900'},
            ns='call-ns',
        ),
        Watch(fxtBSODdet, paths),
    ]
    calls = watcherStandIn.calls
    # Matching lists append the call options to the configured ones.
    assert ([command[command.index('--run-id') + 2:]
             for (command, _) in calls] ==
            [['--interval', '10', '--miss', '3'], ['--interval', '10']])
    assert ([command[command.index('--ns') + 1] for (command, _) in calls] ==
            ['call-ns', NS])
    assert ([(kwargs['env']['BSOD_DET__NS'],
              kwargs['env']['BSOD_DET__ARMED__TIMEOUT'])
             for (_, kwargs) in calls] == [('call-ns', '900'), (NS, '3600')])
    # Each call has its own run ID and run dir.
    assert (len({run.runID for run in runs}) == 2)
    assert ([run.outDir for run in runs] ==
            [(paths.artRoot / run.runID) for run in runs])
    assert (fxtBSODdet.bsodDet.iPars.fxtCfgObj is fxtCfgObj)
    assert (fxtCfgObj.ns == NS)
    assert (fxtCfgObj.fxtInf.bsodDetCfg.watchOpts == ['--interval', '10'])
    assert (fxtCfgObj.fxtInf.bsodDetCfg.bsodDetEnv == {
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
    })
    assert (dict(os.environ) == environ)


@parametrizeFxt
@pytest.mark.parametrize(('fxtInf', 'errType', 'message'), [
    # `NamedDict` merges reject a `str` at a `Path` setting.
    pytest.param(
        lambda paths: NamedDict(bsodDetCfg=NamedDict(
            artRoot=str(paths.artRoot),
        )),
        TypeError,
        re.escape("`['fxtInf']['bsodDetCfg']['artRoot']`"),
        id='artRootStr',
    ),
    pytest.param(
        lambda paths: NamedDict(rootPath=NamedDict(
            bsodDet=str(paths.bsodDet),
        )),
        TypeError,
        re.escape("`['fxtInf']['rootPath']['bsodDet']`"),
        id='rootPathStr',
    ),
    pytest.param(
        lambda paths: NamedDict(bsodDetCfg=NamedDict(
            watchOpts=['--run-id', 'synthetic'],
        )),
        ValueError,
        re.escape('The `watchOpts` must not contain: --run-id.'),
        id='managedOption',
    ),
])
def test_Watch_RefusesAnInvalidCallOverrideBeforeAnyStart(
    watcherStandIn: WatcherStandIn,
    fxtBSODdet: BSODdet.FxtObjBSODdet,
    paths: SimpleNamespace,
    fxtInf: Callable[[SimpleNamespace], NamedDict],
    errType: type[Exception],
    message: str,
) -> None:
    with pytest.raises(errType, match=message):
        fxtBSODdet.bsodDet.Watch(VM_NAME, fxtInf=fxtInf(paths))
    assert (watcherStandIn.calls == [])
    assert (Snapshot(paths.tmpPath) == ['evidence'])
