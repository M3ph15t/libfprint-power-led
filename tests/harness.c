/* SPDX-License-Identifier: LGPL-2.1-or-later
 *
 * Drives synaptics-led.c over stdin and stdout, one line per request:
 *   "X <hex>"  bulk request, answered with the reply in hex or "!" for a timeout
 *   "S"        asks for the TLS status, answered with 0 or 1
 *   "R <ok> <message>" / "LOAD <message>"  results
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "synaptics-led.h"

static gssize
exchange (gpointer user_data, const guint8 *request, gsize request_len,
          guint8 *reply, gsize reply_size, GError **error)
{
  static char line[20000];
  gsize n;

  printf ("X ");
  for (gsize i = 0; i < request_len; i++)
    printf ("%02x", request[i]);
  printf ("\n");
  fflush (stdout);

  if (!fgets (line, sizeof (line), stdin) || line[0] == '!')
    {
      g_set_error_literal (error, G_IO_ERROR, G_IO_ERROR_TIMED_OUT, "timeout");
      return -1;
    }
  n = MIN (strcspn (line, "\n") / 2, reply_size);
  for (gsize i = 0; i < n; i++)
    {
      unsigned int value = 0;

      sscanf (line + 2 * i, "%2x", &value);
      reply[i] = value;
    }
  return n;
}

static gboolean
tls_active (gpointer user_data, gboolean *active, GError **error)
{
  char line[16];

  printf ("S\n");
  fflush (stdout);
  if (!fgets (line, sizeof (line), stdin))
    {
      g_set_error_literal (error, G_IO_ERROR, G_IO_ERROR_FAILED, "end of input");
      return FALSE;
    }
  *active = line[0] == '1';
  return TRUE;
}

int
main (int argc, char **argv)
{
  const SynapticsLedIo io = { exchange, tls_active, NULL };
  int rounds = argc > 2 ? atoi (argv[2]) : 1;

  g_autoptr(GError) load_error = NULL;
  g_autoptr(GBytes) pairing = NULL;

  if (argc < 2)
    return 2;
  pairing = synaptics_led_load_pairing (argv[1], &load_error);
  if (!pairing)
    {
      printf ("LOAD %s\n", load_error->message);
      return 1;
    }

  for (int i = 0; i < rounds; i++)
    {
      g_autoptr(GError) error = NULL;
      gboolean ok = synaptics_led_enable (&io, pairing, &error);

      printf ("R %d %s\n", ok, ok ? "" : error->message);
      fflush (stdout);
    }
  return 0;
}
