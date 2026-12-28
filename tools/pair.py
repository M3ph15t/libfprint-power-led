#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pairs a Synaptics 06cb:0106 fingerprint sensor with this Linux installation.

The sensor only switches the power LED for a host it has been paired with. This
tool creates a new key, has the sensor certify it, and stores the result for the
patched libfprint. It enrolls and deletes no fingerprints and never writes to
the sensor's storage partitions.

  pair.py --check    read the sensor version only, change nothing
  pair.py            pair, after asking for confirmation

The pairing may invalidate the one made by Windows. See README.md first.

The protocol was documented by the synaTudor project
(https://github.com/Popax21/synaTudor) and by
https://github.com/AvrumFeldman/synaTudorMiS, both LGPL-2.1-or-later.
"""
import argparse
import contextlib
import ctypes
import errno
import fcntl
import glob
import hmac
import os
import struct
import sys
import tempfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

VENDOR, PRODUCT = "06cb", "0106"
DEFAULT_PATH = "/etc/libfprint/synaptics-led.pairing"

EP_OUT, EP_IN = 0x01, 0x81
USBDEVFS_CONTROL = 0xC0185500
USBDEVFS_BULK = 0xC0185502
USBDEVFS_CLAIM = 0x8004550F
USBDEVFS_RELEASE = 0x80045510
USBDEVFS_RESET = 0x5514

CMD_GET_VERSION = 0x01
CMD_PAIR = 0x93

FIELD = 68
CERT_SIZE = 400
CERT_HEAD = struct.Struct("<HH68s68sxB")
CERT = struct.Struct("<HH68s68sxBH256s")
CERT_MAGIC, CURVE_P256 = 0x5F3F, 23
PUBLIC_PART = 4 + 2 * FIELD  # header and public key

# Public key that signs the certificates of sensors with firmware 10.1 and the
# "key flag". Other sensors use other keys and are not supported here.
SENSOR_CA = ec.EllipticCurvePublicNumbers(
    int.from_bytes(bytes.fromhex(
        "dcdfdc110665239fe3b7d85b19a5a665f469e408521a3bae061870b9936265cb"), "little"),
    int.from_bytes(bytes.fromhex(
        "dcbf447e63191f88b406b191ca1e57ba402f50891079be59c1b397e04e4200a7"), "little"),
    ec.SECP256R1()).public_key()


class PairError(Exception):
    pass


class _Bulk(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _Control(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint8), ("request", ctypes.c_uint8),
                ("value", ctypes.c_uint16), ("index", ctypes.c_uint16),
                ("len", ctypes.c_uint16), ("timeout", ctypes.c_uint32),
                ("data", ctypes.c_void_p)]


class UsbSensor:
    """The sensor over usbfs, so that pyusb is not needed."""

    def __init__(self):
        self.fd = os.open(self._find(), os.O_RDWR | os.O_CLOEXEC)
        try:
            self._claim()
        except OSError as e:
            os.close(self.fd)
            if e.errno == errno.EBUSY:
                raise PairError("the sensor is in use, stop fprintd first: "
                                "systemctl stop fprintd") from e
            raise

    @staticmethod
    def _find():
        def read(directory, name):
            with open(os.path.join(directory, name), encoding="ascii") as f:
                return f.read().strip()

        for path in glob.glob("/sys/bus/usb/devices/*/idVendor"):
            d = os.path.dirname(path)
            if (read(d, "idVendor"), read(d, "idProduct")) == (VENDOR, PRODUCT):
                return "/dev/bus/usb/%03d/%03d" % (int(read(d, "busnum")),
                                                   int(read(d, "devnum")))
        raise PairError(f"no sensor {VENDOR}:{PRODUCT} found")

    def _claim(self):
        fcntl.ioctl(self.fd, USBDEVFS_CLAIM, struct.pack("I", 0))

    def _bulk(self, ep, buf):
        return fcntl.ioctl(self.fd, USBDEVFS_BULK,
                           _Bulk(ep, len(buf), 5000, ctypes.addressof(buf)))

    def reset(self):
        fcntl.ioctl(self.fd, USBDEVFS_RELEASE, struct.pack("I", 0))
        fcntl.ioctl(self.fd, USBDEVFS_RESET, 0)
        self._claim()

    def command(self, data):
        out = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        if self._bulk(EP_OUT, out) != len(data):
            raise PairError("short write to the sensor")
        reply = (ctypes.c_ubyte * 4096)()
        return bytes(reply[:self._bulk(EP_IN, reply)])

    def tls_active(self):
        buf = (ctypes.c_ubyte * 2)()
        fcntl.ioctl(self.fd, USBDEVFS_CONTROL,
                    _Control(0xC0, 0x14, 0, 0, 2, 2000, ctypes.addressof(buf)))
        return bytes(buf) != b"\0\0"

    def close(self):
        os.close(self.fd)


def host_signing_key():
    """Key the sensor expects host certificates to be signed with.

    It is the same for every sensor: the Windows driver derives it from these
    constants, and synaTudor has published them. It protects nothing.
    """
    secret = bytes.fromhex("717cd72d0962bc4a2846138dbb2c2419")
    seed = b"HS_KEY_PAIR_GEN" + bytes.fromhex("2512a76407065f383846139d4bec2033aaaa")
    a = hmac.digest(secret, seed, "sha256")
    value = int.from_bytes(hmac.digest(secret, a + seed, "sha256"), "little")
    return ec.derive_private_key(value, ec.SECP256R1())


def cert_create(public_key, signer, cert_type=0):
    n = public_key.public_numbers()
    fields = (CERT_MAGIC, CURVE_P256, n.x.to_bytes(FIELD, "little"),
              n.y.to_bytes(FIELD, "little"), cert_type)
    signature = signer.sign(CERT_HEAD.pack(*fields), ec.ECDSA(hashes.SHA256()))
    return CERT.pack(*fields, len(signature), signature)


def cert_verify(cert, ca):
    """Checks a certificate and returns its public key."""
    if len(cert) != CERT_SIZE:
        raise PairError("certificate has the wrong size")
    magic, curve, x, y, _, size, signature = CERT.unpack(cert)
    if magic != CERT_MAGIC or curve != CURVE_P256 or size > len(signature):
        raise PairError("malformed certificate")
    try:
        key = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "little"),
                                            int.from_bytes(y, "little"),
                                            ec.SECP256R1()).public_key()
        ca.verify(signature[:size], cert[:CERT_HEAD.size], ec.ECDSA(hashes.SHA256()))
    except (ValueError, InvalidSignature) as e:
        raise PairError("certificate is not genuine") from e
    return key


def check_version(reply):
    """Refuses every sensor state the pairing has not been tested with."""
    if len(reply) != 38 or reply[:2] != b"\0\0":
        raise PairError("unexpected answer to GET_VERSION: status " + reply[:2].hex())
    build = struct.unpack_from("<I", reply, 6)[0]
    print(f"Firmware {reply[10]}.{reply[11]:02d}.{build}")
    if reply[10:12] != b"\x0a\x01" or not reply[25] & 0x20:
        raise PairError("untested firmware version or key type")
    if reply[37] & 0xF != 3 or not reply[24] & 1:
        raise PairError("untested provisioning state")


def pair(sensor, path, ca=SENSOR_CA):
    """Pairs the sensor and stores private key, host and sensor certificate."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, mode=0o755, exist_ok=True)

    # Before touching the sensor: make sure that the key can be stored.
    fd, temporary = tempfile.mkstemp(prefix=".pairing-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            key = ec.generate_private_key(ec.SECP256R1())
            f.write(key.private_numbers().private_value.to_bytes(FIELD, "little"))
            f.flush()
            os.fsync(f.fileno())

            sent = cert_create(key.public_key(), host_signing_key())
            reply = sensor.command(bytes([CMD_PAIR]) + sent)
            if reply[:2] != b"\0\0" or len(reply) != 2 + 2 * CERT_SIZE:
                raise PairError(f"the sensor refused to pair: status {reply[:2].hex()}, "
                                f"{len(reply)} bytes")
            # The first one is our own certificate, changed by the sensor: it has
            # type 2 and a 32 byte tag only the sensor can check. The sensor wants
            # to see exactly this one in every TLS handshake.
            host_cert, sensor_cert = reply[2:2 + CERT_SIZE], reply[2 + CERT_SIZE:]
            if host_cert[:PUBLIC_PART] != sent[:PUBLIC_PART]:
                raise PairError("the sensor returned a foreign host certificate")
            cert_verify(sensor_cert, ca)

            f.write(host_cert + sensor_cert)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--check", action="store_true",
                   help="only check whether the sensor is supported, change nothing")
    p.add_argument("--output", default=DEFAULT_PATH, help="default: %(default)s")
    p.add_argument("--force", action="store_true", help="replace an existing pairing")
    args = p.parse_args()

    if not args.check and os.path.lexists(args.output) and not args.force:
        raise PairError(f"{args.output} exists already, the sensor is probably paired. "
                        "Use --force to pair again")
    sensor = UsbSensor()
    try:
        if args.check:
            check_version(sensor.command(bytes([CMD_GET_VERSION])))
            print("This sensor is supported. Nothing was changed.")
            return
        sensor.reset()
        check_version(sensor.command(bytes([CMD_GET_VERSION])))
        if sensor.tls_active():
            raise PairError("the sensor still has a TLS session")
        print("Pairing gives the sensor a new host key. If this computer also runs Windows,\n"
              "you may have to set up Windows Hello fingerprint sign-in again afterwards.")
        if input('Type "pair" to continue: ').strip() != "pair":
            raise PairError("cancelled, nothing was changed")
        pair(sensor, args.output)
        sensor.reset()
        print(f"Paired. The key is in {args.output}, keep it private.")
    finally:
        sensor.close()


if __name__ == "__main__":
    try:
        main()
    except (PairError, OSError, EOFError) as error:
        sys.exit(f"pair.py: {error}")
