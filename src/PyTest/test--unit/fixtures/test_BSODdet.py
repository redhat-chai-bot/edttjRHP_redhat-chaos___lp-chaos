import copy
import dataclasses
from datetime import timezone
import importlib
import json
import os
from pathlib import Path, PurePosixPath
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

import fixtures
import fixtures.BSODdet as MUT


# Capture the real import-time object before `TestBoundaries` replaces it.
SOURCE_DEFAULT_CONFIG = MUT._DEF__FXT_CFG
runID = '20261201T020304Z--01234567'
watchScr = '/synthetic/bsodDet/src/scripts/host/bsod-watcher.sh'
runnerScr = '/synthetic/bsodDet/src/scripts/bsod-pipeline/bsod-runner.sh'
runnerRunID = '20261201T020304Z-watch-4242-17'
approvedServer = 'https://api.synthetic.example:6443'
pinDir = '/synthetic/pin-dir'
pinPath = f'{pinDir}/kubeconfig'
# Every text the Fixture requires of the installed runner, and nothing else.
runnerText = '\n'.join(MUT._BD__RUNNER_CONTRACT)


class PathMocks:
    '''Create lexical path values whose filesystem operations are mocks.'''

    def __init__(self) -> None:
        self.values = {}
        self.factory = mock.Mock(side_effect=self.Make)

    def Make(self, value: object) -> mock.MagicMock:
        pathValue = PurePosixPath(str(value))
        if (pathValue in self.values): return self.values[pathValue]
        path = mock.MagicMock(name=f'Path({pathValue})')
        self.values[pathValue] = path
        path.__str__.return_value = str(pathValue)
        path.read_text.side_effect = FileNotFoundError(str(pathValue))
        path.absolute.return_value = path
        path.resolve.return_value = path
        path.__truediv__.side_effect = lambda child: self.Make(
            (pathValue / PurePosixPath(str(child)))
        )
        return path

    def ResolveAs(self, source: object, resolved: object) -> None:
        self.Make(source).resolve.return_value = self.Make(resolved)


class FormattedTime:
    '''Forward the format request to a canned result without formatting.'''

    def __init__(self, formatter: mock.Mock) -> None:
        self.formatter = formatter

    def __format__(self, formatSpec: str) -> str:
        return self.formatter(formatSpec)


def MakeNamedDict(*args: object, **kwargs: object) -> SimpleNamespace:
    '''Make a shallow namespace token; do not merge or recurse.'''
    if args: return SimpleNamespace(payload=args[0])
    return SimpleNamespace(**kwargs)


def LoadDefaultConfig(paths: PathMocks, getenv: mock.Mock) -> SimpleNamespace:
    '''Import a fresh fixture module with isolated default config bindings.'''
    shared = mock.MagicMock(name='LPQE__DEF__FXT_CFG')
    shared.__or__.side_effect = lambda other: other
    with mock.patch.dict(sys.modules, {
        'os': SimpleNamespace(getenv=getenv),
        'pathlib': SimpleNamespace(Path=paths.factory),
        'fixtures.libs.CommonModel': SimpleNamespace(
            LPQE__DEF__FXT_CFG=shared,
        ),
        'libs.CustomTypes': SimpleNamespace(NamedDict=MakeNamedDict),
    }):
        sys.modules.pop(MUT.__name__)
        with mock.patch.object(fixtures, 'BSODdet'):
            return importlib.import_module(MUT.__name__)._DEF__FXT_CFG


@pytest.fixture(autouse=True, name='testBoundaries')
def TestBoundaries(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    paths = PathMocks()
    environ = {'PATH': '/synthetic/bin', 'HOME': '/synthetic/home'}
    formatNow = mock.Mock(return_value='20261201T020304Z')
    clock = mock.Mock()
    clock.now.return_value = FormattedTime(formatNow)
    uuid = mock.Mock(
        return_value=SimpleNamespace(hex='0123456789abcdef0123456789abcdef'),
    )
    summary = {'ok': False, 'runId': runID}
    loads = mock.Mock(return_value=summary)
    cmdRes = SimpleNamespace(exitStat=7, success=False)
    commandRun = mock.Mock(return_value=cmdRes)
    commandFactory = mock.Mock(return_value=SimpleNamespace(Run=commandRun))
    namedDict = mock.Mock(side_effect=MakeNamedDict)
    logs = mock.Mock()
    defaults = mock.MagicMock()
    monkeypatch.setattr(MUT, 'Path', paths.factory)
    monkeypatch.setattr(MUT, 'os', SimpleNamespace(environ=environ))
    monkeypatch.setattr(MUT, 'datetime', clock)
    monkeypatch.setattr(MUT, 'uuid4', uuid)
    monkeypatch.setattr(MUT, 'json', SimpleNamespace(loads=loads))
    monkeypatch.setattr(MUT, 'CmdExec', commandFactory)
    monkeypatch.setattr(MUT, 'NamedDict', namedDict)
    monkeypatch.setattr(MUT, 'logs', logs)
    monkeypatch.setattr(MUT, '_DEF__FXT_CFG', defaults)
    return SimpleNamespace(
        paths=paths, environ=environ, formatNow=formatNow, clock=clock,
        uuid=uuid, summary=summary, loads=loads, cmdRes=cmdRes,
        commandRun=commandRun, commandFactory=commandFactory,
        namedDict=namedDict, logs=logs, defaults=defaults,
    )


@pytest.fixture(name='watchContext')
def WatchContext(testBoundaries: SimpleNamespace) -> SimpleNamespace:
    paths = testBoundaries.paths
    paths.ResolveAs('/synthetic/bsodDet-raw', '/synthetic/bsodDet')
    # The watcher and `outDir` both use the resolved `artRoot`.
    paths.ResolveAs('/synthetic/evidence-raw', '/synthetic/evidence')
    outDir = paths.Make('/synthetic/evidence') / runID
    summaryFile = outDir / 'evidence-summary.json'
    summaryFile.read_text.side_effect = None
    summaryFile.read_text.return_value = 'canned-summary-text'
    detCfg = SimpleNamespace(
        artRoot='/synthetic/evidence-raw',
        watchOpts=[],
        bsodDetEnv={},
        timeout=SimpleNamespace(armed='3600'),
    )
    runConfig = SimpleNamespace(
        kCfg='/synthetic/kubeconfig',
        ns='synthetic-ns',
        fxtInf=SimpleNamespace(
            rootPath=SimpleNamespace(bsodDet='/synthetic/bsodDet-raw'),
            bsodDetCfg=detCfg,
        ),
    )
    config = mock.MagicMock()
    config.__or__.return_value = runConfig
    bsodDet = MUT.BSODdet(
        mock.sentinel.request,
        MUT.InstParsBSODdet(fxtCfgObj=config),
    )
    return SimpleNamespace(
        boundary=testBoundaries, outDir=outDir, summaryFile=summaryFile,
        detCfg=detCfg, runConfig=runConfig, config=config, bsodDet=bsodDet,
    )


def ExpectedCommand(
    *watchOpts: str,
    artRoot: str = '/synthetic/evidence',
) -> list[str]:
    return [
        watchScr,
        '--ns', 'synthetic-ns',
        '--vm', 'vm-one',
        '--out', artRoot,
        '--evidence-mount', artRoot,
        '--run-id', runID,
        *watchOpts,
    ]


def test__DEF__FXT_CFG_DefaultsToNoExtraWatcherOptionsOrEnvironment() -> None:
    detCfg = SOURCE_DEFAULT_CONFIG.fxtInf.bsodDetCfg
    assert (detCfg.watchOpts == [])
    assert (detCfg.bsodDetEnv == {})
    assert isinstance(detCfg.artRoot, Path)
    assert detCfg.artRoot.is_absolute()
    assert isinstance(SOURCE_DEFAULT_CONFIG.fxtInf.rootPath.bsodDet, Path)


def test__DEF__FXT_CFG_DefaultsArmedTimeoutFallbackOutsideBsodDetEnv() -> None:
    detCfg = SOURCE_DEFAULT_CONFIG.fxtInf.bsodDetCfg
    assert (detCfg.timeout == {'armed': MUT._BD__DEF__ARMED_TIMEOUT})
    assert (detCfg.timeout.armed == '3600')
    # In `bsodDetEnv`, it would override an inherited value.
    assert ('BSOD_DET__ARMED__TIMEOUT' not in detCfg.bsodDetEnv)


@pytest.mark.parametrize(('environ', 'rawRoot'), [
    pytest.param({}, '/tmp/persistent-bsod-evidence', id='default'),
    pytest.param(
        {'BSOD_DET__EVIDENCE__MOUNT': 'relative/art'},
        'relative/art',
        id='environment',
    ),
])
def test__DEF__FXT_CFG_ResolvesArtRootAtImport(
    testBoundaries: SimpleNamespace,
    environ: dict[str, str],
    rawRoot: str,
) -> None:
    paths = testBoundaries.paths
    paths.ResolveAs(rawRoot, '/synthetic/resolved-art')
    getenv = mock.Mock(
        side_effect=lambda name, default: environ.get(name, default),
    )
    detCfg = LoadDefaultConfig(paths, getenv).fxtInf.bsodDetCfg
    assert (getenv.call_count == 2)
    assert (getenv.call_args_list[1] == mock.call(
        'BSOD_DET__EVIDENCE__MOUNT', '/tmp/persistent-bsod-evidence',
    ))
    paths.Make(rawRoot).resolve.assert_called_once_with()
    assert (detCfg.artRoot is paths.Make('/synthetic/resolved-art'))
    assert (sys.modules[MUT.__name__] is MUT)
    assert (fixtures.BSODdet is MUT)


def test__BD__VALID__WATCH_OPTS_ListsManagedAndIntentionalOptions() -> None:
    assert (MUT._BD__VALID__WATCH_OPTS == (
        '--ns', '--vm', '--out', '--evidence-mount', '--run-id', '--metadata',
        '--intentional',
    ))


def test__BD__WATCH_SCR_NamesHostWatcherBelowInstallRoot() -> None:
    assert (MUT._BD__WATCH_SCR == 'src/scripts/host/bsod-watcher.sh')


def test__BD__DEF__ARMED_TIMEOUT_IsOneHourInSeconds() -> None:
    assert (MUT._BD__DEF__ARMED_TIMEOUT == '3600')


def test_Init_StoresRequestAndInstanceParameters() -> None:
    iPars = MUT.InstParsBSODdet(fxtCfgObj=mock.sentinel.fxtCfgObj)
    bsodDet = MUT.BSODdet(mock.sentinel.request, iPars)
    assert (bsodDet.request is mock.sentinel.request)
    assert (bsodDet.iPars is iPars)
    with pytest.raises(dataclasses.FrozenInstanceError):
        iPars.fxtCfgObj = object()


def test_Watch_RunsWatcherThenReturnsRunSummary(
    watchContext: SimpleNamespace,
) -> None:
    context = watchContext
    boundary = context.boundary

    def ReadSummary(**kwargs: object) -> str:
        # The summary is read only after the watcher exits.
        boundary.commandRun.assert_called_once()
        return 'canned-summary-text'

    context.summaryFile.read_text.side_effect = ReadSummary
    result = context.bsodDet.Watch('vm-one')
    assert (boundary.namedDict.call_args_list[0] == mock.call({}))
    context.config.__or__.assert_called_once_with(SimpleNamespace(payload={}))
    boundary.clock.now.assert_called_once_with(timezone.utc)
    boundary.formatNow.assert_called_once_with('%Y%m%dT%H%M%SZ')
    boundary.uuid.assert_called_once_with()
    boundary.commandFactory.assert_called_once_with()
    boundary.commandRun.assert_called_once_with(
        ExpectedCommand(),
        warnOnFail=False,
        spPars={'env': {
            'PATH': '/synthetic/bin',
            'HOME': '/synthetic/home',
            'BSOD_DET__ARMED__TIMEOUT': '3600',
            'KUBECONFIG': '/synthetic/kubeconfig',
            'BSOD_DET__NS': 'synthetic-ns',
        }},
    )
    boundary.logs.info.assert_called_once_with(
        'The BSOD Detector watcher exited (7), see '
        f'`/synthetic/evidence/{runID}`.'
    )
    context.summaryFile.read_text.assert_called_once_with(encoding='utf-8')
    boundary.loads.assert_called_once_with('canned-summary-text')
    assert (boundary.namedDict.call_args_list[-1] == mock.call(
        result=boundary.cmdRes,
        runID=runID,
        outDir=context.outDir,
        summary=boundary.summary,
        summaryErr=None,
    ))
    assert (result.result is boundary.cmdRes)
    assert (result.runID == runID)
    assert (result.outDir is context.outDir)
    assert (result.summary is boundary.summary)
    assert (result.summaryErr is None)
    boundary.logs.warning.assert_not_called()


def test_Watch_AppendsWatchOptsAndKeepsFixtureKubeconfigLast(
    watchContext: SimpleNamespace,
) -> None:
    context = watchContext
    boundary = context.boundary
    context.detCfg.watchOpts = ['--miss', '3', '--interval', '10']
    context.detCfg.bsodDetEnv = {
        'BSOD_DET__ARMED__TIMEOUT': '900',
        'PATH': '/override/bin',
        'KUBECONFIG': '/ignored/kubeconfig',
    }
    context.bsodDet.Watch('vm-one', ns='call-ns')
    context.config.__or__.assert_called_once_with(
        SimpleNamespace(payload={'ns': 'call-ns'}),
    )
    boundary.commandRun.assert_called_once_with(
        ExpectedCommand('--miss', '3', '--interval', '10'),
        warnOnFail=False,
        spPars={'env': {
            'PATH': '/override/bin',
            'HOME': '/synthetic/home',
            'BSOD_DET__ARMED__TIMEOUT': '900',
            'KUBECONFIG': '/synthetic/kubeconfig',
            'BSOD_DET__NS': 'synthetic-ns',
        }},
    )
    assert (boundary.environ == {
        'PATH': '/synthetic/bin', 'HOME': '/synthetic/home',
    })


@pytest.mark.parametrize(('inherited', 'configured', 'expected'), [
    pytest.param({}, {}, '7200', id='unset'),
    pytest.param({'BSOD_DET__ARMED__TIMEOUT': ''}, {}, '7200', id='empty'),
    pytest.param(
        {'BSOD_DET__ARMED__TIMEOUT': '1200'}, {}, '1200', id='inherited',
    ),
    pytest.param(
        {'BSOD_DET__ARMED__TIMEOUT': '1200'},
        {'BSOD_DET__ARMED__TIMEOUT': '900'},
        '900',
        id='configured',
    ),
    pytest.param(
        {'BSOD_DET__ARMED__TIMEOUT': '1200'},
        {'BSOD_DET__ARMED__TIMEOUT': ''},
        '7200',
        id='configuredEmpty',
    ),
])
def test_Watch_DefaultsUnsetOrEmptyArmedTimeout(
    watchContext: SimpleNamespace,
    inherited: dict[str, str],
    configured: dict[str, str],
    expected: str,
) -> None:
    context = watchContext
    boundary = context.boundary
    boundary.environ.update(inherited)
    environ = dict(boundary.environ)
    context.detCfg.bsodDetEnv = dict(configured)
    # Not the default, to show the fallback is read from `timeout.armed`.
    context.detCfg.timeout = SimpleNamespace(armed='7200')
    context.bsodDet.Watch('vm-one')
    env = boundary.commandRun.call_args.kwargs['spPars']['env']
    assert (env['BSOD_DET__ARMED__TIMEOUT'] == expected)
    assert (boundary.environ == environ)
    assert (context.detCfg.bsodDetEnv == configured)
    assert (context.detCfg.timeout == SimpleNamespace(armed='7200'))


def test_Watch_ResolvesOverriddenArtRootForWatcherAndOutDir(
    watchContext: SimpleNamespace,
) -> None:
    context = watchContext
    boundary = context.boundary
    paths = boundary.paths
    # The merged per-call `artRoot` (a rel. path) replaces the default one.
    context.detCfg.artRoot = 'relative/override'
    paths.ResolveAs('relative/override', '/synthetic/cwd/override')
    outDir = paths.Make('/synthetic/cwd/override') / runID
    summaryFile = outDir / 'evidence-summary.json'
    summaryFile.read_text.side_effect = None
    summaryFile.read_text.return_value = 'canned-summary-text'
    result = context.bsodDet.Watch('vm-one', fxtInf=mock.sentinel.fxtInf)
    context.config.__or__.assert_called_once_with(
        SimpleNamespace(payload={'fxtInf': mock.sentinel.fxtInf}),
    )
    paths.Make('relative/override').resolve.assert_called_once_with()
    boundary.commandRun.assert_called_once_with(
        ExpectedCommand(artRoot='/synthetic/cwd/override'),
        warnOnFail=False,
        spPars={'env': {
            'PATH': '/synthetic/bin',
            'HOME': '/synthetic/home',
            'BSOD_DET__ARMED__TIMEOUT': '3600',
            'KUBECONFIG': '/synthetic/kubeconfig',
            'BSOD_DET__NS': 'synthetic-ns',
        }},
    )
    boundary.logs.info.assert_called_once_with(
        'The BSOD Detector watcher exited (7), see '
        f'`/synthetic/cwd/override/{runID}`.'
    )
    summaryFile.read_text.assert_called_once_with(encoding='utf-8')
    context.summaryFile.read_text.assert_not_called()
    assert (result.outDir is outDir)
    assert (result.summary is boundary.summary)


def test_Watch_ReturnsNoSummaryWhenWatcherWroteNone(
    watchContext: SimpleNamespace,
) -> None:
    context = watchContext
    context.summaryFile.read_text.side_effect = FileNotFoundError('absent')
    result = context.bsodDet.Watch('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.boundary.loads.assert_not_called()
    assert (result.result is context.boundary.cmdRes)
    assert (result.outDir is context.outDir)
    assert (result.summary is None)
    # An absent summary is not an error.
    assert (result.summaryErr is None)
    context.boundary.logs.warning.assert_not_called()


@pytest.mark.parametrize(('readError', 'parseError'), [
    pytest.param(
        PermissionError('synthetic read failure'), None, id='permission',
    ),
    pytest.param(
        IsADirectoryError('synthetic read failure'), None, id='directory',
    ),
    pytest.param(
        UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'synthetic decode failure'),
        None,
        id='notUTF8',
    ),
    pytest.param(
        None,
        json.JSONDecodeError('synthetic parse failure', 'canned', 0),
        id='notJSON',
    ),
    pytest.param(
        None, RecursionError('synthetic nesting failure'), id='tooDeep',
    ),
])
def test_Watch_ReturnsRunWithSummaryErrOnUnreadableOrInvalidSummary(
    watchContext: SimpleNamespace,
    readError: Exception | None,
    parseError: Exception | None,
) -> None:
    context = watchContext
    boundary = context.boundary
    error = readError or parseError
    context.summaryFile.read_text.side_effect = readError
    boundary.loads.side_effect = parseError
    result = context.bsodDet.Watch('vm-one')
    boundary.commandRun.assert_called_once()
    assert (boundary.loads.call_count == (0 if readError else 1))
    assert (boundary.namedDict.call_args_list[-1] == mock.call(
        result=boundary.cmdRes,
        runID=runID,
        outDir=context.outDir,
        summary=None,
        summaryErr=error,
    ))
    assert (result.result is boundary.cmdRes)
    assert (result.runID == runID)
    assert (result.outDir is context.outDir)
    assert (result.summary is None)
    assert (result.summaryErr is error)
    boundary.logs.warning.assert_called_once_with(
        'Unreadable or invalid evidence summary '
        f'`/synthetic/evidence/{runID}/evidence-summary.json`: {error!r}.'
    )


@pytest.mark.parametrize(('parsed', 'typeName'), [
    pytest.param(None, 'NoneType', id='null'),
    pytest.param([], 'list', id='array'),
    pytest.param('text', 'str', id='string'),
])
def test_Watch_ReturnsRunWithSummaryErrOnNonObjectSummary(
    watchContext: SimpleNamespace,
    parsed: object,
    typeName: str,
) -> None:
    context = watchContext
    boundary = context.boundary
    boundary.loads.return_value = parsed
    result = context.bsodDet.Watch('vm-one')
    boundary.loads.assert_called_once_with('canned-summary-text')
    assert (result.result is boundary.cmdRes)
    assert (result.runID == runID)
    assert (result.outDir is context.outDir)
    # A JSON `null` is not mistaken for an absent summary.
    assert (result.summary is None)
    assert (type(result.summaryErr) is ValueError)
    assert (str(result.summaryErr) == f'Not a JSON object: `{typeName}`.')
    boundary.logs.warning.assert_called_once_with(
        'Unreadable or invalid evidence summary '
        f'`/synthetic/evidence/{runID}/evidence-summary.json`: '
        f'{result.summaryErr!r}.'
    )


def test_Watch_PropagatesOtherSummaryErrors(
    watchContext: SimpleNamespace,
) -> None:
    context = watchContext
    error = TypeError('synthetic unexpected failure')
    context.boundary.loads.side_effect = error
    with pytest.raises(TypeError) as raised:
        context.bsodDet.Watch('vm-one')
    assert (raised.value is error)
    context.boundary.commandRun.assert_called_once()
    context.boundary.logs.warning.assert_not_called()


@pytest.mark.parametrize(('watchOpts', 'listed'), [
    (['--ns', 'other'], '--ns'),
    (['--vm', 'other'], '--vm'),
    (['--out', '/other'], '--out'),
    (['--evidence-mount', '/other'], '--evidence-mount'),
    (['--run-id', 'other'], '--run-id'),
    (['--metadata', '/other.json'], '--metadata'),
    (['--intentional'], '--intentional'),
    (
        ['--miss', '3', '--run-id', 'other', '--intentional'],
        '--intentional, --run-id',
    ),
])
def test_Watch_RejectsFixtureManagedOrIntentionalOptions(
    watchContext: SimpleNamespace,
    watchOpts: list[str],
    listed: str,
) -> None:
    context = watchContext
    context.detCfg.watchOpts = watchOpts
    with pytest.raises(ValueError) as raised:
        context.bsodDet.Watch('vm-one')
    assert (str(raised.value) == (
        f'The `watchOpts` must not contain: {listed}.'
    ))
    context.boundary.clock.now.assert_not_called()
    context.boundary.commandFactory.assert_not_called()
    context.boundary.logs.info.assert_not_called()
    context.summaryFile.read_text.assert_not_called()


@pytest.mark.parametrize('field', ['ns', 'fxtInf', 'testPars', 'bsodDet'])
def test_FxtBSODdet_YieldsFrozenObjectThenLogsTeardown(
    testBoundaries: SimpleNamespace,
    field: str,
) -> None:
    boundary = testBoundaries
    fxtInf = SimpleNamespace(bsodDetCfg=SimpleNamespace(watchOpts=[]))
    testPars = SimpleNamespace(vmName='vm-one')
    final = SimpleNamespace(ns='custom-ns', fxtInf=fxtInf, testPars=testPars)
    boundary.defaults.__or__.return_value = final
    request = SimpleNamespace(param={'ns': 'custom-ns', 'testPars': testPars})
    generator = MUT.FxtBSODdet.__wrapped__(request)
    context = next(generator)
    boundary.namedDict.assert_called_once_with(
        ns='custom-ns', testPars=testPars,
    )
    boundary.defaults.__or__.assert_called_once_with(
        SimpleNamespace(ns='custom-ns', testPars=testPars),
    )
    assert isinstance(context, MUT.FxtObjBSODdet)
    assert (
        [item.name for item in dataclasses.fields(context)] ==
        ['ns', 'fxtInf', 'testPars', 'bsodDet']
    )
    assert (context.ns == 'custom-ns')
    assert (context.fxtInf is fxtInf)
    assert (context.testPars is testPars)
    assert isinstance(context.bsodDet, MUT.BSODdet)
    assert (context.bsodDet.request is request)
    assert (context.bsodDet.iPars.fxtCfgObj is final)
    original = getattr(context, field)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(context, field, object())
    assert (getattr(context, field) is original)
    boundary.logs.info.assert_not_called()
    with pytest.raises(StopIteration):
        next(generator)
    boundary.logs.info.assert_called_once_with(
        'The `fxtBSODdet` fixture teardown complete.',
    )
    boundary.commandFactory.assert_not_called()


def test_FxtBSODdet_UsesDefaultsWithoutParametrization(
    testBoundaries: SimpleNamespace,
) -> None:
    boundary = testBoundaries
    final = SimpleNamespace(
        ns='default', fxtInf=SimpleNamespace(), testPars=SimpleNamespace(),
    )
    boundary.defaults.__or__.return_value = final
    request = SimpleNamespace()
    generator = MUT.FxtBSODdet.__wrapped__(request)
    context = next(generator)
    boundary.namedDict.assert_called_once_with()
    boundary.defaults.__or__.assert_called_once_with(SimpleNamespace())
    assert (context.bsodDet.iPars.fxtCfgObj is final)
    generator.close()



def Entry(name: str, isDir: bool = True, isLink: bool = False) -> mock.Mock:
    '''A dir. entry of the artifact root, as `Path.iterdir()` yields.'''
    entry = mock.Mock(name=f'Entry({name})')
    entry.name = name
    entry.is_dir.return_value = isDir
    entry.is_symlink.return_value = isLink
    return entry


@pytest.fixture(name='runnerContext')
def RunnerContext(
    watchContext: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    context = watchContext
    boundary = context.boundary
    paths = boundary.paths
    boundary.environ.update({
        MUT._BD__RUNNER_OPT_IN_ENV: 'synthetic-ns/vm-one',
        'BSOD_DET__VALIDATE__CRASH_SETTINGS': '/inherited/validator.ps1',
        'BSOD_DET__ARMED__TIMEOUT': '1',
        'BASH_ENV': '/inherited/startup.sh',
        'ENV': '/inherited/startup.sh',
        'SHELLOPTS': 'xtrace',
        'BASHOPTS': 'extglob',
        'BASH_FUNC_timeout%%': '() { :; }',
        MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV: approvedServer,
        'KUBERNETES_SERVICE_HOST': 'inherited.synthetic.example',
        'KUBERNETES_SERVICE_PORT': '443',
        'KUBERNETES_MASTER': 'https://inherited.synthetic.example',
    })
    access = mock.Mock(return_value=True)
    monkeypatch.setattr(MUT, 'os', SimpleNamespace(
        environ=boundary.environ, access=access, X_OK=mock.sentinel.X_OK,
        pathsep=':',
    ))
    mkdtemp = mock.Mock(return_value=pinDir)
    monkeypatch.setattr(MUT, 'tempfile', SimpleNamespace(mkdtemp=mkdtemp))
    rmtree = mock.Mock()
    monkeypatch.setattr(MUT, 'shutil', SimpleNamespace(rmtree=rmtree))
    pinKubeCfg = mock.Mock(return_value='canned-digest')
    monkeypatch.setattr(MUT, '_PinKubeCfg', pinKubeCfg)
    fileDigest = mock.Mock(return_value='canned-digest')
    monkeypatch.setattr(MUT, '_FileDigest', fileDigest)
    readSummary = mock.Mock(return_value=(boundary.summary, None))
    monkeypatch.setattr(MUT, '_ReadSummary', readSummary)
    kubeServer = mock.Mock(return_value=approvedServer)
    monkeypatch.setattr(MUT, '_KubeServer', kubeServer)
    readReady = mock.Mock(return_value=True)
    monkeypatch.setattr(MUT, '_ReadReady', readReady)
    runnerOutcome = mock.Mock(return_value='noCrash')
    monkeypatch.setattr(MUT, '_RunnerOutcome', runnerOutcome)
    runner = paths.Make(runnerScr)
    runner.is_file.return_value = True
    runner.read_text.side_effect = None
    runner.read_text.return_value = runnerText
    paths.Make('/synthetic/evidence-raw').is_symlink.return_value = False
    artRoot = paths.Make('/synthetic/evidence')
    artRoot.is_dir.return_value = True
    earlier = Entry('20261130T000000Z-watch-7-1')
    artRoot.iterdir.side_effect = [
        [earlier],
        [earlier, Entry(runnerRunID), Entry('notes.txt', isDir=False)],
    ]
    return SimpleNamespace(
        **vars(context), access=access, readSummary=readSummary,
        kubeServer=kubeServer, readReady=readReady,
        runnerOutcome=runnerOutcome, runner=runner, artRoot=artRoot,
        mkdtemp=mkdtemp, rmtree=rmtree, pinKubeCfg=pinKubeCfg,
        fileDigest=fileDigest,
    )


def ExpectedRunnerEnv(**settings: str) -> dict[str, str]:
    return {
        'PATH': '/synthetic/bin',
        'HOME': '/synthetic/home',
        MUT._BD__RUNNER_OPT_IN_ENV: 'synthetic-ns/vm-one',
        MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV: approvedServer,
        'BSOD_DET__NAMESPACE': 'synthetic-ns',
        'BSOD_DET__VM__NAME': 'vm-one',
        'BSOD_DET__ARMED__TIMEOUT': '3600',
        'BSOD_DET__EVIDENCE__DIR': '/synthetic/evidence',
        # Only the per-run kubeconfig: no fallback to `kCfg`.
        'KUBECONFIG': pinPath,
        **settings,
    }


def test__BD__RUNNER_SCR_NamesPassiveRunnerBelowInstallRoot() -> None:
    assert (MUT._BD__RUNNER_SCR == 'src/scripts/bsod-pipeline/bsod-runner.sh')


def test__BD__RUNNER_ARGS_SelectsOnlyTheWatchMode() -> None:
    assert (MUT._BD__RUNNER_ARGS == ('--mode', 'watch'))


def test__BD__RUNNER_OPT_IN_ENV_NamesTheDocumentedOptIn() -> None:
    assert (MUT._BD__RUNNER_OPT_IN_ENV == (
        'IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_TARGET'
    ))


def test__BD__RUNNER_ENV_DROP_PFX_WithholdsDetectorAndShellFunctions() -> None:
    assert (MUT._BD__RUNNER_ENV_DROP_PFX == ('BSOD_', 'BASH_FUNC_'))


def test__BD__RUNNER_ENV_DROP_WithholdsBashStartupSettings() -> None:
    assert (MUT._BD__RUNNER_ENV_DROP == (
        'BASH_ENV', 'ENV', 'SHELLOPTS', 'BASHOPTS',
    ))


def test__BD__RUNNER_ENV_OPTS_ListsOnlyTheRunnerOptionalSettings() -> None:
    assert (MUT._BD__RUNNER_ENV_OPTS == (
        'BSOD_DET__ARMED__TIMEOUT', 'BSOD_DET__GUEST_FS__CTR_IMG',
        'BSOD_EVIDENCE_VOLUME_KIND', 'BSOD_DET__EVIDENCE__STORAGE_ID',
        'BSOD_DET__MEMORY__DUMP_PVC', 'BSOD_DET__SNAPSHOT__CLASS',
        'BSOD_DET__READY__TIMEOUT', 'BSOD_DET__PREFLIGHT__TIMEOUT',
    ))


def test__BD__RUNNER_CONTRACT_NamesPassiveUsageRunDirAndEverySetting() -> None:
    assert (MUT._BD__RUNNER_CONTRACT[:4] == (
        '    bsod-runner.sh [--mode watch]\n',
        'Nothing is injected',
        'runId="$(date -u +%Y%m%dT%H%M%SZ)-watch-$$-${RANDOM}"',
        'outDir="${evidenceRoot}/${runId}"',
    ))
    assert (MUT._BD__RUNNER_CONTRACT[4:] == tuple(
        f'"${{{name}:-' for name in (
            'BSOD_DET__NAMESPACE', 'BSOD_DET__VM__NAME',
            'BSOD_DET__EVIDENCE__DIR', *MUT._BD__RUNNER_ENV_OPTS,
        )
    ))


def test_WatchByRunner_RunsRunnerThenReturnsThisRunsSummary(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    boundary = context.boundary
    context.detCfg.bsodDetEnv = {
        'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
    }

    def Run(*args: object, **kwargs: object) -> SimpleNamespace:
        # The artifact root is listed before and after the runner only.
        assert (context.artRoot.iterdir.call_count == 1)
        # The cluster is checked once and pinned, before the start.
        context.kubeServer.assert_called_once_with('/synthetic/kubeconfig')
        context.mkdtemp.assert_called_once_with(prefix='bsodDet-kubeconfig-')
        context.pinKubeCfg.assert_called_once_with(
            '/synthetic/kubeconfig', approvedServer,
            boundary.paths.Make(pinPath),
        )
        context.fileDigest.assert_not_called()
        context.rmtree.assert_not_called()
        return boundary.cmdRes

    def FileDigest(path: object) -> str:
        # The pin is checked before its private dir. is removed.
        context.rmtree.assert_not_called()
        return 'canned-digest'

    boundary.commandRun.side_effect = Run
    context.fileDigest.side_effect = FileDigest
    result = context.bsodDet.WatchByRunner('vm-one')
    context.config.__or__.assert_called_once_with(SimpleNamespace(payload={}))
    context.access.assert_called_once_with(
        context.runner, mock.sentinel.X_OK,
    )
    context.runner.read_text.assert_called_once_with(encoding='utf-8')
    boundary.commandFactory.assert_called_once_with()
    boundary.commandRun.assert_called_once_with(
        [runnerScr, '--mode', 'watch'],
        warnOnFail=False,
        spPars={'env': ExpectedRunnerEnv(
            BSOD_DET__SNAPSHOT__CLASS='synthetic-snapclass',
        )},
    )
    assert (context.artRoot.iterdir.call_count == 2)
    boundary.logs.info.assert_called_once_with(
        'The BSOD Detector runner exited (7), see `/synthetic/evidence`.'
    )
    outDir = context.artRoot / runnerRunID
    context.readSummary.assert_called_once_with(outDir)
    context.readReady.assert_called_once_with(outDir, runnerRunID)
    # Checked again after the run, which read `kCfg` for each call.
    assert (context.kubeServer.call_args_list ==
            [mock.call('/synthetic/kubeconfig')] * 2)
    context.fileDigest.assert_called_once_with(context.boundary.paths.Make(
        pinPath,
    ))
    AssertPinRemoved(context)
    context.runnerOutcome.assert_called_once_with(
        7, True, boundary.summary, ('synthetic-ns', 'vm-one', runnerRunID),
        '3600',
    )
    assert (boundary.namedDict.call_args_list[-1] == mock.call(
        result=boundary.cmdRes,
        runID=runnerRunID,
        outDir=outDir,
        summary=boundary.summary,
        summaryErr=None,
        isReady=True,
        outcome='noCrash',
    ))
    assert (result.runID == runnerRunID)
    assert (result.outDir is outDir)
    assert ((result.isReady, result.outcome) == (True, 'noCrash'))
    boundary.logs.warning.assert_not_called()
    boundary.clock.now.assert_not_called()


@pytest.mark.parametrize(('configured', 'expected'), [
    pytest.param({}, '7200', id='unset'),
    pytest.param({'BSOD_DET__ARMED__TIMEOUT': ''}, '7200', id='empty'),
    pytest.param({'BSOD_DET__ARMED__TIMEOUT': '900'}, '900', id='configured'),
])
def test_WatchByRunner_DefaultsUnsetOrEmptyArmedTimeout(
    runnerContext: SimpleNamespace,
    configured: dict[str, str],
    expected: str,
) -> None:
    context = runnerContext
    environ = dict(context.boundary.environ)
    context.detCfg.bsodDetEnv = dict(configured)
    # Not the default, to show the fallback is read from `timeout.armed`.
    context.detCfg.timeout = SimpleNamespace(armed='7200')
    context.bsodDet.WatchByRunner('vm-one')
    env = context.boundary.commandRun.call_args.kwargs['spPars']['env']
    # The inherited `BSOD_DET__ARMED__TIMEOUT` (`1`) never applies.
    assert (env['BSOD_DET__ARMED__TIMEOUT'] == expected)
    # The outcome is classified with the deadline the runner got.
    assert (context.runnerOutcome.call_args.args[4] == expected)
    assert (context.boundary.environ == environ)
    assert (context.detCfg.bsodDetEnv == configured)
    assert (context.detCfg.timeout == SimpleNamespace(armed='7200'))


def AssertPinRemoved(context: SimpleNamespace, path: str = pinDir) -> None:
    context.rmtree.assert_called_once_with(
        context.boundary.paths.Make(path), ignore_errors=True,
    )


def AssertStartedNothing(
    context: SimpleNamespace,
    isClusterChecked: bool = False,
) -> None:
    # The cluster is checked only after every other check passed.
    if not isClusterChecked: context.kubeServer.assert_not_called()
    context.boundary.commandFactory.assert_not_called()
    context.artRoot.iterdir.assert_not_called()
    context.readSummary.assert_not_called()
    context.boundary.logs.info.assert_not_called()


@pytest.mark.parametrize('optIn', [
    pytest.param(None, id='unset'),
    pytest.param('', id='empty'),
    pytest.param('synthetic-ns/vm-two', id='otherVM'),
    pytest.param('other-ns/vm-one', id='otherNamespace'),
    pytest.param('synthetic-ns/vm-one ', id='trailingSpace'),
    pytest.param('synthetic-ns', id='namespaceOnly'),
    pytest.param('*', id='wildcard'),
])
def test_WatchByRunner_RefusesWithoutTheOptInForThisExactTarget(
    runnerContext: SimpleNamespace,
    optIn: str | None,
) -> None:
    context = runnerContext
    context.boundary.environ.pop(MUT._BD__RUNNER_OPT_IN_ENV)
    if (optIn is not None):
        context.boundary.environ[MUT._BD__RUNNER_OPT_IN_ENV] = optIn
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        f'`{MUT._BD__RUNNER_OPT_IN_ENV}` must be exactly `synthetic-ns/vm-one`'
        ': the runner watch is opt-in for one authorized disposable VM.'
    ))
    context.boundary.paths.factory.assert_not_called()
    AssertStartedNothing(context)


@pytest.mark.parametrize(('ns', 'vmName', 'bad'), [
    pytest.param('synthetic-ns', 'VM-One', 'VM-One', id='upperCase'),
    pytest.param('synthetic_ns', 'vm-one', 'synthetic_ns', id='underscore'),
    pytest.param('synthetic-ns', 'vm-', 'vm-', id='trailingDash'),
    pytest.param('a' * 64, 'vm-one', 'a' * 64, id='tooLong'),
    pytest.param('synthetic-ns', 'vm-one\n', 'vm-one\n', id='newline'),
    pytest.param('synthetic-ns', 7, 7, id='notString'),
])
def test_WatchByRunner_RefusesATargetThatIsNotTwoDnsLabels(
    runnerContext: SimpleNamespace,
    ns: str,
    vmName: object,
    bad: object,
) -> None:
    context = runnerContext
    context.runConfig.ns = ns
    # The opt-in names this target, so only the label check refuses it.
    context.boundary.environ[MUT._BD__RUNNER_OPT_IN_ENV] = f'{ns}/{vmName}'
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner(vmName)
    assert (str(raised.value) == f'Not a Kubernetes DNS label: `{bad!r}`.')
    AssertStartedNothing(context)


@pytest.mark.parametrize(('watchOpts', 'bsodDetEnv', 'message'), [
    pytest.param(
        ['--interval', '10'], {},
        'The runner takes no watcher option: `watchOpts` must be empty.',
        id='watchOpts',
    ),
    pytest.param(
        [], {
            'BSOD_DET__VALIDATE__CRASH_SETTINGS': '/other/validator.ps1',
            'BSOD_DET__EVIDENCE__MIN_FREE_GIB': '0',
            'BSOD_DET__SNAPSHOT__CLASS': 'synthetic-snapclass',
        },
        'The runner does not take: BSOD_DET__EVIDENCE__MIN_FREE_GIB, '
        'BSOD_DET__VALIDATE__CRASH_SETTINGS.',
        id='preflightSettings',
    ),
    pytest.param(
        [], {'BSOD_DET__NAMESPACE': 'other-ns'},
        'The runner does not take: BSOD_DET__NAMESPACE.',
        id='managedSetting',
    ),
    pytest.param(
        [], {'BSOD_DET__CONFIRM_TARGET': 'yes'},
        'The runner does not take: BSOD_DET__CONFIRM_TARGET.',
        id='unsupportedSetting',
    ),
    pytest.param(
        [], {'PATH': '/other/bin'},
        'The runner does not take: PATH.',
        id='otherVariable',
    ),
])
def test_WatchByRunner_RefusesWatchOptsAndUnsupportedSettings(
    runnerContext: SimpleNamespace,
    watchOpts: list[str],
    bsodDetEnv: dict[str, str],
    message: str,
) -> None:
    context = runnerContext
    context.detCfg.watchOpts = watchOpts
    context.detCfg.bsodDetEnv = bsodDetEnv
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == message)
    context.boundary.paths.factory.assert_not_called()
    AssertStartedNothing(context)


@pytest.mark.parametrize(('isLink', 'isDir'), [
    pytest.param(True, True, id='symlink'),
    pytest.param(False, False, id='notDir'),
])
def test_WatchByRunner_RefusesAnArtRootThatIsNotAnExistingDir(
    runnerContext: SimpleNamespace,
    isLink: bool,
    isDir: bool,
) -> None:
    context = runnerContext
    paths = context.boundary.paths
    paths.Make('/synthetic/evidence-raw').is_symlink.return_value = isLink
    context.artRoot.is_dir.return_value = isDir
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        'Not an existing, non-symlink artifact root dir.: '
        '`/synthetic/evidence-raw`.'
    ))
    context.runner.read_text.assert_not_called()
    AssertStartedNothing(context)


def test_WatchByRunner_RefusesAnArtRootItCannotList(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    err = PermissionError('synthetic listing failure')
    context.artRoot.iterdir.side_effect = err
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        f'Unreadable artifact root `/synthetic/evidence`: {err!r}.'
    ))
    assert (raised.value.__cause__ is err)
    context.boundary.commandFactory.assert_not_called()
    context.readSummary.assert_not_called()
    context.boundary.logs.info.assert_not_called()


@pytest.mark.parametrize(('isFile', 'isExec', 'readErr', 'text', 'isRead'), [
    pytest.param(False, True, None, runnerText, False, id='notFile'),
    pytest.param(True, False, None, runnerText, False, id='notExecutable'),
    pytest.param(
        True, True, PermissionError('synthetic'), None, True, id='unreadable',
    ),
    pytest.param(
        True, True, UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'synthetic'),
        None, True, id='notUTF8',
    ),
    pytest.param(
        True, True, None,
        runnerText.replace('    bsod-runner.sh [--mode watch]\n', ''), True,
        id='otherUsage',
    ),
    pytest.param(
        True, True, None, runnerText.replace('Nothing is injected', ''), True,
        id='notPassive',
    ),
    pytest.param(
        True, True, None,
        runnerText.replace('"${BSOD_DET__EVIDENCE__DIR:-', ''), True,
        id='otherSettings',
    ),
])
def test_WatchByRunner_RefusesAnIncompatibleOrUnusableRunner(
    runnerContext: SimpleNamespace,
    isFile: bool,
    isExec: bool,
    readErr: Exception | None,
    text: str | None,
    isRead: bool,
) -> None:
    context = runnerContext
    context.runner.is_file.return_value = isFile
    context.access.return_value = isExec
    context.runner.read_text.side_effect = readErr
    context.runner.read_text.return_value = text
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        f'No compatible executable passive runner at `{runnerScr}`.'
    ))
    assert (context.runner.read_text.called == isRead)
    # Never a fallback to the watcher.
    AssertStartedNothing(context)


@pytest.mark.parametrize('after', [
    pytest.param([], id='none'),
    pytest.param(
        [Entry(runnerRunID), Entry('20261201T020305Z-watch-4243-1')],
        id='two',
    ),
    pytest.param([Entry('20261201T020304Z--01234567')], id='watcherRunID'),
    pytest.param([Entry(runnerRunID, isDir=False)], id='notDir'),
    pytest.param([Entry(runnerRunID, isLink=True)], id='symlink'),
    pytest.param([Entry('20261130T000000Z-watch-7-1')], id='earlierOnly'),
])
def test_WatchByRunner_ReturnsNoRunDirWithoutOneNewRunDir(
    runnerContext: SimpleNamespace,
    after: list[mock.Mock],
) -> None:
    context = runnerContext
    context.artRoot.iterdir.side_effect = [
        [Entry('20261130T000000Z-watch-7-1')], after,
    ]
    context.runnerOutcome.return_value = 'failure'
    result = context.bsodDet.WatchByRunner('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.readSummary.assert_not_called()
    context.readReady.assert_not_called()
    context.runnerOutcome.assert_called_once_with(
        7, False, None, ('synthetic-ns', 'vm-one', None), '3600',
    )
    assert (context.boundary.namedDict.call_args_list[-1] == mock.call(
        result=context.boundary.cmdRes,
        runID=None,
        outDir=None,
        summary=None,
        summaryErr=None,
        isReady=False,
        outcome='failure',
    ))
    assert (result.result is context.boundary.cmdRes)
    context.boundary.logs.warning.assert_not_called()


def test_WatchByRunner_KeepsTheRunWhenTheArtRootCannotBeListedAfterIt(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    err = PermissionError('synthetic listing failure')
    context.artRoot.iterdir.side_effect = [[], err]
    result = context.bsodDet.WatchByRunner('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.readSummary.assert_not_called()
    assert ((result.result, result.runID, result.outDir, result.summary) ==
            (context.boundary.cmdRes, None, None, None))
    context.boundary.logs.warning.assert_called_once_with(
        f'Unreadable artifact root `/synthetic/evidence`: {err!r}.'
    )


def test__BD__RUNNER_CLUSTER_OPT_IN_ENV_NamesTheDocumentedApproval() -> None:
    assert (MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV == (
        'IENG_PYTEST____FXT__BSODDET____RUNNER_WATCH_CLUSTER'
    ))


def test__BD__RUNNER_KUBE_ENV_DROP_WithholdsClusterFallbacks() -> None:
    assert (MUT._BD__RUNNER_KUBE_ENV_DROP == (
        'KUBERNETES_SERVICE_HOST', 'KUBERNETES_SERVICE_PORT',
        'KUBERNETES_MASTER',
    ))


def test__BD__RUNNER_READY_FILE_NamesTheRunnerReadyFile() -> None:
    assert (MUT._BD__RUNNER_READY_FILE == 'watcher-ready')


def test__BD__KUBE_CONTEXT_KEYS_ListsTheSupportedContextSettings() -> None:
    assert (MUT._BD__KUBE_CONTEXT_KEYS == (
        'cluster', 'user', 'namespace', 'extensions',
    ))


def test__BD__KUBE_CLUSTER_KEYS_ListsTheSupportedClusterSettings() -> None:
    assert (MUT._BD__KUBE_CLUSTER_KEYS == (
        'server', 'tls-server-name', 'insecure-skip-tls-verify',
        'certificate-authority', 'certificate-authority-data', 'proxy-url',
        'disable-compression', 'extensions',
    ))


def test__BD__KUBE_CLUSTER_PATH_KEYS_ListsTheClusterFileSettings() -> None:
    assert (MUT._BD__KUBE_CLUSTER_PATH_KEYS == ('certificate-authority',))


def test__BD__KUBE_USER_KEYS_ListsTheSupportedUserSettings() -> None:
    # Not `auth-provider`: it writes refreshed tokens to its own file.
    assert (MUT._BD__KUBE_USER_KEYS == (
        'client-certificate', 'client-certificate-data', 'client-key',
        'client-key-data', 'token', 'tokenFile', 'as', 'as-uid', 'as-groups',
        'as-user-extra', 'username', 'password', 'exec', 'extensions',
    ))


def test__BD__KUBE_USER_PATH_KEYS_ListsTheUserFileSettings() -> None:
    assert (MUT._BD__KUBE_USER_PATH_KEYS == (
        'client-certificate', 'client-key', 'tokenFile',
    ))


def test__BD__KUBE_EXEC_KEYS_ListsTheSupportedExecSettings() -> None:
    assert (MUT._BD__KUBE_EXEC_KEYS == (
        'command', 'args', 'env', 'apiVersion', 'installHint',
        'provideClusterInfo', 'interactiveMode',
    ))


def test__BD__RUNNER_SUMMARY_MODE_NamesThePassiveWatcherMode() -> None:
    assert (MUT._BD__RUNNER_SUMMARY_MODE == 'natural-rhov')


def test__BD__RUNNER_NO_CRASH_ERR_IsTheWatcherDeadlineStageError() -> None:
    assert (MUT._BD__RUNNER_NO_CRASH_ERR.format(armed='3600') == (
        'armed observation phase exceeded 3600s without a crash'
    ))


@pytest.mark.parametrize('approval', [
    pytest.param(None, id='unset'),
    pytest.param('', id='empty'),
])
def test_WatchByRunner_RefusesWithoutTheClusterApproval(
    runnerContext: SimpleNamespace,
    approval: str | None,
) -> None:
    context = runnerContext
    context.boundary.environ.pop(MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV)
    if (approval is not None):
        context.boundary.environ[MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV] = approval
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        f'`{MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV}` must name the approved '
        'cluster API server: the runner watch is opt-in for one authorized '
        'cluster.'
    ))
    AssertStartedNothing(context)


@pytest.mark.parametrize('server', [
    pytest.param('https://api.other.example:6443', id='otherServer'),
    pytest.param(f'{approvedServer}/', id='trailingSlash'),
    pytest.param(f'{approvedServer} ', id='trailingSpace'),
])
def test_WatchByRunner_RefusesAnotherCluster(
    runnerContext: SimpleNamespace,
    server: str,
) -> None:
    context = runnerContext
    context.kubeServer.return_value = server
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        'The current context of the kubeconfig `/synthetic/kubeconfig` does '
        'not target the approved cluster '
        f'(`{MUT._BD__RUNNER_CLUSTER_OPT_IN_ENV}`).'
    ))
    context.kubeServer.assert_called_once_with('/synthetic/kubeconfig')
    AssertStartedNothing(context, isClusterChecked=True)


def test_WatchByRunner_RefusesAClusterItCannotResolve(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    err = MUT.RunnerWatchRefused('synthetic: no single cluster server')
    context.kubeServer.side_effect = err
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (raised.value is err)
    AssertStartedNothing(context, isClusterChecked=True)


def test_WatchByRunner_ChecksAndPassesTheSameKubeconfig(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    context.runConfig.kCfg = mock.sentinel.kCfg
    context.bsodDet.WatchByRunner('vm-one')
    assert (context.kubeServer.call_args_list ==
            [mock.call(mock.sentinel.kCfg)] * 2)
    assert (context.pinKubeCfg.call_args.args[:2] ==
            (mock.sentinel.kCfg, approvedServer))
    env = context.boundary.commandRun.call_args.kwargs['spPars']['env']
    assert (env['KUBECONFIG'] == pinPath)


@pytest.mark.parametrize('afterRun', [
    pytest.param('https://api.other.example:6443', id='otherCluster'),
    pytest.param(
        MUT.RunnerWatchRefused('synthetic: unreadable'), id='unresolved',
    ),
])
def test_WatchByRunner_FailsARunWhoseClusterChangedDuringIt(
    runnerContext: SimpleNamespace,
    afterRun: object,
) -> None:
    context = runnerContext
    context.kubeServer.side_effect = [approvedServer, afterRun]
    result = context.bsodDet.WatchByRunner('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.runnerOutcome.assert_not_called()
    assert ((result.runID, result.isReady, result.outcome) ==
            (runnerRunID, True, 'failure'))
    context.boundary.logs.warning.assert_called_once_with(
        'The current context of the kubeconfig `/synthetic/kubeconfig` no '
        'longer targets the approved cluster after the runner exited: its '
        'outcome is not verified.'
    )


class SyntheticYAMLError(Exception):
    '''Stands in for `yaml.YAMLError`.'''


def KubeCfg(server: object = approvedServer, **changes: object) -> dict:
    '''A parsed synthetic kubeconfig with `changes` (fake token only).'''
    return {
        'current-context': 'synthetic-ctx',
        'contexts': [
            'not-a-mapping',
            {'name': 'other-ctx', 'context': {'cluster': 'other-cluster'}},
            {'name': 'synthetic-ctx', 'context': {
                'cluster': 'synthetic-cluster', 'user': 'synthetic-user',
            }},
        ],
        'clusters': [
            {'name': 'other-cluster', 'cluster': {
                'server': 'https://api.other.example:6443',
            }},
            {'name': 'synthetic-cluster', 'cluster': {'server': server}},
        ],
        'users': [{'name': 'synthetic-user', 'user': {
            'token': 'synthetic-secret-token',
        }}],
        **changes,
    }


@pytest.fixture(name='kubeFileContext')
def KubeFileContext(
    testBoundaries: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    kubeFile = testBoundaries.paths.Make('/synthetic/kubeconfig')
    kubeFile.is_file.return_value = True
    kubeFile.read_text.side_effect = None
    kubeFile.read_text.return_value = 'canned-kubeconfig-text'
    safeLoad = mock.Mock(return_value=KubeCfg())
    monkeypatch.setattr(MUT, 'yaml', SimpleNamespace(
        safe_load=safeLoad, YAMLError=SyntheticYAMLError,
    ))
    return SimpleNamespace(kubeFile=kubeFile, safeLoad=safeLoad)


def test__ReadCurrentCluster_ReadsOnlyARegularFile(
    kubeFileContext: SimpleNamespace,
) -> None:
    # E.g. a FIFO, which each reader could read differently.
    kubeFileContext.kubeFile.is_file.return_value = False
    assert (MUT._ReadCurrentCluster('/synthetic/kubeconfig') is None)
    kubeFileContext.kubeFile.read_text.assert_not_called()


@pytest.mark.parametrize(('readErr', 'loadErr'), [
    pytest.param(
        PermissionError('synthetic-secret-token'), None, id='unreadable',
    ),
    pytest.param(
        UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'synthetic-secret-token'),
        None, id='notUTF8',
    ),
    pytest.param(
        None, SyntheticYAMLError('synthetic-secret-token'), id='notYAML',
    ),
    pytest.param(None, RecursionError('synthetic-secret-token'), id='tooDeep'),
])
def test__ReadCurrentCluster_ReturnsNoneForAnUnreadableFile(
    kubeFileContext: SimpleNamespace,
    readErr: Exception | None,
    loadErr: Exception | None,
) -> None:
    kubeFileContext.kubeFile.read_text.side_effect = readErr
    kubeFileContext.safeLoad.side_effect = loadErr
    assert (MUT._ReadCurrentCluster('/synthetic/kubeconfig') is None)


@pytest.mark.parametrize('kubeCfg', [
    pytest.param(None, id='empty'),
    pytest.param(['not-a-mapping'], id='notMapping'),
    pytest.param(KubeCfg(**{'current-context': ''}), id='noCurrentContext'),
    pytest.param(KubeCfg(**{'current-context': 7}), id='currentContextNotStr'),
    # Without a `current-context`, an entry without a name is not taken.
    pytest.param({
        'contexts': [{'context': {'cluster': 'synthetic-cluster'}}],
        'clusters': [{
            'name': 'synthetic-cluster',
            'cluster': {'server': approvedServer},
        }],
    }, id='unnamedContextWithoutCurrentContext'),
    pytest.param(
        KubeCfg(contexts={'synthetic-ctx': {}}), id='contextsNotList',
    ),
    pytest.param(
        KubeCfg(**{'current-context': 'missing-ctx'}), id='noContext',
    ),
    pytest.param(KubeCfg(contexts=[
        {'name': 'synthetic-ctx', 'context': {'cluster': 'synthetic-cluster'}},
        {'name': 'synthetic-ctx', 'context': {'cluster': 'other-cluster'}},
    ]), id='twoContexts'),
    pytest.param(KubeCfg(contexts=[
        {'name': 'synthetic-ctx', 'context': 'synthetic-cluster'},
    ]), id='contextNotMapping'),
    # Without a cluster name, a cluster without a name is not taken.
    pytest.param(KubeCfg(
        contexts=[{'name': 'synthetic-ctx', 'context': {'user': 'u'}}],
        clusters=[{'cluster': {'server': approvedServer}}],
    ), id='unnamedClusterWithoutClusterName'),
    pytest.param(
        KubeCfg(clusters={'synthetic-cluster': {}}), id='clustersNotList',
    ),
    pytest.param(KubeCfg(clusters=[]), id='noCluster'),
    pytest.param(KubeCfg(clusters=[
        {'name': 'synthetic-cluster', 'cluster': {'server': approvedServer}},
        {'name': 'synthetic-cluster', 'cluster': {'server': approvedServer}},
    ]), id='twoClusters'),
    pytest.param(KubeCfg(clusters=[
        {'name': 'synthetic-cluster', 'cluster': approvedServer},
    ]), id='clusterNotMapping'),
    pytest.param(KubeCfg(server=None), id='noServer'),
    pytest.param(KubeCfg(server=''), id='emptyServer'),
    pytest.param(KubeCfg(server=6443), id='serverNotStr'),
])
def test__ReadCurrentCluster_ReturnsNoneWithoutASingleServer(
    kubeFileContext: SimpleNamespace,
    kubeCfg: object,
) -> None:
    kubeFileContext.safeLoad.return_value = kubeCfg
    assert (MUT._ReadCurrentCluster('/synthetic/kubeconfig') is None)


@pytest.mark.parametrize(('current', 'expected'), [
    pytest.param(
        ('synthetic-ctx', {}, 'synthetic-cluster', {'server': approvedServer}),
        approvedServer, id='server',
    ),
    pytest.param(None, None, id='noCurrentCluster'),
])
def test__ReadKubeServer_ReturnsOnlyTheCurrentClusterServer(
    monkeypatch: pytest.MonkeyPatch,
    current: tuple | None,
    expected: str | None,
) -> None:
    readCurrentCluster = mock.Mock(return_value=current)
    monkeypatch.setattr(MUT, '_ReadCurrentCluster', readCurrentCluster)
    assert (MUT._ReadKubeServer('/synthetic/kubeconfig') == expected)
    readCurrentCluster.assert_called_once_with('/synthetic/kubeconfig')


@pytest.fixture(name='kubeContext')
def KubeContext(
    testBoundaries: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    kubeFile = testBoundaries.paths.Make('/synthetic/kubeconfig')
    kubeFile.is_absolute.return_value = True
    readKubeServer = mock.Mock(return_value=approvedServer)
    monkeypatch.setattr(MUT, '_ReadKubeServer', readKubeServer)
    monkeypatch.setattr(MUT, 'os', SimpleNamespace(
        environ=testBoundaries.environ, pathsep=':',
    ))
    return SimpleNamespace(
        boundary=testBoundaries, readKubeServer=readKubeServer,
    )


def test__KubeServer_ReturnsTheServerItReads(
    kubeContext: SimpleNamespace,
) -> None:
    assert (MUT._KubeServer('/synthetic/kubeconfig') == approvedServer)
    kubeContext.readKubeServer.assert_called_once_with('/synthetic/kubeconfig')


@pytest.mark.parametrize('kCfg', [
    pytest.param(7, id='notString'),
    pytest.param('', id='empty'),
    pytest.param('/synthetic/a:/synthetic/b', id='list'),
    pytest.param('relative/kubeconfig', id='relative'),
])
def test__KubeServer_RefusesAnythingButOneAbsolutePath(
    kubeContext: SimpleNamespace,
    kCfg: object,
) -> None:
    paths = kubeContext.boundary.paths
    paths.Make('relative/kubeconfig').is_absolute.return_value = False
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        MUT._KubeServer(kCfg)
    assert (str(raised.value) == (
        f'The `kCfg` must be one absolute kubeconfig path: `{kCfg!r}`.'
    ))
    kubeContext.readKubeServer.assert_not_called()


def test__KubeServer_RefusesWithoutASingleServer(
    kubeContext: SimpleNamespace,
) -> None:
    kubeContext.readKubeServer.return_value = None
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        MUT._KubeServer('/synthetic/kubeconfig')
    assert (str(raised.value) == (
        'The kubeconfig `/synthetic/kubeconfig` names no single cluster '
        'server for its current context: it is unreadable, invalid or '
        'ambiguous.'
    ))
    # The raising frame holds no file content, e.g. for `pytest -l`.
    assert (set(raised.traceback[-1].frame.f_locals) == {'kCfg', 'server'})
    assert ((raised.value.__cause__, raised.value.__context__) == (None, None))


@pytest.mark.parametrize(('isLink', 'isFile', 'text', 'readErr', 'expected'), [
    pytest.param(False, True, f'{runnerRunID}\n', None, True, id='armed'),
    pytest.param(True, True, f'{runnerRunID}\n', None, False, id='symlink'),
    pytest.param(False, False, f'{runnerRunID}\n', None, False, id='notFile'),
    pytest.param(False, True, runnerRunID, None, False, id='noNewline'),
    pytest.param(
        False, True, f'{runnerRunID}\nextra\n', None, False, id='extraLine',
    ),
    pytest.param(False, True, 'other-run\n', None, False, id='otherRun'),
    pytest.param(
        False, True, None, PermissionError('synthetic'), False,
        id='unreadable',
    ),
    pytest.param(
        False, True, None,
        UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'synthetic'), False,
        id='notUTF8',
    ),
])
def test__ReadReady_RequiresExactlyThisRunIDInARegularFile(
    testBoundaries: SimpleNamespace,
    isLink: bool,
    isFile: bool,
    text: str | None,
    readErr: Exception | None,
    expected: bool,
) -> None:
    paths = testBoundaries.paths
    outDir = paths.Make(f'/synthetic/evidence/{runnerRunID}')
    readyFile = outDir / 'watcher-ready'
    readyFile.is_symlink.return_value = isLink
    readyFile.is_file.return_value = isFile
    readyFile.read_text.side_effect = readErr
    readyFile.read_text.return_value = text
    assert (MUT._ReadReady(outDir, runnerRunID) is expected)
    if (isLink or not isFile): readyFile.read_text.assert_not_called()
    else: readyFile.read_text.assert_called_once_with(encoding='utf-8')


DEADLINE_ERR = {
    'stage': 'detection',
    'error': 'armed observation phase exceeded 3600s without a crash',
    'at': '2026-12-01T03:04:05Z',
}
ARMING_ERR = {
    'stage': 'preflight',
    'error': 'bridge--host-guest.py ping failed before arming',
    'at': '2026-12-01T02:04:05Z',
}


def RunnerSummary(ok: object, *stageErrors: object, **changes: object) -> dict:
    '''A synthetic summary of the runner run `runnerRunID`.'''
    return {
        'ok': ok, 'mode': 'natural-rhov', 'namespace': 'synthetic-ns',
        'vm': 'vm-one', 'runId': runnerRunID, 'artifacts': [],
        'stageErrors': list(stageErrors), 'invalidArtifacts': [],
        'missingRequiredArtifactTypes': [], **changes,
    }


@pytest.mark.parametrize(('exitStat', 'isReady', 'summary', 'expected'), [
    pytest.param(0, True, RunnerSummary(True), 'capture', id='capture'),
    pytest.param(
        0, True, RunnerSummary(False), 'failure', id='captureNotOk',
    ),
    pytest.param(
        1, False, RunnerSummary(True, ARMING_ERR), 'failure',
        id='armingFailureWithOk',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR), 'noCrash', id='noCrash',
    ),
    pytest.param(
        1, False, RunnerSummary(False, ARMING_ERR), 'startupFailure',
        id='armingFailure',
    ),
    pytest.param(
        2, False, RunnerSummary(False, ARMING_ERR, {
            'stage': 'preflight',
            'error': 'event watcher exited before arming',
        }), 'startupFailure', id='armingFailures',
    ),
    # Fail closed: anything else.
    pytest.param(1, False, None, 'failure', id='noSummary'),
    pytest.param(
        0, True, ['not-a-mapping'], 'failure', id='summaryNotMapping',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR, runId='other-run'),
        'failure', id='otherRunID',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR, namespace='other-ns'),
        'failure', id='otherNamespace',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR, vm='other-vm'),
        'failure', id='otherVM',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR, mode='intentional'),
        'failure', id='otherMode',
    ),
    pytest.param(
        1, True, RunnerSummary(False, stageErrors=None), 'failure',
        id='stageErrorsNotList',
    ),
    pytest.param(
        1, True, RunnerSummary(False, 'detection'), 'failure',
        id='stageErrorNotMapping',
    ),
    pytest.param(
        0, False, RunnerSummary(True), 'failure', id='captureNotArmed',
    ),
    pytest.param(1, True, RunnerSummary(True), 'failure', id='okWithFailure'),
    pytest.param(
        0, True, RunnerSummary(True, DEADLINE_ERR), 'failure',
        id='okWithStageError',
    ),
    pytest.param(
        0, True, RunnerSummary(False, DEADLINE_ERR), 'failure',
        id='deadlineWithSuccess',
    ),
    pytest.param(
        2, True, RunnerSummary(False, DEADLINE_ERR), 'failure',
        id='deadlineWithOtherStatus',
    ),
    pytest.param(
        1, False, RunnerSummary(False, DEADLINE_ERR), 'failure',
        id='deadlineNotArmed',
    ),
    pytest.param(
        1, True, RunnerSummary(False, {
            **DEADLINE_ERR,
            'error': 'armed observation phase exceeded 900s without a crash',
        }), 'failure', id='otherDeadline',
    ),
    pytest.param(
        1, True, RunnerSummary(False, DEADLINE_ERR, {
            'stage': 'memory', 'error': 'synthetic',
        }), 'failure', id='deadlineAndOtherError',
    ),
    pytest.param(
        1, True, RunnerSummary(False, {
            'stage': 'detection',
            'error': 'ambiguous or unavailable crash evidence',
        }), 'failure', id='ambiguousEvidence',
    ),
    pytest.param(
        143, True, RunnerSummary(False, {
            'stage': 'interrupted', 'error': 'received signal',
        }), 'failure', id='interrupted',
    ),
    pytest.param(
        1, True, RunnerSummary(False, ARMING_ERR), 'failure',
        id='armingFailureButArmed',
    ),
    pytest.param(
        0, False, RunnerSummary(False, ARMING_ERR), 'failure',
        id='armingFailureWithSuccess',
    ),
    pytest.param(
        1, False, RunnerSummary(False, ARMING_ERR, DEADLINE_ERR), 'failure',
        id='armingAndDetectionErrors',
    ),
    pytest.param(1, False, RunnerSummary(False), 'failure', id='noStageError'),
    pytest.param(
        1, True, RunnerSummary('false', DEADLINE_ERR), 'failure',
        id='okNotBoolean',
    ),
])
def test__RunnerOutcome_ClassifiesOnlyVerifiedEvidence(
    exitStat: int,
    isReady: bool,
    summary: object,
    expected: str,
) -> None:
    assert (MUT._RunnerOutcome(
        exitStat, isReady, summary, ('synthetic-ns', 'vm-one', runnerRunID),
        '3600',
    ) == expected)


def test__RunnerOutcome_FailsWithoutARunID() -> None:
    assert (MUT._RunnerOutcome(
        1, True, RunnerSummary(False, DEADLINE_ERR, runId=None),
        ('synthetic-ns', 'vm-one', None), '3600',
    ) == 'failure')


def test_WatchByRunner_RefusesWhatItCannotPin(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    context.pinKubeCfg.return_value = None
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        'Cannot bind the runner to the approved cluster: the current context '
        'of the kubeconfig `/synthetic/kubeconfig` changed, has no single '
        'user, or uses a setting the per-run kubeconfig does not support '
        '(e.g. `auth-provider`).'
    ))
    context.boundary.commandFactory.assert_not_called()
    AssertPinRemoved(context)


def test_WatchByRunner_RefusesWithoutAPrivateDir(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    err = PermissionError('synthetic')
    context.mkdtemp.side_effect = err
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        f'Cannot create a private kubeconfig dir.: {err!r}.'
    ))
    assert (raised.value.__cause__ is err)
    context.pinKubeCfg.assert_not_called()
    context.boundary.commandFactory.assert_not_called()
    context.rmtree.assert_not_called()


def test_WatchByRunner_RefusesAPinPathItCannotListInKubeconfig(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    context.mkdtemp.return_value = '/synthetic/pin:dir'
    with pytest.raises(MUT.RunnerWatchRefused) as raised:
        context.bsodDet.WatchByRunner('vm-one')
    assert (str(raised.value) == (
        'The private kubeconfig path `/synthetic/pin:dir/kubeconfig` cannot '
        'be listed in `KUBECONFIG` (it holds `:`): set `TMPDIR` to a dir. '
        'without it.'
    ))
    context.pinKubeCfg.assert_not_called()
    context.boundary.commandFactory.assert_not_called()
    AssertPinRemoved(context, '/synthetic/pin:dir')


@pytest.mark.parametrize('digest', [
    pytest.param('other-digest', id='changed'),
    pytest.param(None, id='removed'),
])
def test_WatchByRunner_FailsARunWhosePinChangedDuringIt(
    runnerContext: SimpleNamespace,
    digest: str | None,
) -> None:
    context = runnerContext
    context.fileDigest.return_value = digest
    result = context.bsodDet.WatchByRunner('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.runnerOutcome.assert_not_called()
    assert ((result.runID, result.outcome) == (runnerRunID, 'failure'))
    context.boundary.logs.warning.assert_called_once_with(
        'The per-run kubeconfig that bound the runner to the approved '
        'cluster changed or became unavailable during the run: its outcome '
        'is not verified.'
    )
    AssertPinRemoved(context)


def test_WatchByRunner_RemovesThePinWhenTheRunRaises(
    runnerContext: SimpleNamespace,
) -> None:
    context = runnerContext
    context.boundary.commandRun.side_effect = RuntimeError('synthetic')
    with pytest.raises(RuntimeError):
        context.bsodDet.WatchByRunner('vm-one')
    AssertPinRemoved(context)


def test__ReadCurrentCluster_ReturnsTheCurrentContextAndCluster(
    kubeFileContext: SimpleNamespace,
) -> None:
    assert (MUT._ReadCurrentCluster('/synthetic/kubeconfig') == (
        'synthetic-ctx',
        {'cluster': 'synthetic-cluster', 'user': 'synthetic-user'},
        'synthetic-cluster',
        {'server': approvedServer},
    ))
    kubeFileContext.kubeFile.read_text.assert_called_once_with(
        encoding='utf-8',
    )
    kubeFileContext.safeLoad.assert_called_once_with('canned-kubeconfig-text')


@pytest.fixture(name='digestContext')
def DigestContext(
    testBoundaries: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    sha256 = mock.Mock(return_value=SimpleNamespace(
        hexdigest=mock.Mock(return_value='canned-digest'),
    ))
    monkeypatch.setattr(MUT, 'hashlib', SimpleNamespace(sha256=sha256))
    return SimpleNamespace(boundary=testBoundaries, sha256=sha256)


def test__FileDigest_HashesTheFileContent(
    digestContext: SimpleNamespace,
) -> None:
    path = digestContext.boundary.paths.Make(pinPath)
    path.read_bytes.return_value = b'canned-bytes'
    assert (MUT._FileDigest(path) == 'canned-digest')
    digestContext.sha256.assert_called_once_with(b'canned-bytes')


def test__FileDigest_ReturnsNoneForAnUnreadableFile(
    digestContext: SimpleNamespace,
) -> None:
    path = digestContext.boundary.paths.Make(pinPath)
    path.read_bytes.side_effect = FileNotFoundError('synthetic')
    assert (MUT._FileDigest(path) is None)
    digestContext.sha256.assert_not_called()


def PinSource(
    context: object = None,
    cluster: object = None,
    user: object = None,
    **changes: object,
) -> dict:
    '''A parsed synthetic kubeconfig (fake token only) with `changes`.'''
    return {
        'current-context': 'synthetic-ctx',
        'contexts': [{'name': 'synthetic-ctx', 'context': {
            'cluster': 'synthetic-cluster', 'user': 'synthetic-user',
            'namespace': 'synthetic-ns',
        } if (context is None) else context}],
        'clusters': [{'name': 'synthetic-cluster', 'cluster': {
            'server': approvedServer, 'certificate-authority-data': 'Q0E=',
        } if (cluster is None) else cluster}],
        'users': [{'name': 'synthetic-user', 'user': (
            {'token': 'synthetic-token'} if (user is None) else user
        )}],
        **changes,
    }


@pytest.fixture(name='pinContext')
def PinContext(
    digestContext: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    readKubeCfg = mock.Mock(return_value=PinSource())
    monkeypatch.setattr(MUT, '_ReadKubeCfg', readKubeCfg)
    safeDump = mock.Mock(return_value='canned-pin-text')
    monkeypatch.setattr(MUT, 'yaml', SimpleNamespace(
        safe_dump=safeDump, YAMLError=SyntheticYAMLError,
    ))
    monkeypatch.setattr(MUT, 'os', SimpleNamespace(path=os.path, sep='/'))
    pinFile = digestContext.boundary.paths.Make(pinPath)
    return SimpleNamespace(
        **vars(digestContext), readKubeCfg=readKubeCfg, safeDump=safeDump,
        pinFile=pinFile,
    )


def PinMapping(source: dict) -> dict:
    '''The per-run kubeconfig `_PinKubeCfg` writes for a `PinSource`.'''
    return {
        'apiVersion': 'v1',
        'kind': 'Config',
        'current-context': 'synthetic-ctx',
        'contexts': [source['contexts'][0]],
        'clusters': [source['clusters'][0]],
        'users': [source['users'][0]],
    }


@pytest.mark.parametrize(('stanza', 'key', 'value', 'expected'), [
    pytest.param(None, None, None, None, id='noPath'),
    pytest.param(
        'cluster', 'certificate-authority', 'ca.crt', '/synthetic/ca.crt',
        id='caRelative',
    ),
    pytest.param(
        'cluster', 'certificate-authority', '../pki/./ca.crt', '/pki/ca.crt',
        id='caRelativeUp',
    ),
    pytest.param(
        'cluster', 'certificate-authority', '/etc/pki/ca.crt',
        '/etc/pki/ca.crt', id='caAbsolute',
    ),
    pytest.param('cluster', 'certificate-authority', '', '', id='caEmpty'),
    pytest.param('cluster', 'certificate-authority', 7, 7, id='caNotString'),
    pytest.param(
        'user', 'client-certificate', 'certs/client.crt',
        '/synthetic/certs/client.crt', id='clientCertRelative',
    ),
    pytest.param(
        'user', 'client-key', 'client.key', '/synthetic/client.key',
        id='clientKeyRelative',
    ),
    pytest.param(
        'user', 'tokenFile', 'token', '/synthetic/token',
        id='tokenFileRelative',
    ),
    pytest.param(
        'exec', 'command', './bin/get-token', '/synthetic/bin/get-token',
        id='execRelativePath',
    ),
    # A command without a path separator is looked up in `PATH`.
    pytest.param('exec', 'command', 'get-token', 'get-token', id='execInPath'),
    pytest.param(
        'exec', 'command', '/usr/bin/get-token', '/usr/bin/get-token',
        id='execAbsolute',
    ),
])
def test__PinKubeCfg_WritesOnlyTheCurrentContextClusterAndUser(
    pinContext: SimpleNamespace,
    stanza: str | None,
    key: str | None,
    value: object,
    expected: object,
) -> None:
    context = pinContext
    (source, written) = (PinSource(), PinSource())
    if (stanza == 'cluster'):
        source['clusters'][0]['cluster'][key] = value
        written['clusters'][0]['cluster'][key] = expected
    if (stanza == 'user'):
        source['users'][0]['user'][key] = value
        written['users'][0]['user'][key] = expected
    if (stanza == 'exec'):
        source['users'][0]['user']['exec'] = {
            'apiVersion': 'client.authentication.k8s.io/v1', key: value,
        }
        written['users'][0]['user']['exec'] = {
            'apiVersion': 'client.authentication.k8s.io/v1', key: expected,
        }
    sourceCopy = copy.deepcopy(source)
    context.readKubeCfg.return_value = source
    assert (MUT._PinKubeCfg('/synthetic/kubeconfig', approvedServer,
                            context.pinFile) == 'canned-digest')
    context.readKubeCfg.assert_called_once_with('/synthetic/kubeconfig')
    # Only the current context, its cluster and its user: nothing else of
    #   `kCfg`, which the runner never reads.
    context.safeDump.assert_called_once_with(
        PinMapping(written), sort_keys=False,
    )
    assert (source == sourceCopy)
    context.pinFile.touch.assert_called_once_with(mode=0o600, exist_ok=False)
    context.pinFile.write_text.assert_called_once_with(
        'canned-pin-text', encoding='utf-8',
    )
    context.sha256.assert_called_once_with(b'canned-pin-text')


@pytest.mark.parametrize('source', [
    pytest.param(None, id='unresolved'),
    pytest.param(PinSource(cluster={
        'server': 'https://api.other.example:6443',
    }), id='otherServer'),
    pytest.param(PinSource(context={
        'cluster': 'synthetic-cluster',
    }), id='noUserName'),
    pytest.param(PinSource(users=[]), id='noUser'),
    pytest.param(PinSource(users=[
        {'name': 'synthetic-user', 'user': {'token': 'synthetic-token'}},
        {'name': 'synthetic-user', 'user': {'token': 'synthetic-token'}},
    ]), id='twoUsers'),
    pytest.param(PinSource(user='synthetic-token'), id='userNotMapping'),
    # It writes refreshed tokens back to the file that holds it.
    pytest.param(PinSource(user={'auth-provider': {
        'name': 'oidc', 'config': {'id-token': 'synthetic-token'},
    }}), id='authProvider'),
    pytest.param(
        PinSource(user={'token': 'synthetic-token', 'unknown': 'x'}),
        id='unknownUserKey',
    ),
    pytest.param(PinSource(cluster={
        'server': approvedServer, 'unknown': 'x',
    }), id='unknownClusterKey'),
    pytest.param(PinSource(context={
        'cluster': 'synthetic-cluster', 'user': 'synthetic-user',
        'unknown': 'x',
    }), id='unknownContextKey'),
    pytest.param(PinSource(user={'exec': 'get-token'}), id='execNotMapping'),
    pytest.param(PinSource(user={'exec': {
        'command': 'get-token', 'unknown': 'x',
    }}), id='unknownExecKey'),
])
def test__PinKubeCfg_WritesNothingForAnUnsupportedConfiguration(
    pinContext: SimpleNamespace,
    source: dict | None,
) -> None:
    context = pinContext
    context.readKubeCfg.return_value = source
    assert (MUT._PinKubeCfg('/synthetic/kubeconfig', approvedServer,
                            context.pinFile) is None)
    context.safeDump.assert_not_called()
    context.pinFile.touch.assert_not_called()


@pytest.mark.parametrize('failure', [
    pytest.param('dump', id='notDumpable'),
    pytest.param('touch', id='exists'),
    pytest.param('write', id='unwritable'),
])
def test__PinKubeCfg_ReturnsNoneWhenItCannotWrite(
    pinContext: SimpleNamespace,
    failure: str,
) -> None:
    context = pinContext
    if (failure == 'dump'):
        context.safeDump.side_effect = SyntheticYAMLError('synthetic')
    if (failure == 'touch'):
        context.pinFile.touch.side_effect = FileExistsError('synthetic')
    if (failure == 'write'):
        context.pinFile.write_text.side_effect = PermissionError('synthetic')
    assert (MUT._PinKubeCfg('/synthetic/kubeconfig', approvedServer,
                            context.pinFile) is None)
    context.sha256.assert_not_called()
