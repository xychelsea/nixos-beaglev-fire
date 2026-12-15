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
  guarded = pkgs.writeShellScript "gpio-preflight" ''
    set -eu
    if ! ${inspect}/bin/fpga-inspect --check-gpio-compatibility --json > /dev/null; then
      echo 'GPIO preflight failed. Check fpga-inspect --check-gpio-compatibility.' >&2
      if [[ ''${!#} == --json ]]; then
        echo '{"passed":false,"error":"preflight"}'
      fi
      exit 1
    fi
    exec ${exe} "$@"
  '';
in pkgs.writeShellScriptBin "fpga-gpio-test" ''
  set -eu
  usage() {
    echo 'Usage: fpga-gpio-test [--inspect | --inputs | --loopback --confirm-wiring] [--json]'
  }
  if [[ $# == 0 || $1 == --json ]]; then set -- --inspect "$@"; fi
  case "$1" in
    --help) usage; exit 0 ;;
    --inspect|--inputs) count=1 ;;
    --loopback)
      if [[ ''${2:-} != --confirm-wiring ]]; then usage >&2; exit 2; fi
      count=2 ;;
    *) usage >&2; exit 2 ;;
  esac
  if [[ $# != "$count" && ! ( $# == "$((count+1))" && ''${!#} == --json ) ]]; then
    usage >&2
    exit 2
  fi
  if [[ $1 == --inspect ]]; then exec ${guarded} "$@"; fi
  exec ${pkgs.systemd}/bin/systemd-run --quiet --wait --pipe --collect \
    --unit=fpga-gpio-test --service-type=exec \
    -p RuntimeDirectory=fpga-gpio-test -p RuntimeDirectoryMode=0700 \
    -p RuntimeMaxSec=90s -p TimeoutStopSec=10s \
    -p 'ExecStopPost=${exe} --cleanup' ${guarded} "$@"
''
