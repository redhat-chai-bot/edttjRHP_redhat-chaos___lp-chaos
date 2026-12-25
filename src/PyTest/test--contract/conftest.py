'''Shared fixtures of the offline contract tests.'''
import os
import subprocess
from typing import Any, NoReturn

import pytest


# The process start functions `processGuard` refuses. The other `os.exec*`
#   and `os.spawn*` functions use these.
GUARDED = (
    (subprocess, 'Popen'), (os, 'system'), (os, 'posix_spawn'),
    (os, 'posix_spawnp'), (os, 'fork'), (os, 'forkpty'), (os, 'execv'),
    (os, 'execve'),
)


def RefuseProcess(*args: Any, **kwargs: Any) -> NoReturn:
    '''Fail the test on a process start that bypasses its stand-in.'''
    pytest.fail('A real process start was attempted.')


@pytest.fixture(name='processGuard')
def ProcessGuard(monkeypatch: pytest.MonkeyPatch) -> None:
    '''
    Refuse the process start functions of `subprocess` and `os` (`GUARDED`)
    for the test. This catches an accidental start; it is not a sandbox.
    '''
    for (module, name) in GUARDED:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, RefuseProcess)
