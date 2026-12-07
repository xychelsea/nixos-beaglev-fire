#!/usr/bin/env bash
# Ordinary push and PR checks. Kernel builds live in
# legacyPackages.x86_64-linux.heavyChecks and run in full-build.yml.
set -euo pipefail
nix flake check -L
nix develop --command bash -c 'actionlint && shellcheck tests/*.sh && bash tests/check-downstream.sh'
