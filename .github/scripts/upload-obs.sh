#!/bin/bash -e
# Replaces the sources of the Lutris package on the OpenSUSE Build Service
# with the ones built by `make -f packaging/Makefile obs-source`. OBS then
# rebuilds the package for every repository of the project.
#
# The package must hold exactly one .dsc: with several of them OBS cannot
# pick a recipe and marks every Debian-like repository as "excluded". So
# the sources of the previous release are removed in the same commit.
#
# It runs from the publish-obs.yml workflow and from a developer machine
# (`make -f packaging/Makefile upload-obs`).
#
# The following environment variables are optional and will override
# default values.
#
#   OBS_USERNAME / OBS_PASSWORD
#       The OBS account to commit with. When both are set, a temporary
#       osc configuration is written for this run. When they are not,
#       the osc configuration of the machine is used.
#
#   OBS_APIURL
#       The OBS API to talk to.
#
#   OBS_PROJECT / OBS_PACKAGE
#       The OBS project and package to update.
#
#   OBS_BUILD_DIR
#       The folder holding the .dsc and the tarball, relative to the
#       repository root.
#
#   CODEBASE_ROOT
#       The absolute real path to the git repository root directory.
#
#   LUTRIS_VERSION
#       The version of Lutris being uploaded.
#       Ex. "0.5.23"
#
#   OBS_DRY_RUN
#       Set to 1 to stop before the commit and only show what would change.
#

OBS_APIURL="${OBS_APIURL:-https://api.opensuse.org}"
OBS_PROJECT="${OBS_PROJECT:-home:strycore:lutris}"
OBS_PACKAGE="${OBS_PACKAGE:-lutris}"
OBS_BUILD_DIR="${OBS_BUILD_DIR:-build/obs}"

# Go three directories up to get the codebase root path.
if [[ -z $CODEBASE_ROOT ]]; then
    CODEBASE_ROOT="$(dirname "$(dirname "$(dirname "$(readlink -f "$0")")")")"
fi

# Get the base Lutris version in the same way that the Makefile does.
if [[ -z $LUTRIS_VERSION ]]; then
    LUTRIS_VERSION="$(grep "__version__" "${CODEBASE_ROOT}/lutris/__init__.py" | cut -d" " -f 3 | sed 's|"\(.*\)"|\1|')"
fi

SPEC_FILE="${CODEBASE_ROOT}/packaging/lutris.spec"
DSC_FILE="${CODEBASE_ROOT}/${OBS_BUILD_DIR}/lutris_${LUTRIS_VERSION}.dsc"
TARBALL="${CODEBASE_ROOT}/${OBS_BUILD_DIR}/lutris_${LUTRIS_VERSION}.tar.xz"

for source_file in "${SPEC_FILE}" "${DSC_FILE}" "${TARBALL}"; do
    if [[ ! -s ${source_file} ]]; then
        echo "Error: ${source_file} is missing; run 'make -f packaging/Makefile obs-source' first."
        exit 255
    fi
done

# The spec is uploaded as it is in the tree, so it has to describe the
# version of the tarball that goes with it.
if ! grep -qE "^Version:[[:space:]]+${LUTRIS_VERSION//./\\.}\$" "${SPEC_FILE}"; then
    echo "Error: ${SPEC_FILE} is not at version ${LUTRIS_VERSION}."
    exit 255
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT

# A configuration of our own keeps the credentials out of the home folder
# and out of the command lines; it is removed with the work folder.
if [[ -n $OBS_USERNAME && -n $OBS_PASSWORD ]]; then
    export OSC_CONFIG="${WORK_DIR}/oscrc"
    (
        umask 077
        cat > "${OSC_CONFIG}" <<EOF
[general]
apiurl = ${OBS_APIURL}

[${OBS_APIURL}]
user = ${OBS_USERNAME}
pass = ${OBS_PASSWORD}
credentials_mgr_class = osc.credentials.PlaintextConfigFileCredentialsManager
EOF
    )
    unset OBS_PASSWORD
fi

echo "::group::Checking out ${OBS_PROJECT}/${OBS_PACKAGE}"
cd "${WORK_DIR}"
osc -A "${OBS_APIURL}" checkout "${OBS_PROJECT}" "${OBS_PACKAGE}"
cd "${OBS_PROJECT}/${OBS_PACKAGE}"
echo "::endgroup::"

echo "::group::Replacing the sources with Lutris ${LUTRIS_VERSION}"
# Drop every source package of an earlier upload, whatever its version.
find . -maxdepth 1 -type f \
    \( -name '*.dsc' -o -name '*.tar.xz' -o -name '*.changes' -o -name '*.buildinfo' \) \
    -delete
cp "${SPEC_FILE}" "${DSC_FILE}" "${TARBALL}" .
osc addremove
osc status
echo "::endgroup::"

if [[ -z "$(osc status)" ]]; then
    echo "${OBS_PROJECT}/${OBS_PACKAGE} already has these sources; nothing to commit."
    exit 0
fi

if [[ ${OBS_DRY_RUN} = 1 ]]; then
    echo "OBS_DRY_RUN is set; not committing."
    exit 0
fi

osc commit -m "Release ${LUTRIS_VERSION}"
echo "Committed Lutris ${LUTRIS_VERSION} to ${OBS_PROJECT}/${OBS_PACKAGE}."
echo "Build results: https://build.opensuse.org/package/show/${OBS_PROJECT}/${OBS_PACKAGE}"
