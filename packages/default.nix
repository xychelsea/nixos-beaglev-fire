{ pkgs, linux-src, beagle-src }:

# One package definition for direct module use, overlays, and flake outputs.
# The scope lets downstream overlays replace the kernel while keeping its
# matching kernelPackages derived from the replacement.
pkgs.lib.makeScope pkgs.newScope (self: {
  source = import ./kernel/source.nix {
    pkgs = pkgs.buildPackages;
    inherit linux-src beagle-src;
  };

  kernel =
    if pkgs.stdenv.hostPlatform.system != "riscv64-linux" then
      throw "beaglevFire.kernel requires a riscv64-linux target; on x86_64 use pkgs.pkgsCross.riscv64.beaglevFire"
    else
      import ./kernel {
        inherit pkgs;
        src = self.source;
      };

  kernelPackages = pkgs.linuxPackagesFor self.kernel;

  # Diagnostic FIT with a BusyBox initramfs for checking a board boots at all.
  bootTest = import ./boot-test {
    pkgs = pkgs.buildPackages;
    crossPkgs = pkgs;
    inherit (self) kernel;
  };
})
