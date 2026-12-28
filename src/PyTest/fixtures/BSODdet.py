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
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from uuid import uuid4

import pytest
import yaml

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
# The operator's approval of the cluster for `WatchByRunner`: exactly the API
#   server URL of the cluster of the `kCfg` current context, which the runner
#   reaches (it passes no `--context` or `--server`).
_BD__RUNNER_CLUSTER_OPT_IN_ENV = (
    'IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER'
)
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
# Inherited variables withheld from the runner that `oc` could fall back to
#   for another cluster, should `kCfg` stop naming one: the in-cluster
#   configuration and the legacy default server.
_BD__RUNNER_KUBE_ENV_DROP = (
    'KUBERNETES_SERVICE_HOST', 'KUBERNETES_SERVICE_PORT', 'KUBERNETES_MASTER',
)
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
# The run evidence `WatchByRunner` classifies, as the runner and watcher of
#   RedHatQE/OpenShift-LP-QE--Tools pull request #24 write it (commit
#   `0ff4997`; the same runner, watcher and summary writer as in `fbb53b7`):
#   once armed, the watcher writes the run ID and a newline to the ready file
#   of the run dir. (never removed); its summary has this mode; when no
#   capture decision completed before its armed deadline, it records exactly
#   this `detection` stage error and exits 1, which the runner passes on;
#   arming failures keep the `preflight` stage, without a ready file.
_BD__RUNNER_READY_FILE = 'watcher-ready'
_BD__RUNNER_SUMMARY_MODE = 'natural-rhov'
_BD__RUNNER_NO_CRASH_ERR = (
    'armed observation phase exceeded {armed}s without a crash'
)
# The kubeconfig (`v1`) keys `_PinKubeCfg` copies into the per-run file;
#   another key, e.g. an `auth-provider`, which writes refreshed tokens back
#   to the file that holds it, is refused: a per-run copy could change its
#   meaning. The path keys are resolved as `client-go` resolves them.
_BD__KUBE_CONTEXT_KEYS = ('cluster', 'user', 'namespace', 'extensions')
_BD__KUBE_CLUSTER_KEYS = (
    'server', 'tls-server-name', 'insecure-skip-tls-verify',
    'certificate-authority', 'certificate-authority-data', 'proxy-url',
    'disable-compression', 'extensions',
)
_BD__KUBE_CLUSTER_PATH_KEYS = ('certificate-authority',)
_BD__KUBE_USER_KEYS = (
    'client-certificate', 'client-certificate-data', 'client-key',
    'client-key-data', 'token', 'tokenFile', 'as', 'as-uid', 'as-groups',
    'as-user-extra', 'username', 'password', 'exec', 'extensions',
)
_BD__KUBE_USER_PATH_KEYS = ('client-certificate', 'client-key', 'tokenFile')
_BD__KUBE_EXEC_KEYS = (
    'command', 'args', 'env', 'apiVersion', 'installHint',
    'provideClusterInfo', 'interactiveMode',
)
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


def _ReadKubeCfg(kCfg: str) -> Any:
    '''
    Read and parse a kubeconfig file.

    :param kCfg:
        An absolute kubeconfig path.

    :return:
        The parsed content of the regular, readable YAML file, else `None`.
    '''
    kubeFile = Path(kCfg)
    try:
        return (
            yaml.safe_load(kubeFile.read_text(encoding='utf-8'))
            if kubeFile.is_file() else None
        )
    except (OSError, RecursionError, ValueError, yaml.YAMLError):
        # The error is not kept: it can quote the file.
        return None


def _NamedEntry(items: Any, name: Any, key: str) -> Any:
    '''
    Look up a named kubeconfig entry.

    :param items:
        The entries, e.g. `contexts`.
    :param name:
        The entry name.
    :param key:
        The key of the entry value, e.g. `context`.

    :return:
        The `key` value of the only `items` entry named `name` (a non-empty
        `str`), else `None`.
    '''
    if not (isinstance(items, list) and isinstance(name, str) and name):
        return None
    found = [
        item.get(key) for item in items
        if isinstance(item, dict) and (item.get('name') == name)
    ]
    return found[0] if (len(found) == 1) else None


def _CurrentCluster(kubeCfg: Any) -> tuple[str, dict, str, dict] | None:
    '''
    Resolve the current context of a parsed kubeconfig and its cluster.

    :param kubeCfg:
        The parsed kubeconfig (`_ReadKubeCfg`).

    :return:
        `(contextName, context, clusterName, cluster)`: the only context
        named `current-context` and the only cluster it names, which has a
        non-empty `server`; else `None`.
    '''
    if not isinstance(kubeCfg, dict):
        return None
    contextName = kubeCfg.get('current-context')
    context = _NamedEntry(kubeCfg.get('contexts'), contextName, 'context')
    clusterName = context.get('cluster') if isinstance(context, dict) else None
    cluster = _NamedEntry(kubeCfg.get('clusters'), clusterName, 'cluster')
    server = cluster.get('server') if isinstance(cluster, dict) else None
    if not (isinstance(server, str) and server):
        return None
    return (contextName, context, clusterName, cluster)


def _ReadCurrentCluster(kCfg: str) -> tuple[str, dict, str, dict] | None:
    '''
    Read the current context of a kubeconfig file and the cluster it names.

    :param kCfg:
        An absolute kubeconfig path.

    :return:
        `_CurrentCluster` of `_ReadKubeCfg`: `None` unless the file is a
        regular, readable kubeconfig file with exactly one such context and
        cluster.
    '''
    return _CurrentCluster(_ReadKubeCfg(kCfg))


def _ReadKubeServer(kCfg: str) -> str | None:
    '''
    Read the cluster server of the current context of a kubeconfig file.

    Only the server leaves this function, so no frame of a refusal holds the
    file content (e.g. its credentials).

    :param kCfg:
        An absolute kubeconfig path.

    :return:
        The `server` of `_ReadCurrentCluster`, or `None`.
    '''
    current = _ReadCurrentCluster(kCfg)
    if current is None:
        return None
    (_, _, _, cluster) = current
    return cluster['server']


def _FileDigest(path: Path) -> str | None:
    '''
    Hash the content of a file.

    :param path:
        The file.

    :return:
        The SHA-256 hex digest of the file content, or `None` when it cannot
        be read.
    '''
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _PinKubeCfg(kCfg: str, server: str, pinFile: Path) -> str | None:
    '''
    Write the per-run kubeconfig of the runner: the current context of `kCfg`
    and its cluster, `server`, and user.

    The runner gets it as its only `KUBECONFIG`, so `oc` and `virtctl` take
    their context, cluster (server and TLS settings) and user (authentication)
    from it alone for every call of the run, never from `kCfg`, which may
    change. It holds only those entries, with their relative paths resolved
    as `client-go` resolves them against the dir. of `kCfg`: the cluster
    `certificate-authority`, the user `client-certificate`, `client-key` and
    `tokenFile`, and an exec `command` that holds a path separator. So it
    holds the user's credentials for the run: its private dir. must be
    removed once the runner exits.

    :param kCfg:
        An absolute kubeconfig path.
    :param server:
        The approved cluster server.
    :param pinFile:
        The file to create (mode `0600`), in a private dir.

    :return:
        The SHA-256 hex digest of the written content. `None`, with nothing
        written, unless the current context of `kCfg` still names exactly one
        context and cluster (`_CurrentCluster`) whose `server` is `server`,
        and exactly one user, and they set only `_BD__KUBE_CONTEXT_KEYS`,
        `_BD__KUBE_CLUSTER_KEYS`, `_BD__KUBE_USER_KEYS` and (in a mapping
        `exec`) `_BD__KUBE_EXEC_KEYS`; `None` also when writing fails (a
        partial `pinFile` is left to the removal of its private dir.). Only
        the digest leaves this function.
    '''
    kubeCfg = _ReadKubeCfg(kCfg)
    current = _CurrentCluster(kubeCfg)
    if current is None:
        return None
    (contextName, context, clusterName, cluster) = current
    userName = context.get('user')
    user = _NamedEntry(kubeCfg.get('users'), userName, 'user')
    execCfg = user.get('exec', {}) if isinstance(user, dict) else None
    if not (
        (cluster['server'] == server) and isinstance(execCfg, dict) and
        set(context).issubset(_BD__KUBE_CONTEXT_KEYS) and
        set(cluster).issubset(_BD__KUBE_CLUSTER_KEYS) and
        set(user).issubset(_BD__KUBE_USER_KEYS) and
        set(execCfg).issubset(_BD__KUBE_EXEC_KEYS)
    ):
        return None
    baseDir = os.path.dirname(kCfg)

    def Resolved(stanza: dict, pathKeys: tuple[str, ...]) -> dict:
        '''A copy with each relative `pathKeys` path made absolute.'''
        stanza = dict(stanza)
        for key in pathKeys:
            path = stanza.get(key)
            if isinstance(path, str) and path and not os.path.isabs(path):
                # As `ResolveLocalPaths`: against `baseDir`, lexically.
                stanza[key] = os.path.normpath(os.path.join(baseDir, path))
        return stanza

    cluster = Resolved(cluster, _BD__KUBE_CLUSTER_PATH_KEYS)
    user = Resolved(user, _BD__KUBE_USER_PATH_KEYS)
    command = execCfg.get('command')
    if isinstance(command, str) and (os.sep in command):
        # Only an exec command with a path separator is not looked up in
        #   `PATH`.
        user['exec'] = Resolved(execCfg, ('command',))
    try:
        pinText = yaml.safe_dump({
            'apiVersion': 'v1',
            'kind': 'Config',
            'current-context': contextName,
            'contexts': [{'name': contextName, 'context': context}],
            'clusters': [{'name': clusterName, 'cluster': cluster}],
            'users': [{'name': userName, 'user': user}],
        }, sort_keys=False)
        pinFile.touch(mode=0o600, exist_ok=False)
        pinFile.write_text(pinText, encoding='utf-8')
    except (OSError, yaml.YAMLError):
        return None
    return hashlib.sha256(pinText.encode('utf-8')).hexdigest()


def _KubeServer(kCfg: Any) -> str:
    '''
    Resolve the cluster that `oc` reaches with `KUBECONFIG=<kCfg>` and
    neither `--context` nor `--server`, as the runner calls it.

    :param kCfg:
        The `kCfg` the runner gets as `KUBECONFIG`.

    :return:
        The `server` of the cluster of the `current-context` of `kCfg`.

    :raises RunnerWatchRefused:
        The `kCfg` is not one absolute path, or not a regular, readable
        kubeconfig file whose `current-context` names exactly one context,
        whose cluster names exactly one cluster with a non-empty `server`
        (`_ReadKubeServer`). The message holds no content of the file.
    '''
    if not (
        isinstance(kCfg, str) and kCfg and (os.pathsep not in kCfg) and
        Path(kCfg).is_absolute()
    ):
        raise RunnerWatchRefused(
            f'The `kCfg` must be one absolute kubeconfig path: `{kCfg!r}`.'
        )
    server = _ReadKubeServer(kCfg)
    if server is None:
        raise RunnerWatchRefused(
            f'The kubeconfig `{kCfg}` names no single cluster server for its '
            'current context: it is unreadable, invalid or ambiguous.'
        )
    return server


def _ReadReady(outDir: Path, runID: str) -> bool:
    '''
    Whether the watcher of a runner run armed.

    :param outDir:
        The run evidence dir.
    :param runID:
        The run ID.

    :return:
        Whether its `_BD__RUNNER_READY_FILE` is a regular file, not a symbolic
        link, holding exactly the run ID and a newline.
    '''
    readyFile = outDir / _BD__RUNNER_READY_FILE
    try:
        return (
            not readyFile.is_symlink() and readyFile.is_file() and
            (readyFile.read_text(encoding='utf-8') == f'{runID}\n')
        )
    except (OSError, ValueError):
        return False


def _RunnerOutcome(
    exitStat: int,
    isReady: bool,
    summary: dict | None,
    target: tuple[str, str, str | None],
    armed: str,
) -> str:
    '''
    Classify a runner run from the evidence of the runner and watcher contract
    (see `_BD__RUNNER_READY_FILE`), failing closed.

    :param exitStat:
        The runner exit status.
    :param isReady:
        Whether the watcher of this run armed (`_ReadReady`).
    :param summary:
        The parsed evidence summary of this run, or `None`.
    :param target:
        `(ns, vmName, runID)` of this run.
    :param armed:
        The armed deadline (sec.) the runner got.

    :return:
        `capture`, `noCrash` or `startupFailure` only for a summary of this
        run (its mode, `namespace`, `vm` and `runId`) with a list of
        `stageErrors` objects:
          - capture:        exit status 0, armed, `ok` true and no stage
                            error: a verified capture (the runner also
                            checked that the VM is left Stopped).
          - noCrash:        exit status 1, armed, `ok` false and exactly the
                            `detection` stage error of the armed deadline
                            `armed`: no capture decision completed before the
                            deadline, the normal end of a watch. The contract
                            does not tell a crash decided only at or after
                            the deadline apart (the watcher then responds to
                            nothing).
          - startupFailure: non-zero exit status, not armed, `ok` false and
                            only `preflight` stage errors: the watcher's
                            arming checks failed.
        Otherwise `failure`: e.g. no run dir., no or an unusable summary, a
        failure that wrote no summary (such as a runner preflight failure, a
        readiness timeout or an earlier watcher check) or inconsistent
        evidence.
    '''
    (ns, vmName, runID) = target
    if not (isinstance(summary, dict) and (runID is not None)):
        return 'failure'
    stageErrors = summary.get('stageErrors')
    if not (
        isinstance(stageErrors, list) and
        all(isinstance(stageErr, dict) for stageErr in stageErrors) and (
            (summary.get('mode'), summary.get('namespace'),
             summary.get('vm'), summary.get('runId')) ==
            (_BD__RUNNER_SUMMARY_MODE, ns, vmName, runID)
        )
    ):
        return 'failure'
    stages = [
        (stageErr.get('stage'), stageErr.get('error'))
        for stageErr in stageErrors
    ]
    isOk = summary.get('ok')
    if isReady and (exitStat == 0) and (isOk is True) and not stages:
        return 'capture'
    if isReady and (exitStat == 1) and (isOk is False) and (stages == [(
        'detection', _BD__RUNNER_NO_CRASH_ERR.format(armed=armed),
    )]):
        return 'noCrash'
    if (not isReady) and (exitStat != 0) and (isOk is False) and stages and (
        all((stage == 'preflight') for (stage, _) in stages)
    ):
        return 'startupFailure'
    return 'failure'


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
          - The `_BD__RUNNER_CLUSTER_OPT_IN_ENV` Env. Var. is exactly the
            `server` of the cluster of the `current-context` of `kCfg`,
            one absolute path of a regular kubeconfig file, which names
            exactly one such context and cluster (checked after the
            checks above, just before the `artRoot` is listed and the
            runner starts), and which still does, with exactly one user
            and only supported settings, when the per-run kubeconfig is
            written (`_PinKubeCfg`) into a private dir.
        There is no fallback to `Watch`.

        The runner gets the inherited environment without any `BSOD_*`,
        bash startup and `_BD__RUNNER_KUBE_ENV_DROP` Env. Var., then
        `bsodDetEnv`, `BSOD_DET__NAMESPACE`, `BSOD_DET__VM__NAME`,
        `BSOD_DET__ARMED__TIMEOUT`, `BSOD_DET__EVIDENCE__DIR` (the resolved
        `artRoot`) and `KUBECONFIG`: only the per-run kubeconfig
        (`_PinKubeCfg`), with the checked context, cluster and user, so no
        call of the run falls back to `kCfg`. It holds the user's
        credentials; its private dir. (mode `0700`, the file `0600`) is
        removed once the runner exits, unless the test process itself is
        killed. This does not isolate the run from other processes of the
        same user, which can read or change it.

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
            `artRoot`). It also has:
              - isReady:    Whether the watcher of this run armed
                            (`_ReadReady`).
              - outcome:    `capture`, `noCrash`, `startupFailure` or
                            `failure`, from the evidence of this run
                            (see `_RunnerOutcome`): only `capture` and
                            `noCrash` are verified results of a watch.
                            It is `failure` (and a warning is logged)
                            when the per-run kubeconfig changed or became
                            unavailable during the run, or, as a signal
                            that the operator changed clusters during the
                            watch (the run never reads `kCfg`), when the
                            current context of `kCfg` no longer targets
                            the approved cluster after it.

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
        # The cluster the runner reaches with exactly this `KUBECONFIG`.
        kCfg = fxtCfg.kCfg
        approvedServer = os.environ.get(_BD__RUNNER_CLUSTER_OPT_IN_ENV)
        if not approvedServer:
            raise RunnerWatchRefused(
                f'`{_BD__RUNNER_CLUSTER_OPT_IN_ENV}` must name the approved '
                'cluster API server: the runner watch is opt-in for one '
                'authorized cluster.'
            )
        if (_KubeServer(kCfg) != approvedServer):
            raise RunnerWatchRefused(
                f'The current context of the kubeconfig `{kCfg}` does not '
                'target the approved cluster '
                f'(`{_BD__RUNNER_CLUSTER_OPT_IN_ENV}`).'
            )

        runnerEnv = {
            name: value for (name, value) in os.environ.items()
            if not (
                name.startswith(_BD__RUNNER_ENV_DROP_PFX) or
                (name in _BD__RUNNER_ENV_DROP) or
                (name in _BD__RUNNER_KUBE_ENV_DROP)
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
        })
        try:
            prevEntries = {entry.name for entry in artRoot.iterdir()}
        except OSError as err:
            raise RunnerWatchRefused(
                f'Unreadable artifact root `{artRoot}`: {err!r}.'
            ) from err
        # Bind every call of the run to the checked context and cluster.
        try:
            pinDir = Path(tempfile.mkdtemp(prefix='bsodDet-kubeconfig-'))
        except OSError as err:
            raise RunnerWatchRefused(
                f'Cannot create a private kubeconfig dir.: {err!r}.'
            ) from err
        try:
            pinFile = pinDir / 'kubeconfig'
            if (os.pathsep in str(pinFile)):
                raise RunnerWatchRefused(
                    f'The private kubeconfig path `{pinFile}` cannot be '
                    f'listed in `KUBECONFIG` (it holds `{os.pathsep}`): set '
                    '`TMPDIR` to a dir. without it.'
                )
            pinDigest = _PinKubeCfg(kCfg, approvedServer, pinFile)
            if pinDigest is None:
                raise RunnerWatchRefused(
                    'Cannot bind the runner to the approved cluster: the '
                    f'current context of the kubeconfig `{kCfg}` changed, '
                    'has no single user, or uses a setting the per-run '
                    'kubeconfig does not support (e.g. `auth-provider`).'
                )
            # The only kubeconfig of the run: no fallback to `kCfg`.
            runnerEnv['KUBECONFIG'] = str(pinFile)
            result = CmdExec().Run(
                [str(runnerScr), *_BD__RUNNER_ARGS],
                warnOnFail=False,
                spPars={'env': runnerEnv},
            )
            logs.info(
                f'The BSOD Detector runner exited ({result.exitStat}), see '
                f'`{artRoot}`.'
            )
            isPinned = (_FileDigest(pinFile) == pinDigest)
        finally:
            shutil.rmtree(pinDir, ignore_errors=True)
        if not isPinned:
            logs.warning(
                'The per-run kubeconfig that bound the runner to the '
                'approved cluster changed or became unavailable during the '
                'run: its outcome is not verified.'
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
        isReady = (outDir is not None) and _ReadReady(outDir, runID)
        # A deliberate signal: the run never reads `kCfg`, but the operator
        #   changed its cluster during the watch, so the run is not taken
        #   as verified.
        try:
            isSameCluster = (_KubeServer(kCfg) == approvedServer)
        except RunnerWatchRefused:
            isSameCluster = False
        if not isSameCluster:
            logs.warning(
                f'The current context of the kubeconfig `{kCfg}` no longer '
                'targets the approved cluster after the runner exited: its '
                'outcome is not verified.'
            )
        outcome = _RunnerOutcome(
            result.exitStat, isReady, summary, (fxtCfg.ns, vmName, runID),
            runnerEnv['BSOD_DET__ARMED__TIMEOUT'],
        ) if (isPinned and isSameCluster) else 'failure'

        return NamedDict(
            result=result,
            runID=runID,
            outDir=outDir,
            summary=summary,
            summaryErr=summaryErr,
            isReady=isReady,
            outcome=outcome,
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
            Var. value (default: `'~/.kube/config'`)). `WatchByRunner`
            requires one absolute path, whose current context targets the
            cluster `_BD__RUNNER_CLUSTER_OPT_IN_ENV` approves.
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
    one VM and its cluster, `bsodDet.WatchByRunner(vmName)` to watch it
    through the passive pipeline runner. The fixture restores nothing: the
    watcher, the runner and their preflight change the CUT and the VM, and
    the evidence is retained.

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
