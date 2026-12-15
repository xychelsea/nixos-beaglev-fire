{
  pkgs,
  src,
  coregpioLab ? false,
}:

let
  lib = pkgs.lib;

  suffix = lib.optionalString coregpioLab "-gpio-lab";
  kernelRelease =
    "6.12.48-linux4microchip+fpga-2025.10-nixos${suffix}";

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
    LOCALVERSION = lib.mkForce (freeform "-nixos${suffix}");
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

    # NixOS's default LSM stack and systemd sandboxing.
    SECURITY = yes;
    SECURITY_YAMA = yes;
    SECURITY_LANDLOCK = yes;
    BPF_JIT = yes;
    PERF_EVENTS = yes;
    KPROBES = yes;
    KPROBE_EVENTS = yes;
    BPF_EVENTS = yes;
    BPF_SYSCALL = yes;
    BPF_LSM = yes;
    AUDIT = yes;

    # BTF lets systemd load BPF programs against this kernel's types.
    # buildLinux supplies build-platform pahole to convert DWARF into BTF.
    DEBUG_INFO_NONE = no;
    DEBUG_INFO_DWARF5 = yes;
    DEBUG_INFO_REDUCED = no;
    DEBUG_INFO_BTF = yes;
    DEBUG_INFO_BTF_MODULES = yes;

    # Resource-pressure metrics for monitoring and systemd-oomd.
    PSI = yes;
    PSI_DEFAULT_DISABLED = no;

    # Provide the diagnostic interface without enabling all console actions.
    # NixOS's kernel.sysrq sysctl controls the runtime console policy.
    MAGIC_SYSRQ = yes;
    MAGIC_SYSRQ_DEFAULT_ENABLE = freeform "0x0";

    # Reference-system nftables firewall (IPv4 and IPv6).
    NETFILTER = yes;
    NETFILTER_ADVANCED = yes;
    NF_CONNTRACK = module;
    NF_TABLES = module;
    NF_TABLES_INET = yes;
    NFT_CT = module;
    NFT_FIB_IPV4 = module;
    NFT_FIB_IPV6 = module;
    NFT_FIB_INET = module;
    NFT_LOG = module;
    NF_LOG_SYSLOG = module;
    NFT_LIMIT = module;
    NFT_REJECT = module;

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
    EXT2_FS = module;
    EXT4_FS = lib.mkForce yes;
    BTRFS_FS = module;
    BTRFS_FS_POSIX_ACL = yes;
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

  kernelPatches = [
    {
      name = "libbpf-c23";
      patch = ./patches/libbpf-c23.patch;
    }
  ] ++ lib.optional coregpioLab {
    name = "coregpio-lab";
    patch = ./patches/coregpio-lab.patch;
  };

  ignoreConfigErrors = false;
}
