# Develop the BSP

[Overview](../README.md) · [Installation](installation.md) · [Maintenance](maintenance.md)

Use a separate BSP checkout to modify project source. Keep your board's system
configuration in its own repository, as described in the installation guide.
Unless labelled **Board Linux**, commands in this guide run on the **host, in
the BSP checkout**.

## Get the source and tools

```sh
git clone https://github.com/xychelsea/nixos-beaglev-fire.git
cd nixos-beaglev-fire
nix develop
```

Check out the revision you intend to develop or reproduce. Keep `flake.lock`
unchanged unless you are deliberately updating dependencies. `nix develop`
supplies the compiler tools, Python, filesystem utilities, and test commands.
Serial programs should also come from Nix, as shown in the installation guide.

New project source files must be visible to Git for `.#...` builds; `git add -N`
is enough. Do not use `path:.` to work around this: it can copy ignored files,
including private local data, into the Nix store.

## Source layout

| Area | Purpose |
| --- | --- |
| `modules/`, `configurations/`, `overlays/` | Board support, reference policies, and board package customization. |
| `kernel.nix`, `source.nix`, `vendor.config`, `patches*` | Pinned vendor kernel, patches, and NixOS kernel requirements. |
| `packages/` | Full-system FIT builder, generation manager, and host installer. |
| `boot-test.nix`, `fit-image.its`, `init` | Separate BusyBox diagnostic image; these are not duplicates of the full-system FIT builder. |
| `templates/` | Starting points for downstream configurations. |
| `tests/`, `tools/`, `.github/` | Validation, build/export helpers, and CI. |
| `release/` | Supported baseline and public-cache settings. |

`local/` and `artifacts/` are ignored private working directories, not project
inputs. Keep credentials outside the source tree. Remove unused `result-*`
links only after deciding that their outputs no longer need protection from
Nix garbage collection. Backups and active installation journals need separate
retention decisions.

## Public interfaces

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
| `packages.x86_64-linux.installer` / `apps.x86_64-linux.installer` | Host installation and backup-restoration tool. |
| `packages.x86_64-linux.recovery-kit` | Host recovery tool and BusyBox diagnostic FIT. |
| `packages.x86_64-linux.release` | References public release outputs so the cache can retain their dependencies; not an installation image. |
| `devShells.x86_64-linux.default` | The tools loaded by `nix develop`. |

Configurations importing the board module also expose `system.build.fitImage`.
Lifecycle-enabled configurations expose `system.build.beaglevFireInstallSpec`
for exporting an installation bundle. These outputs describe a completed
configuration; they are not embedded in its system closure.

For a **reference build on the host**, run:

```sh
nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel \
  -o result-reference-system
nix build .#fit-image -o result-reference-fit
```

Nix creates `result-*` links to the build outputs in its store. These builds
have no login credentials. For installation, use the installer template.
Individual outputs can also be built with `nix build .#kernel`
or `nix build .#boot-test` (a small BusyBox diagnostic environment).

## Advanced configuration

Ext4 remains the default. To use Btrfs, replace `nixosModules.minimal` with
`nixosModules.btrfs` in your flake. This selects `@root` at `/`, `@nix` at `/nix`,
and `@home` at `/home`, all on the filesystem labelled `nixos`. Each uses
`compress=zstd:3`; `/nix` and `/home` mount during early boot so system and user
activation see the correct subvolumes. The hardware module
itself does not impose this layout. Encryption, swap, automatic snapshots,
and Impermanence are not configured by this profile.

The minimal template (`templates.default`) is useful for experimenting with the
board module without enabling installation or boot management. **Host — a new
configuration directory:** initialize it from your BSP checkout:

```sh
git init
nix flake init --template git+file:///absolute/path/to/nixos-beaglev-fire
git add flake.nix configuration.nix .gitignore
```

For local development, change its BSP input URL to the same `git+file://` URL.
The template follows the BSP's pinned Nixpkgs revision. Use the installer
template instead when following the [installation guide](installation.md).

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

## Advanced: local deployment helper

The installer template is the normal installation path. For experiments against
this checkout, `tools/deployment.nix` extends a reference configuration with an
ignored local module. Create `local/deployment.nix` with your credentials, FAT
mount, and the same bootloader settings supplied by the installer template.
The helper reads this file separately from Git-filtered project source.

```sh
nix build --impure --file tools/deployment.nix --argstr repo "$PWD" \
  --argstr module "$PWD/local/deployment.nix" install-spec -o result-install-spec -L
```

Add `--argstr configuration beaglev-fire-btrfs-cross` for Btrfs. Other helper
outputs are `system`, `initrd`, `fit-image`, and `bootloader`. Build all related
artifacts from the same configuration. The helper does not provision credentials
or install anything on the board by itself.

## Private development access

In your private `configuration.nix`, you can grant passwordless administration
to the board account:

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

## Tests

On the **host**, run the same fast checks used for pull requests:

```sh
bash tests/ci-fast.sh
```

This evaluates the public interfaces and a separate template flake, checks the
CI workflows, and tests FIT construction and generation management using small
fixtures. It does not compile the kernel. For the full suite, including kernel
configuration and compiled BTF (BPF Type Format) checks:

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

Lifecycle checks cover FIT validation, interrupted writes, retention, low-space
failures, file ownership, and garbage collection. A shell harness checks boot
selection; it does not emulate U-Boot. The rollback check exercises the documented
command against the pinned `nixos-rebuild` code without changing a real system.

An additional **host-only** test uses a newly created 128 MiB FAT image:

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
tests the host's filesystem implementation, not the board kernel.
The manual full-build workflow runs both image tests and builds both profiles.

The installer test uses disposable GPT disks and real cross-built systems. It
checks fresh installation, explicit backup reuse, interrupted installation and
restoration, and verification without writes:

```sh
nix build .#checks.x86_64-linux.installer-systems -o result-installer-systems
nix develop --command python3 tests/run-installer.py --systems result-installer-systems
```

**Board Linux:** on a Btrfs reference system, run `sudo bash check-btrfs-runtime.sh` after copying
`tests/check-btrfs-runtime.sh` there. It checks the three mounts, compression,
device errors, and a read-only scrub. Also test persistence across a reboot and
the normal generation update/rollback cycle. A NixOS rollback selects an older
system configuration; it does not restore home files or other filesystem data.

## Kernel changes

Keep the confirmed system while testing a new kernel. Use the managed `boot`
update procedure, reboot, and repeat the [boot checks](maintenance.md#verify-and-confirm-a-boot).
Copy `tests/check-kernel-runtime.sh` to the board and run it there:

```sh
sudo bash check-kernel-runtime.sh
```

This checks kernel type information (BTF), CPU/memory/I/O pressure metrics,
the systemd out-of-memory service, and emergency kernel interfaces (SysRq). It also verifies that a temporary systemd service is denied
access to a filesystem by its BPF restriction. It does not trigger SysRq actions
or deliberately exhaust memory. Confirm the generation with `mark-good` only
after these checks and your required peripheral tests pass.

## Release preparation

The manual **Full cross build** workflow can prepare a candidate after all checks
pass. It records the exact source revision, dependency lock hash, firmware
baseline, and public store outputs. Uploads use the configured cache-scoped
GitHub secret; never put a token in source or documentation.

`python3 tools/release.py prepare --output DIRECTORY` runs from a clean checkout and
creates the manifest, documentation, licenses, and checksums. The release
includes `documentation.tar.gz`; extract it to read the README and linked guides
offline. The recovery kit also includes the guides beside its README.

The `push` action uploads only selected public outputs and pins an aggregate
root so shared dependencies remain available. Private configurations and board
backups must never be uploaded. The workflows do not create tags or publish
releases.

Use `tests/clean-room.nix` and `tests/clean-room.sh` to validate public downloads
and a customized installation with an isolated host environment. Separately
validate update, rollback, and recovery on a physical board. Record the tested
commit and limitations with the release; builds alone do not prove a physical
boot. A source change after validation requires new evidence before replacing
candidate assets.
