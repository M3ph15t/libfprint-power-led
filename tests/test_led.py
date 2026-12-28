#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests pair.py and synaptics-led.c against an independent simulated sensor.

No hardware needed. Run it through tests/run.sh, which builds the harness.
"""
import contextlib
import hashlib
import hmac
import importlib.util
import io
import os
import random
import struct
import subprocess
import sys
import tempfile
from collections import Counter

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

HARNESS = os.path.abspath(sys.argv[1])
HERE = os.path.dirname(os.path.abspath(__file__))

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("pair", HERE + "/../tools/pair.py")
pair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pair)

# The two commands that switched on the light of a real sensor.
AL0_ON = "ab03000000000100005349475f414c305f50494e" + "00" * 13 + "01000000"
LED_READY = ("3900000000" + "ffff00000796002096960000" + "00" * 8 +
             ("00" * 7 + "20" + "00" * 12) * 5)
CLIENT_HELLO_TAIL = bytes.fromhex("07000000000000000002c02e00000a000400020017000b00020100")


def prf(secret, label, seed, n):
    seed = label + seed
    a, out = seed, b""
    while len(out) < n:
        a = hmac.digest(secret, a, "sha384")
        out += hmac.digest(secret, a + seed, "sha384")
    return out[:n]


class Sensor:
    """What the sensor does, written from the protocol and not from the C code."""

    def __init__(self):
        self.ca = ec.generate_private_key(ec.SECP256R1())
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.host = None
        self.status = b"\0\0"
        self.commands = []
        self.pair_status = b"\0\0"
        self.swap_key = False
        self.reset()

    def reset(self):
        self.active = self.encrypted = False
        self.phase = 0

    # --- pairing, the part of UsbSensor that pair() uses
    def command(self, data):
        assert data[0] == 0x93 and len(data) == 401
        if self.pair_status != b"\0\0":
            return self.pair_status
        self.host = pair.cert_verify(data[1:], pair.host_signing_key().public_key())
        # A real sensor returns the host certificate with type 2 and a 32 byte tag.
        self.host_cert = data[1:141] + b"\0\2" + b"\x20\0" + os.urandom(32) + bytes(224)
        if self.swap_key:
            self.host_cert = bytes([data[1]]) + b"\0" + self.host_cert[2:]
        return b"\0\0" + self.host_cert + pair.cert_create(self.key.public_key(), self.ca)

    # --- TLS
    def record(self, kind, data):
        if self.encrypted:
            nonce = os.urandom(8)
            aad = struct.pack(">QBHH", self.tx_seq, kind, 0x303, len(data))
            self.tx_seq += 1
            data = nonce + AESGCM(self.tx_key).encrypt(self.tx_salt + nonce, data, aad)
        return struct.pack(">BHH", kind, 0x303, len(data)) + data

    def read(self, data, encrypted):
        kind, version, n = struct.unpack(">BHH", data[:5])
        body, rest = data[5:5 + n], data[5 + n:]
        assert version == 0x303 and len(body) == n
        if encrypted:
            aad = struct.pack(">QBHH", self.rx_seq, kind, 0x303, n - 24)
            self.rx_seq += 1
            body = AESGCM(self.rx_key).decrypt(self.rx_salt + body[:8], body[8:], aad)
        return kind, body, rest

    def handshake(self, kind, body):
        message = bytes([kind]) + len(body).to_bytes(3, "big") + body
        self.transcript += message
        return message

    def answer(self, request):
        if self.phase < 2:
            assert request[:4] == b"\x44\0\0\0"
            return self.hello(request[4:]) if self.phase == 0 else self.finish(request[4:])
        kind, body, rest = self.read(request, True)
        assert not rest
        if kind == 21:
            assert body == b"\1\0"
            reply = self.record(21, b"\1\0")
            self.reset()
            return reply
        assert kind == 23
        self.commands.append(body.hex())
        return self.record(23, self.status)

    def hello(self, data):
        kind, body, rest = self.read(data, False)
        assert kind == 22 and not rest and body[0] == 1
        assert body[38:] == CLIENT_HELLO_TAIL
        self.transcript = body
        server_random = os.urandom(32)
        self.randoms = body[6:38] + server_random
        self.phase = 1
        return self.record(22, self.handshake(
            2, b"\x03\x83" + server_random + b"\x07" + os.urandom(7) + b"\xc0\x2e\0") +
            self.handshake(13, b"\x01\x40\0\0") + self.handshake(14, b""))

    def finish(self, data):
        kind, body, rest = self.read(data, False)
        assert kind == 22 and body[:12] == bytes.fromhex("0b0001980001900001900000")
        cert, point = body[12:412], body[416:481]
        assert body[412:416] == b"\x10\0\0\x41" and body[481] == 15
        assert cert == self.host_cert
        self.transcript += body[:481]
        self.host.verify(body[485:], hashlib.sha256(self.transcript).digest(),
                         ec.ECDSA(Prehashed(hashes.SHA256())))
        self.transcript += body[481:]
        premaster = self.key.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point))
        master = prf(premaster, b"master secret", self.randoms, 48)
        block = prf(master, b"key expansion", self.randoms, 72)
        self.rx_key, self.tx_key = block[:32], block[32:64]
        self.rx_salt, self.tx_salt = block[64:68], block[68:]
        self.rx_seq = self.tx_seq = 0

        kind, body, rest = self.read(rest, False)
        assert (kind, body) == (20, b"\1")
        kind, body, rest = self.read(rest, True)
        digest = hashlib.sha256(self.transcript).digest()
        assert kind == 22 and not rest
        assert body == b"\x14\0\0\x0c" + prf(master, b"client finished", digest, 12)

        reply = self.record(20, b"\1")
        self.encrypted = self.active = True
        self.phase = 2
        return reply + self.record(
            22, b"\x14\0\0\x0c" + prf(master, b"server finished", digest, 12))


def run(path, sensor, rounds=1, disturb=None):
    """Runs the harness. disturb(n, reply) may change or drop the n-th reply."""
    process = subprocess.Popen([HARNESS, path, str(rounds)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    results, n = [], 0
    for line in process.stdout:
        if line[0] in "RL":
            results.append(line.strip())
            sensor.reset()
            n = 0
            continue
        if line[0] == "S":
            reply = str(int(sensor.active))
        else:
            try:
                reply = sensor.answer(bytes.fromhex(line[2:]))
            except Exception:
                if not disturb:
                    raise
                reply = b"\x04\x04"
            n += 1
            if disturb:
                reply = disturb(n, reply)
            reply = "!" if reply is None else reply.hex()
        with contextlib.suppress(BrokenPipeError):
            process.stdin.write(reply + "\n")
            process.stdin.flush()
    errors = process.stderr.read()
    process.wait()
    # The harness is built with sanitizers that abort on any finding.
    assert process.returncode in (0, 1) and "ERROR" not in errors, errors[-3000:]
    return results


def expect(name, results, text, count=1):
    assert len(results) == count and all(text in r for r in results), (name, results[:3])
    print(f"ok  {name}")


def raises(name, text, function, *args):
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            function(*args)
    except pair.PairError as e:
        assert text in str(e), (name, e)
        print(f"ok  {name}")
    else:
        raise AssertionError(name)


def keep(n, reply):
    return reply


with tempfile.TemporaryDirectory() as tmp:
    def store(name, content, mode=0o600):
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(content)
        os.chmod(path, mode)
        return path

    # --- pairing
    sensor = Sensor()
    good = tmp + "/sub/good"
    pair.pair(sensor, good, sensor.ca.public_key())
    with open(good, "rb") as f:
        data = f.read()
    assert len(data) == 868 and os.stat(good).st_mode & 0o777 == 0o600
    assert os.listdir(tmp + "/sub") == ["good"]
    print("ok  pairing stored with mode 0600")

    raises("sensor certificate signed by someone else", "not genuine",
           pair.pair, Sensor(), tmp + "/sub/x")
    refusing = Sensor()
    refusing.pair_status = b"\x04\x04"
    raises("sensor refuses to pair", "status 0404",
           pair.pair, refusing, good, refusing.ca.public_key())
    swapping = Sensor()
    swapping.swap_key = True
    raises("sensor returns another host certificate", "foreign",
           pair.pair, swapping, good, swapping.ca.public_key())
    with open(good, "rb") as f:
        assert f.read() == data and os.listdir(tmp + "/sub") == ["good"]
    print("ok  failed pairing keeps the old file and leaves nothing behind")

    version = bytearray(38)
    version[10:12], version[24], version[25], version[37] = b"\x0a\x01", 1, 0x20, 3
    with contextlib.redirect_stdout(io.StringIO()):
        pair.check_version(bytes(version))
    for i, value in ((0, 1), (10, 9), (11, 2), (24, 0), (25, 0), (37, 1)):
        other = bytearray(version)
        other[i] = value
        raises(f"version byte {i} = {value} refused", "un", pair.check_version, bytes(other))

    # --- light
    expect("200 sessions", run(good, sensor, 200), "R 1", 200)
    assert sensor.commands == [AL0_ON, LED_READY] * 200
    print("ok  commands are the ones that work on a real sensor")

    stranger = Sensor()
    stranger.host, stranger.host_cert = sensor.host, sensor.host_cert
    expect("sensor with another key", run(good, stranger, 1, keep), "R 0")
    sensor.status = b"\x04\x04"
    expect("command refused", run(good, sensor), "status 0x0404")
    sensor.status = b"\0\0"
    expect("sensor silent", run(good, sensor, 1, lambda n, r: None), "timeout")

    expect("file readable by others", run(store("a", data, 0o644), sensor), "wrong type")
    expect("file too short", run(store("b", data[:-1]), sensor), "wrong type")
    os.symlink(good, tmp + "/link")
    expect("symbolic link", run(tmp + "/link", sensor), "LOAD")
    expect("missing file", run(tmp + "/none", sensor), "LOAD")
    expect("key does not fit", run(store("c", b"\1" + data[1:]), sensor), "no valid keys")
    expect("only zeros", run(store("d", bytes(868)), sensor), "malformed")

    # --- noise
    rnd = random.Random(1)

    def disturb(n, reply):
        if rnd.random() < 0.55 and n < 4:
            return reply
        reply = bytearray(reply)
        kind = rnd.randrange(6)
        if kind == 0:
            del reply[rnd.randrange(len(reply) + 1):]
        elif kind == 1:
            reply += rnd.randbytes(rnd.randrange(1, 60))
        elif kind == 2:
            reply = rnd.randbytes(rnd.randrange(4096))
        elif kind == 3:
            return None
        else:
            for _ in range(rnd.randrange(1, 4)):
                reply[rnd.randrange(min(len(reply), 90))] = rnd.randrange(256)
        return bytes(reply)

    messages = Counter()
    for _ in range(20):
        messages.update(run(good, sensor, 500, disturb))
    assert sum(messages.values()) == 10000 and len(messages) > 10
    print(f"ok  10000 disturbed sessions, {len(messages)} different outcomes, no memory errors")

    for _ in range(300):
        broken = bytearray(data)
        broken[rnd.randrange(68 + 140)] ^= 1 << rnd.randrange(8)
        result = run(store("e", broken), sensor, 1, keep)
        assert result[0][:3] in ("R 0", "LOA"), result
    print("ok  300 damaged pairing files refused")
print("All tests passed")
