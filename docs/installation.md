# Install NixOS on BeagleV Fire

[Overview](../README.md) · [Maintenance](maintenance.md) · [Development](development.md)

This guide installs a system from your own configuration repository. Read the
[prerequisites and supported baseline](../README.md#before-you-begin) first.
The installer replaces the selected root filesystem and verified BSP-owned boot
files. It preserves the partition table, boot payload, vendor FAT files, and
protected eMMC boot areas. Keep a verified backup and serial recovery access.

## 1. Inspect the board

**Host — any directory:** identify the serial device; `/dev/ttyACM0` below is an
example, not a guaranteed device name. Open it with Nix-provided tools:

```sh
export serial_device=/dev/ttyACM0
nix-shell -p picocom --run 'picocom --baud 115200 --flow n "$serial_device"'
```

Only one program may use the port. If access needs administrator privileges,
run the resolved `picocom` executable through sudo inside that Nix shell.
Keep serial output for troubleshooting.

**Board Linux — any directory:** before entering recovery mode, record the
storage layout and FAT filesystem UUID:

```sh
lsblk -o NAME,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS
```

A UUID identifies a filesystem; a PARTUUID identifies a partition. The installer
needs the root and firmware PARTUUIDs, while the boot module needs the FAT UUID.
They are different values.

**U-Boot — serial console:** interrupt autoboot and record `version`, `bdinfo`,
and `printenv`; also use `lmb dump all` if available. Identify the MMC device and
partition holding the vendor FAT files. Prepare the [memory map](#memory-map)
from these measurements. Do not copy another board's identifiers or reservations.

## 2. Create your configuration

**Host — a parent directory of your choice:** replace the revision with the full
commit from the release or candidate results you intend to use.

```sh
revision=REPLACE_WITH_FULL_RELEASE_COMMIT
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
mkdir my-beaglev-fire
cd my-beaglev-fire
git init
nix flake init --template "$bsp#installer"
```

This directory is **your configuration directory** for the rest of this guide.
If you open another shell, return here and set `revision` and `bsp` again.
Set `inputs.beaglev-fire.url` in `flake.nix` to the same revision-qualified URL.
Keep `nixpkgs.follows` unchanged so the configuration uses the tested dependencies.

Edit `board-settings.nix`:

| Setting | Value to supply |
| --- | --- |
| `sshPublicKey` | Your SSH **public** key, used to log in as `nixos`. |
| `firmwareUUID` | The FAT filesystem UUID you recorded. |
| `mmcBootPartition` | The verified U-Boot device and partition, in `device:partition` format. |
| `memoryLayout` | `./memory-layout.json`, containing your measured memory map. |

The template refuses to build with unfilled settings. It enables generation
management and a two-generation retention limit.

Ext4 is the default. For Btrfs, replace `nixosModules.minimal` with
`nixosModules.btrfs` in `flake.nix`. This selects compressed `@root`, `@nix`,
and `@home` subvolumes on the filesystem labelled `nixos`. Encryption, swap,
automatic snapshots, and Impermanence are not configured by this profile.

### Credentials

SSH password login and root SSH login are disabled. The `nixos` account uses
your public key for SSH and a separate password for local login and sudo.
The template expects the password hash at `/var/lib/nixos/secrets/nixos-password`
on the installed board; the installer provisions it for you.

**Host — any directory:** choose a new hash-file path outside both repositories.
The command prompts for a password; it does not put it in shell history.

```sh
password_hash_file="$HOME/beaglev-fire-password.hash"
(umask 077; nix-shell -p mkpasswd --run 'mkpasswd -m yescrypt' > "$password_hash_file")
```

Keep this file private with permissions `0600`. Never put passwords, hashes, or
private keys into Nix expressions, Git, logs, or command arguments. An optional
[development sudo rule](development.md#private-development-access) is available
for a privately administered board.

### Optional binary cache

**Host — your configuration directory:** enabling this cache means trusting the
project's signed builds. Configure it with administrator help if required:

```sh
nix shell --inputs-from "$bsp" nixpkgs#cachix --command cachix use nixos-beaglev-fire
```

The public signing key is
`nixos-beaglev-fire.cachix.org-1:CxnMtwcWTw/b36Es6qZYmYDu4bX+ji4cPMNqGpVwdXI=`.
Downloads require no cache login. Without the cache, Nix builds missing packages
locally. Customized systems still require some local builds.

## 3. Build and export

**Host — your configuration directory:** make the source files visible to Nix,
lock the inputs, and build an installation specification:

```sh
git add flake.nix configuration.nix board-settings.nix memory-layout.json .gitignore
nix flake lock
git add flake.lock
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.beaglevFireInstallSpec -o result-install-spec
nix run "$bsp#installer" -- export --spec result-install-spec --output artifacts/install-bundle
```

The bundle contains the system closure, matching FIT, board settings, and
checksums. It contains no password hash or private key. Use a new output
directory for each export. Keep the `result-install-spec` link until installation
is complete so Nix garbage collection cannot remove its dependencies.

## 4. Expose eMMC and back it up

**HSS — serial console:** reset into HSS, then expose the offline eMMC:

```text
mmc
usbdmsc
```

**Host — your configuration directory:** inspect the newly visible device:

```sh
lsblk -o NAME,TRAN,SERIAL,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS
```

Set these variables from that output. Use a stable device path and unmount any
automatically mounted partitions before continuing:

```sh
device=/dev/disk/by-id/REPLACE_WITH_BOARD_STORAGE_ID
root_partuuid=REPLACE_WITH_ROOT_PARTUUID
firmware_partuuid=REPLACE_WITH_FIRMWARE_PARTUUID
serial=REPLACE_WITH_USB_SERIAL
backup_dir="$HOME/beaglev-fire-backups/pre-install"
```

The backup directory must be new. Backups contain existing system and user data;
keep them private. The installer uses `sudo -n` for storage operations, so arrange
administrator access first (`sudo -v` if needed). It fails rather than asking
for a password midway.

```sh
nix run "$bsp#installer" -- inspect --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid"
```

Check the reported identity, capacity, and partition boundaries. Stop if they do
not match the board. The installer never chooses partitions or repartitions
storage automatically.

```sh
nix run "$bsp#installer" -- backup --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --output "$backup_dir"
nix run "$bsp#installer" -- plan --device "$device" \
  --root-partuuid "$root_partuuid" --firmware-partuuid "$firmware_partuuid" \
  --backup "$backup_dir" --bundle artifacts/install-bundle \
  --output artifacts/install-plan.json
```

Backup includes a second complete device read for verification. Read the plan:
it identifies the root filesystem to erase, preserved files, and system to
install. Unknown or modified boot files stop installation.

To deliberately reuse an existing verified backup, set `backup_dir` to it and
add `--reuse-backup` to `plan`, skipping `backup`. Data changed since that backup
will not be recoverable from it. Device and firmware checks still apply.

## 5. Install and verify offline

**Host — your configuration directory:** with the same variables set, run:

```sh
nix run "$bsp#installer" -- install --plan artifacts/install-plan.json \
  --confirm-device "$serial" --password-hash-file "$password_hash_file"
```

The installer checks the plan again, formats the selected root, imports the
system closure, provisions credentials and a fresh SSH host key, and initializes
managed boot. It verifies the installed files and releases all mounts before
reporting success. Save the printed SSH host public key and fingerprint for your
first connection; do not blindly replace an existing known-host record.

If interrupted, preserve the plan, journal, bundle, and backup. Use `resume` in
place of `install` with the same arguments. An ambiguous interrupted format
requires backup restoration and a new plan. Before the first boot, this command
repeats verification without writing the device:

```sh
nix run "$bsp#installer" -- verify --plan artifacts/install-plan.json \
  --confirm-device "$serial"
```

## 6. Boot and confirm

Wait until the host reports that all mounts are released. **HSS — serial
console:** leave USB storage mode with Ctrl-C, then run `mmc` and `boot`.
The supported U-Boot boot order loads the managed `boot.scr.uimg` automatically.
Keep serial capture active and confirm that the expected system is selected.
Do not run `saveenv` or replace vendor boot files.

The first generation is selected but unconfirmed: there is no confirmed NixOS
recovery generation yet. Connect to the address reported by DHCP as `nixos`,
using your SSH key and the host fingerprint saved during installation. Follow
[Verify and confirm a boot](maintenance.md#verify-and-confirm-a-boot). If boot
fails, use [recovery](maintenance.md#recovery) and your verified backup.

## Memory map

The FIT, boot scripts, decompressed kernel, and device tree need separate usable
areas of RAM. Nominal RAM size does not establish which regions are available.
Use U-Boot measurements from step 1 to account for every RAM bank and reservation:
HSS, OpenSBI, gateware, relocated U-Boot code, stack, heap, and overlay buffers.
Include the kernel's complete memory footprint, including zero-initialized data
(BSS), and U-Boot's decompression allocations. Zeroed Linux `/proc/iomem`
addresses are not a usable map.

**Host — your configuration directory:** create `memory-layout.json`. Every
uppercase string here is a placeholder, not a usable address:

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

List every bank and reservation separately. Strings accept hexadecimal values
such as `0x80000000`; numeric JSON values are bytes. The kernel load/entry is
currently `0x80200000` and the DTB load is `0x8a000000`. Leave space for firmware
fixups and overlays. The initrd stays inside the FIT.

The bootstrap is the small script that selects a generation. Its address must
match U-Boot's existing `scriptaddr`; its buffer must not overlap the other boot
objects or live firmware. Leave `bootstrapReclaimableReservedNames` empty unless
measurements establish that a named reservation is only used by Linux after the
bootstrap has finished. This exception applies only to the bootstrap.

The installer checks supplied ranges before formatting. It cannot detect a
firmware reservation omitted from your map. If you cannot establish the map,
stop before installation and investigate the firmware layout.
