'''
BSOD Detector (BSODdet) Fixture for Windows guest crash detection.

Detect a suspected Windows Blue Screen of Death (BSOD) on a VM of the Cluster
Under Test (CUT) and collect its evidence through the BSOD Detector watcher
(`src/scripts/host/bsod-watcher.sh`). `Watch` runs the watcher directly and
never the detector's pipeline runner
(`src/scripts/bsod-pipeline/bsod-runner.sh`); only the opt-in `WatchByRunner`
runs the installed passive runner, for one explicitly authorized disposable
VM.

Dependencies:
  - Stand-alone packages:
    - https://github.com/redhat-chai-bot/RedHatQE_OpenShift-LP-QE--Tools/tree/feat/add-bsod-detector/apps/bsod-detector
'''
from collections.abc import Generator
import dataclasses
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import pytest

from fixtures.libs.CommonModel import LPQE__DEF__FXT_CFG
from libs.CustomTypes import NamedDict
from libs.Utils.CmdExec import CmdExec


logs = logging.getLogger()
# The watcher has no armed observation deadline default of its own.
_BD__DEF__ARMED_TIMEOUT = '3600'
_DEF__FXT_CFG = LPQE__DEF__FXT_CFG | NamedDict(
    fxtInf=NamedDict(
        rootPath=NamedDict(
            bsodDet=Path(os.getenv(
                'IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET',
                f'{Path(__file__).resolve().parent.parent}/vendor/bsodDet',
            )).resolve(),
        ),
        bsodDetCfg=NamedDict(
            artRoot=Path(os.getenv(
                'BSOD_DET__EVIDENCE__MOUNT',
                '/tmp/persistent-bsod-evidence',
            )).resolve(),
            watchOpts=[],
            bsodDetEnv={},
            timeout=NamedDict(
                # The `BSOD_DET__ARMED__TIMEOUT` (sec.) fallback, applied only
                #   when it is unset or empty once `bsodDetEnv` is applied: in
                #   `bsodDetEnv`, it would override an inherited value.
                armed=_BD__DEF__ARMED_TIMEOUT,
            ),
        ),
    ),
    testPars=NamedDict(),
)
_BD__VALID__WATCH_OPTS = (
    '--ns', '--vm', '--out', '--evidence-mount', '--run-id', '--metadata',
    '--intentional',
)
# The detection and evidence entry point, rel. to `fxtInf.rootPath.bsodDet`.
#   `Watch` does not use the pipeline runner: it also patches the VM libvirt
#   domain.
_BD__WATCH_SCR = 'src/scripts/host/bsod-watcher.sh'
# The passive pipeline runner of `WatchByRunner`, rel. to
#   `fxtInf.rootPath.bsodDet`, and its only arguments.
_BD__RUNNER_SCR = 'src/scripts/bsod-pipeline/bsod-runner.sh'
_BD__RUNNER_ARGS = ('--mode', 'watch')
# The operator's opt-in for `WatchByRunner`: exactly `<ns>/<vmName>`.
_BD__RUNNER_OPT_IN_ENV = 'IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET'
# The runner settings `bsodDetEnv` may set: its documented optional ones.
_BD__RUNNER_ENV_OPTS = (
    'BSOD_DET__ARMED__TIMEOUT', 'BSOD_DET__GUEST_FS__CTR_IMG',
    'BSOD_EVIDENCE_VOLUME_KIND', 'BSOD_DET__EVIDENCE__STORAGE_ID',
    'BSOD_DET__MEMORY__DUMP_PVC', 'BSOD_DET__SNAPSHOT__CLASS',
    'BSOD_DET__READY__TIMEOUT', 'BSOD_DET__PREFLIGHT__TIMEOUT',
)
# Inherited variables withheld from the runner: detector settings (which
#   could change its preflight or helpers) and bash startup settings.
_BD__RUNNER_ENV_DROP_PFX = ('BSOD_', 'BASH_FUNC_')
_BD__RUNNER_ENV_DROP = ('BASH_ENV', 'ENV', 'SHELLOPTS', 'BASHOPTS')
# Texts of the installed runner `WatchByRunner` relies on, as in
#   RedHatQE/OpenShift-LP-QE--Tools pull request #24 (commit `fbb53b7`): its
#   passive-only usage, the run dir. it creates and every setting passed.
_BD__RUNNER_CONTRACT = (
    '    bsod-runner.sh [--mode watch]\n',
    'Nothing is injected',
    'runId="$(date -u +%Y%m%dT%H%M%SZ)-watch-$$-${RANDOM}"',
    'outDir="${evidenceRoot}/${runId}"',
    *(f'"${{{name}:-' for name in (
        'BSOD_DET__NAMESPACE', 'BSOD_DET__VM__NAME', 'BSOD_DET__EVIDENCE__DIR',
        *_BD__RUNNER_ENV_OPTS,
    )),
)
_BD__RUNNER_RUN_ID_RE = re.compile(r'[0-9]{8}T[0-9]{6}Z-watch-[0-9]+-[0-9]+')
# The runner requires Kubernetes DNS labels for the target.
_BD__DNS_LABEL_RE = re.compile(r'[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?')


class RunnerWatchRefused(Exception):
    '''`WatchByRunner` started nothing: a check failed.'''


def _ReadSummary(outDir: Path) -> tuple[dict | None, Exception | None]:
    '''
    Parse the evidence summary of a run.

    :param outDir:
        The run evidence dir., holding `evidence-summary.json`.

    :return:
        `(summary, summaryErr)`: the parsed JSON object and `None`, `None`
        twice when the file is absent, or `None` and the exception (an
        `OSError`, a `RecursionError` or a `ValueError`, also logged) when it
        is unreadable or invalid: not UTF-8, not JSON, too deeply nested, or
        not a JSON object.
    '''
    summaryFile = outDir / 'evidence-summary.json'
    summary = summaryErr = None
    try:
        summaryData = json.loads(summaryFile.read_text(encoding='utf-8'))
    except FileNotFoundError:
        pass
    except (OSError, RecursionError, ValueError) as err:
        summaryErr = err
    else:
        if isinstance(summaryData, dict):
            summary = summaryData
        else:
            summaryErr = ValueError(
                f'Not a JSON object: `{type(summaryData).__name__}`.'
            )
    if summaryErr is not None:
        logs.warning(
            f'Unreadable or invalid evidence summary `{summaryFile}`: '
            f'{summaryErr!r}.'
        )
    return (summary, summaryErr)


@dataclasses.dataclass(frozen=True)
class InstParsBSODdet:
    fxtCfgObj: NamedDict


@dataclasses.dataclass(frozen=True)
class FxtObjBSODdet:
    '''
    Fixture Object.

    Can be sub-classed to add fields. Sub-classes must also be decorated with
    `@dataclass(frozen=True)`.
    '''
    ns: str
    fxtInf: NamedDict
    testPars: NamedDict
    bsodDet: 'BSODdet'


class BSODdet:
    def __init__(self, request: Any, iPars: InstParsBSODdet) -> None:
        '''
        Store Fixture Configuration for subsequent watcher runs.

        :param request:
            PyTest `request` built-in fixture.
            See `FxtBSODdet()` for fixture parametrization details.
        :param iPars:
            Persistent instance parameters.
            - fxtCfgObj:
                    Base fixture configuration. See `FxtBSODdet()` for details.
        '''
        self.request = request
        self.iPars = iPars

    def Watch(self, vmName: str, **fxtCfgArgs: Any) -> NamedDict:
        '''
        Watch a VM for a suspected BSOD and collect its evidence.

        Run the BSOD Detector watcher (`_BD__WATCH_SCR`) in its passive
        (natural crash) mode, and block until it exits:
        ```bash
        bsod-watcher.sh --ns <ns> --vm <vmName> --out <artRoot> \\
            --evidence-mount <artRoot> --run-id <runID> <watchOpts>...
        ```
        Without `--metadata`, the watcher runs its own preflight
        (`preflight-rhov.sh`) first. It exits after a crash it decided to
        capture has been handled, or after its armed observation phase
        (`BSOD_DET__ARMED__TIMEOUT` sec., default when unset or empty:
        `bsodDetCfg.timeout.armed`) ends without a capture decision, or
        earlier on a failed check or ambiguous crash evidence.

        See `docs/guide--BSODdet.md` for prerequisites, side effects and
        artifacts.

        :param vmName:
            Name of the VM to watch, in the Fixture `ns`.
        :param fxtCfgArgs:
            Fixture conf. overrides. See `FxtBSODdet()` for details.

        :return:
            A `NamedDict` where:
              - result:     The watcher `CmdRes` (a non-zero `exitStat` also
                            covers an observation phase without a crash).
              - runID:      The watcher run ID (`YYYYMMDDTHHmmssZ--<hex>`).
              - outDir:     The resolved run evidence dir.
                            (`<artRoot>/<runID>`).
              - summary:    The parsed `evidence-summary.json` of this run (a
                            JSON object), or `None` when the watcher did not
                            write it or `summaryErr` is set.
              - summaryErr: `None`, or the exception (an `OSError`, a
                            `RecursionError` or a `ValueError`) that made the
                            written summary unreadable or invalid: not UTF-8,
                            not JSON, too deeply nested, or not a JSON object.

        :raises ValueError:
            The `watchOpts` contain an option listed in
            `_BD__VALID__WATCH_OPTS`.
        '''
        fxtCfg = self.iPars.fxtCfgObj | NamedDict(fxtCfgArgs)
        detCfg = fxtCfg.fxtInf.bsodDetCfg

        bdWatchOpts = sorted(
            set(detCfg.watchOpts).intersection(_BD__VALID__WATCH_OPTS)
        )
        if bdWatchOpts:
            raise ValueError(
                f"The `watchOpts` must not contain: {', '.join(bdWatchOpts)}."
            )

        artRoot = Path(detCfg.artRoot).resolve()
        # The watcher also derives a VirtualMachineExport name from `runID`,
        #   so keep it DNS-label-safe when lower-cased.
        runID = (
            f'{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}--'
            f'{uuid4().hex[:8]}'
        )
        # Match the watcher's output directory for this run.
        outDir = artRoot / runID
        watchEnv = {**os.environ, **detCfg.bsodDetEnv}
        watchEnv['BSOD_DET__ARMED__TIMEOUT'] = (
            watchEnv.get('BSOD_DET__ARMED__TIMEOUT') or detCfg.timeout.armed
        )
        result = CmdExec().Run(
            [
                str(
                    Path(fxtCfg.fxtInf.rootPath.bsodDet).resolve() /
                    _BD__WATCH_SCR
                ),
                '--ns', fxtCfg.ns,
                '--vm', vmName,
                '--out', str(artRoot),
                '--evidence-mount', str(artRoot),
                '--run-id', runID,
                *detCfg.watchOpts,
            ],
            warnOnFail=False,
            spPars={'env': {
                **watchEnv,
                'KUBECONFIG': str(fxtCfg.kCfg),
                'BSOD_DET__NS': fxtCfg.ns,
            }},
        )
        logs.info(
            f'The BSOD Detector watcher exited ({result.exitStat}), see '
            f'`{outDir}`.'
        )

        # Keep the run result when the summary is absent or unusable, so the
        #   caller can still inspect the exit status and the run evidence dir.
        (summary, summaryErr) = _ReadSummary(outDir)

        return NamedDict(
            result=result,
            runID=runID,
            outDir=outDir,
            summary=summary,
            summaryErr=summaryErr,
        )

    def WatchByRunner(self, vmName: str, **fxtCfgArgs: Any) -> NamedDict:
        '''
        Watch an authorized disposable VM through the installed passive
        pipeline runner (opt-in only).

        Unlike `Watch`, run the BSOD Detector pipeline runner
        (`_BD__RUNNER_SCR`), and block until it exits:
        ```bash
        bsod-runner.sh --mode watch
        ```
        The runner runs its preflight, patches the VM libvirt domain (a best
        effort `pvpanic-pci` hot-add and `on_crash=preserve`), runs the
        watcher, and checks that a captured VM is left Stopped. It injects
        nothing and observes for `BSOD_DET__ARMED__TIMEOUT` sec. (default
        when unset or empty: `bsodDetCfg.timeout.armed`).

        Nothing is started, and `RunnerWatchRefused` is raised, unless:
          - The `_BD__RUNNER_OPT_IN_ENV` Env. Var. is exactly `<ns>/<vmName>`.
          - The `ns` and `vmName` are Kubernetes DNS labels.
          - The `watchOpts` are empty (the runner takes no watcher option)
            and the `bsodDetEnv` sets only `_BD__RUNNER_ENV_OPTS`.
          - The `artRoot` is not a symbolic link (as the runner requires;
            the default one is resolved at import), and its resolved path is
            an existing, listable dir.
          - The `_BD__RUNNER_SCR` is an executable file holding every text
            of `_BD__RUNNER_CONTRACT`.
        There is no fallback to `Watch`.

        The runner gets the inherited environment without any `BSOD_*` and
        bash startup Env. Var., then `bsodDetEnv`, `BSOD_DET__NAMESPACE`,
        `BSOD_DET__VM__NAME`, `BSOD_DET__ARMED__TIMEOUT`,
        `BSOD_DET__EVIDENCE__DIR` (the resolved `artRoot`) and `KUBECONFIG`.

        See `docs/guide--BSODdet.md` for prerequisites, side effects and
        artifacts.

        :param vmName:
            Name of the VM to watch, in the Fixture `ns`.
        :param fxtCfgArgs:
            Fixture conf. overrides. See `FxtBSODdet()` for details.

        :return:
            A `NamedDict` with the keys of `Watch`, where `runID` is the one
            new run dir. name (`YYYYMMDDTHHmmssZ-watch-<pid>-<n>`) in
            `artRoot`. The `runID`, `outDir`, `summary` and `summaryErr` are
            `None` when there is no such single dir. (e.g. another run in
            `artRoot`).

        :raises RunnerWatchRefused:
            A check above failed.
        '''
        fxtCfg = self.iPars.fxtCfgObj | NamedDict(fxtCfgArgs)
        detCfg = fxtCfg.fxtInf.bsodDetCfg
        target = f'{fxtCfg.ns}/{vmName}'

        if (os.environ.get(_BD__RUNNER_OPT_IN_ENV) != target):
            raise RunnerWatchRefused(
                f'`{_BD__RUNNER_OPT_IN_ENV}` must be exactly `{target}`: the '
                'runner watch is opt-in for one authorized disposable VM.'
            )
        for value in (fxtCfg.ns, vmName):
            if not (
                isinstance(value, str) and _BD__DNS_LABEL_RE.fullmatch(value)
            ):
                raise RunnerWatchRefused(
                    f'Not a Kubernetes DNS label: `{value!r}`.'
                )
        if detCfg.watchOpts:
            raise RunnerWatchRefused(
                'The runner takes no watcher option: `watchOpts` must be '
                'empty.'
            )
        bdEnv = sorted(set(detCfg.bsodDetEnv) - set(_BD__RUNNER_ENV_OPTS))
        if bdEnv:
            raise RunnerWatchRefused(
                f"The runner does not take: {', '.join(bdEnv)}."
            )
        artRootCfg = Path(detCfg.artRoot)
        artRoot = artRootCfg.resolve()
        if artRootCfg.is_symlink() or not artRoot.is_dir():
            raise RunnerWatchRefused(
                f'Not an existing, non-symlink artifact root dir.: '
                f'`{artRootCfg}`.'
            )
        runnerScr = (
            Path(fxtCfg.fxtInf.rootPath.bsodDet).resolve() / _BD__RUNNER_SCR
        )
        try:
            runnerText = runnerScr.read_text(encoding='utf-8') if (
                runnerScr.is_file() and os.access(runnerScr, os.X_OK)
            ) else ''
        except (OSError, ValueError):
            runnerText = ''
        if not all((text in runnerText) for text in _BD__RUNNER_CONTRACT):
            raise RunnerWatchRefused(
                f'No compatible executable passive runner at `{runnerScr}`.'
            )

        runnerEnv = {
            name: value for (name, value) in os.environ.items()
            if not (
                name.startswith(_BD__RUNNER_ENV_DROP_PFX) or
                (name in _BD__RUNNER_ENV_DROP)
            )
        }
        runnerEnv.update(detCfg.bsodDetEnv)
        runnerEnv.update({
            'BSOD_DET__NAMESPACE': fxtCfg.ns,
            'BSOD_DET__VM__NAME': vmName,
            'BSOD_DET__ARMED__TIMEOUT': (
                detCfg.bsodDetEnv.get('BSOD_DET__ARMED__TIMEOUT') or
                detCfg.timeout.armed
            ),
            'BSOD_DET__EVIDENCE__DIR': str(artRoot),
            'KUBECONFIG': str(fxtCfg.kCfg),
        })
        try:
            prevEntries = {entry.name for entry in artRoot.iterdir()}
        except OSError as err:
            raise RunnerWatchRefused(
                f'Unreadable artifact root `{artRoot}`: {err!r}.'
            ) from err
        result = CmdExec().Run(
            [str(runnerScr), *_BD__RUNNER_ARGS],
            warnOnFail=False,
            spPars={'env': runnerEnv},
        )
        logs.info(
            f'The BSOD Detector runner exited ({result.exitStat}), see '
            f'`{artRoot}`.'
        )

        # This run's dir. is the one new run dir. in `artRoot`.
        try:
            runIDs = [
                entry.name for entry in artRoot.iterdir()
                if (entry.name not in prevEntries) and
                _BD__RUNNER_RUN_ID_RE.fullmatch(entry.name) and
                entry.is_dir() and not entry.is_symlink()
            ]
        except OSError as err:
            logs.warning(f'Unreadable artifact root `{artRoot}`: {err!r}.')
            runIDs = []
        runID = runIDs[0] if (len(runIDs) == 1) else None
        outDir = None if (runID is None) else (artRoot / runID)
        (summary, summaryErr) = (
            (None, None) if (outDir is None) else _ReadSummary(outDir)
        )

        return NamedDict(
            result=result,
            runID=runID,
            outDir=outDir,
            summary=summary,
            summaryErr=summaryErr,
        )


@pytest.fixture(scope='function', name='fxtBSODdet')
def FxtBSODdet(request: Any) -> Generator[FxtObjBSODdet, None, None]:
    '''
    Provide a BSOD Detector watcher runner and parameters to a test.

    This is the complete Fixture Configuration reference (see
    `docs/guide--BSODdet.md` for concise usage).
    Configure via indirect parametrize with `dict` and nested `NamedDict`:
        @pytest.mark.parametrize(
            'fxtBSODdet,',
            [({
                'ns': 'bsod-test',
                'fxtInf': NamedDict(bsodDetCfg=NamedDict(
                    bsodDetEnv={'BSOD_DET__ARMED__TIMEOUT': '900'},
                )),
                'testPars': NamedDict(vmName='bsod-win2025'),
            },)],
            indirect=True,
        )

        Fixture Configuration:
          - kCfg:
            The `KUBECONFIG` file for the watcher (default: `KUBECONFIG` Env.
            Var. value (default: `'~/.kube/config'`)).
          - ns:
            Kubernetes Namespace of the watched VM (default:
            `.libs.CommonConstant.LPQE__DEF__NAMESPACE`).
          - fxtInf:
            Fixture settings:
              - rootPath:
                Root dir. of vendor packages:
                  - bsodDet:
                    A `Path` where the BSOD Detector is installed (default:
                    `IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET`
                    Env. Var. value (default:
                    `'<PyTestRoot>/vendor/bsodDet'`)).
              - bsodDetCfg:
                BSOD Detector configurations:
                  - artRoot:
                    The artifact root: a `Path` of the persistent evidence
                    mount, the parent of each run evidence dir. (default:
                    `BSOD_DET__EVIDENCE__MOUNT` Env. Var. value (default:
                    `'/tmp/persistent-bsod-evidence'`)).
                  - watchOpts:
                    Additional watcher option strings, e.g.
                    `['--interval', '10']` (default: `[]`). Options set by the
                    fixture, `--metadata` and `--intentional` are rejected.
                    `WatchByRunner` requires it empty.
                  - bsodDetEnv:
                    Additional Env. Var. (string values) for the watcher, e.g.
                    `BSOD_DET__SNAPSHOT__CLASS` (default: `{}`). Applied over
                    the inherited environment; then an unset or empty
                    `BSOD_DET__ARMED__TIMEOUT` is set to `timeout.armed`.
                    `WatchByRunner` takes only `_BD__RUNNER_ENV_OPTS`, over
                    the inherited environment without any `BSOD_*` Env. Var.
                  - timeout:
                    Detector time settings:
                      - armed:
                        The `BSOD_DET__ARMED__TIMEOUT` fallback (sec., a
                        non-empty `str`) for the armed observation phase of
                        the watcher, which has no default of its own (default:
                        `_BD__DEF__ARMED_TIMEOUT`). It is not a process time
                        limit: `Watch` and `WatchByRunner` set none.
                NOTE:
                  - A rel. path as value of the above Env. Var. will be
                    resolved against CWD during construction of
                    `_DEF__FXT_CFG`.
                  - If overridden (via, i.e. `@pytest.mark.parametrize` or any
                    function call that allow overiding) with rel. path, it will
                    be resolved against CWD at the time it is used.
          - testPars:
            Parameters to be passed to test (default: `NamedDict()`).

    Call `bsodDet.Watch(vmName)` to watch a prepared VM, or, opted in for that
    one VM, `bsodDet.WatchByRunner(vmName)` to watch it through the passive
    pipeline runner. The fixture restores nothing: the watcher, the runner
    and their preflight change the CUT and the VM, and the evidence is
    retained.

    :yield:
        A `FxtObjBSODdet` where:
          - ns:         Kubernetes Namespace.
          - fxtInf:     The resolved fixture settings `NamedDict` (see Fixture
                        Configuration for details).
          - testPars:   A `NamedDict` of test-specific parameters.
          - bsodDet:    A `BSODdet` instance.
    '''
    fxtCfg = _DEF__FXT_CFG | NamedDict(**getattr(request, 'param', {}))

    yield FxtObjBSODdet(
        ns=fxtCfg.ns,
        fxtInf=fxtCfg.fxtInf,
        testPars=fxtCfg.testPars,
        bsodDet=BSODdet(request, InstParsBSODdet(fxtCfgObj=fxtCfg)),
    )

    logs.info('The `fxtBSODdet` fixture teardown complete.')
