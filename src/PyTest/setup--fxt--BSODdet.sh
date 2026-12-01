#!/bin/bash
# Install the BSOD Detector for the `fxtBSODdet` Fixture.
#
# Download the public source branch archive (no authentication) and extract
#   only its `apps/bsod-detector` sub-tree, without the crash injector
#   (`src/scripts/crash-injector/`), into the Fixture install path. Relative
#   paths are resolved from this script directory. No dependency is installed.
#
# Arg.:
#   mode    Policy if existing installation exist.
#           Supported values:
#             -1:   Skip it (default).
#              0:   Keep the existing installation (it has no dependencies to
#                   re-install).
#              1:   Force a clean install. The existing installation is only
#                   replaced after the new one is extracted and verified.
#
# Env. Var.:
#   IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET
#       BSOD Detector install path (default: `vendor/bsodDet`).
typeset _scrName="${BASH_SOURCE[0]##*/}"
typeset _scrPath="$(p="${BASH_SOURCE[0]}"; [ "${p:0:1}" = / ] || p="./${p}"; CDPATH= \command cd -L -- "${p%/*}/" 2> /dev/null;\command pwd -L)"
set -euxo pipefail; shopt -s inherit_errexit

typeset -i mode="${1:--1}"; (($#)) && shift

typeset srcRepo='RedHatQE_OpenShift-LP-QE--Tools'
typeset srcRef='feat/add-bsod-detector'
typeset srcURL="https://github.com/redhat-chai-bot/${srcRepo}"
# GitHub prefixes each archive member with `<srcRepo>-<srcRef>` (with `/`
#   replaced by `-`), so the sub-tree member has 3 leading path components
#   (`<prefix>/apps/bsod-detector`) to strip.
typeset subTree="${srcRepo}-${srcRef//\//-}/apps/bsod-detector"
typeset watchScr='src/scripts/host/watch-crash.sh'
typeset instPath=\
"${IENG_PYTEST____FXT__BSODDET____DEF_FXT_CFG__ROOTPATH_BSODDET:-\
${_scrPath}/vendor/bsodDet}"
typeset -i doInst=1 doClean=0

case ${mode} in (-1|0|1);; (*)false;; esac

instPath="${instPath%/}"
[ "${instPath::1}" = / ] || instPath="${_scrPath}/${instPath}"
{ [ -e "${instPath}" ] && [ -d "${instPath}" ]; } && {
    case ${mode} in
      (-1|0)    doInst=0;;
      (1)       doClean=1;;
    esac
}
((doInst)) && (
    # Extract into a temp. dir., verify it, then rename it into place, so a
    #   failed download, extraction or verification never leaves a partial
    #   install behind, nor removes the existing one.
    typeset tmpDir=
    trap 'rm -rf -- "${tmpDir}"' EXIT
    mkdir -p -- "${instPath%/*}"
    tmpDir="$(mktemp -d -- "${instPath}.tmp.XXXXXX")"
    {
        curl -fsSL "${srcURL}/archive/refs/heads/${srcRef}.tar.gz" |
        tar -xzf - --strip-components=3 -C "${tmpDir}/" \
            --exclude="${subTree}/src/scripts/crash-injector" \
            "${subTree}"
    }
    [ -f "${tmpDir}/${watchScr}" ]
    [ -x "${tmpDir}/${watchScr}" ]
    [ ! -e "${tmpDir}/src/scripts/crash-injector" ]
    # No trailing `/`: for a symbolic link, only the link is removed.
    ((doClean)) && rm -rf -- "${instPath:?}"
    mv -T -- "${tmpDir}" "${instPath}"
true )

true
