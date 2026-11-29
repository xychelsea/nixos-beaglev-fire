{
  pkgs,
  crossPkgs,
  kernel,
}:

let
  initramfs = pkgs.runCommand "beaglev-fire-initramfs.cpio.gz"
    {
      nativeBuildInputs = with pkgs; [
        cpio
        gzip
        fakeroot
      ];
    }
    ''
      mkdir -p root/{bin,dev,proc,sys,etc,tmp,run}

      install -m755 \
        ${crossPkgs.pkgsStatic.busybox}/bin/busybox \
        root/bin/busybox

      ln -s busybox root/bin/sh

      install -m755 ${./init} root/init

      fakeroot -- bash -euo pipefail -c '
        cd root

        mknod -m 600 dev/console c 5 1
        mknod -m 666 dev/null c 1 3

        find . -exec touch -h -d "@1" {} +

        find . -print0 |
          sort -z |
          cpio --null \
            --create \
            --format=newc \
            --owner=0:0 \
            --reproducible |
          gzip -n -9 > "$out"
      '
    '';

  fit = pkgs.runCommand "beaglev-fire-boot-test"
    {
      nativeBuildInputs = with pkgs; [
        ubootTools
        dtc
        gzip
      ];

      SOURCE_DATE_EPOCH = "315532800";
    }
    ''
      gzip -n -9 -c ${kernel}/Image > Image.gz

      cp \
        ${kernel}/dtbs/microchip/mpfs-beaglev-fire.dtb \
        mpfs-beaglev-fire.dtb

      cp ${initramfs} initrd-test.cpio.gz
      cp ${./fit-image.its} fit-image.its

      mkimage -f fit-image.its beaglev_fire-nix-test.itb

      dumpimage -l beaglev_fire-nix-test.itb

      # Conservative limit for the current test procedure.
      test "$(stat -c '%s' beaglev_fire-nix-test.itb)" \
        -lt 16777216

      mkdir -p "$out"

      cp beaglev_fire-nix-test.itb "$out/"
    '';

in
{
  inherit initramfs fit;
}
