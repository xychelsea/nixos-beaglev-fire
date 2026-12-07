{ pkgs, kernel, native, cross, nixpkgs, bsp }:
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
      "BPF_SYSCALL" "DEBUG_INFO" "DEBUG_INFO_DWARF5" "DEBUG_INFO_BTF"
      "DEBUG_INFO_BTF_MODULES" "PSI" "MAGIC_SYSRQ"
    ]
    ++ map (name: { inherit name; values = [ "y" "m" ]; }) [
      "EXT2_FS" "NETFILTER" "NF_CONNTRACK" "NF_TABLES" "NF_TABLES_INET"
      "BTRFS_FS" "CRYPTO_CRC32C" "CRYPTO_XXHASH" "CRYPTO_SHA256" "CRYPTO_BLAKE2B"
      "ZSTD_COMPRESS" "ZSTD_DECOMPRESS"
      "NFT_CT" "NFT_FIB_INET" "NFT_LOG" "NF_LOG_SYSLOG" "NFT_LIMIT" "NFT_REJECT_INET"
    ]
    ++ map (name: { inherit name; values = [ "n" ]; }) [
      "DEBUG_INFO_NONE" "DEBUG_INFO_REDUCED" "PSI_DEFAULT_DISABLED"
    ]
    ++ [ { name = "BTRFS_FS_POSIX_ACL"; values = [ "y" ]; } ]
    # Kconfig hides split DWARF when the cross compiler cannot provide it.
    ++ [ { name = "DEBUG_INFO_SPLIT"; values = [ "n" null ]; } ]
    ++ [ { name = "MAGIC_SYSRQ_DEFAULT_ENABLE"; values = [ "0x0" ]; } ]
  ));
in (import ./public-api.nix { inherit pkgs nixpkgs bsp native cross; }) // {
  installer = import ./installer.nix { inherit pkgs; };
  installer-systems = import ./installer-systems.nix { inherit pkgs bsp; };
  btrfs-configuration = import ./btrfs.nix { inherit pkgs bsp; };
  # Parse the built RISC-V kernel's BTF, not just the requested config symbols.
  kernel-btf = pkgs.runCommand "beaglev-fire-kernel-btf-check" {
    nativeBuildInputs = [ pkgs.pahole ];
  } ''
    pahole -F btf -C task_struct ${kernel.dev}/vmlinux > "$out"
    test -s "$out"
  '';
  rebuild-rollback = pkgs.runCommand "beaglev-fire-rebuild-rollback-test" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    mkdir tests docs
    cp ${./test_rebuild_rollback.py} tests/test_rebuild_rollback.py
    cp ${../docs/maintenance.md} docs/maintenance.md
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
    cp -r ${../packages} packages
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
