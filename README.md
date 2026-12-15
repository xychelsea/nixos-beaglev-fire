# nixos-beaglev-fire

An experimental NixOS board support package (BSP) for the
[BeagleV Fire](https://www.beagleboard.org/boards/beaglev-fire). It provides
the following:
- a board-specific Linux kernel
- a reusable NixOS module
- a host-side installer
- generation management for the board's vendor U-Boot, so you can update, roll
  back, and recover a system you configure yourself

The board pairs RISC-V cores with an FPGA. This BSP keeps the vendor firmware
(HSS and OpenSBI) and FPGA gateware as they are. The optional initialization
step installs a source-built U-Boot payload on eMMC.

> **Warning:** Installation replaces the operating system on the selected root
> partition. Whole-device initialization replaces the partition layout too.
> Keep a verified backup of data you need and working serial access. This project
> has been physically tested on one board and is not ready for production use.

**Contents:** [What works](#what-works) · [Before you begin](#before-you-begin) ·
[Quick start](#quick-start) · [Install](#install) ·
[Update and roll back](#update-and-roll-back) · [Recovery](#recovery) ·
[Use the module in your own flake](#use-the-module-in-your-own-flake) ·
[How boot works](#how-boot-works) · [Development](#development) ·
[Explore the FPGA](#explore-the-fpga) · [Known limitations](#known-limitations)

## What works

These features have been tested:
- Booting NixOS from ext4 or compressed Btrfs on eMMC.
- Ethernet with DHCP, SSH key login, DNS, and HTTPS.
- Installing and restoring the supported filesystem layouts. The existing
  partition table, firmware partitions, and vendor boot files are preserved.
- Selecting boot generations, keeping a confirmed recovery system, and rolling
  back to a previous configuration.
- Cross-compiling on an x86-64 Linux host for the RISC-V board.

The [blank-eMMC workflow](#initialize-blank-emmc) creates three partitions
and installs U-Boot. We tested it on one board with ext4. Linux loaded the
default cape and M.2 overlays. The new layout has passed Btrfs tests on a
disposable disk only.

These are not supported:
- **Storage layout:** encryption, swap, and custom partition layouts. Ordinary
  installs preserve the layout; only explicit initialization repartitions it.
- **Automatic recovery:** a hung kernel is not recovered from automatically.
- **Installer image:** there is no standalone installer image. Installation
  runs on a host and writes to the eMMC through the board's HSS USB storage
  mode.
- **Peripherals:** support is incomplete. See
  [known limitations](#known-limitations).

## Before you begin

You need:

- An **x86-64 Linux host** with Nix and Git, with the `nix-command` and `flakes`
  experimental features enabled. Other host architectures are not validated.
- A BeagleV Fire with network access and the tested vendor firmware: HSS
  `0.99.36-BVF-0.3.0` and OpenSBI `1.2`. Existing-layout installs were tested
  with U-Boot `2025.07-linux4microchip+fpga-2025.10-g39c0ca7a59bc`; blank-eMMC
  initialization supplies `2025.07-linux4microchip+fpga-2025.10-nixos`.
- A serial connection at 115200 baud and a way to reset the board.
- Administrator access on the host, and on the board if it already runs Linux.
- Disk space for builds, exported systems, and a full eMMC backup. A backup of
  the 16 GB eMMC alone needs about 16 GB.

Commands in this guide are labelled with where they run:

| Label | Where |
| --- | --- |
| **Host** | Your Linux machine. The step also names the working directory. |
| **Board Linux** | A shell on the board, over SSH or serial login. |
| **HSS** | The vendor recovery console, over serial before Linux starts. |
| **U-Boot** | The bootloader console, over serial before Linux starts. |

Don't paste HSS or U-Boot commands into a Linux shell. Values written as
`REPLACE_WITH_...` or `VERIFIED_...` must come from your own board or setup.

## Quick start

Start on the host with the full commit from the
[prerelease notes](https://github.com/xychelsea/nixos-beaglev-fire/releases).
Use the same revision for the installer, boot firmware and your configuration.

```sh
revision=REPLACE_WITH_FULL_BSP_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
```

The [binary cache](#binary-cache) can save you a long cross-build. Enable it
before building the firmware or your system. Then follow the [installation
steps](#install).

1. For blank eMMC, [initialize it first](#initialize-blank-emmc). Otherwise,
   record the existing partitions. Record the FAT UUID and U-Boot memory layout.
2. Create your configuration repository from the template, then fill in
   `board-settings.nix` and `memory-layout.json`.
3. Build an installation spec, then export an installation bundle.
4. In HSS, run `usbdmsc` to expose the eMMC to the host.
5. Write an installation plan using either an existing-system backup or the
   receipt from fresh initialization.
6. Install from the plan, then verify the result.
7. Boot the board, check the system, then run `beaglev-fire-boot mark-good`.

Later updates are built from the same repository and installed on the board with
`nixos-rebuild boot`. You don't reinstall.

## Install

The installer writes a system from **your own configuration repository**. That
repository holds your board settings and services; the BSP supplies hardware
support and tools.

Once the boot foundation exists, the normal installation step replaces the
selected root filesystem and any BSP-owned boot files. It keeps the following:
- the partition table
- the boot payload
- the vendor FAT files
- the protected eMMC boot areas

### Initialize blank eMMC

Skip this section if you want to preserve the board's current partition layout.
It uses a Nix-built host tool, then the same configuration template and
`nixos-install` workflow as an existing-layout installation. HSS and compatible
gateware must already work. It does not repair or program gateware.

**Host, an empty working directory** — Set `bsp` as shown in
[Quick start](#quick-start). Keep the initialization files in this directory.

```sh
nix build "$bsp#boot-firmware" -o result-boot-firmware
mkdir -p artifacts
```

The package contains Microchip U-Boot, the boot image HSS loads, setup
scripts, source references, and licenses. Keep the result link until
installation finishes.

Connect serial at 115200 baud with `nix-shell -p picocom` as shown below.
**HSS, serial console:** interrupt startup, then run `mmc` and `usbdmsc`.
**Host:** identify the newly exposed eMMC; never infer its device name from an
old session. Unmount any automatically mounted partitions.

```sh
lsblk -o NAME,TRAN,SERIAL,SIZE,FSTYPE,MOUNTPOINTS
ls -l /dev/disk/by-id/usb-*
device=/dev/disk/by-id/REPLACE_WITH_BOARD_STORAGE_ID
serial=REPLACE_WITH_USB_SERIAL
sudo -v
nix run "$bsp#installer" -- plan-initialize --device "$device" \
  --firmware result-boot-firmware --output artifacts/initialize.json
```

Planning reads the entire device to see if it is blank. Several later steps
also read the whole disk or root partition to check for changes. Each pass took
about 11 minutes on our 16 GB board. Keep the USB cable connected while the
byte counter on the serial console is advancing.

Read the printed plan before applying it. It creates a 4 MiB U-Boot partition,
a 512 MiB FAT32 boot partition, and a root partition using the remaining space.
The first partition uses the type HSS expects. Disk tools label it “BIOS boot.”

For an existing or damaged disk, the command refuses to proceed without
`--replace`. To preserve its current contents, first run `backup-disk --device
"$device" --output /YOUR/PRIVATE/BACKUP`, then add `--replace --backup
/YOUR/PRIVATE/BACKUP` to `plan-initialize`. Existing verified installer backups
containing `emmc.img` and `backup.json` can also be used if they match the disk.
If no data needs preserving, use `--replace --discard-existing-data` instead.
Initialization is not a secure erase. It does not write SPI flash or eMMC's
separate hardware boot areas.

Apply the reviewed plan and verify it:

```sh
sudo -v
nix run "$bsp#installer" -- initialize --plan artifacts/initialize.json \
  --confirm-device "$serial"
sudo -v
nix run "$bsp#installer" -- verify-initialization --plan artifacts/initialize.json \
  --confirm-device "$serial"
receipt=$(realpath artifacts/initialize.json.receipt.json)
sudo cat artifacts/initialize.json.receipt.json
```

Keep the plan, journal, and receipt. If interrupted, repeat `initialize` with
`--resume`. It rechecks the device before replaying an unfinished stage.
Initialization cannot resume after NixOS installation has claimed its receipt.

**HSS** — Press Ctrl-C to leave USB storage mode. Run `mmc`, then `boot`.

**U-Boot** — Interrupt autoboot and run these commands one at a time.

```text
version
bdinfo
printenv scriptaddr boot_scripts no_of_overlays dtbo_image0 dtbo_image1
part list mmc 0
fatls mmc 0:2
```

Check that partition 2 is named `firmware` and contains `boot.scr` and
`recovery.scr`. Record the [memory map](#memory-map) from `bdinfo`, including
the reserved regions. Check the overlay count and record every overlay address.
Do not change the saved environment or gateware.

Continue with steps 2 and 3 below to create and build your configuration. Use the
receipt's `identity.firmwareUUID` in `board-settings.nix`; the same value is in
`artifacts/initialize.json.disk-settings.nix` if you prefer to copy and import
that nonsecret Nix file. Record `identity.rootPartuuid` and
`identity.firmwarePartuuid` for the installation command. No partition IDs need
to be guessed before initialization.

Run `reset` in U-Boot, interrupt HSS, then run `mmc` and `usbdmsc` again.
Recheck the device identity on the host. In step 4, skip
creating a backup of the newly initialized root and use this plan command
instead. Run it from your configuration directory, with the absolute receipt
path and the recorded identifiers:

```sh
root_partuuid=REPLACE_WITH_ROOT_PARTUUID
firmware_partuuid=REPLACE_WITH_FIRMWARE_PARTUUID
sudo -v
nix run "$bsp#installer" -- plan --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --initialized "$receipt" --bundle artifacts/install-bundle \
  --output artifacts/install-plan.json
```

Steps 5 and 6 install and confirm NixOS normally. The first generation starts
unconfirmed; a recovery generation exists only after a successful `mark-good`.
Later rebuilds do not repartition eMMC or replace the U-Boot payload.

**Whole-device recovery:** if you chose a full backup, `restore-disk --device
"$device" --backup /YOUR/PRIVATE/BACKUP --confirm-device "$serial"` restores the
entire exposed user area, including GPT. Use `--resume` after interruption;
matching ranges are verified and skipped. This differs from the existing
`restore` command, which preserves GPT and restores only root and FAT.
If root formatting was interrupted, restore that backup or explicitly initialize
a new replacement plan; do not bypass the installation journal's refusal.

### 1. Inspect the board

For newly initialized storage, use the receipt and U-Boot inspection above;
there is no board Linux to inspect yet.

**Host, any directory:** open the serial console. `/dev/ttyACM0` is an example.
If the port needs root, run the resolved `picocom` binary through sudo inside
that shell.

```sh
export serial_device=/dev/ttyACM0
nix-shell -p picocom --run 'picocom --baud 115200 --flow n "$serial_device"'
```

**Board Linux, any directory:** record the storage layout.

```sh
lsblk -o NAME,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS
```

You need three values from this output:
- the root partition's **PARTUUID** (for the installer)
- the firmware partition's **PARTUUID** (for the installer)
- the FAT filesystem's **UUID** (for the boot module)

A UUID identifies a filesystem and a PARTUUID identifies a partition. They are
different values.

**U-Boot, serial console:** interrupt autoboot and record the output of
`version`, `bdinfo`, `printenv`, and `lmb dump all` (if available). Note the MMC
device and partition that hold the vendor FAT files. You'll use these
measurements for the [memory map](#memory-map). Never copy another board's
identifiers or memory reservations.

### 2. Create your configuration

**Host, a parent directory of your choice:** use the full commit of a tested BSP
revision.

```sh
revision=REPLACE_WITH_FULL_BSP_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
mkdir my-beaglev-fire && cd my-beaglev-fire
git init
nix flake init --template "$bsp"
```

This is **your configuration directory** for the rest of the guide.

In `flake.nix`, set `inputs.beaglev-fire.url` to the same revision-qualified
URL. Leave `nixpkgs.follows` as it is, so your system uses the BSP's tested
Nixpkgs. In a new shell, set `revision` and `bsp` again.

Fill in `board-settings.nix`:

| Setting | Value |
| --- | --- |
| `sshPublicKey` | Your SSH **public** key, for logging in as `nixos`. |
| `firmwareUUID` | The FAT filesystem UUID (format `XXXX-XXXX`). |
| `mmcBootPartition` | The U-Boot MMC device and partition, as `device:partition`, for example `0:2`. |
| `memoryLayout` | Change `null` to `./memory-layout.json` once you have created it from the [memory map](#memory-map) steps. |

The template refuses to build until every setting is filled in. It enables
generation management and keeps two generations.

Ext4 is the default root filesystem. To use Btrfs, change
`beaglev-fire.nixosModules.minimal` to `beaglev-fire.nixosModules.btrfs` in
`flake.nix`. Btrfs puts compressed `@root`, `@nix`, and `@home` subvolumes on
the filesystem labelled `nixos`.

**Credentials.** SSH password login and root SSH login are disabled. The
`nixos` account uses your SSH key for login, and a separate password for local
login and sudo. The installer places the password hash at
`/var/lib/nixos/secrets/nixos-password` on the board.

**Host, any directory:** create the hash in a new private file outside your
repository. The command prompts for the password, so it never reaches your
shell history.

```sh
password_hash_file="$HOME/beaglev-fire-password.hash"
(umask 077; nix-shell -p mkpasswd --run 'mkpasswd -m yescrypt' > "$password_hash_file")
```

Never put passwords, hashes, or private keys in Nix files, Git, logs, or command
arguments.

#### Binary cache

The project's Cachix cache holds prebuilt kernels and
reference systems. Nix offers it for commands run directly against the BSP, such
as `nix run "$bsp#installer"`, but not for builds of your own flake. To enable it
for every build, run:

```sh
nix shell --inputs-from "$bsp" nixpkgs#cachix --command cachix use nixos-beaglev-fire
```

The cache's signing key is
`nixos-beaglev-fire.cachix.org-1:CxnMtwcWTw/b36Es6qZYmYDu4bX+ji4cPMNqGpVwdXI=`.
Downloads need no account. Your own configuration still needs some local builds.

### 3. Build and export

**Host, your configuration directory:** make the files visible to Nix, lock the
inputs, and build an installation spec.

```sh
git add flake.nix configuration.nix board-settings.nix memory-layout.json .gitignore
nix flake lock
git add flake.lock
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.beaglevFireInstallSpec -o result-install-spec
nix run "$bsp#installer" -- export --spec result-install-spec --output artifacts/install-bundle
```

The bundle contains the following:
- the system closure
- the matching FIT image
- your board settings
- checksums

It contains no password hash or private key. Each export needs a new output
directory. Keep the `result-install-spec` link until installation is finished,
so that Nix garbage collection can't remove what it depends on.

### 4. Expose the eMMC and back it up

**HSS, serial console:** reset the board into HSS, then expose the eMMC.

```text
mmc
usbdmsc
```

**Host, your configuration directory:** find the new device.

```sh
lsblk -o NAME,TRAN,SERIAL,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS
ls -l /dev/disk/by-id/usb-*
```

Set these variables from that output, and unmount any partitions the host
mounted automatically:

```sh
device=/dev/disk/by-id/REPLACE_WITH_BOARD_STORAGE_ID
root_partuuid=REPLACE_WITH_ROOT_PARTUUID
firmware_partuuid=REPLACE_WITH_FIRMWARE_PARTUUID
serial=REPLACE_WITH_USB_SERIAL
backup_dir="$HOME/beaglev-fire-backups/pre-install"
```

The backup directory must be new. A backup contains your existing system and
data, so keep it private.

The installer runs storage commands with `sudo -n`. Run `sudo -v` first: the
installer fails rather than stopping midway to ask for a password.

```sh
nix run "$bsp#installer" -- inspect --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid"
```

Check the reported identity, capacity, and partition boundaries. If they don't
match the board, stop. The installer never picks partitions for you.

```sh
nix run "$bsp#installer" -- backup --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --output "$backup_dir"
nix run "$bsp#installer" -- plan --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup "$backup_dir" --bundle artifacts/install-bundle \
  --output artifacts/install-plan.json
```

The backup reads the whole device a second time to verify itself. Read the plan
before you continue: it names the root filesystem to erase, the files to keep,
and the system to install. Unknown or modified boot files stop the installation.

To reuse an existing verified backup, set `backup_dir` to it, skip `backup`, and
add `--reuse-backup` to `plan`. Anything changed since that backup can't be
restored from it.

### 5. Install and verify

**Host, your configuration directory:**

```sh
sudo -v
nix run "$bsp#installer" -- install --plan artifacts/install-plan.json \
  --confirm-device "$serial" --password-hash-file "$password_hash_file"
```

The installer does the following:
1. Re-checks the plan.
2. Formats the root filesystem.
3. Imports the system closure.
4. Installs your credentials and a new SSH host key.
5. Sets up generation management.
6. Verifies the result and releases every mount.

It then prints the new SSH host key and its fingerprint. Save them for your
first connection.

If the installation is interrupted, keep the plan, journal, bundle, and backup.
Run the same command with `resume` in place of `install`. If an interrupted
format leaves the root in an unknown state, the installer can't resume. Restore
from the backup instead, then make a new plan.

To check the installation again before the first boot, without writing to the
device, run:

```sh
nix run "$bsp#installer" -- verify --plan artifacts/install-plan.json \
  --confirm-device "$serial"
```

### 6. Boot and confirm

Wait until the host reports that all mounts are released.

**HSS, serial console:** leave USB storage mode with Ctrl-C, then run `mmc` and
`boot`. U-Boot loads the BSP's `boot.scr.uimg` automatically. Watch the serial
output to confirm the expected system is selected. Never run `saveenv` or
replace vendor boot files.

The first generation boots but isn't confirmed yet, so there is no recovery
generation. Log in as `nixos` at the board's DHCP address, using your key and
the saved host fingerprint. Then [verify and confirm the boot](#verify-and-confirm-a-boot).
If the boot fails, see [Recovery](#recovery).

### Memory map

The FIT image, the boot scripts, the decompressed kernel, and the device tree
each need their own free area of RAM. Use your U-Boot measurements from step 1
to account for every RAM bank and every reservation:
- HSS and OpenSBI
- the gateware
- relocated U-Boot code, stack, and heap
- overlay buffers
- the kernel's full memory footprint, including BSS

Nominal RAM size and zeroed `/proc/iomem` addresses are not a usable map.

**Host, your configuration directory:** create `memory-layout.json`. Every
uppercase string is a placeholder.

```json
{
  "ram": [{"start": "MEASURED_BANK_START", "size": "MEASURED_BANK_SIZE"}],
  "reserved": [{"name": "firmware reservation", "start": "MEASURED_START", "size": "MEASURED_SIZE"}],
  "fitAddress": "VERIFIED_FIT_BUFFER",
  "scriptAddress": "VERIFIED_GENERATION_SCRIPT_BUFFER",
  "fdtWorkspaceBytes": "VERIFIED_DTB_AND_OVERLAY_CAPACITY",
  "bootstrapAddress": "MEASURED_UBOOT_SCRIPTADDR",
  "bootstrapReclaimableReservedNames": []
}
```

List every bank and reservation separately. Strings may be hexadecimal, such as
`0x80000000`. Numbers are bytes.

The kernel loads at `0x80200000` and the device tree at `0x8a000000`; leave room
around them for firmware fixups and overlays. The initrd stays inside the FIT.

`bootstrapAddress` must equal U-Boot's existing `scriptaddr`. That buffer is
where the small script that selects a generation runs, and it must not overlap
other boot objects or live firmware. Leave `bootstrapReclaimableReservedNames`
empty, unless measurements show that a named reservation is used only by Linux
after the bootstrap finishes.

The installer checks the ranges you supply before formatting anything. It can't
detect a reservation that's missing from your map. If you can't establish the
map, stop and investigate the firmware layout first.

## Update and roll back

Keep your configuration repository, its lock file, your memory map, and an
offline backup. A NixOS rollback changes the system configuration. It doesn't
restore home directories or application data.

`sudo beaglev-fire-boot status` on **Board Linux** shows the following, which
can differ while you test an update:
- the running system
- the next-boot default
- the confirmed recovery system
- the NixOS profile

### Verify and confirm a boot

**Board Linux:**

```sh
cat /proc/cmdline
readlink -f /run/current-system /run/booted-system
findmnt / ; findmnt /boot/firmware
systemctl is-system-running; systemctl --failed --no-pager
curl --fail --max-time 20 https://cache.nixos.org/nix-cache-info
```

Check the following:
- Both system links point to the system you installed, as recorded in the
  bundle or in the update's `system-path`.
- The root and `/boot/firmware` filesystems are mounted.
- systemd reports `running` with no failed units.
- HTTPS works.
- The serial log shows the overlays applied.
- `ip address` shows the expected MAC address and DHCP address.
- SSH accepts only your key.
- sudo asks for your password.

For problems, start with `sudo journalctl -b`. On Btrfs, also run
`tests/check-btrfs-runtime.sh` on the board (see [Tests](#tests)).

When the boot looks right, confirm it:

```sh
sudo beaglev-fire-boot mark-good
sudo beaglev-fire-boot status
```

`mark-good` checks that the intended system really booted. It compares the
kernel release, command line, boot files, and systemd health with that
generation's manifest. Only then does it record the generation as the recovery
system. Updates are refused until a generation is confirmed.

### Build and transfer an update

**Host, your configuration directory:** point `inputs.beaglev-fire.url` at the
new BSP commit, then set `revision` and `bsp` to match.

```sh
revision=REPLACE_WITH_FULL_BSP_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
nix flake update beaglev-fire
git diff -- flake.nix flake.lock
```

Commit the change, then build and export the system:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel -o result-update
nix run "$bsp#installer" -- export-update --system result-update --output artifacts/update-a
scp -r artifacts/update-a nixos@REPLACE_WITH_BOARD_ADDRESS:
```

Keep `result-update` until the update is deployed.

**Board Linux, home directory:** verify and import the closure.

```sh
cd ~/update-a
sha256sum -c SHA256SUMS
sudo nix-store --import < system.closure
target=$(cat system-path)
```

Stop if either step fails. Checksums detect corruption, not an untrusted sender,
so only import archives from your own build host.

### Install, boot, and confirm an update

**Board Linux, same shell:**

```sh
sudo "$target/sw/bin/nixos-rebuild" boot --store-path "$target"
sudo "$target/sw/bin/beaglev-fire-boot" status
sudo reboot
```

Keep serial logging running during the reboot. Then repeat the
[boot checks](#verify-and-confirm-a-boot), test the services and hardware you
rely on, and run `sudo beaglev-fire-boot mark-good`.

`nixos-rebuild boot` and `nixos-rebuild switch` both build and install the FIT
through the bootloader hook. `test`, `dry-activate`, and plain builds leave the
boot selection alone. If you used `switch`, reboot before `mark-good`: `switch`
doesn't replace the running kernel.

### Select a previous generation

**Board Linux:** once two systems have been installed, roll back with:

```sh
sudo nixos-rebuild boot --rollback --no-reexec --no-flake
sudo beaglev-fire-boot status
sudo reboot
```

`--no-reexec` and `--no-flake` let the rollback work without a NixOS
configuration on the board. Without `--no-reexec`, the command can fail with
`file 'nixos-config' was not found`.

`sudo beaglev-fire-boot status` lists the retained generation IDs. To boot one
directly, run `sudo beaglev-fire-boot set-default ID`. To boot the confirmed
system, run `set-default known-good`. This changes the boot selection but not
the NixOS profile. After booting it, align the profile with
`sudo nixos-rebuild boot --store-path "$(readlink -f /run/booted-system)"`.

**U-Boot, serial console:** for a one-time choice, run the following, using a
generation ID or `known-good`:

```text
setenv nixos_generation known-good
run bootcmd
```

Never run `saveenv`. After a reset, the default generation boots again, and an
unknown ID is rejected.

If the selector or a generation fails to load before Linux starts, the bootstrap
falls back to the confirmed recovery script. It doesn't detect a kernel hang or
a failed userspace. Reset before you retry: after a failed attempt, vendor
fallbacks are disabled for that U-Boot session, so the vendor image is never
booted against the NixOS root.

### Space and garbage collection

The default limit is two generations. Before copying a new FIT, the boot manager
checks free FAT space and may retire the oldest generation that isn't protected.
The confirmed, running, and booted systems are always protected. If those fill
every slot, the update stops: confirm the tested update with `mark-good` first.
Never delete vendor files to make room.

The following paths are involved:
- `/nix/var/nix/gcroots/beaglev-fire/` holds the garbage-collection roots for
  retained generations, so cleaning old NixOS profiles never removes a
  generation that still has a boot image.
- `/var/lib/beaglev-fire/` holds the boot manager's state.
- `/boot/firmware/nixos/` holds the managed boot files.

The next boot-manager command resumes an interrupted update. FAT can still be
damaged by sudden power loss, so keep serial and HSS access, and your backup.

If a rebuild fails, **run `sudo beaglev-fire-boot status` before rebooting**.
`profileMatchesDefault` shows whether the NixOS profile has moved on while the
boot default stayed put. Fix the cause and rebuild.

Changing memory addresses, mount identity, or the bootstrap needs an explicit
migration, not an ordinary update.

## Recovery

### Boot the confirmed system directly

If the normal selector is broken, interrupt U-Boot and load
`nixos/recovery.scr` yourself. It contains the confirmed generation's boot
settings and doesn't read `nixos/selection.scr`. It still needs that
generation's FIT on the FAT partition and its system on the root filesystem.

**U-Boot, serial console:** use your measured script buffer, which must have a
full 64 KiB free, and your MMC partition.

```text
setenv recovery_part VERIFIED_DEVICE:PARTITION
setenv recovery_addr VERIFIED_SCRIPT_BUFFER
if load mmc ${recovery_part} ${recovery_addr} nixos/recovery.scr 0x10000; then source ${recovery_addr}; fi
```

This doesn't change the persistent default. If it fails, save the serial output
and reset before trying again.

### Restore from the backup

Repeat [step 4](#4-expose-the-emmc-and-back-it-up) to enter HSS USB storage mode
and set `device`, `root_partuuid`, `firmware_partuuid`, and `serial` again. Set
`backup_dir` to your backup, and `bsp` to the BSP revision that made it.

**Host, your configuration directory:**

```sh
nix run "$bsp#installer" -- restore --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup "$backup_dir" --confirm-device "$serial"
```

Restoration does the following:
- verifies the backup
- requires the same partition boundaries and boot payload
- checks both partitions after writing them
- leaves the GPT and the other partitions untouched

The restored system keeps its original SSH host key. If restoration is
interrupted, run the same command with `--resume`. Partitions that already
match are not rewritten. Stay in USB storage mode until it succeeds.

`nix build "$bsp#recovery-kit"` bundles the host installer, this README, and a
small BusyBox diagnostic FIT under `result/diagnostics/`. The kit is a host
package, not a bootable installer or a disk image.

## Use the module in your own flake

The [template](templates/default) is the simplest starting point. To add the
board to an existing flake instead:

```nix
{
  inputs = {
    beaglev-fire.url = "github:xychelsea/nixos-beaglev-fire/REPLACE_WITH_FULL_BSP_COMMIT";
    nixpkgs.follows = "beaglev-fire/nixpkgs"; # the tested Nixpkgs
  };

  outputs = { nixpkgs, beaglev-fire, ... }: {
    nixosConfigurations.board = nixpkgs.lib.nixosSystem {
      modules = [
        beaglev-fire.nixosModules.default   # hardware support only
        beaglev-fire.nixosModules.minimal   # optional reference policy (or .btrfs)
        { nixpkgs.buildPlatform = "x86_64-linux"; } # omit to build natively on RISC-V
        ./configuration.nix
      ];
    };
  };
}
```

The flake's module outputs:

| Module | What it does |
| --- | --- |
| `nixosModules.default` | Kernel, device tree, console, initrd, and `system.build.fitImage`. It sets no users, filesystems, or services. |
| `nixosModules.minimal` | Reference policy: ext4 root labelled `nixos`, DHCP, nftables firewall, key-only SSH, and a `nixos` user with no credentials. |
| `nixosModules.btrfs` | `minimal` with compressed `@root`, `@nix`, and `@home` Btrfs subvolumes. |

To install with the BSP's installer and boot manager, also set the following
(the template's `configuration.nix` does this):

```nix
fileSystems."/boot/firmware" = {
  device = "/dev/disk/by-uuid/XXXX-XXXX";
  fsType = "vfat";
  options = [ "umask=0077" ];
};
boot.loader.beaglev-fire = {
  enable = true;
  firmwareUUID = "XXXX-XXXX";
  mmcBootPartition = "0:2";
  memoryLayout = ./memory-layout.json;
};
users.users.nixos = {
  openssh.authorizedKeys.keys = [ "ssh-ed25519 ..." ];
  hashedPasswordFile = "/var/lib/nixos/secrets/nixos-password";
};
```

| `boot.loader.beaglev-fire.*` | Default | Notes |
| --- | --- | --- |
| `enable` | `false` | Installs each generation's FIT through `nixos-rebuild`. |
| `firmwareUUID` | none | FAT filesystem UUID, `XXXX-XXXX`. Required. |
| `mmcBootPartition` | none | U-Boot `device:partition`. Required. |
| `memoryLayout` | `null` | Path to your measured [memory map](#memory-map). Required. |
| `configurationLimit` | `2` | Generations to keep. At least 2. |
| `firmwareMountPoint` | `/boot/firmware` | The installer supports only the default. |

The installer also requires the following:
- specialisations and initrd secrets are not supported
- the password hash must live under `/var/lib/nixos/secrets/`
- the root must use the ext4 or Btrfs reference layout

To grant the `nixos` user passwordless sudo on a board only you administer,
add this to your private configuration:

```nix
security.sudo.extraRules = [ {
  users = [ "nixos" ];
  commands = [ { command = "ALL"; options = [ "NOPASSWD" ]; } ];
} ];
```

**Board packages.** The module doesn't need the overlay. To use or customise the
board's packages, add `beaglev-fire.overlays.default` to `nixpkgs.overlays`. It
provides `pkgs.beaglevFire.{source, kernel, kernelPackages, bootTest}`. On an
x86 package set, use `pkgs.pkgsCross.riscv64.beaglevFire`. To replace the kernel
and have `kernelPackages` follow it, use `beaglevFire.overrideScope` in a later
overlay.

Only the locked Nixpkgs revision is tested: x86 cross builds and native RISC-V
evaluation.

## How boot works

1. **HSS** (Hart Software Services) starts the vendor U-Boot.
2. **U-Boot** runs the BSP's `boot.scr.uimg`, which reads the generation selector
   on the FAT partition. It then loads that generation's FIT image and applies
   the gateware's device-tree overlays.
3. **Linux** starts the NixOS initrd, which mounts the root filesystem.
4. **NixOS** activates the generation named on the kernel command line.

The FIT holds the kernel, device tree, and initrd, not the root filesystem. The
installer writes the first FIT and the system closure together. After that, the
bootloader hook builds a FIT for each new generation.

| Term | Meaning |
| --- | --- |
| eMMC | The board's built-in flash storage. |
| Gateware | The configuration that defines the FPGA's hardware. |
| Device tree (DTB) | A description of the hardware for Linux. DTBO files are overlays. |
| FIT image | A U-Boot bundle of kernel, device tree, and initrd. |
| System closure | A built NixOS system and all its Nix store dependencies. |
| Generation | One built version of your NixOS configuration. |
| Manifest | A file recording a generation's system, boot arguments, and checksums. |

## Development

The `boot-firmware` package builds the eMMC boot foundation from pinned sources.
Its payload and FAT setup scripts are separate from per-generation FIT images.
To test initialization and full-device recovery on disposable loop disks:

```sh
nix build .#boot-firmware -o result-boot-firmware
nix build .#legacyPackages.x86_64-linux.heavyChecks.installer-systems -o result-installer-systems
sudo -v
nix develop --command python3 tests/run-initialize.py --firmware result-boot-firmware --systems result-installer-systems
```

The full-build CI workflow runs this test for ext4 and Btrfs. Physical validation
must separately cover U-Boot startup, gateware overlays, first boot, updates,
rollback, and recovery before claiming blank-eMMC support for a firmware version.

```sh
git clone https://github.com/xychelsea/nixos-beaglev-fire.git
cd nixos-beaglev-fire
nix develop
```

Nix only sees files that Git tracks, so `git add -N` any new file before
building. Don't use `path:.` to get around this: it copies ignored private
files into the store. `local/` and `artifacts/` are ignored working
directories.

| Path | Contents |
| --- | --- |
| `flake.nix` | All outputs. |
| `modules/` | The board module (`default.nix`) and boot manager options (`bootloader.nix`). |
| `configurations/` | The `minimal` and `btrfs` reference policies. |
| `overlays/`, `packages/default.nix` | The `pkgs.beaglevFire` package scope. |
| `packages/kernel/` | Vendor kernel source, patches, defconfig, and NixOS kernel options. |
| `packages/fit-image/` | The FIT builder and U-Boot boot script for full systems. |
| `packages/bootloader/` | `beaglev-fire-boot`, the on-board generation manager. |
| `packages/boot-firmware/` | U-Boot and the setup scripts for blank eMMC. |
| `packages/installer/` | `beaglev-fire-installer`, the host installer. |
| `packages/boot-test/` | A separate BusyBox diagnostic FIT. |
| `fpga/` | Board inspector, GPIO loopback test, and simulated register bank. |
| `docs/images/` | [GPIO loopback](#gpio-loopback-testing) wiring diagram and photo. |
| `templates/default/` | The configuration repository template. |
| `tests/` | Checks, integration scripts, and on-board runtime checks. |

### Explore the FPGA

**Host, in this repository** — You can try the simulation without a board.
Run `nix run .#fpga-register-demo` and look for `PASS: 283 APB transfers`.
The [example](fpga/examples/apb-registers) simulates a small peripheral on
the Advanced Peripheral Bus (APB3). The testbench acts as the CPU and checks
each read and write, including what happens after a reset or an invalid access.

| Byte offset | 32-bit register | Access |
| --- | --- | --- |
| `0x00` | Device ID `0x42564631` (“BVF1”) | Read only |
| `0x04` | Scratch value, cleared by reset | Read and write |
| `0x08` | Version `0x00010000` (1.0) | Read only |

These offsets belong to the simulation. The example has no assigned address
on the board. To see the signals change over time, use a graphical host.

```sh
nix develop .#fpga
fpga-register-demo --vcd
gtkwave registers.vcd
```

The shell includes Icarus Verilog for simulation, Verilator for lint checks,
Yosys for generic synthesis, GTKWave for viewing waveforms, and Python.
Move or rename `registers.vcd` before generating another waveform.

**With a running board** — Replace `HOST` with a working SSH destination
such as `nixos@beaglev-fire`. The inspector uses key-based SSH and reads
Linux device information without administrator access.

```sh
nix run .#fpga-inspect -- --ssh HOST
nix run .#fpga-inspect -- --ssh HOST --json
```

Use `-F FILE` for a custom SSH configuration. From a checkout on the board,
omit `--ssh HOST`. The report lists overlays, bus address ranges, device
drivers and kernel options when available. A device tree entry describes
what Linux expects. It cannot prove that the hardware responds. These tools
leave the FPGA and its registers untouched.

#### Compare your board with the default design

Save an inventory on the host. You can compare it again with the board
disconnected. Keep local reports out of Git.

```sh
mkdir -p artifacts
nix run .#fpga-inspect -- --ssh HOST --json > artifacts/inventory.json
nix run .#fpga-inspect -- --from-json artifacts/inventory.json --check-default
```

For a live comparison, run `nix run .#fpga-inspect -- --ssh HOST --check-default`.
Add `--json` for a machine-readable report with a `comparison` section.

| Result | Meaning |
| --- | --- |
| Matches | Linux reports the expected configuration. |
| Limitations | A known issue on the reference board is also present here. |
| Unavailable | Evidence is missing. Older captures omit GPIO and clock details. |
| Differences | A device, driver or setting differs. Check your design and kernel version. |

The comparison exits with 0 when there are no unexpected differences, 1
when differences exist, or 2 if collection or input validation fails.
An empty UIO or FPGA manager class means Linux has no registered device
of that type. Enabling a kernel option alone does not create one.

The [reference design](https://openbeagle.org/beaglev-fire/gateware/-/commit/fd28a2ca1789cdc11377030221c4ef873166c523)
uses the default cape and M.2 overlays, both labelled `BVF-0.3.0-7-gfd28a2c`.
We matched those labels to HSS design `CI_DEFAULT_FD28A2CA1789CDC1137`
version `02.00.2` using the [vendor's identification guide](https://docs.beagleboard.org/boards/beaglev/fire/demos-and-tutorials/gateware/how-to-find-out-whats-on-the-board.html).
The inspector reads the Linux view. It cannot verify the programmed bitstream.

On this design the cape overlay changes the driver identifier for P8 and P9,
leaving two GPIO controllers unbound. The base tree and cape overlay both
request the voltage-enable line. Linux ignores the overlay's misspelled
`output_high` setting. [Issue #8](https://github.com/xychelsea/nixos-beaglev-fire/issues/8)
tracks the diagnosis and [GPIO loopback tests](#gpio-loopback-testing).
The three PWM controllers each report 16 channels. Their outputs remain untested.

To reproduce the findings on the host, run
`nix build -L .#legacyPackages.x86_64-linux.heavyChecks.fpga-device-tree`.
It applies the vendor overlays in both orders to a copy of the NixOS device
tree. The overlay build may warn about properties inherited from that tree.
The test also checks the optional fix below and rejects mismatched hardware
descriptions before boot.

#### Try the P8 and P9 GPIO drivers

This option is off by default. Use it only with the reference design above.
Disconnect external circuits from both headers and have a serial console
ready. Add this line to your NixOS configuration and build a new system.

```nix
hardware.beaglevFire.gpioCompatibility.enable = true;
```

After the vendor overlays load, U-Boot checks the device tree in RAM.
It restores the two GPIO driver identifiers, reserves the 14 unconnected
P9 positions and removes the duplicate voltage request. It keeps the
original voltage setting. If a check fails, the trial stops before Linux.

For a one-time test, copy the completed system to the board. Set `system`
to its full `/nix/store/…-nixos-system-…` path. On the board, run

```sh
sudo "$system/sw/bin/beaglev-fire-boot" stage "$system"
sudo beaglev-fire-boot status
```

Staging needs a free slot under the candidate's `configurationLimit` and
enough boot space. It keeps all existing generations and leaves the default
unchanged. Use the new ID for a [one-time serial boot](#select-a-previous-generation).
On the host, replace `HOST` with your SSH destination and run

```sh
nix run .#fpga-inspect -- --ssh HOST --check-gpio-compatibility
```

This checks driver binding, line names, reserved positions and PWM metadata.
It does not exercise the pins. Reboot normally to return to your default
system. A later rebuild may remove the trial to free a slot.

#### GPIO loopback testing

**Electrical testing is suspended.** Keep both headers clear. If the
fixture is still attached, shut down Linux and disconnect all board power,
including USB power, before removing it.

The [hardware trial](https://github.com/xychelsea/nixos-beaglev-fire/pull/16)
connected P8.31 to P9.12 through a 1 kΩ resistor. P9.12 read low when
software set P8.31 high. Linux can report the value it last wrote instead
of the level at the pin. We also need to verify that the FPGA stops driving
a pin when Linux releases it.

The images show the previous setup. Open either image for a larger view.
The resistor joined separate breadboard rows A1 and A5. The jumpers ran
from C1 to P8.31 and from C5 to P9.12. See the
[header pin numbers](https://docs.beagleboard.org/boards/beaglev/fire/04-expansion.html).

| Wiring diagram | Example setup |
| --- | --- |
| [![P8.31 connects to C1 and P9.12 to C5. A 1 kΩ resistor links A1 to A5.](docs/images/gpio-loopback.png)](docs/images/gpio-loopback.png) | [![BeagleV Fire with two jumper leads, a breadboard, and a serial debug probe](docs/images/gpio-loopback-photo.jpg)](docs/images/gpio-loopback-photo.jpg) |

With the [GPIO-compatible system](#try-the-p8-and-p9-gpio-drivers)
running, you can check line names and ownership without requesting either
pin. On the host, replace `HOST` with your SSH destination.

```sh
pkg=$(nix build --no-link --print-out-paths .#fpga-gpio-test)
nix-store --export $(nix-store -qR "$pkg") | ssh HOST 'sudo -n nix-store --import'
ssh HOST "sudo -n $pkg/bin/fpga-gpio-test --inspect"
```

The current package blocks `--inputs` and `--loopback` even with wiring
confirmation. Older builds lack this protection. A successful inspection
only confirms Linux metadata.

#### Check the GPIO experiment on a host

No board is needed. **Do not install the experimental kernel or program
the FPGA.** The normal installer and boot images still use the reference
kernel and the vendor design.

The vendor design fixes the configuration of both pins in the FPGA.
After the trial, both configuration registers read zero. With that value,
the Linux driver reads the output latch (the last value written) even
when Linux requested an input. A host test reproduced this behavior.
The voltage during the failed pulse is still unknown.

The experiment lets software configure only P8.31 and P9.12. Its driver
checks that each change took effect and sets the initial value before
enabling the output. The test bench checks that only one end drives the
connection and that both ends can release it.

```sh
nix build -L --no-link \
  .#checks.x86_64-linux.fpga-gpio-driver \
  .#checks.x86_64-linux.fpga-gpio-simulation
```

The first check runs Linux driver code against simulated registers.
The second uses an open behavioral model. Neither verifies the actual
Microchip IP. See the [CoreGPIO handbook](https://ww1.microchip.com/downloads/aemdocuments/documents/fpga/ProductDocuments/SupportingCollateral/CoreGPIO_HB.pdf)
and [Microchip's direction control requirements](https://github.com/polarfire-soc/platform/blob/8d52d59d8d700a63fc4b5f4835646fe49fb75818/drivers/fpga_ip/CoreGPIO/core_gpio.h#L462-L474).

<details>
<summary>Verify with local Microchip tools</summary>

Use Libero SoC 2022.3 and CoreGPIO 3.2.102 in a separate writable
directory. Keep licensed tools and generated IP outside the repository
and Nix store. To create the design without generating programming files,
run the following from the repository root with Libero on your path.

```sh
src=$(nix build --no-link --print-out-paths .#fpga-gpio-candidate-source)
work=$(mktemp -d)
cp -R "$src/." "$work/"
chmod -R u+w "$work"
(cd "$work" && libero SCRIPT:BUILD_BVF_GATEWARE.tcl)
```

In the simulator for the generated project, compile the generated
`CoreGPIO_P8_UPPER` and `CoreGPIO_P9` modules and their dependencies.
Compile `fpga/coregpio/gpio_tb.sv` as SystemVerilog with
`+define+BVF_VENDOR`. Omit `model.sv`. Run `gpio_tb` to completion and
look for `PASS generated wrappers`. For comparison, repeat in a fresh
directory with `.#fpga-gateware-source`. The original script needs
`libero SCRIPT:BUILD_BVF_GATEWARE.tcl "SCRIPT_ARGS: ONLY_CREATE_DESIGN"`
to stop before synthesis. Record the first failed transfer and the
output-enable signals. A successful simulation still requires a separate
hardware review before deployment.

</details>

#### Plan for gateware recovery

NixOS rollback restores an operating system generation. It cannot restore
FPGA programming. Before changing gateware, record the board and design
versions, HSS version, build tools and configuration. Obtain matching
known-good programming files and device-tree overlays, verify their checksums
and keep copies on a separate host. The pinned source alone cannot recover a board.

| Board state | Vendor recovery options |
| --- | --- |
| Linux boots | The vendor Linux programming workflow needs the matching bitstream, overlay data and programming tools. This BSP does not install them. |
| Linux cannot boot | Use a compatible second board running DirectC over JTAG with a matching `.dat` file, or FlashPro6 and FlashPro Express with a matching `.job` file. |

Both external routes are untested here. Verify the matching overlay data
and a working recovery method before any future hardware trial. After
recovery, check the HSS design over serial, boot Linux and compare a fresh
inventory. See the [vendor programming guide](https://docs.beagleboard.org/boards/beaglev/fire/demos-and-tutorials/gateware/gateware-full-flow.html)
and [issue #12](https://github.com/xychelsea/nixos-beaglev-fire/issues/12).

### Flake outputs

| Output | Contents |
| --- | --- |
| `nixosModules.{default,minimal,btrfs}` | See [above](#use-the-module-in-your-own-flake). `nixosModules.bootloader` holds only the boot manager options. |
| `overlays.default` | Adds `pkgs.beaglevFire`. |
| `templates.default` | Configuration repository template. |
| `nixosConfigurations.beaglev-fire[-btrfs][-cross]` | Reference systems, native or cross-built from x86-64. They have no login credentials. |
| `packages.x86_64-linux.{kernel,kernel-modules,kernel-config,source}` | The board kernel (also `default`) and its parts. |
| `packages.x86_64-linux.{fit-image,fit-image-btrfs}` | FIT bundles for the cross reference systems. |
| `packages.x86_64-linux.{installer,boot-firmware,recovery-kit,boot-test}` | Host installer, U-Boot payload, recovery kit, and diagnostic FIT. `apps.x86_64-linux.installer` runs the installer. |
| `packages.riscv64-linux.{kernel,kernel-config}` | The kernel built natively on the board. |
| `legacyPackages.x86_64-linux.heavyChecks` | Kernel and full-system checks (see [Tests](#tests)). |
| `legacyPackages.x86_64-linux.cacheRoot` | Everything pushed to the binary cache. |
| `devShells.x86_64-linux.default` | Development tools. |
| `packages.{x86_64-linux,riscv64-linux}.fpga-inspect` | Read-only Linux device inventory. |
| `packages.{x86_64-linux,riscv64-linux}.fpga-gpio-test` | Read-only inspection of P8.31 and P9.12 on RISC-V. |
| `packages.x86_64-linux.fpga-register-demo` | Run the register simulation. |
| `packages.x86_64-linux.fpga-gateware-source` | Pinned vendor design sources for inspection. |
| `packages.x86_64-linux.fpga-gpio-candidate-source` | Source for the [GPIO experiment](#check-the-gpio-experiment-on-a-host). |
| `legacyPackages.x86_64-linux.coregpioLabKernel` | Experimental RISC-V kernel for build checks only. |
| `packages.x86_64-linux.fpga-vendor-overlays` | Original overlay sources and compiled device-tree overlays. |
| `packages.x86_64-linux.fpga-hardware-baseline` | Reference hardware and design information in JSON. |
| `devShells.x86_64-linux.fpga` | FPGA simulation and design tools. |

Configurations that import the board module expose `system.build.fitImage`.
Lifecycle-enabled configurations also expose
`system.build.beaglevFireInstallSpec`.

### Tests

The pull-request checks don't compile the kernel. They cover:
- `nix flake check`: evaluation, the Python unit tests, and FIT construction
- FPGA inventory and baseline checks, APB simulation, Verilator lint and generic Yosys synthesis
- shellcheck and actionlint
- the template, evaluated as a separate flake

Run them with:

```sh
bash tests/ci-fast.sh
```

The kernel configuration, BTF, and full cross-built installer systems are
checked by:

```sh
nix build -L .#legacyPackages.x86_64-linux.heavyChecks
```

**Host, with sudo:** these integration tests use disposable loop devices.

```sh
nix develop --command python3 tests/run-fat-lifecycle.py
nix build .#legacyPackages.x86_64-linux.heavyChecks.installer-systems -o result-installer-systems
nix develop --command python3 tests/run-installer.py --systems result-installer-systems
```

GitHub Actions runs `ci-fast.sh` on every push and pull request. You start the
**Full cross build** workflow manually. It runs all the checks above, builds
both reference systems, and can push the cache root to Cachix (`push_cache`).
For a release, run it on `main` with `push_cache` enabled and set
`release_version` to the intended tag. This keeps a separate cache pin for
that version and commit. All disk tests use disposable images.

**Board Linux:** copy these scripts to the board and run them with `sudo bash`:
- `tests/check-kernel-runtime.sh` checks BTF, pressure metrics, systemd-oomd,
  SysRq, and BPF filesystem restrictions.
- `tests/check-btrfs-runtime.sh` checks the Btrfs mounts, compression, device
  errors, and a read-only scrub.

When testing a kernel change, install it with `nixos-rebuild boot` while the
previous system stays confirmed. Run both scripts, and your peripheral tests,
before `mark-good`.

## Known limitations

Kernel type information, systemd filesystem restrictions, pressure metrics, and
SysRq have passed physical checks. These limitations remain:

| Area | Limitation |
| --- | --- |
| Memory pressure | systemd-oomd is active, but the reference system has no swap and pressure-based termination is untested. |
| Flash probing | A udev rule calls a missing `mtd_probe` helper. eMMC boot is unaffected. |
| Peripherals | GPIO startup warnings, USB disconnect events, and PCIe memory-assignment warnings need investigation. A successful boot doesn't validate peripherals. |
| IPv6 | Routed IPv6 is untested. |

Report problems using the repository's issue template. Include firmware versions
and sanitized logs. Keep passwords, keys, and backups out of issues and Git.

## License

See [LICENSE](LICENSE) and [LICENSE-MIT](LICENSE-MIT).
