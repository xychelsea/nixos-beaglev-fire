{ config, lib, pkgs, ... }:
{
  imports = [ ./minimal.nix ];

  boot.supportedFilesystems = [ "btrfs" ];
  environment.systemPackages = [ pkgs.compsize ];

  fileSystems = {
    "/" = {
      fsType = "btrfs";
      options = [ "subvol=@root" "noatime" "compress=zstd:3" ];
    };
    "/nix" = {
      device = lib.mkDefault config.fileSystems."/".device;
      fsType = "btrfs";
      options = [ "subvol=@nix" "noatime" "compress=zstd:3" ];
      neededForBoot = true;
    };
    "/home" = {
      device = lib.mkDefault config.fileSystems."/".device;
      fsType = "btrfs";
      options = [ "subvol=@home" "noatime" "compress=zstd:3" ];
      # User activation creates home directories before stage-2 local mounts.
      neededForBoot = true;
    };
  };
}
