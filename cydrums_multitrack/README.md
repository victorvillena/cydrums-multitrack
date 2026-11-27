# Multitrack USB audio for CyDrums 1.1.84

A patch to the official CyDrums 1.1.84 system image. In multitrack mode the unit appears to the computer as a
10-channel, 16-bit, 48 kHz audio input:

| Channels | Signal |
|---|---|
| 1-2 | the stereo mix, L and R: the same signal the stock stream sends (after the effects and the master stage) |
| 3-10 | drum tracks 1-8, one mono channel each: (L + R) / 2 of the track after its track level, before every effect, converted from the engine's 32 kHz to 48 kHz as the stock converts the mix |

The computer → unit stream (the stock interface 1: 2 channels, played by the USB track) depends on the link speed:
- **High Speed** (`--speed high` on a 480 Mbit/s link): offered beside the 10-channel input, as in the stock
  firmware ("Computer → unit at High Speed" below).
- **Full Speed** (`--speed full`, or a High Speed build on a full-speed link): not offered. The two streams
  together don't fit in the full-speed periodic budget (915 of 900 µs, see the feasibility section in
  `docs/01-platform-map.md`).

A code toggle selects the mode, and a UI toggle can be added later (see "The toggle" below).

**Status.** The multitrack High Speed image for a cross-flashed SmplTrek (`9ae0f26a…78ea`) runs clean on a
SmplTrek, with both streams in use. This is the build to use; the build command is under "Building". The other
builds are built, checked offline and simulated, but haven't run on a unit in their current form. No CyDrums
build has run on a CyDrums.

## Building

From the repository root. You need the official update in `firmware/cydrums/` and the GNU tic6x binutils
(`tools/toolchain/build_tic6x_binutils.sh`).

```sh
python3 -B tools/patches/cydrums_multitrack.py build firmware/cydrums/CyDrums_v1.1.84.zip work/multitrack/CyDrums.bin
python3 -B tools/patches/cydrums_multitrack.py check firmware/cydrums/CyDrums_v1.1.84.zip work/multitrack/CyDrums.bin
python3 -B tools/patches/cydrums_multitrack.py payload          # the linked payload, disassembled
```

The multitrack High Speed image for a cross-flashed SmplTrek (copy it to the card as `SmplTrek.bin`):

```sh
python3 -B tools/patches/cydrums_multitrack.py build firmware/cydrums/CyDrums_v1.1.84.zip \
    work/multitrack/SmplTrek.bin --target smpltrek
```

Options for `build` and `check` (`payload` takes `--mode` and `--speed`):
- `--mode multitrack` (the default) or `--mode stereo`.
- `--speed high` (the default): the unit negotiates 480 Mbit/s ("High Speed" below). It works with either mode.
  `--speed full`: the unit stays at 12 Mbit/s and only the multitrack payload is added.
- `--target cydrums` (the default): a CyDrums image, family 8, sealed with the CyDrums seeds.
- `--target smpltrek`: the patch on top of the sterilised SmplTrek image of `tools/crossflash.py`, sealed for the
  SmplTrek. The card notes and recovery steps of `crossflash.py build` apply.

The tool refuses any source other than the official file (SHA-256 pinned). It also refuses a payload that doesn't
reassemble to the SHA-256 pinned for its mode, or that has an execute packet using one cross path twice (see
"Cross paths" below), and it never overwrites a file. `check` requires the candidate to be this exact patch on the
official source: every byte outside the patch and the CRC fields must be unchanged, every repointed branch must
reach its routine, and the CRCs must verify for the target. With the tic6x binutils 2.42 build of
`tools/toolchain`:

| Build | SHA-256 |
|---|---|
| multitrack, cydrums | `33deb6c041bd33a98fb46a61213fcd899d67976881015e2e800913bd683ec6a4` |
| stereo, cydrums | `d892543ca9b79e542d95d0a57db214152c0e6a3ad602d439c53254b262cebcf0` |
| multitrack, smpltrek | `100657b05f8c411c78db9429193516a1209687f0d00290caa3bd8875aed0d251` |
| stereo, smpltrek | `f85e29fb63cd136017d9457569e6a4a0b6e65e9d8889aceb5d65ae4bd9880b69` |
| multitrack, high speed, cydrums | `c45e8cab9a4be9924e1265c96c0b0535f983b736860f365abe04b49db43a0af3` |
| stereo, high speed, cydrums | `1564ee0a196a136d730413b7662548371c592464e2092ed2c136d6a42467917d` |
| multitrack, high speed, smpltrek | `9ae0f26a0d6c66347f186a7a90683a3af9a33ab121464631cb33e57a6d9878ea` |
| stereo, high speed, smpltrek | `09ddaa2c48f435463a6a7746daf5e436fe52de30caa1079b54fa5fb580014d00` |

Both modes share the High Speed payload. In stereo mode its new code doesn't run: the descriptor is the stock one
with only the High Speed fields, the FIFO loads branch to the stock functions, and `hs_tap` returns after the
stock slot 5, as `mt_tap` does.

## What changes in the image

| Address | File offset | Stock | Patched |
|---|---|---|---|
| `0xC254A680`-`0xC254A920` | `0x132E20` | 672 bytes of `usb_audio_read_channels` (unreferenced) | the payload, `multitrack.s` |
| `0xC25EF988` | `0x1D8128` | thunk: `b usb_composite_start` | `b mt_usb_start` |
| `0xC25EF948` | `0x1D80E8` | thunk: `b usb_audio_push` | `b mt_push` |
| `0xC2549D10` | `0x1324B0` | `usb_audio_tx_event`: `[b0] b usb_audio_tx_next` | `[b0] b mt_tx_next` |
| `0xC2549DF0` | `0x132590` | `usb_audio_tx_event`: `callp usb_audio_tx_next` | `callp mt_tx_next` |
| `0xC269D794` | `0x218FFC` | `TrackSound::VoiceTrack` vtable slot 5: `0xC25990D8` | `mt_tap` |

With `--speed high`, also:

| Address | File offset | Stock | Patched |
|---|---|---|---|
| `0xC25453E0`-`0xC2545880` | `0x12DB80` | 1184 bytes of unreferenced usblib host-mode functions | the High Speed payload, `highspeed.s` (code and a read-only section list) |
| `0xC25A6872` | `0x18F012` | composite init: `mvk .L1 0,a6` (`usb_dcd_init(.., 0)`) | `mvk .L1 1,a6` |
| `0xC25EF988` | `0x1D8128` | thunk: `b usb_composite_start` | `b hs_usb_start` (which calls `mt_usb_start`) |
| `0xC24FC994` | `0x0E5134` | GET_DESCRIPTOR(CONFIGURATION): `b USBDCDConfigDescGetSize` | `b hs_config_size` |
| `0xC257F828` | `0x167FC8` | `usb_audio_packet_send`: `callp USBEndpointDataPut` | `callp hs_fifo_put` |
| `0xC257F508` | `0x167CA8` | audio packet read: `callp USBEndpointDataGet` | `callp hs_fifo_get` |
| `0xC269D794` | `0x218FFC` | `TrackSound::VoiceTrack` vtable slot 5 | `hs_tap` (in place of `mt_tap`) |

The CRC fields of the cmtd and mmtd headers are resealed as well. Only the displacement field of each branch
changes, and two of the branches sit in compact (header-based) fetch packets. The first 20 bytes of
`usb_audio_read_channels` share a fetch packet with the end of `usb_audio_push`, so the payload starts at the next
fetch packet. It ends at the compact packet that holds `usb_audio_pull`. The payload takes 647 of the 672 bytes,
and zero words (`nop`, never reached) fill the rest. No section is added or moved, so the image keeps the official
layout.

## How it works (`multitrack.s`)

- **`mt_usb_start`** runs the stock USB start, which builds the descriptor sections in RAM, then latches `MODE` into
  a byte at `0xC23EC2E1`. That byte is padding after the packet ring's ready byte: nothing else in the image
  touches it, which the simulation checks. In multitrack mode it then rewrites the descriptor in RAM before the
  host can ask for it:
  - The section list moves sections 13-26 down over 8-12, which removes interface 1 alternate setting 1 (its AS
    general, format, endpoint `0x01` and AS endpoint descriptors). Interface 1 keeps alternate setting 0, so the
    interface numbers and the audio control header stay as they were.
  - The count becomes 22 and wTotalLength 191.
  - Terminal 5 and the format descriptor become 10 channels. wChannelConfig stays L | R, so channels 3-10 have no
    spatial position.
  - Endpoint `0x82` becomes 980 bytes, 49 frames, as the stock 196 is 49 stereo frames.
  The start runs once per boot (guarded by B14 + 1188), so the descriptor is built once.
- **`mt_tap`** replaces `VoiceTrack` slot 5. The track loop calls it once per track and block, after slot 4 has
  rendered the track's voices into its stereo block: 64 frames at the engine's 32 kHz. First it calls the stock
  slot 5, which applies the track gain in place and keeps gain × (L + R) of the 64 frames at `this` + 80. Then it
  converts that mono copy to 96 frames at 48 kHz. It only does this when the mode is multitrack, interface 2 is
  streaming and the track index (+52) is 0-7.
  - It uses the interpolator the output stage (`0xC24CBE60`) applies to the mix, with the same tables (indices at
    `0x11F01268`, coefficient pairs at `0x11F013E8`).
  - For each frame i: `x = mono[index[i]] × 16383.5; out = c0[i] × last + c1[i] × x; last = x`.
  - `spint(out)`, saturated to int16, goes into channel 3 + index of frame i of this block's two packets.
  - `last` is kept per track, from block to block, in the ring's unused last 384 bytes (`0xC23EC2B4` + 4 × index).

  So a track sits in time with the mix and is converted the same way. The effects run later, on the buses
  (feasibility section), so the tap sits before all of them. High Speed builds use `hs_tap` instead (below).
- **`mt_push`** replaces `usb_audio_push`. In stereo mode it branches to the stock push. In multitrack mode, while
  interface 2 is on, it:
  - applies the ring guard (below): with more than one block still queued, it moves the read index so that one
    block is left, dropping the oldest packets;
  - writes the mix (L, R × 32767, rounded and saturated) into channels 1-2 of the 96 frames;
  - publishes the block's two 960-byte packets, ring index + 2 modulo 6;
  - sets the ready byte;
  - clears the next block's two packets, so a track that doesn't render leaves silence.
  The ring is the stock 6144-byte packet array, holding six 960-byte packets (three blocks). The tap keeps its
  per-track state in the last 32 of the 384 bytes the packets leave free.
- **`mt_tx_next`** replaces `usb_audio_tx_next`. In stereo mode it branches to the stock function. In multitrack
  mode it sends the next 960-byte packet through `usb_audio_packet_send` when one is queued and the ring has
  started, or a zero-length packet otherwise, as the stock function does with 192 bytes. The read index wraps at 6.

**Ring guard.** The sender takes one packet at each 1 ms poll. If nothing is queued, it sends a zero-length packet
without moving the read index, so from then on the ring holds one packet more at each push. A block that finishes
late, such as one where the pattern changes, costs those zero-length packets. When the blocks get back on time,
the extra packets stay queued. Six slots hold only two blocks queued plus the block being written: the taps write
the next block's two packets during the render, and the push clears them after publishing. With three packets
queued at a push, the clear and the next taps would land on the oldest queued packet, which would then go out
zeroed, or part zero and part the next block's tracks (in c6sim, after one block 2.6 ms late, every second packet
went out zeroed and stayed that way). The guard runs before the push publishes. With more than two packets queued
it sets the read index to the write index − 2, which drops the oldest one or two packets once (a 1-2 ms gap) and
leaves one block queued. The sender (USB interrupt) moves the read index only one step per poll, so if it runs
between the guard's load and store, the store still moves the index forward. `test_ring_guard` and
`test_ring_steady` pin this. The stock stereo ring has 32 slots and no such limit in practice.

In stereo mode the image behaves like the official one. The descriptor is byte-identical, and the push and the
sender produce the same packets and calls (simulated). The only extra work is one byte load per hook call.

## The toggle

`MODE` (assembled into `mt_usb_start` as `mvk .L1 MODE, a0`; the two builds differ in that one 5-bit field) is read
once, at the USB start, and latched. Every other routine reads the latched byte. A UI toggle needs two changes:
- **Where the mode comes from.** Replace the `mvk` with a load of a saved setting that is valid before the USB start
  runs. The start is called from several places, and at boot from `0xC24CE210` in MainDelegate's set-up. Whether
  the settings are loaded by then isn't checked.
- **When a change applies.** At the next boot, which is enough. To switch without a reboot, the device would have
  to disconnect, rebuild the descriptor and reconnect. The stock start can't be run twice (its guard), and the
  section move would have to be undone from a saved copy. That isn't written.

## High Speed (`--speed high`, `highspeed.s`)

**What the stock stack already does.** CyDrums' usblib build supports High Speed, and only the audio device
leaves it off:
- `usb_dcd_init` (`0xC24FD980`) clears POWER.HSEN (`0xC25F9364`: POWER &= `0xDF`) only when its third argument
  is 0. HSEN is set after the controller reset (MUSB reset value, from TI's documentation, not measured here), so
  with any other value the controller negotiates High Speed when the host resets the bus.
- Four inits call it. The composite (audio + MIDI) init `0xC25A6860` passes 0, and two other class inits
  (`0xC257F7B4`, `0xC25822B4`) pass 0 too. The MSC init `0xC2503190`, reached from CARD READER
  (`usb_msc_mode_set(1)` → `0xC25CCF8C`), passes 1. It has a bcdUSB 2.00 device descriptor (`0xC2683AE8`),
  512-byte bulk endpoints and a class handler that answers DEVICE_QUALIFIER (`0xC25017A6`). **So in CARD READER
  mode the stock firmware should already run at 480 Mbit/s** (inference from the code).
- The composite class's GET_DESCRIPTOR handler (`0xC25A6396`) answers DEVICE_QUALIFIER with `0xC2684018` and has
  an OTHER_SPEED_CONFIGURATION path.

**What the patch changes.**
- `0xC25A6872`: the composite init's `mvk .L1 0,a6` becomes `mvk .L1 1,a6` (`0x0726` → `0x2726`, a compact
  instruction; only its constant changes). `usb_dcd_init` then leaves HSEN set, as for MSC.
- `hs_usb_start` (in the start thunk, before `mt_usb_start`) sets fields that are the same at both speeds:
  - bcdUSB 2.00 in the device descriptor (stock 1.10);
  - bcdUSB 2.00 and class 0 / 0 / 0 in the qualifier (stock: 1.10, class 1 / 1, which matches nothing);
  - the SOF tick hook (below).
- `hs_config_size` (`0xC24FC994`, the tail call of `USBDCDConfigDescGetSize` in GET_DESCRIPTOR(CONFIGURATION))
  sets the fields that depend on the speed from POWER.HSMODE, each time the host reads the descriptor:

  | Field | Full Speed (stock) | High Speed |
  |---|---|---|
  | `0x82`, `0x01` (iso) bInterval | 1 (1 ms) | 4 (2^3 microframes = 1 ms) |
  | `0x83`, `0x03` (MIDI bulk) wMaxPacketSize | 64 | 512 (the only size USB 2.0 allows at High Speed) |
  | Section list, multitrack mode only | `mt_usb_start`'s 22 (191 bytes) | the stock 27 (234 bytes), see below |
  | `0x82`, `0x01` bmAttributes, multitrack mode only | `0x05` (async), `0x09` (adaptive) | `0x05`, `0x05` (async), see "Sync type" |

  At High Speed, iso bInterval is an exponent. The stock 1 would ask for a packet every 125 µs, and the sender
  makes one per millisecond. A link that falls back to Full Speed (a full-speed hub, a failed chirp) is served
  the stock values. The FIFOs follow on SET_CONFIGURATION (`USBDeviceConfig` reads the same bytes).
- `hs_sof_tick` replaces the composite's SOF tick handler (slot 1 of usblib's table `0xC2430198`, registered by the
  stock start). The stock handler `0xC25D5564` counts ticks and, every 1000, runs the audio clock trim's
  measurement (`0xC25ACC58`). The trim compares TIMER64P1 across what it takes for one second. At High Speed SOF
  packets come every 125 µs, eight per frame with the same frame number. Whether this controller raises its SOF
  interrupt for each one isn't documented in what was read. If it does, the trim would measure over 125 ms. The
  hook passes the tick on only when FRAME (`0x01E0040C`) changes, so it stays 1 ms either way. The last frame
  number is kept at `0xC23EC2E2`, padding after the mode byte that nothing else addresses.
- `hs_fifo_put`, `hs_fifo_get` and `hs_tap` reduce the CPU load of multitrack mode ("CPU load" below).

Unchanged at High Speed: the audio packets (196 or 980 bytes per 1 ms, under the 1024 per microframe transaction
limit), EP0 (64), the sender and the push.

**Computer → unit at High Speed.** The 915 µs budget is a Full Speed limit. At High Speed, 980 + 196 bytes per ms
is a small part of the periodic budget. So in multitrack mode `hs_config_size` also picks the composite's section
list (header `0xC2684FC8`: count, list pointer) and wTotalLength from HSMODE:
- **High Speed:** `HS_SECTIONS`, the stock 27-section list, held read-only in the High Speed payload, because
  `mt_usb_start` moves the stock list in place. It points at the image's own tConfigSection structs, except for
  interface 1's format. That one is `HS_FORMAT_SECTION` → `HS_FORMAT`, a copy of the stock 2-channel format,
  because `mt_usb_start` made the shared one (`0xC2684008`) 10 channels for interface 2. wTotalLength is 234.
- **Full Speed:** `mt_usb_start`'s 22 sections and 191 bytes, as in a `--speed full` build. This also restores
  them when a link that ran at High Speed comes back at Full Speed.
- **Stereo mode:** the list isn't touched.

The descriptor is then the stock one with the High Speed fields and the 10-channel input (simulated byte for
byte). Everything that reads alternate settings and endpoints afterwards (`USBDeviceConfig` on SET_CONFIGURATION,
SET_INTERFACE) reads the same header, so interface 1 alternate setting 1 starts the stock receive path: the
receive `tUSBBuffer` re-initialised, the delegate's slot 0 and the clock trim armed. Then the stock receive copy
and pull feed the USB track. The multitrack hooks don't touch that path. It is the stock endpoint `0x01` (196
bytes, bInterval 4 at High Speed), declared asynchronous (below), with no feedback endpoint.

**Sync type: one device on macOS.** UAC1 has no clock entities. Apple's driver infers each stream's clock "based
on the list of sample rates supported by each stream and the synchronization type of the data endpoints"
(TN3190). TN2274 (replaced by TN3190) is quoted elsewhere with two conditions for streams to share one engine:
matching sample-rate sets, and the same synchronization type. That quote wasn't read at the source. The rates match
(48 kHz only on both). The stock sync types differ: `0x82` asynchronous (`0x05`), `0x01` adaptive (`0x09`). With
those, a Mac shows two devices, one with 10 inputs and one with 2 outputs. The stock firmware's descriptor has the
same pair, so it probably shows as two devices too (inference; not tried).

In multitrack mode at High Speed, `hs_config_size` keeps `0x82` asynchronous, as stock, and declares `0x01`
asynchronous too (`0x05`). Both streams then carry the same type and the same rates. Declaring both synchronous
(`0x0D`) also gives one device on a Mac, and describes what the unit does: the clock trim, armed while either
interface is on, steers the codec PLL to the USB frame rate (`0xC25ACC58` times 1000 SOF ticks in TIMER64P1
counts, `0xC25ACBD4` times a second of audio, and the correction compares the two), and the sender sends fixed
48-frame packets. The asynchronous pair keeps the stock type of the input. The sync type has no effect on the
sound.

There is no feedback endpoint. With two asynchronous streams, the host can follow the input's packet sizes
(implicit feedback), and those are always 48 frames, so it sends 48 frames per ms, as for the adaptive output.

Only the sync bits change. The transfer type stays isochronous, so `USBDeviceConfig` sets the same FIFOs
(simulated). At Full Speed (only the input is offered) the stock `0x05` and `0x09` are written back. Stereo mode
keeps the stock types at both speeds, so it remains the "only the speed changed" build.

**CPU load.** Multitrack mode with both streams running is limited by CPU time: when the render misses its block,
the unit's own sound breaks up too, more with more sounds playing at once. Two parts of the High Speed payload
keep it within budget:
- **FIFO loads in words.** usblib moves every packet through the controller's FIFO register one byte per access,
  and the CPU waits on each access over the peripheral bus. `hs_fifo_put` and `hs_fifo_get` replace the audio
  class's two calls of the usblib functions. In multitrack mode they move the same bytes in 32-bit accesses, and
  the last 1-3 bytes of a packet one at a time. In stereo mode they branch to the stock functions.

  | Build, streams running | FIFO accesses per ms |
  |---|---|
  | stereo, both (stock functions) | 192 writes, 192 reads |
  | multitrack, both, byte by byte | 960 writes, 192 reads |
  | multitrack, both, `hs_fifo_put` / `hs_fifo_get` | 240 writes, 48 reads |

  The cost of one access on this board isn't measured.
- **`hs_tap`**, in VoiceTrack slot 5 in place of `mt_tap`: a copy of `mt_tap` that takes four frames per pass
  (31 cycles) instead of one frame at a time (about 28 cycles a frame). It does the same float operations in the
  same order, so the track channels are the same bits. c6sim, one block: 118,507 cycles, against 134,051 with
  `mt_tap` and 112,232 for stereo mode, out of 744,000 per 2 ms block at 372 MHz. Full Speed builds keep
  `mt_tap`, because the multitrack code space has no room.

**Cross paths.** Each execute packet can read only one A register over the A → B cross path, and one B register
over B → A. GNU as accepts a packet that breaks this, and c6sim runs it as written, but on the chip one of the two
reads gets the wrong register. The builder checks every execute packet of both payloads and refuses any that uses
one cross path twice (`cross_path_conflicts`).

**Space.** `0xC25453E0`-`0xC2545880` (1184 bytes, 1088 used: 952 of code, 128 of data, 8 of alignment): usblib
host-mode functions that nothing outside them calls, branches to or holds the address of, and that call nothing
live. The fetch packets on either side stay as they are. One holds the end of `USBHostResume`, which usbdenum
calls. The other holds the start of the INDEX helper at `0xC2545898`, which `USBFIFOConfigSet` calls.

**Checked in c6sim** (`analysis/test_usb_multitrack_sim.py`, `HighSpeedMultitrack` and `HighSpeedStereo`):
- `usb_dcd_init` gets 1 and the HSEN clear doesn't run (at `--speed full`: 0, and it runs).
- The start leaves bcdUSB 2.00, the qualifier `0a 06 00 02 00 00 00 40 01 00` and `hs_sof_tick` in the slot. A
  second start changes nothing.
- `hs_config_size` toggles the four fields with HSMODE, and returns the stock size (234 stereo, 191 multitrack).
- Sync type (`test_one_clock_at_high_speed`): multitrack at High Speed has `0x82` and `0x01` both `0x05` with the
  same rates. Back at Full Speed it has `0x82` `0x05` (and `0x09` in RAM for `0x01`). Stereo has the stock `0x05`
  and `0x09` at both speeds.
- At High Speed `USBDeviceConfig` gives endpoint 3 two 512-byte FIFOs and endpoint 1 a double-buffered 256-byte
  one, in both modes. The FIFO RAM ends at 1856 (stereo) or 2624 (multitrack) of 4096 bytes, with no overlap.
- Multitrack, High Speed: the descriptor equals the stock one except for the High Speed fields, terminal 5,
  interface 2's format (10 channels), endpoint `0x82` (980) and both iso endpoints' sync type. HSMODE clear again
  gives the 22-section descriptor of the start, and no FIFO for endpoint 1. In stereo mode the list stays the
  stock one at both speeds.
- Both streams together, in both modes: interface 1 then 2 start as stock. Two received packets (96 frames)
  reach the USB track's block through the stock copy and pull, and the sender sends that block's packets.
- The composite handler sends the edited qualifier.
- `hs_fifo_put` / `hs_fifo_get` (`test_fifo_put`, `test_fifo_get`), run beside the stock usblib functions on the
  same packets (960, 192, 7, 3 and 0 bytes out; 192-196, 7, 5 and 0 bytes in, with the caller's size above and
  below the packet's): the same FIFO bytes, stored counts and return values. In multitrack mode each packet
  goes in 32-bit accesses with the last 1-3 bytes single, and in stereo mode byte by byte (the stock function).
  With TXPKTRDY still set, or RXPKTRDY clear, both return -1 and touch no FIFO byte.
- `hs_tap` (`test_render_blocks`): two blocks, every track channel bit for bit as `expected_track`, `last`
  carried over, channels 1-2 the mix, the next block's packets cleared. In stereo mode no packet byte is written.
- `hs_sof_tick` on frames 5, 5, 5, 6, 6, 7, 0x7FF, 0, 0 passes the tick on 1, 0, 0, 1, 0, 1, 1, 1, 0 times.
- `tools/patches/test_cydrums_multitrack.py` pins the payload. It also checks that the High Speed build differs
  from the full-speed one only in its own edits, the start thunk and the CRCs.

The MIDI receive path (`0xC25820B4`, the stock usblib packet read into a 2 KiB ring) has no 64-byte limit, so a
512-byte packet is read whole when the ring has room (static).

**Open.**
- **A CyDrums at 480 Mbit/s.** The manual says Full Speed only; the SmplTrek board negotiates High Speed. On a
  CyDrums, try CARD READER on the stock firmware first. On macOS, System Information → USB shows the card reader's
  speed ("Up to 480 Mb/s" or "Up to 12 Mb/s"). If it says 12 there, this patch will most likely fall back to Full
  Speed too: still working, with the stock descriptor values. Then try `--mode stereo --speed high` (the stock
  audio interface, only the speed changed) before multitrack.
- **The SOF interrupt rate** at High Speed, and the interrupt load if it is one per microframe (8,000/s).
- **Host behaviour.** UAC1 at High Speed with bInterval 4. Linux handles it. Whether macOS takes an asynchronous
  output with no feedback endpoint and shows the asynchronous pair as one device isn't confirmed (System
  Information → Audio, or Audio MIDI Setup, shows it). Windows wasn't tried.
- **The OUT ring** (6 ms, no overrun guard, as stock) with both streams running.
- **MIDI at 512-byte packets**, on a unit.
- **Stock quirks, left as they are.** The qualifier reply sends `wLength` bytes even past its 10 (hosts ask for
  10). OTHER_SPEED_CONFIGURATION returns a type-2 header for 9 bytes, and for more, a 64-byte buffer at
  `0xC241C350` plus whatever follows it: not a valid descriptor. Hosts don't normally ask for it.
- The emulator models Full Speed only.

## What was checked, and what is open

Checked in c6sim (`analysis/test_usb_multitrack_sim.py`; `analysis/usb_multitrack_sim.py` prints the same):
- **Descriptor.** Multitrack gives 191 bytes and 22 sections. Stereo is identical to stock.
- **FIFOs.** usblib's `USBDeviceConfig` on the multitrack descriptor gives endpoint `0x82` a 1024-byte FIFO at
  address 64 and doesn't configure endpoint 1. The FIFO RAM in use ends at 1216 of 4096 bytes.
- **One audio block.** The eight `VoiceTrack`s run through `mt_tap`. Each track channel equals, bit for bit, the
  output stage's interpolator applied to that track's test signal (`expected_track`). That covers all 96 frames
  and the `last` left for the next block. Channels 1-2 match the output block, the ring index advances by 2, the
  next block is cleared, and the sender sends 960, 960, then a zero-length packet.
- **Two blocks.** The second block starts from the first block's `last`.
- **The interpolator itself.** A ramp fed in at `0xC24CBE60` came out of the stock stage in the pattern the tap
  copies (`docs/01-platform-map.md`, "32 kHz to 48 kHz").
- **Push and sender.** Saturation at ±1.0, the track channels left as written, wrap-around at six packets, the
  interface-2 start (state reset, zero-length packet first), and the padding bytes left untouched.
- **Ring guard.** A timeline of pushes and 1 ms polls with one block 2.6 ms late: the second packet of that block
  is dropped once, then every block goes out whole. With lateness that varies by less than a block, nothing is
  dropped.
- **Stereo mode.** Packets, packet state and sends are identical to the official image, and the tap writes
  nothing.

Open:
- **Full Speed and CyDrums builds on a unit.** Only the multitrack High Speed SmplTrek image has been heard.
- **The tables at run time.** The tap reads the interpolator tables every block, as the output stage does. If a
  setting rebuilt them (none was found), both would follow it. The tap assumes the source indices stay below 96
  (they end at 63).
- **Host behaviour at Full Speed.** Windows' handling of a 10-channel UAC1 input, and of an AudioStreaming
  interface with only a zero-bandwidth setting (interface 1 in multitrack mode at Full Speed).
- **CPU margin.** At Full Speed, c6sim counts 134,000 cycles for a multitrack block against 112,000 in stereo
  mode, out of 744,000. The eight taps are most of the difference, at about 33 cycles per frame and track. On top
  of that comes loading 960 bytes per ms into the FIFO byte by byte (Full Speed builds use the stock
  `USBEndpointDataPut`). The real load and the margin on a unit aren't measured.
- **Ring margin.** The ring holds three blocks, against the stock 32 packets. The guard turns an overrun into one
  1-2 ms gap, but it can't add margin. Blocks whose finishing times spread over more than about 2 ms (a long block
  after a pattern change, or drift between the codec and the host within the clock trim's steps) still cost a
  zero-length packet and later a drop each time. How often that happens on a unit isn't measured.
- **Mono fold.** A track panned hard to one side arrives at half level (-6 dB), since the fold is (L + R) / 2.
- **Factory test page.** In multitrack mode the factory AUDIO test page's USB loopback (`usb_audio_push_int`, left
  as it is) writes 192-byte stereo packets into the 960-byte ring, so that page sends noise to the computer.

Before any flash, read `SAFETY.md` and keep the official file on a second card. For the cross-flashed SmplTrek
(`--target smpltrek`), follow the card and recovery steps of `tools/crossflash.py build`. Recovery is HOME +
power, then an official file. A build that passes every check here says nothing about device behaviour.
