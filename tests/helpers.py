"""Small, made-up test files: a MIDI song and an SF2 bank (no game audio)."""
import math
import struct


def _varlen(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def _track(events):
    """events: list of (tick, raw bytes), in order."""
    body, last = bytearray(), 0
    for tick, raw in events:
        body += _varlen(tick - last) + raw
        last = tick
    body += b"\x00\xFF\x2F\x00"
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def write_midi(path, division=48):
    """One channel that switches from program 0 to program 1 halfway through."""
    conductor = [(0, b"\xFF\x03\x04Song"), (0, b"\xFF\x51\x03\x07\xA1\x20")]  # 120 BPM
    music = [(0, b"\xFF\x03\x05Track"), (0, b"\xB0\x07\x64"), (0, b"\xC0\x00")]
    for i, key in enumerate((60, 62, 64, 65)):
        t = i * division
        music += [(t, bytes([0x90, key, 100])), (t + division // 2, bytes([0x80, key, 0]))]
    t0 = 4 * division
    music.append((t0, b"\xC0\x01"))
    for i, key in enumerate((67, 69, 71, 72)):
        t = t0 + i * division
        music += [(t, bytes([0x90, key, 90])), (t + division // 2, bytes([0x80, key, 0]))]
    with open(path, "wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 1, 2, division))
        f.write(_track(conductor) + _track(music))


def _chunk(tag, data):
    pad = b"\0" if len(data) & 1 else b""
    return tag + struct.pack("<I", len(data)) + data + pad


def _list(kind, *chunks):
    return _chunk(b"LIST", kind + b"".join(chunks))


def _name(s):
    return s.encode("latin-1")[:19].ljust(20, b"\0")


def write_sf2(path, rate=22050, frames=2205):
    """Two presets (bank 0, programs 0 and 1), each one looped sample over all keys."""
    waves = [
        [int(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(frames)],
        [12000 if (i * 440 * 2 // rate) % 2 else -12000 for i in range(frames)],
    ]
    smpl, starts = bytearray(), []
    for w in waves:
        starts.append(len(smpl) // 2)
        smpl += struct.pack(f"<{len(w)}h", *w) + b"\0" * 92  # 46 zero samples after each

    phdr = b"".join(_name(n) + struct.pack("<HHHIII", prog, 0, bag, 0, 0, 0)
                    for n, prog, bag in (("Sine", 0, 0), ("Square", 1, 1), ("EOP", 0, 2)))
    pbag = b"".join(struct.pack("<HH", g, 0) for g in (0, 1, 2))
    pgen = struct.pack("<HH", 41, 0) + struct.pack("<HH", 41, 1) + struct.pack("<HH", 0, 0)
    inst = b"".join(_name(n) + struct.pack("<H", bag) for n, bag in (("Sine", 0), ("Square", 1), ("EOI", 2)))
    ibag = b"".join(struct.pack("<HH", g, 0) for g in (0, 3, 6))
    igen = b""
    for sample_id in (0, 1):
        igen += struct.pack("<HBB", 43, 0, 127)          # key range 0-127
        igen += struct.pack("<HH", 54, 1)                # loop continuously
        igen += struct.pack("<HH", 53, sample_id)        # sample
    igen += struct.pack("<HH", 0, 0)
    shdr = b""
    for n, s in zip(("sine", "square"), starts):
        shdr += _name(n) + struct.pack("<IIIIIBbHH", s, s + frames, s + 100, s + frames - 100,
                                       rate, 69, 0, 0, 1)
    shdr += _name("EOS") + b"\0" * 26
    mod = b"\0" * 10

    body = (b"sfbk"
            + _list(b"INFO", _chunk(b"ifil", struct.pack("<HH", 2, 1)),
                    _chunk(b"isng", b"EMU8000\0"), _chunk(b"INAM", b"Test bank\0\0"))
            + _list(b"sdta", _chunk(b"smpl", bytes(smpl)))
            + _list(b"pdta", _chunk(b"phdr", phdr), _chunk(b"pbag", pbag), _chunk(b"pmod", mod),
                    _chunk(b"pgen", pgen), _chunk(b"inst", inst), _chunk(b"ibag", ibag),
                    _chunk(b"imod", mod), _chunk(b"igen", igen), _chunk(b"shdr", shdr)))
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)


def write_flp(path, version="21.2.2.3914"):
    """A tiny FL project with just a version event and a title."""
    import flp
    events = [[199, (version + "\0").encode("utf-16-le")],
              [231, "Test\0".encode("utf-16-le")],
              [64, (0).to_bytes(2, "little")],
              [21, b"\x02"]]
    header = struct.pack("<hHH", 0, 1, 96)
    flp.write(path, header, events)
    return header, events
