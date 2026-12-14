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
    if [[ -n $tree && $3 == bvf_* ]]; then
        # Reproduce the pinned U-Boot's output for strings, cells and sizes.
        local raw value index=${6:-0}
        local -a bytes words
        raw=$(fdtget -t bx "$tree" "$4" "$5") || return 1
        read -ra bytes <<< "$raw"
        if [[ $2 == size ]]; then
            printf -v "$3" '%x' "${#bytes[@]}"
        elif [[ ${bytes[0]} != 0 && ${bytes[-1]} == 0 && " $raw " != *" 0 0 "* ]]; then
            value=$(fdtget -t s "$tree" "$4" "$5") || return 1
            read -ra words <<< "$value"
            printf -v "$3" '%s' "${words[index]}"
        else
            value=$(fdtget -t x "$tree" "$4" "$5") || return 1
            read -ra words <<< "$value"
            printf -v "$3" '0x%08X' "0x${words[index]}"
        fi
        return
    elif [[ -n $tree && $1 == rm ]]; then
        fdtput -r "$tree" "$2"
        return
    elif [[ -n $tree && $1 == set ]]; then
        test "$failure" != write || return 1
        if [[ $3 == gpio-reserved-ranges ]]; then
            local -a ranges
            read -ra ranges <<< "${4:1:-1}"
            fdtput -t i "$tree" "$2" "$3" "${ranges[@]}"
        else
            fdtput -t s "$tree" "$2" "$3" "$4"
        fi
        return
    fi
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
tree=${3:-}
if test "$failure" = missing-address; then unset nixos_fit_addr; fi
if test "$failure" = legacy; then
    icicle_mac_addr0='[00 11 22 33 44 55]'
    icicle_mac_addr1='[00 11 22 33 44 66]'
fi
if test "$failure" = missing-overlays; then unset no_of_overlays; fi
source "$1"
