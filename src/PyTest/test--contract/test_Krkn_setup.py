'''
Setup contract tests for the `fxtKrkn` Fixture, not isolated Python units.

These tests run the real `setup--fxt--Krkn.sh` with inert local `curl`, `pip`
and `envsubst` stand-ins: `curl` records its arguments and serves a synthetic
archive, `pip` only records its arguments, and `envsubst` is never run (only
its presence is checked). No network, cluster or Krkn code is used.
'''
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
from types import SimpleNamespace

import pytest


PYTEST_ROOT = Path(__file__).parents[1]
SETUP_SCR = PYTEST_ROOT / 'setup--fxt--Krkn.sh'
ENV_PFX = 'IENG_PYTEST____FXT__KRKN'
DEF__GIT_URL_NS = 'https://github.com/krkn-chaos'
# The only host tools on the setup PATH, besides the stand-ins.
SETUP_TOOLS = ('cat', 'gzip', 'mkdir', 'mktemp', 'mv', 'rm', 'tar')
INERT_CONTENT = b'# Inert stand-in: never run.\n'


def MakeArchive(archive: Path) -> None:
    '''Write a GitHub-like `.tar.gz` of an inert tree with requirements.'''
    with tarfile.open(archive, 'w:gz') as tarFile:
        info = tarfile.TarInfo('synthetic-archive')
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tarFile.addfile(info)
        for name in ('marker', 'requirements.txt'):
            info = tarfile.TarInfo(f'synthetic-archive/{name}')
            info.size = len(INERT_CONTENT)
            info.mode = 0o644
            tarFile.addfile(info, io.BytesIO(INERT_CONTENT))


@pytest.fixture(name='setupRun')
def SetupRun(tmp_path: Path) -> SimpleNamespace:
    '''
    Provide `Run(mode, **srcEnv)`: the setup on a synthetic archive.

    The setup gets a minimal environment whose PATH holds only links to
    `SETUP_TOOLS` and the stand-ins, so the real `curl` and `pip` cannot be
    reached. Each stand-in call appends one line (its arguments) to its log.
    '''
    toolDir = tmp_path / 'bin'
    toolDir.mkdir()
    for tool in ('bash', *SETUP_TOOLS):
        if shutil.which(tool) is None:
            pytest.skip(f'The host tool `{tool}` is not installed.')
    for tool in SETUP_TOOLS:
        (toolDir / tool).symlink_to(shutil.which(tool))
    archive = tmp_path / 'archive.tar.gz'
    MakeArchive(archive)
    logs = SimpleNamespace(curl=tmp_path / 'curl.log', pip=tmp_path / 'pip.log')
    stubs = {
        'curl': (
            f'printf \'%s\\n\' "$*" 1>> {shlex.quote(str(logs.curl))}\n'
            f'exec cat -- {shlex.quote(str(archive))}\n'
        ),
        'pip': f'printf \'%s\\n\' "$*" 1>> {shlex.quote(str(logs.pip))}\n',
        'envsubst': 'exit 1\n',
    }
    for (name, body) in stubs.items():
        stub = toolDir / name
        stub.write_text(f'#!/bin/bash\n{body}')
        stub.chmod(0o755)
        if not os.access(stub, os.X_OK):
            pytest.skip('The `tmp_path` cannot run the stand-ins.')
    instPaths = SimpleNamespace(
        krkn=tmp_path / 'vendor/krkn', krknHub=tmp_path / 'vendor/krknHub',
    )
    env = {
        'PATH': str(toolDir),
        'HOME': str(tmp_path),
        'LC_ALL': 'C',
        f'{ENV_PFX}____DEF_FXT_CFG__ROOTPATH_KRKN': str(instPaths.krkn),
        f'{ENV_PFX}____DEF_FXT_CFG__ROOTPATH_KRKNHUB': str(instPaths.krknHub),
    }

    def Run(mode: str, **srcEnv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [shutil.which('bash'), str(SETUP_SCR), mode],
            env={**env, **srcEnv},
            capture_output=True, text=True, timeout=60, check=False,
        )

    def LogLines(log: Path) -> list[str]:
        return sorted(log.read_text().splitlines()) if log.exists() else []

    return SimpleNamespace(
        Run=Run, LogLines=LogLines, logs=logs, instPaths=instPaths,
    )


@pytest.mark.parametrize(('gitRef', 'urlRef'), [
    pytest.param('fix/#1#2', 'fix/%231%232', id='hash'),
    # `curl` would expand the braces as a URL glob into two other refs.
    pytest.param('feature{one,two}', 'feature%7Bone,two%7D', id='braces'),
    pytest.param(
        'fix/{1}{2}#3', 'fix/%7B1%7D%7B2%7D%233', id='slashBracesHash',
    ),
])
def test_SetupFxtKrkn_PercentEncodesHashAndBracesOnlyInArchiveURL(
    setupRun: SimpleNamespace,
    gitRef: str,
    urlRef: str,
) -> None:
    proc = setupRun.Run('-1', **{
        f'{ENV_PFX}__SETUP__GIT_URL_NS__KRKN': 'https://example.invalid/fork',
        f'{ENV_PFX}__SETUP__GIT_REF__KRKN': gitRef,
    })
    assert (proc.returncode == 0), proc.stderr
    assert (setupRun.LogLines(setupRun.logs.curl) == sorted([
        f'-fsSL {DEF__GIT_URL_NS}/krkn-hub/archive/main.tar.gz',
        f'-fsSL https://example.invalid/fork/krkn/archive/{urlRef}.tar.gz',
    ]))
    for instPath in vars(setupRun.instPaths).values():
        assert (instPath / 'marker').is_file()


@pytest.mark.parametrize(('mode', 'replaced', 'pipFromKept'), [
    pytest.param('-1', False, False, id='skip'),
    pytest.param('0', False, True, id='keepWithDependencies'),
    pytest.param('1', True, False, id='cleanInstall'),
])
def test_SetupFxtKrkn_ReusesExistingTreesWhateverTheirSource(
    setupRun: SimpleNamespace,
    mode: str,
    replaced: bool,
    pipFromKept: bool,
) -> None:
    instPaths = vars(setupRun.instPaths).values()
    for instPath in instPaths:
        instPath.mkdir(parents=True)
        (instPath / 'existing').write_bytes(INERT_CONTENT)
        (instPath / 'requirements.txt').write_bytes(INERT_CONTENT)
    # The configured sources differ from the unknown ones of the existing trees.
    trustedNS = 'https://example.invalid/trusted'
    proc = setupRun.Run(mode, **{
        f'{ENV_PFX}__SETUP__GIT_URL_NS__KRKN': trustedNS,
        f'{ENV_PFX}__SETUP__GIT_URL_NS__KRKNHUB': trustedNS,
    })
    assert (proc.returncode == 0), proc.stderr
    assert (setupRun.LogLines(setupRun.logs.curl) == (sorted([
        f'-fsSL {trustedNS}/krkn-hub/archive/main.tar.gz',
        f'-fsSL {trustedNS}/krkn/archive/main.tar.gz',
    ]) if replaced else []))
    # Mode `0` installs the dependencies of the kept, not the configured, tree.
    assert (setupRun.LogLines(setupRun.logs.pip) == (sorted(
        f'install -U -r {instPath}/requirements.txt' for instPath in instPaths
    ) if (replaced or pipFromKept) else []))
    for instPath in instPaths:
        assert ((instPath / 'existing').exists() != replaced)
        assert ((instPath / 'marker').exists() == replaced)
