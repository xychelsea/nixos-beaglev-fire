# nixos-beaglev-fire

An experimental NixOS board support package (BSP) for the
[BeagleV Fire](https://www.beagleboard.org/boards/beaglev-fire). It provides a
board-specific Linux kernel, reusable NixOS modules, and tools to install,
update, and recover a system you configure yourself.

The board combines RISC-V processors and programmable FPGA hardware. This BSP
uses the existing vendor firmware and FPGA configuration.

> Installation replaces the operating system on the selected root partition.
> Keep a verified eMMC backup and working serial access. This project has been
> physically tested on one board and is not ready for production use.

## Choose a guide

| Your goal | Guide |
| --- | --- |
| Install NixOS on a board | [Installation](docs/installation.md) |
| Update, roll back, or recover an installation | [Maintenance](docs/maintenance.md) |
| Modify the BSP, build packages, or run tests | [Development](docs/development.md) |

Start with the installation guide if you are new to the project. It uses the
installer template to create **your own configuration repository**. That
repository holds your board settings and services; the BSP supplies hardware
support and tools. Later upgrades use the same configuration, without reinstalling.

## What works

- Booting NixOS from ext4 or compressed Btrfs on eMMC.
- Ethernet with DHCP, SSH key login, DNS, and HTTPS.
- Installing and restoring the supported filesystem layouts while preserving
  the existing firmware partitions and vendor boot files.
- Selecting boot generations, retaining a confirmed recovery system, and
  rolling back to a previous configuration.
- Cross-compiling on an x86-64 Linux host for the RISC-V board.

The installer supports the existing three-partition eMMC layout. It does not
repartition the device or replace firmware. Encryption, custom partition
layouts, automatic recovery from a hung kernel, and complete peripheral support
are outside the tested scope. See [known limitations](docs/maintenance.md#known-limitations).

There is no standalone installer image. Installation uses a host-side tool and
the board's existing HSS USB storage interface.

## Before you begin

You need:

- An **x86-64 Linux host machine** with Nix and Git. Enable Nix's `nix-command`
  and `flakes` experimental features. Other host architectures are not validated.
- A BeagleV Fire with the supported vendor firmware and network connectivity.
- A working serial connection at 115200 baud and a way to reset the board.
- Administrator access on the host and on the board's existing system.
- HSS USB mass storage access to the board's eMMC.
- Disk space for build dependencies, exported systems, and a full eMMC backup.
  A backup of the nominal 16 GB eMMC alone needs about 16 GB of space.

The [installation guide](docs/installation.md) explains how to identify devices,
provide credentials, and check an installation plan before writing anything.
The optional public binary cache supplies shared builds; no cache account is
needed to download them. Your configuration still needs some local builds.

## Where commands run

| Label | Meaning |
| --- | --- |
| **Host** | Your Linux development machine. The guide also names the working directory. |
| **Board Linux** | A shell on the board, reached through SSH or serial login. |
| **HSS** | The vendor recovery console, reached over serial before Linux starts. |
| **U-Boot** | The bootloader console, also reached over serial before Linux starts. |

Do not paste HSS or U-Boot commands into a Linux shell. Values written as
`REPLACE_WITH_...` or `VERIFIED_...` must come from your board or setup.

## How boot works

1. **HSS** (Hart Software Services) starts the vendor U-Boot bootloader.
2. **U-Boot** loads a FIT image and applies the FPGA hardware's device-tree overlays.
3. **Linux** starts an initramfs, which mounts the real root filesystem.
4. **NixOS** activates the system generation selected by the boot script.

| Term | Meaning |
| --- | --- |
| eMMC | The board's built-in flash storage. |
| Gateware | The configuration that defines the FPGA's hardware functions. |
| Device tree / DTB | A description of hardware for Linux; DTBO files add overlays. |
| FIT image | A U-Boot bundle containing the kernel, device tree, and initramfs. |
| Initramfs / initrd | A small temporary filesystem used during early boot. |
| System closure | A built NixOS system and all of its Nix store dependencies. |
| Generation | One built version of your NixOS configuration. |
| Manifest | A file recording the selected system, boot settings, and checksums. |

The FIT does **not** contain the complete root filesystem. The installer exports
and installs the matching FIT and system closure together. Updates build a FIT
for the completed generation through the board's bootloader installation hook.

## Supported baseline

Use the exact BSP revision recorded with the release or candidate test results,
and keep its locked Nixpkgs revision while reproducing that build. The current
`v0.4.0-alpha.1` candidate is a draft, not a published release.

| Component | Tested baseline |
| --- | --- |
| Build / target platform | `x86_64-linux` / `riscv64-linux` |
| Linux | `6.12.48-linux4microchip+fpga-2025.10-nixos` |
| Nixpkgs | `89db5ee865dba0736efc680a51a726e7fb4152d7` (27.05 development) |
| HSS | `0.99.36-BVF-0.3.0` |
| OpenSBI | `1.2` |
| U-Boot | `2025.07-linux4microchip+fpga-2025.10-g39c0ca7a59bc` |
| Storage | Ext4 or reference Btrfs root; existing 128 MiB FAT firmware partition |

Release manifests and validation reports record the exact build and test scope.
Passing a boot test does not establish that every peripheral works. The current
checks cover kernel features, boot generation management, and installation and
restoration on disposable disks, with separate physical board validation.

## Contributing

Read the [development guide](docs/development.md) for the source layout, public
interfaces, development shell, and checks to run before submitting changes.
Report problems through the repository's issue template, including firmware
versions and sanitized logs. Keep passwords, private keys, and disk backups out
of issues and Git.
