# shellcheck shell=bash disable=SC1090,SC2034,SC2154  # U-Boot variables shared with the sourced script
# Model U-Boot dispatch only. Real firmware execution remains a hardware test.
bootstrap=$1
selection=$2
nixos_generation=$3
failure=$4
scriptaddr=0x8e000000
if test "$failure" = address; then scriptaddr=0x80200000; fi
setenv() { printf -v "$1" '%s' "${*:2}"; }
# Model distro boot trying its next script after source returns. It must neither
# load the vendor image nor reset into an endless retry of the failed default.
reset() { echo UNEXPECTED_RESET; }
trap 'eval "${boot_a_script:-false}"' EXIT
load() {
    loaded=$4
    if test "$loaded" = nixos/selection.scr; then
        test "$failure" != selection && test "$failure" != all
    elif test "$loaded" = nixos/recovery.scr; then
        test "$failure" != all
    else
        test "$failure" != generation && test "$failure" != all
    fi
}
source() {
    case "$loaded" in
        nixos/selection.scr) builtin source "$selection";;
        nixos/recovery.scr) echo 'BOOT recovery'; exit 0;;
        nixos/generations/*/nixos_boot.scr)
            boot_id=${loaded#nixos/generations/}
            echo "BOOT ${boot_id%/nixos_boot.scr}"
            exit 0;;
        *) return 1;;
    esac
}
builtin source "$bootstrap"
