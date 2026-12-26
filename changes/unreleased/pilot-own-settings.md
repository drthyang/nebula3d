- **Fix: NEBULA Pilot always uses the settings of the dataset it works on
  (known error in 0.4.0 to 0.7.0).** The Configure form holds one dataset's
  settings at a time. When you opened another sample while the Pilot worked,
  the runs it started from then on took that other sample's settings, and
  their outputs were stored as the first sample's. The Pilot now reads and
  writes the settings of its own dataset, whichever one is open, and leaves
  the form of the open one alone. An edit you make on the Pilot's own dataset
  still reaches its next run.
  - **Who is affected:** anyone who opened another sample while the Pilot
    worked: runs and tunings asked for in the chat since 0.4.0, auto mode
    since 0.5.0. A tuning, and auto mode's own changes, could also write their
    values into the other sample's settings. A run started with **Run
    pipeline** was right, and so was the Pilot's work with no other sample
    opened.
  - **How to recognise it:** open the first sample on Configure. Its outputs
    are marked stale, made with other settings, though you changed nothing
    since. Check its settings, and those of the other sample, and run again.
    An old report does not show it: its "Settings used" listed the form as it
    stood when the report was opened.
  - A report's "Settings used" are now those the outputs were made with, by
    the record in each output file. Where that cannot be told, the report says
    "Not known."
  - The report of the latest auto run is of the sample it ran on. Opened with another
    sample in view, it showed that sample's title, numbers and figures beside
    the run's own log.
  - Another temperature of the same sample still starts with the settings of
    the one you came from. Opened for the first time while the Pilot tries a
    change there, it starts with the settings from before that change.
  - A sample whose stored settings come from an older version, and a new sample
    opened after a change of the data folder, start with the defaults for what
    was never set, not with the last sample's values.
  - Undo of a change on a dataset that is not open now puts back that
    dataset's settings.
