{ pkgs }:
let
  # A deliberately non-bootable fixture exercises FIT serialization and the
  # generated script without depending on the full cross system build.
  fixture = pkgs.runCommand "fit-test-fixture" {
    nativeBuildInputs = with pkgs; [ python3 dtc gzip ];
  } ''
    mkdir -p "$out"
    python3 - "$out/Image" <<'PY'
    import struct, sys
    from pathlib import Path
    header = bytearray(64)
    struct.pack_into('<Q', header, 16, 4096)
    header[56:60] = b'RSC\x05'
    Path(sys.argv[1]).write_bytes(header)
    PY
    printf '/dts-v1/; / { compatible = "test,fixture"; };' | dtc -I dts -O dtb -o "$out/board.dtb"
    printf 'non-bootable fixture' | gzip -n > "$out/initrd"
    touch "$out/init"
  '';
  bundle = import ../packages/fit-image {
    inherit pkgs;
    toplevel = fixture;
    kernel = fixture // { modDirVersion = "test-fixture"; };
    dtb = "${fixture}/board.dtb";
    kernelParams = [ "console=ttyS0,115200" "root=fstab" ];
  };
in pkgs.runCommand "beaglev-fire-fit-bundle-tests" {
  nativeBuildInputs = [ pkgs.python3 pkgs.bash ];
} ''
  python3 ${./check_fit_bundle.py} ${bundle} ${./boot-script-harness.sh}
  touch "$out"
''
