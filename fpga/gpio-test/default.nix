{ pkgs, inspect }:
let
  worker = pkgs.stdenv.mkDerivation {
    name = "fpga-gpio-worker";
    src = ./loopback.c;
    dontUnpack = true;
    buildPhase = ''
      $CC -std=gnu11 -Wall -Wextra -Werror -O2 -x c "$src" -o worker
    '';
    installPhase = "install -Dm755 worker $out/libexec/gpio-worker";
  };
  exe = "${worker}/libexec/gpio-worker";
in pkgs.writeShellScriptBin "fpga-gpio-test" ''
  set -eu
  usage() {
    echo 'Usage: fpga-gpio-test [--inspect] [--json]'
    echo 'Electrical tests are suspended. GPIO direction control is unverified.'
  }
  if [[ $# == 0 || $1 == --json ]]; then set -- --inspect "$@"; fi
  case "$1" in
    --help) usage; exit 0 ;;
    --inputs|--loopback)
      # The worker rejects these before discovery, even if invoked directly.
      exec ${exe} "$@" ;;
    --inspect)
      if [[ $# != 1 && ! ( $# == 2 && $2 == --json ) ]]; then usage >&2; exit 2; fi ;;
    *) usage >&2; exit 2 ;;
  esac
  if ! ${inspect}/bin/fpga-inspect --check-gpio-compatibility --json > /dev/null; then
    echo 'GPIO preflight failed. Check fpga-inspect --check-gpio-compatibility.' >&2
    if [[ ''${!#} == --json ]]; then
      echo '{"passed":false,"error":"preflight"}'
    fi
    exit 1
  fi
  exec ${exe} "$@"
''
