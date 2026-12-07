{ pkgs, lib, modulesPath, ... }:

{
  imports = [
    "${modulesPath}/profiles/minimal.nix"
  ];

  boot = {
    consoleLogLevel = 7;
    supportedFilesystems = [
      "ext4"
    ];
  };

  console = {
    enable = true;
    keyMap = "us";
  };

  networking = {
    hostName = "beaglev-fire";
    useDHCP = true;
    nftables.enable = true;
    firewall.enable = true;
    firewall.backend = "nftables";
  };

  environment.systemPackages = with pkgs; [
    curl
    dtc
    ethtool
    git
    i2c-tools
    iproute2
    pciutils
    usbutils
    vim
  ];

  fileSystems."/" = {
    device = lib.mkDefault "/dev/disk/by-label/nixos";
    fsType = lib.mkDefault "ext4";
    options = lib.mkDefault [
      "noatime"
    ];
  };

  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "no";
    };
  };

  users.users.nixos = {
    isNormalUser = true;
    extraGroups = [ "wheel" ];
  };

  nix.settings.experimental-features = [
    "nix-command"
    "flakes"
  ];

  documentation.enable = false;

  system.stateVersion = "26.11";
}
