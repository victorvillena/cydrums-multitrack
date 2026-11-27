# cydrums-multitrack

Builds and checks CyDrums 1.1.84 with multitrack USB audio. The unit then shows up on the computer as a
10-channel input: channels 1-2 carry the stereo mix and channels 3-10 carry drum tracks 1-8 (mono, after the
track level and before the effects). The design, status and test history are in
[cydrums_multitrack/README.md](cydrums_multitrack/README.md).

The tool was extracted from the `smpltrek-re` reverse-engineering repository, together with everything it needs
to run. Docstrings and the design README still mention files that exist only there (`docs/`, `experiments/`,
`analysis/`, `emulator/`).

## Setup

1. Python 3.9 or newer. Only the standard library is used.
2. Build the GNU tic6x binutils into `tic6x/`. This needs curl, tar, a C compiler and make, and takes a few minutes:

       ./toolchain/build_tic6x_binutils.sh

   The script applies `toolchain/patches/binutils-2.42-tic6x-compact-rs.patch`. Each assembled payload must match
   a pinned SHA-256, so a different assembler version may be refused.
3. Download the official `CyDrums_v1.1.84.zip` into `firmware/cydrums/` (see [firmware/README.md](firmware/README.md)).

## Usage

    # Multitrack, High Speed, for a CyDrums (the defaults)
    python3 -B cydrums_multitrack.py build firmware/cydrums/CyDrums_v1.1.84.zip CyDrums.bin

    # The same on top of the sterilised C5 cross-flash image, sealed for a SmplTrek
    python3 -B cydrums_multitrack.py build firmware/cydrums/CyDrums_v1.1.84.zip SmplTrek.bin --target smpltrek

    # Check a candidate image, or print the payload disassembly
    python3 -B cydrums_multitrack.py check firmware/cydrums/CyDrums_v1.1.84.zip SmplTrek.bin --target smpltrek
    python3 -B cydrums_multitrack.py payload

Options: `--mode multitrack|stereo`, `--speed high|full`, `--target cydrums|smpltrek`. The tool never overwrites
a file and never talks to a device. It says whether the exact image it built has been reported to run on a unit.

## Tests

    python3 -B -m unittest discover -s . -p "test_*.py" -v

The synthetic tests always run. The image tests skip unless the firmware and `tic6x/` are both present.

## Layout

| Path | Contents |
|---|---|
| `cydrums_multitrack.py` | the tool |
| `cydrums_multitrack/` | payload sources (`multitrack.s`, `highspeed.s`) and the design README |
| `lib/sonicware_integrity.py` | container parser and CRC verify/reseal |
| `lib/patch_builder.py` | section table, hashing and no-overwrite helpers |
| `lib/crossflash.py` | the C5 sterilised build used by `--target smpltrek` |
| `lib/check_sterilised_cydrums.py` | independent check of that build |
| `lib/palette_swap.py`, `lib/sterilise_lofi.py`, `lib/verified_corpus.json` | `crossflash.py` imports or reads these |
| `toolchain/` | binutils build script and patch |

## Licence

MIT, as in the upstream repository ([LICENSE](LICENSE)). Sonicware firmware is not included.
