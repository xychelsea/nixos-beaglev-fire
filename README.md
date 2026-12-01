# nixos-beaglev-fire

An experimental NixOS board support package (BSP) for the [BeagleV Fire](https://www.beagleboard.org/boards/beaglev-fire). This BSP
provides the kernel, hardware configuration, and boot tools needed to run an
operating system on the board. This project also supplies a minimal
NixOS system that you can build and customize without a personal configuration
repository.

The board uses a Microchip [PolarFire SoC](https://www.microchip.com/en-us/products/fpgas-and-plds/system-on-chip-fpgas/polarfire-soc-fpgas) with RISC-V cores and programmable
FPGA hardware. This project retains the existing vendor HSS, U-Boot, and FPGA
gateware. Their roles are explained below.

> [!CAUTION]
> This project is experimental and is not suitable for production use. A complete
> NixOS installation has booted only locally on physical hardware. Boot selection is
> still manual, and automatic generation rollback is not implemented.

## Contents

- [Current status and hardware](#current-status-and-hardware)
- [Prerequisites and terminology](#prerequisites-and-terminology)
- [How boot works](#how-boot-works)
- [Build and configure](#build-and-configure)
- [Install on eMMC](#install-on-emmc)
- [Boot and verify](#boot-and-verify)
- [Recovery and troubleshooting](#recovery-and-troubleshooting)
- [Future work](#future-work)
- [Technical reference](#technical-reference)
- [Hardware validation record](#hardware-validation-record)

## Current status and hardware

This project builds linux with BeagleBoard patches, kernel modules,
the BeagleV Fire device tree, and both [Busybox](https://busybox.net/) and NixOS boot images.
Physical tests have demonstrated:

- Linux boot with FPGA device tree overlay application
- booting NixOS from an eMMC
- ssh key login, automatic network configuration through DHCP, DNS lookup,
  and HTTPS access.

The [validation record](#hardware-validation-record) separates build results
from physical tests. Successful boot and networking do not establish that every
peripheral works; see [known runtime limitations](#known-runtime-limitations).

| Board component | Hardware specification |
| --- | --- |
| System on chip | Microchip PolarFire SoC |
| Application processors | Four SiFive U54 RISC-V cores |
| Memory | 2 GiB nominal DDR4 |
| Built-in storage | 16 GB nominal eMMC |
| Programmable hardware | FPGA fabric |
| Network | Gigabit Ethernet |
| Other interfaces | PCIe, P8 and P9 Cape headers, SPI, I2C, UART, and PWM |

## Prerequisites and terminology

The tested build setup is an `x86_64-linux` NixOS workstation building software
for the board's `riscv64-linux` processors.

Before installation:

- a workstation with Nix, Git, and the `nix-command` and `flakes` experimental
  features enabled. Run workstation commands from this repository's root.
- the board, its existing vendor firmware, and a network connection for `ssh`.
- A working serial console and a way to reset the board into HSS. The tested
  console is `/dev/ttyACM0` at 115200 baud.
- `root` access on the workstation and the board's existing system
- HSS USB mass storage working on the workstation. This lets the workstation
  access the board's eMMC while the board is not running Linux.
- Enough workstation space for builds and a full eMMC backup. The tested backup
  alone occupies about 15.7 GB.

These terms appear throughout the instructions:

| Term | Meaning in this project |
| --- | --- |
| Firmware | Software that starts and prepares the board before Linux runs. |
| eMMC | The board's built-in flash storage, exposed as a disk with partitions. |
| FPGA | A field-programmable gate array: hardware whose logic can be configured after manufacture. |
| HSS | Hart Software Services, the vendor firmware that starts U-Boot and offers a recovery console. |
| U-Boot | The bootloader that loads a boot image into memory and starts Linux. |
| Gateware | The configuration loaded into the FPGA to define its hardware functions. |
| Device tree / DTB | A description of the board's hardware; a DTB is its compiled binary form. |
| Device tree overlay / DTBO | An addition to the device tree, such as hardware supplied by FPGA gateware. |
| FIT image | U-Boot's Flattened Image Tree format, used here to package the kernel, DTB, and initramfs together. |
| Initramfs / initrd | The small temporary filesystem used during early boot to find and mount the real root filesystem. NixOS calls its build output an initrd. |
| Root filesystem | The filesystem mounted at `/`, containing the installed operating system and persistent files. |
| Nix store | The `/nix/store` directory and database that hold installed build outputs and their dependency information. |
| System closure | A NixOS system together with all the store paths it needs to run. |
| Generation | A particular built NixOS system configuration. The boot image must select the matching installed generation. |
| Flake output | A named build, configuration, or module exported by `flake.nix`, selected with syntax such as `.#kernel`. |
| Manifest | The generated JSON record of the selected system, boot arguments, file sizes, and checksums. |
| systemd | The service manager used here in both early boot and the running NixOS system. |
| BusyBox | A compact collection of Linux command-line tools used by the independent diagnostic boot image. |
| Namespaces and cgroups | Kernel features that isolate processes and organize their resource use. |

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

On the host machine, enter the shell containing this project's build and
installation tools:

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
| `nixosConfigurations.beaglev-fire` | Reference system for a native RISC-V build. |
| `nixosConfigurations.beaglev-fire-cross` | Reference system built on x86-64 for RISC-V. |
| `packages.x86_64-linux.kernel` | Board kernel; also the default package. |
| `packages.x86_64-linux.kernel-modules` | Matching loadable kernel drivers. |
| `packages.x86_64-linux.kernel-config` | Generated kernel configuration. |
| `packages.x86_64-linux.source` | Patched kernel source. |
| `packages.x86_64-linux.boot-test` | Independent BusyBox diagnostic FIT. |
| `packages.x86_64-linux.initramfs-test` | BusyBox diagnostic initramfs. |
| `packages.x86_64-linux.fit-image` | FIT bundle for the cross reference system. |
| `devShells.x86_64-linux.default` | The tools loaded by `nix develop`. |

Configurations importing the board module also expose `system.build.fitImage`.
It builds a bundle for that configuration's selected generation.

For a **reference build on the workstation**, run:

```sh
nix build .#kernel
nix build '.#kernel^*' -o result-linux
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.initialRamdisk \
  -o result-initrd
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel \
  -o result-reference-system
nix build .#fit-image -o result-reference-fit
```

`^*` requests all kernel outputs, including development files and modules. Nix
creates `result-*` links to the build outputs in its store. These reference
builds verify that the generic configuration builds; they do not provision login
credentials. For installation, build the local configuration below instead.

### Add local settings and credentials

On the host, create `local/deployment.nix`. Replace both `REPLACE_WITH`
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

To create a password hash interactively on the host PC, for example with
`mkpasswd -m yescrypt` from `nix-shell -p mkpasswd`, Save it outside the repository
in a file with permissions `0600`. Keep hashes out of Nix expressions,
command arguments, Git, logs, and the Nix store. The string in
`hashedPasswordFile` names a file on the installed board and is not a
Nix path that imports the hash during the build. The installation
step copies your protected hash file to that location.

For optional boot diagnostics, add
`imports = [ ../tests/hardware-validation.nix ];` inside the local module. This
records privileged diagnostics at `/var/lib/beaglev-fire-validation/boot.txt`
and on serial without enabling privileged SSH or passwordless sudo. Remove
the import when diagnostics are no longer needed, then build and deploy the
changed generation with its matching FIT.

`local/` is ignored by Git. Newly added **project source files** must be known
to Git for normal `.#...` builds; `git add -N` on those files is sufficient.
The deployment helper reads the local module separately. Avoid using `path:.`
as a workaround: it copies ignored local files too. Never store secrets in the
source tree.

### Build the matching installation artifacts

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

On the **workstation**, evaluate the configurations and run the automated checks:

```sh
nix flake check --no-build
nix build .#checks.x86_64-linux.configuration \
  .#checks.x86_64-linux.kernel-features .#checks.x86_64-linux.memory-layout \
  .#checks.x86_64-linux.fit-bundle
nix build .#boot-test -o result-boot-test-new -L
```

The checks evaluate native and cross systems, inspect the generated kernel
configuration, and exercise the memory checker and FIT builder. They do not
replace physical boot testing. Missing required kernel modules must fail the
build; do not suppress those failures to proceed.

## Install on eMMC

> [!WARNING]
> This procedure formats the existing root partition and replaces Debian with
> NixOS. Identify the actual device and complete a verified backup before writing.
> Preserve the partition table, boot payload partition, FAT firmware files, and
> eMMC boot0/boot1 areas. This is a manual installation, not an installer image.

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
or backup correctness. **The `mkfs.ext4` command erases the selected partition.**

```sh
: "${target_root_partition:?Set the verified root partition}"
: "${target_firmware_partition:?Set the verified firmware partition}"
: "${target_mount:?Set an empty mount directory}"
: "${password_hash_file:?Set the protected hash file path}"

sudo mkfs.ext4 -L nixos "$target_root_partition"
sudo mkdir -p "$target_mount"
sudo mount "$target_root_partition" "$target_mount"
sudo mkdir -p "$target_mount/boot/firmware"
sudo mount "$target_firmware_partition" "$target_mount/boot/firmware"
```

Proceed only if formatting and both mounts succeeded. Install the built system:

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

Do not run `saveenv` or replace `boot.scr` for this procedure. Manual selection
is required after a reboot too. `nixos-rebuild boot` alone does not update the
firmware partition: every changed generation needs its matching boot bundle
built and deployed separately.

### Verify the running system

Connect using SSH as `nixos` with your provisioned client key and the recorded
host key, or use the serial login. On **board Linux**, inspect:

```sh
uname -r
tr '\000' '\n' < /proc/device-tree/model
cat /proc/cmdline
readlink -f /run/current-system
readlink -f /run/booted-system
findmnt /
findmnt /boot/firmware
nix-store --query --requisites /run/current-system
systemctl is-system-running
systemctl --failed --no-pager
```

The expected kernel release is `6.12.48-linux4microchip+fpga-2025.10-nixos`,
and the device tree should identify the BeagleV Fire. In the serial log, confirm
that the intended overlays were applied without errors, the initrd found root,
and activation completed without missing-module or filesystem failures.
Both system links must match the `system` field in your deployment manifest.
The command line must contain exactly its `init=` argument and no old Debian
root setting. Root should be the intended ext4 filesystem, and firmware should
be the intended FAT filesystem. The store query should list dependencies
successfully. Expect `running` and no unexplained failed units.

On **board Linux**, check networking and the Nix runtime:

```sh
ip address
ip route
ethtool eth0
getent hosts cache.nixos.org
curl --fail --max-time 20 https://cache.nixos.org/nix-cache-info
nix eval --impure --raw --expr builtins.currentSystem
nix store info
sudo nft list ruleset
```

Check that Ethernet retains the board's MAC address, obtains a DHCP address and
route, resolves DNS, and fetches the HTTPS file. Nix should report
`riscv64-linux` and connect to the store. The firewall should have IPv4/IPv6
rules permitting SSH. Also check from the **workstation** that an unallowed
temporary test port is blocked while SSH remains reachable; a listener must
actually be running on the board for that test to demonstrate filtering.

Confirm SSH password/root login remain disabled and sudo requires the locally
provisioned password. Review the **board's** logs for early boot, activation,
networking, nftables, sshd, and nix-daemon if a check fails. For example:

```sh
sudo journalctl -b --no-pager
```

If you enabled the optional validation module, its report is also available at
`/var/lib/beaglev-fire-validation/boot.txt`.

### Test a second boot

On **board Linux**, save the current boot ID in the home directory, then reboot:

```sh
cat /proc/sys/kernel/random/boot_id > ~/bsp-first-boot-id
sync
sudo reboot
```

Catch the reboot on serial and select the same FIT again as described above.
Once **board Linux** is back, compare:

```sh
cat ~/bsp-first-boot-id
cat /proc/sys/kernel/random/boot_id
readlink -f /run/current-system
readlink -f /run/booted-system
systemctl --failed --no-pager
```

The file should still contain the first boot's ID, the current boot ID should
differ, and both system links should still select the same generation. Repeat
the SSH and network checks. This demonstrates persistence across a reboot;
it does not test generation rollback.

## Recovery and troubleshooting

### Restore the previous installation

If NixOS fails to start, save the serial log, reset into **HSS**, and export eMMC
again with `mmc` and `usbdmsc`. On the **workstation**, identify the same device
and unmount any automatically mounted partitions before restoring data.

Restore partition 3 from the full raw backup using its recorded sector offset
and length, if restoring only the original root is intended. Restore the entire
verified image to the same identified device only when complete restoration is
intended; that also restores the partition table and FAT contents to their
backup state. Derive offsets and lengths from the saved partition table rather
than guessing them from another board.

Verify hashes, sync, unmount, and leave USB storage mode before booting the
original vendor script. The vendor FIT remains on the FAT partition, but it
cannot restore the Debian root that was overwritten. Keep the raw backup until
installation, recovery, and a future generation-management mechanism are proven.

### Known runtime limitations

The successful tests recorded on 2026-12-01 left these issues unresolved:

| Observation | Meaning and follow-up |
| --- | --- |
| `bpf-restrict-fs: Failed to load BPF object: No such process` | systemd's BPF-based filesystem restriction feature is unavailable. The running kernel enables BPF LSM, a security hook, but has `CONFIG_DEBUG_INFO_NONE=y` and no `/sys/kernel/btf/vmlinux`. Kernel BTF (type information used by BPF programs) needs enabling and validation. |
| Missing `mtd_probe` helper in a udev rule | MTD flash-device probing remains unresolved. The tested eMMC/ext4 boot succeeded. |
| Missing sysrq sysctl | The vendor kernel lacks the system-request control requested by NixOS defaults. |
| GPIO hog warning, USB disconnect transition, and unassigned PCIe root-port BAR | A GPIO initial-state rule, USB event, and PCIe memory assignment need further investigation. USB, GPIO, and PCIe peripheral operation are not established by the boot test. |
| No IPv6 router advertised | IPv6 firewall rules loaded, but routed IPv6 connectivity was not tested on this network. |
| Pressure stall information disabled | The kernel does not provide these resource-pressure measurements, so systemd-oomd, the userspace out-of-memory service, was skipped and remains unvalidated. |

## Future work

Kernel/device-tree builds, FIT generation, and a minimal headless NixOS system
have been demonstrated. Next objectives include:

- Automatic boot installation, generation selection, and rollback.
- Installer images and broader filesystem and peripheral testing.
- Resolving the runtime limitations listed above.
- Integration with `nixos-hardware` and personal NixOS configurations.
- Declarative FPGA gateware integration and hardware/software co-design.

## Technical reference

This section retains implementation details and measurements for developers
debugging or extending the BSP. The installation workflow above links here
where those details are needed.

### Kernel sources

- Microchip [Linux release](https://github.com/linux4microchip/meta-mchp/releases/tag/linux4microchip+fpga-2025.10): `linux4microchip+fpga-2025.10`.
- Microchip [Linux revision](https://github.com/linux4microchip/linux/commit/55905f25281084ccdd0de69b7ca74537ff698124): `55905f25281084ccdd0de69b7ca74537ff698124`.
- BeagleBoard [image-builder revision](https://github.com/beagleboard/BeagleV-Fire-ubuntu/commit/c915193427023abcaea5a87648b9d1c6cdc66c0f): `c915193427023abcaea5a87648b9d1c6cdc66c0f`.

`flake.lock` pins Nixpkgs and the source inputs. `source.nix` applies the patch
list and installs `vendor.config` as the board's base kernel configuration.
`kernel.nix` adds the requirements for this NixOS system.

### Boot bundle contents and script behavior

| Output file | Contents |
| --- | --- |
| `beaglev_fire-nixos.itb` | FIT with `kernel_dtb` and `base_dtb` configurations. |
| `nixos_boot.cmd` | Readable U-Boot script. |
| `nixos_boot.scr` | Compiled U-Boot script. |
| `fit-info.txt` | FIT inspection output from `dumpimage`. |
| `manifest.json` | Generation, command line, checksums, payload offsets, and sizes. |

The script replaces inherited boot arguments with the evaluated NixOS arguments
and exactly one generation-specific `init=` argument. Its default root argument
is `root=fstab`, handled by the pinned NixOS systemd initrd.

Current firmware sets `local-mac-address` during `bootm prep`. The script keeps
that value and applies legacy `icicle_mac_addr*` values only when supplied.
It requires a six-byte MAC property on the active Ethernet node before booting.
The vendor [board setup hook](https://github.com/linux4microchip/u-boot-mchp/blob/linux4microchip%2Bfpga-2025.10/board/beagle/beaglev_fire/beaglev_fire.c)
implements MAC setup.

The script applies the firmware's `no_of_overlays`/`dtbo_imageN` list in order
within the checked DTB workspace, stopping on each overlay failure. It avoids
the current vendor `design_overlays` loop because that loop can hide an
`fdt apply` failure behind a later `setexpr` command and resize beyond the
checked workspace. The tested board supplies two overlays.

### Memory layout reference

The loaded FIT, script, decompressed kernel, and DTB need separate areas of RAM.
Reserve the complete kernel footprint, including BSS (memory for initially
zero-valued data), and leave space for the overlays added to the DTB.

Record every RAM bank and reservation from the actual firmware. Include HSS,
OpenSBI (the low-level interface used by Linux), gateware reservations, U-Boot's
relocated code, stack and heap, and all overlay buffers. Record `bootm_low`,
`bootm_size`, `scriptaddr`, and overlay load addresses. Account for kernel
decompression allocations in U-Boot's reserved heap. The earlier saved Linux
`/proc/iomem` output had zeroed addresses and cannot establish this layout.

Kernel load and entry are currently `0x80200000`; DTB load is `0x8a000000`,
matching the earlier BusyBox FIT. The script sets `initrd_high` and `fdt_high`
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
bundle hashes, not the completeness of the map. No 16 MiB limit is assumed for
the NixOS FIT; the independent BusyBox diagnostic build retains its own
16 MiB regression limit.

### What the build checks cover

The configuration check evaluates native and cross configurations. The kernel
feature check inspects the generated `.config`, including NixOS's required
predicates, rather than relying only on `buildLinux` feature metadata. The
initrd must include the required autofs, ext2, and efivarfs modules; ext4 and
eMMC support are built into the kernel.

For each validation run, record the source revision and diff, lock-file hash,
derivation paths (the Nix build recipes), system closure size, and FIT manifest.
Keep build evidence separate from physical evidence: the earlier BusyBox boot
does not by itself validate a revised kernel or a complete NixOS system.

## Hardware validation record

These are historical results from **2026-12-01**, with Nixpkgs pinned to
`89db5ee865dba0736efc680a51a726e7fb4152d7`. They describe the tested deployment,
not values to assume for another board or a later build.

### Build results and measurements

Native/cross evaluation, generated kernel requirements, FIT fixture tests, and
memory-layout tests passed. Kernel, modules, BusyBox FIT, NixOS initrd, full
cross system, and reference/deployment FIT bundles built successfully.

Inspected `init`, SSH, nftables, systemctl, and Nix binaries were RISC-V ELF
executables. The initrd included autofs, ext2, efivarfs, and NixOS activation
units.

| Measurement | Recorded value |
| --- | --- |
| FIT size | 32,388,868 bytes |
| Compressed initrd size | 24,949,028 bytes |
| Kernel Image file size | 22,541,824 bytes |
| Kernel memory footprint from its header | 23,023,616 bytes |
| Deployment closure size | Approximately 1.2 GiB |
| Registered closure paths | 505 |

### Firmware and memory observations

| Component | Recorded version or value |
| --- | --- |
| HSS | `0.99.36-BVF-0.3.0` |
| OpenSBI | `1.2` |
| U-Boot | `2025.07-linux4microchip+fpga-2025.10-g39c0ca7a59bc` |
| Gateware device tree overlays | Two |
| FIT address | `0x8b000000` |
| Script address | `0x8a100000` |
| Kernel address | `0x80200000` |
| DTB address and workspace | `0x8a000000`, 64 KiB |

Live U-Boot and Linux memory information was captured, and this conservative
layout passed the checker. These addresses are specific to the tested firmware
and gateware. `bootm prep` supplied the Ethernet `local-mac-address`; legacy
`icicle_mac_addr*` variables were absent.

### Installation and physical boot results

- A full 15,678,308,352-byte offline eMMC backup matched a second device read.
  Installation replaced only partition 3, registered and verified the Nix
  store, and preserved every existing FAT firmware file by checksum. The
  partition table and boot payload partition were retained.
- The FIT booted through systemd initrd and NixOS activation to a serial login
  and working SSH. The kernel release was
  `6.12.48-linux4microchip+fpga-2025.10-nixos`.
- Root was ext4 on `mmcblk0p3`; firmware was vfat on `mmcblk0p2`. Ethernet
  retained its MAC, negotiated 1 Gbit/s full duplex, obtained DHCP, and passed
  DNS/HTTPS checks. SSH key login succeeded using a pre-provisioned, verified
  host key.
- `systemctl is-system-running` returned `running`, with zero failed units.
  SSH, DHCP, and nftables were active. The firewall had IPv4/IPv6 rules; a
  temporary TCP echo listener worked over loopback but timed out from the
  workstation.
- Nix evaluation reported `riscv64-linux`, daemon store access succeeded, and
  the registered closure contained 505 store paths. User namespaces and
  cgroup v2 worked.
- SSH password/root login were disabled. Noninteractive sudo was rejected;
  the journal confirmed a subsequent password-authenticated sudo reboot.
- The second boot selected the same FIT and generation with the persistent
  home-directory marker intact. SSH, DHCP, DNS/HTTPS, and Nix daemon access
  passed again, with no failed units. At the end of testing, the board was
  left running NixOS and the serial capture was closed.

Both `/run/current-system` and `/run/booted-system` matched this manifest entry:

```text
/nix/store/qkhawk0ph8prd1y0vwvb1kjlz7rsbbiq-nixos-system-beaglev-fire-27.05.20261128.89db5ee
```

| Boot | Recorded boot ID |
| --- | --- |
| First | `a16621d0-dd63-4028-a315-f0c5019ef17e` |
| Second | `e572082f-5d78-4e20-a04b-b84efbe9b67d` |

The [known runtime limitations](#known-runtime-limitations) remain part of this
record. Raw logs, manifests, measured memory maps, and backups are local
artifacts under `artifacts/`, excluded from Git. Credentials are provisioned
separately and excluded from those logs and the Nix store.
