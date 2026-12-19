- **The Bragg punch's record is written compact.** The record beside the
  punched volume (`*_braggpunched_profile.json`) is now one line of JSON with
  no indentation and no space after a separator; it was indented by two
  spaces. Every value in it is the same (the same numbers to the last digit,
  the same keys in the same order), so anything that parses the file reads
  what it read before; only a tool that reads it line by line sees a
  difference. The file is smaller and quicker to write: on the demo (161³,
  the app's defaults, 188 peaks) 152 kB instead of 257 kB, encoded in 1.2 ms
  instead of 3.5 ms. The console and the
  server parse it, so nothing they show changes; the server's cache tag for
  the record depends on the file's size and date, as it did, and is new
  with each write, as before.
