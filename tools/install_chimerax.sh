#!/bin/bash
# Copyright (c) 2026, Kyle Dent
# SPDX-License-Identifier: Apache-2.0
#
# Install UCSF ChimeraX for one user, into one directory, without root and
# without writing anything in the home directory.
#
#   ./install_chimerax.sh --accept-license                 # into ./chimerax-1.12
#   ./install_chimerax.sh --package FILE.deb|FILE.rpm      # from a file you downloaded
#   ./install_chimerax.sh --help
#
# Two ways of installing, chosen from the operating system:
#
#   native     the vendor's package is unpacked into the directory (no package
#              manager).  Only where the vendor builds for the system:
#              RHEL/Rocky/Alma 9 and 10, Ubuntu 22.04 and 24.04.
#   container  for every other system (RHEL 8 above all: ChimeraX 1.11 was the
#              last release built for it).  An Apptainer image of Ubuntu 22.04
#              with ChimeraX installed inside is built in the directory.
#
# Either way the result is  <prefix>/bin/chimerax , a launcher that keeps
# ChimeraX's settings, cache and installed bundles in <prefix>/userdata.
#
# ChimeraX is under the UCSF ChimeraX Non-Commercial Software License.  This
# script downloads it only when you pass --accept-license, which submits the
# licence form on your behalf.  Read the licence first (printed by --help).
set -euo pipefail

SITE="https://www.cgl.ucsf.edu"
GET="${SITE}/chimerax/cgi-bin/secure/chimerax-get.py"
RELEASES="${SITE}/chimerax/data/release-info/production.json"
AGENT="Mozilla/5.0 (X11; Linux x86_64) install_chimerax.sh"

VERSION="1.12"
PREFIX=""
METHOD="auto"
PACKAGE=""
ACCEPT=0
BASE_IMAGE="ubuntu:22.04"
BUILD_DIR=""
SMOKE=1

say()  { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<EOF
Usage: install_chimerax.sh [options]

  --prefix DIR        where to install (default: ./chimerax-<version>)
  --version V         ChimeraX version (default: ${VERSION})
  --method M          auto (default), native or container
  --package FILE      use this downloaded .deb or .rpm instead of downloading
  --accept-license    you have read and accept the UCSF ChimeraX Non-Commercial
                      Software License; needed for the script to download
  --build-dir DIR     scratch space for the container build.  It must be on
                      a local disk and allow programs to run from it.
                      Default: <prefix>/.build, or, when the prefix is on a
                      network file system, a local directory the script finds
                      (/scratch/<you>, /scratch, /tmp, /var/tmp, /dev/shm).
  --base-image IMG    container base (default: ${BASE_IMAGE})
  --no-test           do not start ChimeraX once at the end
  -h, --help          this text

Licence: ${GET}?file=<version>/ubuntu-22.04/...
         (also https://www.cgl.ucsf.edu/chimerax/docs/licensing.html)
Non-commercial use only; commercial use needs a separate licence from UCSF.

Which package the script needs, if you download it yourself from
https://www.cgl.ucsf.edu/chimerax/download.html :
  RHEL/Rocky/Alma 9     ucsf-chimerax-<version>-1.el9.x86_64.rpm
  RHEL/Rocky/Alma 10    ucsf-chimerax-<version>-1.el10.x86_64.rpm
  Ubuntu 22.04          ucsf-chimerax_<version>ubuntu22.04_amd64.deb
  Ubuntu 24.04          ucsf-chimerax_<version>ubuntu24.04_amd64.deb
  anything else         the Ubuntu 22.04 .deb (it goes inside the container)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix)         PREFIX="${2:?--prefix needs a directory}"; shift 2 ;;
        --version)        VERSION="${2:?--version needs a value}"; shift 2 ;;
        --method)         METHOD="${2:?--method needs a value}"; shift 2 ;;
        --package)        PACKAGE="${2:?--package needs a file}"; shift 2 ;;
        --accept-license|--accept-licence) ACCEPT=1; shift ;;
        --build-dir)      BUILD_DIR="${2:?--build-dir needs a directory}"; shift 2 ;;
        --base-image)     BASE_IMAGE="${2:?--base-image needs a value}"; shift 2 ;;
        --no-test)        SMOKE=0; shift ;;
        -h|--help)        usage; exit 0 ;;
        *)                die "unknown option: $1 (try --help)" ;;
    esac
done
case "${METHOD}" in auto|native|container) ;; *) die "--method must be auto, native or container" ;; esac
[ "$(uname -m)" = "x86_64" ] || die "only x86_64 is handled here (this is $(uname -m))"

# ---------------------------------------------------------------- the system
OS_ID=""; OS_VER=""
if [ -r /etc/os-release ]; then
    OS_ID="$(. /etc/os-release; printf '%s' "${ID:-}")"
    OS_VER="$(. /etc/os-release; printf '%s' "${VERSION_ID:-}")"
fi
GLIBC="$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}')"

# The vendor's build for this system, or nothing.
native_flavour() {
    case "${OS_ID}" in
        ubuntu)
            case "${OS_VER}" in 22.04) echo ubuntu22.04 ;; 24.04) echo ubuntu24.04 ;; esac ;;
        rhel|rocky|almalinux|centos|ol)
            case "${OS_VER%%.*}" in 9) echo el9 ;; 10) echo el10 ;; esac ;;
    esac
}

RUNTIME="$(command -v apptainer 2>/dev/null || command -v singularity 2>/dev/null || true)"
FLAVOUR="$(native_flavour)"
if [ "${METHOD}" = "auto" ]; then
    if [ -n "${FLAVOUR}" ]; then METHOD="native"; else METHOD="container"; fi
fi
if [ "${METHOD}" = "native" ] && [ -z "${FLAVOUR}" ]; then
    # asked for explicitly on a system the vendor does not build for
    if [ -n "${PACKAGE}" ]; then
        case "${PACKAGE}" in
            *el10*) FLAVOUR=el10 ;; *el9*) FLAVOUR=el9 ;;
            *ubuntu24.04*) FLAVOUR=ubuntu24.04 ;; *) FLAVOUR=ubuntu22.04 ;;
        esac
        warn "no ChimeraX ${VERSION} build exists for ${OS_ID:-this system} ${OS_VER}; unpacking ${FLAVOUR} as asked (glibc here is ${GLIBC:-unknown})"
    else
        die "no ChimeraX ${VERSION} build exists for ${OS_ID:-this system} ${OS_VER} (glibc ${GLIBC:-unknown}). Use --method container."
    fi
fi
if [ "${METHOD}" = "container" ]; then
    FLAVOUR="ubuntu22.04"
    [ -n "${RUNTIME}" ] || die "the container method needs apptainer (or singularity) on the PATH. On a module system try: module load apptainer"
fi

# Package path on the download server for a flavour.
flavour_file() {
    local series
    series="$(printf '%s' "${VERSION}" | cut -d. -f1,2)"
    case "$1" in
        el9)         echo "${series}/centos-9/ucsf-chimerax-${VERSION}-1.el9.x86_64.rpm" ;;
        el10)        echo "${series}/centos-10/ucsf-chimerax-${VERSION}-1.el10.x86_64.rpm" ;;
        ubuntu22.04) echo "${series}/ubuntu-22.04/ucsf-chimerax_${VERSION}ubuntu22.04_amd64.deb" ;;
        ubuntu24.04) echo "${series}/ubuntu-24.04/ucsf-chimerax_${VERSION}ubuntu24.04_amd64.deb" ;;
        *)           die "no package known for flavour '$1'" ;;
    esac
}
REMOTE="$(flavour_file "${FLAVOUR}")"

# ------------------------------------------------------------------ the prefix
[ -n "${PREFIX}" ] || PREFIX="${PWD}/chimerax-${VERSION}"
mkdir -p "${PREFIX}"
PREFIX="$(cd "${PREFIX}" && pwd -P)"
case "${PREFIX}/" in
    "$(cd "${HOME}" 2>/dev/null && pwd -P)"/*) warn "the prefix ${PREFIX} is inside your home directory" ;;
esac
[ -e "${PREFIX}/bin/chimerax" ] && die "${PREFIX}/bin/chimerax already exists. Choose another --prefix, or move the old install away first."

# The container build unpacks a system image, which network file systems
# (GPFS, NFS, Lustre, ...) refuse: they cannot store the file attributes it
# sets.  When the prefix is on one, find a local directory for the build.
is_network_fs() {
    case "$(stat -f -c %T "$1" 2>/dev/null)" in
        gpfs|nfs*|lustre|cifs|smb*|fuse*|beegfs|ceph|afs|panfs|pvfs2|9p) return 0 ;;
    esac
    return 1
}
usable_build_parent() {  # local, writable, programs may run from it, 6 GB free
    local d="$1" probe free
    [ -d "${d}" ] && [ -w "${d}" ] || return 1
    is_network_fs "${d}" && return 1
    free="$(df -Pk "${d}" 2>/dev/null | awk 'NR==2 {print $4}')"
    [ "${free:-0}" -ge 6000000 ] || return 1
    probe="${d}/.install_chimerax_probe.$$"
    printf '#!/bin/sh\nexit 0\n' > "${probe}" 2>/dev/null && chmod +x "${probe}" || return 1
    if "${probe}" 2>/dev/null; then rm -f "${probe}"; return 0; fi
    rm -f "${probe}"; return 1
}
BUILD_DIR_PICKED=0
if [ -z "${BUILD_DIR}" ] && [ "${METHOD}" = "container" ] && is_network_fs "${PREFIX}"; then
    me="$(id -un)"
    for cand in "/scratch/${me}" /scratch "/tmp/${me}" /tmp /var/tmp /dev/shm; do
        if usable_build_parent "${cand}"; then
            BUILD_DIR="${cand}/chimerax-build-${me}"
            BUILD_DIR_PICKED=1
            break
        fi
    done
    [ -n "${BUILD_DIR}" ] || die "${PREFIX} is on a network file system ($(stat -f -c %T "${PREFIX}")), where the container image cannot be built, and no local directory with 6 GB free that allows programs to run was found. Pass --build-dir with one."
fi
BUILD_DIR="${BUILD_DIR:-${PREFIX}/.build}"
mkdir -p "${BUILD_DIR}/tmp" "${PREFIX}/download" "${PREFIX}/bin" "${PREFIX}/userdata"
BUILD_DIR="$(cd "${BUILD_DIR}" && pwd -P)"
# Nothing the tools below write by default may land in the home directory or /tmp.
export TMPDIR="${BUILD_DIR}/tmp"
export XDG_CACHE_HOME="${BUILD_DIR}/xdg-cache" XDG_CONFIG_HOME="${BUILD_DIR}/xdg-config" XDG_DATA_HOME="${BUILD_DIR}/xdg-data"

say "ChimeraX ${VERSION}: ${METHOD} install (${FLAVOUR} package) into ${PREFIX}"
say "system: ${OS_ID:-unknown} ${OS_VER:-} glibc ${GLIBC:-unknown}"
if [ "${BUILD_DIR_PICKED}" = "1" ]; then
    say "the prefix is on a network file system; building in ${BUILD_DIR} instead"
fi

# ----------------------------------------------------------------- the package
sha_expected() {  # the sha256 the release list gives for ${REMOTE}, or nothing
    curl -q -fsS -A "${AGENT}" "${RELEASES}" 2>/dev/null \
        | awk -v link="${REMOTE}" '
            index($0, "\"link\"") && index($0, link) { hit = 1; next }
            hit && index($0, "\"sha256\"") { gsub(/[^0-9a-f]/, "", $2); print $2; exit }
            hit && index($0, "\"link\"") { exit }' || true
}

check_package() {  # refuse a web page saved under a package name
    local f="$1" magic
    [ -s "${f}" ] || die "${f} is empty"
    magic="$(head -c 8 "${f}" | od -An -c | tr -d ' \n')"
    case "${f}" in
        *.deb) [ "${magic}" = '!<arch>\n' ] || die "${f} is not a .deb package (a web page, perhaps: the licence was not accepted)" ;;
        *.rpm) [ "$(head -c 4 "${f}" | od -An -tx1 | tr -d ' \n')" = "edabeedb" ] || die "${f} is not an .rpm package" ;;
        *)     die "${f}: expected a .deb or .rpm file" ;;
    esac
}

if [ -n "${PACKAGE}" ]; then
    [ -f "${PACKAGE}" ] || die "no such file: ${PACKAGE}"
    PACKAGE="$(cd "$(dirname "${PACKAGE}")" && pwd -P)/$(basename "${PACKAGE}")"
    case "${METHOD}:${PACKAGE}" in
        container:*.deb|native:*.deb|native:*.rpm) ;;
        container:*) die "the container method needs the Ubuntu 22.04 .deb, not $(basename "${PACKAGE}")" ;;
    esac
else
    if [ "${ACCEPT}" != "1" ]; then
        cat >&2 <<EOF

ChimeraX is distributed under the UCSF ChimeraX Non-Commercial Software License
(non-commercial use only).  Read it here:

    ${GET}?file=${REMOTE}

Then either run this script again with  --accept-license  (the script submits
the form's "Accept" for you and downloads the package), or press Accept in a
browser, save the file, and run this script with  --package <that file> .
EOF
        exit 3
    fi
    PACKAGE="${PREFIX}/download/$(basename "${REMOTE}")"
    if [ -s "${PACKAGE}" ]; then
        say "using the package already downloaded: ${PACKAGE}"
    else
        say "accepting the licence and asking for ${REMOTE}"
        reply="$(curl -q -fsS -A "${AGENT}" --data-urlencode "file=${REMOTE}" --data "choice=Accept" "${GET}")" \
            || die "the download server refused the request"
        # The reply is a page that redirects to a time-limited address.
        url="$(printf '%s' "${reply}" | grep -oiE 'url=[^"'"'"'> ]+' | head -n 1 | cut -d= -f2- | sed 's/&amp;/\&/g')"
        [ -n "${url}" ] || die "the server's reply had no download address in it. Download the package in a browser and use --package. Reply began: $(printf '%s' "${reply}" | head -c 300)"
        case "${url}" in
            http://*|https://*) ;;
            /*) url="${SITE}${url}" ;;
            *)  url="${GET%/*}/${url}" ;;
        esac
        say "downloading (about 450 MB)"
        curl -q -fL -A "${AGENT}" --retry 3 -C - -o "${PACKAGE}.part" "${url}" || die "download failed; run again to resume"
        mv "${PACKAGE}.part" "${PACKAGE}"
    fi
fi
check_package "${PACKAGE}"

want="$(sha_expected)"
if [ -n "${want}" ] && [ "$(basename "${PACKAGE}")" = "$(basename "${REMOTE}")" ]; then
    have="$(sha256sum "${PACKAGE}" | awk '{print $1}')"
    [ "${have}" = "${want}" ] || die "checksum mismatch for ${PACKAGE}
  expected ${want}
  found    ${have}
Delete the file and run again."
    say "sha256 matches the release list"
else
    warn "no published checksum found for $(basename "${PACKAGE}"); not verified"
fi

# -------------------------------------------------------------------- launcher
# One launcher for both methods; MODE and TARGET are filled in below.  It finds
# the install from its own location, so the directory can be moved or copied.
write_launcher() {  # $1 mode, $2 path relative to the prefix
    cat > "${PREFIX}/bin/chimerax" <<EOF
#!/bin/bash
# UCSF ChimeraX ${VERSION}, installed by install_chimerax.sh ($(date -u +%Y-%m-%d), ${1}).
# Settings, cache and installed bundles are kept beside the install, not in the
# home directory.  CHIMERAX_USERDIR=<dir> keeps them somewhere else, which you
# need when the install is read-only for you (a shared copy).
MODE="${1}"
TARGET="${2}"
EOF
    cat >> "${PREFIX}/bin/chimerax" <<'EOF'
here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd -P)"
userdir="${CHIMERAX_USERDIR:-${here}/userdata}"
mkdir -p "${userdir}/data" "${userdir}/config" "${userdir}/cache" 2>/dev/null
if [ ! -w "${userdir}/data" ]; then
    echo "chimerax: cannot write ${userdir}; set CHIMERAX_USERDIR to a directory of your own" >&2
    exit 1
fi
export XDG_DATA_HOME="${userdir}/data"
export XDG_CONFIG_HOME="${userdir}/config"
export XDG_CACHE_HOME="${userdir}/cache"
export __GL_SHADER_DISK_CACHE_PATH="${userdir}/cache"   # NVIDIA's shader cache (else ~/.nv)
export MESA_SHADER_CACHE_DIR="${userdir}/cache"

if [ "${MODE}" = "native" ]; then
    exec "${here}/${TARGET}" "$@"
fi

runtime="$(command -v apptainer 2>/dev/null || command -v singularity 2>/dev/null)"
if [ -z "${runtime}" ]; then
    echo "chimerax: apptainer is not on the PATH (try: module load apptainer)" >&2
    exit 1
fi
args=(exec)
# Hardware OpenGL: the container must use the driver that runs the display.
# With an NVIDIA-driven display that means the host's NVIDIA libraries (--nv);
# on any other display --nv stops the window from opening.  CHIMERAX_NV=1 or 0
# overrides the guess.
use_nv() {
    case "${CHIMERAX_NV:-auto}" in 1|yes|on) return 0 ;; 0|no|off) return 1 ;; esac
    [ -e /proc/driver/nvidia/version ] || return 1
    local v f
    if [ -n "${DISPLAY:-}" ] && command -v glxinfo >/dev/null 2>&1; then
        v="$(glxinfo -B 2>/dev/null | grep -i 'OpenGL vendor')"
        case "${v}" in *NVIDIA*) return 0 ;; ?*) return 1 ;; esac
    fi
    # no glxinfo: an Intel or AMD graphics chip beside the NVIDIA card usually runs the display
    for f in /sys/class/drm/card*/device/vendor; do
        [ -r "${f}" ] || continue
        case "$(cat "${f}")" in 0x8086|0x1002) return 1 ;; esac
    done
    return 0
}
if use_nv; then args+=(--nv); fi
# The home and current directories are visible by default.  Make the install
# visible too, and every top-level directory of this machine that is not part
# of the operating system (data and scratch file systems); add more with
# CHIMERAX_BIND=/a,/b
binds=("${here}" "${userdir}" "/run/user/$(id -u)")
for d in /*; do
    case "${d}" in
        /bin|/boot|/dev|/etc|/home|/lib|/lib32|/lib64|/libx32|/lost+found|/opt|/proc|/root|/run|/sbin|/snap|/srv|/sys|/tmp|/usr|/var) ;;
        *) if [ -d "${d}" ] && [ ! -L "${d}" ]; then binds+=("${d}"); fi ;;
    esac
done
for d in "${binds[@]}" ${CHIMERAX_BIND//,/ }; do
    if [ -d "${d}" ]; then args+=(--bind "${d}"); fi
done
exec "${runtime}" "${args[@]}" "${here}/${TARGET}" chimerax "$@"
EOF
    chmod 755 "${PREFIX}/bin/chimerax"
}

# ---------------------------------------------------------------------- native
install_native() {
    local root="${PREFIX}/root" exe rel missing
    mkdir -p "${root}"
    say "unpacking $(basename "${PACKAGE}")"
    case "${PACKAGE}" in
        *.rpm)
            if command -v rpm2cpio >/dev/null 2>&1 && command -v cpio >/dev/null 2>&1; then
                ( cd "${root}" && rpm2cpio "${PACKAGE}" | cpio -idm --quiet )
            elif command -v bsdtar >/dev/null 2>&1; then
                bsdtar -xf "${PACKAGE}" -C "${root}"
            else
                die "need rpm2cpio and cpio, or bsdtar, to unpack an .rpm"
            fi ;;
        *.deb)
            if command -v dpkg-deb >/dev/null 2>&1; then
                dpkg-deb -x "${PACKAGE}" "${root}"
            elif command -v ar >/dev/null 2>&1; then
                local member
                member="$(ar t "${PACKAGE}" | grep '^data\.tar' | head -n 1)"
                [ -n "${member}" ] || die "no data archive inside ${PACKAGE}"
                ar p "${PACKAGE}" "${member}" | tar -x --auto-compress -f - -C "${root}" 2>/dev/null \
                    || ar p "${PACKAGE}" "${member}" | case "${member}" in
                           *.xz) tar -xJf - -C "${root}" ;; *.gz) tar -xzf - -C "${root}" ;;
                           *.zst) tar --zstd -xf - -C "${root}" ;; *) tar -xf - -C "${root}" ;;
                       esac
            elif command -v bsdtar >/dev/null 2>&1; then
                bsdtar -xOf "${PACKAGE}" 'data.tar.*' | bsdtar -xf - -C "${root}"
            else
                die "need dpkg-deb, ar or bsdtar to unpack a .deb"
            fi ;;
    esac
    exe="$(find "${root}" -type f -path '*/bin/ChimeraX' | head -n 1)"
    [ -n "${exe}" ] || die "no bin/ChimeraX found in the unpacked package under ${root}"
    rel="${exe#"${PREFIX}"/}"
    write_launcher native "${rel}"

    # The package's dependencies were not installed (that needs root); report
    # any system library the unpacked program cannot find.
    local app; app="$(dirname "$(dirname "${exe}")")"
    missing="$( { find "${app}/bin" -maxdepth 1 -type f; find "${app}/lib" -maxdepth 1 -name '*.so*' -type f;
                  find "${app}" -name 'libqxcb.so' -type f; } 2>/dev/null \
                | while read -r f; do LD_LIBRARY_PATH="${app}/lib" ldd "${f}" 2>/dev/null || true; done \
                | awk '/not found/ {print $1}' | sort -u || true )"
    if [ -n "${missing}" ]; then
        warn "system libraries ChimeraX needs and this machine lacks:"
        printf '    %s\n' ${missing} >&2
        warn "ask for the packages providing them, or use --method container"
    fi
}

# ------------------------------------------------------------------- container
install_container() {
    local sif="${PREFIX}/chimerax-${VERSION}.sif" def="${BUILD_DIR}/chimerax.def" probe
    # everything the build writes goes under the build directory
    export APPTAINER_CACHEDIR="${BUILD_DIR}/cache"    SINGULARITY_CACHEDIR="${BUILD_DIR}/cache"
    export APPTAINER_TMPDIR="${BUILD_DIR}/tmp"        SINGULARITY_TMPDIR="${BUILD_DIR}/tmp"
    export APPTAINER_CONFIGDIR="${BUILD_DIR}/config"  SINGULARITY_CONFIGDIR="${BUILD_DIR}/config"
    export PROOT_TMP_DIR="${BUILD_DIR}/tmp"           # proot ignores TMPDIR; /tmp is often noexec
    mkdir -p "${APPTAINER_CACHEDIR}" "${APPTAINER_CONFIGDIR}"

    probe="${BUILD_DIR}/tmp/.execprobe.$$"
    printf '#!/bin/sh\nexit 0\n' > "${probe}"; chmod +x "${probe}"
    if ! "${probe}" 2>/dev/null; then
        rm -f "${probe}"
        die "programs cannot be run from ${BUILD_DIR} (mounted noexec); pass --build-dir on another disk"
    fi
    rm -f "${probe}"

    cat > "${def}" <<EOF
Bootstrap: docker
From: ${BASE_IMAGE}

%files
    ${PACKAGE} /opt/chimerax.deb

%post
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y /opt/chimerax.deb libgl1 libegl1 libxcb-cursor0 ca-certificates
    apt-get clean
    rm -f /opt/chimerax.deb
    command -v chimerax

%environment
    export LC_ALL=C.UTF-8

%runscript
    exec chimerax "\$@"

%labels
    chimerax.version ${VERSION}
EOF
    if [ -s "${sif}" ]; then
        say "the image is already built, keeping it: ${sif}"
        write_launcher container "$(basename "${sif}")"
        return
    fi
    say "building the container image with $(basename "${RUNTIME}") (several minutes)"
    say "  build directory: ${BUILD_DIR}"
    if ! "${RUNTIME}" build --fakeroot "${sif}.part" "${def}"; then
        die "the image build failed (output above). Things to check: the machine can reach Docker Hub; ${BUILD_DIR} has about 5 GB free; apptainer allows --fakeroot for you. An error mentioning 'lsetxattr' or 'xattr' means ${BUILD_DIR} is on a file system that cannot hold the image while it is built: pass --build-dir with a directory on a local disk."
    fi
    mv "${sif}.part" "${sif}"
    write_launcher container "$(basename "${sif}")"
}

if [ "${METHOD}" = "native" ]; then install_native; else install_container; fi

# ------------------------------------------------------------------------ test
if [ "${SMOKE}" = "1" ]; then
    say "starting ChimeraX once without a window"
    if out="$("${PREFIX}/bin/chimerax" --nogui --exit --cmd version 2>&1)"; then
        printf '%s\n' "${out}" | grep -i 'chimerax' | head -n 3
    else
        printf '%s\n' "${out}" | tail -n 20 >&2
        die "ChimeraX did not start; see the lines above. The files are in ${PREFIX}."
    fi
fi

cat <<EOF

Installed.  Start it with:

    ${PREFIX}/bin/chimerax

or put it on the PATH for this shell:   export PATH="${PREFIX}/bin:\$PATH"

  settings, cache, bundles   ${PREFIX}/userdata
  downloaded package         ${PREFIX}/download   (may be deleted)
  build leftovers            ${BUILD_DIR}   (may be deleted)
EOF
