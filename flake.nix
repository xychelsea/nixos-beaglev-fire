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
      installer = import ./packages/installer { inherit pkgs; };

      reference = profile: cross: nixpkgs.lib.nixosSystem {
        modules = [ boardModule profile ]
          ++ nixpkgs.lib.optional cross { nixpkgs.buildPlatform = system; };
      };

    in {
      nixosModules = {
        default = boardModule;
        beaglev-fire = boardModule;
        bootloader = import ./modules/bootloader.nix;
        minimal = import ./configurations/minimal.nix;
        btrfs = import ./configurations/btrfs.nix;
      };

      overlays.default = import ./overlays { inherit linux-src beagle-src; };

      templates.default = {
        path = ./templates/minimal;
        description = "Minimal BeagleV Fire system with native and x86 cross configurations";
      };
      templates.installer = {
        path = ./templates/installer;
        description = "Owner-managed BeagleV Fire installation and updates; fill in board settings before building";
      };

      nixosConfigurations = {
        beaglev-fire = reference self.nixosModules.minimal false;
        beaglev-fire-cross = reference self.nixosModules.minimal true;
        beaglev-fire-btrfs = reference self.nixosModules.btrfs false;
        beaglev-fire-btrfs-cross = reference self.nixosModules.btrfs true;
      };

      packages.${system} = {
        inherit kernel installer;
        recovery-kit = pkgs.runCommand "beaglev-fire-recovery-kit" {} ''
          mkdir -p $out/bin $out/diagnostics
          ln -s ${installer}/bin/beaglev-fire-installer $out/bin/beaglev-fire-installer
          cp ${bootTest.fit}/beaglev_fire-nix-test.itb $out/diagnostics/
          cp ${./README.md} $out/README.md
        '';

        source = patchedSource;
        kernel-config = kernel.configfile;
        kernel-modules = kernel.modules;

        default = kernel;

        boot-test = bootTest.fit;
        initramfs-test = bootTest.initramfs;
        fit-image = self.nixosConfigurations.beaglev-fire-cross.config.system.build.fitImage;
        fit-image-btrfs = self.nixosConfigurations.beaglev-fire-btrfs-cross.config.system.build.fitImage;
      };

      apps.${system}.installer = {
        type = "app";
        program = "${installer}/bin/beaglev-fire-installer";
      };

      checks.${system} = import ./tests {
        inherit pkgs kernel nixpkgs;
        bsp = self;
        native = self.nixosConfigurations.beaglev-fire;
        cross = self.nixosConfigurations.beaglev-fire-cross;
      };

      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [
          nix
          systemd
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
          btrfs-progs
          compsize
          nixos-install-tools
          actionlint
          shellcheck
          installer
        ];
      };
    };
}
