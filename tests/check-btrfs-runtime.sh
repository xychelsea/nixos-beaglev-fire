#!/usr/bin/env bash
# Run on the booted Btrfs reference board with sudo -n. Does not select a generation.
set -euo pipefail
export LC_ALL=C
(( EUID == 0 )) || { echo 'Run with sudo -n on the board.' >&2; exit 1; }
[[ $(uname -m) == riscv64 ]]
tr '\000' '\n' < /proc/device-tree/compatible | grep -Fxq 'beagle,beaglev-fire'
[[ $(readlink -f /run/current-system) == "$(readlink -f /run/booted-system)" ]]

uuid=$(findmnt -nro UUID --mountpoint /)
for entry in '/:@root' '/nix:@nix' '/home:@home'; do
  mountpoint=${entry%%:*}
  subvolume=${entry#*:}
  [[ $(findmnt -nro FSTYPE --mountpoint "$mountpoint") == btrfs ]]
  [[ $(findmnt -nro UUID --mountpoint "$mountpoint") == "$uuid" ]]
  options=",$(findmnt -nro OPTIONS --mountpoint "$mountpoint"),"
  [[ $options == *",subvol=/$subvolume,"* ]]
  [[ $options == *',compress=zstd:3,'* ]]
done
findmnt -t btrfs
sample=$(mktemp /var/tmp/beaglev-btrfs-compression.XXXXXX)
trap 'rm -f "$sample"' EXIT
dd if=/dev/zero of="$sample" bs=1M count=4 conv=fsync status=none
compsize -b "$sample" | tee /dev/stderr | awk '
  $1 == "zstd" && $3 < $4 { compressed = 1 }
  END { exit !compressed }
'
btrfs device stats --check /
# Read-only scrub verifies checksums without attempting repairs.
btrfs scrub start -B -r /
systemctl is-system-running
systemctl --failed --no-pager
echo 'Btrfs mounts and scrub passed. Reboot persistence and generation rollback are separate checks.'
