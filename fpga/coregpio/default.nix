{ pkgs, vendor, linux }:
let
  patch = ../../packages/kernel/patches/coregpio-lab.patch;
  candidate = pkgs.runCommand "beaglev-fire-coregpio-lab-source" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    python3 ${./candidate.py} ${vendor.source} "$out" ${vendor.baseline}
  '';
in {
  inherit candidate;
  checks = {
    fpga-gpio-driver = pkgs.runCommand "beaglev-fire-coregpio-driver" {
      nativeBuildInputs = [ pkgs.stdenv.cc pkgs.patch pkgs.python3 ];
    } ''
      set -o pipefail
      cp ${./replay.py} replay.py
      cp ${./replay.c} replay.c
      python3 replay.py ${linux} ${patch} | tee "$out"
    '';
    fpga-gpio-simulation = pkgs.runCommand "beaglev-fire-coregpio-simulation" {
      nativeBuildInputs = [ pkgs.python3 pkgs.dtc pkgs.iverilog ];
    } ''
      set -o pipefail
      python3 ${./verify.py} ${vendor.source} ${candidate}
      iverilog -g2012 -Wall -s gpio_tb -o sim ${./model.sv} ${./gpio_tb.sv}
      vvp sim | tee "$out"
      grep -q '^PASS' "$out"
      iverilog -g2012 -Wall -s gpio_tb -Pgpio_tb.STUCK=1 -o stuck ${./model.sv} ${./gpio_tb.sv}
      if vvp stuck > failed.log 2>&1; then
        echo 'Ignored CONFIG writes went undetected' >&2
        exit 1
      fi
      grep -q 'reg 04 got 00000000 expected 00000002' failed.log
    '';
  };
}
