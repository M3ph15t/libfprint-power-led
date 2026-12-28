# Protocol notes

Measured on a Synaptics `06cb:0106` with firmware 10.01.4443061 and configuration ID `0xfb7`, unless marked otherwise.

## The light

| Command | Unencrypted | Through TLS |
|---|---|---|
| `SIG_AL0_PIN` = 1 (`0xab`, 37 bytes) | refused with `0x0404` | accepted, the LED turns bright |
| `LED_EX2` (`0x39`, 125 bytes) | accepted, nothing visible | accepted, only sent after the signal so far |

- `SIG_AL0_PIN` alone is enough. The patch also sends `LED_EX2`, because the driver for the sister model `06cb:00f9` does.
- The light stays on when the TLS session is closed and during normal BMKT commands, which libfprint uses for fingerprint prompts.
- A USB reset switches it off.
- In HP's Windows driver 6.0.203.1110, setting the signal is tied to configuration `0xfb7` and to a function named `EnablePowerButton(false)`. The signal therefore probably also blocks the power button during a prompt. I have not tested that.

## Order of commands

After the BMKT command `FPS_INIT`, the sensor refuses the signal and new TLS sessions until the next USB reset. The patch therefore works in this order:

1. Open the device: TLS handshake, `SIG_AL0_PIN`, `LED_EX2`, close TLS, `FPS_INIT`.
2. Prompt for the finger as usual.
3. Close the device: `POWER_DOWN_NOTIFY`, then a USB reset. This switches the light off and prepares the sensor for the next time.

When libfprint probes the sensor, it normally sends `FPS_INIT` as well. The patch skips that if there is a pairing file.

## Pitfalls

- **Pause between commands:** If a command follows the previous reply immediately, the USB endpoint stalls now and then. Without a pause there were 52 stalls in 24 rounds, with 0.2 ms or more none in 84. The patch waits 2 ms.
- **Broken sessions:** A TLS session that was cut off survives a USB reset. `GET_VERSION` ends it: The sensor answers once with an error and then works normally again.

## Pairing

`pair.py` sends `PAIR` (`0x93`) with a 400-byte host certificate. The certificate is signed with a key that is the same for all sensors. The reply contains two certificates:

1. The host certificate, changed by the sensor: type 2, with a 32-byte tag instead of the signature. The sensor expects exactly this version in every TLS handshake.
2. The sensor's own certificate, signed by Synaptics. `pair.py` checks this signature.

The pairing file consists of the private key (68 bytes, little endian) and both certificates, 868 bytes in total. The sensor's host partition, where Windows can store data, was identical before and after pairing.

## TLS

TLS 1.2 with cipher suite `0xc02e`, P-256 and AES-256-GCM. It differs from the standard, so an ordinary TLS library does not work:

- The ClientHello has no length field for the extensions.
- Both length fields of the certificate message count the bare certificate, and two filler bytes follow.
- The key exchange uses the key from the sensor's certificate. The client's point has no length field.
- The transcript is hashed with SHA-256, although the cipher suite specifies SHA-384. The key derivation does use SHA-384.
- The key expansion uses the client random before the server random. The standard has it the other way round.
- The server's Finished message does not cover the client's.

Handshake messages are sent after the prefix `44 00 00 00`, encrypted records without it. The vendor request `0x14` tells whether a session is open.
