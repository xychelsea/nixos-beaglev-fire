{ pkgs, settings }:
let
  configuration = pkgs.writeText "beaglev-fire-boot-settings.json" (builtins.toJSON settings);
in pkgs.runCommand "beaglev-fire-boot" {
  nativeBuildInputs = [ pkgs.buildPackages.makeWrapper ];
} ''
  mkdir -p $out/lib/beaglev-fire/fit $out/bin
  cp ${./manager.py} $out/lib/beaglev-fire/manager.py
  cp ${../fit-image/build.py} $out/lib/beaglev-fire/fit/build.py
  cp ${../fit-image/gpio_compat.py} $out/lib/beaglev-fire/fit/gpio_compat.py
  cp ${../fit-image/manifest.py} $out/lib/beaglev-fire/fit/manifest.py
  cp ${../fit-image/boot.cmd.in} $out/lib/beaglev-fire/fit/boot.cmd.in
  cp ${../fit-image/fit-image.its} $out/lib/beaglev-fire/fit/fit-image.its
  cp ${./memory_layout.py} $out/lib/beaglev-fire/memory_layout.py
  makeWrapper ${pkgs.python3}/bin/python3 $out/bin/beaglev-fire-boot \
    --add-flags "$out/lib/beaglev-fire/manager.py --config ${configuration}" \
    --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.ubootTools pkgs.dtc pkgs.gzip pkgs.coreutils pkgs.util-linux pkgs.nix pkgs.systemd ]}
  makeWrapper $out/bin/beaglev-fire-boot $out/bin/beaglev-fire-install \
    --add-flags install
''
