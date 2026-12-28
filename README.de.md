# libfprint-power-led

[English](README.md) | Deutsch

Bei manchen HP-Notebooks leuchtet die Power-LED hell auf, während der Fingerabdruckleser auf einen Finger wartet. Unter Windows geht das, unter Linux nicht. Dieser Patch für [libfprint](https://fprint.freedesktop.org/) rüstet es für den Synaptics-Leser `06cb:0106` nach.

Er wirkt überall, wo fprintd nach einem Finger fragt, zum Beispiel am Sperrbildschirm und im Anmeldefenster von KDE. fprintd selbst bleibt unverändert.

## Passt das zu meinem Gerät?

```sh
lsusb -d 06cb:0106
```

Kommt eine Zeile zurück, hast du diesen Leser. Getestet ist der Patch auf **einem** Rechner: HP ZBook Ultra G1a mit Leser-Firmware 10.01.4443061, unter CachyOS mit libfprint 1.94.100 und fprintd 1.94.5. Andere Leser lässt der Patch in Ruhe, und das Kopplungswerkzeug lehnt unbekannte Firmware-Versionen ab.

## Vorher lesen

- **Windows:** Der Leser muss mit Linux gekoppelt werden. Nutzt du auf dem Rechner auch Windows, musst du Windows Hello danach womöglich neu einrichten. Das habe ich nicht getestet, halte also Passwort oder PIN bereit.
- **Deine Fingerabdrücke:** Die Kopplung legt keine an und löscht keine. Der gespeicherte Finger auf dem Testrechner funktionierte danach weiter.
- **Sicherheit:** Der Patch ergänzt einen Dienst, der als root läuft, um rund 1.000 Zeilen C, darunter einen kleinen TLS-Client. Eine unabhängige Sicherheitsprüfung gab es nicht.
- **Tempo:** Das Öffnen des Lesers dauert 0,39 s länger, das Schließen 0,26 s.
- **Updates:** Aktualisiert deine Distribution libfprint, ersetzt sie die gepatchte Fassung. Die Anmeldung per Finger geht weiter, aber das Licht ist weg, bis du das Paket neu baust.

Scheitert das Licht, steht der Fehler im Protokoll und die Fingerabfrage läuft wie gewohnt. Behalte trotzdem dein Passwort als Ersatz.

## Installieren unter Arch Linux und CachyOS

1. Paket bauen und installieren:

   ```sh
   git clone https://github.com/M3ph15t/libfprint-power-led.git
   cd libfprint-power-led/packaging/arch
   makepkg -si
   ```

   Ohne Kopplungsdatei verhält sich die gepatchte Bibliothek wie das Original.

2. Prüfen, ob der Leser unterstützt wird. Das ändert nichts:

   ```sh
   cd ../..
   sudo pacman -S --needed python-cryptography
   sudo systemctl stop fprintd
   sudo python3 tools/pair.py --check
   ```

3. Den Leser koppeln. Das Werkzeug fragt vorher nach, zur Bestätigung tippst du `pair`:

   ```sh
   sudo python3 tools/pair.py
   ```

   Dabei entsteht `/etc/libfprint/synaptics-led.pairing`, lesbar nur für root. Gib die Datei nicht weiter. Geht sie verloren, musst du neu koppeln.

4. Ausprobieren:

   ```sh
   sudo systemctl stop fprintd
   fprintd-verify
   ```

   Die Power-LED sollte hell sein, bis du den Leser berührst.

Auf anderen Distributionen wendest du [den Patch](patches/0001-synaptics-finger-ready-light.patch) auf libfprint 1.94.100 an und baust es wie gewohnt. Das habe ich nicht getestet.

## Abschalten oder entfernen

Nur das Licht abschalten: Kopplungsdatei umbenennen und den Dienst neu starten lassen.

```sh
sudo mv /etc/libfprint/synaptics-led.pairing /etc/libfprint/synaptics-led.pairing.off
sudo systemctl stop fprintd
```

Zurück zur Original-Bibliothek:

```sh
sudo pacman -S libfprint
sudo systemctl stop fprintd
```

## Wenn das Licht ausbleibt

```sh
journalctl -b -u fprintd | grep -i light
```

| Meldung | Bedeutung |
|---|---|
| nichts | Das Original-libfprint ist installiert, oder die Kopplungsdatei fehlt |
| `wrong type, owner, mode or size` | Die Kopplungsdatei muss root gehören, die Rechte 600 haben und 868 Bytes groß sein |
| `sensor refused SIG_AL0_PIN` oder ein TLS-Fehler | Die Kopplung passt nicht mehr, zum Beispiel weil der Leser woanders neu gekoppelt wurde. `pair.py --force` ausführen |

## Was getestet ist

| Prüfung | Ergebnis |
|---|---|
| Fingerabfrage, KDE-Anmeldefenster, KDE-Sperrbildschirm | LED hell, Finger erkannt |
| Nach der Abfrage und nach einem Abbruch | LED wieder normal |
| Kopplungsdatei mit falschem Schlüssel | LED bleibt normal, Finger trotzdem erkannt |
| Leser 60-mal öffnen und schließen | kein Fehler |
| Testreihe von libfprint | 129 von 129 bestanden |

Anmeldefenster und Abbruch sind mit einem etwas früheren Stand getestet, der das Licht noch per Befehl statt per USB-Reset ausschaltete.

**Nicht getestet:** Ruhezustand während einer Abfrage, Anmeldung direkt nach dem Hochfahren und Windows Hello nach der Kopplung. Gekoppelt wurde mit einem früheren Skript. `pair.py` sendet dieselbe Anfrage und ist gegen die echte Antwort des Lesers geprüft, am Gerät lief aber nur `--check`.

`tests/run.sh` prüft das TLS-Modul und das Kopplungswerkzeug gegen einen nachgebauten Leser. Ein echter Leser ist dafür nicht nötig.

## Wie es funktioniert

Der Leser kann ein Signal namens `SIG_AL0_PIN` setzen, daraufhin stellt das Notebook die Power-LED hell. Er nimmt den Befehl nur über eine verschlüsselte Sitzung mit einem Rechner an, mit dem er gekoppelt ist. Der Patch baut vor jeder Abfrage so eine Sitzung auf, sendet das Signal und schließt sie wieder. Danach löscht ein USB-Reset das Licht. Die Einzelheiten stehen auf Englisch in [docs/protocol.md](docs/protocol.md).

## Dank und Lizenz

Das Protokoll haben [Popax21/synaTudor](https://github.com/Popax21/synaTudor), [vojtapl/synaTudorMiS](https://github.com/vojtapl/synaTudorMiS) und [AvrumFeldman/synaTudorMiS](https://github.com/AvrumFeldman/synaTudorMiS) entschlüsselt. Das letzte ist ein vollständiger Treiber für das Schwestermodell `06cb:00f9` und hat gezeigt, dass das Licht unter Linux geht. Das Paket baut auf dem von Arch Linux auf.

Lizenz: [LGPL-2.1-or-later](LICENSE), wie libfprint. Das Projekt steht in keiner Verbindung zu HP, Synaptics oder dem libfprint-Projekt.
