{ pkgs, crossPkgs, beagle-src }:
let
  ubootRevision = "bb6364c8378f5af4a7c6d1d72e3fc1fda69144d4";
  hssRevision = "3eda04e95177ceda0b72b90ebc767faeacab7a6d";
  ubootSource = pkgs.fetchzip {
    extension = "tar.gz";
    url = "https://codeload.github.com/linux4microchip/u-boot-mchp/tar.gz/${ubootRevision}";
    hash = "sha256-KH+jwvAKi1fj8Uyg0y8mBXmJE8JnBgileO2ZB7JNBQc=";
  };
  hssSource = pkgs.fetchzip {
    extension = "tar.gz";
    url = "https://codeload.github.com/polarfire-soc/hart-software-services/tar.gz/${hssRevision}";
    hash = "sha256-OO/E+gISvhbIUFPEsMqSAQQBaTqmAYkU5OQ4ezp3uDs=";
  };
  uboot = crossPkgs.buildUBoot {
    version = "2025.07-microchip-2025.10";
    src = ubootSource;
    defconfig = "beaglev_fire_defconfig";
    extraPatches = [ "${beagle-src}/patches/u-boot/0003-board-beagle-beaglev_fire-add-recovery-option.patch" ];
    extraConfig = ''
      # CONFIG_TOOLS_MKEFICAPSULE is not set
      CONFIG_LOCALVERSION="-nixos"
      # CONFIG_LOCALVERSION_AUTO is not set
    '';
    filesToInstall = [ "u-boot.bin" ".config" ];
  };
  generator = pkgs.stdenv.mkDerivation {
    pname = "hss-payload-generator";
    version = "2025.07";
    src = hssSource;
    buildInputs = with pkgs; [ libyaml elfutils zlib openssl ];
    makeFlags = [ "-C" "tools/hss-payload-generator" "CC=${pkgs.stdenv.cc.targetPrefix}cc" ];
    installPhase = ''
      install -Dm755 tools/hss-payload-generator/hss-payload-generator $out/bin/hss-payload-generator
    '';
    meta.license = pkgs.lib.licenses.mit;
  };
in pkgs.runCommand "beaglev-fire-boot-firmware" {
  nativeBuildInputs = [ generator pkgs.ubootTools pkgs.python3 ];
  passthru = { inherit uboot generator; };
} ''
  mkdir -p $out/fat $out/licenses
  cp ${uboot}/u-boot.bin src.bin
  chmod u+w src.bin
  hss-payload-generator -c ${./payload.yaml} $out/payload.bin
  hss-payload-generator -d $out/payload.bin > $out/payload-info.txt
  test $(stat -c %s $out/payload.bin) -le 4194304
  if grep -E 'Warning:|CRCs do not match' $out/payload-info.txt; then exit 1; fi
  grep -Eq 'magic:.*0xb007c0de' $out/payload-info.txt
  grep -Eq 'version:.*0x1' $out/payload-info.txt
  for hart in 0 1 2 3; do
    grep -Eq "entryPoint\[$hart\]:.*0x80200000" $out/payload-info.txt
    grep -Eq "privMode\[$hart\]:.*PRV_S" $out/payload-info.txt
  done
  for setting in RISCV_SMODE FIT OF_LIBFDT_OVERLAY CMD_MMC CMD_FAT CMD_SOURCE; do
    grep -qx "CONFIG_$setting=y" ${uboot}/.config
  done
  cat > boot.cmd <<'SCRIPT'
  echo "BeagleV Fire storage initialized. NixOS is not installed yet."
  echo "Record version, bdinfo and printenv over serial before installation."
  echo "Return to HSS and use mmc then usbdmsc to install NixOS."
  exit
  SCRIPT
  export SOURCE_DATE_EPOCH=1
  mkimage -A riscv -T script -C none -n "BeagleV Fire setup" -d boot.cmd $out/fat/boot.scr
  # The vendor recovery command remains useful before the first NixOS install.
  cp $out/fat/boot.scr $out/fat/recovery.scr
  cp ${ubootSource}/Licenses/README $out/licenses/U-Boot.txt
  cp ${ubootSource}/Licenses/gpl-2.0.txt $out/licenses/GPL-2.0.txt
  cp ${hssSource}/LICENSE.md $out/licenses/HSS.txt
  cp ${./payload.yaml} $out/payload.yaml
  cp ${uboot}/.config $out/uboot.config
  python3 - "$out" <<'PY'
  import hashlib, json, pathlib, sys
  root = pathlib.Path(sys.argv[1])
  files = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted(root.rglob('*')) if p.is_file()}
  # Only report a hardware test for the exact eMMC boot files that were
  # exercised on the board. A changed build must earn its own validation.
  tested_script = '7b9607d4e391061b4e5c78d9b0c159431ae2b3839f0259e2b56a5ffa4ca53c71'
  tested = (files['payload.bin'] == '979c129fd6d8576fad8d6a9ddff8a58842a17fc64032b22d2df2390e3c8174ac'
            and files['fat/boot.scr'] == files['fat/recovery.scr'] == tested_script)
  manifest = dict(version=1, board='beaglev-fire', files=files,
      ubootRevision='${ubootRevision}', hssToolRevision='${hssRevision}',
      ubootSource='${ubootSource}', hssToolSource='${hssSource}',
      boardRecipeSource='${beagle-src}',
      requiredHss='0.99.36-BVF-0.3.0', requiredOpenSbi='1.2',
      hardwareValidated=tested,
      hardwareTest=dict(filesystem='ext4', gateware='BVF-0.3.0-7-gfd28a2c',
                        boardCount=1) if tested else None,
      scope='eMMC user area only; existing HSS and compatible gateware required')
  (root/'firmware.json').write_text(json.dumps(manifest, indent=2)+'\n')
  PY
''
