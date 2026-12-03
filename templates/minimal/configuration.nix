{ ... }: {
  networking.hostName = "beaglev-fire";

  # The minimal profile uses ext4 with the label "nixos", DHCP, and a nixos
  # administrator account. It has no login credentials until you supply them.
  # Provision the sudo password separately; never put its hash in this flake.
  # users.users.nixos = {
  #   openssh.authorizedKeys.keys = [ "YOUR_SSH_PUBLIC_KEY" ];
  #   hashedPasswordFile = "/var/lib/nixos/secrets/nixos-password";
  # };

  # Enable boot.loader.beaglev-fire before exporting a fresh installation bundle.
  # Follow the BSP README to supply the FAT UUID, U-Boot MMC partition, and a
  # measured memory-layout JSON. Never copy another board's values blindly.
}
