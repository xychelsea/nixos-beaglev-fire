# nixos-beaglev-fire

An experimental NixOS board support package (BSP) for the
[BeagleV Fire](https://www.beagleboard.org/boards/beaglev-fire). It provides a
board-specific Linux kernel, reusable NixOS modules, and installation and boot tools, plus a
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
- [Start from a release](#start-from-a-release)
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

The workstation installer supports fresh ext4 and Btrfs installations and backup
restoration. The Btrfs profile uses compressed subvolumes for the root filesystem,
Nix store, and home directories. Automated checks cover cross-builds, boot
generation management, and installation and restoration on disposable disks.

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

## Start from a release

The first release is being prepared as **`v0.4.0-alpha.1`**. Until it is
published, use the exact candidate commit supplied with its test results.
Support covers an x86-64 Linux workstation with Nix, the firmware listed in
[Tested baseline](#tested-baseline), and the existing three-partition eMMC layout.
Only one physical board has been validated. Firmware replacement, encryption,
custom partition layouts, and automatic recovery from a hung kernel are outside
this release.

On the **workstation**, create your own configuration repository:

```sh
revision=REPLACE_WITH_FULL_RELEASE_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
mkdir my-beaglev-fire
cd my-beaglev-fire
git init
nix flake init --template "$bsp#installer"
```

In `flake.nix`, set `inputs.beaglev-fire.url` to that same revision-qualified
URL. Keep `nixpkgs.follows` unchanged. Fill in `board-settings.nix` using your SSH
public key, verified FAT UUID and U-Boot partition, and measured memory layout.
The template refuses to build with unfilled settings. See
[Inspect the board](#1-inspect-the-board-and-its-boot-settings) for measurements.
For Btrfs, replace `nixosModules.minimal` with `nixosModules.btrfs` in the flake.

The optional public binary cache supplies shared builds, including the kernel.
Enabling it means trusting this project's signed build outputs. Configure it
on the workstation, with administrator help if required:

```sh
nix shell --inputs-from "$bsp" nixpkgs#cachix --command cachix use nixos-beaglev-fire
```

The public signing key is
`nixos-beaglev-fire.cachix.org-1:CxnMtwcWTw/b36Es6qZYmYDu4bX+ji4cPMNqGpVwdXI=`.
No cache login is needed to download public builds. Without the cache, Nix
builds missing packages locally; your customized configuration still needs a
small build even when shared dependencies are cached.

After completing the board settings and memory map:

```sh
git add flake.nix configuration.nix board-settings.nix memory-layout.json .gitignore
nix flake lock
git add flake.lock
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.beaglevFireInstallSpec -o result-install-spec
nix run "$bsp#installer" -- export --spec result-install-spec --output artifacts/install-bundle
```

Keep passwords, hashes, and private keys outside this repository. Follow
[Install on eMMC](#install-on-emmc) for backup, plan review, installation, and
first-boot confirmation. From your configuration directory, use
`nix run "$bsp#installer"` wherever those instructions say `nix run .#installer`.
You already built the installation specification, so the deployment-helper
build in installation step 2 is unnecessary.

To update later, read the new release notes, change the BSP revision in
`flake.nix`, update `bsp` to the same URL, run `nix flake update beaglev-fire`,
and review and commit the lock-file change. Build and export the update:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel -o result-update
nix run "$bsp#installer" -- export-update --system result-update --output artifacts/update-a
```

Use a new export directory for each update. Follow
[Transfer a completed system](#transfer-a-completed-system) from its transfer
step, then [Install an update](#install-boot-and-confirm-an-update). Reboot and check the running
system before `mark-good`. Keep your previous generation until the new one is
confirmed; [rollback](#select-a-previous-generation) does not need a local
configuration on the board. The installed configuration remains owned by your
repository, so routine upgrades do not require reinstalling the board.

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
| `templates.installer` | Installation-ready structure with required owner-supplied board settings. |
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
| `packages.x86_64-linux.installer` / `apps.x86_64-linux.installer` | Workstation installation and backup-restoration tool. |
| `packages.x86_64-linux.recovery-kit` | Host recovery tool and BusyBox diagnostic FIT. |
| `packages.x86_64-linux.release` | References public release outputs so the cache can retain their dependencies; not an installation image. |
| `devShells.x86_64-linux.default` | The tools loaded by `nix develop`. |

Configurations importing the board module also expose `system.build.fitImage`.
Lifecycle-enabled configurations expose `system.build.beaglevFireInstallSpec`
for exporting an installation bundle. These outputs describe a completed
configuration; they are not embedded in its system closure.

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
`--argstr configuration beaglev-fire-btrfs-cross` to each deployment-helper
build command. Without this argument they continue to build ext4.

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
build** workflow is started manually from Actions. It builds both reference
systems and the recovery tools, then tests generation management, Btrfs, and
installation/restoration on disposable disks. Logs and manifests are saved as
workflow artifacts. Neither workflow accesses a physical board.

## Install on eMMC

The workstation installer replaces only the existing root filesystem and the
BSP's verified boot files. It preserves the partition table, boot payload,
vendor FAT files, and eMMC boot0/boot1. It supports the reference ext4 and Btrfs
layouts; custom partitioning and encryption are not supported.

Installation still needs a working serial recovery path and a verified backup.
The commands below run on the **workstation**, except where marked otherwise.
The tool uses `sudo -n` for storage access: arrange workstation administrator
access first (`sudo -v` if required). It fails instead of prompting midway.

### 1. Inspect the board and its boot settings

Open the serial console with tools supplied by Nix:

```sh
nix-shell -p picocom --run 'picocom --baud 115200 --flow n /dev/ttyACM0'
```

Only one program may use the serial port. If access needs root, run the resolved
`picocom` executable through sudo inside that shell. Record the board's firmware
versions and the U-Boot output from `version`, `bdinfo`, and `printenv`; also use
`lmb dump all` if available. Keep a measured memory-layout JSON as explained in
[Memory layout reference](#memory-layout-reference). Do not reuse another
board's addresses or UUIDs without checking them.

Enter **HSS** and expose the offline eMMC:

```text
mmc
usbdmsc
```

On the workstation, inspect the device:

```sh
lsblk -o NAME,TRAN,SERIAL,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS
```

Set `device` to its stable `/dev/disk/by-id/...` path, `root_partuuid` and
`firmware_partuuid` to the two verified partition identifiers, and `serial` to
the USB serial. These are local variables, not values supplied by this project.
Unmount any automatically mounted partitions before continuing.

```sh
nix run .#installer -- inspect --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid"
```

Check the reported identity, capacity, and partition boundaries. The first
version supports the existing three-partition GPT layout. It never repartitions
or chooses a root partition automatically.

### 2. Build and export your installation

Enable the [bootloader module](#enable-the-module) in your local configuration,
using the measured memory layout, FAT UUID, and U-Boot MMC partition. Configure
your SSH public key and password-file destination as described above.

```sh
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" install-spec -o result-install-spec -L
nix run .#installer -- export --spec result-install-spec --output artifacts/install-bundle
```

For Btrfs, add `--argstr configuration beaglev-fire-btrfs-cross` to the build
command. A downstream flake can instead build its configuration's
`config.system.build.beaglevFireInstallSpec`.

The bundle contains the registered system's export, matching FIT, board settings,
and checksums. It contains no password hash or private key. Use a new output
directory for each export. Checksums detect corruption; obtain bundles from a
trusted build source. The installer verifies the FIT against the completed system
and the supplied memory ranges, but cannot detect an omitted firmware reservation.

### 3. Back up and review the installation plan

Choose a new backup directory and plan filename. The backup reads the complete
HSS-visible eMMC user area, then verifies it against a second full device read.
Keep these private: they contain the existing system and user data.

```sh
nix run .#installer -- backup --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --output artifacts/pre-install-backup
nix run .#installer -- plan --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup artifacts/pre-install-backup --bundle artifacts/install-bundle \
  --output artifacts/install-plan.json
```

Read the plan before proceeding. It identifies the device, root filesystem to
erase, preserved files, and exact system to install. Replacing managed NixOS
also verifies ownership of the old boot files. Unknown or modified boot files
stop installation; they are never deleted to make space.

To deliberately reuse an existing verified backup, add `--reuse-backup` to
`plan`. The plan records this choice. Changes made to the root filesystem since
that backup will not be recoverable from it. Device identity, protected firmware,
boot-file ownership, and capacity checks still apply.

### 4. Install and verify

Set `password_hash_file` to the protected hash file prepared earlier, outside
this repository. The plan and all inputs are rechecked before formatting.

```sh
nix run .#installer -- install --plan artifacts/install-plan.json \
  --confirm-device "$serial" --password-hash-file "$password_hash_file"
```

The installer formats the selected root, registers the closure, provisions the
password hash and fresh SSH host key, and initializes managed boot. It checks
target contents and preserved files, then unmounts everything before reporting
success. Save the printed SSH host fingerprint and public key for verification
when connecting; do not blindly replace an old known-host record.

If interrupted, keep the plan, its journal, bundle, and backup. `resume` uses the
same arguments as `install` and never automatically repeats an ambiguous format.
If it reports interrupted formatting, use backup restoration and a new plan.
For a completed installation before its first boot,
`verify --plan ... --confirm-device ...` repeats offline checks without writing
the target. After booting, use the running-system checks below.

## Boot and verify

### Start the managed installation

After the workstation reports that all mounts are released, leave HSS USB
storage mode with Ctrl-C and boot from eMMC (`mmc`, then `boot`). With the tested
vendor boot order, U-Boot loads the managed `boot.scr.uimg` automatically. Capture
the serial log and verify that it selects the expected system.

The initial generation is selected but **unconfirmed**. There is no known-good
NixOS recovery generation yet. Do not run `saveenv` or replace vendor boot files.
If boot fails, use serial/HSS and the verified backup.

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
  setting. The selected ext4 or Btrfs root and FAT firmware filesystems are mounted.
- systemd reports `running` with no failed units. HTTPS and Nix store access work.
- Serial output shows successful overlay application and startup. Ethernet has
  the expected MAC address, DHCP address, and route (`ip address`, `ip route`).
- SSH uses your key, root/password SSH login is disabled, and sudo requires the
  password you provisioned unless you enabled the private development rule. Inspect
  firewall rules with `sudo nft list ruleset`.

Use `sudo journalctl -b` to investigate errors, and compare them with the
[known limitations](#known-runtime-limitations).

For Btrfs, also run the [filesystem runtime checks](#what-the-build-checks-cover).
After validating the first boot, confirm it on **board Linux**:

```sh
sudo beaglev-fire-boot mark-good
sudo beaglev-fire-boot status
```

This creates the confirmed recovery path and permits subsequent updates.
The workstation installer does not require a separate adoption step.

## Manage boot generations

This optional feature packages completed NixOS systems into FIT images on the
board. A **default** generation starts on the next normal boot. A **confirmed**
generation is one that an administrator has checked and marked as good. These
may be different systems while you test an update.

The module is disabled by default. For a fresh installation, enable it before
exporting the installation bundle. Keep the workstation build outputs and eMMC
backup while testing updates.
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
The generation-update hook runs on the RISC-V board, even for cross-built
systems. The fresh-install tool runs separately on the x86 workstation.

### Transfer a completed system

On the **workstation**, build and export your lifecycle-enabled configuration:

```sh
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" system -o result-update -L
nix run .#installer -- export-update --system result-update --output artifacts/update-a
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

### Adopt a legacy manual installation once

Skip this section for systems installed with `beaglev-fire-installer`. It applies
only to older manually copied FIT installations.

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

Enter HSS USB storage mode and verify the same device identity again. On the
**workstation**, restore the matching root and FAT contents from the backup:

```sh
nix run .#installer -- restore --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup artifacts/pre-install-backup --confirm-device "$serial"
```

Restoration verifies the backup, requires unchanged partition boundaries and
protected boot payload, and checks both restored partitions after writing. It
leaves GPT and other partitions untouched. Wait for success before leaving USB
storage mode and booting. Use the restored system's original SSH host key.

If restoration is interrupted, repeat the same command with `--resume`. It
verifies each partition against the backup and rewrites only partitions that
still differ. Keep the board in HSS USB storage mode until verification succeeds.

`nix build .#recovery-kit` provides the same host tool plus the existing BusyBox
diagnostic FIT under `result/diagnostics/`. The diagnostic environment does not
restore data or replace HSS. This kit is a Nix package for the workstation, not a
whole-device image or a standalone bootable installer.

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

The installer checks the supplied memory layout before formatting. To inspect
the FIT ranges directly, run this against the exact exported bundle:

```sh
python3 tools/check-memory-layout.py artifacts/install-bundle/fit local/lifecycle-memory-layout.json
```

The checker verifies supplied ranges and bundle hashes; it cannot detect a
firmware reservation that was omitted from the map.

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

The installer test uses disposable GPT disks and real cross-built systems. It
checks fresh installation, explicit backup reuse, interrupted installation and
restoration, and verification without writes:

```sh
nix build .#checks.x86_64-linux.installer-systems -o result-installer-systems
nix develop --command python3 tests/run-installer.py --systems result-installer-systems
```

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

Physical tests passed for fresh ext4 and Btrfs installations, SSH and networking,
updates, rollback, data persistence, and garbage collection with two generations
retained. Restoring the previous Btrfs backup and booting the confirmed generation
through the independent recovery script also passed. The partition table, boot
payload, vendor boot files, and eMMC boot areas were preserved.

Kernel checks passed for BTF, BPF filesystem restrictions, PSI, and SysRq
interfaces. Btrfs checks passed for compressed `@root`, `@nix`, and `@home`,
read-only scrub, and zero device errors. The board had zero failed systemd units.
SysRq actions and OOM-kill behavior were not exercised.

Automated tests cover interrupted installation and restoration, explicit reuse of
an existing backup, and verification without target writes. Sudden power-loss
recovery, automatic recovery from a hung kernel, and full peripheral support
remain unverified. Raw logs, manifests, measured memory maps, and backups are
kept locally under Git-ignored `artifacts/`.
