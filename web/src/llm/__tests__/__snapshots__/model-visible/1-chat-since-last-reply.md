# Opening messages after a decision: the "since the last reply" line

`buildChatMessages(context, history, question, null, { tools: true, since })`: the request after the user applied, edited, dismissed or undid an Apply card ends its context with one line (apply/since.ts), in that reply only. The same in arm C and with tools off (after the cut's metrics). The sample: three decisions (sinceSamples.ts, the token budget's case); then how the line words each kind of decision.

Update from web/: `npx vitest run src/llm/__tests__/modelVisible.test.ts -u`, then read the diff.

### 1. user

```text
Context: the dataset as this request found it. Nothing here is measured: the tools measure.
- dataset: synthetic_a
- cell: a = 4, b = 4, c = 4 Å; α = 90, β = 90, γ = 90°
- reciprocal grid: 97 × 97 × 97 voxels, H -3 to 3, K -3 to 3, L -3 to 3 r.l.u.
- raw volume: symmetrised with mmm
- on disk: raw, ringremoved, braggpunched, backfilled, flattened, delta_pdf
- since last reply, demo: you applied punchMinSig 5 → 6; kept modulation default, declined k = (0, 1/3, 0), order 1, points, ± 0.08 r.l.u.; ran the pipeline from punch
```

## Each kind of decision

- Apply: `- since last reply, demo: you applied punchMinSig 5 → 6`
- Edit and apply: `- since last reply, demo: you applied ringPooledSectors 72 → 48 (edited from the proposed 32)`
- Dismiss: `- since last reply, demo: you kept ringPooledSectors 72, declined 32`
- Undo: `- since last reply, demo: you undid punchMinSig 6 → 5`
- Apply on a sample fact (the user's click): `- since last reply, demo: you applied modulation default → k = (0, 1/3, 0), order 1, points, ± 0.08 r.l.u.`
- Dismiss a sample fact: `- since last reply, demo: you kept modulation default, declined k = (0, 1/3, 0), order 1, points, ± 0.08 r.l.u.`
- Run: `- since last reply, you ran the pipeline from punch`
- Dismiss a Run card: `- since last reply, you declined the run from rings`
- Apply a tuning trial: `- since last reply, demo: you applied punch trial #3: punchMinSig 5 → 6, punchSupercellH 1 → 2`
- Dismiss a tuning trial: `- since last reply, demo: you declined punch trial #3 (punchMinSig=6, punchSupercellH=2)`
- A change auto mode made (THY-65 PR 6): `- since last reply, demo: auto mode applied punchMinSig 5 → 6`
