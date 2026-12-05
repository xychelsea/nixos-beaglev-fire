{ pkgs }:
pkgs.runCommand "beaglev-fire-installer" {
  nativeBuildInputs = [ pkgs.makeWrapper ];
} ''
  mkdir -p $out/lib/beaglev-fire/packages $out/lib/beaglev-fire/tools $out/bin
  cp -r ${./.} $out/lib/beaglev-fire/packages/installer
  cp -r ${../bootloader} $out/lib/beaglev-fire/packages/bootloader
  cp -r ${../fit-image} $out/lib/beaglev-fire/packages/fit-image
  cp ${../../tools/check-memory-layout.py} $out/lib/beaglev-fire/tools/check-memory-layout.py
  cp ${../../tools/export-system.py} $out/lib/beaglev-fire/tools/export-system.py
  makeWrapper ${pkgs.python3}/bin/python3 $out/bin/beaglev-fire-installer \
    --add-flags "$out/lib/beaglev-fire/packages/installer/installer.py" \
    --prefix PATH : ${pkgs.lib.makeBinPath (with pkgs; [
      nix nixos-install-tools util-linux coreutils gnutar openssh
      e2fsprogs btrfs-progs dosfstools ubootTools dtc gzip
    ])}
''
