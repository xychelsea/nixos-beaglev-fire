{ pkgs, bsp }:
let
  fixture = {
    boot.loader.beaglev-fire = {
      enable = true;
      firmwareUUID = "1234-ABCD";
      mmcBootPartition = "0:2";
      memoryLayout = ./lifecycle-memory-layout.json;
    };
    fileSystems."/boot/firmware" = {
      device = "/dev/disk/by-uuid/1234-ABCD";
      fsType = "vfat";
      options = [ "umask=0077" ];
    };
    users.users.nixos = {
      # Public fixture only. No corresponding login credential is distributed.
      openssh.authorizedKeys.keys = [ "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA installer-test" ];
      hashedPasswordFile = "/var/lib/nixos/secrets/password";
    };
  };
  ext4 = bsp.nixosConfigurations.beaglev-fire-cross.extendModules { modules = [ fixture ]; };
  btrfs = bsp.nixosConfigurations.beaglev-fire-btrfs-cross.extendModules { modules = [ fixture ]; };
in pkgs.runCommand "beaglev-fire-installer-systems" {} ''
  mkdir $out
  ln -s ${ext4.config.system.build.beaglevFireInstallSpec} $out/ext4.json
  ln -s ${btrfs.config.system.build.beaglevFireInstallSpec} $out/btrfs.json
''
