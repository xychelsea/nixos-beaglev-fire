#!/usr/bin/env bash
# Run from the development shell. Exercise a real, separate consumer flake.
set -euo pipefail
repository=$(git rev-parse --show-toplevel)
# Git filtering excludes ignored local settings, backups, and build artifacts.
# archive materializes the snapshot even when Nix uses lazy source trees.
# CI uses a shallow checkout; none of these checks needs a Git revision count.
source_path=$(nix flake archive --json --no-write-lock-file "git+file://$repository?shallow=1" | jq -er .path)
test ! -e "$source_path/local"
test ! -e "$source_path/artifacts"
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
cd "$temporary"
nix flake init --template "path:$source_path#default"
nix eval --json .#nixosConfigurations \
  --override-input beaglev-fire "path:$source_path" --no-write-lock-file \
  --apply 'systems: builtins.mapAttrs (_: system: {
    build = system.pkgs.stdenv.buildPlatform.system;
    host = system.pkgs.stdenv.hostPlatform.system;
    root = system.config.fileSystems."/".fsType;
    bootloader = system.config.boot.loader.beaglev-fire.enable;
    toplevel = system.config.system.build.toplevel.drvPath;
    fit = system.config.system.build.fitImage.drvPath;
  }) systems' > evaluated.json
jq -e '
  ."beaglev-fire".build == "riscv64-linux" and
  ."beaglev-fire-cross".build == "x86_64-linux" and
  all(.[]; .host == "riscv64-linux" and .root == "ext4" and
    .bootloader == false and (.toplevel | endswith(".drv")) and (.fit | endswith(".drv")))
' evaluated.json
echo 'Separate downstream flake evaluated successfully without local deployment files.'

# Exercise the documented profile substitution in the same consumer repository.
sed -i 's/beaglev-fire.nixosModules.minimal/beaglev-fire.nixosModules.btrfs/' flake.nix
nix eval --json .#nixosConfigurations \
  --override-input beaglev-fire "path:$source_path" --no-write-lock-file \
  --apply 'systems: builtins.mapAttrs (_: system: {
    root = system.config.fileSystems."/".fsType;
    nixEarly = system.config.fileSystems."/nix".neededForBoot;
    homeEarly = system.config.fileSystems."/home".neededForBoot;
    toplevel = system.config.system.build.toplevel.drvPath;
    fit = system.config.system.build.fitImage.drvPath;
  }) systems' > btrfs.json
jq -e 'all(.[]; .root == "btrfs" and .nixEarly and .homeEarly and
  (.toplevel | endswith(".drv")) and (.fit | endswith(".drv")))' btrfs.json
echo 'Separate downstream Btrfs profile evaluated successfully.'

# The installer template must reject incomplete settings, then evaluate as a
# separate owner repository for both supported filesystem profiles.
mkdir installer
cd installer
nix flake init --template "path:$source_path#installer"
if nix eval --raw .#nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel.drvPath \
  --override-input beaglev-fire "path:$source_path" --no-write-lock-file > invalid.log 2>&1; then
  echo 'Unfilled installer template unexpectedly evaluated' >&2
  exit 1
fi
grep -q 'Fill in' invalid.log
cp "$source_path/tests/lifecycle-memory-layout.json" memory-layout.json
cat > board-settings.nix <<'NIX'
{
  sshPublicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA installer-test";
  firmwareUUID = "1234-ABCD";
  mmcBootPartition = "0:2";
  memoryLayout = ./memory-layout.json;
}
NIX
for profile in ext4 btrfs; do
  if [[ $profile == btrfs ]]; then
    sed -i 's/beaglev-fire.nixosModules.minimal/beaglev-fire.nixosModules.btrfs/' flake.nix
  fi
  nix eval --json .#nixosConfigurations.beaglev-fire-cross.config \
    --override-input beaglev-fire "path:$source_path" --no-write-lock-file \
    --apply 'config: {
      spec = config.system.build.beaglevFireInstallSpec.drvPath;
      system = config.system.build.toplevel.drvPath;
      enabled = config.boot.loader.beaglev-fire.enable;
      passwordRequired = config.security.sudo.wheelNeedsPassword;
      root = config.fileSystems."/".fsType;
    }' > configured.json
  jq -e --arg profile "$profile" '.enabled and .passwordRequired and .root == $profile and
    (.spec | endswith(".drv")) and (.system | endswith(".drv"))' configured.json
done
echo 'Installer template rejects placeholders and evaluates both configured profiles.'
