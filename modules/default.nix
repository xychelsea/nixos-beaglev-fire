{
  linux-src,
  beagle-src,
}:

{ config, pkgs, lib, ... }:

let
  boardPackages = pkgs.beaglevFire or (import ../packages {
    inherit pkgs linux-src beagle-src;
  });

in
{
  imports = [ ./bootloader.nix ];

  nixpkgs.hostPlatform = lib.mkDefault "riscv64-linux";

  boot = {
    kernelPackages = lib.mkDefault boardPackages.kernelPackages;

    kernelParams = [
      "console=ttyS0,115200"
      "earlycon"
      "rootwait"
      "net.ifnames=0"
      "uio_pdrv_genirq.of_id=generic-uio"
    ];

    initrd = {
      compressor = lib.mkDefault "gzip";
      includeDefaultModules = false;
      systemd.tpm2.enable = lib.mkDefault false;
    };

    loader = {
      grub.enable = false;
      systemd-boot.enable = false;
      generic-extlinux-compatible.enable = false;
    };
  };

  systemd.tpm2.enable = lib.mkDefault false;

  # The board has no PC keyboard controller.
  boot.kernelModules.atkbd = lib.mkForce false;

  system.build.fitImage = import ../packages/fit-image {
    gpioCompatibility = config.hardware.beaglevFire.gpioCompatibility.enable;
    pkgs = pkgs.buildPackages;
    toplevel = config.system.build.toplevel;
    inherit (config.boot) kernelParams;
    kernel = config.boot.kernelPackages.kernel;
    dtb = "${config.hardware.deviceTree.package}/${config.hardware.deviceTree.name}";
  };

  hardware.deviceTree = {
    enable = true;
    name = "microchip/mpfs-beaglev-fire.dtb";
    filter = "mpfs-beaglev-fire.dtb";
  };
}
