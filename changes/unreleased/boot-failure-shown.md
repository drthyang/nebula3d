- **Fix: the in-browser console says when its engine cannot start, and can try
  again.** When a file of the start-up was refused, the Configure page stayed
  on *Installing nebula3d package…* for ever, with **Load volume…** and **Use
  demo** disabled and no message. The panel now shows the step that failed and
  the reason, for instance *HTTP 403 for …/nebula3d-0.7.0-py3-none-any.whl*. When a
  file did not arrive it adds that a network or security filter may be blocking
  it, and it points to the native version (`nebula3d-web`). **Try again** starts
  the engine without a reload, and so do **Load volume…** and **Use demo**.
  - This holds for every file of the start-up: the Python runtime, numpy, scipy,
    h5py and micropip, the wheel's manifest and the wheel, and the worker's own
    script. Refused with HTTP 403, the runtime's WebAssembly file used to leave
    the page waiting with no error at all, and a refused package or wheel gave an
    error about something else (*No module named 'numpy'*, *File is not a zip
    file*).
  - It holds for a file that breaks off halfway too: the panel names it and says
    that it did not arrive whole. A runtime cut short used to leave the page
    waiting, like a refused one.
  - A failed start is no longer repeated behind the page. The page's own queries
    used to start it four times, each time adding a Python runtime to the same
    worker. It is now tried once, and its worker is closed.
  - The banner of a volume sent by the NeXus Viewer no longer says the engine is
    starting after it failed. The engine is tried again when the volume arrives.
  - A cancel during the start-up, followed at once by another start, no longer
    loses track of the new one, and a late error of the engine that was let go no
    longer stops the new one.
  - An engine that started and stopped later is called stopped, not failed to
    start.
  - The advice to build the wheel with `make web-wheel` shows only in a
    development build, not to a visitor of the page.
