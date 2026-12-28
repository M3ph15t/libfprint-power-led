#!/bin/bash
# SPDX-License-Identifier: LGPL-2.1-or-later
# Tests the TLS module and the pairing tool without hardware.
# Needs gcc, git, pkg-config, glib2, openssl 3 or later and python-cryptography.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT

cd "$work"
GIT_CEILING_DIRECTORIES=$(dirname "$work") git apply --include='*/synaptics-led.*' "$here"/../patches/*.patch
driver=libfprint/drivers/synaptics
# shellcheck disable=SC2046
${CC:-gcc} -g -O1 -Wall -Wextra -Wno-unused-parameter -D_GNU_SOURCE ${SANITIZE--fsanitize=address,undefined -fno-sanitize-recover=all} \
  -I"$driver" "$here/harness.c" "$driver/synaptics-led.c" -o harness \
  $(pkg-config --cflags --libs gio-2.0 libcrypto)
python3 -I "$here/test_led.py" ./harness
