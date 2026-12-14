{ pkgs, toplevel, kernel, dtb, kernelParams, gpioCompatibility ? false }:
let
  params = pkgs.writeText "kernel-params.json" (builtins.toJSON kernelParams);
in pkgs.runCommand "beaglev-fire-nixos-fit" {
  nativeBuildInputs = with pkgs; [ ubootTools dtc gzip python3 ];
} ''
  mkdir builder
  cp ${./build.py} builder/build.py
  cp ${./gpio_compat.py} builder/gpio_compat.py
  cp ${./manifest.py} builder/manifest.py
  cp ${./boot.cmd.in} builder/boot.cmd.in
  cp ${./fit-image.its} builder/fit-image.its
  python3 builder/build.py --output "$out" --system ${toplevel} \
    --kernel ${kernel}/Image --dtb ${dtb} \
    --release ${pkgs.lib.escapeShellArg kernel.modDirVersion} \
    --kernel-params-json ${params} ${pkgs.lib.optionalString gpioCompatibility "--gpio-compatibility"}
''
