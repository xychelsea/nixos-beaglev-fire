{
  description = "NixOS board support for BeagleV Fire";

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

      crossPkgs = pkgs.pkgsCross.riscv64;

      patchedSource = crossPkgs.beaglevFire.source;
      kernel = crossPkgs.beaglevFire.kernel;

      bootTest = crossPkgs.beaglevFire.bootTest;

      boardModule = import ./modules { inherit linux-src beagle-src; };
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
        nativeBoard = (import nixpkgs {
          system = "riscv64-linux";
          overlays = [ self.overlays.default ];
        }).beaglevFire;
      in {
        inherit (nativeBoard) kernel;
        kernel-config = nativeBoard.kernel.configfile;
        default = nativeBoard.kernel;
      };

      packages.${system} = {
        inherit kernel installer;
        recovery-kit = pkgs.runCommand "beaglev-fire-recovery-kit" {} ''
          mkdir -p $out/bin $out/diagnostics
          ln -s ${installer}/bin/beaglev-fire-installer $out/bin/beaglev-fire-installer
          cp ${bootTest.fit}/beaglev_fire-nix-test.itb $out/diagnostics/
          cp ${./README.md} $out/README.md
          cp -r ${./docs} $out/docs
        '';

        source = patchedSource;
        kernel-config = kernel.configfile;
        kernel-modules = kernel.modules;

        default = kernel;

        boot-test = bootTest.fit;
        fit-image = self.nixosConfigurations.beaglev-fire-cross.config.system.build.fitImage;
        fit-image-btrfs = self.nixosConfigurations.beaglev-fire-btrfs-cross.config.system.build.fitImage;
        # buildEnv can need outputs (such as man pages) that its final symlink
        # tree omits. Retain them so changing board settings can rebuild the
        # system package list without recompiling otherwise cached packages.
        release-build-inputs = pkgs.linkFarm "beaglev-fire-release-build-inputs" (
          nixpkgs.lib.imap0 (index: path: { name = toString index; inherit path; })
            (nixpkgs.lib.unique (nixpkgs.lib.concatMap (item: item.paths)
              self.nixosConfigurations.beaglev-fire-btrfs-cross.config.system.path.chosenOutputs))
        );
        # A project-owned root can be pinned even when some dependencies are
        # supplied by cache.nixos.org and therefore skipped by Cachix uploads.
        release = pkgs.linkFarm "beaglev-fire-release" (
          map (name: { inherit name; path = self.packages.${system}.${name}; }) [
            "kernel" "kernel-modules" "kernel-config" "source" "installer"
            "recovery-kit" "boot-test" "fit-image" "fit-image-btrfs" "release-build-inputs"
          ] ++ [
            { name = "kernel-dev"; path = kernel.dev; }
            { name = "ext4"; path = self.nixosConfigurations.beaglev-fire-cross.config.system.build.toplevel; }
            { name = "btrfs"; path = self.nixosConfigurations.beaglev-fire-btrfs-cross.config.system.build.toplevel; }
            { name = "dev-shell"; path = self.devShells.${system}.default; }
            { name = "cross-stdenv"; path = crossPkgs.stdenv; }
            # Public fixtures also retain the RISC-V lifecycle tooling used by
            # real installations; disabled-by-default references omit it.
            { name = "validation-systems"; path = self.checks.${system}.installer-systems; }
          ]
        );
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
