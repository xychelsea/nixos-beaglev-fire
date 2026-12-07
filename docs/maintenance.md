# Maintain and recover your system

[Overview](../README.md) · [Installation](installation.md) · [Development](development.md)

Keep your configuration repository, its lock file, a measured memory map, and a
verified offline backup. A NixOS rollback changes the system configuration; it
does not restore files in your home directory or undo application data changes.

The running system, next-boot default, confirmed recovery system, and NixOS
profile can differ while testing an update. `sudo beaglev-fire-boot status` on
**board Linux** shows each of them.

## Verify and confirm a boot

Connect using SSH as `nixos` with your provisioned client key and verified host
key, or use the serial login. On **board Linux**, run:

```sh
uname -r
cat /proc/cmdline
readlink -f /run/current-system
readlink -f /run/booted-system
findmnt /
findmnt /boot/firmware
systemctl is-system-running
systemctl --failed --no-pager
curl --fail --max-time 20 https://cache.nixos.org/nix-cache-info
nix store info
```

Check the following:

- The kernel is `6.12.48-linux4microchip+fpga-2025.10-nixos`, and both system
  links match the installed system recorded in your bundle manifest or update
  `system-path` file.
- The command line has the matching `init=` argument and no obsolete root
  setting. The selected ext4 or Btrfs root and FAT firmware filesystems are mounted.
- systemd reports `running` with no failed units. HTTPS and Nix store access work.
- Serial output shows successful overlay application and startup. Ethernet has
  the expected MAC address, DHCP address, and route (`ip address`, `ip route`).
- SSH uses your key, root/password SSH login is disabled, and sudo requires the
  password you provisioned unless you enabled the private development rule. Inspect
  firewall rules with `sudo nft list ruleset`.

Use `sudo journalctl -b` to investigate errors, and compare them with the
[known limitations](#known-limitations).

For Btrfs, also run the [filesystem runtime checks](development.md#tests).
After validating the first boot, confirm it on **board Linux**:

```sh
sudo beaglev-fire-boot mark-good
sudo beaglev-fire-boot status
```

This creates the confirmed recovery path and permits subsequent updates.
The installer does not require legacy adoption.

## Build and transfer an update

**Host — your configuration directory:** read the new release notes, update the
BSP input URL in `flake.nix`, and set `revision` and `bsp` to that same commit.
Keep `nixpkgs.follows` pointing at the BSP's tested dependencies.

```sh
revision=REPLACE_WITH_FULL_RELEASE_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
nix flake update beaglev-fire
git diff -- flake.nix flake.lock
```

Review and commit the input change in your repository, then build and export:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel -o result-update
nix run "$bsp#installer" -- export-update --system result-update --output artifacts/update-a
```

Use a new directory for each export. Keep `result-update` until deployment is
complete; it protects the closure from host garbage collection. Transfer the
bundle using your authenticated SSH connection, for example:

```sh
board=nixos@REPLACE_WITH_BOARD_ADDRESS
scp -r artifacts/update-a "$board:"
ssh "$board"
```

Configure your own SSH identity and verified host key. **Board Linux — the
transferred update directory:** verify and import the closure:

```sh
cd "$HOME/update-a"
sha256sum -c SHA256SUMS
sudo nix-store --import < system.closure
target=$(cat system-path)
```

Stop if verification or import fails. Checksums detect corruption, not an
untrusted sender; import only archives from your trusted build host.

## Install, boot, and confirm an update

With the imported system path still in `target`, run on **board Linux**:

```sh
sudo "$target/sw/bin/nixos-rebuild" boot --store-path "$target"
sudo "$target/sw/bin/beaglev-fire-boot" status
sudo reboot
```

Keep serial logging active for the reboot. After reconnecting, repeat the
[boot checks](#verify-and-confirm-a-boot), inspect the services and
hardware you need, then confirm the new system:

```sh
sudo beaglev-fire-boot mark-good
sudo beaglev-fire-boot status
```

`mark-good` checks that the intended system has actually booted and that its
kernel, boot files, and systemd health match. Check your peripherals too. Even
if you use `nixos-rebuild switch` to activate an update immediately, reboot
before confirming: `switch` does not replace the running kernel.

Both `boot` and `switch` build and install the FIT automatically through the
bootloader hook. `test`, `dry-activate`, and builds alone leave boot selection
unchanged.

## Select a previous generation

After two lifecycle-enabled systems have been installed through normal rebuilds,
use the standard rollback command on **board Linux**:

```sh
sudo nixos-rebuild boot --rollback --no-reexec --no-flake
sudo beaglev-fire-boot status
sudo reboot
```

These flags allow rollback without a local NixOS configuration on the board.
`--no-reexec` skips rebuilding `nixos-rebuild` itself, and `--no-flake` skips
local flake discovery. Omitting `--no-reexec` can cause
`file 'nixos-config' was not found` before rollback starts.

An older manually installed system may predate the installation hook. To select it while
it is still retained, use `beaglev-fire-boot set-default` instead of relying on
its old `switch-to-configuration` script to install a boot selection.

`sudo beaglev-fire-boot list` shows retained IDs, store paths, NixOS profile
names, the default, and the confirmed system. To select a retained ID directly:

```sh
sudo beaglev-fire-boot set-default REPLACE_WITH_RETAINED_ID
sudo reboot
```

`set-default known-good` selects the confirmed system. This changes the boot
selection without changing the NixOS system profile. After booting it, run
`sudo nixos-rebuild boot --store-path "$(readlink -f /run/booted-system)"` to
align the profile, provided that system contains the lifecycle hook.

For a one-time choice at the **U-Boot serial prompt**, set the ID or `known-good`
and run the existing boot command:

```text
setenv nixos_generation known-good
run bootcmd
```

Do not run `saveenv`. With no override after a reset, the default is selected.
An unknown ID is rejected. If loading the selector or a generation fails before
Linux starts, the bootstrap attempts the independent confirmed recovery script.
It does not detect a kernel hang or failed userspace boot. After a failed attempt,
reset before retrying: automatic vendor fallbacks are disabled in that RAM-only
U-Boot session to avoid booting the vendor image against the NixOS root.

## Space, garbage collection, and interrupted updates

The default limit is two generations. The installer checks free FAT space before
copying a FIT and may remove the oldest unprotected generation first. It protects
the confirmed, running, and booted systems. If they fill all available slots or
space, installation stops. Confirm a tested update with `mark-good` before
attempting another update; do not delete vendor files to make room.

Retained systems have GC roots (references that prevent Nix garbage collection)
under `/nix/var/nix/gcroots/beaglev-fire/`. Removing old NixOS profiles will not
remove systems still needed by retained boot images. Retirement removes owned
boot files before releasing their GC roots; unknown or modified files are left
alone.

State lives under `/var/lib/beaglev-fire/`, and managed boot files under
`/boot/firmware/nixos/`. The next modifying command resumes an interrupted update.
FAT cannot guarantee recovery after sudden power loss, so keep serial/HSS access
and the offline backup.

If a rebuild fails, **run `sudo beaglev-fire-boot status` before rebooting**.
NixOS may have advanced its system profile while the boot default stayed unchanged;
`profileMatchesDefault` reports this mismatch. Fix the cause and rerun the rebuild.
Changing memory addresses, mount identity, or bootstrap code requires an explicit
migration rather than an ordinary update.

## Recovery

### Boot the confirmed recovery system directly

If the normal selector is unavailable, interrupt U-Boot over serial and load
`nixos/recovery.scr` directly. This script contains the confirmed generation's
boot settings and does not need `nixos/selection.scr`. It still needs that
generation's FIT on FAT and its registered system closure on the root filesystem.

Replace both uppercase placeholders below with values from your measured memory
layout and verified MMC partition. Reserve the complete 64 KiB script buffer:

```text
setenv recovery_part VERIFIED_DEVICE:PARTITION
setenv recovery_addr VERIFIED_SCRIPT_BUFFER
if load mmc ${recovery_part} ${recovery_addr} nixos/recovery.scr 0x10000; then source ${recovery_addr}; fi
```

Do not use `saveenv` for a one-time recovery
boot. Recovery does not change the persistent default.
If loading or boot preparation fails, save the serial output and reset before
another attempt. HSS and the offline backup remain available if the managed
recovery files or root filesystem are unusable.

### Restore the previous installation

Use [installation step 4](installation.md#4-expose-emmc-and-back-it-up) to enter
HSS USB storage mode and re-establish `device`, `root_partuuid`,
`firmware_partuuid`, and `serial` for the same device. Set `backup_dir` to your
existing backup, and set `bsp` to its trusted BSP revision. **Host — your
configuration directory:** restore the matching root and FAT contents from the backup:

```sh
nix run "$bsp#installer" -- restore --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup "$backup_dir" --confirm-device "$serial"
```

Restoration verifies the backup, requires unchanged partition boundaries and
protected boot payload, and checks both restored partitions after writing. It
leaves GPT and other partitions untouched. Wait for success before leaving USB
storage mode and booting. Use the restored system's original SSH host key.

If restoration is interrupted, repeat the same command with `--resume`. It
verifies each partition against the backup and rewrites only partitions that
still differ. Keep the board in HSS USB storage mode until verification succeeds.

`nix build "$bsp#recovery-kit"` provides the same host tool plus the existing BusyBox
diagnostic FIT under `result/diagnostics/`. The diagnostic environment does not
restore data or replace HSS. This kit is a Nix package for the host, not a
whole-device image or a standalone bootable installer.

## Known limitations

Kernel type information, systemd filesystem restrictions, pressure metrics,
and emergency kernel interfaces have passed physical checks. These limitations
remain:

| Area | Limitation |
| --- | --- |
| Memory pressure | Pressure metrics work and the systemd out-of-memory service is active. The reference system has no swap; pressure-based process termination has not been tested. |
| Flash probing | A udev rule refers to a missing `mtd_probe` helper. The eMMC boot paths work with ext4 and Btrfs. |
| Peripherals | GPIO startup warnings, USB disconnect events, and PCIe memory-assignment warnings need investigation. Boot success does not validate these peripherals. |
| IPv6 | Routed connectivity has not been tested; the test network did not advertise an IPv6 router. |

## Advanced: adopt a legacy manual installation

Skip this section for systems installed with `beaglev-fire-installer`. It applies
only to older manually copied FIT installations.

Complete [Build and transfer an update](#build-and-transfer-an-update) to set
`target`, then use the imported tool to adopt the running manual installation
before installing the update. **Board Linux — that same shell:**

```sh
sudo "$target/sw/bin/beaglev-fire-boot" adopt "$(readlink -f /run/booted-system)"
sudo "$target/sw/bin/beaglev-fire-boot" status
```

Adoption requires the running and booted systems to match, a healthy systemd
state, and the matching original NixOS FIT and manifest on FAT. It verifies the
payloads and adopts that FIT in place, avoiding a second large copy. It records
the existing system as confirmed and creates `boot.scr.uimg` last. The tested
vendor configuration searches for that filename before `boot.scr`. Adoption
refuses to replace an existing `boot.scr.uimg`; inspect such a file before
attempting any migration.

The vendor `boot.scr`, recovery files, overlays, and vendor FIT remain in place.
Automatic startup also depends on the measured firmware's `bootcmd`,
`boot_scripts`, and MMC boot order. Validate those settings over serial before
the first reboot. No saved U-Boot environment is changed by this module.
