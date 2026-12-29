'''
Offline tests of the background runner watch helper of the `ts--bsod` test
cases, `test--suites/ts--bsod/BgRunnerWatch.py`, not isolated Python units.

Each test loads a fresh copy of the helper and drives it with a fake
`bsodDet`, whose `WatchByRunner` records the call, blocks until the test
releases it, then returns a sentinel or raises a canned exception. The armed
readiness check reads inert synthetic run dirs. under `tmp_path`, with the
run dir. name pattern and ready file check of the real Fixture module. The
process start functions of `subprocess` and `os` fail the test
(`processGuard` of `conftest.py`). No Fixture call, runner, watcher,
network, cluster or VM is used, and nothing is crashed.
'''
from collections.abc import Callable, Iterator
import importlib.util
import logging
import os
from pathlib import Path
import re
import threading
import time
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from fixtures import BSODdet
from libs.CustomTypes import NamedDict


pytestmark = pytest.mark.usefixtures('processGuard')
PYTEST_ROOT = Path(__file__).parents[3]
HELPER = PYTEST_ROOT / 'test--suites/ts--bsod/BgRunnerWatch.py'
THREAD_NAME = 'bsodDet-bgRunnerWatch'
NS = 'synthetic-ns'
VM_NAME = 'synthetic-vm'
ARMED_ENV = 'BSOD_DET__ARMED__TIMEOUT'
RUN_ID = '20261229T000000Z-watch-4242-17'
EARLIER_RUN_ID = '20261228T000000Z-watch-7-1'
# A safety net only: each test releases the fake itself.
LIMIT = 30
# A short `WaitArmed` for a watcher that must not be taken as armed.
SHORT = 0.05
TICK = 0.01


class SyntheticBlockError(Exception):
    '''A failure of the `with` block of a test.'''


class SyntheticBaseError(BaseException):
    '''A `BaseException` of the call that is not an `Exception`.'''


class FakeBSODdet:
    '''
    A stand-in `bsodDet`. Its `WatchByRunner` records the call, its thread
    and the environment it sees, runs `onCall`, if set, blocks until
    `release` is set, then raises `err`, if set, or returns the sentinel
    `result`. Its `Watch` only records a call.
    '''

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], threading.Thread]] = []
        self.watchCalls: list[tuple[tuple, dict]] = []
        self.environs: list[dict[str, str]] = []
        self.called = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.result = object()
        self.err: BaseException | None = None
        self.onCall: Callable[[], object] | None = None

    def Watch(self, *args: Any, **kwArgs: Any) -> None:
        self.watchCalls.append((args, kwArgs))

    def WatchByRunner(self, vmName: str, **fxtCfgArgs: Any) -> object:
        self.calls.append((vmName, fxtCfgArgs, threading.current_thread()))
        self.environs.append(Environ())
        if (self.onCall is not None): self.onCall()
        self.called.set()
        if not self.release.wait(LIMIT):
            raise AssertionError('The fake `WatchByRunner` was not released.')
        self.finished.set()
        if (self.err is not None):
            raise self.err
        return self.result


def LoadHelper() -> ModuleType:
    '''A fresh copy of the helper module, with its own process-wide lock.'''
    spec = importlib.util.spec_from_file_location(
        'bsoddet_bg_runner_watch_copy', HELPER,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(name='helper')
def Helper() -> ModuleType:
    return LoadHelper()


@pytest.fixture(name='fake')
def Fake() -> Iterator[FakeBSODdet]:
    '''A `FakeBSODdet`, released at teardown, where its calls must end.'''
    fake = FakeBSODdet()
    yield fake
    fake.release.set()
    for (_, _, thread) in fake.calls:
        thread.join(LIMIT)
        assert not thread.is_alive()


@pytest.fixture(autouse=True, name='environUnchanged')
def EnvironUnchanged() -> Iterator[None]:
    '''Fail a test after which `os.environ` changed.'''
    environ = Environ()
    yield
    assert (Environ() == environ), 'The test changed `os.environ`.'


@pytest.fixture(name='artRoot')
def ArtRoot(tmp_path: Path) -> Path:
    '''An empty synthetic evidence dir.'''
    artRoot = tmp_path.resolve() / 'evidence'
    artRoot.mkdir()
    return artRoot


def New(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    armedTimeout: Any = 900,
) -> Any:
    '''A `BgRunnerWatch` of the synthetic target.'''
    return helper.BgRunnerWatch(
        fake, VM_NAME, ns=NS, artRoot=artRoot, armedTimeout=armedTimeout,
    )


def Environ() -> dict[str, str]:
    '''The environment, without the variable PyTest sets per test phase.'''
    return {
        name: value for (name, value) in os.environ.items()
        if (name != 'PYTEST_CURRENT_TEST')
    }


def HelperThreads() -> list[threading.Thread]:
    '''The live threads of the helper.'''
    return [
        thread for thread in threading.enumerate()
        if (thread.name == THREAD_NAME)
    ]


def WriteRun(artRoot: Path, runID: str, ready: str | None = None) -> Path:
    '''A synthetic runner run dir., with a ready file holding `ready`.'''
    outDir = artRoot / runID
    outDir.mkdir()
    if (ready is not None):
        (outDir / 'watcher-ready').write_text(ready, encoding='utf-8')
    return outDir


def test_ImportInitAndEnter_StartNothing(
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    environ = Environ()
    # Loaded with the process start functions refused, it ran nothing.
    helper = LoadHelper()
    watch = New(helper, fake, artRoot)
    with watch as entered:
        assert (entered is watch)
        assert (fake.calls == [])
    assert ((fake.calls, fake.watchCalls) == ([], []))
    assert (HelperThreads() == [])
    assert (Environ() == environ)
    assert (list(artRoot.iterdir()) == [])
    # Never collected: the live suites collect only `test_*.py` files. A
    #   test file there imports it by name: the default `prepend` import
    #   mode puts its dir. (not a package) on `sys.path`.
    pytestIni = (PYTEST_ROOT / 'pytest.ini').read_text(encoding='utf-8')
    assert re.search(r'^python_files = test_\*\.py$', pytestIni, re.MULTILINE)
    assert not HELPER.name.startswith('test_')
    assert ('import-mode' not in pytestIni)
    assert not (HELPER.parent / '__init__.py').exists()


def test_Start_ReturnsWhileTheCallRunsInTheBackground(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)
        # `Start` returned while the call is still blocked.
        assert not fake.finished.is_set()
        [(_, _, thread)] = fake.calls
        assert (thread is not threading.current_thread())
        assert (thread.is_alive() and not thread.daemon)
        fake.release.set()
        assert (watch.Wait() is fake.result)
    assert not thread.is_alive()


@pytest.mark.parametrize('armedTimeout', [
    pytest.param(1, id='shortest'),
    pytest.param(900, id='typical'),
    pytest.param(999_999_999, id='longest'),
])
def test_Init_ForwardsTheTargetAndArmedTimeoutPerCall(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    armedTimeout: int,
) -> None:
    # Not inherited, so only the call overrides can set the window.
    monkeypatch.delenv(ARMED_ENV, raising=False)
    # A symbolic link evidence dir., to show it reaches the call as named.
    evidenceLink = tmp_path.resolve() / 'evidence-link'
    evidenceLink.symlink_to(artRoot)
    environ = Environ()
    with New(helper, fake, evidenceLink, armedTimeout) as watch:
        watch.Start()
        fake.release.set()
        watch.Wait()
    [(vmName, fxtCfgArgs, _)] = fake.calls
    assert (vmName == VM_NAME)
    assert (fxtCfgArgs == {
        'ns': NS,
        'fxtInf': NamedDict(bsodDetCfg=NamedDict(
            artRoot=evidenceLink,
            bsodDetEnv={ARMED_ENV: str(armedTimeout)},
        )),
    })
    fxtInf = fxtCfgArgs['fxtInf']
    assert (type(fxtInf) is type(fxtInf.bsodDetCfg) is NamedDict)
    assert (fxtInf.bsodDetCfg.artRoot is evidenceLink)
    # Through `WatchByRunner` only, and `os.environ` is left unchanged,
    #   during the call too.
    assert (fake.watchCalls == [])
    assert (fake.environs == [environ])
    assert (ARMED_ENV not in fake.environs[0])
    assert (Environ() == environ)
    # The Fixture merge of these call overrides replaces only the window of
    #   the configured runner settings.
    fxtCfg = (BSODdet._DEF__FXT_CFG | NamedDict(fxtInf=NamedDict(
        bsodDetCfg=NamedDict(bsodDetEnv={
            ARMED_ENV: '60', 'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-class',
        }),
    ))) | NamedDict(fxtCfgArgs)
    assert (fxtCfg.ns == NS)
    assert (fxtCfg.fxtInf.bsodDetCfg.artRoot == evidenceLink)
    assert (fxtCfg.fxtInf.bsodDetCfg.bsodDetEnv == {
        ARMED_ENV: str(armedTimeout),
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-class',
    })


@pytest.mark.parametrize('armedTimeout', [
    pytest.param(0, id='zero'),
    pytest.param(-1, id='negative'),
    pytest.param(1_000_000_000, id='tenDigits'),
    pytest.param(True, id='bool'),
    pytest.param(900.0, id='float'),
    pytest.param(float('inf'), id='infinite'),
    pytest.param(float('nan'), id='nan'),
    pytest.param('900', id='str'),
    pytest.param(None, id='none'),
])
def test_Init_RejectsAnInvalidArmedTimeout(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    armedTimeout: Any,
) -> None:
    with pytest.raises(ValueError, match='`armedTimeout` must be an `int`'):
        New(helper, fake, artRoot, armedTimeout)
    assert (fake.calls == [])


@pytest.mark.parametrize('artRoot', [
    pytest.param(None, id='none'),
    pytest.param('/synthetic/evidence', id='str'),
])
def test_Init_RejectsANonPathArtRoot(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Any,
) -> None:
    # The Fixture merge takes only a `Path` there: refused before a start.
    with pytest.raises(TypeError, match='`artRoot` must be a `Path`'):
        New(helper, fake, artRoot)
    assert (fake.calls == [])


@pytest.mark.parametrize('newErr', [
    pytest.param(
        lambda: BSODdet.RunnerWatchRefused('synthetic refusal'), id='refused',
    ),
    pytest.param(lambda: RuntimeError('synthetic failure'), id='failure'),
    pytest.param(lambda: SyntheticBaseError('synthetic'), id='baseException'),
])
def test_Wait_ReraisesTheExactErrorOfTheCall(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    newErr: Callable[[], BaseException],
) -> None:
    fake.err = err = newErr()
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        fake.release.set()
        for _ in range(2):
            with pytest.raises(type(err)) as excInfo:
                watch.Wait()
            assert (excInfo.value is err)
    # Retrieved by `Wait`: the exit raises nothing more.
    assert (len(fake.calls) == 1)


def test_Exit_RaisesAnErrorOfTheCallNoWaitRetrieved(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    fake.err = err = BSODdet.RunnerWatchRefused('synthetic refusal')
    with pytest.raises(BSODdet.RunnerWatchRefused) as excInfo:
        with New(helper, fake, artRoot) as watch:
            watch.Start()
            fake.release.set()
    assert (excInfo.value is err)


@pytest.mark.parametrize('isRaising', [
    pytest.param(False, id='normalExit'),
    pytest.param(True, id='blockRaises'),
])
def test_Exit_JoinsTheCallWithoutInterruptingIt(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    monkeypatch: pytest.MonkeyPatch,
    isRaising: bool,
) -> None:
    blockErr = SyntheticBlockError('synthetic block failure')
    joins = []
    threads = []

    def Block() -> None:
        with New(helper, fake, artRoot) as watch:
            watch.Start()
            assert fake.called.wait(LIMIT)
            [(_, _, thread)] = fake.calls
            threads.append(thread)
            join = thread.join

            def Join(timeout: float | None = None) -> None:
                joins.append(timeout)
                # Only this join releases the call, so the exit waits for it.
                fake.release.set()
                join(timeout)

            monkeypatch.setattr(thread, 'join', Join)
            if isRaising:
                raise blockErr

    if isRaising:
        with pytest.raises(SyntheticBlockError) as excInfo:
            Block()
        assert (excInfo.value is blockErr)
    else:
        Block()
    # One join without a time limit, and the call ran to its end.
    assert (joins == [None])
    assert fake.finished.is_set()
    assert not threads[0].is_alive()


def test_Exit_LogsTheCallErrorWhenTheBlockRaises(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake.err = BSODdet.RunnerWatchRefused('synthetic refusal')
    blockErr = SyntheticBlockError('synthetic block failure')
    with caplog.at_level(logging.WARNING):
        with pytest.raises(SyntheticBlockError) as excInfo:
            with New(helper, fake, artRoot) as watch:
                watch.Start()
                fake.release.set()
                raise blockErr
    assert (excInfo.value is blockErr)
    # The block exception names the call exception, which is also logged.
    note = (
        'The background `WatchByRunner` call raised '
        "RunnerWatchRefused('synthetic refusal')."
    )
    assert (excInfo.value.__notes__ == [note])
    [record] = [
        record for record in caplog.records
        if ('background `WatchByRunner`' in record.getMessage())
    ]
    assert (record.levelno == logging.WARNING)
    assert (record.exc_info[1] is fake.err)


def test_Start_RefusesADuplicateLaunch(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    first = New(helper, fake, artRoot)
    with pytest.raises(RuntimeError, match='inside its `with` block'):
        first.Start()
    with first:
        first.Start()
        assert fake.called.wait(LIMIT)
        with pytest.raises(RuntimeError, match='already started'):
            first.Start()
        with pytest.raises(RuntimeError, match='single use'):
            with first:
                pass
        # Another helper of this process, while the call runs.
        with New(helper, FakeBSODdet(), artRoot) as second:
            with pytest.raises(RuntimeError, match='has not returned yet'):
                second.Start()
        fake.release.set()
        assert (first.Wait() is fake.result)
    with pytest.raises(RuntimeError, match='inside its `with` block'):
        first.Start()
    assert (len(fake.calls) == 1)
    # Once the call returned, another helper can start its own.
    other = FakeBSODdet()
    other.release.set()
    with New(helper, other, artRoot) as third:
        third.Start()
        assert (third.Wait() is other.result)


def test_Start_ReleasesTheProcessLockWhenTheThreadCannotStart(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    err = RuntimeError("can't start new thread")

    class UnstartableThread(threading.Thread):
        def start(self) -> None:
            raise err

    # Only the helper copy of this test sees the stand-in thread class.
    monkeypatch.setattr(helper, 'threading', SimpleNamespace(
        **{**vars(threading), 'Thread': UnstartableThread},
    ))
    with New(helper, fake, artRoot) as watch:
        with pytest.raises(RuntimeError) as excInfo:
            watch.Start()
        assert (excInfo.value is err)
        # Not started, so nothing to wait for or join at the exit.
        with pytest.raises(RuntimeError, match='Start this'):
            watch.Wait()
    assert (fake.calls == [])
    monkeypatch.setattr(helper, 'threading', threading)
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        fake.release.set()
        assert (watch.Wait() is fake.result)


def test_WaitAndWaitArmed_RefuseBeforeStart(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    with New(helper, fake, artRoot) as watch:
        with pytest.raises(RuntimeError, match='Start this'):
            watch.Wait()
        with pytest.raises(RuntimeError, match='Start this'):
            watch.WaitArmed(SHORT, interval=TICK)
    assert (fake.calls == [])


@pytest.mark.parametrize(('timeout', 'interval'), [
    pytest.param(0, TICK, id='zeroTimeout'),
    pytest.param(-1, TICK, id='negativeTimeout'),
    pytest.param(float('inf'), TICK, id='infiniteTimeout'),
    pytest.param(float('nan'), TICK, id='nanTimeout'),
    pytest.param(True, TICK, id='boolTimeout'),
    pytest.param('1', TICK, id='strTimeout'),
    pytest.param(None, TICK, id='noneTimeout'),
    pytest.param(10**400, TICK, id='hugeIntTimeout'),
    pytest.param(SHORT, 0, id='zeroInterval'),
    pytest.param(SHORT, float('inf'), id='infiniteInterval'),
    pytest.param(SHORT, threading.TIMEOUT_MAX * 2, id='intervalOverMax'),
])
def test_WaitArmed_RejectsAnInvalidWait(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    timeout: Any,
    interval: Any,
) -> None:
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        with pytest.raises(ValueError, match='a positive number of seconds'):
            watch.WaitArmed(timeout, interval=interval)
        fake.release.set()
        watch.Wait()


def test_WaitArmed_TellsTheStartFromTheArmedWatcher(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    # An earlier armed run: not the one of this call.
    WriteRun(artRoot, EARLIER_RUN_ID, f'{EARLIER_RUN_ID}\n')
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)
        # Started, but not armed yet: no run dir., then no ready file.
        assert (watch.WaitArmed(SHORT, interval=TICK) is False)
        outDir = WriteRun(artRoot, RUN_ID)
        assert (watch.WaitArmed(SHORT, interval=TICK) is False)
        (outDir / 'watcher-ready').write_text(f'{RUN_ID}\n', encoding='utf-8')
        assert (watch.WaitArmed(LIMIT, interval=TICK) is True)
        fake.release.set()
        assert (watch.Wait() is fake.result)
        # Returned: armed, but no longer watching.
        assert (watch.WaitArmed(LIMIT, interval=TICK) is False)


def test_WaitArmed_FalseWhenTheCallReturnsRightAfterArming(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)
        [(_, _, thread)] = fake.calls

        def IsArmed() -> bool:
            '''Armed, but the call returns before the check ends.'''
            fake.release.set()
            thread.join(LIMIT)
            return True

        monkeypatch.setattr(watch, '_IsArmed', IsArmed)
        assert (watch.WaitArmed(LIMIT, interval=TICK) is False)
        assert (watch.Wait() is fake.result)


def test_Start_ListsTheArtRootBeforeTheCall(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    # The call arms at once: its run dir. must not be in the `Start` list.
    fake.onCall = lambda: WriteRun(artRoot, RUN_ID, f'{RUN_ID}\n')
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert (watch.WaitArmed(LIMIT, interval=TICK) is True)
        fake.release.set()
        assert (watch.Wait() is fake.result)


def ReadyOfAnEarlierRun(artRoot: Path) -> None:
    WriteRun(artRoot, RUN_ID, f'{EARLIER_RUN_ID}\n')


def ReadyWithoutANewline(artRoot: Path) -> None:
    WriteRun(artRoot, RUN_ID, RUN_ID)


def ReadyAsALink(artRoot: Path) -> None:
    outDir = WriteRun(artRoot, RUN_ID)
    (artRoot.parent / 'ready').write_text(f'{RUN_ID}\n', encoding='utf-8')
    (outDir / 'watcher-ready').symlink_to(artRoot.parent / 'ready')


def RunDirAsALink(artRoot: Path) -> None:
    target = WriteRun(artRoot.parent, RUN_ID, f'{RUN_ID}\n')
    (artRoot / RUN_ID).symlink_to(target)


def RunDirAsAFile(artRoot: Path) -> None:
    (artRoot / RUN_ID).write_text(f'{RUN_ID}\n', encoding='utf-8')


def NotARunID(artRoot: Path) -> None:
    WriteRun(artRoot, 'synthetic-run', 'synthetic-run\n')


def TwoNewRuns(artRoot: Path) -> None:
    for runID in (RUN_ID, '20261229T000001Z-watch-4243-18'):
        WriteRun(artRoot, runID, f'{runID}\n')


@pytest.mark.parametrize('arrange', [
    pytest.param(ReadyOfAnEarlierRun, id='readyOfAnEarlierRun'),
    pytest.param(ReadyWithoutANewline, id='readyWithoutANewline'),
    pytest.param(ReadyAsALink, id='readyAsALink'),
    pytest.param(RunDirAsALink, id='runDirAsALink'),
    pytest.param(RunDirAsAFile, id='runDirAsAFile'),
    pytest.param(NotARunID, id='notARunID'),
    pytest.param(TwoNewRuns, id='twoNewRuns'),
])
def test_WaitArmed_IgnoresEvidenceNotOfThisArmedCall(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    arrange: Callable[[Path], None],
) -> None:
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)
        arrange(artRoot)
        assert (watch.WaitArmed(SHORT, interval=TICK) is False)
        fake.release.set()
        watch.Wait()


def test_WaitArmed_FalseWithoutAListedArtRootAtStart(
    helper: ModuleType,
    fake: FakeBSODdet,
    tmp_path: Path,
) -> None:
    artRoot = tmp_path.resolve() / 'later'
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)
        artRoot.mkdir()
        WriteRun(artRoot, RUN_ID, f'{RUN_ID}\n')
        assert (watch.WaitArmed(SHORT, interval=TICK) is False)
        fake.release.set()
        watch.Wait()


def test_WaitArmed_EndsAtOnceWhenTheCallReturns(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert fake.called.wait(LIMIT)

        def IsArmed() -> bool:
            '''Not armed, and the call returns during the next wait.'''
            fake.release.set()
            return False

        monkeypatch.setattr(watch, '_IsArmed', IsArmed)
        startTime = time.monotonic()
        assert (watch.WaitArmed(LIMIT, interval=LIMIT) is False)
        # Woken by the return, long before the `interval` ends.
        assert ((time.monotonic() - startTime) < (LIMIT / 2))
        assert (watch.Wait() is fake.result)


def test_WaitArmed_FalseAfterARefusal(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    # A refusal: the call returns before any run dir. exists.
    fake.err = err = BSODdet.RunnerWatchRefused('synthetic refusal')
    fake.release.set()
    with New(helper, fake, artRoot) as watch:
        watch.Start()
        assert (watch.WaitArmed(LIMIT, interval=LIMIT) is False)
        with pytest.raises(BSODdet.RunnerWatchRefused) as excInfo:
            watch.Wait()
    assert (excInfo.value is err)
