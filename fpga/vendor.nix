{ pkgs }:
let
  baseline = ./inspect/baseline.json;
  inherit (builtins.fromJSON (builtins.readFile baseline)) design;
  source = pkgs.fetchzip {
    url = "https://openbeagle.org/api/v4/projects/beaglev-fire%2Fgateware/repository/archive.tar.gz?sha=${design.revision}";
    hash = design.sourceHash;
    extension = "tar.gz";
  };
  components = "${source}/script_support/components";
  overlays = pkgs.runCommand "beaglev-fire-vendor-overlays" {
    nativeBuildInputs = [ pkgs.dtc ];
  } ''
    mkdir -p "$out/source"
    cp ${components}/CAPE/DEFAULT/device-tree-overlay/cape-gpios.dtso "$out/source/"
    cp ${components}/M2/DEFAULT/device-tree-overlay/pcie.dtso "$out/source/"
    for name in cape-gpios pcie; do
      # Mirror the builder's version substitution only in the compiled copies.
      substitute "$out/source/$name.dtso" "$name.dtso" \
        --replace-fail GATEWARE_GIT_VERSION '${design.gatewareVersion}'
      dtc -@ -I dts -O dtb -o "$out/$name.dtbo" "$name.dtso"
    done
  '';
in {
  inherit source overlays;
  baseline = pkgs.runCommand "beaglev-fire-hardware-baseline.json" {} ''
    cp ${baseline} "$out"
  '';
}
