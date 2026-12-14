{ pkgs }:
let
  rtl = ./examples/apb-registers;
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
in {
  inherit demo inspect;
  shell = pkgs.mkShell {
    packages = with pkgs; [ iverilog verilator yosys gtkwave python3 demo inspect ];
  };
  checks = {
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
