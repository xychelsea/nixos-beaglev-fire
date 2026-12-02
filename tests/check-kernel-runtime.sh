#!/usr/bin/env bash
# Run as root on the board after booting the candidate reference system.
# Creates two short-lived services; does not change boot selection or SysRq policy.
set -euo pipefail
export LC_ALL=C

if (( EUID != 0 )); then
  echo "Run this check as root on the BeagleV Fire." >&2
  exit 1
fi
if [[ $(uname -m) != riscv64 ]] ||
    ! tr '\000' '\n' < /proc/device-tree/compatible | grep -Fxq 'beagle,beaglev-fire'; then
  echo "This check must run on the BeagleV Fire." >&2
  exit 1
fi
if [[ $(readlink -f /run/current-system) != "$(readlink -f /run/booted-system)" ]]; then
  echo "Reboot into the candidate kernel before testing." >&2
  exit 1
fi

echo "System: $(readlink -f /run/booted-system)"
echo "Kernel: $(uname -r)"
echo "Boot ID: $(cat /proc/sys/kernel/random/boot_id)"

# The little-endian BTF magic is 0xeb9f. Reading catches empty/unavailable data.
[[ $(od -An -tx1 -N2 /sys/kernel/btf/vmlinux | tr -d ' \n') == 9feb ]]
echo "BTF: kernel type data is available"

for resource in cpu memory io; do
  grep -E '^some avg10=[0-9.]+ avg60=[0-9.]+ avg300=[0-9.]+ total=[0-9]+$' \
    "/proc/pressure/$resource"
done
systemctl is-active systemd-oomd.service
oomctl --no-pager
echo "PSI: all three pressure interfaces and systemd-oomd are available"

test -e /proc/sysrq-trigger
sysctl kernel.sysrq
echo "SysRq: interfaces are available (no action triggered)"

# A successful unit start is insufficient: systemd can ignore unsupported BPF
# restrictions. Verify both an unrestricted read and a denied read of procfs.
cat_command=$(command -v cat)
systemd-run --quiet --wait --pipe --collect --property=Type=exec \
  "$cat_command" /proc/version

output=$(mktemp)
trap 'rm -f "$output"' EXIT
if systemd-run --quiet --wait --pipe --collect --property=Type=exec \
    --property=Environment=LC_ALL=C --property=RestrictFileSystems=~proc \
    "$cat_command" /proc/version > "$output" 2>&1; then
  cat "$output"
  echo "FAIL: RestrictFileSystems allowed access to procfs." >&2
  exit 1
else
  status=$?
fi
cat "$output"
[[ $status == 1 ]]
# The pinned systemd restrict-fs BPF program returns EPERM.
grep -Fx 'cat: /proc/version: Operation not permitted' "$output"
echo "BPF: systemd enforced RestrictFileSystems"

systemctl is-system-running
systemctl --failed --no-pager
echo "Kernel runtime checks passed; peripheral and OOM-kill testing are separate."
