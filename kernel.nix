{
  pkgs,
  src,
}:

let
  lib = pkgs.lib;

  kernelRelease =
    "6.12.48-linux4microchip+fpga-2025.10-nixos";

in
pkgs.buildLinux {
  pname = "linux-beaglev-fire";

  version = "6.12.48";
  modDirVersion = kernelRelease;

  inherit src;

  defconfig = "beaglev_fire_vendor_defconfig";

  target = "Image";
  buildDTBs = true;

  enableCommonConfig = false;
  autoModules = false;

  extraMakeFlags = [
    "DTC_FLAGS=-@"
    "LOCALVERSION="
    "KBUILD_IMAGE=arch/riscv/boot/Image"
  ];

  structuredExtraConfig = with lib.kernel; {

    # Kernel release
    LOCALVERSION = lib.mkForce (freeform "-nixos");
    LOCALVERSION_AUTO = lib.mkForce no;

    # Namespace support
    NAMESPACES = yes;
    UTS_NS = yes;
    IPC_NS = yes;
    USER_NS = yes;
    PID_NS = yes;
    NET_NS = yes;

    # Control groups
    CGROUPS = yes;
    CGROUP_PIDS = yes;
    CGROUP_FREEZER = yes;
    CGROUP_DEVICE = yes;
    CGROUP_CPUACCT = yes;
    CGROUP_BPF = yes;
    MEMCG = yes;
    BLK_CGROUP = yes;

    # System call filtering
    SECCOMP = yes;
    SECCOMP_FILTER = yes;

    # Initial ramdisk
    BLK_DEV_INITRD = yes;
    RD_GZIP = yes;

    DEVTMPFS = yes;
    DEVTMPFS_MOUNT = yes;

    # eMMC
    MMC = lib.mkForce yes;
    RPMB = lib.mkForce yes;
    MMC_BLOCK = lib.mkForce yes;
    MMC_SDHCI = lib.mkForce yes;
    MMC_SDHCI_PLTFM = lib.mkForce yes;
    MMC_SDHCI_CADENCE = lib.mkForce yes;

    # Filesystems
    EXT4_FS = lib.mkForce yes;
    OVERLAY_FS = module;
    SQUASHFS = module;

    # Serial console
    SERIAL_8250 = lib.mkForce yes;
    SERIAL_8250_CONSOLE = lib.mkForce yes;

    # Runtime kernel configuration
    IKCONFIG = yes;
    IKCONFIG_PROC = yes;

    # Kernel modules
    MODULES = yes;

    # Remove the built-in Debian root arguments
    CMDLINE = lib.mkForce (freeform "");
  };

  kernelPatches = [ ];

  ignoreConfigErrors = false;
}
