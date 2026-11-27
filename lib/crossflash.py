#!/usr/bin/env python3
"""crossflash.py -- build a sterilised cross-flash image in one step.

Three commands:

  list                       what can be built, and for which device
  verify FILE [FILE ...]     say what each update file is: an official release, one of this tool's builds,
                             or a modified/unknown file
  build FIRMWARE --target T  check the official FIRMWARE, patch it for device T, check the result, and write
                             it under the name device T looks for on the card

Examples (from the repository root):

  python3 -B lib/crossflash.py list
  python3 -B lib/crossflash.py verify firmware/cydrums/CyDrums_v1.1.84.zip
  python3 -B lib/crossflash.py build firmware/cydrums/CyDrums_v1.1.84.zip --target smpltrek
  python3 -B lib/crossflash.py verify work/crossflash/cydrums-1.1.84-for-smpltrek/SmplTrek.bin

What "build" does, and refuses to do otherwise:

  1. The source must be the exact official release the patch was written for (SHA-256 pinned), with valid
     CRCs under its own product's seeds.
  2. "Sterilise": the first two instructions of the foreign app's settings_save become
     `mvk .L1 0,a4; bnop .S2 b3,5`, so it returns at once and can never erase or program the target's
     settings flash (docs/01-platform-map.md, "Where the patch has to fit").
  3. The family word becomes the target's, and both CRCs are resealed with the target's seeds.
  4. The result is checked by the per-product tool in lib/ and must be byte-identical to the image
     that already ran on a unit (session C3 or C5). Anything else is refused; nothing is written.

It never overwrites a file and never touches a device. Only the combinations shown by "list" are supported.
For a header-only rewrap without the patch (never installed on a unit) see lib/palette_swap.py.

Exit codes: 0 success, 1 refused or verification failed, 2 usage or I/O error.
"""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import sonicware_integrity as integrity  # noqa: E402
import palette_swap  # noqa: E402
import patch_builder  # noqa: E402
import sterilise_lofi  # noqa: E402
import check_sterilised_cydrums  # noqa: E402

DEVICES = {key: palette_swap.DEVICES[key] for key in ("smpltrek", "lofi12", "cydrums")}
# --target values; the internal keys are the CRC profile names of lib/sonicware_integrity.py
CLI_NAMES = {"smpltrek": "smpltrek", "lofi12": "lofi12xt", "cydrums": "cydrums"}
FROM_CLI = {cli: key for key, cli in CLI_NAMES.items()}
FAMILY_OFFSET = 0x10
OLD_ENTRY = bytes.fromhex("f7367795")   # stw .D2T2 b13,*b15--(8); stdw .D2T2 b11:b10,*b15--(8)
NEW_ENTRY = bytes.fromhex("2606efa1")   # mvk .L1 0,a4; bnop .S2 b3,5
HEADER = 0xEBC00050                     # compact fetch-packet header right after the entry; must stay
RESTORE = {"smpltrek": ("SmplTrek 3.2.174", ROOT / "firmware" / "smpltrek" / "SmplTrek v3.2.174.zip",
                        "3b6848b0f041bcf23c73d4b0357d2f3d6dc9e7e03752b32ff7322e91e6814e53")}
CORPUS = ROOT / "lib" / "verified_corpus.json"


class Refused(Exception):
    """The input is understood but is not something this tool will build from."""


@dataclass(frozen=True)
class Build:
    product: str            # the firmware's own device
    version: str
    target: str             # the device it is built for
    source_sha256: str      # the official extracted .bin
    entry: int              # settings_save
    entry_offset: int       # its file offset, re-derived from the section table on every build
    tested_sha256: str      # the image that ran on a unit; the build must reproduce it exactly
    session: str
    card_notes: tuple = ()

    @property
    def name(self):
        return f"{CLI_NAMES[self.product]}-{self.version}-for-{CLI_NAMES[self.target]}"


BUILDS = [
    Build("lofi12", "1.5.205", "smpltrek",
          "a8bffa65919c0a2d4ff2ce77d16301551af4d2964497b8804deed49ce4198026", 0xC2C8B0F8, 0x11FAC4,
          "67d8a6b07f84b32ab987a4dc07bb0def5370c0074d95d0128724d13f4c7ea2fb",
          "C3 (experiments/sessions/C3-crossflash.md)",
          ("The Lofi app may create its own folders on any card it sees: use a spare card.",)),
    Build("cydrums", "1.1.84", "smpltrek",
          "e297d23e98b336d40d3e7445a3c98cf4434e9122824793833970cbba0b6e2155", 0xC24C4458, 0xACBF8,
          "da1b34acc92fbb80bb55ca6fde418ae00f708f96902e8883daa0bae6399f2f44",
          "C5 (experiments/sessions/C5-crossflash-cydrums.md)",
          ("CyDrums needs its sounds: unzip Sonicware's CyDrums_folder.zip and copy the `CyDrums` folder to the "
           "top level of card A. Without it CyDrums shows only a 'download files' page.",
           "CyDrums writes to that card in normal use: use a spare card, never the SmplTrek card.")),
]


def label(key):
    return DEVICES[key]["label"].removeprefix("Sonicware ")


# --------------------------------------------------------------------------
# Identifying a file
# --------------------------------------------------------------------------

def read_update(path):
    found = list(integrity.inputs([Path(path)]))
    if len(found) != 1:
        raise Refused(f"{path} holds {len(found)} update files; give one")
    return found[0][1]


def known_releases():
    try:
        return {entry["sha256"]: entry["source"] for entry in json.loads(CORPUS.read_text())}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def sealed_for(data):
    """The device whose family word and seeds both fit, and the mmtd image; None if none fits."""
    images = integrity.parse(data)
    family = integrity.word(data, FAMILY_OFFSET)
    for key in DEVICES:
        if integrity.FAMILY_WORD[key] != family:
            continue
        try:
            checks = integrity.verify(data, key)
        except ValueError:   # e.g. a content image under a profile without a pmtd seed
            continue
        if all(stored == calculated for _, stored, calculated in checks):
            return key, images[-1]
    return None, images[-1]


def describe(data):
    """Return (kind, lines). kind is 'official', 'build' or 'unknown'."""
    sha = patch_builder.digest(data)
    for build in BUILDS:
        if sha == build.tested_sha256:
            return "build", [f"sterilised {label(build.product)} {build.version} for the {label(build.target)}",
                             f"identical to the image run on a unit in session {build.session}"]
    sealed, mmtd = sealed_for(data)
    version = ".".join(map(str, mmtd.version))
    entry = integrity.word(data, mmtd.offset + 28)
    payload = next((key for key, low, high in palette_swap.PAYLOAD_RANGES if low <= entry < high), None)
    if sealed is None:
        return "unknown", [f"system {version}: CRCs do not verify for any of {', '.join(map(label, DEVICES))}",
                           "a damaged download, a modified file, or another product"]
    if payload is not None and payload != sealed:
        return "unknown", [f"sealed for the {label(sealed)} but its code is {label(payload)} {version}",
                           "a converted or modified file, not one of this tool's builds"]
    corpus = known_releases().get(sha)
    lines = [f"official {label(sealed)} update, system {version}, CRCs valid"]
    lines.append(f"matches the analysed release {corpus}" if corpus
                 else "CRCs are valid but this exact file is not in lib/verified_corpus.json")
    available = [b for b in BUILDS if b.source_sha256 == sha]
    lines += [f"can be built for: {', '.join(label(b.target) for b in available)}"] if available else []
    for target, (restore, _, restore_sha) in RESTORE.items():
        if sha == restore_sha:
            lines.append(f"this is the restore file for a {label(target)}: keep it on a separate card (card B)")
    return ("official" if corpus else "unknown"), lines


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------

def find_build(source, target):
    sha = patch_builder.digest(source)
    for build in BUILDS:
        if build.source_sha256 == sha and build.target == target:
            return build
    supported = "\n".join(f"  {label(b.product)} {b.version} -> {label(b.target)}" for b in BUILDS)
    kind, lines = describe(source)
    if kind != "official":
        raise Refused(f"start from the official download; this file is: {'; '.join(lines)}")
    sealed, mmtd = sealed_for(source)
    what = f"{label(sealed)} {'.'.join(map(str, mmtd.version))}"
    if sealed == target:
        raise Refused(f"{what} is already firmware for the {label(target)}; there is nothing to build")
    if any(b.source_sha256 == sha for b in BUILDS):
        raise Refused(f"no sterilised build of {what} for the {label(target)}. Supported:\n{supported}")
    raise Refused(f"{what} is not a source this tool can patch (only these exact official releases):\n{supported}"
                  "\nRun 'verify' on the file to see what it is.")


def sterilise(source, build):
    """Return the patched image; raise Refused unless every check passes."""
    try:
        if patch_builder.digest(source) != build.source_sha256:
            raise Refused("source is not the official release this build is for")
        checks = integrity.verify(source, build.product)
        if not all(stored == calculated for _, stored, calculated in checks):
            raise Refused(f"source CRCs do not verify as {label(build.product)}")
        images = [item[0] for item in checks]
        if [i.tag for i in images] != ["cmtd", "mmtd"]:
            raise Refused("source must be a system-only update")
        hits = [off + build.entry - base for base, off, size in patch_builder.sections(source, images[1])
                if base <= build.entry and build.entry + 8 <= base + size]
        if hits != [build.entry_offset]:
            raise Refused(f"settings_save does not map to file offset {build.entry_offset:#x}")
        at = build.entry_offset
        if source[at:at + 4] != OLD_ENTRY or integrity.word(source, at + 4) != HEADER:
            raise Refused("unexpected bytes at settings_save")
        if source.count(source[at:at + 8]) != 1:
            raise Refused("settings_save entry bytes are not unique in the source")

        data = bytearray(source)
        data[at:at + 4] = NEW_ENTRY
        struct.pack_into("<I", data, FAMILY_OFFSET, integrity.FAMILY_WORD[build.target])
        output = integrity.reseal(bytes(data), build.target)

        if not all(stored == calculated for _, stored, calculated in integrity.verify(output, build.target)):
            raise Refused("output CRCs do not verify for the target")
        allowed = set(range(at, at + 4)) | set(range(FAMILY_OFFSET, FAMILY_OFFSET + 4))
        for image in images:
            allowed |= set(range(image.offset + 8, image.offset + 12))
        changed = [i for i in range(len(source)) if source[i] != output[i]]
        if not set(changed) <= allowed:
            raise Refused("bytes outside the patch changed")
        cross_check(source, output, build)
        if patch_builder.digest(output) != build.tested_sha256:
            raise Refused(f"output differs from the image tested in session {build.session}")
        return output, changed
    except ValueError as error:   # raised by the integrity / per-product checkers
        raise Refused(str(error)) from error


def cross_check(source, output, build):
    """The per-product tool in lib/ must agree, independently of the code above."""
    if build.product == "lofi12":
        if sterilise_lofi.build(source)[0] != output:
            raise Refused("lib/sterilise_lofi.py builds a different image")
    elif build.product == "cydrums":
        check_sterilised_cydrums.check(source, output)   # raises ValueError on any deviation


def restore_status(target):
    if target not in RESTORE:
        return f"the official {label(target)} update"
    name, path, sha = RESTORE[target]
    try:
        ok = path.exists() and patch_builder.digest(read_update(path)) == sha
    except (OSError, ValueError, Refused):
        ok = False
    rel = path.relative_to(ROOT)
    return (f"{name} ({rel}, verified)" if ok else
            f"{name}  ** NOT FOUND or not the official file at {rel} -- download it before you flash **")


def print_install_steps(build, output):
    sd_name = DEVICES[build.target]["sd_name"]
    print(f"""
Next steps
  Card A (spare FAT32 card): {output} at the top level, named exactly {sd_name}.""")
    for note in build.card_notes:
        print(f"    - {note}")
    print(f"""  Card B (recovery):         {restore_status(build.target)}
  Flash: card A in, hold HOME and power on -> BOOT MODE -> SYSTEM UPDATE.
         Continue only if the only line is `SYSTEM: V<current> -> V{build.version}`; otherwise press CLR.
  Restore: card B in, HOME + power -> SYSTEM UPDATE. Tested only on BOOT 1.0.17.
  While the foreign app runs: never use its firmware update, format, card-reader mode or factory reset, and
  never insert card B or your {label(build.target)} card.
  Flashing is at your own risk; this tool only checks bytes, not device behaviour.""")


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_list(args):
    print("Sterilised cross-flash builds (each reproduces an image that ran on a unit):\n")
    for b in BUILDS:
        print(f"  {label(b.product)} {b.version}  ->  {label(b.target)}   "
              f"--target {CLI_NAMES[b.target]}   (session {b.session.split()[0]})")
    print("\nTarget names: " + ", ".join(f"{CLI_NAMES[key]} ({label(key)})" for key in DEVICES))
    return 0


def cmd_verify(args):
    status = 0
    for path in args.files:
        print(path)
        try:
            kind, lines = describe(read_update(path))
        except (Refused, ValueError, OSError, struct.error) as error:
            kind, lines = "unknown", [f"not a readable update: {error}"]
        for line in lines:
            print(f"  {line}")
        print(f"  => {'OK' if kind != 'unknown' else 'NOT VERIFIED'}")
        status |= kind == "unknown"
    return status


def cmd_build(args):
    source = read_update(args.firmware)
    build = find_build(source, FROM_CLI[args.target])
    print(f"Source : official {label(build.product)} {build.version} (SHA-256 {build.source_sha256[:16]}...), "
          "CRCs valid")
    output, changed = sterilise(source, build)
    out_dir = args.out_dir or ROOT / "work" / "crossflash" / build.name
    path = out_dir / DEVICES[build.target]["sd_name"]
    if path.exists():
        raise Refused(f"{path} already exists; move it away or pass --out-dir (nothing was overwritten)")
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_builder.write_new([(path, output)])
    print(f"Patch  : settings_save {build.entry:#010x} @ {build.entry_offset:#x}: {OLD_ENTRY.hex()} -> "
          f"{NEW_ENTRY.hex()} (returns at once; cannot write settings flash)")
    print(f"Target : {label(build.target)} (family word {integrity.FAMILY_WORD[build.target]}, CRCs resealed)")
    print(f"Checked: {len(changed)} bytes differ from the official file; identical to the image tested in "
          f"session {build.session.split()[0]}")
    print(f"Wrote  : {path} ({len(output):,} bytes)")
    print(f"SHA-256: {patch_builder.digest(output)}")
    print_install_steps(build, path)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="crossflash.py", description=__doc__.split("\n\n")[0],
                                     epilog="Run 'crossflash.py COMMAND --help' for each command's options.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("list", help="show what can be built and for which target")
    sub = commands.add_parser("verify", help="say what each update file is (official, a build, or unknown)")
    sub.add_argument("files", nargs="+", type=Path, metavar="FILE", help="update .bin or official .zip")
    sub = commands.add_parser("build", help="verify the official firmware, patch it for the target, write it",
                              description="Verify FIRMWARE, sterilise it for --target, check the result "
                                          "and write it. Never overwrites.")
    sub.add_argument("firmware", type=Path, metavar="FIRMWARE", help="official update .zip or .bin, unmodified")
    sub.add_argument("--target", required=True, choices=list(FROM_CLI),
                     help="the device you will flash it to")
    sub.add_argument("--out-dir", type=Path, metavar="DIR",
                     help="folder for the output (default work/crossflash/<product>-<version>-for-<target>/); "
                          "the file name is always the one the target looks for on the card")
    args = parser.parse_args(argv)
    try:
        return {"list": cmd_list, "verify": cmd_verify, "build": cmd_build}[args.command](args)
    except Refused as reason:
        print(f"Refused: {reason}\nNothing was written.", file=sys.stderr)
        return 1
    except (OSError, ValueError, struct.error) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
