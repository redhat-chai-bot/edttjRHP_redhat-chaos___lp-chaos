'''
Background runner watch for `ts--bsod` test cases: a helper, not a test.

`BgRunnerWatch` makes one blocking `fxtBSODdet.bsodDet.WatchByRunner` call in
one background thread it owns, so a test can run its own authorized workload
while the passive runner observes the VM. It is not another path to the
runner: `WatchByRunner` makes all its checks (the opt-in for the VM, the
approved cluster, the runner) in that thread; the helper only passes the
target, the evidence dir. and the armed observation window for that call.

Importing this module, or constructing or entering a `BgRunnerWatch`, starts
nothing: only `Start()` does. PyTest does not collect this module (it is not
a `test_*.py` file). See `docs/guide--BSODdet.md` for usage and limits:
    with BgRunnerWatch(
        fxtBSODdet.bsodDet, vmName, ns=ns, artRoot=artRoot, armedTimeout=900,
    ) as watch:
        watch.Start()
        assert watch.WaitArmed(2400)  # Armed, and running at this check.
        RunAuthorizedWorkload()  # Test specific, not provided here.
        run = watch.Wait()
    assert (run.outcome in ('capture', 'noCrash'))
'''
import logging
from pathlib import Path
import threading
import time
from types import TracebackType
from typing import Self

from fixtures import BSODdet
from libs.CustomTypes import NamedDict


logs = logging.getLogger()
# The per-call runner setting of the armed observation window (sec.), as
#   `WatchByRunner` takes it from `bsodDetEnv`, and the largest one the
#   runner accepts (`^[1-9][0-9]{0,8}$`).
_ARMED_ENV = 'BSOD_DET__ARMED__TIMEOUT'
_MAX_ARMED_TIMEOUT = 999_999_999
# The run dir. name pattern and ready file check of `WatchByRunner`, bound
#   at import, so a change of the Fixture fails here, not during a watch.
_RUN_ID_RE = BSODdet._BD__RUNNER_RUN_ID_RE
_ReadReady = BSODdet._ReadReady
# Held while a `BgRunnerWatch` call of this process has not returned: one
#   runner watch at a time, as `WatchByRunner` takes the one new run dir. in
#   `artRoot` as its own and its opt-in names one VM.
_ACTIVE = threading.Lock()


def _IsSeconds(value: object) -> bool:
    '''
    Whether `value` is a positive `int` or `float` (not a `bool`) of at most
    `threading.TIMEOUT_MAX`, so finite.
    '''
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool) and
        (0 < value <= threading.TIMEOUT_MAX)
    )


class BgRunnerWatch:
    '''
    One `WatchByRunner` call, in a background thread owned by this object.

    Single use: enter it once with `with`, `Start()` it at most once inside
    that block, and the block exit waits, without a time limit, until the
    call returns, also when the block raises. The helper never stops or
    interrupts the call (e.g. a capture in progress): it has no stop method
    and sends no signal. A signal sent to the process group of the test
    (e.g. Ctrl-C) still reaches the runner, which runs in that group: the
    runner of RedHatQE/OpenShift-LP-QE--Tools pull request #24 (commit
    `0ff4997`) then exits and asks its watcher to stop.
    '''

    def __init__(
        self,
        bsodDet: BSODdet.BSODdet,
        vmName: str,
        *,
        ns: str,
        artRoot: Path,
        armedTimeout: int,
    ) -> None:
        '''
        Store the call. Nothing is started, called or read.

        :param bsodDet:
            The `bsodDet` of `fxtBSODdet`. Its other settings come from the
            Fixture Configuration.
        :param vmName:
            The VM to watch: the one the opt-in names.
        :param ns:
            Its Namespace, passed per call.
        :param artRoot:
            The persistent evidence dir. (a `Path`), passed per call as given
            (not resolved), so `WatchByRunner` refuses a symbolic link.
        :param armedTimeout:
            The armed observation window (sec.), passed per call as the
            `bsodDetEnv` `BSOD_DET__ARMED__TIMEOUT` of the runner, without
            changing `os.environ`. It bounds only the observation, not the
            call (see `Wait`).

        :raises TypeError:
            The `artRoot` is not a `Path`.
        :raises ValueError:
            The `armedTimeout` is not an `int` from 1 to `_MAX_ARMED_TIMEOUT`.
        '''
        if not isinstance(artRoot, Path):
            raise TypeError(f'`artRoot` must be a `Path`: `{artRoot!r}`.')
        if not (
            (type(armedTimeout) is int) and
            (1 <= armedTimeout <= _MAX_ARMED_TIMEOUT)
        ):
            raise ValueError(
                '`armedTimeout` must be an `int` of 1 to '
                f'{_MAX_ARMED_TIMEOUT} seconds: `{armedTimeout!r}`.'
            )
        self._bsodDet = bsodDet
        self._vmName = vmName
        self._artRoot = artRoot
        self._fxtCfgArgs = NamedDict(
            ns=ns,
            fxtInf=NamedDict(bsodDetCfg=NamedDict(
                artRoot=artRoot,
                bsodDetEnv={_ARMED_ENV: str(armedTimeout)},
            )),
        )
        # `new`, then `entered`, then `exited`.
        self._state = 'new'
        self._thread: threading.Thread | None = None
        # Set once the call has returned or raised.
        self._done = threading.Event()
        self._prevEntries: set[str] | None = None
        self._result: NamedDict | None = None
        self._err: BaseException | None = None
        self._isRetrieved = False

    def __enter__(self) -> Self:
        '''
        Take ownership of the call; start nothing.

        :raises RuntimeError:
            It was already entered.
        '''
        if (self._state != 'new'):
            raise RuntimeError('A `BgRunnerWatch` is single use: enter once.')
        self._state = 'entered'
        return self

    def __exit__(
        self,
        excType: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        '''
        Wait, without a time limit, until a started call returns. Only a
        `KeyboardInterrupt` (e.g. Ctrl-C) ends this wait early; Python still
        waits for the thread before it exits.

        Then raise the exception of the call that no `Wait` retrieved, unless
        the block raised: the block exception then propagates, with a note
        naming that one, which is also logged.
        '''
        self._state = 'exited'
        if (self._thread is None):
            return
        self._thread.join()
        if self._isRetrieved or (self._err is None):
            return
        if (exc is None):
            self._isRetrieved = True
            raise self._err
        exc.add_note(
            f'The background `WatchByRunner` call raised {self._err!r}.'
        )
        logs.warning(
            'The background `WatchByRunner` call raised '
            f'{self._err!r}; the `with` block exception propagates.',
            exc_info=self._err,
        )

    def Start(self) -> None:
        '''
        Start the `WatchByRunner` call in the background, and return at once.

        Returning means only that the background thread started, not that the
        call was entered, its checks passed, the runner started or the watcher
        armed (see `WaitArmed`). A refusal (`RunnerWatchRefused`) is raised by
        `Wait`, or at the block exit.

        :raises RuntimeError:
            Not inside the `with` block, already started, or the call of
            another `BgRunnerWatch` of this process has not returned yet.
        '''
        if (self._state != 'entered'):
            raise RuntimeError(
                'Start a `BgRunnerWatch` inside its `with` block.'
            )
        if (self._thread is not None):
            raise RuntimeError('This `BgRunnerWatch` was already started.')
        # List `artRoot` before the call can create its run dir. Neither the
        #   listing nor the thread object has a side effect, so only the start
        #   is left once the lock is taken.
        prevEntries = self._ListArtRoot()
        thread = threading.Thread(
            target=self._Run, name='bsodDet-bgRunnerWatch', daemon=False,
        )
        if not _ACTIVE.acquire(blocking=False):
            raise RuntimeError(
                'The call of another `BgRunnerWatch` has not returned yet: '
                'run one runner watch at a time.'
            )
        (self._prevEntries, self._thread) = (prevEntries, thread)
        try:
            thread.start()
        except Exception:
            # Not started (e.g. `can't start new thread`): nothing to join.
            self._thread = None
            _ACTIVE.release()
            raise

    def _Run(self) -> None:
        '''Make the call, keeping its result or its exception.'''
        try:
            self._result = self._bsodDet.WatchByRunner(
                self._vmName, **self._fxtCfgArgs,
            )
        except BaseException as err:
            # Any exception, e.g. a PyTest outcome, for `Wait` to re-raise.
            self._err = err
        finally:
            self._done.set()
            _ACTIVE.release()

    def _ListArtRoot(self) -> set[str] | None:
        '''
        List the resolved `artRoot`.

        :return:
            Its entry names, or `None` when it cannot be listed.
        '''
        try:
            return {entry.name for entry in self._artRoot.resolve().iterdir()}
        except (OSError, RuntimeError):
            # `RuntimeError`: a symbolic link loop (Python < 3.13).
            return None

    def _IsArmed(self) -> bool:
        '''
        Check whether the watcher of the call armed, with the run dir. name
        pattern and ready file check of the Fixture.

        :return:
            Whether the resolved `artRoot` holds exactly one new runner run
            dir. (absent when `Start` listed it), not a symbolic link, and its
            ready file holds its name, as `WatchByRunner` reads `isReady`.
        '''
        entries = self._ListArtRoot()
        if (self._prevEntries is None) or (entries is None):
            return False
        try:
            outDirs = [
                outDir for outDir in (
                    self._artRoot.resolve() / name
                    for name in (entries - self._prevEntries)
                    if _RUN_ID_RE.fullmatch(name)
                )
                if outDir.is_dir() and not outDir.is_symlink()
            ]
        except (OSError, RuntimeError):
            return False
        return (len(outDirs) == 1) and _ReadReady(outDirs[0], outDirs[0].name)

    def WaitArmed(self, timeout: float, *, interval: float = 5.0) -> bool:
        '''
        Wait until the watcher of the call arms, the call returns or
        `timeout` ends, checking every `interval` sec.

        :param timeout:
            The longest wait (sec.): it bounds this wait only, not the call.
        :param interval:
            The time between checks (sec.); a return of the call ends the
            wait at once.

        :return:
            Whether, at the last check, the watcher had armed (`_IsArmed`) and
            the call had not returned. A snapshot only: the call can return at
            any time, e.g. after a capture or at the end of the armed window.
            `False` after a refusal or a failure before arming, at the end of
            `timeout`, or when `Start` could not list `artRoot`.

        :raises RuntimeError:
            Not started.
        :raises ValueError:
            The `timeout` or `interval` is not a positive number of at most
            `threading.TIMEOUT_MAX`.
        '''
        for (name, value) in (('timeout', timeout), ('interval', interval)):
            if not _IsSeconds(value):
                raise ValueError(
                    f'`{name}` must be a positive number of seconds, at most '
                    f'`threading.TIMEOUT_MAX`: `{value!r}`.'
                )
        if (self._thread is None):
            raise RuntimeError('Start this `BgRunnerWatch` first.')
        deadline = time.monotonic() + timeout
        while not self._done.is_set():
            if self._IsArmed():
                return not self._done.is_set()
            remaining = deadline - time.monotonic()
            if (remaining <= 0):
                return False
            self._done.wait(min(interval, remaining))
        return False

    def Wait(self) -> NamedDict:
        '''
        Wait, without a time limit, until the call returns.

        The call can last much longer than `armedTimeout`: it also runs the
        runner preflight and the watcher start, and, after a capture
        decision, the capture steps.

        :return:
            The exact object `WatchByRunner` returned.

        :raises RuntimeError:
            Not started.
        :raises BaseException:
            The exact exception the call raised, e.g. `RunnerWatchRefused`.
        '''
        if (self._thread is None):
            raise RuntimeError('Start this `BgRunnerWatch` first.')
        self._thread.join()
        self._isRetrieved = True
        if (self._err is not None):
            raise self._err
        return self._result
