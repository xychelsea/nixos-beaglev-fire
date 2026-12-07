# shellcheck shell=bash disable=SC1090,SC2034,SC2154  # U-Boot variables shared with the sourced script
# Bash substitutes for U-Boot commands. Exercise the script's command ordering
# and failure gates; this does not emulate U-Boot or hardware memory behavior.
setenv() { printf -v "$1" '%s' "${*:2}"; }
load() { echo "LOAD $*"; test "$failure" != load; }
bootm() {
    echo "BOOTM $*"
    test "$failure" != "$1" || return 1
    if test "$1" = go; then
        echo "ARGS $bootargs"
        exit 0
    fi
}
fdt() {
    echo "FDT $*"
    test "$failure" != fdt || return 1
    if test "$1 $2" = 'get size'; then
        test "$failure" != missing-mac || return 1
        nixos_mac_size=6
    fi
}
run() { echo "RUN $*: $nixos_overlay_cmd"; test "$failure" != overlays; }
setexpr() { printf -v "$1" '%x' "$(($2 + $4))"; }

nixos_fit_addr=0x90000000
nixos_bootpart=0:2
nixos_fdt_size=0x10000
no_of_overlays=2
bootargs='root=/dev/mmcblk0p3 init=/old/init'
failure=$2
if test "$failure" = missing-address; then unset nixos_fit_addr; fi
if test "$failure" = legacy; then
    icicle_mac_addr0='[00 11 22 33 44 55]'
    icicle_mac_addr1='[00 11 22 33 44 66]'
fi
if test "$failure" = missing-overlays; then unset no_of_overlays; fi
source "$1"
