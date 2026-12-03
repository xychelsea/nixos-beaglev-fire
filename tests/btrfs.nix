{ pkgs, bsp }:
let
  inherit (pkgs) lib;
  systems = with bsp.nixosConfigurations; [ beaglev-fire-btrfs beaglev-fire-btrfs-cross ];
  valid = system:
    let
      c = system.config;
      mounts = c.fileSystems;
    in
    lib.all (a: a.assertion) c.assertions
    && system.pkgs.stdenv.hostPlatform.system == "riscv64-linux"
    && c.boot.initrd.supportedFilesystems.btrfs
    && builtins.elem "btrfs" c.boot.initrd.kernelModules
    && !c.boot.initrd.allowMissingModules
    && mounts."/nix".neededForBoot
    && mounts."/home".neededForBoot
    && lib.all (pair:
      mounts.${pair.mount}.fsType == "btrfs"
      && mounts.${pair.mount}.device == "/dev/disk/by-label/nixos"
      && builtins.elem "subvol=${pair.subvolume}" mounts.${pair.mount}.options
      && builtins.elem "compress=zstd:3" mounts.${pair.mount}.options
    ) [
      { mount = "/"; subvolume = "@root"; }
      { mount = "/nix"; subvolume = "@nix"; }
      { mount = "/home"; subvolume = "@home"; }
    ]
    && c.security.sudo.wheelNeedsPassword
    && c.services.openssh.settings.PermitRootLogin == "no";
  lifecycle = bsp.nixosConfigurations.beaglev-fire-btrfs-cross.extendModules {
    modules = [ {
      boot.loader.beaglev-fire = {
        enable = true;
        firmwareUUID = "1234-ABCD";
        mmcBootPartition = "0:2";
        memoryLayout = ./lifecycle-memory-layout.json;
      };
    } ];
  };
in
assert lib.all valid systems;
assert (builtins.elemAt systems 0).pkgs.stdenv.buildPlatform.system == "riscv64-linux";
assert (builtins.elemAt systems 1).pkgs.stdenv.buildPlatform.system == "x86_64-linux";
assert lib.all (a: a.assertion) lifecycle.config.assertions;
assert lifecycle.config.boot.loader.external.enable;
builtins.deepSeq (map (s: [
  s.config.system.build.toplevel.drvPath
  s.config.system.build.fitImage.drvPath
]) (systems ++ [ lifecycle ]))
  (pkgs.runCommand "beaglev-fire-btrfs-configuration" {} "touch $out")
