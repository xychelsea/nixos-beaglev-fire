{
  description = "My BeagleV Fire NixOS system";

  inputs = {
    # Pin a tested BSP revision: github:xychelsea/nixos-beaglev-fire/<revision>
    beaglev-fire.url = "github:xychelsea/nixos-beaglev-fire";
    # Start with the BSP's tested Nixpkgs revision.
    nixpkgs.follows = "beaglev-fire/nixpkgs";
  };

  outputs = { nixpkgs, beaglev-fire, ... }:
    let
      system = cross: nixpkgs.lib.nixosSystem {
        modules = [
          beaglev-fire.nixosModules.default
          # Replace minimal with btrfs for the @root, @nix, @home profile.
          beaglev-fire.nixosModules.minimal
          ./configuration.nix
        ] ++ nixpkgs.lib.optional cross {
          nixpkgs.buildPlatform = "x86_64-linux";
        };
      };
    in {
      nixosConfigurations.beaglev-fire = system false;
      nixosConfigurations.beaglev-fire-cross = system true;
    };
}
