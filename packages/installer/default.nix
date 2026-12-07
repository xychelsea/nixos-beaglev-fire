{ pkgs }:
pkgs.runCommand "beaglev-fire-installer" {
  nativeBuildInputs = [ pkgs.makeWrapper ];
} ''
  mkdir -p $out/lib/beaglev-fire/packages $out/bin
  cp -r ${./.} $out/lib/beaglev-fire/packages/installer
  cp -r ${../bootloader} $out/lib/beaglev-fire/packages/bootloader
  cp -r ${../fit-image} $out/lib/beaglev-fire/packages/fit-image
  makeWrapper ${pkgs.python3}/bin/python3 $out/bin/beaglev-fire-installer \
    --add-flags "$out/lib/beaglev-fire/packages/installer/installer.py" \
    --prefix PATH : ${pkgs.lib.makeBinPath (with pkgs; [
      nix nixos-install-tools util-linux coreutils gnutar openssh
      e2fsprogs btrfs-progs dosfstools ubootTools dtc gzip
    ])}
''
