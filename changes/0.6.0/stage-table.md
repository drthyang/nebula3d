- **Tidy-up: one table of the pipeline's stages.** Which files a stage
  writes, in what order, with which side files and under which switch was
  written out by hand in about ten places: the runner's seven blocks, the
  reuse rule, the tuning runs, the outputs set aside before an auto-mode
  fix, the dataset listing, the browser's WebGPU path, the same-bits
  runner and two lists in the console. One table now holds it
  (`nebula3d.stages`): each stage's name, switch, output and side files
  (the ring diagnostics by ring model, the check's figure by its setting),
  how its record is made, the tuning stage it is tried in and how the
  listing shows it. The runner loops over it; the others read it, and
  their copies are gone. The check stage and the WebGPU ΔPDF are now
  decided by the reuse rule (`resume_plan`) like every other stage, rather
  than again on their own; the ΔPDF's and the check's writes are shared by
  the CPU and GPU paths. The console's lists are held to the table by a
  test on each side (`stageTable.json`). Nothing computed, written,
  recorded or reused changes, and no log line: the same-bits gate is
  identical after each step, and the stage records, file names and
  progress messages are as before.
