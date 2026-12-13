{
  # These are public configuration values, not passwords or private keys.
  # Measure your board; do not copy another owner's identifiers or memory map.
  sshPublicKey = "REPLACE_WITH_YOUR_SSH_PUBLIC_KEY";
  # After initialization, this can be (import ./disk-settings.nix).firmwareUUID.
  firmwareUUID = "REPLACE_WITH_FAT_UUID";
  mmcBootPartition = "REPLACE_WITH_UBOOT_DEVICE_AND_PARTITION";
  # Replace null with ./memory-layout.json after recording firmware reservations.
  memoryLayout = null;
}
