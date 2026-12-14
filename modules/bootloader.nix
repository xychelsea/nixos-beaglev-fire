{ config, lib, pkgs, ... }:
let
  cfg = config.boot.loader.beaglev-fire;
  settings = {
    version = 1;
    inherit (cfg) firmwareMountPoint firmwareUUID mmcBootPartition configurationLimit;
    memoryLayout = if cfg.memoryLayout == null then {} else builtins.fromJSON (builtins.readFile cfg.memoryLayout);
  };
  installer = import ../packages/bootloader { inherit pkgs settings; };
in {
  options.hardware.beaglevFire.gpioCompatibility.enable = lib.mkEnableOption
    "post-overlay GPIO corrections for the verified BeagleV Fire default cape";
  options.boot.loader.beaglev-fire = {
    enable = lib.mkEnableOption "BeagleV Fire FIT generation installation";
    firmwareMountPoint = lib.mkOption {
      type = lib.types.str;
      default = "/boot/firmware";
      description = "Mount point of the existing FAT firmware partition.";
    };
    firmwareUUID = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = "Verified FAT filesystem UUID; never inferred from a disk letter.";
    };
    mmcBootPartition = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = "Verified U-Boot MMC device and partition, for example 0:2.";
    };
    memoryLayout = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Measured memory-layout JSON, including bootstrapAddress and bootstrapReclaimableReservedNames.";
    };
    configurationLimit = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 2;
      description = "Maximum retained generations. Protected running and confirmed systems are never evicted.";
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = [
      { assertion = cfg.configurationLimit >= 2; message = "BeagleV Fire requires at least two retained generations."; }
      { assertion = cfg.memoryLayout != null; message = "Supply a measured BeagleV Fire memoryLayout."; }
      { assertion = builtins.match "[0-9a-fA-F]{4}-[0-9a-fA-F]{4}" cfg.firmwareUUID != null; message = "Supply the verified BeagleV Fire FAT filesystem UUID."; }
      { assertion = builtins.match "[0-9]+:[0-9]+" cfg.mmcBootPartition != null; message = "Supply the verified U-Boot MMC device:partition."; }
      { assertion = lib.hasPrefix "/" cfg.firmwareMountPoint; message = "firmwareMountPoint must be absolute."; }
      { assertion = config.specialisation == {}; message = "BeagleV Fire lifecycle v1 does not support specialisations."; }
      { assertion = config.boot.initrd.secrets == {}; message = "BeagleV Fire lifecycle v1 does not support initrd secrets."; }
    ];
    boot.loader.external = {
      enable = true;
      installHook = "${installer}/bin/beaglev-fire-install";
    };
    boot.bootspec.extensions."org.nixos.beaglev-fire.boot.v1" = {
      devicetree = "${config.hardware.deviceTree.package}/${config.hardware.deviceTree.name}";
      kernelRelease = config.boot.kernelPackages.kernel.modDirVersion;
    } // lib.optionalAttrs config.hardware.beaglevFire.gpioCompatibility.enable {
      gpioCompatibility = true;
    };
    system.build.beaglevFireBootloader = installer;
    # This output depends on the completed system; never add it to that system's
    # closure or bootloader hook (which would create a dependency cycle).
    system.build.beaglevFireInstallSpec = pkgs.buildPackages.writeText "beaglev-fire-install-spec.json" (builtins.toJSON {
      version = 1;
      system = config.system.build.toplevel;
      fit = config.system.build.fitImage;
      platform = pkgs.stdenv.hostPlatform.system;
      bootSettings = settings;
      fileSystems = lib.mapAttrs (_: fs: {
        inherit (fs) device fsType options neededForBoot;
      }) config.fileSystems;
      encrypted = config.boot.initrd.luks.devices != {};
      swap = config.swapDevices != [];
      credentials = {
        user = "nixos";
        sshKeysConfigured = config.users.users ? nixos && (
          config.users.users.nixos.openssh.authorizedKeys.keys != []
          || config.users.users.nixos.openssh.authorizedKeys.keyFiles != []);
        passwordFile = if config.users.users ? nixos then config.users.users.nixos.hashedPasswordFile else null;
      };
    });
    environment.systemPackages = [ installer ];
  };
}
