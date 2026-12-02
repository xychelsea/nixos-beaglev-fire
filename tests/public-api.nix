{ pkgs, nixpkgs, bsp, native, cross }:
let
  inherit (pkgs) lib;
  board = pkgs.pkgsCross.riscv64.beaglevFire;
  nativeWithOverlay = native.extendModules {
    modules = [ { nixpkgs.overlays = [ bsp.overlays.default ]; } ];
  };
  overridden = cross.extendModules {
    modules = [ {
      nixpkgs.overlays = [
        bsp.overlays.default
        (_final: prev: {
          beaglevFire = prev.beaglevFire.overrideScope (_scope: previous: {
            # Changes derivation identity without building another kernel.
            kernel = previous.kernel.overrideAttrs (old: {
              env = (old.env or {}) // { BSP_INTERFACE_TEST = "1"; };
            });
          });
        })
      ];
    } ];
  };
  hardwareOnly = nixpkgs.lib.nixosSystem {
    modules = [ bsp.nixosModules.default { nixpkgs.buildPlatform = "x86_64-linux"; } ];
  };
  bootloaderOnly = nixpkgs.lib.nixosSystem {
    modules = [ bsp.nixosModules.bootloader { nixpkgs.hostPlatform = "riscv64-linux"; } ];
  };
  template = (import ../templates/minimal/flake.nix).outputs {
    inherit nixpkgs;
    beaglev-fire = bsp;
  };
  templateSystems = template.nixosConfigurations;
  checks = {
    public-api =
      board.kernel.drvPath == cross.config.boot.kernelPackages.kernel.drvPath
      && board.kernelPackages.kernel.drvPath == board.kernel.drvPath
      && board.source.drvPath == bsp.packages.x86_64-linux.source.drvPath
      && nativeWithOverlay.config.boot.kernelPackages.kernel.drvPath == native.config.boot.kernelPackages.kernel.drvPath
      && overridden.config.boot.kernelPackages.kernel.drvPath == overridden.pkgs.beaglevFire.kernel.drvPath
      && overridden.config.boot.kernelPackages.kernel.drvPath != board.kernel.drvPath
      && overridden.config.system.build.fitImage.drvPath != cross.config.system.build.fitImage.drvPath
      && !(builtins.tryEval pkgs.beaglevFire.kernel.drvPath).success
      && !(hardwareOnly.config.fileSystems ? "/")
      && !(hardwareOnly.config.users.users ? nixos)
      && !hardwareOnly.config.services.openssh.enable
      && !bootloaderOnly.config.boot.loader.external.enable
      && bootloaderOnly.config.boot.loader.beaglev-fire.configurationLimit == 2;

    downstream = lib.all (system:
      lib.all (rule: rule.assertion) system.config.assertions
      && system.pkgs.stdenv.hostPlatform.system == "riscv64-linux"
      && system.config.fileSystems."/".fsType == "ext4"
      && system.config.users.users.nixos.openssh.authorizedKeys.keys == []
      && !system.config.boot.loader.beaglev-fire.enable
      && builtins.isString system.config.system.build.toplevel.drvPath
      && builtins.isString system.config.system.build.fitImage.drvPath
    ) (builtins.attrValues templateSystems)
      && templateSystems.beaglev-fire.pkgs.stdenv.buildPlatform.system == "riscv64-linux"
      && templateSystems.beaglev-fire-cross.pkgs.stdenv.buildPlatform.system == "x86_64-linux"
      && templateSystems.beaglev-fire-cross.config.boot.kernelPackages.kernel.drvPath == board.kernel.drvPath
      && templateSystems.beaglev-fire-cross.config.system.build.toplevel.drvPath == cross.config.system.build.toplevel.drvPath
      && templateSystems.beaglev-fire-cross.config.system.build.fitImage.drvPath == cross.config.system.build.fitImage.drvPath;
  };
in lib.mapAttrs (name: valid:
  assert lib.assertMsg valid "BeagleV Fire ${name} interface check failed";
  pkgs.runCommand "beaglev-fire-${name}-check" {} ''touch "$out"''
) checks
