{
  description = "NixOS board support for BeagleV Fire";

  inputs = {
    nixpkgs.url = "nixpkgs";

    linux-src = {
      url = "github:linux4microchip/linux/55905f25281084ccdd0de69b7ca74537ff698124";
      flake = false;
    };

    beagle-src = {
      url = "github:beagleboard/BeagleV-Fire-ubuntu/c915193427023abcaea5a87648b9d1c6cdc66c0f";
      flake = false;
    };
  };

  outputs = {
    self,
    nixpkgs,
    linux-src,
    beagle-src,
    ...
  }:
    let
      system = "x86_64-linux";

      pkgs = import nixpkgs {
        inherit system;
        overlays = [ self.overlays.default ];
      };

      crossPkgs = pkgs.pkgsCross.riscv64;

      patchedSource = crossPkgs.beaglevFire.source;
      kernel = crossPkgs.beaglevFire.kernel;

      bootTest = import ./boot-test.nix {
        inherit pkgs crossPkgs kernel;
      };

      boardModule = import ./modules { inherit linux-src beagle-src; };

      reference = cross: nixpkgs.lib.nixosSystem {
        modules = [ boardModule self.nixosModules.minimal ]
          ++ nixpkgs.lib.optional cross { nixpkgs.buildPlatform = system; };
      };

    in {
      nixosModules = {
        default = boardModule;
        beaglev-fire = boardModule;
        bootloader = import ./modules/bootloader.nix;
        minimal = import ./configurations/minimal.nix;
      };

      overlays.default = import ./overlays { inherit linux-src beagle-src; };

      templates.default = {
        path = ./templates/minimal;
        description = "Minimal BeagleV Fire system with native and x86 cross configurations";
      };

      nixosConfigurations = {
        beaglev-fire = reference false;
        beaglev-fire-cross = reference true;
      };

      packages.${system} = {
        inherit kernel;

        source = patchedSource;
        kernel-config = kernel.configfile;
        kernel-modules = kernel.modules;

        default = kernel;

        boot-test = bootTest.fit;
        initramfs-test = bootTest.initramfs;
        fit-image = self.nixosConfigurations.beaglev-fire-cross.config.system.build.fitImage;
      };

      checks.${system} = import ./tests {
        inherit pkgs kernel nixpkgs;
        bsp = self;
        native = self.nixosConfigurations.beaglev-fire;
        cross = self.nixosConfigurations.beaglev-fire-cross;
      };

      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [
          git
          dtc
          ubootTools
          gzip
          cpio
          file
          binutils
          jq
          python3
          e2fsprogs
          dosfstools
          nixos-install-tools
          actionlint
          shellcheck
        ];
      };
    };
}
