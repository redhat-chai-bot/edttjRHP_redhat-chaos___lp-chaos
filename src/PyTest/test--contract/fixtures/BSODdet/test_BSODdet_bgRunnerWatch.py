'''
Offline tests of the background runner watch helper of the `ts--bsod` test
cases, `test--suites/ts--bsod/BgRunnerWatch.py`, not isolated Python units.

Each test loads a fresh copy of the helper and drives it with a fake
`bsodDet`, whose `WatchByRunner` records the call, blocks until the test
releases it, then returns a sentinel or raises a canned exception; paths
are synthetic, under `tmp_path`. The process start functions of
`subprocess` and `os` fail the test (`processGuard` of `conftest.py`). No
Fixture call, runner, watcher, network, cluster or VM is used, and nothing
is crashed.
'''
from collections.abc import Callable, Iterator
import importlib.util
import logging
import os
from pathlib import Path
import re
import threading
from types import ModuleType, SimpleNamespace
from typing import Any, NoReturn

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
# A safety net only: each test releases the fake itself.
LIMIT = 30


class SyntheticBlockError(Exception):
    '''A failure of the `with` block of a test.'''


class SyntheticBaseError(BaseException):
    '''A `BaseException` of the call that is not an `Exception`.'''


class FakeBSODdet:
    '''
    A stand-in `bsodDet`. Its `WatchByRunner` records the call, its thread
    and the environment it sees, blocks until `release` is set, then raises
    `err`, if set, or returns the sentinel `result`. Its `Watch` only records
    a call.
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

    def Watch(self, *args: Any, **kwArgs: Any) -> None:
        self.watchCalls.append((args, kwArgs))

    def WatchByRunner(self, vmName: str, **fxtCfgArgs: Any) -> object:
        self.calls.append((vmName, fxtCfgArgs, threading.current_thread()))
        self.environs.append(Environ())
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
    # The call that raised freed the process lock: another one starts.
    other = FakeBSODdet()
    other.release.set()
    with New(helper, other, artRoot) as watch:
        watch.Start()
        assert (watch.Wait() is other.result)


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


def test_Wait_RefusesBeforeStart(
    helper: ModuleType,
    fake: FakeBSODdet,
    artRoot: Path,
) -> None:
    with New(helper, fake, artRoot) as watch:
        with pytest.raises(RuntimeError, match='Start this'):
            watch.Wait()
    assert (fake.calls == [])


def test_BgRunnerWatch_HasNoReadinessOrStopMethod(helper: ModuleType) -> None:
    # Nothing in a shared evidence dir. ties a new run dir. to this call, so
    #   it claims no armed readiness, and it never stops the call.
    assert (sorted(
        name for name in vars(helper.BgRunnerWatch) if not name.startswith('_')
    ) == ['Start', 'Wait'])


def test_Start_ReadsNothingOfTheArtRoot(
    helper: ModuleType,
    fake: FakeBSODdet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only `WatchByRunner` checks the evidence dir.: an absent one is passed,
    #   and nothing before it resolves or lists a path.
    artRoot = tmp_path.resolve() / 'absent'

    def RefuseRead(*args: Any, **kwArgs: Any) -> NoReturn:
        pytest.fail('A path was resolved or listed.')

    # A separate context: undoing it keeps `processGuard` in place.
    with monkeypatch.context() as readGuard:
        for (target, name) in (
            (Path, 'resolve'), (Path, 'iterdir'), (os, 'scandir'),
            (os, 'listdir'),
        ):
            readGuard.setattr(target, name, RefuseRead)
        with New(helper, fake, artRoot) as watch:
            watch.Start()
            assert fake.called.wait(LIMIT)
            fake.release.set()
            assert (watch.Wait() is fake.result)
    [(_, fxtCfgArgs, _)] = fake.calls
    assert (fxtCfgArgs['fxtInf'].bsodDetCfg.artRoot is artRoot)
    assert not artRoot.exists()
