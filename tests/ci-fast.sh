#!/usr/bin/env bash
# Keep the full kernel/BTF build out of the ordinary PR checks.
set -euo pipefail
nix flake check --no-build
nix build --no-link -L \
  .#checks.x86_64-linux.configuration \
  .#checks.x86_64-linux.btrfs-configuration \
  .#checks.x86_64-linux.installer \
  .#checks.x86_64-linux.lifecycle-configuration \
  .#checks.x86_64-linux.public-api \
  .#checks.x86_64-linux.downstream \
  .#checks.x86_64-linux.memory-layout \
  .#checks.x86_64-linux.fit-bundle \
  .#checks.x86_64-linux.lifecycle \
  .#checks.x86_64-linux.rebuild-rollback
nix develop --command bash -c 'actionlint && shellcheck tests/ci-fast.sh tests/check-downstream.sh tests/check-btrfs-runtime.sh tests/clean-room.sh && bash tests/check-downstream.sh'
