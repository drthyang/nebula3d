---
name: bragg-node-audit
description: >-
  Audit the Bragg nodes of a reduced volume: are the allowed peaks punched
  cleanly, is there intensity at forbidden nodes or satellites, and are the
  peaks off the lattice a second grain, a UB slightly off, or spurious? Use it
  when asked whether the punch is clean, whether the volume shows superlattice
  peaks, satellites, a lower symmetry, λ/2 or multiple scattering, and before
  changing or tuning the punch or the backfill. NOT for the broad diffuse
  maxima, which are the signal and stay.
---

# Bragg-node audit

The punch removes what sits at the Bragg nodes, so the 3D-ΔPDF sees only the
diffuse scattering. An audit checks the nodes the cell allows, the nodes it
forbids and the peaks off every node, and keeps the broad diffuse maxima out of
all three.

## Gates

- A real leftover at an allowed node is sharp and stands above its own
  neighbourhood: widen or deepen the punch only for those.
- A forbidden node's signal is intensity clearly above the local background;
  name its cause only with the evidence for it.
- `grain_check`: a rotation under 2° is the UB, not a grain: check it with
  `ub_check` (reduction-qc). The leftover counts are only what the punch missed
  on one cut, never what its search found.
- A maximum several Bragg widths broad along any axis is diffuse scattering,
  the signal: never a missed peak.
- `texture_check`: no fills sitting systematically outside the range their
  rims allow, a bias counting only at a fifth of the local diffuse level or
  more; on the cuts, an azimuthal ratio near 1.
- `ub_turn`: one turn only far beyond its error, explaining most offsets.

## Steps

1. **Settle the nodes.** `describe_dataset` and `configure_settings`: the cell,
   the symmetry the file declares, the punch cell (`punchSupercellH/K/L`:
   Bragg nodes every n along H, K and L, for a volume indexed on a supercell)
   and the sample's modulation (`modulation`: its satellites, or the planes
   through them, which the punch's search leaves alone). These are facts about
   the sample, set only when the user asks. Neither tool gives the declared
   symmetry: `grain_check` does (`declared_symmetry`).
2. **The punch on three planes.** `assess_stage` for the punch: the peaks left
   at nodes, the sharp peaks off the lattice, the broad maxima kept, and how
   much was punched to get there. It reads the planes through the origin:
   check an off-zero cut too, with `measure_reciprocal_cut`.
3. **Leftovers at allowed nodes.** Look at each (`show_in_viewer`,
   `line_profile`).
4. **Forbidden nodes.** Say which evidence points where, and do not pick a
   cause without it:
   - λ/2 contamination: is the 2h 2k 2l reflection strong?
   - multiple scattering: sharp, and often only some members of an orbit;
   - a lower true symmetry, or a superlattice.
5. **Peaks off the lattice.** `grain_check`: the off-lattice peaks the punch's
   search found, grouped into symmetry orbits, tested against the nodes (a
   Bragg peak displaced by a UB that is slightly off) and as a rotated copy of
   the lattice (a second grain), judged against the same search at random
   directions; the test against the nodes has no such control.
6. **Broad maxima stay.** The search's width limit (`punchSearchMaxWidth`)
   leaves such maxima unpunched, but it is off by default: then the search
   punches every candidate, broad or sharp.
7. **The backfill.** `texture_check`, over every punch hole of the volume and
   on the cuts. A lattice-periodic fill pattern is texture that the 3D-ΔPDF
   will show.
8. **Report** the audit in the order above. For each signal, the evidence and
   its likely cause, or that it was not tested; what to change and why; and
   what only the user can decide (the cell, the satellites, the sample's
   modulation). Mark a signal the user should look at (satellites, a leftover
   peak, intensity at a forbidden node) with `mark_region` on the stage that
   shows it, its positions as points, resting on the call that measured it;
   name the mark by its id beside the signal.

## Details

**Status:** Draft: awaiting the user's interview (questions in
`docs/SKILL_INTERVIEWS.md`). Ported from the scattering-agent-tools plugin
skill of the same name, from its NeXus Viewer and NEXPLAN tools to the
console's own.

### Before a run

Read with the core while the dataset has no outputs yet.

- `bragg_sense` first. Set what `recommend` names with `update_settings`,
  citing `footprint` and `constraints`; "keep the defaults": change nothing;
  leave a picked `tail` alone.
- `q`: reach grows with |Q|: say so.
- `symmetry`: declaring it is the user's (a card). Never set it yourself.

### Settle the nodes

- No modulation is declared by default: the search then leaves no position
  alone, and when the sharp peaks it found off the lattice bunch at one
  commensurate fraction, the punch's assessment and the run carry a question
  for the user: whether the sample has that modulation.
- Which cell is the parent, and whether the supercell's other nodes hold Bragg
  peaks or diffuse scattering (to confirm with the user).

### Forbidden nodes

What counts as clearly above the background (to confirm with the user).

### Peaks off the lattice

Symmetrising data whose UB is slightly off makes the displaced copies the test
against the nodes finds.

### The backfill

The diffuse often peaks at the nodes (thermal diffuse scattering), so a sound
fill sits above its rim's median; the range a fill is judged against runs from
the diffuse at the hole's edge to its rise continued to the node.

### A UB turned in the reduction

A UB slightly turned upstream moves each peak across Q, more the higher |Q|,
and smears it the same way: far out the punch leaves a tail beside the hole,
and the backfill makes it a bright spot.

- **Recognise:** bright spots beside punched holes at high |Q|, across Q,
  growing with |Q|. The punch's assessment then gives `ub_turn`: the
  turn and its standard error, the share of the peaks' offsets it explains,
  and the peaks fitted. Far beyond its error and explaining most offsets, it
  is one turn; explaining little, it is not, and nothing acts on it.
- **Remedy:** refine the UB in the data reduction; say so with those numbers.
  The volume may not be fixable here: never propose a regrid for it.
- **In the punch:** the tail sweep (`punchTailSweep`, auto) acts by default,
  only on a turn the punch trusts; its sweep line says what it took and the
  nodes left alone. The rotation-aware punch (`punchRotationAware`, off) is an
  option: suggest it, citing the turn; the settings stay the user's.
- **Verify** with `assess_stage` on the punch and the backfill: peaks left at
  nodes and bright fills, before and after.
- The sweep takes Bragg tails, never diffuse signal; nodes it left alone keep
  their diffuse.

### Firm rules (enforced in code)

- Changing a punch or backfill setting, or tuning those stages, is refused
  until this skill has been read in the conversation.
- The sample's modulation and the punch cell are facts about the sample:
  they change only when the user asks, never to improve a number.

### Acceptance checklist

- [ ] the cell and nodes used, and who set them;
- [ ] the leftovers at allowed nodes, on three planes and an off-zero cut;
- [ ] each forbidden-node signal with the evidence for its cause, or "not
  tested";
- [ ] the off-lattice verdict from `grain_check`, with the offset angle when
  Bragg peaks are displaced;
- [ ] broad maxima counted apart from missed peaks;
- [ ] the backfill's texture verdict;
- [ ] every number with what produced it (settings, planes).

### Failure modes

- Reading the leftover count as "no off-lattice peaks", or as everything the
  search found.
- Calling broad short-range-order maxima missed Bragg peaks, and widening the
  punch until they are gone.
- Naming a second grain from displaced Bragg peaks without `grain_check`.
- Changing the sample's modulation or the punch cell to make a number look
  better.
- Judging from the opening cut at L = 0 alone.

## References

- [bragg_cleanup](../../../docs/algorithms/bragg_cleanup.md) — the punch: node
  detection, the off-lattice search, footprints, the significance gate and the
  backfill
