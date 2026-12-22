'''
Layout contract tests for the `fxtBSODdet` Fixture, not isolated Python units.

These tests read the real Fixture, installer and guide, and run the installer
with an inert local `curl` stand-in that serves a synthetic archive. No
network, cluster or VM is used, and no BSOD Detector file is vendored.
'''
from collections.abc import Callable
import io
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from fixtures import BSODdet


PYTEST_ROOT = Path(__file__).parents[1]
GUIDE = PYTEST_ROOT / 'docs/guide--BSODdet.md'
# The installer, disabled (`.sh.0`) until it is renamed to be enabled.
SETUP_SCR_NAMES = ('setup--fxt--BSODdet.sh.0', 'setup--fxt--BSODdet.sh')
SRC_URL = (
    'https://github.com/RedHatQE/OpenShift-LP-QE--Tools/archive/refs/heads/'
    'main.tar.gz'
)
# GitHub prefixes each archive member with `<gitRepo>-<gitRef>`.
ARCHIVE_SUB_TREE = 'OpenShift-LP-QE--Tools-main/apps/bsod-detector'
# The only host tools on the installer PATH, besides the `curl` stand-in.
INSTALLER_TOOLS = ('cat', 'gzip', 'mkdir', 'mktemp', 'mv', 'rm', 'tar')
# Names retired from the BSOD Detector tree that no active file may refer to.
RETIRED_NAMES = ('watch-crash.sh', 'guest-agent.py')
INERT_CONTENT = b'# Inert stand-in: never run.\n'


def SetupScr() -> Path:
    '''The one installer that exists, by name.'''
    found = [
        PYTEST_ROOT / name for name in SETUP_SCR_NAMES
        if (PYTEST_ROOT / name).is_file()
    ]
    assert (len(found) == 1), f'Expected one of {SETUP_SCR_NAMES}: {found}'
    return found[0]


def MakeArchive(archive: Path, members: dict[str, int]) -> None:
    '''Write a GitHub-like `.tar.gz` of inert `{relPath: mode}` members.'''
    names = [f'{ARCHIVE_SUB_TREE}/{relPath}' for relPath in members]
    dirs = {
        '/'.join(name.split('/')[:depth])
        for name in names
        for depth in range(1, name.count('/') + 1)
    }
    with tarfile.open(archive, 'w:gz') as tarFile:
        for name in sorted(dirs):
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            tarFile.addfile(info)
        for (name, mode) in zip(names, members.values()):
            info = tarfile.TarInfo(name)
            info.size = len(INERT_CONTENT)
            info.mode = mode
            tarFile.addfile(info, io.BytesIO(INERT_CONTENT))


@pytest.fixture(name='setupRun')
def SetupRun(tmp_path: Path) -> SimpleNamespace:
    '''
    Provide `Run(members)`: the installer (mode `1`) on a synthetic archive.

    The installer gets a minimal environment whose PATH holds only links to
    `INSTALLER_TOOLS` and the `curl` stand-in, so the real `curl` cannot be
    reached: when the stand-in cannot run, the install fails offline.
    '''
    toolDir = tmp_path / 'bin'
    toolDir.mkdir()
    for tool in ('bash', *INSTALLER_TOOLS):
        if shutil.which(tool) is None:
            pytest.skip(f'The host tool `{tool}` is not installed.')
    for tool in INSTALLER_TOOLS:
        (toolDir / tool).symlink_to(shutil.which(tool))
    archive = tmp_path / 'archive.tar.gz'
    curlArgs = tmp_path / 'curl.args'
    curlStub = toolDir / 'curl'
    curlStub.write_text(
        '#!/bin/bash\n'
        f"printf '%s\\n' \"$@\" 1> {shlex.quote(str(curlArgs))}\n"
        f'exec cat -- {shlex.quote(str(archive))}\n'
    )
    curlStub.chmod(0o755)
    if not os.access(curlStub, os.X_OK):
        pytest.skip('The `tmp_path` cannot run the `curl` stand-in.')
    instPath = tmp_path / 'vendor/bsodDet'
    env = {
        'PATH': str(toolDir),
        'HOME': str(tmp_path),
        'LC_ALL': 'C',
        'IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET': (
            str(instPath)
        ),
    }

    def Run(members: dict[str, int]) -> subprocess.CompletedProcess[str]:
        MakeArchive(archive, members)
        return subprocess.run(
            [shutil.which('bash'), str(SetupScr()), '1'],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    return SimpleNamespace(Run=Run, instPath=instPath, curlArgs=curlArgs)


def LastTracedCmd(stderr: str) -> str:
    '''The last command the installer traced, before its EXIT trap (`++`).'''
    return [line for line in stderr.splitlines() if line.startswith('+ ')][-1]


def test_SetupFxtBSODdet_InstallsTreeWithFixtureWatcher(
    setupRun: SimpleNamespace,
) -> None:
    instPath = setupRun.instPath
    proc = setupRun.Run({
        BSODdet._BD__WATCH_SCR: 0o755,
        'src/scripts/bsod-pipeline/bsod-runner.sh': 0o755,
        'src/scripts/crash-injector/README.md': 0o644,
        'README.md': 0o644,
    })
    assert (proc.returncode == 0), proc.stderr
    assert (setupRun.curlArgs.read_text().splitlines() == ['-fsSL', SRC_URL])
    watchScr = instPath / BSODdet._BD__WATCH_SCR
    assert watchScr.is_file()
    assert os.access(watchScr, os.X_OK)
    assert (instPath / 'src/scripts/bsod-pipeline/bsod-runner.sh').is_file()
    assert not (instPath / 'src/scripts/crash-injector').exists()
    assert (
        sorted(path.name for path in instPath.parent.iterdir()) == ['bsodDet']
    )


@pytest.mark.parametrize(('members', 'failedTest'), [
    pytest.param(
        {'src/scripts/host/watch-crash.sh': 0o755, 'README.md': 0o644},
        '-f',
        id='retiredWatcherOnly',
    ),
    pytest.param(
        {'src/scripts/bsod-pipeline/bsod-runner.sh': 0o755},
        '-f',
        id='runnerOnly',
    ),
    pytest.param(
        {f'{BSODdet._BD__WATCH_SCR}/README.md': 0o644},
        '-f',
        id='watcherIsDirectory',
    ),
    pytest.param(
        {BSODdet._BD__WATCH_SCR: 0o644}, '-x', id='watcherNotExecutable',
    ),
])
def test_SetupFxtBSODdet_KeepsExistingInstallWithoutFixtureWatcher(
    setupRun: SimpleNamespace,
    members: dict[str, int],
    failedTest: str,
) -> None:
    instPath = setupRun.instPath
    instPath.mkdir(parents=True)
    (instPath / 'existing').write_bytes(INERT_CONTENT)
    proc = setupRun.Run(members)
    assert (proc.returncode != 0)
    # The layout check of the fixture watcher is what stopped the install.
    assert re.fullmatch(
        rf"\+ '\[' {failedTest} {re.escape(str(instPath))}\.tmp\.[^/]+/"
        rf"{re.escape(BSODdet._BD__WATCH_SCR)} '\]'",
        LastTracedCmd(proc.stderr),
    ), proc.stderr
    assert (sorted(path.name for path in instPath.iterdir()) == ['existing'])
    assert (
        sorted(path.name for path in instPath.parent.iterdir()) == ['bsodDet']
    )


def test_GuideBSODdet_NamesFixtureWatcher() -> None:
    assert (
        f'`{BSODdet._BD__WATCH_SCR}`' in GUIDE.read_text(encoding='utf-8')
    )


@pytest.mark.parametrize('getPath', [
    pytest.param(lambda: Path(BSODdet.__file__), id='fixture'),
    pytest.param(SetupScr, id='installer'),
    pytest.param(lambda: GUIDE, id='guide'),
])
def test_BSODdet_NamesNoRetiredDetectorPath(
    getPath: Callable[[], Path],
) -> None:
    text = getPath().read_text(encoding='utf-8')
    assert ([name for name in RETIRED_NAMES if name in text] == [])
