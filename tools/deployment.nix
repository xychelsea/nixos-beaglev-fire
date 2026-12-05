# Build with --impure --file tools/deployment.nix --argstr repo "$PWD"
# --argstr module /absolute/path/to/deployment.nix system (or fit-image).
{ repo, module, configuration ? "beaglev-fire-cross" }:
let
  # An explicit Git URL excludes ignored backups and local credentials. A plain
  # absolute path passed to getFlake can snapshot the entire working directory.
  flake = builtins.getFlake ("git+file://" + repo + "?shallow=1");
  deployment = flake.nixosConfigurations.${configuration}.extendModules {
    modules = [ (builtins.toPath module) ];
  };
in {
  system = deployment.config.system.build.toplevel;
  initrd = deployment.config.system.build.initialRamdisk;
  fit-image = deployment.config.system.build.fitImage;
  bootloader = deployment.config.system.build.beaglevFireBootloader;
  install-spec = deployment.config.system.build.beaglevFireInstallSpec;
}
