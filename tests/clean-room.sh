#!/usr/bin/env bash
# Inside the isolated VM: bash clean-room.sh COMMIT /path/to/public-release-manifest.json
# Only a public checkout and public metadata enter this environment.
set -euo pipefail
revision=$1
manifest=$(realpath "$2")
[[ $revision =~ ^[0-9a-f]{40}$ ]]
test "$(jq -r .revision "$manifest")" = "$revision"
test ! -e source
git clone https://github.com/xychelsea/nixos-beaglev-fire.git source
git -C source checkout --detach "$revision"
test "$(sha256sum source/flake.lock | cut -d ' ' -f 1)" = "$(jq -r .flakeLockSha256 "$manifest")"
test "$(findmnt -rn -t 9p,virtiofs | wc -l)" -eq 0
# Every release root must be retrieved rather than built. Nix verifies the
# cache signatures against the public key configured in the VM.
while IFS= read -r store_path; do
  nix-store --realise "$store_path" --option require-sigs true --option max-jobs 0 --option builders ''
  nix path-info "$store_path"
done < <(jq -r '.outputs[].path' "$manifest")
mkdir owner
cd owner
bsp="github:xychelsea/nixos-beaglev-fire/$revision"
nix flake init --template "$bsp#installer"
sed -i "s|github:xychelsea/nixos-beaglev-fire\"|$bsp\"|" flake.nix
cp ../source/tests/lifecycle-memory-layout.json memory-layout.json
cat > board-settings.nix <<'NIX'
{
  sshPublicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA installer-test";
  # Deliberately differ from the cached installer fixture. This rebuilds the
  # boot tool and system package list, exposing missing build-only outputs.
  firmwareUUID = "5678-ABCD";
  mmcBootPartition = "0:2";
  memoryLayout = ./memory-layout.json;
}
NIX
git init
git add flake.nix configuration.nix board-settings.nix memory-layout.json .gitignore
nix flake lock
git add flake.lock
mkdir -p artifacts/systems
for profile in ext4 btrfs; do
  if [[ $profile == btrfs ]]; then
    sed -i 's/beaglev-fire.nixosModules.minimal/beaglev-fire.nixosModules.btrfs/' flake.nix
  fi
  # A customized owner configuration must still reuse the published kernel.
  actual=$(nix eval --raw .#nixosConfigurations.beaglev-fire-cross.config.boot.kernelPackages.kernel.outPath)
  test "$actual" = "$(jq -r .outputs.kernel.path "$manifest")"
  nix build .#nixosConfigurations.beaglev-fire-cross.config.system.build.beaglevFireInstallSpec -o "result-$profile" -L
  ln -s "$(readlink -f "result-$profile")" "artifacts/systems/$profile.json"
done
systems=$(realpath artifacts/systems)
cd ../source
nix develop --command python3 tests/run-installer.py --systems "$systems"
echo "Clean-room template, cache retrieval, customization, installation, and restoration passed at $revision."
