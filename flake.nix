{
  description = "BeagleV Fire Microchip Linux development";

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
      };

      crossPkgs = pkgs.pkgsCross.riscv64;

      patchedSource = import ./source.nix {
        inherit pkgs linux-src beagle-src;
      };

      kernel = import ./kernel.nix {
        pkgs = crossPkgs;
        src = patchedSource;
      };

      bootTest = import ./boot-test.nix {
        inherit pkgs crossPkgs kernel;
      };

    in {
      packages.${system} = {
        inherit kernel;

        source = patchedSource;
        kernel-config = kernel.configfile;
        kernel-modules = kernel.modules;

        default = kernel;

        boot-test = bootTest.fit;
        initramfs-test = bootTest.initramfs;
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
        ];
      };
    };
}
