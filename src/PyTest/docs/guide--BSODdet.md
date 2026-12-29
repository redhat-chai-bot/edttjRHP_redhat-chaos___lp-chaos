# BSOD Detector Fixture

Use `fxtBSODdet` to detect a suspected Windows Blue Screen of Death (BSOD) on a VM of the Cluster Under Test (CUT) and collect its evidence through the BSOD
Detector watcher (`src/scripts/host/bsod-watcher.sh`). The fixture is diagnostic only: it does not inject crashes, the detector tree it uses ships no crash
injector, and its guest bridge (`src/scripts/host/bridge--host-guest.py`) has no dedicated crash command. The fixture does not provision or prepare the VM,
nor undo the changes made by the watcher or the runner. `Watch()` runs the watcher directly; only the separate, opt-in
[`WatchByRunner()`](#opt-in-runner-watch) runs the installed passive pipeline runner, for one explicitly authorized disposable VM.


## Detector Layout and Pipeline

The fixture follows the `apps/bsod-detector` layout of the BSOD Detector in
[RedHatQE/OpenShift-LP-QE--Tools pull request #24](https://github.com/RedHatQE/OpenShift-LP-QE--Tools/pull/24) (reference material, not yet on `main`).
Paths are relative to `fxtInf.rootPath.bsodDet`:

| Path                                                | Role                                                                             | Fixture use       |
|-----------------------------------------------------|----------------------------------------------------------------------------------|-------------------|
| `src/scripts/bsod-pipeline/bsod-runner.sh`          | Entry point: preflight, a libvirt domain patch, the watcher, final checks.       | `WatchByRunner()` |
| `src/scripts/host/bsod-watcher.sh`                  | Preflight (without `--metadata`), arm, watch, then capture, VM stop, extraction. | Run by `Watch()`  |
| `src/scripts/host/preflight-rhov.sh`                | Fail-closed preflight; writes `recovery-metadata.json`.                          | Watcher or runner |
| `src/scripts/host/extract--guest-os--crash-info.sh` | Offline extraction from the stopped guest disk.                                  | Via the watcher   |
| `src/scripts/host/bridge--host-guest.py`            | Only guest path of preflight and watcher (`ping`, `exec`, `put`, `psfile`).      | Via both          |
| `src/scripts/host/reliability.py`                   | Disk mapping; crash decision; artifact checks; `evidence-summary.json`.          | Via both          |
| `src/scripts/host/collect-host-signals.sh`          | Host-side KVM and Hyper-V crash correlation signals.                             | Via the watcher   |

The pipeline runner is the detector's documented entry point, but besides the preflight and the watcher it tries (best effort, non-fatal) to hot-add a
`pvpanic-pci` device and to redefine the VM libvirt domain with `on_crash=preserve` inside the virt-launcher Pod. That domain change is neither detection nor
evidence collection, so `Watch()` runs the watcher directly, without `--metadata`, which the detector supports as a fresh run: the watcher runs the
preflight itself in the new run directory `<artRoot>/<runID>`. A `Watch()` run therefore has none of the runner's settings defaults (see
[Configuration](#configuration)), pre-crash copies (`pre-bsod-domain.xml`, `vmi-spec.json`) or final Stopped check, and the guest gets no `pvpanic-pci`
device from it, so a KubeVirt `Panicked` event depends on the VM's own definition. Without that event, after `--miss` missed guest agent pings, the watcher
decides to capture when the VMI is Running or Scheduled, its launcher Pod exists and the domain state is crashed, paused, pmsuspended or running; otherwise
it exits early with a `detection` stage error.

### Passive Watcher Flow

A `Watch()` call on a prepared VM runs the watcher on the test runner host. The offline tests below never run this flow.

```mermaid
sequenceDiagram
  participant Test as PyTest test
  participant Fixture as fxtBSODdet
  participant Watch as BSODdet.Watch
  participant Watcher as bsod-watcher.sh
  participant Preflight as preflight-rhov.sh
  participant Extract as extract--guest-os--crash-info.sh
  Test->>Fixture: request the fixture
  Fixture-->>Test: yield the settings and a BSODdet
  Test->>Watch: Watch(vmName, overrides)
  Watch->>Watcher: --ns, --vm, --out, --evidence-mount, --run-id, watchOpts
  Watcher->>Preflight: check the target into artRoot/runID
  Preflight-->>Watcher: recovery-metadata.json
  Watcher->>Watcher: arm (--ready-file), then watch
  alt Capture decision before the armed deadline
    Watcher->>Watcher: capture the evidence, then stop the VM
    Watcher->>Extract: extract the guest files offline
    Extract-->>Watcher: guest-fs--crash-info--PARTITION.tgz
  else Ambiguous crash evidence, or armed deadline without a crash
    Watcher->>Watcher: record the detection stage error
  end
  Watcher-->>Watch: exit status and evidence-summary.json
  Watch-->>Test: result, runID, outDir, summary and summaryErr
```

### Offline Test Flow

The offline tests never reach the watcher. The unit tests (`test--unit/fixtures/test_BSODdet.py`) mock every collaborator of the fixture module. The
evidence contract tests (`test--contract/fixtures/BSODdet/test_BSODdet_evidence.py`) run the fixture, `Watch()`, the `NamedDict` merges, `CmdExec` and
the summary parsing, and replace only the process boundary: `subprocess.run`, as `CmdExec` looks it up, is an inert stand-in that records the watcher
command and environment, then writes fabricated evidence, if any, into `<artRoot>/<runID>` under `tmp_path` or raises a start error. The install path
holds no watcher, and the process start functions of `subprocess` and `os` fail the test. No network, CUT or VM is used. The runner contract tests
(`test--contract/fixtures/BSODdet/test_BSODdet_runner.py`) do the same for [`WatchByRunner()`](#opt-in-runner-watch), with an inert runner excerpt that
is never run, and drive the gate of its live test with stand-ins. The background runner watch contract tests
(`test--contract/fixtures/BSODdet/test_BSODdet_bgRunnerWatch.py`) drive the [helper](#background-runner-watch) of the `ts--bsod` tests with a fake
`WatchByRunner()` and synthetic run directories. See the [Offline Contract Tests](../README.md#offline-contract-tests).

```mermaid
sequenceDiagram
  participant Test as Offline contract test
  participant Fixture as fxtBSODdet
  participant Watch as BSODdet.Watch
  participant Exec as CmdExec.Run
  participant StandIn as subprocess.run stand-in
  Test->>Fixture: request the fixture (indirect parametrization)
  Fixture-->>Test: yield the settings and a BSODdet
  Test->>Watch: Watch(vmName, tmp_path overrides)
  Watch->>Exec: the watcher command and environment
  Exec->>StandIn: record the call, start no process
  alt Fabricated run
    StandIn->>StandIn: write fabricated evidence, if any, into artRoot/runID
    StandIn-->>Exec: canned exit status and output
  else Fabricated start error
    StandIn-->>Exec: FileNotFoundError or PermissionError
  end
  Exec-->>Watch: CmdRes
  Watch->>Watch: read and parse artRoot/runID/evidence-summary.json
  Watch-->>Test: result, runID, outDir, summary and summaryErr
```


## Prerequisites

  - The fixture uses the BSOD Detector at `fxtInf.rootPath.bsodDet` (default: `vendor/bsodDet` under the PyTest root). Its installer is disabled:
    `setup.sh` runs only `setup--fxt--*.sh`, so it skips `setup--fxt--BSODdet.sh.0` until `apps/bsod-detector` is on the `main` branch of
    [RedHatQE/OpenShift-LP-QE--Tools](https://github.com/RedHatQE/OpenShift-LP-QE--Tools), when the installer is renamed to `setup--fxt--BSODdet.sh`. Until
    then, place an `apps/bsod-detector` tree there yourself, e.g. from the
    [reference branch](https://github.com/redhat-chai-bot/RedHatQE_OpenShift-LP-QE--Tools/tree/feat/add-bsod-detector/apps/bsod-detector) of pull request
    #24 (reference material only).
  - Once enabled, the installer downloads the public `main` branch archive of `RedHatQE/OpenShift-LP-QE--Tools` (no authentication) and extracts only its
    `apps/bsod-detector` sub-tree into `IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET` (relative paths resolve from the PyTest root). It
    checks the extraction in a temporary directory before renaming it into place: it must hold an executable `src/scripts/host/bsod-watcher.sh` and no
    `src/scripts/crash-injector/` (excluded should an older tree have one), so a failed setup leaves no partial installation. It keeps an existing directory,
    or, with mode `1`, renames it aside only after the new one is checked and removes it only after the new one is in place. If the new one cannot be put in
    place, or the setup gets a signal the shell can trap (e.g. `SIGINT` or `SIGTERM`), it keeps the existing directory, renaming it back if it was renamed
    aside. Should that rename back fail, or the setup be killed (`SIGKILL`) while the existing directory is aside, it stays as `old` in the
    `<install path>.tmp.*` directory. If the removal of the replaced directory fails, the new one stays in place and the setup fails. It installs no
    dependencies.
  - The watcher and its preflight run on the test runner host. Among others, they need `oc`, `virtctl` (with `memory-dump`, `vmexport`, `vnc`, `stop` and
    `guestfs`), `jq`, `python3`, `setsid`, `timeout`, `stat`, `findmnt`, `numfmt`, `realpath`, `sha256sum` and `sync`. `setup.sh` does not check or install
    them.
  - Among others, the preflight requires a disposable Windows VM with a responding QEMU guest agent, `runStrategy: Manual`, a Running VMI and a Block-mode
    system disk PVC, the guest crash dump settings and page file of `src/scripts/guest/README.md` (it only checks them), a VolumeSnapshotClass matching the
    disk provisioner, the RBAC it checks, and a persistent evidence filesystem for `fxtInf.bsodDetCfg.artRoot`. The guestfs image defaults to the
    digest-pinned one of `src/data/guestfs-image.json`. See `README.md`, `src/scripts/host/README.md` and `src/scripts/bsod-pipeline/README.md` under the
    install path for the complete requirements.


## Minimal Usage

After preparing the VM and the detector settings:
```python
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

from fixtures.BSODdet import FxtObjBSODdet
from libs.CustomTypes import NamedDict


def test_WatchDuringWorkload(fxtBSODdet: FxtObjBSODdet, tmp_path: Path) -> None:
    readyFile = tmp_path / 'watcher-ready'  # A new path: not armed yet.
    with ThreadPoolExecutor(max_workers=1) as pool:
        watch = pool.submit(
            fxtBSODdet.bsodDet.Watch,
            'my-windows-vm',
            fxtInf=NamedDict(bsodDetCfg=NamedDict(
                watchOpts=['--ready-file', str(readyFile)],
            )),
        )
        while not (readyFile.exists() or watch.done()): time.sleep(5)
        # Armed and `watch` not done at this check: the watcher can end any time.
        assert (readyFile.exists() and not watch.done())
        RunAuthorizedWorkload()  # Test specific, not provided by the fixture.
        run = watch.result()
    assert (run.summary is not None)  # The watcher wrote its verdict.
```

Assert the outcome your test expects from the returned run (see [Results](#results-side-effects-and-artifacts)). This is a usage example, not a portable
acceptance test. See the complete [Fixture Configuration and Parametrization, and the `Watch` API reference](../fixtures/BSODdet.py).


## Configuration

  - Configure via indirect parametrization with `ns`, `kCfg`, `testPars`, and nested `NamedDict` settings. The `ns` is the Namespace of the watched VM and
    the `kCfg` is passed to the watcher as `KUBECONFIG`. Use absolute paths. The `fxtInf.rootPath.bsodDet` and `fxtInf.bsodDetCfg.artRoot` (artifact root) take
    `pathlib.Path` values: `NamedDict` merges reject a `str` there.
  - The `Watch(vmName, **fxtCfgArgs)` runs `bsod-watcher.sh --ns <ns> --vm <vmName> --out <artRoot> --evidence-mount <artRoot> --run-id <runID>`
    followed by `fxtInf.bsodDetCfg.watchOpts`, in the inherited environment updated by `fxtInf.bsodDetCfg.bsodDetEnv`, then by the deadline default below,
    `KUBECONFIG` and `BSOD_DET__NS`. Call overrides apply to that call only, and matching lists append. Without `--metadata`, the watcher runs its own
    preflight first. The `artRoot` is resolved before it is passed as both `--out` and `--evidence-mount`.
  - The watcher has no armed deadline default of its own, so the fixture sets `BSOD_DET__ARMED__TIMEOUT` to `fxtInf.bsodDetCfg.timeout.armed` (default:
    `3600`) when it is unset or empty after `bsodDetEnv` is applied. The watcher reads `BSOD_DET__TIMEOUT__ARMED` before `BSOD_DET__ARMED__TIMEOUT`, so a
    non-empty inherited or configured `BSOD_DET__TIMEOUT__ARMED` takes precedence.
  - Supply the detector settings as string values through `bsodDetEnv`, e.g. `BSOD_DET__SNAPSHOT__CLASS`, `BSOD_DET__GUEST_FS__CTR_IMG` (digest-pinned),
    `BSOD_DET__MEMORY__DUMP_PVC`, `BSOD_DET__EVIDENCE__STORAGE_ID`, `BSOD_DET__EVIDENCE__VOLUME_KIND` and `BSOD_DET__ARMED__TIMEOUT`, or through `watchOpts`,
    e.g. `--snap-class`, `--interval`, `--miss` and `--ready-file`. The detector refuses the deprecated `BSOD_DET__RECOVERY__IMAGE` unless it names the same
    image as `BSOD_DET__GUEST_FS__CTR_IMG`, and accepts the deprecated `--no-restart` as a no-op. The options set by the fixture, `--metadata` and
    `--intentional` are rejected.
  - Without the pipeline runner, nothing defaults `BSOD_DET__SNAPSHOT__CLASS`, `BSOD_DET__MEMORY__DUMP_PVC`, `BSOD_DET__EVIDENCE__STORAGE_ID` and
    `BSOD_DET__EVIDENCE__VOLUME_KIND` (or their options): the preflight requires them. The preflight time limit is 300 seconds
    (`BSOD_DET__PREFLIGHT__TIMEOUT`; the runner uses 1800).
  - The `Watch` blocks until the watcher exits. To observe a workload, call it from another thread, and start the workload once the watcher is armed: pass
    a new `--ready-file` path per call, as above, wait until the watcher creates that file or ends, then check that the file exists and the call has not
    returned. That check is a snapshot only, not a guarantee that the watcher still runs: it can end at any time, including during the workload. The
    watcher never removes an existing ready file.


## Results, Side Effects and Artifacts

The `Watch` returns `result` (the watcher `CmdRes`), `runID` (`YYYYMMDDTHHmmssZ--<hex>`), `outDir` (the resolved `<artRoot>/<runID>`), `summary` (the
parsed `evidence-summary.json` object) and `summaryErr`. Both `summary` and `summaryErr` are `None` if the watcher did not write the summary, e.g. on an
early preflight failure. If the written summary is unreadable or invalid (not UTF-8, not JSON, too deeply nested, or not a JSON object), `summary` is
`None` and `summaryErr` holds the `OSError`, `RecursionError` or `ValueError`, which is also logged: the other values remain available for inspection. A
non-zero exit status alone does not
mean a crash: the watcher also writes a summary and exits non-zero, with a `detection` stage error, when the crash evidence is ambiguous or its armed
observation phase (`BSOD_DET__ARMED__TIMEOUT`, default: 3600 seconds) ends without a capture decision. Inspect `summary` (`ok`, `stageErrors`,
`missingRequiredArtifactTypes`, `invalidArtifacts`) and `outDir` (`watcher.log`, `stage-errors.jsonl`) before asserting.

The watcher summary (`natural-rhov` mode) requires the screenshot, memory, log, JSON and archive artifacts, so `summary.ok` is `true` only when the
extraction left one new complete `guest-fs--crash-info--<partition>.tgz` and no stage failed. The detector `README.md` documents its validation policy and
current limitations.

The fixture restores nothing and retains each run directory. The watcher and its preflight change the CUT and the VM. Among others, the preflight can create
the memory-dump and evidence PVCs, runs and deletes a temporary probe Pod, and leaves its read-only crash settings validator and `crash-control.json` in the
guest `C:\Windows\Temp`; it installs nothing on the guest and changes no guest setting. After a capture decision, the watcher captures a screenshot, the
domain XML, host signals and a KubeVirt memory dump to the memory-dump PVC, downloaded through a VirtualMachineExport that it deletes afterwards. It then
waits, within `--quiesce-wait` (default: 900 seconds), for a fresh quiet window of the guest disk writes, stops the VM and copies guest files through a
`virtctl guestfs` Pod. Without that window, it records a `dump-completion` stage error, which fails the summary, and still stops the VM. It never restarts
the VM, so a VM it stopped is left Stopped. It exits without stopping the VM when the dump monitor baseline, screenshot or host signal capture fails, the
crash evidence is ambiguous, or the armed deadline passes. Watch only disposable VMs in an authorized, disposable CUT.


## Opt-in Runner Watch

`WatchByRunner(vmName, **fxtCfgArgs)` is a separate, opt-in path, distinct from `Watch()` (the watcher, run directly) and from the offline tests (synthetic
evidence, no process). It runs the installed passive pipeline runner, `bsod-runner.sh --mode watch`, and blocks until it exits. It starts nothing, and raises
`RunnerWatchRefused`, unless:
  - `IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET` is exactly `<ns>/<vmName>` of the call: the operator's opt-in for that one disposable VM. No VM is
    discovered or selected for you.
  - The `ns` and `vmName` are Kubernetes DNS labels, `watchOpts` is empty (the runner takes no watcher option), and `bsodDetEnv` sets only the runner's
    optional settings: `BSOD_DET__ARMED__TIMEOUT`, `BSOD_DET__GUEST_FS__CTR_IMG`, `BSOD_EVIDENCE_VOLUME_KIND`, `BSOD_DET__EVIDENCE__STORAGE_ID`,
    `BSOD_DET__MEMORY__DUMP_PVC`, `BSOD_DET__SNAPSHOT__CLASS`, `BSOD_DET__READY__TIMEOUT` and `BSOD_DET__PREFLIGHT__TIMEOUT`.
  - The `artRoot` is not a symbolic link, as the runner requires, and its resolved path is an existing, listable directory. The default `artRoot` is
    resolved at import (see [Configuration](#configuration)), so a symbolic link there is not seen: pass the evidence directory per call, as the live test
    below does.
  - `src/scripts/bsod-pipeline/bsod-runner.sh` under `fxtInf.rootPath.bsodDet` is an executable file with the passive-only usage, the run directory and the
    settings of the runner of Tools pull request #24 (commit `fbb53b7`, see `_BD__RUNNER_CONTRACT`). An older runner with a crash injection mode is refused.
    There is no fallback to the watcher.
  - `IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER` is exactly the `server` of the cluster of the `current-context` of `kCfg`: the operator's
    approval of the cluster the runner reaches, as it calls `oc` with that `KUBECONFIG` and no `--context` or `--server`. The `kCfg` must be one absolute
    path of a regular kubeconfig file whose current context names exactly one context and cluster with a `server`; a missing, unreadable, invalid or
    ambiguous kubeconfig is refused, and no message shows its content or a server. This is checked after the checks above, just before the `artRoot`
    is listed and the runner starts. `oc --kubeconfig <kCfg> config view --minify -o jsonpath='{.clusters[0].cluster.server}'` prints the value
    from the local file.
  - The run gets one per-run kubeconfig and no other: just before the start, the fixture reads `kCfg` again and, only if its current cluster is still
    the approved one, its context names exactly one user, and every setting is one it supports, writes a private kubeconfig (mode `0600`, in a new
    `0700` temporary directory without `:` in its path) with exactly that `current-context`, context, cluster (server and TLS settings) and user
    (authentication). Relative paths are made absolute against the directory of `kCfg`, as `client-go` resolves them: the cluster
    `certificate-authority`, the user `client-certificate`, `client-key` and `tokenFile`, and an exec `command` with a path separator. Any other
    setting, e.g. an `auth-provider`, which writes refreshed tokens back to its own file, is refused before the start. The runner gets
    `KUBECONFIG=<per-run kubeconfig>` only: the runner, the watcher and their helpers (Tools pull request #24, commit `0ff4997`) reach the cluster only
    through `oc` and `virtctl`, so no call of the run reads `kCfg` or `~/.kube/config`. If the per-run kubeconfig became unavailable, `oc` and
    `virtctl` would have no kubeconfig; with the in-cluster and `KUBERNETES_MASTER` fallbacks withheld, only the credential-less legacy `client-go`
    default server `http://localhost:8080` is left, never `kCfg`.
  - Trust model: the per-run kubeconfig holds the user's credentials while the runner runs and is removed once it exits, unless the test process
    itself is killed (keep `TMPDIR` on private local storage). It protects the run against later changes to `kCfg`, not against other processes of
    the same user (or root), which can read or change the per-run kubeconfig, `kCfg` or the detector itself, nor against `oc` or `virtctl` preference
    files of that user, which the fixture does not control. After the run, the fixture reports a per-run kubeconfig it finds changed or unavailable
    (not one changed and restored) as a `failure` outcome; it also reports a `kCfg` whose current context no longer targets the approved cluster, a
    sign that the operator changed clusters during the watch, as `failure`, although the run never read `kCfg`. Run it on a host and user account
    trusted with that cluster's credentials.

The runner gets the inherited environment without any `BSOD_*` variable (which could change its preflight or helpers), bash startup setting or cluster
fallback (`KUBERNETES_SERVICE_HOST`, `KUBERNETES_SERVICE_PORT`, `KUBERNETES_MASTER`), then `bsodDetEnv`, `BSOD_DET__NAMESPACE`, `BSOD_DET__VM__NAME`,
`BSOD_DET__ARMED__TIMEOUT` (`fxtInf.bsodDetCfg.timeout.armed`, default: `3600`, when `bsodDetEnv` leaves it unset or empty), `BSOD_DET__EVIDENCE__DIR` (the
resolved `artRoot`) and `KUBECONFIG` (the per-run kubeconfig, above). Nothing skips or relaxes a runner or preflight check: the preflight and watcher
settings that only the inherited environment could set (e.g. `BSOD_DET__EVIDENCE__MIN_FREE_GIB`, `BSOD_DET__TIMEOUT__RECOVERY`) keep their defaults. The
runner needs the watcher prerequisites above; see `src/scripts/bsod-pipeline/README.md` under the install path.

The observation is passive and bounded: the runner injects nothing and watches for a crash that happens on its own for `BSOD_DET__ARMED__TIMEOUT` seconds.
It bounds its preflight (`BSOD_DET__PREFLIGHT__TIMEOUT`, default: 1800 seconds) and the watcher start (`BSOD_DET__READY__TIMEOUT`, default: 300 seconds),
and after a crash the watcher bounds its steps except the memory dump download. `WatchByRunner()` sets no time limit of its own.

Besides the side effects of the watcher and its preflight above, the runner changes the VM crash policy: inside the virt-launcher Pod, best effort and
non-fatal, it hot-adds a `pvpanic-pci` device and redefines the libvirt domain with `on_crash=preserve`. It also copies, best effort,
`pre-bsod-domain.xml` and `vmi-spec.json` to the run directory and, after a verified capture, checks that the VM is left Stopped. Exit status `0` means a
verified capture of this run; without a crash before the deadline, it exits `1` and the VM is not stopped.

`WatchByRunner()` returns the keys of `Watch()`. Its `runID` (`YYYYMMDDTHHmmssZ-watch-<pid>-<n>`) names the one new runner run directory in `artRoot`;
`runID`, `outDir`, `summary` and `summaryErr` are `None` without a single new one (e.g. another run in `artRoot`), so run one watch at a time. It also
returns `isReady`, whether the watcher armed (the `watcher-ready` file of the run directory holds exactly the run ID), and `outcome`. The `outcome` comes
only from positive evidence of the runner and watcher of Tools pull request #24 (commit `0ff4997`, whose runner, watcher and summary writer are those of
`fbb53b7` above): the exit status, the ready file and a summary of this run (`mode` `natural-rhov`, its `namespace`, `vm` and `runId`, a list of
`stageErrors`). A detector that writes other evidence gets `failure`:
  - `capture`: exit status `0`, armed, `ok` true and no stage error: a verified capture, which left the VM Stopped.
  - `noCrash`: exit status `1`, armed, `ok` false and exactly the watcher's `detection` stage error `armed observation phase exceeded <N>s without a
    crash`, where `<N>` is the `BSOD_DET__ARMED__TIMEOUT` the runner got: no capture decision completed before the deadline, the normal end of a
    watch. The watcher records the same error, and responds to nothing, when it decides on a crash only at or after the deadline (its `watcher.log`
    says so): its contract does not tell these apart.
  - `startupFailure`: non-zero exit status, not armed, `ok` false and only `preflight` stage errors: the watcher's arming checks failed.
  - `failure`: anything else, failing closed. This includes a failure before the watcher writes a summary (e.g. the runner preflight, its readiness
    timeout or an earlier watcher check): the pinned runner reports it only in its exit status and messages, which other failures share, so it is not
    told apart. It is also `failure` when the per-run kubeconfig changed or became unavailable during the run, or the current context of `kCfg` no
    longer targets the approved cluster after it.

The explicitly selected live test `test--suites/ts--bsod/test_BSODdetRunner.py` (marker `bsod__runner`) calls it. Its autouse gate, which runs before the
fixture is set up, skips it unless `-m bsod__runner` is the whole mark expression, and fails it unless `IENG_PYTEST____TS__BSOD____RUNNER_TARGET` names the
target as `<namespace>/<vm>` or `BSOD_DET__EVIDENCE__MOUNT` is not an absolute path. Name the same VM in the opt-in, the cluster API server of the
`KUBECONFIG` file in the approval, and the persistent evidence directory (not a symbolic link), which the test passes per call, unresolved, as `artRoot`:
```bash
IENG_PYTEST____TS__BSOD____RUNNER_TARGET='<namespace>/<vm>' \
IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET='<namespace>/<vm>' \
IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER='<cluster API server URL>' \
BSOD_DET__EVIDENCE__MOUNT='<persistent evidence directory>' \
    python -m pytest -c pytest.ini test--suites/ -m bsod__runner
```
The live test sets no `bsodDetEnv`, so the runner observes for the default 3600 seconds with its own setting defaults; call `WatchByRunner()` from your own
test to set them. It passes only for the `capture` or `noCrash` outcome of this run; a startup failure, any other failure and an unverified result fail
it. Run it only on an authorized, disposable CUT, against a disposable Windows VM prepared as in [Prerequisites](#prerequisites).

### Background Runner Watch

`WatchByRunner()` blocks until the runner exits. To run your own authorized workload during the watch, a `ts--bsod` test can use the helper
[`test--suites/ts--bsod/BgRunnerWatch.py`](../test--suites/ts--bsod/BgRunnerWatch.py). It is neither a test (PyTest does not collect it) nor another path
to the runner: a `BgRunnerWatch` makes one `WatchByRunner()` call in a background thread it owns, so all the checks above apply, in that thread. A test
file in `ts--bsod/` imports it by name, as PyTest puts the test file directory on `sys.path` (the default `prepend` import mode):
```python
from pathlib import Path

from BgRunnerWatch import BgRunnerWatch
from fixtures.BSODdet import FxtObjBSODdet


def RunnerWatchDuringWorkload(fxtBSODdet: FxtObjBSODdet, ns: str, vmName: str, artRoot: Path) -> None:
    with BgRunnerWatch(fxtBSODdet.bsodDet, vmName, ns=ns, artRoot=artRoot, armedTimeout=900) as watch:
        watch.Start()  # Returns at once: only its background thread started.
        assert watch.WaitArmed(2400)  # Armed, and the call not returned, at this check.
        RunAuthorizedWorkload()  # Test specific, not provided by the helper.
        run = watch.Wait()  # The exact `WatchByRunner()` result.
    assert (run.outcome in ('capture', 'noCrash'))
```

  - Explicit start: importing the module, or constructing or entering a `BgRunnerWatch`, starts nothing. Call `Start()` once, inside its `with` block: it
    returns at once, which means only that its background thread started, not that the call was entered, its checks passed, the runner started or the
    watcher armed. The helper adds no gate of its own: select and gate a test that uses it as explicitly as the live test above, and set the same opt-in
    and cluster approval.
  - Armed readiness: `WaitArmed(timeout)` checks, every `interval` (default: 5 seconds), for exactly one new runner run directory in the resolved
    `artRoot` (absent at `Start()`), not a symbolic link, and its `watcher-ready` file holding its run ID, as `WatchByRunner()` reads `isReady`. It
    returns `True` only if the watcher armed and the call had not returned at that check, a snapshot only: the call can return at any time, e.g. after a
    capture or at the end of the armed window. It returns `False` after a refusal or a failure before arming, at the end of `timeout`, or if `Start()`
    could not list `artRoot`. Allow in `timeout` for the runner preflight (`BSOD_DET__PREFLIGHT__TIMEOUT`, default: 1800 seconds), its bounded `oc`
    checks and domain patch, and the watcher start (`BSOD_DET__READY__TIMEOUT`, default: 300 seconds), or the values the Fixture Configuration sets. The
    verified result is the `isReady` and `outcome` that `Wait()` returns.
  - Armed observation window: `armedTimeout`, an `int` of 1 to 999999999 seconds (as the runner accepts), is passed for that call only, as the
    `bsodDetEnv` `BSOD_DET__ARMED__TIMEOUT` over the Fixture Configuration, without changing `os.environ`. Another value raises `ValueError`, and an
    `artRoot` that is not a `Path` raises `TypeError`, when the `BgRunnerWatch` is constructed. It bounds only the armed observation, not the call:
    `Wait()` and the `with` block exit also wait for the runner preflight and the watcher start, and, after a capture decision, for the capture steps,
    including the memory dump download, which the watcher does not bound.
  - Result and errors: `Wait()` returns the exact `WatchByRunner()` result, or raises the exact exception of the call, e.g. `RunnerWatchRefused`.
  - No on-demand stop: the helper never stops or interrupts the call, e.g. a capture in progress: it has no stop method and sends no signal. A signal
    sent to the process group of the test, e.g. Ctrl-C on a terminal, still reaches the runner, which runs in that group: the runner of Tools pull
    request #24 (commit `0ff4997`) then exits and asks its watcher to stop. The `with` block exit waits for the call without a time limit, also when
    the block raises, e.g. on a failed assertion: the block exception then propagates, with a note naming an exception of the call that no `Wait()`
    retrieved, which is also logged; otherwise the exit raises it. Only a `KeyboardInterrupt` (e.g. Ctrl-C) ends that wait early. The thread is not a
    daemon, so Python does not exit before the call returns.
  - One at a time: a `BgRunnerWatch` is single use. `Start()` raises `RuntimeError` outside its `with` block, when called again, and while the call of
    another `BgRunnerWatch` of the process has not returned, as `WatchByRunner()` takes the one new run directory in `artRoot` as its own and its opt-in
    names one VM. It does not see a `WatchByRunner()` call made without it.

## Best Practices

  - The framework [Best Practices](../README.md#best-practices) apply.
  - Review the detector side effects before watching a VM.
  - Keep crash injection out of this fixture: it is diagnostic only. `Watch()` runs the watcher, not the pipeline runner; only the opt-in
    `WatchByRunner()` changes the VM crash policy, through the runner's domain patch.
