{
  description = "NixOS board support for BeagleV Fire";

  nixConfig = {
    extra-substituters = [ "https://nixos-beaglev-fire.cachix.org" ];
    extra-trusted-public-keys = [
      "nixos-beaglev-fire.cachix.org-1:CxnMtwcWTw/b36Es6qZYmYDu4bX+ji4cPMNqGpVwdXI="
    ];
  };

  inputs = {
    nixpkgs.url = "https://channels.nixos.org/nixos-unstable/nixexprs.tar.zst";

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

      fpga = import ./fpga { inherit pkgs; };
      crossPkgs = pkgs.pkgsCross.riscv64;

      patchedSource = crossPkgs.beaglevFire.source;
      kernel = crossPkgs.beaglevFire.kernel;
      coregpio = import ./fpga/coregpio {
        inherit pkgs;
        vendor = fpga.vendor;
        linux = patchedSource;
      };

      bootTest = crossPkgs.beaglevFire.bootTest;

      boardModule = import ./modules { inherit linux-src beagle-src; };
      tests = import ./tests {
        inherit pkgs kernel nixpkgs;
        bsp = self;
        native = self.nixosConfigurations.beaglev-fire;
        cross = self.nixosConfigurations.beaglev-fire-cross;
      };
      installer = import ./packages/installer { inherit pkgs; };

      reference = profile: cross: nixpkgs.lib.nixosSystem {
        modules = [ boardModule profile ]
          ++ nixpkgs.lib.optional cross { nixpkgs.buildPlatform = system; };
      };

    in {
      nixosModules = {
        default = boardModule;
        bootloader = import ./modules/bootloader.nix;
        minimal = import ./configurations/minimal.nix;
        btrfs = import ./configurations/btrfs.nix;
      };

      overlays.default = import ./overlays { inherit linux-src beagle-src; };

      templates.default = {
        path = ./templates/default;
        description = "BeagleV Fire system configuration; fill in board settings before installing";
      };

      nixosConfigurations = {
        beaglev-fire = reference self.nixosModules.minimal false;
        beaglev-fire-cross = reference self.nixosModules.minimal true;
        beaglev-fire-btrfs = reference self.nixosModules.btrfs false;
        beaglev-fire-btrfs-cross = reference self.nixosModules.btrfs true;
      };

      # Native builds on the board itself.
      packages.riscv64-linux = let
        nativePkgs = import nixpkgs {
          system = "riscv64-linux";
          overlays = [ self.overlays.default ];
        };
        nativeBoard = nativePkgs.beaglevFire;
      in {
        inherit (nativeBoard) kernel;
        fpga-inspect = (import ./fpga { pkgs = nativePkgs; }).inspect;
        fpga-gpio-test = (import ./fpga { pkgs = nativePkgs; }).gpioTest;
        kernel-config = nativeBoard.kernel.configfile;
        default = nativeBoard.kernel;
      };

      packages.${system} = {
        inherit kernel installer;
        fpga-inspect = fpga.inspect;
        fpga-gpio-test = (import ./fpga { pkgs = crossPkgs; }).gpioTest;
        fpga-register-demo = fpga.demo;
        fpga-gateware-source = fpga.vendor.source;
        fpga-gpio-candidate-source = coregpio.candidate;
        fpga-vendor-overlays = fpga.vendor.overlays;
        fpga-hardware-baseline = fpga.vendor.baseline;
        boot-firmware = import ./packages/boot-firmware { inherit pkgs crossPkgs beagle-src; };
        recovery-kit = pkgs.runCommand "beaglev-fire-recovery-kit" {} ''
          mkdir -p $out/bin $out/diagnostics
          ln -s ${installer}/bin/beaglev-fire-installer $out/bin/beaglev-fire-installer
          cp ${bootTest.fit}/beaglev_fire-nix-test.itb $out/diagnostics/
          cp ${./README.md} $out/README.md
          mkdir -p $out/docs
          cp -r ${./docs/images} $out/docs/images
        '';

        source = patchedSource;
        kernel-config = kernel.configfile;
        kernel-modules = kernel.modules;

        default = kernel;

        boot-test = bootTest.fit;
        fit-image = self.nixosConfigurations.beaglev-fire-cross.config.system.build.fitImage;
        fit-image-btrfs = self.nixosConfigurations.beaglev-fire-btrfs-cross.config.system.build.fitImage;
      };

      legacyPackages.${system} = {
        # Build-only experiment. No reference system, FIT or cache root selects it.
        coregpioLabKernel = import ./packages/kernel {
          pkgs = crossPkgs;
          src = patchedSource;
          coregpioLab = true;
        };

        # Kernel and full-system checks, kept out of `nix flake check`. Build all
        # of them with .#legacyPackages.x86_64-linux.heavyChecks, or one by name.
        heavyChecks =
          pkgs.linkFarm "beaglev-fire-heavy-checks" tests.heavy // tests.heavy;

        # Everything pushed to the binary cache, under one root so it can be pinned.
        # cache.nixos.org has no RISC-V cross builds, so this also keeps the
        # outputs that customised systems rebuild their package lists from
        # (buildEnv inputs such as man pages, which its symlink tree omits).
        cacheRoot = let
          btrfs = self.nixosConfigurations.beaglev-fire-btrfs-cross.config;
          buildInputs = nixpkgs.lib.unique
            (nixpkgs.lib.concatMap (item: item.paths) btrfs.system.path.chosenOutputs);
        in pkgs.linkFarm "beaglev-fire-cache-root" (
          map (name: { inherit name; path = self.packages.${system}.${name}; }) [
            "kernel" "kernel-modules" "kernel-config" "source" "installer"
            "recovery-kit" "boot-test" "fit-image" "fit-image-btrfs" "boot-firmware"
          ] ++ [
            { name = "kernel-dev"; path = kernel.dev; }
            { name = "ext4"; path = self.nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel; }
            { name = "btrfs"; path = btrfs.system.build.toplevel; }
            { name = "dev-shell"; path = self.devShells.${system}.default; }
            { name = "cross-stdenv"; path = crossPkgs.stdenv; }
            # Lifecycle-enabled fixtures retain the RISC-V boot tooling that
            # real installations use; the reference systems leave it disabled.
            { name = "validation-systems"; path = tests.heavy.installer-systems; }
          ] ++ nixpkgs.lib.imap0 (index: path: { name = "build-input-${toString index}"; inherit path; }) buildInputs
        );
      };

      apps.${system}.installer = {
        type = "app";
        program = "${installer}/bin/beaglev-fire-installer";
      };

      checks.${system} = tests.fast // fpga.checks // coregpio.checks;

      devShells.${system} = {
        fpga = fpga.shell;
        default = pkgs.mkShell {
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
    };
}
