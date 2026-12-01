{ pkgs, toplevel, kernel, dtb, kernelParams }:
let
  inherit (pkgs) lib;
  args = lib.concatStringsSep " " (kernelParams ++ [ "init=${toplevel}/init" ]);
  # U-Boot hush consumes this text; reject expansions and command separators.
  safeArgs = builtins.match "[-a-zA-Z0-9_./=,:+@% ]+" args != null;
  noInit = lib.all (arg: !(lib.hasPrefix "init=" arg)) kernelParams;
  script = pkgs.writeText "nixos-boot.cmd" ''
    # These values come from the verified board memory layout.
    if test -n "''${nixos_fit_addr}" && test -n "''${nixos_bootpart}" && test -n "''${nixos_fdt_size}"; then
      if test -n "''${no_of_overlays}"; then
        setenv bootargs '${args}'
        setenv fdt_high 0xffffffffffffffff
        setenv initrd_high 0xffffffffffffffff
        if load mmc ''${nixos_bootpart} ''${nixos_fit_addr} beaglev_fire-nixos.itb; then
          if bootm start ''${nixos_fit_addr}#kernel_dtb && bootm loados ''${nixos_fit_addr} && bootm ramdisk && bootm prep; then
            if fdt addr 0x8a000000 ''${nixos_fdt_size}; then
              # Current firmware populates local-mac-address in bootm prep.
              # Only use legacy MAC variables when the firmware supplies them.
              if test -n "''${icicle_mac_addr0}"; then
                if fdt set /soc/ethernet@20112000 mac-address ''${icicle_mac_addr0}; then true; else exit 1; fi
              fi
              if test -n "''${icicle_mac_addr1}"; then
                if fdt set /soc/ethernet@20110000 mac-address ''${icicle_mac_addr1}; then true; else exit 1; fi
              fi
              if fdt get size nixos_mac_size /soc/ethernet@20110000 local-mac-address; then
                if test "''${nixos_mac_size}" = 6; then true; else exit 1; fi
              else
                if fdt get size nixos_mac_size /soc/ethernet@20110000 mac-address && test "''${nixos_mac_size}" = 6; then true; else exit 1; fi
              fi
              # Use the vendor overlay list, with errors propagated. The vendor
              # design_overlays loop can conceal failures and resize past our
              # checked workspace; keep the allocated DTB capacity fixed here.
              setenv nixos_overlay_index 0
              while test ''${nixos_overlay_index} -ne ''${no_of_overlays}; do
                setenv nixos_overlay_name dtbo_image''${nixos_overlay_index}
                setenv nixos_overlay_cmd "fdt apply $"''${nixos_overlay_name}
                if run nixos_overlay_cmd; then true; else exit 1; fi
                if setexpr nixos_overlay_index ''${nixos_overlay_index} + 1; then true; else exit 1; fi
              done
              bootm go
            fi
          fi
        fi
      else
        echo "Missing vendor no_of_overlays; refusing to boot"
      fi
    else
      echo "Set verified nixos_fit_addr, nixos_bootpart and nixos_fdt_size first"
    fi
    echo "NixOS boot did not complete"
    exit 1
  '';
in
assert lib.assertMsg safeArgs "FIT boot arguments contain unsupported U-Boot shell characters";
assert lib.assertMsg noInit "FIT builder owns the generation-specific init= argument";
pkgs.runCommand "beaglev-fire-nixos-fit" {
  nativeBuildInputs = with pkgs; [ ubootTools dtc gzip python3 ];
  SOURCE_DATE_EPOCH = "315532800";
} ''
  mkdir -p "$out"
  gzip -n -9 -c ${kernel}/Image > Image.gz
  cp ${dtb} board.dtb
  cp ${toplevel}/initrd initrd
  cp ${./fit-image.its} fit-image.its
  mkimage -f fit-image.its "$out/beaglev_fire-nixos.itb"
  cp ${script} "$out/nixos_boot.cmd"
  mkimage -A riscv -T script -C none -n 'BeagleV Fire NixOS' \
    -d "$out/nixos_boot.cmd" "$out/nixos_boot.scr"
  dumpimage -l "$out/beaglev_fire-nixos.itb" > "$out/fit-info.txt"
  python3 ${./manifest.py} "$out" ${toplevel} ${kernel.modDirVersion} \
    ${kernel}/Image ${lib.escapeShellArg args}
''
