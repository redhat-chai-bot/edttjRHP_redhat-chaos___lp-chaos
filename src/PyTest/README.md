# PyTest Test Suite Framework
## Prerequisites

  - Use Python 3.11 and authenticated `oc` access to a disposable Cluster Under Test (CUT).
  - Align CLI context and runner kubeconfig with the same CUT. `kCfg` defaults to `KUBECONFIG` or `~/.kube/config`; shared CLI factories use their configured
    CLI context.
  - Read the `## Prerequisites` sections of all fixture guides (`docs/guide--*.md`):
      - [`guide--VM.md`](docs/guide--VM.md#prerequisites)
      - [`guide--Krkn.md`](docs/guide--Krkn.md#prerequisites)
      - [`guide--BenchmarkRunner.md`](docs/guide--BenchmarkRunner.md#prerequisites)
      - [`guide--ODF.md`](docs/guide--ODF.md#prerequisites)
      - [`guide--BSODdet.md`](docs/guide--BSODdet.md#prerequisites)


## Setup

Run setup from `src/PyTest/` in the Python environment you intend to use:
```bash
./setup.sh    # Production Install (excludes `requirements--unit.txt`).
./setup.sh 1  # Development Install (includes `requirements--unit.txt`).
```

Production Install:
  - Developing Test Suites for product test.
  - Running the Test Suites in CI for product test.
Development Install:
  - Developing this PyTest Test Suite Framework itself.

`setup.sh` does not install the BSOD Detector of `fxtBSODdet`, and starting PyTest does not fetch or start it: loading the Fixtures, collecting tests and
setting up `fxtBSODdet` run no detector code. Its installer, `setup--fxt--BSODdet.sh.0`, is disabled (`setup.sh` runs only the `setup--fxt--*.sh`
installers). It targets the `apps/bsod-detector` sub-tree of the [RedHatQE/OpenShift-LP-QE--Tools](https://github.com/RedHatQE/OpenShift-LP-QE--Tools)
`main` branch, which does not have it yet: [pull request #24](https://github.com/RedHatQE/OpenShift-LP-QE--Tools/pull/24), which adds it, is still open.
Until the installer is enabled, place the contents of an `apps/bsod-detector` tree directly in `fxtInf.rootPath.bsodDet` yourself (its watcher is then at
`src/scripts/host/bsod-watcher.sh` there). Only a test's call runs that installed detector: `Watch()` runs its watcher, and `WatchByRunner()` runs its
passive pipeline runner only when its explicit opt-in, `IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET`, is exactly the `<ns>/<vmName>` of the call,
`IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER` approves the cluster its kubeconfig targets, and its other checks pass, including a compatible
installed runner. Use either only on a disposable VM of an authorized, disposable CUT; the fixture cannot check that. See the guide's
[Prerequisites](docs/guide--BSODdet.md#prerequisites) and [Opt-in Runner Watch](docs/guide--BSODdet.md#opt-in-runner-watch).


## Configure and Write a Test

Use indirect parametrization and `NamedDict` for schema sections. Keep payloads plain dictionaries: `cliCfg.ocCfg`, `cliCfg.vcCfg`, `fxtInf.vmCfg.ctxData`,
`fxtInf.brCfg.brEnv`, `fxtInf.krknCfg.krknEnv`, `fxtInf.bsodDetCfg.bsodDetEnv`, and `fxtInf.gstCfg.imgSrc.CDI.credInfo.vaultInfo`. Common settings are
`ns` (default: `default`), `kCfg`, `cliCfg.ocCfg`, `cliCfg.vcCfg`, and `testPars`. Dictionary sections merge; matching lists append. Existing value types
must match unless either value is `None`. See each fixture guide for options and prerequisites.

```python
import pytest

from fixtures.VM import FxtObjVM
from libs.CustomTypes import NamedDict


@pytest.mark.parametrize(
    'fxtVM,',
    [({
        'ns': 'my-test',
        'fxtInf': NamedDict(vmCfg=NamedDict(namePfx='my-vm')),
    },)],
    indirect=True,
)
def test_GuestCommand(fxtVM: FxtObjVM) -> None:
    result = fxtVM.vmList[0].ssh.RunPowerShell('Write-Output ready')
    assert result.success
```

Configure image and credentials first. See [direct VMs and custom templates](docs/guide--VM.md), [benchmark-runner](docs/guide--BenchmarkRunner.md),
[Krkn Hub](docs/guide--Krkn.md), and [ODF Ceph](docs/guide--ODF.md).


## Best Practices

  - **Namespace isolation.** A fixture should fully owns the namespace it creates, so it can tear it down at the end of its lifetime (hence safely and
    completely cleanup all created test resources). NOTE: Do not place resources need to be retained, after fixture lifetime, inside a fixture-owned namespace.
  - Review the logs to ensure no credentials leaked.
  - Read the `## Best Practices` sections of all fixture guides (`docs/guide--*.md`):
      - [`guide--VM.md`](docs/guide--VM.md#best-practices)
      - [`guide--Krkn.md`](docs/guide--Krkn.md#best-practices)
      - [`guide--BenchmarkRunner.md`](docs/guide--BenchmarkRunner.md#best-practices)
      - [`guide--ODF.md`](docs/guide--ODF.md#best-practices)
      - [`guide--BSODdet.md`](docs/guide--BSODdet.md#best-practices)


## NamedDict Merge API Reference

The `NamedDict` deep merge (`|`) requires exact concrete types at existing keys, including nested keys, unless either value is `None`. Mismatches raise
`TypeError` with a backtick-delimited key path and expected/received types, not values. Key components use Python `repr` to represent quotes, backslashes and
control characters. Matching exact `dict` and `NamedDict` values recurse; matching exact lists concatenate into a new list without changing either input list.
Order, duplicates and shallow item identities are preserved; list items are not recursively merged. Reapplying an override appends its items again, so list
merges are intentionally not idempotent. Tuples, sets and custom sequences do not concatenate. Other matching values replace, and new keys are inserted
unchanged. Plain dictionaries cannot override existing non-null `NamedDict` sections. A `None` base accepts the override value; a `None` override replaces the
existing value with `None`.


## Develop a Fixture

When a fixture yields a callable directly or binds setup values with `functools.partial` before yielding it, keep the callable's signature short and stable:
  - **Frozen parameter dataclass.** Bind persistent setup values, such as the merged Fixture Configuration and shared lists, positionally as one
    `@dataclasses.dataclass(frozen=True)` parameter (`FuncPars<Name>`). Add optional fields with defaults (`default_factory` for mutable values), so existing
    constructions and calls keep working without a signature change. Frozen blocks field reassignment, not mutation of field contents, such as appending to a
    shared list.
  - **Keyword-only dependencies.** Declare injected fixtures and factories after `*` and bind them by name. Name them distinctly from Fixture Configuration
    keys, as a call keyword with the same name replaces the bound dependency instead of reaching `**fxtCfgArgs`.
  - **Use `request` as context.** Bind the fixture's own PyTest `request` (it has the fixture's scope) positionally for context, such as
    `request.config.rootpath`. It is not an override, as the fixture SHOULD merges `request.param` into `fxtCfgObj` once at setup, so do not merge it again in
    the callable (list merges are not idempotent).
  - **Per-call overrides.** Accept `**fxtCfgArgs` and merge them as `fPars.fxtCfgObj | NamedDict(fxtCfgArgs)`. Call values are the right-hand operand: at
    matching keys, sections recurse, lists append, and other values replace those in `fxtCfgObj` (see
    [NamedDict Merge API Reference](#nameddict-merge-api-reference)). Only the top level is converted, so pass nested schema sections as `NamedDict`. The merge
    leaves `fxtCfgObj` unchanged, so overrides apply to that call only. Unmerged nested values remain shared with `fxtCfgObj`, so in-place changes to them
    persist across calls.
  - **Typed frozen Fixture Object.** Yield a `@dataclasses.dataclass(frozen=True)` Fixture Object (`FxtObj<Name>`) with typed fields, including the callable. A
    sub-class that adds fields must also be decorated with `@dataclasses.dataclass(frozen=True)`.

Bundle setup values in `FuncParsFooBar` so you can add fields with defaults without changing the `FooBar` signature or existing calls. Bind `request` for
PyTest context and use `**fxtCfgArgs` for per-call configuration overrides.

A minimal, non-operational sketch:
```python
from collections.abc import Callable, Generator
import dataclasses
import functools
from typing import Any

import pytest

from fixtures.libs.CommonConstant import LPQE__DEF__NAMESPACE
from libs.CustomTypes import NamedDict


_DEF__FXT_CFG = NamedDict(ns=LPQE__DEF__NAMESPACE, testPars=NamedDict())


@dataclasses.dataclass(frozen=True)
class FuncParsFooBar:
    fxtCfgObj: NamedDict
    # Add new fields with defaults so existing callers keep working.
    results: list[NamedDict] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class FxtObjFXT:
    fooBar: Callable[..., NamedDict]
    results: list[NamedDict]


def FooBar(
    request: Any,
    fPars: FuncParsFooBar,
    *,
    ocCLI: Callable[..., Any],
    **fxtCfgArgs: Any,
) -> NamedDict:
    fxtCfg = fPars.fxtCfgObj | NamedDict(fxtCfgArgs)
    result = NamedDict(rootPath=request.config.rootpath, fxtCfg=fxtCfg)
    fPars.results.append(result)
    return result


@pytest.fixture(name='fxtFXT', scope='module')
def FxtFXT(
    request: Any,
    fxtOCcli: Callable[..., Any],
) -> Generator[FxtObjFXT, None, None]:
    fxtCfg = _DEF__FXT_CFG | NamedDict(**getattr(request, 'param', {}))
    results = []
    yield FxtObjFXT(
        fooBar=functools.partial(
            FooBar,
            request,
            FuncParsFooBar(fxtCfgObj=fxtCfg, results=results),
            ocCLI=fxtOCcli,
        ),
        results=results,
    )
```

For example, a test calls `fxtFXT.fooBar(ns='my-test', testPars=NamedDict(tag='a'))`. Adding a defaulted `FuncParsFooBar` field later leaves that call and
the `FooBar` signature unchanged.


## Test Locations

Use `test--unit/` for isolated Python-module tests, `test--contract/` for offline contracts of real templates, setup scripts and fixture evidence handling,
and `test--suites/` for live CUT scenarios.

Tests MUST be invoked via `python -m pytest ...`. Direct invocation via `pytest ...` MUST NOT be used. See
[LibInVenv module documentation](libs/Utils/LibInVenv.py) for details.

Run the commands below from `src/PyTest/` using the existing test environment.


### Unit Tests

Each unit test MUST test only its corresponding module. All external dependencies, including external calls, MUST be mocked to preserve unit isolation. Mock a
Python built-in only when needed for isolation, e.g. mock `open()` to avoid writing a real file. Use an appropriate PyTest fixture when it maintains isolation,
e.g. `caplog` to assert real Python logging (`logging` is standard library, not itself a built-in).

Normally leave standard binding or decorator machinery, such as `functools.partial`, real. When the target it wraps or binds is external to the unit being
tested, whether another function in the same file or an imported one, mock it at the module lookup before the binding is made, then assert the delegation and
results. If the target is a nested or local function that belongs to the unit, it MUST not be mocked as it is a part of the unit being tested.

Use the separate `pytest--unit.ini` configuration:
```bash
python -m pytest -c pytest--unit.ini test--unit/
```


### Offline Contract Tests

The VM-template contracts are in [`test--contract/test_YAML_confTemplate.py`](test--contract/test_YAML_confTemplate.py). They read the template under
`conf/VM/` and use real Jinja rendering and YAML parsing, rather than mocking those collaborators as isolated unit tests do.

The `fxtBSODdet` layout contracts are in
[`test--contract/fixtures/BSODdet/test_BSODdet_layout.py`](test--contract/fixtures/BSODdet/test_BSODdet_layout.py). They run the BSOD Detector
installer on a synthetic archive served by an inert local `curl` stand-in, with no network, and need `bash`, GNU `tar`, `gzip` and GNU coreutils. The `mv`
and `rm` stand-ins fail or interrupt selected calls to check that the existing install is kept.

The `fxtBSODdet` evidence contracts are in
[`test--contract/fixtures/BSODdet/test_BSODdet_evidence.py`](test--contract/fixtures/BSODdet/test_BSODdet_evidence.py). They run the real fixture and
`Watch()` with real `NamedDict` merges, `CmdExec` and summary parsing, and replace only the process boundary (`subprocess.run`, as `CmdExec` looks it up)
with an inert stand-in that writes fabricated evidence under `tmp_path`. The process start functions of `subprocess` and `os` fail the test, and no
watcher, network, CUT or VM is used.

The `fxtBSODdet` runner contracts are in
[`test--contract/fixtures/BSODdet/test_BSODdet_runner.py`](test--contract/fixtures/BSODdet/test_BSODdet_runner.py). They run the opt-in
`WatchByRunner()` the same way, on a synthetic install whose runner holds an inert excerpt of the passive runner (never run) and a synthetic kubeconfig
(fake credentials), check its refusals, including an unapproved cluster or an unsupported kubeconfig, the per-run kubeconfig that binds the run, and its
outcome classification on fabricated evidence, and drive the gate and verdict of the live runner test with stand-ins. Their installed-runner check
runs only when a detector is installed at the default install path.

The `ts--bsod` background runner watch contracts are in
[`test--contract/fixtures/BSODdet/test_BSODdet_bgRunnerWatch.py`](test--contract/fixtures/BSODdet/test_BSODdet_bgRunnerWatch.py). They drive the
helper `BgRunnerWatch` with a fake `WatchByRunner()` that blocks until the test releases it, and synthetic paths under `tmp_path`. They check that
nothing starts before `Start()`, that it returns while the call runs, the per-call armed observation window and the refusal of invalid ones, the
exact result or exception, that it has no readiness or stop method, single use and one call per process at a time, and the join at the `with` block
exit, which raises, or notes and logs, an exception of the call that no `Wait()` retrieved.

The `fxtKrkn` setup contracts are in [`test--contract/test_Krkn_setup.py`](test--contract/test_Krkn_setup.py). They run `setup--fxt--Krkn.sh` on a
synthetic archive served by an inert local `curl` stand-in, with inert `pip` and `envsubst` stand-ins and no network, and need `bash`, GNU `tar`, `gzip`
and GNU coreutils. They check the archive URL and the reuse of existing trees, and run no Krkn code.

Use `pytest--contract.ini` to select them explicitly.
```bash
python -m pytest -c pytest--contract.ini
```


### Live Test Suites

Put live CUT scenarios under `test--suites/` (examples are in `test--suites/ts--example/`). The root [`conftest.py`](conftest.py) registers the
[Fixtures](#choose-a-fixture). Use indirect parametrization for configuration and normal assertions for outcomes.

Markers in the `ts--example/`:
  - `vm`: A [Direct VM example](test--suites/ts--example/test_VM.py) creates a VM and asserts a guest PowerShell response.
  - `vm__br`: The [benchmark-runner examples](test--suites/ts--example/test_BenchmarkRunner.py) include two VM Ready checks and a skipped legacy guest SSH /
    file-transfer test.
  - `krkn`: A [KrknHub `pod-scenario` example](test--suites/ts--example/test_Krkn.py) kills a Pod in a Deployment and asserts a new one is respawned
    automatically.
  - `odf`: [ODF examples](test--suites/ts--example/test_ODF.py) check Ceph `HEALTH_OK` and the discovered MDS roles, Pods, and Nodes, with read-only queries.

Markers in the `ts--ODF/`:
  - `odf__mds`: [ODF MDS resiliency tests](test--suites/ts--ODF/test_MDSResiliency.py) stop the kubelet on the standby-replay MDS Node, check the replacement MDS
    for a File Descriptor leak and `EMFILE`, then check that a CephFS failover completes. A run takes about one hour.

Markers in `ts--bsod/`:
  - `bsod` / `diskstressbsod`: The [DiskSpd BSOD stress example](test--suites/ts--bsod/test_diskstressbsod.py) drives a Windows guest VM through DiskSpd I/O
    stress and a reboot cycle, alongside a concurrent Ceph `rbd bench` workload, to check for guest crashes (BSOD).
  - `bsod__runner`: The [opt-in runner watch](test--suites/ts--bsod/test_BSODdetRunner.py) watches one authorized disposable VM passively through the BSOD
    Detector pipeline runner, which also changes the VM crash policy. It runs only when `-m bsod__runner` is the whole mark expression, the VM is named
    twice and the evidence directory is given; see [the guide](docs/guide--BSODdet.md#opt-in-runner-watch).

The `ts--bsod/` helper [`BgRunnerWatch.py`](test--suites/ts--bsod/BgRunnerWatch.py) is not a test: it makes one `WatchByRunner()` call in the background,
so a test can run its own workload during the watch. Its armed observation window bounds only the observation, not the call, the helper has no
on-demand stop (it never stops the call early), and it does not tell when the watcher arms; see the guide's
[Background Runner Watch](docs/guide--BSODdet.md#background-runner-watch).

Markers in the `ts--CNV/`:
  - `cnv__cdi`: [CDI clone resiliency tests](test--suites/ts--CNV/test_CDIcloneResiliency.py) clone a PVC with all-default DataVolume settings, and across
    Namespaces with a mid-clone source-project deletion. Both tests record the observed clone outcome into the JUnit report and pass either way: only a broken
    setup fails. A run takes about 35 minutes.

Inspect live-suite selection without executing fixture setup:
```bash
python -m pytest -c pytest.ini test--suites/ --collect-only
python -m pytest -c pytest.ini test--suites/ -m vm --collect-only
python -m pytest -c pytest.ini test--suites/ -m vm__br --collect-only
python -m pytest -c pytest.ini test--suites/ -m krkn --collect-only
python -m pytest -c pytest.ini test--suites/ -m odf --collect-only
python -m pytest -c pytest.ini test--suites/ -m odf__mds --collect-only
python -m pytest -c pytest.ini test--suites/ -m bsod --collect-only
python -m pytest -c pytest.ini test--suites/ -m bsod__runner --collect-only
```

Only remove `--collect-only` on an authorized, disposable CUT after reviewing the selected tests' creation, disruption, guest-access, and cleanup requirements.

For `fxtBSODdet`, the collect-only commands above only list the selected tests, and the [offline contract tests](#offline-contract-tests) run the disabled
installer on a synthetic archive and check the `WatchByRunner()` refusals, the gate of the `bsod__runner` live test and the handling of synthetic evidence,
all with stand-ins (see the guide's [Offline Test Flow](docs/guide--BSODdet.md#offline-test-flow)): none of them runs a detector process or captures
anything. A real capture through `Watch()` or `WatchByRunner()` has not been verified on a live VM yet. Both inject nothing, yet a started watch can change
the CUT and the VM without any crash: the preflight runs first, and `WatchByRunner()` also changes the VM crash policy (see the guide's
[Results, Side Effects and Artifacts](docs/guide--BSODdet.md#results-side-effects-and-artifacts)). They capture evidence only after a naturally occurring
crash, or suspected crash, during the watch, e.g. under the test's own workload: nothing in the fixture causes one.


#### Choose a Fixture

Use these Fixtures to provision VMs, communicate with their guests, inject chaos into a Cluster Under Test (CUT), and detect guest crashes.

| Fixture       | Purpose                                                                                       | Lifetime      |
|---------------|-----------------------------------------------------------------------------------------------|---------------|
| `fxtVM`       | Create VMs from a supplied or bundled YAML/Jinja template, with guest communication support.  | Per module    |
| `fxtVMbyBR`   | Deploy VM workloads at scale through benchmark-runner's separate worker process.              | Per module    |
| `fxtKrkn`     | Inject chaos into the CUT by running a Krkn Hub scenario.                                     | Per test      |
| `fxtODF`      | Access back-end storage via ODF.                                                              | Per test      |
| `fxtBSODdet`  | Detect a suspected Windows BSOD on a VM and collect its evidence (diagnostic only).           | Per test      |

Both VM Fixtures return `vmList` and `vmCreate(...)` for additional batches. Setup waits for provisioning and, by default, VM startup/Ready; it is not a
fire-and-forget background API. `vm.ssh` connects lazily when first used and supports guest commands, PowerShell, and file transfer. Ready does not prove guest
communication or authorization.

The `fxtVM` can create multiple VMs, but prefer `benchmark-runner` for scale-oriented workloads rather than the direct fixture's sequential VM operations. This
is usage guidance, not a measured performance guarantee.
