- **Fix: NEBULA Pilot always uses the settings of the dataset it works on
  (known error in 0.4.0 to 0.7.0).** The Configure form holds one dataset's
  settings at a time. When you opened another sample while the Pilot worked,
  the runs it started from then on took that other sample's settings, and
  their outputs were stored as the first sample's. The Pilot now reads and
  writes the settings of its own dataset, whichever one is open, and leaves
  the form of the open one alone. An edit you make on the Pilot's own dataset
  still reaches its next run, except an edit of the very setting that a tuning
  is trying.
  - **Who is affected:** anyone who opened another sample while the Pilot
    worked: runs and tunings asked for in the chat since 0.4.0, auto mode
    since 0.5.0. A tuning, and auto mode's own changes, could also write their
    values into the other sample's settings. A run started with **Run
    pipeline** was right, and so was the Pilot's work with no other sample
    opened.
  - **How to recognise it:** open the first sample on Configure. If its outputs
    are marked stale, made with other settings, though you changed nothing
    since, this may be why. The mark is not a sure test: it is missing when the
    settings were changed to the other sample's as well. If you opened another
    sample while the Pilot worked, check the settings of both and run again.
    An old report does not show it: its "Settings used" listed the form as it
    stood when the report was opened.
  - **Resume** of an auto run after a saved session is loaded goes on with the
    run's own dataset, not the one that is open, nor the one of a run that was
    paused in the page before. When that dataset is not in the folder, Resume
    is off, unless the run was paused in this same page.
  - A session loaded while an auto run waits for your answer no longer sets that
    run going, or changes the session's own cards.
  - A tuning asked for in the chat writes only the settings it changed, not one
    it tried with the same value (0.04 for 0.040, or what the server takes for a
    blank field). An edit of another setting made meanwhile is kept. One made in
    another browser tab is kept only while the dataset is not the one open in this
    tab.
  - A report's "Settings used" are now those the outputs were made with, as the
    server compares them with the record in each output file. Where that cannot
    be told, the report says "Not known." A 3D-ΔPDF file from an older version,
    stored under a short name, is still listed with the form's settings.
  - The report of the latest auto run is of the sample it ran on. Opened with another
    sample in view, it showed that sample's title, numbers and figures beside
    the run's own log. A report no longer names the choice and reason of a
    later tuning, of the same sample or another.
  - Another temperature of the same sample still starts with the settings of
    the one you came from. Opened for the first time while the Pilot tries a
    change there, it starts with the settings from before that change.
  - A sample whose stored settings come from an older version, and a new sample
    opened after a change of the data folder, start with the defaults for what
    was never set, not with the last sample's values.
  - Settings you typed are kept when you switch datasets even if the browser's
    storage is off or full, until the page is closed or reloaded.
  - Undo of a change on a dataset that is not open now puts back that
    dataset's settings.
