{ pkgs, linux-src, beagle-src }:

# One package definition for direct module use, overlays, and flake outputs.
# The scope lets downstream overlays replace the kernel while keeping its
# matching kernelPackages derived from the replacement.
pkgs.lib.makeScope pkgs.newScope (self: {
  source = import ../source.nix {
    pkgs = pkgs.buildPackages;
    inherit linux-src beagle-src;
  };

  kernel =
    if pkgs.stdenv.hostPlatform.system != "riscv64-linux" then
      throw "beaglevFire.kernel requires a riscv64-linux target; on x86_64 use pkgs.pkgsCross.riscv64.beaglevFire"
    else
      import ../kernel.nix {
        inherit pkgs;
        src = self.source;
      };

  kernelPackages = pkgs.linuxPackagesFor self.kernel;
})
