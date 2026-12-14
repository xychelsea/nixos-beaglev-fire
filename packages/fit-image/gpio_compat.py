"""Generate a guarded, RAM-only fixup for the default BVF-0.3.0 cape."""

BUS = "/fabric-bus@40000000"
P8 = BUS + "/gpio@41100000"
P9 = BUS + "/gpio@41200000"
VIO = "/soc/gpio@20122000/vio"
VERSION = "BVF-0.3.0-7-gfd28a2c"
# CoreGPIO_P9 has 21 positions. Only seven are connected to I/O buffers.
P9_PADS = {1: 12, 4: 15, 10: 23, 12: 25, 14: 27, 17: 30, 19: 41}
RESERVED = "0 1 2 2 5 5 11 1 13 1 15 2 18 1 20 1"


def gpio_script():
    lines = []

    def require(condition, label):
        lines.append(f"if {condition}; then true; else echo 'GPIO check failed: {label}'; exit 1; fi")

    def expect(node, prop, expected, *, command="value", index=""):
        # The pinned U-Boot prints property sizes in hex and cells as 0x%08X.
        require(f"fdt get {command} bvf_value {node} '{prop}'{index}"
                f" && test \"${{bvf_value}}\" = '{expected}'", prop)

    def size(node, prop, length):
        expect(node, prop, f"{length:x}", command="size")

    def strings(node, prop, values):
        size(node, prop, sum(len(s) + 1 for s in values))
        for i, value in enumerate(values):
            expect(node, prop, value, index=f" {i}")

    def cells(node, prop, values):
        size(node, prop, len(values) * 4)
        for i, value in enumerate(values):
            expect(node, prop, f"0x{value:08X}", index=f" {i}")

    require('test "${no_of_overlays}" = 2', "overlay count")
    strings("/", "compatible", ["beagle,beaglev-fire", "microchip,mpfs"])
    for overlay in ("DEFAULT-CAPE-GATEWARE", "PCIE-M2-GATEWARE"):
        strings("/chosen/overlays", overlay, [VERSION])
    cells(BUS, "#address-cells", [2])
    cells(BUS, "#size-cells", [2])
    cells("/fabric-clk3", "clock-frequency", [50000000])
    require("fdt get value bvf_clk /fabric-clk3 phandle", "fabric clock")
    for node, address, count in ((P8, 0x41100000, 16), (P9, 0x41200000, 21)):
        strings(node, "compatible", ["microchip,core-gpio"])
        strings(node, "status", ["okay"])
        cells(node, "reg", [0, address, 0, 4096])
        cells(node, "ngpios", [count])
        cells(node, "#gpio-cells", [2])
        size(node, "gpio-controller", 0)
        size(node, "clocks", 4)
        require(f'fdt get value bvf_value {node} clocks && test "${{bvf_value}}" = "${{bvf_clk}}"', "clocks")
    strings(P8, "gpio-line-names", [f"P8_{i}" for i in range(31, 47)])
    # U-Boot treats string lists with empty entries as binary cell arrays.
    labels = b"".join((f"P9_{P9_PADS[i]}" if i in P9_PADS else "").encode() + b"\0"
                      for i in range(21))
    cells(P9, "gpio-line-names", [int.from_bytes(labels[i:i+4], "big") for i in range(0, len(labels), 4)])
    for node, state in ((VIO + "-enable-hog", "output-high"), (VIO + "_enable", "output_high")):
        size(node, "gpio-hog", 0)
        cells(node, "gpios", [30, 30])
        strings(node, "line-name", ["VIO_ENABLE"])
        size(node, state, 0)

    # Do not silently replace restrictions imposed by another design.
    lines.append("echo Checking for pre-existing GPIO reservations - two missing properties expected")
    for node in (P8, P9):
        lines.append(f"if fdt get size bvf_size {node} gpio-reserved-ranges; then exit 1; fi")

    # No modifications until every check above succeeds. Keep the original
    # vio-enable-hog and its electrical flags exactly as supplied by Linux.
    require(f"fdt rm {VIO}_enable", "remove duplicate")
    require(f"fdt set {P9} gpio-reserved-ranges '<{RESERVED}>'", "reserve P9 gaps")
    for node in (P8, P9):
        require(f"fdt set {node} compatible microchip,coregpio-rtl-v3", "driver binding")
    lines.append("echo Applied BeagleV Fire GPIO compatibility")
    return "\n".join(lines) + "\n"
