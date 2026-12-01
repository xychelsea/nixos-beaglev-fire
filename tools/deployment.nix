# Build with --impure --file tools/deployment.nix --argstr repo "$PWD"
# --argstr module /absolute/path/to/deployment.nix system (or fit-image).
{ repo, module }:
let
  flake = builtins.getFlake repo;
  deployment = flake.nixosConfigurations.beaglev-fire-cross.extendModules {
    modules = [ (builtins.toPath module) ];
  };
in {
  system = deployment.config.system.build.toplevel;
  initrd = deployment.config.system.build.initialRamdisk;
  fit-image = deployment.config.system.build.fitImage;
}
