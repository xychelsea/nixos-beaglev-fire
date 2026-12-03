# nixos-beaglev-fire

An experimental NixOS board support package (BSP) for the
[BeagleV Fire](https://www.beagleboard.org/boards/beaglev-fire). It provides a
board-specific Linux kernel, reusable NixOS modules, and boot tools, plus a
minimal system you can customize without a separate configuration repository.

The board combines RISC-V processors with programmable FPGA hardware. This
project keeps the existing vendor firmware and FPGA configuration.

> [!CAUTION]
> This BSP has been tested on one local board and is not ready for production.
> Installation replaces the existing operating system. Keep a verified eMMC
> backup and working serial access. Automatic recovery from a hung Linux boot
> is not implemented.

## Contents

- [Current status and hardware](#current-status-and-hardware)
- [Prerequisites and terminology](#prerequisites-and-terminology)
- [How boot works](#how-boot-works)
- [Build and configure](#build-and-configure)
- [Install on eMMC](#install-on-emmc)
- [Boot and verify](#boot-and-verify)
- [Manage boot generations](#manage-boot-generations)
- [Recovery and troubleshooting](#recovery-and-troubleshooting)
- [Future work](#future-work)
- [Technical reference](#technical-reference)
- [Tested baseline](#tested-baseline)

## Current status and hardware

Physical testing has verified NixOS boot from ext4 and Btrfs on eMMC, Ethernet
with DHCP, SSH key login, DNS, and HTTPS. The optional boot manager supports
automatic boot, updates, rollback, two-generation retention, garbage collection, and
manual recovery. See the [tested baseline](#tested-baseline) for firmware versions
and the [known limitations](#known-runtime-limitations) for unfinished support.

The Btrfs profile uses compressed subvolumes for the root filesystem, Nix store,
and home directories. Physical updates, rollback, and data persistence have
passed. Hosted CI also passes the fast checks and full cross-build workflow,
including disposable FAT and Btrfs filesystem tests.

| Board component | Specification |
| --- | --- |
| System on chip | Microchip PolarFire SoC with FPGA fabric |
| Application processors | Four SiFive U54 RISC-V cores |
| Memory | 2 GiB nominal DDR4 |
| Built-in storage | 16 GB nominal eMMC |
| Network | Gigabit Ethernet |
| Other interfaces | PCIe, P8/P9 Cape headers, SPI, I2C, UART, and PWM |

## Prerequisites and terminology

The tested build setup is an `x86_64-linux` NixOS workstation building software
for the board's `riscv64-linux` processors.

Before installation:

- A workstation with Nix, Git, and the `nix-command` and `flakes` experimental
  features enabled. Run workstation commands from this repository's root.
- The board, its existing vendor firmware, and a network connection for `ssh`.
- A working serial console and a way to reset the board into HSS. The tested
  console is `/dev/ttyACM0` at 115200 baud.
- Administrator (`root`) access on the workstation and the board's existing system.
- HSS USB mass storage working on the workstation. This lets the workstation
  access the board's eMMC while the board is not running Linux.
- Enough workstation space for builds and a full eMMC backup. The tested backup
  alone occupies about 15.7 GB.

Key terms used below:

| Term | Meaning |
| --- | --- |
| eMMC | The board's built-in flash storage, divided into partitions. |
| HSS | Hart Software Services: vendor firmware with a recovery console that starts U-Boot. |
| U-Boot | The bootloader that loads an image into memory and starts Linux. |
| Gateware | The configuration that defines the FPGA's hardware functions. |
| Device tree (DTB) | A description of the board's hardware. Overlays (DTBOs) add descriptions of extra hardware. |
| FIT image | A U-Boot file bundling the Linux kernel, device tree, and initramfs. |
| Initramfs / initrd | A small temporary filesystem that locates and mounts the real root filesystem during boot. |
| System closure | A built NixOS system and all its dependencies in `/nix/store`. |
| Generation | One version of your NixOS system configuration. |
| Manifest | A JSON file recording the selected system, boot arguments, file sizes, and checksums. |

Commands below identify their execution location. **Workstation** means your
build computer; **board Linux** means a shell on the board. **HSS** and **U-Boot**
commands are entered through the serial console before Linux starts.

## How boot works

1. HSS starts the vendor U-Boot bootloader.
2. U-Boot loads the FIT image, prepares the device tree, and applies the
   gateware's overlays.
3. Linux starts the NixOS initramfs. Its systemd services find and mount the
   configured root filesystem.
4. NixOS activates the installed system selected by the boot argument
   `init=/nix/store/...-nixos-system-.../init`.

There are two parts to an installation: the boot bundle on the FAT firmware
partition and the system closure on the root partition. The FIT contains
the kernel, processed device tree, and compressed initramfs. It does not contain
the complete root filesystem. Install the exact matching closure and register
it in the target Nix store before booting.

## Build and configure

### Enter the development shell

On the **workstation**, enter the development shell:

```sh
nix develop
```

This supplies tools such as `mkimage`, `dtc`, `jq`, Python, filesystem utilities,
and `nixos-install`. Use this shell for the workstation commands below. Keep the
existing `flake.lock` while reproducing the tested build; it pins dependencies.

### Choose a build output

The board module supplies hardware support. The minimal reference configuration
adds ext4 root storage, DHCP networking, the nftables firewall, and SSH policy.
It creates a `nixos` administrator account but ships without credentials.

| Flake output | Purpose |
| --- | --- |
| `nixosModules.default` | Reusable board module; also named `nixosModules.beaglev-fire`. |
| `nixosModules.bootloader` | Separately importable FIT bootloader options; already included by the board module. |
| `nixosModules.minimal` | Optional ext4, networking, and user policy for the reference system. |
| `nixosModules.btrfs` | Alternative reference policy with compressed root, Nix, and home subvolumes. |
| `overlays.default` | Adds `pkgs.beaglevFire` board packages to a Nixpkgs package set. |
| `templates.default` | Starting flake for a separate BeagleV Fire configuration repository. |
| `nixosConfigurations.beaglev-fire` | Reference system for a native RISC-V build. |
| `nixosConfigurations.beaglev-fire-cross` | Reference system built on x86-64 for RISC-V. |
| `nixosConfigurations.beaglev-fire-btrfs` / `beaglev-fire-btrfs-cross` | Btrfs reference systems for native / x86 cross builds. |
| `packages.x86_64-linux.kernel` | Board kernel; also the default package. |
| `packages.x86_64-linux.kernel-modules` | Matching loadable kernel drivers. |
| `packages.x86_64-linux.kernel-config` | Generated kernel configuration. |
| `packages.x86_64-linux.source` | Patched kernel source. |
| `packages.x86_64-linux.boot-test` | Independent BusyBox diagnostic FIT. |
| `packages.x86_64-linux.initramfs-test` | BusyBox diagnostic initramfs. |
| `packages.x86_64-linux.fit-image` | FIT bundle for the cross reference system. |
| `packages.x86_64-linux.fit-image-btrfs` | FIT bundle for the Btrfs cross reference system. |
| `devShells.x86_64-linux.default` | The tools loaded by `nix develop`. |

Configurations importing the board module also expose `system.build.fitImage`.
It builds a bundle for that configuration's selected generation.

For a **reference build on the workstation**, run:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel \
  -o result-reference-system
nix build .#fit-image -o result-reference-fit
```

Nix creates `result-*` links to the build outputs in its store. These builds
have no login credentials. For installation, use a local configuration as
shown below. Individual outputs can also be built with `nix build .#kernel`
or `nix build .#boot-test` (a small BusyBox diagnostic environment).

### Use the BSP in your own flake

Ext4 remains the default. To use Btrfs, replace `nixosModules.minimal` with
`nixosModules.btrfs` in your flake. This selects `@root` at `/`, `@nix` at `/nix`,
and `@home` at `/home`, all on the filesystem labelled `nixos`. Each uses
`compress=zstd:3`; `/nix` and `/home` mount during early boot so system and user
activation see the correct subvolumes. The hardware module
itself does not impose this layout. Encryption, swap, automatic snapshots,
and Impermanence are not configured by this profile.

The [minimal template](templates/minimal/flake.nix) provides native and x86 cross
configurations. In a new directory, initialize it from a local checkout:

```sh
git init
nix flake init --template git+file:///absolute/path/to/nixos-beaglev-fire
git add flake.nix configuration.nix .gitignore
```

Its BSP input points to this project's GitHub repository. Until your changes are
published, change that input URL to the same `git+file:///absolute/path/...` URL.
The template follows the BSP's pinned Nixpkgs revision. Edit `configuration.nix`
to provision credentials, then build both installation outputs in your new repository:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel -o result-system
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.fitImage -o result-fit
```

Use these paired outputs with the installation procedure below. Its helper
scripts, such as `tools/check-memory-layout.py`, live in the BSP checkout;
invoke them by their full paths when working from your own repository. Boot
generation management stays disabled until you provide verified board settings.

For an existing flake, add this input and import `beaglev-fire.nixosModules.default`:

```nix
inputs.beaglev-fire.url = "github:xychelsea/nixos-beaglev-fire";
inputs.nixpkgs.follows = "beaglev-fire/nixpkgs";
```

The board module supplies hardware support without requiring the overlay. Import
`nixosModules.minimal` separately if you want the reference system's policy.
To use or customize board packages, add `beaglev-fire.overlays.default` to your
`nixpkgs.overlays`. It exposes `source`, `kernel`, and matching `kernelPackages`
under `pkgs.beaglevFire`. On an ordinary x86 package set, use
`pkgs.pkgsCross.riscv64.beaglevFire`; the kernel requires a RISC-V target.
Use `beaglevFire.overrideScope` in a subsequent overlay to replace the kernel
and have its matching package set follow the replacement.

Support is tested with the locked Nixpkgs revision: x86 cross-builds and native
RISC-V configuration evaluation. Other Nixpkgs revisions and build hosts are
not covered by those tests.

### Add local settings and credentials

On the **workstation**, create `local/deployment.nix`. Replace both `REPLACE_WITH`
values before building. Find the FAT filesystem's UUID, its unique identifier,
with `lsblk -f` on the existing board; do not assume it matches another board.

```nix
{ ... }: {
  fileSystems."/boot/firmware" = {
    device = "/dev/disk/by-uuid/REPLACE_WITH_LIVE_FAT_UUID";
    fsType = "vfat";
    options = [ "umask=0077" ];
  };
  users.users.nixos = {
    openssh.authorizedKeys.keys = [ "REPLACE_WITH_YOUR_SSH_PUBLIC_KEY" ];
    hashedPasswordFile = "/var/lib/nixos/secrets/nixos-password";
  };
  security.sudo.wheelNeedsPassword = true;
}
```

The reference system permits SSH key login and disables password-based SSH and
root SSH login. The password configured here is for local login and sudo, which
runs administrative commands. The SSH public key is safe to include in the local
configuration; its private key must remain on your workstation.

Create a password hash interactively with
`nix-shell -p mkpasswd --run 'mkpasswd -m yescrypt'` and save it outside the
repository in a file with permissions `0600` (readable and writable only by its
owner). Keep hashes out of Nix expressions, command arguments, logs, and Git.
`hashedPasswordFile` names a file on the installed board; the installation step
copies your protected hash file there.

`local/` is ignored by Git. Newly added **project source files** must be known
to Git for normal `.#...` builds; `git add -N` on those files is sufficient.
The deployment helper reads the local module separately. Avoid using `path:.`
as a workaround: it copies ignored local files too. Never store secrets in the
source tree.

For a private development board, you can also add this to the local module:

```nix
security.sudo.extraRules = [ {
  users = [ "nixos" ];
  commands = [ { command = "ALL"; options = [ "NOPASSWD" ]; } ];
} ];
```

This lets that account administer the board without entering a password. SSH
still uses your key, and root SSH remains disabled. After activating the change,
check `sudo -n true` in a fresh SSH connection. Use `sudo -n` in automation so
missing privileges fail immediately. Keep this setting in your private
deployment configuration; the public reference retains password protection.

### Build the matching installation artifacts

For a local Btrfs deployment, add
`--argstr configuration beaglev-fire-btrfs-cross` to **both** deployment-helper
build commands below. Without this argument they continue to build ext4.

On the **workstation**, build both outputs from the same local configuration:

```sh
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" system -o result-system -L
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" fit-image -o result-fit -L
test "$(readlink -f result-system)" = "$(jq -r .system result-fit/manifest.json)"
```

`--impure` lets the helper read your local configuration, and `-L` shows build
logs. The final command checks that the FIT selects the system you just built.
It exits successfully without output when the paths match. Stop if it fails.
Use these `result-system` and `result-fit` outputs throughout installation.

### Run build checks

On the **workstation**, run the same fast checks used for pull requests:

```sh
bash tests/ci-fast.sh
```

This evaluates the public interfaces and a separate template flake, checks the
CI workflows, and tests FIT construction and generation management using small
fixtures. It does not compile the kernel. For the full suite, including kernel
configuration and compiled BTF checks:

```sh
nix flake check -L
```

This checks configuration evaluation, required kernel features, FIT images,
memory placement, and generation management. These checks do not replace a
physical boot test. Do not suppress missing-module failures to proceed.

GitHub Actions runs fast checks on pushes and pull requests. The **Full cross
build** workflow is started manually from Actions; it also builds the reference
system and diagnostic image and runs the disposable FAT test. Logs and manifests
are saved as workflow artifacts. Neither workflow accesses a physical board.

## Install on eMMC

> [!WARNING]
> This procedure formats the existing root partition and replaces Debian with
> NixOS. Identify the actual device and complete a verified backup before writing.
> Preserve the partition table, boot payload partition, FAT firmware files, and
> eMMC boot0/boot1 areas. This is a manual installation, not an installer image.

When replacing an existing managed NixOS installation, take a fresh backup
first. Reformatting root removes the store paths used by its old generations;
their FIT files are no longer a recovery system. Archive the old managed boot
state and verify ownership before removing its NixOS boot files and
`boot.scr.uimg` bootstrap. Preserve vendor `boot.scr` and recovery files. Boot
the new manual bundle, validate it, then adopt it as described below. Until
then, recovery requires restoring the backup and matching boot artifacts.

### 1. Establish serial access and inspect the board

On the **workstation**, open the tested serial connection using `nix-shell -p`:

```sh
nix-shell -p picocom --run 'picocom --baud 115200 --flow n /dev/ttyACM0'
```

Exit with Ctrl-A, then Ctrl-X. Only one program should use the port at a time.
If the workstation user lacks device permissions, run the resolved executable
through sudo inside that shell:

```sh
nix-shell -p picocom --run 'sudo "$(command -v picocom)" --baud 115200 --flow n /dev/ttyACM0'
```

On the **existing board Linux system**, record storage and network information:

```sh
lsblk -b -f
findmnt
ip address
ip route
```

Save firmware versions and board identification as well. Confirm that you can
reset into HSS and interrupt automatic boot. SSH alone cannot recover a system
that fails before networking starts.

### 2. Check memory placement before installation

At the **U-Boot serial prompt**, collect:

```text
version
bdinfo
printenv
```

Also collect `lmb dump all` if that command is available; it lists memory regions
reserved by the bootloader. Record HSS and gateware versions and all reserved
areas before selecting addresses. The [memory layout reference](#memory-layout-reference)
explains which areas matter and provides the JSON structure to fill in.

On the **workstation**, save those measurements in `local/memory-layout.json`
and check your deployment bundle:

```sh
python3 tools/check-memory-layout.py result-fit local/memory-layout.json
```

The checker verifies file hashes and confirms that the supplied address ranges
fit in RAM without overlapping reserved memory. It prints three `setenv` commands
for the later U-Boot step. It cannot tell whether you omitted a reservation:
review the measured map and U-Boot's runtime addresses too. Stop on any failure
or unexplained difference from the board's actual layout.

### 3. Export and back up the eMMC

Reset into **HSS**, stop automatic boot, and enter:

```text
mmc
usbdmsc
```

HSS now exposes the eMMC as USB storage. On the **workstation**:

1. Identify the exported device by its serial or stable device identity, size,
   and partition table. A `/dev/sdX` letter alone is not sufficient.
2. Unmount any partitions automatically mounted by the workstation.
3. Save a full raw device backup, partition-table dump, and FAT file backup in
   `artifacts/backups/<board>/<timestamp>/`. Replace the bracketed names with
   local identifiers. This directory is ignored by Git; keep backups private.
4. Save SHA-256 checksums. Confirm that the raw image size equals the device
   size reported by `blockdev --getsize64` for the identified device.
5. Read and hash the entire device a second time, while it remains offline, and
   compare that hash with the backup's hash. Record the device identity too.

Do not proceed until the backup matches and the destination is unambiguous.
If the partition layout differs from your recorded layout, reconcile that
difference before selecting a partition.

The tested board had a small boot payload in partition 1, a 128 MiB FAT firmware
filesystem in partition 2, and an approximately 15.5 GB ext4 root filesystem in
partition 3. These are observations for that board, not universal device choices.

### 4. Populate the root filesystem

Run this step on the **workstation**, in the development shell, with the board
still in HSS USB storage mode. All target partitions must initially be unmounted.

Set these shell variables to the paths you have verified; the table describes
their meanings rather than providing device names to copy blindly:

| Shell variable | Required value |
| --- | --- |
| `target_root_partition` | Stable path to the board's root partition that will be formatted. |
| `target_firmware_partition` | Stable path to the board's existing FAT firmware partition. |
| `target_mount` | Absolute path to an empty workstation mount directory. |
| `password_hash_file` | Absolute path to the protected password hash file outside the repository. |

For example, an assignment has the form `target_mount=/mnt/beaglev-fire`; the
directory must be empty and unused. Check every assigned value before continuing.

The following guards reject missing variables. They do not verify device identity
or backup correctness. **Either formatting procedure erases the selected partition.**

```sh
: "${target_root_partition:?Set the verified root partition}"
: "${target_firmware_partition:?Set the verified firmware partition}"
: "${target_mount:?Set an empty mount directory}"
: "${password_hash_file:?Set the protected hash file path}"
```

For the **ext4 profile**:

```sh
sudo mkfs.ext4 -L nixos "$target_root_partition"
sudo mkdir -p "$target_mount"
sudo mount "$target_root_partition" "$target_mount"
```

For the **Btrfs profile**, use this instead. The three subvolumes share the same
partition's free space; they do not reserve fixed capacities. `-f` replaces the
old filesystem, and `-K` skips discard commands over the HSS USB connection:

```sh
sudo mkfs.btrfs -f -K -L nixos "$target_root_partition"
sudo mkdir -p "$target_mount"
sudo mount -t btrfs -o subvolid=5 "$target_root_partition" "$target_mount"
sudo btrfs subvolume create "$target_mount/@root"
sudo btrfs subvolume create "$target_mount/@nix"
sudo btrfs subvolume create "$target_mount/@home"
sudo chmod 0755 "$target_mount/@root" "$target_mount/@nix" "$target_mount/@home"
sudo umount "$target_mount"
sudo mount -t btrfs -o subvol=@root,noatime,compress=zstd:3 "$target_root_partition" "$target_mount"
sudo mkdir -p "$target_mount/nix" "$target_mount/home"
sudo mount -t btrfs -o subvol=@nix,noatime,compress=zstd:3 "$target_root_partition" "$target_mount/nix"
sudo mount -t btrfs -o subvol=@home,noatime,compress=zstd:3 "$target_root_partition" "$target_mount/home"
```

For **either profile**, mount the existing firmware filesystem:

```sh
sudo mkdir -p "$target_mount/boot/firmware"
sudo mount "$target_firmware_partition" "$target_mount/boot/firmware"
```

Proceed only if formatting and all mounts succeeded. Install the built system:

```sh
sudo "$(command -v nixos-install)" --root "$target_mount" \
  --system "$(readlink -f result-system)" \
  --no-bootloader --no-root-password --no-channel-copy
```

Using the development shell's absolute executable path avoids sudo selecting a
different installer. These options install the prebuilt closure and system
profile without installing a bootloader, prompting for a root password, or
copying a Nix channel. This path works from the x86 workstation without running
RISC-V target executables. A plain copy of `/nix/store` is not a substitute:
the target store database must also be populated.

After installation succeeds, provision the account hash and boot bundle:

```sh
sudo install -d -m 0700 "$target_mount/var/lib/nixos/secrets"
sudo install -m 0600 "$password_hash_file" \
  "$target_mount/var/lib/nixos/secrets/nixos-password"
sudo install -m 0644 result-fit/beaglev_fire-nixos.itb \
  result-fit/nixos_boot.cmd result-fit/nixos_boot.scr result-fit/manifest.json \
  "$target_mount/boot/firmware/"
```

The new files sit alongside the vendor files. Do not replace the vendor
`boot.scr`. For remote validation, provision a fresh SSH **host key** on the
mounted target and save its public key in a separate workstation `known_hosts`
file before first boot. The host key identifies the board; it is different from
your client key. Use strict host-key checking and preserve the old Debian
host-key record for recovery. Never copy your client private key to the board.

### 5. Verify the installation and release storage

On the **workstation**, check the installed system profile and Nix store
registration, free space, hash-file permissions, and boot-artifact checksums.
Compare existing firmware files with their backup checksums. Confirm that the
root label is `nixos` and no second attached filesystem uses that label.

After those checks pass, flush pending writes and unmount in this order:

```sh
sync
sudo umount "$target_mount/boot/firmware"
```

For Btrfs, also unmount `"$target_mount/home"` and `"$target_mount/nix"` before
unmounting the root. Then, for either profile:

```sh
sudo umount "$target_mount"
```

Both unmounts must succeed. Then exit **HSS USB storage mode** with Ctrl-C on
serial. The workstation must release the eMMC before the board boots from it.

## Boot and verify

### Select the NixOS script

At the **HSS prompt**, enter `boot`, then interrupt U-Boot's automatic boot at
its prompt. At **U-Boot**, enter the three `setenv` commands printed by the
memory checker. They set `nixos_fit_addr`, `nixos_fdt_size`, and
`nixos_script_addr`.

Next set the verified MMC device and partition. The following `0:2` means MMC
device 0, partition 2; it is the value observed on the tested board. Use it only
after confirming your board matches:

```text
setenv nixos_bootpart 0:2
load mmc ${nixos_bootpart} ${nixos_script_addr} nixos_boot.scr
source ${nixos_script_addr}
```

Run `source` only after the script loads successfully. Expect FIT hash checks,
Linux startup messages, NixOS activation, and a serial login prompt. Save the
complete serial log, including firmware identification and any errors.

Do not run `saveenv` or replace `boot.scr` for this procedure. Until you enable
the [generation manager](#manage-boot-generations), each reboot requires manual
selection and each system update needs a matching boot bundle copied to FAT.

### Verify the running system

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
  links match the `system` field in your FIT manifest.
- The command line has the matching `init=` argument and no old Debian root
  setting. The expected ext4 root and FAT firmware filesystems are mounted.
- systemd reports `running` with no failed units. HTTPS and Nix store access work.
- Serial output shows successful overlay application and startup. Ethernet has
  the expected MAC address, DHCP address, and route (`ip address`, `ip route`).
- SSH uses your key, root/password SSH login is disabled, and sudo requires the
  password you provisioned. Inspect firewall rules with `sudo nft list ruleset`.

Use `sudo journalctl -b` to investigate errors, and compare them with the
[known limitations](#known-runtime-limitations).

Reboot with `sudo reboot`, select the same FIT again over serial, and repeat
these checks before enabling generation management.

## Manage boot generations

This optional feature packages completed NixOS systems into FIT images on the
board. A **default** generation starts on the next normal boot. A **confirmed**
generation is one that an administrator has checked and marked as good. These
may be different systems while you test an update.

The module is disabled by default. Start with a working manual installation,
keep its workstation build outputs and eMMC backup, then follow the steps below.
The manager does not reflash firmware or resize partitions.

### Enable the module

Add this to your **local deployment module**, keeping its existing credentials
and FAT mount. Replace the example UUID and MMC partition with measurements
from your board:

```nix
boot.loader.beaglev-fire = {
  enable = true;
  firmwareMountPoint = "/boot/firmware";
  firmwareUUID = "REPLACE_WITH_LIVE_FAT_UUID";
  mmcBootPartition = "0:2"; # Verify in U-Boot first.
  memoryLayout = ./lifecycle-memory-layout.json;
  configurationLimit = 2;
};
```

Copy your measured memory-layout JSON to `local/lifecycle-memory-layout.json`.
Add `bootstrapAddress`, matching U-Boot's existing `scriptaddr`. This is a
separate buffer for the small script that selects a generation. It must not
overlap the FIT, kernel, device tree, generation-script buffer, or live firmware.

Normally set `bootstrapReclaimableReservedNames` to `[]`. A reservation may be
listed there only when measurements establish that Linux first uses that memory
after U-Boot has finished executing the bootstrap. This exception applies only
to the bootstrap, not to the FIT or kernel. On the recorded board,
`scriptaddr=0x8e000000` overlaps a later Linux DMA reservation; that observation
is specific to the recorded firmware. Do not copy the exception to a different
memory map without checking it.

The module rejects NixOS specialisations and initrd secrets, which this initial
generation format does not support. The optional private development sudo rule
does not change the bootloader's checks or the public profile defaults.
The installer uses tools built for RISC-V and runs on the board, even when the
system itself was cross-compiled on the workstation.

### Transfer a completed system

On the **workstation**, build and export your lifecycle-enabled configuration:

```sh
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" system -o result-update -L
python3 tools/export-system.py result-update artifacts/update-a
```

Choose a new export directory for each update. It contains a complete store
archive, the system's store path, and checksums. Transfer the directory over
your authenticated SSH connection to the board, for example with `scp -r`.
On **board Linux**, enter that transferred directory and run:

```sh
sha256sum -c SHA256SUMS
sudo nix-store --import < system.closure
target=$(cat system-path)
```

Stop if checksum verification or import fails. The archive must come from
your trusted build workstation: checksums detect corruption, not an untrusted
sender. Passwords and private keys are not part of this archive. Keep the
workstation `result-update` link until deployment is finished so its closure
remains protected from workstation garbage collection.

### Adopt the existing installation once

Before the first managed update, use the newly imported tool to adopt the
currently running manual installation. On **board Linux**, in the same shell:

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

### Install, boot, and confirm an update

With the imported system path still in `target`, run on **board Linux**:

```sh
sudo "$target/sw/bin/nixos-rebuild" boot --store-path "$target"
sudo "$target/sw/bin/beaglev-fire-boot" status
sudo reboot
```

Keep serial logging active for the reboot. After reconnecting, repeat the
[running-system checks](#verify-the-running-system), inspect the services and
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

### Select a previous generation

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

The original adopted system predates the installation hook. To select it while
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

### Space, garbage collection, and interrupted updates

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

## Recovery and troubleshooting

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

The tested layout used partition `0:2` and script buffer `0x8a100000`; verify
yours before using those values. Do not use `saveenv` for a one-time recovery
boot. Recovery does not change the persistent default.
If loading or boot preparation fails, save the serial output and reset before
another attempt. HSS and the offline backup remain available if the managed
recovery files or root filesystem are unusable.

### Restore the previous installation

If NixOS fails to start, save the serial log, reset into **HSS**, and export eMMC
again with `mmc` and `usbdmsc`. On the **workstation**, identify the same device
and unmount any automatically mounted partitions before restoring data.

Restore the recorded root partition from the full raw backup using its saved
sector offset and length, if restoring only the original root is intended. Restore the entire
verified image to the same identified device only when complete restoration is
intended; that also restores the partition table and FAT contents to their
backup state. Derive offsets and lengths from the saved partition table rather
than guessing them from another board.

Verify hashes, sync, unmount, and leave USB storage mode before booting the
original vendor script. The vendor FIT remains on the FAT partition, but it
cannot restore the Debian root that was overwritten. Keep the raw backup until
installation, recovery, and generation management are proven.

### Known runtime limitations

The updated kernel has passed physical checks for BTF data, systemd BPF
filesystem restrictions, PSI metrics, and SysRq interfaces. These limitations
remain:

| Area | Limitation |
| --- | --- |
| Memory pressure | PSI metrics work and systemd-oomd is active. The reference system has no swap; pressure-based process termination has not been tested. |
| Flash probing | A udev rule refers to a missing `mtd_probe` helper. The eMMC boot paths work with ext4 and Btrfs. |
| Peripherals | GPIO startup warnings, USB disconnect events, and PCIe memory-assignment warnings need investigation. Boot success does not validate these peripherals. |
| IPv6 | Routed connectivity has not been tested; the test network did not advertise an IPv6 router. |

## Future work

The v0.2 lifecycle milestone, initial v0.3 kernel improvements, and Btrfs profile
are validated on the tested board. These are development milestones, not
published release tags. Next priorities are:

- Further kernel maintenance and peripheral testing.
- Installer images, broader compatibility testing, and release infrastructure.
- Integration with `nixos-hardware` and downstream NixOS configurations.
- Declarative FPGA gateware and hardware/software co-design.

## Technical reference

### Sources and boot files

`flake.lock` pins the source revisions. `source.nix` applies the BeagleBoard
patches and `vendor.config`; `kernel.nix` adds NixOS requirements. The current
kernel is based on Microchip's
[`linux4microchip+fpga-2025.10`](https://github.com/linux4microchip/meta-mchp/releases/tag/linux4microchip+fpga-2025.10).

| Boot bundle file | Purpose |
| --- | --- |
| `beaglev_fire-nixos.itb` | Kernel, device tree, and initramfs. |
| `nixos_boot.cmd` / `nixos_boot.scr` | Readable / compiled U-Boot script. |
| `manifest.json` | System path, boot arguments, file sizes, and checksums. |
| `fit-info.txt` | FIT inspection output for debugging. |

The script selects the matching NixOS system, preserves the Ethernet MAC set by
firmware, and applies the gateware's device tree overlays in order. Boot stops
if an overlay fails.

### Memory layout reference

The loaded FIT, script, decompressed kernel, and DTB need separate areas of RAM.
Reserve the complete kernel footprint, including BSS (memory for initially
zero-valued data), and leave space for the overlays added to the DTB.

Record every RAM bank and reservation from the actual firmware. Include HSS,
OpenSBI (the low-level interface used by Linux), gateware reservations, U-Boot's
relocated code, stack and heap, and all overlay buffers. Record `bootm_low`,
`bootm_size`, `scriptaddr`, and overlay load addresses. Account for kernel
decompression allocations in U-Boot's reserved heap. Linux `/proc/iomem` output
with zeroed addresses is not a usable memory map.

Kernel load and entry are currently `0x80200000`; DTB load is `0x8a000000`. The script sets `initrd_high` and `fdt_high`
to all ones to keep those objects in place; the initrd remains inside the FIT.
Nominal board RAM size alone does not establish which regions are usable.

Create `local/memory-layout.json` on the **workstation** using this structure.
Every capitalized string below is a placeholder that must be replaced with
your measurements, not a usable boot address:

```json
{
  "ram": [{"start": "MEASURED_BANK_START", "size": "MEASURED_BANK_SIZE"}],
  "reserved": [{"name": "firmware/heap/stack/overlay buffer", "start": "MEASURED_START", "size": "MEASURED_SIZE"}],
  "fitAddress": "VERIFIED_FIT_BUFFER",
  "scriptAddress": "VERIFIED_SCRIPT_BUFFER",
  "fdtWorkspaceBytes": "VERIFIED_DTB_AND_OVERLAY_CAPACITY"
}
```

List each bank and reservation separately. Address and size strings accept
hexadecimal notation such as `0x80000000`; numeric JSON values are bytes.
Allow sufficient DTB workspace for U-Boot fixups and the actual gateware
overlays. The boot script expands the DTB to the checked `nixos_fdt_size`
before applying overlays.

Run the checker described in [installation step 2](#2-check-memory-placement-before-installation)
against the exact bundle you will deploy. It verifies supplied ranges and
bundle hashes, not the completeness of the map.

### What the build checks cover

Configuration checks evaluate native and cross builds. Kernel checks inspect
the generated configuration for the features and drivers required by NixOS.
The BTF check also reads type information from the compiled RISC-V kernel.

Lifecycle checks cover FIT validation, interrupted writes, retention, low-space
failures, file ownership, and garbage collection. A shell harness checks boot
selection; it does not emulate U-Boot. The rollback check exercises the documented
command against the pinned `nixos-rebuild` code without changing a real system.

An additional **workstation-only** test uses a newly created 128 MiB FAT image:

```sh
sudo -v
nix develop --command python3 tests/run-fat-lifecycle.py
nix develop --command python3 tests/run-btrfs-filesystem.py
```

It requires administrator privileges to mount the temporary image. Normal
flake checks skip this test. Neither test runs the board's firmware; physical
boot and recovery must be tested separately.

The Btrfs test creates a disposable 1 GiB image and checks subvolumes, actual
compression, snapshot isolation, scrub, and persistence after remounting. It
tests the workstation's filesystem implementation, not the board kernel.
The manual full-build workflow runs both image tests and builds both profiles.

On a Btrfs reference board, run `sudo -n bash check-btrfs-runtime.sh` after copying
`tests/check-btrfs-runtime.sh` there. It checks the three mounts, compression,
device errors, and a read-only scrub. Also test persistence across a reboot and
the normal generation update/rollback cycle. A NixOS rollback selects an older
system configuration; it does not restore home files or other filesystem data.

### Check a kernel update on the board

Keep the confirmed system while testing a new kernel. Use the managed `boot`
update procedure, reboot, and repeat the [running-system checks](#verify-the-running-system).
Copy `tests/check-kernel-runtime.sh` to the board and run it there:

```sh
sudo bash check-kernel-runtime.sh
```

This checks BTF data, CPU/memory/I/O pressure metrics, systemd-oomd availability,
and SysRq interfaces. It also verifies that a temporary systemd service is denied
access to a filesystem by its BPF restriction. It does not trigger SysRq actions
or deliberately exhaust memory. Confirm the generation with `mark-good` only
after these checks and your required peripheral tests pass.

## Tested baseline

The tested installation and lifecycle baseline is:

| Component | Tested version or configuration |
| --- | --- |
| Linux | `6.12.48-linux4microchip+fpga-2025.10-nixos` |
| Nixpkgs | `89db5ee865dba0736efc680a51a726e7fb4152d7` (27.05 development) |
| HSS | `0.99.36-BVF-0.3.0` |
| OpenSBI | `1.2` |
| U-Boot | `2025.07-linux4microchip+fpga-2025.10-g39c0ca7a59bc` |
| Storage | Ext4 or Btrfs root; existing 128 MiB FAT firmware partition |
| Approximate sizes | 1.2 GiB system closure; 31–37 MiB FIT, depending on profile |

Physical tests passed for repeated NixOS boot, SSH and networking, managed
updates, rollback to a previous system, two-generation retention, garbage
collection, and direct console recovery followed by normal boot. The board had
zero failed systemd units, and the original vendor files retained their checksums.

The December 2 kernel update also passed BTF, BPF filesystem-restriction, PSI,
and SysRq-interface checks. Its 32.15 MiB FIT passed the measured memory-layout
check, and the new generation was confirmed with the previous system retained
for rollback. SysRq actions and OOM-kill behavior were not exercised.

The December 3 Btrfs tests passed compressed `@root`, `@nix`, and `@home` boot,
updates and rollback, persistence across reboots, read-only scrub, and garbage
collection with both retained generations intact. The partition table and
vendor firmware were preserved; a verified pre-install eMMC backup is kept locally.

Local and hosted checks passed, including full cross-builds and disposable FAT
and Btrfs filesystem tests. Sudden power-loss recovery, automatic recovery from
a hung kernel, and full peripheral
support remain unverified. Raw logs, manifests, measured memory maps, and backups
are kept locally under Git-ignored `artifacts/`, rather than in this guide.
