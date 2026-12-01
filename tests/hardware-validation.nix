{ pkgs, ... }:
{
  # Local bring-up evidence; no privileged SSH or passwordless sudo needed.
  systemd.services.beaglev-fire-validation = {
    description = "Record BeagleV Fire bring-up diagnostics";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" "nftables.service" "sshd.service" ];
    path = with pkgs; [ coreutils util-linux kmod nftables nix iproute2 systemd ];
    serviceConfig = {
      Type = "oneshot";
      StateDirectory = "beaglev-fire-validation";
      StateDirectoryMode = "0755";
      UMask = "0022";
      StandardOutput = "journal+console";
    };
    script = ''
      set -o pipefail
      report=/var/lib/beaglev-fire-validation/boot.txt
      trap 'cat "$report"' EXIT
      {
        uname -a
        cat /proc/sys/kernel/random/boot_id
        cat /proc/cmdline
        readlink -f /run/current-system
        readlink -f /run/booted-system
        findmnt /
        findmnt /boot/firmware
        ip -br address
        ip route
        nft list ruleset
        nix-store --query --requisites /run/current-system | wc -l
        systemctl --failed --no-pager
      } > "$report" 2>&1
    '';
  };
}
