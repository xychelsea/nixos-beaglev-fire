{
  pkgs,
  linux-src,
  beagle-src,
}:

let
  lib = pkgs.lib;

  patchFiles = lib.filter
    (line: line != "")
    (lib.splitString "\n"
      (builtins.readFile ./patches.list));

in
pkgs.runCommand "linux-beaglev-fire-6.12.48-source"
{
  nativeBuildInputs = [
    pkgs.git
  ];
}
''
  mkdir -p "$out"

  cp -a ${linux-src}/. "$out/"
  chmod -R u+w "$out"

  cd "$out"

  ${lib.concatMapStringsSep "\n" (patch: ''
    echo "Applying ${patch}"

    git apply --check --binary \
      "${beagle-src}/${patch}"

    git apply --binary \
      "${beagle-src}/${patch}"
  '') patchFiles}

  cp ${./vendor.config} \
    arch/riscv/configs/beaglev_fire_vendor_defconfig

  echo "Source preparation complete"
''
