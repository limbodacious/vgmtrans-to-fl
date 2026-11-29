"""Tests that need only the standard library (no PySide6, no game files).

Run:  python -m unittest discover -s tests -v

The last test class also checks the direct build against FL's own import, byte for
byte, for every song in rips/ that has a matching FL project in input/. It is skipped
when those files aren't there (on GitHub, and on a fresh copy of the app).
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import analyze  # noqa: E402
import check  # noqa: E402
import flp  # noqa: E402
import names  # noqa: E402
import pipeline  # noqa: E402
import sf2sfz  # noqa: E402
import helpers  # noqa: E402

REAL_NAMES = names.NAMES_PATH  # the user's remembered names (read, never written)


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


class TempDirTest(unittest.TestCase):
    """Every test gets its own folder; the app's output and name memory point there."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vgm-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for target, value in ((pipeline, "OUTPUT_ROOT"), (names, "NAMES_PATH")):
            patcher = mock.patch.object(target, value, os.path.join(self.tmp, value.lower()))
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def song(self):
        mid, sf2 = self.path("Song.mid"), self.path("Bank.sf2")
        helpers.write_midi(mid)
        helpers.write_sf2(sf2)
        return mid, sf2


class BrokenFiles(TempDirTest):
    """A broken file must raise a normal error, never quit the program."""

    def test_not_a_midi(self):
        _write(self.path("bad.mid"), b"not midi")
        with self.assertRaises(ValueError):
            analyze.parse_midi(self.path("bad.mid"))

    def test_truncated_midi(self):
        _write(self.path("bad.mid"), b"MThd\0\0\0\x06\0\x01\0\x01\0\x30JUNK")
        with self.assertRaises(ValueError):
            analyze.parse_midi(self.path("bad.mid"))

    def test_not_a_soundfont(self):
        _write(self.path("bad.sf2"), b"RIFF\0\0\0\0junk")
        with self.assertRaises(ValueError):
            analyze.parse_sf2_presets(self.path("bad.sf2"))
        with self.assertRaises(ValueError):
            sf2sfz.load_sf2(self.path("bad.sf2"))

    def test_soundfont_with_missing_parts(self):
        _write(self.path("half.sf2"), b"RIFF\x04\0\0\0sfbk")
        with self.assertRaises(ValueError):
            sf2sfz.load_sf2(self.path("half.sf2"))

    def test_cut_off_files(self):
        mid, sf2 = self.song()
        for path, parse in ((mid, analyze.parse_midi), (sf2, sf2sfz.load_sf2)):
            data = _read(path)
            _write(path, data[:len(data) // 2])
            with self.subTest(file=os.path.basename(path)), self.assertRaises(ValueError):
                parse(path)

    def test_failed_run_leaves_no_empty_folder(self):
        _write(self.path("bad.mid"), b"not midi")
        mid, sf2 = self.song()
        out = pipeline.new_run_dir("bad")
        with self.assertRaises(ValueError):
            pipeline.prepare(self.path("bad.mid"), sf2, out, log=lambda *a: None)
        pipeline.remove_empty_run_dir(out)
        self.assertFalse(os.path.exists(out))

    def test_not_an_flp(self):
        _write(self.path("bad.flp"), b"nope")
        with self.assertRaises(ValueError):
            flp.read(self.path("bad.flp"))

    def test_check_scan_survives_a_bad_file(self):
        rips = self.path("rips")
        os.makedirs(rips)
        helpers.write_midi(os.path.join(rips, "good.mid"))
        _write(os.path.join(rips, "bad.mid"), b"not midi")
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["check.py", rips]), contextlib.redirect_stdout(out):
            check.main()
        text = out.getvalue()
        self.assertIn("couldn't read", text)
        self.assertIn("of 1 songs use only verified features", text)  # the bad file isn't counted
        self.assertIn("1 file(s) couldn't be read", text)


class Conversion(TempDirTest):
    """prepare + finalize on a made-up song: split, SFZ files, previews, name memory."""

    def test_switching_channel_is_split_into_one_track_per_instrument(self):
        mid, sf2 = self.song()
        out = pipeline.new_run_dir("Song")
        state = pipeline.prepare(mid, sf2, out, log=lambda *a: None)
        self.assertEqual([i["program"] for i in state["instruments"]], [0, 1])
        self.assertFalse(any(i["missing"] for i in state["instruments"]))
        for i in state["instruments"]:
            self.assertTrue(os.path.getsize(os.path.join(out, i["preview"])) > 44)

        result = pipeline.finalize(out, {"0:0": "Sine lead", "0:1": "Square"})
        self.assertEqual(len(result["tracks"]), 2)
        split = analyze.parse_midi(result["split_mid"])
        programs = []
        for tr in split["tracks"]:
            progs = {e["args"][0] for e in tr if e["kind"] == "chan" and e["status"] == 0xC0}
            if progs:
                programs.append(progs)
        self.assertEqual(programs, [{0}, {1}], "each track should play exactly one instrument")
        sfz = sorted(f for f in os.listdir(out) if f.endswith(".sfz"))
        self.assertEqual(sfz, ["Instr 0 - Sine lead.sfz", "Instr 1 - Square.sfz"])
        self.assertTrue(os.listdir(os.path.join(out, "samples")))

    def test_names_are_remembered_for_the_next_song(self):
        mid, sf2 = self.song()
        out = pipeline.new_run_dir("Song")
        pipeline.prepare(mid, sf2, out, log=lambda *a: None)
        pipeline.finalize(out, {"0:0": "Flute"})
        out2 = pipeline.new_run_dir("Song again")
        state = pipeline.prepare(mid, sf2, out2, log=lambda *a: None)
        self.assertEqual(state["instruments"][0]["remembered"], "Flute")


class FlpFile(TempDirTest):

    def test_write_then_read_gives_the_same_events(self):
        header, events = helpers.write_flp(self.path("a.flp"))
        header2, events2 = flp.read(self.path("a.flp"))
        self.assertEqual(header, header2)
        self.assertEqual([list(e) for e in events], events2)
        flp.write(self.path("b.flp"), header2, events2)
        self.assertEqual(_read(self.path("a.flp")), _read(self.path("b.flp")))

    def test_long_data_event_round_trips(self):
        events = [[213, bytes(range(256)) * 3]]  # longer than one varint byte
        flp.write(self.path("c.flp"), b"\0" * 6, events)
        self.assertEqual(flp.read(self.path("c.flp"))[1], events)


class Warnings(TempDirTest):

    def test_fl_version_checked_is_quiet(self):
        helpers.write_flp(self.path("p.flp"), "21.2.2.3914")
        self.assertEqual(pipeline.fl_version(self.path("p.flp")), "21.2.2.3914")
        self.assertIsNone(pipeline.fl_version_note(self.path("p.flp")))

    def test_other_fl_version_warns(self):
        helpers.write_flp(self.path("p.flp"), "24.1.1.4234")
        note = pipeline.fl_version_note(self.path("p.flp"))
        self.assertIn("24.1.1.4234", note)

    def test_missing_project_is_quiet(self):
        self.assertIsNone(pipeline.fl_version_note(self.path("nothing.flp")))

    def test_sf2_saved_with_the_song_is_quiet(self):
        mid, sf2 = self.song()
        self.assertIsNone(pipeline.sf2_mismatch_note(mid, sf2))

    def test_sf2_from_another_day_warns(self):
        mid, sf2 = self.song()
        t = os.path.getmtime(mid)
        os.utime(sf2, (t - 3 * 86400, t - 3 * 86400))
        self.assertIn("3 days apart", pipeline.sf2_mismatch_note(mid, sf2))


class Pairing(TempDirTest):

    def test_sf2_with_the_song_name_wins_when_times_match(self):
        rips = self.path("rips")
        os.makedirs(rips)
        helpers.write_midi(os.path.join(rips, "Battle.mid"))
        helpers.write_sf2(os.path.join(rips, "Town.sf2"))
        helpers.write_sf2(os.path.join(rips, "Battle.sf2"))
        t = 1_700_000_000
        for f in os.listdir(rips):  # copied files: all the same time
            os.utime(os.path.join(rips, f), (t, t))
        song = pipeline.find_rips(rips)[0]
        self.assertEqual(os.path.basename(song["sf2"]), "Battle.sf2")

    def test_otherwise_closest_time_wins(self):
        rips = self.path("rips")
        os.makedirs(rips)
        helpers.write_midi(os.path.join(rips, "SEQ_01.mid"))
        helpers.write_sf2(os.path.join(rips, "BANK_A.sf2"))
        helpers.write_sf2(os.path.join(rips, "BANK_B.sf2"))
        t = 1_700_000_000
        os.utime(os.path.join(rips, "SEQ_01.mid"), (t, t))
        os.utime(os.path.join(rips, "BANK_A.sf2"), (t - 86400, t - 86400))
        os.utime(os.path.join(rips, "BANK_B.sf2"), (t + 2, t + 2))
        self.assertEqual(os.path.basename(pipeline.find_rips(rips)[0]["sf2"]), "BANK_B.sf2")


def _local_pairs():
    """(song, .mid, .sf2, FL project) for songs that went through FL's import."""
    if not (os.path.exists(pipeline.SKELETON_PATH) and pipeline.can_generate()):
        return []
    pairs = []
    for r in pipeline.find_rips():
        fl = pipeline.newest_input(r["song"])
        if r["sf2"] and fl and os.path.splitext(os.path.basename(fl))[0].lower() == r["song"].lower():
            pairs.append((r["song"], r["midi"], r["sf2"], fl))
    return pairs


@unittest.skipUnless(_local_pairs(), "no rips with a matching FL-imported project in input/")
class MatchesFlImport(TempDirTest):
    """The direct build must be byte-identical to FL's own MIDI import."""

    def test_direct_build_matches_fl(self):
        # FL's import was done with the names you gave, and channel names are part of
        # the project, so use a copy of your remembered names
        if os.path.exists(REAL_NAMES):
            os.makedirs(os.path.dirname(names.NAMES_PATH), exist_ok=True)
            shutil.copyfile(REAL_NAMES, names.NAMES_PATH)
        for song, mid, sf2, fl in _local_pairs():
            with self.subTest(song=song):
                out = pipeline.new_run_dir(song)
                state = pipeline.prepare(mid, sf2, out, log=lambda *a: None)
                pipeline.finalize(out, {i["key"]: i["remembered"] or "" for i in state["instruments"]})
                pipeline.generate(out)
                built = pipeline.build(out, fl)
                diffs = pipeline.compare_with_fl(out, built["out"], pipeline.hand_set_channels(fl))
                self.assertEqual(diffs, [])


if __name__ == "__main__":
    unittest.main()
