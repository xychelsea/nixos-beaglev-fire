# nixos-beaglev-fire

Early draft NixOS board support package for the BeagleV Fire, based on the Microchip PolarFire SoC RISC-V FPGA.

## Development status

Experimental hardware support. The following components have been successfully built using Nix and validated on physical BeagleV Fire hardware:

- Microchip Linux 6.12.48 with BeagleBoard downstream patches
- RISC-V kernel cross-compilation
- Kernel modules
- BeagleV Fire device tree
- U-Boot FIT image booting
- BusyBox initramfs
- Linux namespaces
- Unified cgroup v2 hierarchy
- eMMC enumeration
- FPGA device tree overlay application

The existing vendor HSS, U-Boot and FPGA gateware are retained.

## Hardware

- Microchip PolarFire SoC
- Four SiFive U54 RISC-V application cores
- 2 GiB nominal DDR4 memory
- 16 GB nominal eMMC storage
- FPGA fabric
- Gigabit Ethernet
- PCIe
- GPIO, SPI, I2C, UART and PWM interfaces

## Build

First pass `x86_64-linux` NixOS workstation is used to cross-compile the `riscv64-linux` target.

```bash
nix build .#kernel
nix build '.#kernel^*' -o result-linux
```

## Kernel sources

- Microchip [Linux release](https://github.com/linux4microchip/meta-mchp/releases/tag/linux4microchip+fpga-2025.10): `linux4microchip+fpga-2025.10`
- Microchip [Linux revision](https://github.com/linux4microchip/linux/commit/55905f25281084ccdd0de69b7ca74537ff698124): `55905f25281084ccdd0de69b7ca74537ff698124`
- BeagleBoard [image-builder revision](https://github.com/beagleboard/BeagleV-Fire-ubuntu/commit/c915193427023abcaea5a87648b9d1c6cdc66c0f): `c915193427023abcaea5a87648b9d1c6cdc66c0f`

Nixpkgs dependencies are pinned in `flake.lock`.

## Objectives

- NixOS kernel and device tree builds
- FIT image generation
- minimal headless NixOS
- nix-based generation management and rollback
- integration with nixos-hardware
- declarative Microchip FPGA gateware and hardware/software co-design

> [!CAUTION]
> Experimental project under active development. Kernel and initramfs booting have been validated on physical hardware, but a complete NixOS installation has not yet been tested. Not suitable for production use.
