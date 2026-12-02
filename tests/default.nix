{ pkgs, kernel, native, cross }:
let
  inherit (pkgs) lib;
  release = "6.12.48-linux4microchip+fpga-2025.10-nixos";
  lifecycleModule = {
    boot.loader.beaglev-fire = {
      enable = true;
      firmwareUUID = "1234-ABCD";
      mmcBootPartition = "0:2";
      memoryLayout = ./lifecycle-memory-layout.json;
    };
  };
  lifecycleNative = native.extendModules { modules = [ lifecycleModule ]; };
  lifecycleCross = cross.extendModules { modules = [ lifecycleModule ]; };
  configurationValid =
    native.pkgs.stdenv.buildPlatform.system == "riscv64-linux"
    && native.pkgs.stdenv.hostPlatform.system == "riscv64-linux"
    && cross.pkgs.stdenv.buildPlatform.system == "x86_64-linux"
    && cross.pkgs.stdenv.hostPlatform.system == "riscv64-linux"
    && cross.config.boot.kernelPackages.kernel.drvPath == kernel.drvPath
    && kernel.modDirVersion == release
    && !cross.config.boot.initrd.allowMissingModules
    && !cross.config.boot.initrd.systemd.tpm2.enable
    && cross.config.networking.firewall.backend == "nftables"
    && lib.all (a: a.assertion) cross.config.assertions
    && lib.all (a: a.assertion) native.config.assertions;
  # Evaluate NixOS's predicates against a symbolic config to retain their
  # distinction between built-in, enabled (y/m), and disabled settings.
  predicateConfig = {
    isEnabled = name: { inherit name; values = [ "y" "m" ]; };
    isYes = name: { inherit name; values = [ "y" ]; };
    isNo = name: { inherit name; values = [ "n" ]; };
    isDisabled = name: { inherit name; values = [ "n" null ]; };
  };
  requirements = pkgs.writeText "kernel-requirements.json" (builtins.toJSON (
    map (rule: rule.assertion predicateConfig) cross.config.system.requiredKernelConfig
    ++ map (name: { inherit name; values = [ "y" ]; }) [
      "MMC" "MMC_BLOCK" "MMC_SDHCI" "MMC_SDHCI_CADENCE" "EXT4_FS"
      "SERIAL_8250_CONSOLE" "RD_GZIP" "SECURITY_YAMA" "SECURITY_LANDLOCK" "BPF_LSM"
    ]
    ++ map (name: { inherit name; values = [ "y" "m" ]; }) [
      "EXT2_FS" "NETFILTER" "NF_CONNTRACK" "NF_TABLES" "NF_TABLES_INET"
      "NFT_CT" "NFT_FIB_INET" "NFT_LOG" "NF_LOG_SYSLOG" "NFT_LIMIT" "NFT_REJECT_INET"
    ]
  ));
in {
  rebuild-rollback = pkgs.runCommand "beaglev-fire-rebuild-rollback-test" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    mkdir tests
    cp ${./test_rebuild_rollback.py} tests/test_rebuild_rollback.py
    cp ${../README.md} README.md
    PYTHONPATH=${pkgs.nixos-rebuild-ng.src} python3 tests/test_rebuild_rollback.py -v
    touch "$out"
  '';
  lifecycle-configuration = assert lib.all (system:
    lib.all (a: a.assertion) system.config.assertions
    && system.config.boot.loader.external.enable
    && system.config.system.build.installBootLoader == "${system.config.system.build.beaglevFireBootloader}/bin/beaglev-fire-install"
    && builtins.hasAttr "org.nixos.beaglev-fire.boot.v1" system.config.boot.bootspec.extensions
  ) [ lifecycleNative lifecycleCross ];
    builtins.seq lifecycleNative.config.system.build.toplevel.drvPath
    (builtins.seq lifecycleCross.config.system.build.toplevel.drvPath
      (pkgs.runCommand "beaglev-fire-lifecycle-configuration-check" {} "touch $out"));
  lifecycle = import ./lifecycle.nix { inherit pkgs; };
  fit-bundle = import ./fit-bundle.nix { inherit pkgs; };
  memory-layout = pkgs.runCommand "beaglev-fire-memory-layout-tests" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    cp -r ${../tools} tools
    cp -r ${./.} tests
    python3 -m unittest discover -s tests -p 'test_memory_layout.py' -v
    touch "$out"
  '';

  configuration = assert configurationValid;
    builtins.seq native.config.system.build.toplevel.drvPath
    (builtins.seq cross.config.system.build.toplevel.drvPath
      (pkgs.runCommand "beaglev-fire-configuration-check" { } "touch $out"));

  kernel-features = pkgs.runCommand "beaglev-fire-kernel-features" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    python3 ${./kernel-config.py} ${kernel.configfile} ${requirements}
    touch "$out"
  '';
}
