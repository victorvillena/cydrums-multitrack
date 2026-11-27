#!/usr/bin/env python3
"""Build and check CyDrums 1.1.84 with multitrack USB audio (unit -> computer: stereo mix + 8 mono tracks).

The patch (payload source: cydrums_multitrack/multitrack.s; design: cydrums_multitrack/README.md) changes, in the
official CyDrums 1.1.84 system image:

  0xC254A680-0xC254A920  672 bytes of the unreferenced usb_audio_read_channels: the payload (four routines)
  0xC25EF988             the usb_composite_start thunk's branch  -> mt_usb_start
  0xC25EF948             the usb_audio_push thunk's branch       -> mt_push
  0xC2549D10, 0xC2549DF0 usb_audio_tx_event's two calls of usb_audio_tx_next -> mt_tx_next
  0xC269D794             TrackSound::VoiceTrack vtable slot 5    -> mt_tap

and reseals the CRCs. --speed high (the default; cydrums_multitrack/highspeed.s, README "High Speed") also changes:

  0xC25453E0-0xC2545880  1184 bytes of the unreferenced usblib host-mode functions: the High Speed payload
  0xC25A6872             the composite init's usb_dcd_init(.., 0) -> (.., 1): HSEN stays set
  0xC25EF988             the usb_composite_start thunk's branch  -> hs_usb_start (which runs mt_usb_start)
  0xC24FC994             GET_DESCRIPTOR(CONFIGURATION)'s tail call of USBDCDConfigDescGetSize -> hs_config_size
  0xC257F828, 0xC257F508 the audio class's calls of USBEndpointDataPut / DataGet -> hs_fifo_put / hs_fifo_get
  0xC269D794             TrackSound::VoiceTrack vtable slot 5    -> hs_tap (mt_tap's faster copy)

so the unit negotiates 480 Mbit/s and its descriptors follow the speed it got; --speed full is the
build without them, byte for byte. --mode is the code toggle, assembled into mt_usb_start: "multitrack"
(default) makes the unit a 10-channel input for the computer (channels 1-2 the stereo mix as today, 3-10 tracks 1-8 after the track
level and before the effects). The computer -> unit stream (2 channels) doesn't fit beside it at full speed, so
it is dropped there; with --speed high it is offered again whenever the link runs at High Speed;
"stereo" keeps the stock 2-in / 2-out interface (every hook branches to the stock code). --target cydrums seals
the image for a CyDrums (family 8, CyDrums seeds); --target smpltrek applies the patch on top of the sterilised
image of session C5 and seals it for a SmplTrek (lib/crossflash.py).

Commands (from the repository root; never overwrites, never touches a device):
  python3 -B cydrums_multitrack.py build firmware/cydrums/CyDrums_v1.1.84.zip OUT.bin \\
      [--mode multitrack|stereo] [--speed high|full] [--target cydrums|smpltrek]
  python3 -B cydrums_multitrack.py check firmware/cydrums/CyDrums_v1.1.84.zip CANDIDATE.bin \\
      [--mode ...] [--speed ...] [--target ...]
  python3 -B cydrums_multitrack.py payload [--mode ...] [--speed ...]   # disassemble the payload

The payload is assembled with the GNU tic6x binutils (tic6x/bin, toolchain/build_tic6x_binutils.sh)
and must match the SHA-256 pinned here for its mode (and speed). A build passing every check says nothing about device
behaviour; images reported working on a unit are listed in RAN_ON_UNIT. Exit codes: 0 success, 1 refused, 2 usage
or I/O error.
"""
import argparse
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE
sys.path.insert(0, str(ROOT / "lib"))
import sonicware_integrity as integrity  # noqa: E402
import patch_builder  # noqa: E402

SOURCE_HASH = "e297d23e98b336d40d3e7445a3c98cf4434e9122824793833970cbba0b6e2155"
SOURCE_SIZE = 0x22A72D
ASM = HERE / "cydrums_multitrack" / "multitrack.s"
HS_ASM = HERE / "cydrums_multitrack" / "highspeed.s"
BINUTILS = ROOT / "tic6x" / "bin"
MODES = {"multitrack": 1, "stereo": 0}
TARGETS = ("cydrums", "smpltrek")

# Images (SHA-256) reported working on a unit, with the report.
RAN_ON_UNIT = {
    "9ae0f26a0d6c66347f186a7a90683a3af9a33ab121464631cb33e57a6d9878ea":
        "multitrack, high speed, on a cross-flashed SmplTrek: reported good on 2026-11-28",
}
SPEEDS = ("full", "high")

CAVE, CAVE_END = 0xC254A680, 0xC254A920
CAVE_HASH = "d9609a8f52cad55a1b9989ab803b4e159bb95be23eb7b48eecfe6408fa73aa76"   # those bytes in the source
EXTERNAL = {"SEND": 0xC257F7E8, "STOCK_PUSH": 0xC254A4E0, "STOCK_TX": 0xC2549C40, "USB_START": 0xC25D562C,
            "SLOT5": 0xC25990D8}
# (address, old word, old target, new symbol, what): four PC-relative branches and one vtable word
BRANCHES = [
    (0xC25EF988, 0x0FCB9590, 0xC25D562C, "mt_usb_start", "usb_composite_start thunk"),
    (0xC25EF948, 0x0EB57410, 0xC254A4E0, "mt_push", "usb_audio_push thunk"),
    (0xC2549D10, 0x2FFFE810, 0xC2549C40, "mt_tx_next", "usb_audio_tx_event: [b0] b usb_audio_tx_next"),
    (0xC2549DF0, 0x1FFFCC13, 0xC2549C40, "mt_tx_next", "usb_audio_tx_event: callp usb_audio_tx_next"),
]
VTABLE_SLOT, VTABLE_OLD = 0xC269D794, 0xC25990D8      # TrackSound::VoiceTrack slot 5

# --speed high. The second space lies between two live entry points: USBHostResume (0xC25453A4, called from
# usbdenum) ends at 0xC25453CB, in the fetch packet whose header is 0xC25453DC; the INDEX helper at 0xC2545898
# (called by USBFIFOConfigSet, 0xC25458C0) starts in the packet at 0xC2545880. Between them are usblib host-mode
# functions that nothing outside them branches to, calls or holds the address of (no data word, no mvk / mvkh
# pair), and that call nothing live.
HS_CAVE, HS_CAVE_END = 0xC25453E0, 0xC2545880
HS_CAVE_HASH = "81b873debb4e54e5a8e9e3bec85b42ab0638561881e30e40f3eb0dec55ac3213"
HS_EXTERNAL = {"CFG_SIZE": 0xC25B49A0, "STOCK_TICK": 0xC25D5564,     # and MT_USB_START from the first payload
               "STOCK_PUT": 0xC2545A68, "STOCK_GET": 0xC2545AC0, "SLOT5": 0xC25990D8}
HS_BRANCHES = [
    (0xC24FC994, 0x01700410, 0xC25B49A0, "hs_config_size",
     "GET_DESCRIPTOR(CONFIGURATION): b USBDCDConfigDescGetSize"),
    (0xC257F828, 0x1F8C4912, 0xC2545A68, "hs_fifo_put", "usb_audio_packet_send: callp USBEndpointDataPut"),
    (0xC257F508, 0x1F8CB813, 0xC2545AC0, "hs_fifo_get", "audio packet read: callp USBEndpointDataGet"),
]
START_THUNK = 0xC25EF988                               # BRANCHES[0]: -> mt_usb_start, or hs_usb_start at High Speed
# (address, old halfword, new halfword, what): a compact instruction in a header-based fetch packet; only its
# constant field changes, so the packet header and the instructions around it stay as they are.
HS_HALFWORDS = [
    (0xC25A6872, 0x0726, 0x2726, "composite init: usb_dcd_init(0, info, 0) -> (0, info, 1), mvk .L1 0,a6 -> 1,a6"),
]
PAYLOAD_HASH = {                                       # SHA-256 of the 672 linked bytes, per mode
    "multitrack": "4ad1e6a8c115b9c39c29c0334125fc16af33d7198f81e80d167e155156a1615a",
    "stereo": "11395056045b6f684be5231b670ec341753fbb884f8ff62dc7c797fe92839c3b",
}
HS_PAYLOAD_HASH = "005ab1277208995f9c7b8ef85c8f92c8adb4485d5e50cc9e2fa0228bd74d8c66"
require = integrity.require


class Refused(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------------------------------------

def tool(name):
    path = BINUTILS / f"tic6x-elf-{name}"
    if not path.exists():
        raise Refused(f"{path.relative_to(ROOT)} is missing: run toolchain/build_tic6x_binutils.sh")
    return str(path)


def link(source, base, entry, defines, external):
    """(raw bytes, {symbol: address}, disassembly) of one assembly file linked at `base`."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, raw = (str(Path(tmp) / n) for n in ("p.o", "p.elf", "p.bin"))
        subprocess.run([tool("as"), "-mlittle-endian", "-march=c674x"]
                       + [f"--defsym={k}={v}" for k, v in defines.items()] + ["-o", obj, str(source)],
                       check=True, capture_output=True, text=True)
        subprocess.run([tool("ld"), "-EL", f"-Ttext={base:#x}", "-e", entry, "-o", elf, obj]
                       + [f"--defsym={k}={v:#x}" for k, v in external.items()],
                       check=True, capture_output=True, text=True)
        subprocess.run([tool("objcopy"), "-O", "binary", "-j", ".text", elf, raw], check=True)
        symbols = {}
        for line in subprocess.run([tool("nm"), elf], check=True, capture_output=True, text=True).stdout.splitlines():
            value, kind, name = line.split()
            if kind in "Tt":
                symbols[name] = int(value, 16)
        listing = subprocess.run([tool("objdump"), "-d", elf], check=True, capture_output=True, text=True).stdout
        return Path(raw).read_bytes(), symbols, listing


def cross_path_conflicts(listing):
    """Execute packets in an objdump listing that read two operands over the same cross path (1X or 2X).

    The C674x has one path from the B register file to the A-side units and one the other way, so at most one
    A-side unit (.L1X, .S1X, .M1X, .D1X) and one B-side unit per execute packet may take a cross operand. GNU as
    accepts more, and c6sim runs it, but on the chip one of the two reads gets the wrong register: hs_tap's first
    build had `add .L2X || mv .S2X`, and the unit played no sound (reported 2026-11-27)."""
    bad, packet = [], []
    for line in listing.splitlines() + [""]:
        m = re.match(r"\s*([0-9a-f]{8}):\s+[0-9a-f]+\s+(.*)$", line)
        if m and "fetch packet header" in m.group(2):
            continue
        if m and m.group(2).startswith("||"):
            packet.append(m.group(2))
            continue
        sides = re.findall(r"\.[LSMD]([12])X\b", " ".join(packet))
        if sides.count("1") > 1 or sides.count("2") > 1:
            bad.append(" ".join(packet))
        packet = [m.group(2)] if m else []
    return bad


def assemble(mode):
    """(payload bytes, {symbol: address}, disassembly) for mode 'multitrack' or 'stereo'."""
    payload, symbols, listing = link(ASM, CAVE, "mt_usb_start", {"MODE": MODES[mode]}, EXTERNAL)
    require(not cross_path_conflicts(listing), f"payload uses a cross path twice: {cross_path_conflicts(listing)}")
    size = CAVE_END - CAVE
    require(len(payload) <= size, f"payload is {len(payload)} bytes; the space is {size}")
    payload += bytes(size - len(payload))      # zero words decode as `nop`; never reached
    for name in ("mt_usb_start", "mt_push", "mt_tx_next", "mt_tap"):
        require(CAVE <= symbols.get(name, 0) < CAVE_END and symbols[name] % 4 == 0, f"{name} not in the code space")
    pinned = PAYLOAD_HASH.get(mode)
    if pinned is not None and patch_builder.digest(payload) != pinned:
        raise Refused(f"the assembled {mode} payload differs from the pinned one (toolchain or source changed)")
    return payload, symbols, listing


def assemble_hs(mt_usb_start):
    """(payload bytes, {symbol: address}, disassembly) of highspeed.s, which calls mt_usb_start at that address."""
    payload, symbols, listing = link(HS_ASM, HS_CAVE, "hs_usb_start", {},
                                     dict(HS_EXTERNAL, MT_USB_START=mt_usb_start))
    require(not cross_path_conflicts(listing), f"High Speed payload uses a cross path twice: "
            f"{cross_path_conflicts(listing)}")
    size = HS_CAVE_END - HS_CAVE
    require(len(payload) <= size, f"High Speed payload is {len(payload)} bytes; the space is {size}")
    payload += bytes(size - len(payload))
    for name in ("hs_usb_start", "hs_config_size", "hs_sof_tick", "hs_fifo_put", "hs_fifo_get", "hs_tap"):
        require(HS_CAVE <= symbols.get(name, 0) < HS_CAVE_END and symbols[name] % 4 == 0,
                f"{name} not in the High Speed code space")
    if HS_PAYLOAD_HASH is not None and patch_builder.digest(payload) != HS_PAYLOAD_HASH:
        raise Refused("the assembled High Speed payload differs from the pinned one (toolchain or source changed)")
    return payload, symbols, listing


def assemble_all(mode, speed):
    """(symbols, [(base, payload, listing)]) for a mode and speed."""
    payload, symbols, listing = assemble(mode)
    parts = [(CAVE, payload, listing)]
    if speed == "high":
        hs, hs_symbols, hs_listing = assemble_hs(symbols["mt_usb_start"])
        symbols = dict(symbols, **hs_symbols)
        parts.append((HS_CAVE, hs, hs_listing))
    return symbols, parts


# ---------------------------------------------------------------------------------------------------------
# Image
# ---------------------------------------------------------------------------------------------------------

def branch_target(word, address):
    """Target of a B / CALLP displacement (cst21 at bits 27..7, relative to the fetch packet)."""
    disp = (word >> 7) & 0x1FFFFF
    disp -= (disp & 0x100000) << 1
    return ((address & ~31) + 4 * disp) & 0xFFFFFFFF


def retarget(word, address, target):
    disp = (target - (address & ~31)) // 4
    require(-(1 << 20) <= disp < (1 << 20) and (target - (address & ~31)) % 4 == 0, "branch out of range")
    return (word & ~(0x1FFFFF << 7)) | ((disp & 0x1FFFFF) << 7)


def layout(data):
    """mmtd image and its sections, after the CRCs and layout were checked by the caller."""
    images = integrity.parse(data)
    require([i.tag for i in images] == ["cmtd", "mmtd"], "requires a system-only update")
    return images[1], patch_builder.sections(data, images[1])


def offset(sections, address, size=4):
    hits = [off + address - base for base, off, length in sections if base <= address and address + size <= base + length]
    require(len(hits) == 1, f"{address:#010x} is not in exactly one loaded section")
    return hits[0]


def check_source(source):
    require(len(source) == SOURCE_SIZE and patch_builder.digest(source) == SOURCE_HASH,
            "source must be the official, unmodified CyDrums 1.1.84 .bin")
    require(all(a == b for _, a, b in integrity.verify(source, "cydrums")), "source CRCs do not verify")


def branches(speed):
    """[(address, old word, old target, new symbol, what)] for a speed."""
    out = [(a, w, t, "hs_usb_start" if speed == "high" and a == START_THUNK else n, what)
           for a, w, t, n, what in BRANCHES]
    return out + (HS_BRANCHES if speed == "high" else [])


def tap(speed):
    """The routine VoiceTrack slot 5 points at: mt_tap, or at High Speed its faster copy hs_tap (highspeed.s)."""
    return "hs_tap" if speed == "high" else "mt_tap"


def halfword(data, sections, address):
    at = offset(sections, address, 2)
    return at, struct.unpack_from("<H", data, at)[0]


def edits(source, mode, speed="full"):
    """[(file offset, old bytes, new bytes, what)] for the patch on the official source."""
    require(speed in SPEEDS, "unknown speed")
    check_source(source)
    _, sections = layout(source)
    symbols, parts = assemble_all(mode, speed)
    out = []
    spaces = {CAVE: (CAVE_END, CAVE_HASH, "payload over usb_audio_read_channels"),
              HS_CAVE: (HS_CAVE_END, HS_CAVE_HASH, "High Speed payload over the usblib host-mode functions")}
    for base, payload, _ in parts:
        end, pinned, what = spaces[base]
        at = offset(sections, base, end - base)
        old = source[at:at + end - base]
        require(patch_builder.digest(old) == pinned, f"unexpected bytes in the code space at {base:#x}")
        out.append((at, old, payload, what))
    for address, old_word, old_target, name, what in branches(speed):
        at = offset(sections, address)
        word = integrity.word(source, at)
        require(word == old_word and branch_target(word, address) == old_target, f"unexpected {what}")
        new = retarget(word, address, symbols[name])
        require(branch_target(new, address) == symbols[name], "retarget failed")
        out.append((at, struct.pack("<I", word), struct.pack("<I", new), f"{what} -> {name}"))
    at = offset(sections, VTABLE_SLOT)
    require(integrity.word(source, at) == VTABLE_OLD, "unexpected VoiceTrack slot 5")
    out.append((at, struct.pack("<I", VTABLE_OLD), struct.pack("<I", symbols[tap(speed)]),
                f"TrackSound::VoiceTrack slot 5 -> {tap(speed)}"))
    for address, old_half, new_half, what in (HS_HALFWORDS if speed == "high" else []):
        at, half = halfword(source, sections, address)
        require(half == old_half, f"unexpected {what}")
        out.append((at, struct.pack("<H", old_half), struct.pack("<H", new_half), what))
    return out


def base_image(source, target):
    """The image the patch goes on: the official file, or the C5 sterilised image for a SmplTrek."""
    if target == "cydrums":
        return source, set()
    import crossflash
    build = next(b for b in crossflash.BUILDS if b.product == "cydrums" and b.target == "smpltrek")
    try:
        sterile, changed = crossflash.sterilise(source, build)
    except crossflash.Refused as error:
        raise Refused(str(error)) from error
    return sterile, set(changed)


def build(source, mode="multitrack", target="cydrums", speed="full"):
    """(output bytes, edits)"""
    require(mode in MODES and target in TARGETS and speed in SPEEDS, "unknown mode, target or speed")
    patch = edits(source, mode, speed)
    base, _ = base_image(source, target)
    data = bytearray(base)
    for at, old, new, _ in patch:
        require(base[at:at + len(old)] == old, "base image differs from the source at a patched field")
        data[at:at + len(new)] = new
    output = integrity.reseal(bytes(data), target)
    check(source, output, mode, target, speed)
    return output, patch


def check(source, candidate, mode="multitrack", target="cydrums", speed="full"):
    """Raise ValueError unless candidate is exactly this patch (mode, target, speed) on the official source."""
    patch = edits(source, mode, speed)
    base, base_changed = base_image(source, target)
    require(len(candidate) == len(source), "length differs from the source")
    checks = integrity.verify(candidate, target)
    require(all(a == b for _, a, b in checks), f"CRCs do not verify for the {target} profile")
    allowed = set(base_changed)
    for image in integrity.parse(candidate):
        allowed |= set(range(image.offset + 8, image.offset + 12))     # the cmtd and mmtd CRC fields
    for at, old, new, what in patch:
        require(candidate[at:at + len(new)] == new, f"{what}: bytes differ from the patch")
        allowed |= set(range(at, at + len(new)))
    changed = [i for i in range(len(source)) if candidate[i] != base[i] and i not in allowed]
    require(not changed, f"{len(changed)} bytes changed outside the patch (first at {changed[:1]})")
    _, sections = layout(candidate)
    symbols, _ = assemble_all(mode, speed)
    for address, _, _, name, what in branches(speed):
        require(branch_target(integrity.word(candidate, offset(sections, address)), address) == symbols[name],
                f"{what} does not reach {name}")
    require(integrity.word(candidate, offset(sections, VTABLE_SLOT)) == symbols[tap(speed)], "vtable slot")
    for address, _, new_half, what in (HS_HALFWORDS if speed == "high" else []):
        require(halfword(candidate, sections, address)[1] == new_half, f"{what}: not patched")
    return patch


# ---------------------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------------------

def read_source(path):
    found = list(integrity.inputs([Path(path)]))
    require(len(found) == 1, f"{path} must hold exactly one update")
    return found[0][1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("build", "check"):
        cmd = sub.add_parser(name)
        cmd.add_argument("source", type=Path, help="official CyDrums_v1.1.84 .zip or .bin")
        cmd.add_argument("file", type=Path, help="output (build) or candidate (check)")
        cmd.add_argument("--mode", choices=MODES, default="multitrack")
        cmd.add_argument("--target", choices=TARGETS, default="cydrums")
        cmd.add_argument("--speed", choices=SPEEDS, default="high")
    cmd = sub.add_parser("payload")
    cmd.add_argument("--mode", choices=MODES, default="multitrack")
    cmd.add_argument("--speed", choices=SPEEDS, default="high")
    args = parser.parse_args(argv)
    try:
        if args.command == "payload":
            _, parts = assemble_all(args.mode, args.speed)
            for base, payload, listing in parts:
                print(listing)
                print(f"{base:#x}: {len(payload)} bytes, SHA-256 {patch_builder.digest(payload)}")
            return 0
        source = read_source(args.source)
        if args.command == "build":
            output, patch = build(source, args.mode, args.target, args.speed)
            patch_builder.write_new([(args.file, output)])
        else:
            patch = check(source, args.file.read_bytes(), args.mode, args.target, args.speed)
            output = args.file.read_bytes()
        for at, old, new, what in patch:
            change = f"{old.hex()} -> {new.hex()}" if len(new) <= 4 else f"{len(new)} bytes"
            print(f"  {at:#09x}: {change}  ({what})")
        print(f"{args.mode}, {args.speed} speed, for the {args.target}: {len(output):,} bytes, "
              f"SHA-256 {patch_builder.digest(output)}")
        report = RAN_ON_UNIT.get(patch_builder.digest(output))
        print(f"This exact image ran on a unit ({report})." if report else
              "Checked offline only; this build has not run on a unit.")
    except (Refused, ValueError, OSError, struct.error, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or ""
        print(f"error: {error} {detail}".strip(), file=sys.stderr)
        return 1 if isinstance(error, (Refused, ValueError)) else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
