{ lib, ... }:
let
  board = import ./board-settings.nix;
  supplied = value: value != "" && !(lib.hasInfix "REPLACE_WITH" value);
in {
  assertions = [
    {
      assertion = supplied board.sshPublicKey;
      message = "Fill in sshPublicKey in board-settings.nix before building the installation.";
    }
    {
      assertion = supplied board.firmwareUUID && supplied board.mmcBootPartition;
      message = "Fill in the verified FAT UUID and U-Boot partition in board-settings.nix.";
    }
    {
      assertion = board.memoryLayout != null;
      message = "Set memoryLayout to your measured memory-layout.json in board-settings.nix.";
    }
  ];
  networking.hostName = "beaglev-fire";
  fileSystems."/boot/firmware" = {
    device = "/dev/disk/by-uuid/${board.firmwareUUID}";
    fsType = "vfat";
    options = [ "umask=0077" ];
  };
  boot.loader.beaglev-fire = {
    enable = true;
    inherit (board) firmwareUUID mmcBootPartition memoryLayout;
    configurationLimit = 2;
  };
  users.users.nixos = {
    openssh.authorizedKeys.keys = [ board.sshPublicKey ];
    hashedPasswordFile = "/var/lib/nixos/secrets/nixos-password";
  };
  security.sudo.wheelNeedsPassword = true;
}
