#!/usr/bin/env python3
"""Compose explicitly selected Orange Pi Zero 3W header overlays on the host."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile


OVERLAYS = Path(__file__).resolve().parent.parent / "board" / "header-overlays"
DTB_NAME = "sun60i-a733-orangepi-zero3w.dtb"
PROTECTED_PINS = {
    "console UART0": {"PB9", "PB10"},
    "Bluetooth UART1": {"PG6", "PG7", "PG8", "PG9"},
    "Wi-Fi and Bluetooth control": {"PG0", "PG1", "PG2", "PG3", "PG4", "PG5",
                                      "PM0", "PM1", "PM2"},
    "fan": {"PD5"},
    "USB-C control": {"PL7", "PL9", "PL12", "PL13"},
    "PMIC": {"PL0", "PL1"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parse_fdt(data):
    """Return raw node properties and the memory reservation map for comparison."""
    require(len(data) >= 40, "Truncated FDT header")
    magic, total, structure, strings, reserve, version, _, _, strings_size, size = \
        struct.unpack_from(">10I", data)
    require(magic == 0xD00DFEED and version >= 17 and 40 <= total <= len(data),
            "Expected a version 17 or newer flattened device tree")
    require(structure + size <= total and strings + strings_size <= total,
            "FDT blocks exceed the blob")
    names = data[strings:strings + strings_size]
    nodes, stack = {}, []
    offset, end = structure, structure + size
    while offset < end:
        token, = struct.unpack_from(">I", data, offset)
        offset += 4
        if token == 1:
            stop = data.index(b"\0", offset, end)
            stack.append(data[offset:stop].decode())
            nodes["/" + "/".join(stack[1:])] = {}
            offset = (stop + 4) & ~3
        elif token == 2:
            require(bool(stack), "Unbalanced FDT node")
            stack.pop()
        elif token == 3:
            length, name_offset = struct.unpack_from(">II", data, offset)
            offset += 8
            require(bool(stack) and offset + length <= end, "Invalid FDT property")
            name = names[name_offset:names.index(b"\0", name_offset)].decode()
            nodes["/" + "/".join(stack[1:])][name] = data[offset:offset + length]
            offset = (offset + length + 3) & ~3
        elif token == 4:
            continue
        elif token == 9:
            require(not stack, "Unclosed FDT node")
            break
        else:
            raise ValueError(f"Invalid FDT token {token}")
    else:
        raise ValueError("Missing FDT end marker")
    offset = reserve
    while offset + 16 <= total:
        address, length = struct.unpack_from(">QQ", data, offset)
        offset += 16
        if address == 0 and length == 0:
            return nodes, data[reserve:offset]
    raise ValueError("Unterminated memory reservation map")


def strings(value):
    return value.rstrip(b"\0").decode().split("\0")


def string_property(values):
    return b"".join(value.encode() + b"\0" for value in values)


def enabled(nodes, path):
    while True:
        if strings(nodes[path].get("status", b"okay\0"))[0] not in ("ok", "okay"):
            return False
        if path == "/":
            return True
        path = path.rsplit("/", 1)[0] or "/"


def symbols(nodes):
    require("/__symbols__" in nodes, "Base DTB needs symbols (dtc -@)")
    return {name: strings(value)[0] for name, value in nodes["/__symbols__"].items()}


def pin_groups(nodes, path, index=0):
    handles = {struct.unpack(">I", props["phandle"])[0]: node
               for node, props in nodes.items() if "phandle" in props}
    cells = nodes[path].get(f"pinctrl-{index}", b"")
    require(len(cells) % 4 == 0, f"Invalid pinctrl-0 on {path}")
    result = []
    for offset in range(0, len(cells), 4):
        handle, = struct.unpack_from(">I", cells, offset)
        require(handle in handles, f"Unresolved pinctrl handle on {path}")
        result.append(handles[handle])
    return result


def controller_pins(nodes, path):
    return {pin for group in pin_groups(nodes, path)
            for pin in strings(nodes[group].get("pins", b"\0")) if pin}


def owned_pins(nodes, path):
    names = strings(nodes[path].get("pinctrl-names", b"default\0"))
    clock_ids = set()
    if any(re.fullmatch(r"mclk\d+-default", name) for name in names):
        # VIN selects a named MCLK state for each enabled sensor, not pinctrl-0.
        for child, properties in nodes.items():
            if child.startswith(path + "/") and enabled(nodes, child):
                for prop, value in properties.items():
                    if re.fullmatch(r"sensor\d+_mclk_id", prop):
                        require(len(value) == 4, f"Invalid sensor clock ID: {child}")
                        clock_ids.add(struct.unpack(">I", value)[0])
    groups = []
    for index, name in enumerate(names):
        if "sleep" in name or name == "idle":
            continue
        match = re.fullmatch(r"mclk(\d+)-default", name)
        if match and int(match[1]) not in clock_ids:
            continue
        groups.extend(pin_groups(nodes, path, index))
    return {pin for group in groups
            for pin in strings(nodes[group].get("pins", b"\0")) if pin}


def gpio_pins(nodes, path):
    controllers = {props["phandle"]: props for props in nodes.values()
                   if "gpio-controller" in props and "phandle" in props
                   and props.get("#gpio-cells") == struct.pack(">I", 3)}
    result = set()
    for value in nodes[path].values():
        if len(value) < 16 or len(value) % 16 or value[:4] not in controllers:
            continue
        for offset in range(0, len(value), 16):
            if value[offset:offset + 4] not in controllers:
                break
            bank, pin = struct.unpack_from(">II", value, offset + 4)
            controller = controllers[value[offset:offset + 4]]
            if b"allwinner,sun60iw2-r-pinctrl\0" in controller.get("compatible", b""):
                bank += 11
            if bank < 26 and pin < 32:
                result.add(f"P{chr(65 + bank)}{pin}")
    return result


def changes_for(nodes, selected, interfaces):
    syms = symbols(nodes)
    changes = {}
    claimed = {}
    selected_paths = set()
    for name in selected:
        item = interfaces[name]
        pins = set(item["pins"])
        for role, protected in PROTECTED_PINS.items():
            overlap = sorted(pins & protected)
            require(not overlap, f"{name} overlaps preserved {role}: {', '.join(overlap)}")
        for pin in pins:
            require(pin not in claimed, f"{name} conflicts with {claimed.get(pin)} on {pin}")
            claimed[pin] = name
        symbol = item["controller"]
        require(symbol in syms, f"Missing controller symbol {symbol}")
        path = syms[symbol]
        selected_paths.add(path)
        require(enabled(nodes, path.rsplit("/", 1)[0] or "/"),
                f"Disabled parent of {symbol}")
        changes[(path, "status")] = b"okay\0"
        for group, values in item.get("remap", {}).items():
            require(group in syms, f"Missing pin group symbol {group}")
            changes[(syms[group], "pins")] = string_property(values)
        if item.get("remap"):
            children = [node for node, props in nodes.items()
                        if node.rsplit("/", 1)[0] == path and "compatible" in props
                        and enabled(nodes, node)]
            require(not children, f"Cannot remap {symbol} with enabled devices: {children}")
        if name == "spi3":
            for chip_select in (0, 1):
                child = f"{path}/spidev@{chip_select}"
                require(child in nodes and
                        nodes[child].get("compatible") == b"rohm,dh2228fv\0" and
                        nodes[child].get("reg") == struct.pack(">I", chip_select) and
                        strings(nodes[child].get("status", b"okay\0"))[0] in ("okay", "ok"),
                        f"Expected existing spidev chip select {chip_select}, not another peripheral")
    expected = {path: dict(props) for path, props in nodes.items()}
    for (path, prop), value in changes.items():
        expected[path][prop] = value
    for name in selected:
        item = interfaces[name]
        path = syms[item["controller"]]
        require(controller_pins(expected, path) == set(item["pins"]),
                f"{name} pinctrl does not match the documented header pins")
        for group in pin_groups(expected, path):
            require(strings(expected[group].get("function", b"\0")) == [item["function"]],
                    f"Unexpected pin function for {name}: {group}")
    for path in expected:
        if path in selected_paths or not enabled(expected, path):
            continue
        overlap = set(claimed) & (owned_pins(expected, path) | gpio_pins(expected, path))
        require(not overlap,
                f"Selected pins {', '.join(sorted(overlap))} already used by enabled {path}")
    return changes, expected


def compose(base, output, selected, dtc="dtc", fdtoverlay="fdtoverlay"):
    manifest = json.loads((OVERLAYS / "interfaces.json").read_text())
    interfaces = manifest["interfaces"]
    require(len(selected) == len(set(selected)), "Duplicate interface selection")
    unknown = set(selected) - interfaces.keys()
    require(not unknown, f"Unknown header interfaces: {', '.join(sorted(unknown))}")
    selected = [name for name in interfaces if name in selected]
    require(not output.exists(), f"Output directory already exists: {output}")
    require(output.parent.is_dir(), f"Output parent does not exist: {output.parent}")
    data = base.read_bytes()
    nodes, reservations = parse_fdt(data)
    require(manifest["compatible"] in strings(nodes["/"].get("compatible", b"\0")),
            "Base DTB is not an Orange Pi Zero 3W")
    changes, expected = changes_for(nodes, selected, interfaces)
    with tempfile.TemporaryDirectory(prefix=".header-", dir=output.parent) as directory:
        staging = Path(directory)
        compiled = []
        for name in selected:
            source = OVERLAYS / (name + ".dtso")
            target = staging / (name + ".dtbo")
            subprocess.run([dtc, "-@", "-I", "dts", "-O", "dtb", "-o", str(target),
                            str(source)], check=True)
            compiled.append(target)
        final = staging / DTB_NAME
        if compiled:
            subprocess.run([fdtoverlay, "-i", str(base), "-o", str(final),
                            *map(str, compiled)], check=True)
        else:
            final.write_bytes(data)
        actual, actual_reservations = parse_fdt(final.read_bytes())
        require(actual == expected,
                "Composed DTB changed properties beyond the selected header configuration")
        require(actual_reservations == reservations, "Memory reservation map changed")
        receipt = {
            "compatible": manifest["compatible"],
            "selected": selected,
            "base_sha256": hashlib.sha256(data).hexdigest(),
            "dtb_sha256": hashlib.sha256(final.read_bytes()).hexdigest(),
            "interface_manifest_sha256": hashlib.sha256(
                (OVERLAYS / "interfaces.json").read_bytes()).hexdigest(),
            "interfaces": {name: interfaces[name] for name in selected},
            "overlay_source_sha256": {name: hashlib.sha256(
                (OVERLAYS / (name + ".dtso")).read_bytes()).hexdigest() for name in selected},
            "overlay_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in compiled},
            "changes": [{"path": path, "property": prop, "value": strings(value)}
                        for (path, prop), value in changes.items()
                        if nodes[path].get(prop) != value],
            "other_properties_and_memory_reservations_unchanged": True,
        }
        (staging / "header-selection.json").write_text(json.dumps(receipt, indent=2) + "\n")
        # Reserve a new output directory so concurrent work cannot be overwritten.
        output.mkdir()
        for path in staging.iterdir():
            shutil.move(str(path), output / path.name)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interfaces", nargs="*", help="explicit interface names; none preserves the base")
    parser.add_argument("--base", type=Path, help="unmodified, symbol-bearing board DTB")
    parser.add_argument("--output-dir", type=Path, help="new directory for the composed DTB and selection manifest")
    parser.add_argument("--dtc", default="dtc")
    parser.add_argument("--fdtoverlay", default="fdtoverlay")
    parser.add_argument("--list", action="store_true", help="list available selections without reading hardware")
    args = parser.parse_args()
    if args.list:
        for name, item in json.loads((OVERLAYS / "interfaces.json").read_text())["interfaces"].items():
            print(f"{name}: {item['description']}")
        return
    if args.base is None or args.output_dir is None:
        parser.error("--base and --output-dir are required")
    result = compose(args.base.resolve(), args.output_dir.absolute(), args.interfaces,
                     args.dtc, args.fdtoverlay)
    print(f"Selected: {', '.join(result['selected']) or '(none)'}")
    print(f"DTB: {args.output_dir / DTB_NAME}")
    print(f"SHA256: {result['dtb_sha256']}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, subprocess.CalledProcessError) as error:
        print(f"Header configuration failed: {error}", file=sys.stderr)
        sys.exit(1)
