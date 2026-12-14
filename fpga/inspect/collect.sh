#!/usr/bin/env bash
# Read-only collector for a minimal NixOS installation. Send NUL-separated
# key/value pairs so the host can parse the data without a remote Python.
set -euo pipefail
shopt -s nullglob
export LC_ALL=C
root=${1:-}
dt="$root/proc/device-tree"
sys="$root/sys"

emit() { printf '%s\0%s\0' "$1" "$2"; }
if [[ ! -r "$dt/compatible" ]] || ! grep -Fzxq 'beagle,beaglev-fire' "$dt/compatible"; then
    echo 'Expected a BeagleV Fire with a readable /proc/device-tree.' >&2
    exit 1
fi

emit kernel "$(uname -r)"
for bus in "$dt"/fabric*bus@*; do
    [[ -d "$bus" ]] && emit "dt${bus#"$dt"}/" ""
done
for prop in "$dt"/{model,#address-cells} "$dt"/chosen/overlays/* \
    "$dt"/fabric-clk*/{phandle,clock-frequency} \
    "$dt"/fabric*bus@*/{#address-cells,#size-cells,reg,ranges} \
    "$dt"/fabric*bus@*/*@*/{compatible,reg,status,clocks} \
    "$dt"/{soc,fabric*bus@*}/gpio@*/{ngpios,gpio-line-names,gpio-reserved-ranges} \
    "$dt"/{soc,fabric*bus@*}/gpio@*/*/{gpio-hog,gpios,line-name,input,output-high,output-low,output_high,output_low}; do
    [[ -f "$prop" && -r "$prop" ]] || continue
    emit "dt${prop#"$dt"}" "$(od -An -v -tx1 "$prop")"
done

for dev in "$sys"/bus/platform/devices/*; do
    [[ -L "$dev/of_node" ]] || continue
    node=$(readlink -f "$dev/of_node") || continue
    case "$node" in
        */base/fabric*bus@*/*|*/base/soc/gpio@*)
            driver=$(readlink "$dev/driver" || true)
            emit "platform/${node##*/base/}" "${dev##*/}"
            emit "driver/${node##*/base/}" "${driver##*/}"
            ;;
    esac
done
for dev in "$sys"/bus/pci/devices/*; do
    [[ -r "$dev/vendor" && -r "$dev/device" ]] || continue
    driver=$(readlink "$dev/driver" || true)
    emit "pci/${dev##*/}" "$(<"$dev/vendor") $(<"$dev/device") ${driver##*/}"
done
for class in gpio pwm uio fpga_manager fpga_region; do
    dir="$sys/class/$class"
    [[ -r "$dir" && -x "$dir" ]] || continue
    emit "class/$class" present
    for dev in "$dir"/*; do
        [[ -d "$dev" ]] || continue
        name=''
        for attr in name label; do
            if [[ -r "$dev/$attr" ]]; then
                name=$(cat "$dev/$attr" 2>/dev/null || true)
                break
            fi
        done
        emit "class/$class/${dev##*/}" "$name"
        if [[ $class == pwm && -r "$dev/npwm" && -L "$dev/device/of_node" ]]; then
            node=$(readlink -f "$dev/device/of_node") || continue
            emit "pwm/${node##*/base/}" "$(<"$dev/npwm")"
        fi
    done
done
if [[ -r "$root/proc/config.gz" ]]; then
    config=$(gzip -dc "$root/proc/config.gz" | grep -E '^(# )?CONFIG_(FPGA(_[A-Z0-9_]+)?|UIO(_[A-Z0-9_]+)?|GPIO_(POLARFIRE_SOC|MCHP.*)|PWM_MICROCHIP_CORE|PCIE_MICROCHIP_HOST)(=| is not set$)' || true)
    emit config "$config"
fi
