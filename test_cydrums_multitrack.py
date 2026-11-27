"""Tests for cydrums_multitrack.py (offline; the images are built in memory or in a temporary directory). Run:
python3 -B -m unittest discover -s . -p "test_cydrums_multitrack.py" -v

The synthetic tests always run. The rest need the official CyDrums 1.1.84 update in firmware/cydrums/ and the
tic6x binutils (tic6x/); they are skipped without them. The simulated behaviour of the built image is tested
in the smpltrek-re repository (analysis/test_usb_multitrack_sim.py), which this repository does not include.
"""
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
import cydrums_multitrack as mt   # noqa: E402
import sonicware_integrity as integrity   # noqa: E402

SOURCE = ROOT / "firmware" / "cydrums" / "CyDrums_v1.1.84.zip"
READY = SOURCE.exists() and (mt.BINUTILS / "tic6x-elf-as").exists()


class Branches(unittest.TestCase):
    def test_stock_targets(self):
        for address, word, target, _, _ in mt.BRANCHES + mt.HS_BRANCHES:
            self.assertEqual(mt.branch_target(word, address), target)

    def test_speed_branches(self):
        names = {a: n for a, _, _, n, _ in mt.branches("high")}
        self.assertEqual(names[mt.START_THUNK], "hs_usb_start")
        self.assertEqual(names[0xC24FC994], "hs_config_size")
        self.assertEqual(mt.branches("full"), mt.BRANCHES)

    def test_high_speed_space(self):
        """Whole fetch packets, between the two live entry points around it."""
        self.assertEqual((mt.HS_CAVE % 32, mt.HS_CAVE_END % 32), (0, 0))
        self.assertLess(0xC25453A4, mt.HS_CAVE)                       # USBHostResume (usbdenum calls it)
        self.assertLessEqual(mt.HS_CAVE_END, 0xC2545898)               # the INDEX helper USBFIFOConfigSet calls

    def test_retarget_keeps_other_bits(self):
        for address, word, _, _, _ in mt.BRANCHES:
            for target in (0xC254A680, 0xC254A7DC, address & ~31, (address & ~31) + 4 * ((1 << 20) - 1)):
                new = mt.retarget(word, address, target)
                self.assertEqual(new & ~(0x1FFFFF << 7), word & ~(0x1FFFFF << 7))
                self.assertEqual(mt.branch_target(new, address), target)

    def test_cross_path_conflicts(self):
        """Two operands over one cross path in an execute packet are refused; one each way is allowed."""
        listing = "\n".join([
            "c25456bc:\t0295105b \tadd .L2X 8,a5,b5",
            "c25456c0:\t042016a2 \t|| or .S2X 0,a8,b8",          # hs_tap's first build: 2X twice
            "c25456c4:\t04000a53 \taddk .S2 20,b8",
            "c25456c8:\t03181fda \t|| or .L2X 0,a6,b6",          # one 2X
            "c25456dc:\te0200000 \t<fetch packet header 0xe0200000>",
            "c25456cc:\t0b1ede01 \tmpysp .M1X a22,b7,a22",
            "c25456d0:\t0b1ece02 \t|| mpysp .M2X b22,a7,b22",    # 1X and 2X
            "c25456d4:\t04dc1fd8 \tor .L1X 0,b23,a9",
            "c25456d8:\t04dc1fd8 \t|| or .S1X 0,b24,a8"])        # 1X twice, at the end of the listing
        self.assertEqual(mt.cross_path_conflicts(listing),
                         ["add .L2X 8,a5,b5 || or .S2X 0,a8,b8", "or .L1X 0,b23,a9 || or .S1X 0,b24,a8"])

    def test_out_of_range(self):
        with self.assertRaises(ValueError):
            mt.retarget(0x0FCB9590, 0xC25EF988, 0xC25EF980 + 4 * (1 << 20))


@unittest.skipUnless(READY, "CyDrums 1.1.84 update or tic6x binutils not present")
class Images(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = mt.read_source(SOURCE)
        cls.built = {(m, t): mt.build(cls.source, m, t)[0] for m in mt.MODES for t in mt.TARGETS}

    def test_payload_pinned(self):
        for mode in mt.MODES:
            payload, symbols, _ = mt.assemble(mode)      # raises if it differs from PAYLOAD_HASH
            self.assertEqual(len(payload), mt.CAVE_END - mt.CAVE)
            self.assertEqual(symbols["mt_usb_start"], mt.CAVE)

    def test_modes_differ_in_the_toggle_only(self):
        a, _, _ = mt.assemble("multitrack")
        b, _, _ = mt.assemble("stereo")
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        self.assertEqual(len(diff), 1)                   # the 5-bit constant of `mvk .L1 MODE, a0`
        word = struct.unpack_from("<I", a, diff[0] & ~3)[0]
        self.assertEqual((word >> 18) & 0x1F, 1)

    def test_checks_and_crcs(self):
        for (mode, target), output in self.built.items():
            mt.check(self.source, output, mode, target)
            self.assertTrue(all(x == y for _, x, y in integrity.verify(output, target)))
            self.assertEqual(integrity.word(output, 0x10), integrity.FAMILY_WORD[target])

    def test_changed_bytes(self):
        output = self.built[("multitrack", "cydrums")]
        changed = [i for i in range(len(self.source)) if self.source[i] != output[i]]
        regions = [(at, at + len(new)) for at, _, new, _ in mt.edits(self.source, "multitrack")]
        regions += [(o + 8, o + 12) for o in (0x00, 0x30)]           # the cmtd and mmtd CRCs
        self.assertTrue(all(any(lo <= i < hi for lo, hi in regions) for i in changed))
        self.assertGreater(len(changed), 600)

    def test_smpltrek_target_is_c5_plus_patch(self):
        import crossflash
        build = next(b for b in crossflash.BUILDS if b.product == "cydrums")
        c5, _ = crossflash.sterilise(self.source, build)
        a, b = self.built[("multitrack", "cydrums")], self.built[("multitrack", "smpltrek")]
        patched = {i for at, _, new, _ in mt.edits(self.source, "multitrack") for i in range(at, at + len(new))}
        for i in range(len(c5)):
            if i in patched:
                self.assertEqual(b[i], a[i])
            elif not (0x08 <= i < 0x0C or 0x38 <= i < 0x3C):
                self.assertEqual(b[i], c5[i], f"offset {i:#x}")

    def test_refuses(self):
        output = self.built[("multitrack", "cydrums")]
        with self.assertRaises(ValueError):                           # another mode
            mt.check(self.source, output, "stereo", "cydrums")
        with self.assertRaises(ValueError):                           # another target
            mt.check(self.source, output, "multitrack", "smpltrek")
        bad = bytearray(output)
        bad[0x1000] ^= 1
        with self.assertRaises(ValueError):                           # one byte elsewhere, CRCs resealed
            mt.check(self.source, integrity.reseal(bytes(bad), "cydrums"), "multitrack", "cydrums")
        with self.assertRaises(ValueError):                           # not the official source
            mt.build(output, "multitrack", "cydrums")

    def test_full_speed_pinned(self):
        """The README hashes (ring guard, 2026-11-26); --speed full adds nothing to the payload."""
        import patch_builder
        self.assertEqual(patch_builder.digest(self.built[("multitrack", "cydrums")]),
                         "33deb6c041bd33a98fb46a61213fcd899d67976881015e2e800913bd683ec6a4")
        self.assertEqual(patch_builder.digest(self.built[("stereo", "cydrums")]),
                         "d892543ca9b79e542d95d0a57db214152c0e6a3ad602d439c53254b262cebcf0")
        self.assertEqual(patch_builder.digest(self.built[("multitrack", "smpltrek")]),
                         "100657b05f8c411c78db9429193516a1209687f0d00290caa3bd8875aed0d251")

    def test_cli_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "CyDrums.bin"
            full = ["--speed", "full"]
            self.assertEqual(mt.main(["build", str(SOURCE), str(out)] + full), 0)
            self.assertEqual(out.read_bytes(), self.built[("multitrack", "cydrums")])
            self.assertEqual(mt.main(["build", str(SOURCE), str(out), "--mode", "stereo"] + full), 1)
            self.assertEqual(out.read_bytes(), self.built[("multitrack", "cydrums")])
            self.assertEqual(mt.main(["check", str(SOURCE), str(out)] + full), 0)
            self.assertEqual(mt.main(["check", str(SOURCE), str(out), "--mode", "stereo"] + full), 1)


@unittest.skipUnless(READY, "CyDrums 1.1.84 update or tic6x binutils not present")
class HighSpeedImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = mt.read_source(SOURCE)
        cls.full = {m: mt.build(cls.source, m, "cydrums")[0] for m in mt.MODES}
        cls.built = {(m, t): mt.build(cls.source, m, t, "high")[0] for m in mt.MODES for t in mt.TARGETS}

    def test_payload_pinned(self):
        payload, symbols, _ = mt.assemble_hs(mt.CAVE)            # raises if it differs from HS_PAYLOAD_HASH
        self.assertEqual(len(payload), mt.HS_CAVE_END - mt.HS_CAVE)
        self.assertEqual(symbols["hs_usb_start"], mt.HS_CAVE)
        self.assertEqual(mt.assemble_all("stereo", "high")[1][1][1], payload)   # the same in both modes

    def test_checks_and_crcs(self):
        for (mode, target), output in self.built.items():
            mt.check(self.source, output, mode, target, "high")
            self.assertTrue(all(x == y for _, x, y in integrity.verify(output, target)))

    def test_on_top_of_full_speed(self):
        """High Speed differs from the full-speed build only in its own edits, the start thunk and the CRCs."""
        _, sections = mt.layout(self.source)
        for mode in mt.MODES:
            full, high = self.full[mode], self.built[(mode, "cydrums")]
            allowed = set(range(0x08, 0x0C)) | set(range(0x38, 0x3C))
            allowed |= set(range(*(lambda at: (at, at + 4))(mt.offset(sections, mt.START_THUNK))))
            hs = [e for e in mt.edits(self.source, mode, "high") if e not in mt.edits(self.source, mode)]
            for at, _, new, _ in hs:
                allowed |= set(range(at, at + len(new)))
            changed = {i for i in range(len(full)) if full[i] != high[i]}
            self.assertTrue(changed <= allowed, sorted(changed - allowed)[:4])
            at, half = mt.halfword(high, sections, 0xC25A6872)
            self.assertEqual(half, 0x2726)                             # mvk .L1 1,a6

    def test_speeds_refuse_each_other(self):
        with self.assertRaises(ValueError):
            mt.check(self.source, self.built[("multitrack", "cydrums")], "multitrack", "cydrums", "full")
        with self.assertRaises(ValueError):
            mt.check(self.source, self.full["multitrack"], "multitrack", "cydrums", "high")

    def test_cli_speed(self):
        """The command line defaults to --mode multitrack --speed high."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "SmplTrek.bin"
            self.assertEqual(mt.main(["build", str(SOURCE), str(out), "--target", "smpltrek"]), 0)
            self.assertEqual(out.read_bytes(), self.built[("multitrack", "smpltrek")])
            self.assertEqual(mt.main(["check", str(SOURCE), str(out), "--target", "smpltrek"]), 0)
            self.assertEqual(mt.main(["check", str(SOURCE), str(out), "--target", "smpltrek", "--speed", "full"]), 1)
            out = Path(tmp) / "CyDrums.bin"
            self.assertEqual(mt.main(["build", str(SOURCE), str(out), "--mode", "stereo"]), 0)
            self.assertEqual(out.read_bytes(), self.built[("stereo", "cydrums")])
            self.assertEqual(mt.main(["check", str(SOURCE), str(out), "--mode", "stereo", "--speed", "full"]), 1)


if __name__ == "__main__":
    unittest.main()
