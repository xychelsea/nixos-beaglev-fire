{ pkgs }:
let
  rtl = ./examples/apb-registers;
  vendor = import ./vendor.nix { inherit pkgs; };
  demo = pkgs.writeShellApplication {
    name = "fpga-register-demo";
    runtimeInputs = [ pkgs.iverilog pkgs.coreutils ];
    text = ''
      args=()
      if [[ $# == 1 && $1 == --vcd ]]; then
        if [[ -e registers.vcd || -L registers.vcd ]]; then
          echo "Move the existing registers.vcd before generating a new waveform." >&2
          exit 1
        fi
        args=(+vcd)
      elif [[ $# != 0 ]]; then
        echo "Usage: fpga-register-demo [--vcd]" >&2
        exit 2
      fi
      tmp=$(mktemp -d)
      trap 'rm -rf "$tmp"' EXIT
      iverilog -g2012 -s registers_tb -o "$tmp/sim" ${rtl}/registers.sv ${rtl}/registers_tb.sv
      vvp "$tmp/sim" "''${args[@]}"
    '';
  };
  inspect = pkgs.writeShellApplication {
    name = "fpga-inspect";
    runtimeInputs = [ pkgs.python3 pkgs.openssh pkgs.bash pkgs.coreutils pkgs.gzip pkgs.gnugrep ];
    text = ''
      exec python3 ${./inspect}/inventory.py "$@"
    '';
  };
  gpioTest = import ./gpio-test { inherit pkgs inspect; };
in {
  inherit demo inspect vendor gpioTest;
  shell = pkgs.mkShell {
    packages = with pkgs; [ iverilog verilator yosys gtkwave python3 demo inspect ];
  };
  checks = {
    fpga-gpio-test = pkgs.runCommand "fpga-gpio-test-check" {
      nativeBuildInputs = [ pkgs.stdenv.cc pkgs.python3 ];
    } ''
      cc -std=gnu11 -O2 -Wall -Wextra -Werror ${./gpio-test/loopback.c} -o guarded
      cc -std=gnu11 -Wall -Wextra -Werror -DGPIO_TEST_FAKE -DCHIP_PATTERN='"chip*"' -DMARKER='"armed"' \
        ${./gpio-test/loopback.c} ${./tests/gpio-fake.c} \
        -Wl,--wrap=ioctl,--wrap=close,--wrap=nanosleep -o worker
      python3 ${./tests/test_gpio.py} ${vendor.source} ${gpioTest}/bin/fpga-gpio-test
      touch "$out"
    '';
    fpga-baseline = pkgs.runCommand "fpga-baseline" {
      nativeBuildInputs = [ pkgs.python3 pkgs.dtc ];
    } ''
      python3 ${./tests/test_baseline.py} ${./inspect} ${inspect}/bin/fpga-inspect ${vendor.source}
      for overlay in cape-gpios pcie; do
        fdtget -l ${vendor.overlays}/$overlay.dtbo / > /dev/null
      done
      touch "$out"
    '';
    fpga-simulation = pkgs.runCommand "fpga-simulation" {} ''
      ${demo}/bin/fpga-register-demo --vcd > "$out"
      grep -q '^PASS:' "$out"
      test -s registers.vcd
      if ${demo}/bin/fpga-register-demo --vcd 2> error.log; then
        echo "The demo overwrote a waveform" >&2
        exit 1
      fi
      grep -q 'existing registers.vcd' error.log
    '';
    fpga-lint = pkgs.runCommand "fpga-lint" {} ''
      ${pkgs.verilator}/bin/verilator --lint-only -Wall ${rtl}/registers.sv
      touch "$out"
    '';
    fpga-synthesis = pkgs.runCommand "fpga-synthesis" {} ''
      ${pkgs.yosys}/bin/yosys -p "read_verilog -sv ${rtl}/registers.sv; synth -top registers; check -assert; stat" > "$out"
    '';
    fpga-inventory = pkgs.runCommand "fpga-inventory" {
      nativeBuildInputs = with pkgs; [ python3 shellcheck bash coreutils gnugrep gzip ];
    } ''
      shellcheck ${./inspect}/collect.sh
      ${inspect}/bin/fpga-inspect --help > help.txt
      grep -q 'usage: fpga-inspect' help.txt
      python3 ${./tests}/test_inventory.py ${./inspect}
      touch "$out"
    '';
  };
}
