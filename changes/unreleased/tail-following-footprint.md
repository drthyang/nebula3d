- **Bragg punch: a Tail-following footprint you pick per run.** *Configure →
  Bragg punch → Footprint* has a fourth choice, *Tail-following (shared
  profile, H guard off)* (`punch_footprint="tail"`). It is the Profile-matched
  hole with the H guard off, for peaks with a skirt in every direction: the
  guard stops the Profile-matched hole 0.12 r.l.u. from its node's H plane,
  and such a skirt reaches further.
  - Nothing switches to it. The default stays *Own width*, a run with nothing
    changed cuts the holes it cut before, to the last bit, and auto mode's
    pre-run sensing leaves a Tail-following you picked alone.
  - With a modulation declared the H guard holds as it is set (blank:
    0.12 r.l.u.), so the planes it protects stay unpunched. With none
    declared the guard is off whatever the field holds: the field is greyed
    and reads *off*, and what was typed is kept for when it applies again.
  - With no modulation declared it cuts the same voxels as *Profile-matched*
    with the H guard set to 0. *Profile-matched* itself is unchanged.
  - NEBULA Pilot can set it (`punchFootprint` `tail`) when you ask; its
    settings text tells it not to propose it itself, in chat as in tuning, and
    the pre-run Bragg sensing recommends nothing in its place. Where the guard
    does nothing, Pilot's current settings leave `punchHGuard` out.
  - The Bragg profile page names the footprint (*tail footprint*) and, for
    such a run, no longer says the holes were trimmed to ±0.12 r.l.u.: it
    says the guard was off unless a modulation was declared, and says so of a
    peak that fell back to the ellipsoid without calling its hole
    Tail-following.
