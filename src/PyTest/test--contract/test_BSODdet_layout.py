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
import signal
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
# A complete synthetic detector tree.
VALID_MEMBERS = {BSODdet._BD__WATCH_SCR: 0o755, 'README.md': 0o644}
# The installer renames with `mv -T -- <src> <dst>` and removes its temp. dir.
#   with `rm -rf -- <tmpDir>`. A stand-in of such a tool runs the action of
#   the first `{pattern: action}` case matching its subject below, and the
#   real tool otherwise. The new tree is staged as `new`, the existing one
#   renamed aside as `old`.
STUB_SUBJECTS = {'mv': '${3##*/}:${4##*/}', 'rm': '${3##*/}'}
MV_STUB_FAILS = {
    'renameAside': {'*:old': 'exit 1'},
    'publish': {'new:*': 'exit 1'},
}
# Terminate the installer sub-shell (the stand-in parent), then succeed, so
#   that only the signal can stop the install.
INTERRUPT = 'kill -TERM "${PPID}"; exit 0'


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
    Provide `Run(members, stubs)`: the installer (mode `1`) on a synthetic
    archive.

    The installer gets a minimal environment whose PATH holds only links to
    `INSTALLER_TOOLS` and the `curl` stand-in, so the real `curl` cannot be
    reached: when the stand-in cannot run, the install fails offline. With
    `stubs` (`{tool: {pattern: action}}`, see `STUB_SUBJECTS`), stand-ins
    replace the links of those tools.
    '''
    toolDir = tmp_path / 'bin'
    toolDir.mkdir()
    for tool in ('bash', *INSTALLER_TOOLS):
        if shutil.which(tool) is None:
            pytest.skip(f'The host tool `{tool}` is not installed.')
    realTools = {tool: shutil.which(tool) for tool in INSTALLER_TOOLS}
    for (tool, realTool) in realTools.items():
        (toolDir / tool).symlink_to(realTool)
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

    def Run(
        members: dict[str, int],
        stubs: dict[str, dict[str, str]] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        MakeArchive(archive, members)
        for (tool, cases) in (stubs or {}).items():
            stub = toolDir / tool
            stub.unlink()
            stub.write_text('\n'.join([
                '#!/bin/bash',
                f'case "{STUB_SUBJECTS[tool]}" in',
                *(
                    f'  ({pattern}) {action};;'
                    for (pattern, action) in cases.items()
                ),
                'esac',
                f'exec {shlex.quote(realTools[tool])} "$@"',
                '',
            ]))
            stub.chmod(0o755)
        return subprocess.run(
            [shutil.which('bash'), str(SetupScr()), '1'],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    return SimpleNamespace(
        Run=Run, instPath=instPath, curlArgs=curlArgs, tmpPath=tmp_path,
    )


def LastTracedCmd(stderr: str) -> str:
    '''The last command the installer traced, before its EXIT trap (`++`).'''
    return [line for line in stderr.splitlines() if line.startswith('+ ')][-1]


def EntryNames(dirPath: Path) -> list[str]:
    '''Sorted entry names of a dir.'''
    return sorted(path.name for path in dirPath.iterdir())


def SeedExisting(instPath: Path) -> None:
    '''Create an existing install that holds only an `existing` file.'''
    instPath.mkdir(parents=True)
    (instPath / 'existing').write_bytes(INERT_CONTENT)


def ReadOnlyDirBlocksRemoval(tmpPath: Path) -> bool:
    '''Whether a file in a read-only dir. cannot be removed, e.g. not root.'''
    probeDir = tmpPath / 'probe'
    probeDir.mkdir()
    (probeDir / 'file').write_bytes(INERT_CONTENT)
    probeDir.chmod(0o555)
    try:
        (probeDir / 'file').unlink()
    except PermissionError:
        return True
    finally:
        probeDir.chmod(0o755)
    return False


@pytest.mark.parametrize('hasExisting', [
    pytest.param(False, id='fresh'),
    pytest.param(True, id='replacesExisting'),
])
def test_SetupFxtBSODdet_InstallsTreeWithFixtureWatcher(
    setupRun: SimpleNamespace,
    hasExisting: bool,
) -> None:
    instPath = setupRun.instPath
    if hasExisting: SeedExisting(instPath)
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
    assert not (instPath / 'existing').exists()
    # The install dir. mode is unchanged by the staging in `new/`.
    assert ((instPath.stat().st_mode & 0o777) == 0o700)
    assert (EntryNames(instPath.parent) == ['bsodDet'])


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
    SeedExisting(instPath)
    # Were the existing install renamed aside before the layout check, the
    #   install would stop at that `mv` instead.
    proc = setupRun.Run(members, {'mv': MV_STUB_FAILS['renameAside']})
    assert (proc.returncode != 0)
    # The layout check of the fixture watcher is what stopped the install.
    assert re.fullmatch(
        rf"\+ '\[' {failedTest} {re.escape(str(instPath))}\.tmp\.[^/]+/new/"
        rf"{re.escape(BSODdet._BD__WATCH_SCR)} '\]'",
        LastTracedCmd(proc.stderr),
    ), proc.stderr
    assert (EntryNames(instPath) == ['existing'])
    assert (EntryNames(instPath.parent) == ['bsodDet'])


@pytest.mark.parametrize(('stubs', 'returnCode'), [
    pytest.param({'mv': MV_STUB_FAILS['renameAside']}, 1, id='renameAside'),
    pytest.param({'mv': MV_STUB_FAILS['publish']}, 1, id='publish'),
    pytest.param(
        {'mv': {'new:*': INTERRUPT}}, (128 + signal.SIGTERM), id='interrupt',
    ),
])
def test_SetupFxtBSODdet_KeepsExistingInstallWhenNewIsNotPutInPlace(
    setupRun: SimpleNamespace,
    stubs: dict[str, dict[str, str]],
    returnCode: int,
) -> None:
    instPath = setupRun.instPath
    SeedExisting(instPath)
    proc = setupRun.Run(VALID_MEMBERS, stubs)
    assert (proc.returncode == returnCode), proc.stderr
    # Kept, or renamed back by the EXIT trap, then the temp. dir. is removed.
    assert (EntryNames(instPath) == ['existing'])
    assert (EntryNames(instPath.parent) == ['bsodDet'])


def test_SetupFxtBSODdet_RenamesSymlinkedInstallBackWhenNewIsNotPutInPlace(
    setupRun: SimpleNamespace,
) -> None:
    instPath = setupRun.instPath
    target = instPath.parent / 'elsewhere'
    SeedExisting(target)
    # A rel. symbolic link dangles once renamed into the temp. dir.
    instPath.symlink_to('elsewhere')
    proc = setupRun.Run(VALID_MEMBERS, {'mv': MV_STUB_FAILS['publish']})
    assert (proc.returncode != 0), proc.stderr
    assert (os.readlink(instPath) == 'elsewhere')
    assert (EntryNames(target) == ['existing'])
    assert (EntryNames(instPath.parent) == ['bsodDet', 'elsewhere'])


def test_SetupFxtBSODdet_KeepsTempDirWhenExistingCannotBeRenamedBack(
    setupRun: SimpleNamespace,
) -> None:
    instPath = setupRun.instPath
    SeedExisting(instPath)
    proc = setupRun.Run(VALID_MEMBERS, {
        'mv': {'new:*': 'exit 1', 'old:*': 'exit 1'},
    })
    assert (proc.returncode != 0), proc.stderr
    assert not instPath.exists()
    [tmpDir] = instPath.parent.iterdir()
    assert tmpDir.name.startswith('bsodDet.tmp.')
    assert (EntryNames(tmpDir / 'old') == ['existing'])


def test_SetupFxtBSODdet_KeepsNewInstallWhenInterruptedBeforeCleanup(
    setupRun: SimpleNamespace,
) -> None:
    instPath = setupRun.instPath
    SeedExisting(instPath)
    # Only the first removal of the temp. dir. (after the new install is in
    #   place) is interrupted; the EXIT trap then removes it for real.
    flag = shlex.quote(str(setupRun.tmpPath / 'rm.interrupted'))
    proc = setupRun.Run(VALID_MEMBERS, {'rm': {
        'bsodDet.tmp.*': f'[ -e {flag} ] || {{ : 1> {flag}; {INTERRUPT}; }}',
    }})
    assert (proc.returncode == (128 + signal.SIGTERM)), proc.stderr
    assert os.access(instPath / BSODdet._BD__WATCH_SCR, os.X_OK)
    assert not (instPath / 'existing').exists()
    assert (EntryNames(instPath.parent) == ['bsodDet'])


def test_SetupFxtBSODdet_KeepsNewInstallWhenExistingCannotBeRemoved(
    setupRun: SimpleNamespace,
) -> None:
    if not ReadOnlyDirBlocksRemoval(setupRun.tmpPath):
        pytest.skip('A read-only dir. does not prevent removals here.')
    instPath = setupRun.instPath
    (instPath / 'locked').mkdir(parents=True)
    (instPath / 'locked/existing').write_bytes(INERT_CONTENT)
    (instPath / 'existing').write_bytes(INERT_CONTENT)
    # `rm -rf` cannot remove `locked/existing`, so it stops part way through.
    (instPath / 'locked').chmod(0o555)
    try:
        proc = setupRun.Run(VALID_MEMBERS)
        assert (proc.returncode != 0), proc.stderr
        assert os.access(instPath / BSODdet._BD__WATCH_SCR, os.X_OK)
        assert not (instPath / 'existing').exists()
        [tmpDir] = [
            path for path in instPath.parent.iterdir()
            if (path != instPath)
        ]
        assert tmpDir.name.startswith('bsodDet.tmp.')
        assert (tmpDir / 'old/locked/existing').is_file()
    finally:
        for path in instPath.parent.glob('*/**/locked'):
            path.chmod(0o755)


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
