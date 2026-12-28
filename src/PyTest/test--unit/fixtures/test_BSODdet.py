import dataclasses
from datetime import timezone
import importlib
import json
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
    })
    access = mock.Mock(return_value=True)
    monkeypatch.setattr(MUT, 'os', SimpleNamespace(
        environ=boundary.environ, access=access, X_OK=mock.sentinel.X_OK,
    ))
    readSummary = mock.Mock(return_value=(boundary.summary, None))
    monkeypatch.setattr(MUT, '_ReadSummary', readSummary)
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
        runner=runner, artRoot=artRoot,
    )


def ExpectedRunnerEnv(**settings: str) -> dict[str, str]:
    return {
        'PATH': '/synthetic/bin',
        'HOME': '/synthetic/home',
        MUT._BD__RUNNER_OPT_IN_ENV: 'synthetic-ns/vm-one',
        'BSOD_DET__NAMESPACE': 'synthetic-ns',
        'BSOD_DET__VM__NAME': 'vm-one',
        'BSOD_DET__ARMED__TIMEOUT': '3600',
        'BSOD_DET__EVIDENCE__DIR': '/synthetic/evidence',
        'KUBECONFIG': '/synthetic/kubeconfig',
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
        return boundary.cmdRes

    boundary.commandRun.side_effect = Run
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
    assert (boundary.namedDict.call_args_list[-1] == mock.call(
        result=boundary.cmdRes,
        runID=runnerRunID,
        outDir=outDir,
        summary=boundary.summary,
        summaryErr=None,
    ))
    assert (result.runID == runnerRunID)
    assert (result.outDir is outDir)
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
    assert (context.boundary.environ == environ)
    assert (context.detCfg.bsodDetEnv == configured)
    assert (context.detCfg.timeout == SimpleNamespace(armed='7200'))


def AssertStartedNothing(context: SimpleNamespace) -> None:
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
    result = context.bsodDet.WatchByRunner('vm-one')
    context.boundary.commandRun.assert_called_once()
    context.readSummary.assert_not_called()
    assert (context.boundary.namedDict.call_args_list[-1] == mock.call(
        result=context.boundary.cmdRes,
        runID=None,
        outDir=None,
        summary=None,
        summaryErr=None,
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
