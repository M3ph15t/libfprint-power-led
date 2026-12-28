# libfprint-power-led

English | [Deutsch](README.de.md)

On some HP notebooks the power LED lights up brightly while the fingerprint sensor waits for a finger. Windows does this, Linux does not. This patch for [libfprint](https://fprint.freedesktop.org/) adds it for the Synaptics sensor `06cb:0106`.

It works wherever fprintd asks for a finger, for example on the KDE lock screen and in the KDE authentication dialog. fprintd itself stays unchanged.

## Is it for me?

```sh
lsusb -d 06cb:0106
```

If this prints a line, you have this sensor. The patch has been tested on **one** computer: an HP ZBook Ultra G1a with sensor firmware 10.01.4443061, on CachyOS with libfprint 1.94.100 and fprintd 1.94.5. Other sensors are left alone by the patch, and the pairing tool refuses firmware versions it does not know.

## Read this first

- **Windows:** The sensor has to be paired with Linux. If you also use Windows on this computer, Windows Hello may have to be set up again afterwards. I have not tested that, so have your password or PIN ready.
- **Your fingerprints:** The pairing does not enroll or delete any. The finger enrolled on the test computer still worked afterwards.
- **Security:** The patch adds about 1,000 lines of C to a service that runs as root, including a small TLS client. They have had no independent security review.
- **Speed:** Opening the sensor takes 0.39 s longer and closing it 0.26 s.
- **Updates:** When your distribution updates libfprint, it replaces the patched version. Fingerprint login keeps working, but the light is gone until you build the package again.

If the light fails, the error is logged and the fingerprint prompt works as usual. Keep your password as a fallback anyway.

## Install on Arch Linux and CachyOS

1. Build and install the package:

   ```sh
   git clone https://github.com/M3ph15t/libfprint-power-led.git
   cd libfprint-power-led/packaging/arch
   makepkg -si
   ```

   Without a pairing file, the patched library behaves like the original.

2. Check whether the sensor is supported. This changes nothing:

   ```sh
   cd ../..
   sudo pacman -S --needed python-cryptography
   sudo systemctl stop fprintd
   sudo python3 tools/pair.py --check
   ```

3. Pair the sensor. The tool asks for confirmation first, type `pair` to continue:

   ```sh
   sudo python3 tools/pair.py
   ```

   This creates `/etc/libfprint/synaptics-led.pairing`, which only root can read. Keep it private. If you lose it, you have to pair again.

4. Try it:

   ```sh
   sudo systemctl stop fprintd
   fprintd-verify
   ```

   The power LED should be bright until you touch the sensor.

On other distributions, apply [the patch](patches/0001-synaptics-finger-ready-light.patch) to libfprint 1.94.100 and build it as usual. I have not tested that.

## Switch it off or remove it

To switch off only the light, rename the pairing file and restart the service:

```sh
sudo mv /etc/libfprint/synaptics-led.pairing /etc/libfprint/synaptics-led.pairing.off
sudo systemctl stop fprintd
```

To go back to the original library:

```sh
sudo pacman -S libfprint
sudo systemctl stop fprintd
```

## If the light stays off

```sh
journalctl -b -u fprintd | grep -i light
```

| Message | Meaning |
|---|---|
| nothing | The original libfprint is installed, or there is no pairing file |
| `wrong type, owner, mode or size` | The pairing file must belong to root, have mode 600 and be 868 bytes long |
| `sensor refused SIG_AL0_PIN` or a TLS error | The pairing no longer fits, for example because the sensor was paired again elsewhere. Run `pair.py --force` |

## What has been tested

| Test | Result |
|---|---|
| Fingerprint prompt, KDE authentication dialog, KDE lock screen | LED bright, finger recognized |
| After the prompt, and after cancelling it | LED back to normal |
| Pairing file with a wrong key | LED stays normal, finger still recognized |
| Opening and closing the sensor 60 times | no error |
| Test suite of libfprint | 129 of 129 passed |

The authentication dialog and cancelling were tested with a slightly earlier build, which still switched the light off by command instead of by USB reset.

**Not tested:** suspend during a prompt, login right after booting, and Windows Hello after pairing. The pairing itself was done with an earlier script. `pair.py` sends the same request and has been checked against the real answer of the sensor, but only `--check` has been run on the hardware.

`tests/run.sh` tests the TLS module and the pairing tool against a simulated sensor. It needs no hardware.

## How it works

The sensor can drive a signal called `SIG_AL0_PIN`, and the notebook then turns the power LED up. It accepts the command only through an encrypted session with a host it has been paired with. The patch opens such a session before each prompt, sends the signal, and closes the session again. A USB reset switches the light off afterwards. [docs/protocol.md](docs/protocol.md) has the details.

## Credits and license

The protocol was worked out by [Popax21/synaTudor](https://github.com/Popax21/synaTudor), [vojtapl/synaTudorMiS](https://github.com/vojtapl/synaTudorMiS) and [AvrumFeldman/synaTudorMiS](https://github.com/AvrumFeldman/synaTudorMiS). The last one is a complete driver for the sister model `06cb:00f9` and showed that the light works on Linux. The package is based on the one from Arch Linux.

License: [LGPL-2.1-or-later](LICENSE), like libfprint. This project is not affiliated with HP, Synaptics or the libfprint project.
