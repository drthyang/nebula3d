- **Fix: results made by an earlier version, or in another precision, are made
  again instead of reused with no message (THY-121).** A resumed run reused a
  stage's output whenever its input and settings were the same, whichever
  version had computed it: a hexagonal volume processed before pull request
  241 kept its old punch, and everything after it, and a float32 run (the
  browser's) reused a float64 run's outputs, and the other way round.
  - Each stage now has a number for its calculation, raised by hand when its
    results change, and its outputs record it. A resumed run makes an output
    again when another number made it, and the stages after it with it; the
    Configure page's stage track says why ("the Bragg punch has changed since
    it was made (calculation 1, now 2)"). Outputs of stages whose number did
    not change stay valid, and so do outputs written before the numbers (they
    read as the first, 1).
  - The punch's number is 2, for pull request 241. Its change touched the
    own-width footprint on oblique cells only, so an earlier punch on a cubic,
    tetragonal or orthorhombic cell, written by 0.5.0 or later, stays valid
    (read from the file's cell and version, at no cost); on a hexagonal,
    monoclinic or triclinic cell the punch and every stage after it are made
    once more, a punch made with another footprint than "own" too (no hashes
    were taken of those). A right-angled punch from before 0.5.0 is made once
    more as well: pull request 215 changed the peak widths it records. The
    other stages, the ΔPDF and the consistency check are 1.
  - Before a run starts, every saved output it reads or keeps, and the
    outputs those were made from, back to the raw input, is checked: if one
    is out of date and the run does not make it again (a forced run of later
    stages, the ΔPDF alone, a tuning trial on a dataset's outputs), the run
    refuses and names the stage to run from; it never builds on it. The page
    and NEBULA Pilot run every enabled stage and make that output again. The
    raw input is never judged. A stage output that records nothing cannot be
    checked: a run of later stages reads it as it is, and its log says so.
  - An output written in another storage precision than the run's is made
    again ("it was computed in float64, and this run computes in float32"),
    read from the precision every file already records, so files written
    before are judged by theirs.
  - The consistency check is made again, and served as no check, when its
    file cannot be read, when it is older than its ΔPDF (a run stopped between
    the two), or when another number made it.
  - Nothing computed changes. The records gain the number (the stage record's
    `calculation`; the ΔPDF's `calculation` log; the check's JSON, whose
    number the server leaves out of the metrics it serves).
  - The same-bits gate now fails when a stage's output moves and its number
    did not, and it runs the pipeline on a synthetic hexagonal volume too,
    where a change like pull request 241's shows; the cubic demo cannot. A
    comparison with declared changes has a verdict of its own, "declared"
    (it passes); "identical" now means that no bit moved. It does not see a
    forgotten number behind a stage that moved, and lists such stages.
  - `examples/run_pipeline.py` still skips a stage whose output exists,
    whichever version made it: run it with FORCE after an upgrade.
