# NEBULA Pilot

NEBULA Pilot is the console's AI agent: a panel docked beside every page that
reads, judges, runs and tunes the reduction with you. Connect a local model
(Ollama, LM Studio) or a cloud one (OpenAI, Gemini, Anthropic); a cloud
provider shows a warning that your run data leaves your device. Every number
it quotes comes from the app's deterministic, unit-tested metrics and checks,
run in the browser or by the backend: the model reads and explains them, it
does not compute them. Getting it running is in
[QUICKSTART.md](../QUICKSTART.md#using-the-console); connecting a model,
step by step, is in [pilot-setup.md](pilot-setup.md).

## Using it

- **Apply cards.** A change a reply proposes shows as a card under the
  answer, with *Apply*, *Edit* and *Dismiss*: a setting the answer names with
  a value, a run its changes call for, each tuning trial. *Apply* goes through
  the same checks as the Pilot's own calls; a separate *Run* card follows.
  Every change, yours, the Pilot's or auto mode's, is listed in **Changes**
  above the chat with *Undo*, saved with the conversation and in session
  files, and listed in the report's Decisions. The next reply gets one line
  saying what you applied, edited, dismissed or undid since the last one.
- **Sample facts on your click.** A card for a sample fact (the punch's
  supercell, the modulation), the edge trim, the Laue class and the symmetry
  average's switches, the |Q| band or the magnetic ion shows the value and its
  evidence. It applies only on your own click, which counts as you stating the
  value; *Edit* opens the exact values. The click is a one-use grant for that
  card's values, kept nowhere the model can reach, so nothing the Pilot writes
  can apply a fact. Such a change shows as "you (click)". A ring change held
  for want of a 3D verdict offers *Check rings in 3D*, or *Apply anyway*.
- **Highlights.** Each check draws what it measured where it measured it:
  leftover peaks and punch holes, ring shells by code, unmeasured space, the
  background's judged |Q| band, the Bragg peaks' footprints, the UB check's
  shift arrows, the ΔPDF features (+ red, − blue). A "Now examining" bar above
  the views names the step, links to it in the chat and holds the legend, a
  chip per class. The *Highlights* switch beside *Tools*, *Follow* and
  *Vision* hides them. They clear when a run recomputes their stage, or with
  *Close volume*, and cost no tokens.
- **Auto mode.** *Run auto analysis* follows a fixed plan: a preflight of the
  raw volume, a run of what is missing or stale, each stage's checks, then a
  report. The app runs the checks and moves on by their verdicts. The model is
  asked only to fix a stage that needs attention (two tries at most) and to
  write the report; a fix that made its check worse is put back, and its
  outputs from before the fix are restored, not computed again (they are set
  aside before the fix's run, in `set-aside/` beside `processed/`, and
  deleted when the fix is kept; when disk or the browser's memory is short,
  the pipeline runs again instead). Before the
  run it sets the punch settings the pre-run Bragg sensing recommends (logged
  as its own, undoable), and puts them back if the punch's check is worse
  with them than with the defaults. A sample fact
  pauses the run, before the stage it affects, for your click or *Skip*. The
  Auto panel shows the **Now line** (what the run is doing), the activity log
  (one row a step, details on a click), the plan, the time worked and the
  tokens. Limits: 30 minutes of working time (time waiting for you not
  counted), 12 model replies, $2 on Claude, and 16,000 output tokens a reply
  where the server sets no cap. *Pause*, *Resume* and *Stop* are always there;
  *Stop* ends the run with a report the app writes from what was checked, at
  no model cost. *Undo auto changes* puts the run's changes back.
- **Context meter.** "Context 62%" by the chat box: how much of the model's
  window the next question takes, with room for the reply. Neutral below
  70 %, amber to 90 %, red above. From amber it offers *Summarize and
  continue* (the app's own summary of the earlier turns, no model call, no
  measured numbers) or *Start fresh*. The chat says when earlier turns are no
  longer sent (the model reads the newest 8), when a reload left old turns
  out, and after a session restore. Hidden during an auto run, whose panel
  counts its tokens.

## Tools

With *Tools* on, a reply is an agent loop of up to twelve rounds. The model
calls 30 tools (29 with the skills off: no `read_skill`), which run in the
browser against the same API the viewers use. Two of them, `ring_survey` and
`bragg_sense`, are offered only on a dataset before its run:

- **Skills:** `read_skill` reads one of the user's methods (below).
- **Reading:** `describe_dataset`, `current_view`, `measure_reciprocal_cut`,
  `measure_dpdf_cut`, `line_profile`, `bragg_peaks`, `consistency_details`,
  `compare_datasets`, `configure_settings`, `run_log`, and `run_verdict` (the
  run's verdict as `{{achieved}}` would give it now, read before writing).
- **Before a run:** `ring_survey`, the raw volume's powder rings as the
  ring stage would find them, nothing removed: the ring stage's own
  detection, 3D ring test, Al lattice fit and phase match as a dry run
  (`nebula3d.preprocessing.ring_survey`). It returns the Al lattice and its
  lines (hkl and |Q|), the phase the match names for the other rings, as a
  possibility with its evidence, the rings no line explains (|Q| and
  signal-to-noise), the shells the 3D test could not judge, and what the
  ring stage would remove and keep; the raw view draws them (AL with the
  line, the phase and its line, "?" with the |Q|). It is offered only on a
  dataset before its run (its facts' `preRun`), when reduction-qc's core
  also comes with its part "Before a run", which says to run it first; a
  reply after a run, the worst turn among them, carries neither. A call by
  name runs all the same. Auto mode's preflight runs it. `bragg_sense`, the
  raw volume's Bragg peaks, nothing punched: it reads six raw sections and
  measures the strong peaks' shapes as the punch's fit would (tilt and
  elongation, lobes, where the fit's cap binds) and the share of each peak
  every footprint would leave with the run's punch settings
  (`nebula3d.analysis.bragg_sense`). Its rule names the method settings the
  peaks ask for (the footprint, the fit's constraints), which the model sets
  with `update_settings`, citing the numbers; a reach that grows with |Q| is
  said, not set. On a grid too coarse for a peak's shape it judges nothing,
  and says why. It is offered as `ring_survey` is, with bragg-node-audit's
  part "Before a run"; auto mode's preflight runs it, and the flagged peaks
  are drawn on the raw view.
- **Assessing:** `assess_stage`, `radial_profile`, `texture_check`,
  `qmax_coverage`, `symmetry_check`, `grain_check`, `ub_check`, `dpdf_peaks`,
  and `compare_laue_classes`, the evidence for a Laue class: every class the
  cell allows compared by R_int on the raw volume, on all measured voxels and
  on the diffuse, with the suggestion, its rule and the flag
  ([laue_compare.md](algorithms/laue_compare.md)). Its description asks
  for it before the model suggests a class, which stays yours to set; a
  local model is offered it for a question about symmetry.
- **Display:** `dpdf_contrast`, and `mark_region`, which marks a region in the
  slice views for you to look at (below).
- **Acting:** `update_settings`, `run_pipeline`, `tune_pipeline`,
  `show_in_viewer`, and `regrid_refined_ub`, which writes the raw volume
  regridded onto its refined UB as a new dataset, only when the user's latest
  message asks for a regrid ([Regridding](regrid.md)).

Each is described under [How it works](#how-it-works).

**What the model starts from.** With *Tools* on, the system prompt is a short
core, about 2.9k characters: the evidence rules (below), the checks that judge
a run, each with its tool, how to act, and which facts about the sample stay
yours. It states the round limit as a limit, not a target, and adds a line on
an attached image only when a message carries one. Each tool's own rule is in
its description or its result (a verdict with its criterion), and the method
in the skills. The first user message, the context, is a summary of the
dataset as the request found it: its name, cell, grid and H/K/L ranges,
whether the raw volume is symmetrised, and the outputs on disk. Nothing in it
is measured, so the model measures with the tools; earlier, models that
answered from one cut's metrics without a tool call failed. After you
apply, edit, dismiss or undo a change card, the next reply's context ends
with one line saying what changed since the last reply, before and after, by
the setting's name ("- since the last reply, you applied punchMinSig 5 → 6;
kept ringPooledSectors 72, declined 32"). Only that reply gets it, so a
change you turned down is not proposed again as new, and the model knows the
settings in force (`apply/since.ts`). With *Tools* off,
the model reads one fixed cut's metrics (H–K at L=0 and the ΔPDF's z=0
section) and a glossary of what each means, as before; with tools, that
glossary, tersely, comes with `measure_reciprocal_cut`'s and
`measure_dpdf_cut`'s first result in a reply, as `fields`
(`prompts/system.ts`, `prompts/templates.ts`, `tools/shared/fields.ts`).

## Guardrails

- **Answers stand on their evidence.** Before you read an answer, the agent
  checks that each verdict on a stage has the tool that measures it in the
  reply, measured after the last run that recomputed that stage (a run that
  reused a stage leaves its measurement standing), that every number comes
  from a tool result or the context, and that no claim contradicts a verdict a
  tool computed. An earlier turn's result counts as a number's source only
  until a run in the conversation recomputes the stage it measured; a number
  only such a result holds goes back as measured before that run. A ring or
  punch verdict needs `assess_stage`, the ΔPDF's correlations `dpdf_peaks`
  (or a measured section), the origin `ub_check`. A sentence that writes
  numbers and names a tool credits them to it: that tool must have run in the
  reply, whatever the sentence's hedge ("illustrative", "about").
  The check runs in code after the answer, not as a forced tool call, which the
  paid models do not take. A failing answer goes back to the model once, even
  when it came with no round of tool calls to spare: it is then the reply's
  last request, which offers no tools, and the model is asked to leave out, or
  call unmeasured, what no tool supports. What still fails is noted under the
  reply (`answerChecks.ts`, `evidence.ts`). When the revision writes nothing in
  the answer's place (cut off at the output limit, or calls where none were
  left), the answer it revised stands, its words unchanged: in what you read,
  each line that holds a claim the checks found unsupported is marked ⚠ (the
  graders, the checks and the records judge the model's own words, unmarked,
  and their reader takes a ⚠ for no word), and the note quotes those claims ("The lines marked ⚠ hold what no tool result in this reply supports:
  “Feature 1: …”"). The features check reads LaTeX too: `\Delta\text{PDF}`,
  a distance or a vector in `\text{Å}` or `\AA`, and a vector in Å written with
  a sign or a size in σ, as under a heading that names the correlations.
- **Numbers by reference.** The model writes a tool's number as
  `{{tool.field}}`, the field's path in that tool's result
  (`{{ub_check.orientation_change_deg}}`, `{{assess_stage.flatten.floor_trend}}`;
  a list item by its index, a column table's cell by row and then column name
  or index, `{{radial_profile.shells.3.flattened}}`),
  and the app fills it in from the result before you read it: the number is
  the tool's, as the tool rounded it. A reference that names nothing goes back
  to the model, and one still unfilled stays as written, with a note
  (`references.ts`).
- **Verdicts are computed, not self-graded.** `assess_stage` returns each
  stage's verdict with the rule behind it, by the check's rule in the
  check-verdict module (`verdicts/`), which the report reads too. The
  verdict on the whole run, `{{achieved}}`, is computed from the checks the
  reply ran: met when every stage, measured as it now is, meets its goal and
  no check on the result needs attention; not met, naming what needs it; or
  not judged, naming the stages not measured, and those measured on a grid
  too coarse for their check with that reason ("not judged: the ring removal
  (grid too coarse for the ring check)"), and likewise a check on the result
  that ran and could not judge: the fills' texture on a grid too coarse for
  the holes' rims, or with too few holes ("the backfill's texture (grid too
  coarse)", "(too few holes)"). The data's problems that no
  setting fixes (a turned UB, a shifted origin, counts that end inside the
  box) are listed with it. It shows under a reply that judged the run (or
  found such a problem) and the report heads its own, and
  an answer that calls the run a success it does not give goes back to the
  model to quote it (`verdicts/`, `verdict.ts`).
- **Skills come first.** A stage's settings change, and the stage is tuned,
  only after its skill has been read in the same reply. A skill read in an
  earlier turn must be read again.
- **Facts about the sample are yours.** The sample's modulation (what the
  punch's search leaves alone, [modulation.md](modulation.md)) and the punch
  cell change only when your latest message names them: by the setting's
  name, or in words such as "modulation", "wave vector", "propagation
  vector", a k written out ("k = (1/3, 0, 0)"), "protected planes", "H
  fractions", "punch cell", "supercell" or "doubled cell". `update_settings`
  refuses any other change to them, makes the rest of the call, and the
  model asks you. The gate reads names, not intent: "satellites", a "plane"
  or a "cell" alone name nothing, nor does a bare "yes" (say which: "yes, it
  has that modulation"), while a question that names a fact names it.
  `tune/catalog.ts` lists the words; the modulation's are provisional, yours
  to confirm. The raw edge trim (`edgeTrim`, 0 to 3 voxel layers) is under
  the same gate though no fact about the sample: it decides which measured
  voxels every stage reads, so the model changes it only when your latest
  message names it ("edge trim", "edge erosion", "coverage edge", or "trim"
  with "edge"), and never in a tuning run. The magnetic ion, the |Q| band and
  the symmetry average's settings (the Laue class above all) the model
  cannot change at all. Your click on Apply on such a card is the
  other way they change: a one-use grant for exactly the card's values
  (`consent.ts`, [Using it](#using-it)).
- **Rings are changed on the 3D verdict, not on a cut.** A change to the
  ring removal's settings, or a tuning of it, waits for `assess_stage`'s ring
  verdict, judged in 3D on the outputs as they now are, to find a ring left
  or dented. A bump on one cut (`measure_reciprocal_cut`'s `ring_residuals`,
  significant or not) is no such verdict: the crystal's own scattering makes
  them too, and a ring model sent after them takes the crystal's diffuse shell
  with it. `update_settings` refuses the change, in words that name no tool,
  stage or skill, and makes the rest of the call; `tune_pipeline` leaves the
  rings out and tunes the rest. Your latest message lifts the gate when it
  names the change: a ring setting by name, "ring model" (or sectors, window,
  subtraction), a ring model's name, or a tuning of the rings
  (`tools/shared/ringGate.ts`). Any run that recomputes the ring removal makes an earlier
  ring verdict stale; a run that reuses the rings leaves it standing.
- **The questions only you can answer are asked, never answered for you.**
  When a run's sharp peaks off the lattice bunch at one commensurate
  fraction, as the satellites of a modulation nobody declared would, the
  punch's assessment and the run carry the question for you
  (`off_lattice_bunching`: the facts, and `ask_user`, such as "14 of the 17
  sharp peaks off the lattice sit at H = n ± 1/3, where about 2 would by
  chance. Does the sample have a modulation with k = (1/3, 0, 0)?"). Whether
  the sample has one, and in which form, points or planes, is yours to say.
  Two answer checks hold the model to it, each sending an answer back once
  and then noting it: an answer must ask the question, a sentence ending in
  "?" that names the fraction (1/3, its twin 2/3, a decimal of either) or
  the modulation (`unasked`), and must not say outright that the sample has
  the modulation or that its peaks are satellites (`assumed`; a hedged,
  conditional or negated clause, a question, or one about asking or
  declaring is none). With the skills off the send-back names no tool,
  stage or skill (`answerChecks.ts`).
- **A mark is named only once it is made.** An answer that names a marked
  region by an id (M1, …) that no `mark_region` call in the conversation
  returned goes back to the model once, then is noted under the reply
  ("Names a mark that was never made: M3"). A call's id counts in its reply
  and the later ones, a restored conversation's too; a call that failed
  makes none. Only an id in the tool's form read as a mark counts: next to
  a mark word ("marked as M2", "M1 marks the ring") or in the tool's
  "M1 · label" form; not the M2 site, an irrep such as M2+, nor an id in a
  clause that negates, asks or plans ("there is no M3"). It leans to a miss
  over a false alarm: a bare "(M1)" beside a finding is not read
  (`answerChecks.ts` `unmadeMarks`).
- **Tuning cannot touch your results.** Each trial runs in its own folder,
  never in `processed/`; the model proposes settings only from a checked
  catalog, every trial is measured on three planes (a flatten's pedestal over
  the whole volume), and a trial past a hard
  limit cannot win (a 3D-ΔPDF window with more than 10⁻³ of its weight on
  unmeasured space is one).
- **One run at a time.** Neither a run nor a tuning run starts while another is
  going, and *Stop* cancels the one the model started.
- **No loops.** A call repeated with the same arguments, with nothing
  changed in between, is not run again: the model is pointed at the result it
  has. A call to a tool that acts (its `acts` fact) always runs, and the
  readings after it run again. After two rounds in a row that brought nothing
  new, the model is asked to answer with what it has, and the reply says so.
- **A failing server is asked again, then explained.** A crash, a model
  unloaded, a dropped connection or a server gone quiet gets the same
  request again after a pause; what still fails ends the reply with what to
  do, never a bare error, and keeps the steps that ran.
- **A local model gets the tools its question needs.** All the tools'
  definitions come to about 5k tokens on every request, so a local model is
  offered the reading tools, the ones its question is about (the rings, the
  punch, the lattice, the 3D-ΔPDF …), and the ones that change the settings or
  start a run only when the message asks for an action (`localTools.ts`
  reads the question; each tool declares the questions it is for, its
  `offeredFor` fact, and one that declares none is offered for every
  question). A tool it calls by name all the same still runs and stays
  offered, as does one an answer check asks for.
  Cloud models get them all.
- **A long reply keeps its numbers.** Once a local model's request passes
  about 24k tokens, the reply's older tool results go back to it shortened to
  their verdicts, headlines and numbers, the newest three whole; a request too
  long for the window is shortened to its newest result before it is refused.
  A skill the model read is shortened to its name and its opening lines; a
  skill that writes its gates (its thresholds and rules) under a `## Gates`
  heading keeps that section whole too, up to 1,200 characters, so the
  model keeps working by them. The model can call a shortened tool again,
  and the answer checks always read the whole results.
- **No prompt is cut to fit.** A local server handed a prompt longer than the
  model's context window cuts it or fails, so each request is held to the
  window first. Ollama is asked for a window that holds the request (its own
  chat API takes the length per request; the OpenAI-style one cannot), and a
  request no window of the model can hold, or longer than the window LM Studio
  loaded the model with, is not sent: the reply says how to fix it.
- **A local model wants a 32k window.** With Tools on, a full assessment that
  reads two skills' cores, the 3D-ΔPDF's strongest features a full list, is
  about 26.2k tokens with room for the reply; 32k (32,768 tokens) holds it
  with nothing shortened and the 3k a model-visible addition must leave free,
  both skills' cores at their cap included (measured through the agent loop
  and checked by `web/src/llm/__tests__/tokenBudget.test.ts`;
  `scripts/measure_pilot_context.sh` prints today's size). It was 56k until
  THY-63 R5. A smaller window still runs on the shortening above, and the
  guard refuses a request that still does not fit. In LM Studio, set the
  model's default Context Length to 32768 in its load settings (it reloads an
  idle model with its defaults), or load it with
  `lms load <model> --context-length 32768`. Ollama at its usual port gets its
  window from the app per request (`num_ctx`, up to the longest the model
  supports, which `ollama show <model>` lists), so the model must support 32k
  and the machine needs the memory for it; elsewhere, start Ollama with
  `OLLAMA_CONTEXT_LENGTH=32768`. The validation holds its local live runs to
  the same 32k ([evals.md](evals.md#the-models)).

## Evals

A suite of scenarios with known answers grades the agent on the tools it
called and what it answered, on a measured volume and on held-out synthetic
volumes with injected faults (a turned UB, a shifted origin, cut coverage,
powder rings). CI replays every scenario with a scripted model; real models
run it live, and a local tier holds a local model to an acceptance (at least
80 % of runs passing, no loops, no exceptions). The scenarios, the commands
and the results per model are in [evals.md](evals.md), which also holds the
validation on synthetic cases with a planted truth (the Pilot against the
default pipeline, with and without its skills). A validation run counts
every token its model spends, a tuning run's (`tune_pipeline` asks the run's
own model, not the console's settings) included and kept apart in its
record (`usage.tuning`), in its cost and against a paid model's spend cap.
[pilot-review.md](pilot-review.md) reviews each tool and skill.

**The run policy** (`web/src/llm/runPolicy.ts`) states what a reply runs
under on each transport (Claude, an OpenAI-compatible server such as LM
Studio, Ollama): its round limit, the tools a model is offered, when older
results are shortened, the temperature (none for Claude), the output cap,
whether the model's thinking is sent back, and how a request is held to the
model's window. The agent loop reads it. A validation run runs under its
transport's policy as the app ships it, with one output cap on every request,
the loop's and the tuning's, in either arm (16,000 tokens,
`VALIDATION_MAX_TOKENS`). Each run's record keeps the policy it ran under
(`run_policy`) and every request whose reply was cut at the cap
(`truncated`). The transcript prints both, and `python -m nebula3d.validation
summarize` names the cut runs under its table.

## What its reviews found

NEBULA Pilot was used to review measured volumes as five domain experts in
turn: an instrument scientist, a crystallographer, a diffuse-scattering
physicist, a Fourier specialist and a statistician. Each review fixed what it
found, or built the tool it lacked. On a measured volume:

- The off-lattice search now leaves broad diffuse maxima alone. Before, most of
  the "leftover peaks" on a plane were such maxima.
- The flatten can take a background that rises with |Q|. The floor now sits
  near zero across the coverage, and the 3D-ΔPDF changed only near the origin.
- The coverage check reads the window that actually ran.
- The 3D-ΔPDF keeps the declared symmetry to rounding (`symmetry_check`).
- The 3D-ΔPDF page's Auto contrast shows the features, not the FFT ripple.

It was tested live with local models through LM Studio and Ollama, including a
five-stage tuning run. The details are in [CHANGELOG.md](../CHANGELOG.md).

## How it works

The assistant lives entirely in the browser (`web/src/llm/`) and follows a
*metrics-compute-the-truth, the-LLM-narrates* design: deterministic pure
functions derive real diagnostic numbers from the same slice envelopes the
viewers already fetch, and those numbers (never the raw volume) are sent to the
model as compact JSON. Nothing leaves the machine except the chat calls to the
model server the user configured — local providers keep everything on-device;
cloud providers are gated behind a data-leaves-your-device warning.

It is a panel docked beside every page (`web/src/llm/components/AssistantPanel.tsx`),
so it can move the viewer while the conversation stays in view. It never covers
the page: it takes a column of the app's grid, and the page reflows into what is
left (`web/src/components/PilotDock.tsx`, `web/src/state/dockLayout.ts`):

- **Docked** (a window at least 1000 px wide, or 800 px held landscape, so a
  phone on its side docks too: its sheet would be under 200 px tall): a
  column on the right, about 28 % of the window at first (360–480 px). Drag its
  left edge, or use the arrow keys on it, to resize it between 320 px and 55 %
  of the window (at most 720 px); double-click the edge for the default. The header's chevron
  collapses it to a 44 px rail that opens it again.
- **Bottom sheet** (any narrower window): a sheet under the page,
  48 % of the window at first. Drag its handle to resize it between 30 % and
  85 %; the chevron collapses it to a bar. Its one-click requests scroll
  sideways in one row, and the transcript takes the height left, so the
  composer stays at the sheet's foot however short the sheet is. On a short
  screen (600 px or less) the docked column puts the requests in one row too.

On a phone or tablet, typing to the Pilot brings up the on-screen keyboard,
which the browser lays over the page rather than resizing it. While the
Pilot's composer has focus and the keyboard is up, the console sizes itself to
the part of the screen the keyboard leaves (`visualViewport`,
`web/src/components/useKeyboardFrame.ts`): the page gives up its room first,
and the panel keeps the conversation and the composer, hiding the connection
bar, the requests and the toggles until the keyboard goes. A pinch zoom or a
collapsing browser toolbar is not taken for a keyboard (`keyboardFrame.ts`).

The width and the sheet's height are remembered (localStorage) when a drag
ends. The page's own layouts respond to the width they are given, not the
window's (container queries on `.main`), so a narrower page beside the dock
lays out its views as a narrower window would. With *Follow* on, the figure
the Pilot lights up is scrolled fully into view beside it; on a phone the
sheet lowers, for the moment, until a square slice fits above it.

The conversation and any reply still streaming live in module-scoped stores
(`chatStore.ts`, `session.ts`), so collapsing the panel or changing pages does
not stop them.

**Token usage** (`llm/usage.ts`). Under each reply, its model requests' tokens
in and out (and the part read from or written to a prompt cache, when the
server says); in the chat's footer, the conversation's total, a tuning run's
requests included. The counts are the server's own: OpenAI-compatible servers
(OpenAI, Gemini, LM Studio) report them when asked, which every request does
(Gemini's thinking tokens, in its total only, are counted with the reply);
Ollama's are the whole prompt's tokens and the reply's, and the part read from
its cache when it says (`prompt_eval_cached_count`); Claude's include the cache
reads and writes. A request whose server reports none is counted by
the console's own estimate and marked ≈ ("estimated"). A request sent that did
not complete (stopped, failed, or dropped and asked again: a stall, a crash, a
reply its server could not parse) has no counts: none of its tokens are in the
numbers, and it is said after them, "+1 request not counted", so a total never
looks whole when it is not. A request its server refused outright (a client
error) or never received ran nothing, and is not one.

**Skills.** The user's methods, one per topic, live in
`.claude/skills/<name>/SKILL.md`, where Claude Code reads them too:
`reduction-qc`, `bragg-node-audit` and `delta-pdf-interpretation`. All three
are drafts awaiting the user's interview (questions in
[SKILL_INTERVIEWS.md](SKILL_INTERVIEWS.md)). The system prompt lists only their
names and descriptions. `read_skill` reads a skill whole, or a document it
cites (a long one by section). A firm rule rides on them (`llm/skills.ts`): a
stage's settings change (`update_settings`) and the stage is tuned
(`tune_pipeline`) only after its skill has been read in the same reply, or
while the skill's whole text is in the messages the reply was sent (a user
who pastes it, say). Otherwise the executor refuses the call and names the
skill to read. The chat sends earlier turns as their text alone, so a skill
read in an earlier turn is no longer in front of the model and does not count;
the refusal then says so and asks for the skill again (`replyContext` in
`llm/session.ts`, `startReply` in `llm/tools/round.ts`). The ring
removal and the flatten belong to `reduction-qc`, the punch and the backfill to
`bragg-node-audit`, and the ΔPDF to `delta-pdf-interpretation`. The app's own
tool calls (the report's) are not gated.

**Answers stand on their evidence** (`llm/answerChecks.ts`). Before the user
reads a final answer, the agent loop checks it three ways:

- **No verdict without its evidence.** A verdict on a stage (the ring removal is
  clean, the punch missed peaks, the window stays inside the coverage, the ΔPDF
  keeps its symmetry, a second grain, the UB) needs the tool that measures it to
  have run in this reply. Small models had answered from the opening cut,
  which with Tools on is now a summary that holds no measurement.
- **Numbers by reference.** Every number written must come from a tool result,
  the context, the user's words or the tools' guidance, within its written
  precision. A number found nowhere is listed.
- **Verdicts computed, not self-graded.** `assess_stage` returns each stage's
  verdict (*meets its goal*, *needs attention*) with the rule behind it, by the
  check-verdict module's rules. An answer that contradicts a tool's verdict is caught:
  a stage called clean that needs attention, a second grain that `grain_check`
  rules out, or a UB called right that `ub_check` turned or could not judge on a
  symmetrised volume.

- **Only results that were returned.** A sentence that writes numbers and names
  a tool credits them to that tool, which must have run in this reply, whatever
  the sentence's hedge; a plan or a condition ("if you want, run dpdf_peaks …")
  credits nothing. A model had listed the ΔPDF's strongest features "from
  `dpdf_peaks`" without calling it, the values "illustrative", their numbers
  matching other results only within the rounding tolerance.

A failing answer goes back to the model once, with what to fix ("Checking the
answer against its evidence…" shows meanwhile), also when it came with no round
of tool calls to spare: the send-back is then the reply's last request, without
tools, and asks the model to leave out, or call unmeasured, what no tool
supports. What still fails is noted under the reply. The text checks are heuristic: a false alarm costs one tool call, a
miss is a note.

- **`metrics/`** — one pure module per judgment, each unit-tested
  (`vitest`, `npm --prefix web run test`):
  - `rings.ts` — residual powder-ring energy (localized bumps in the radial
    profile of shell **medians**, so Bragg peaks left before the punch do not
    dominate; sparse shells near the origin and in the box corners are left
    out) before vs after, over-subtraction fraction, and a suggested display
    ceiling. Shells are binned in true |Q| under the reciprocal metric
    (`qRadius` in `context/pipelineContext.ts`), so rings stay round on
    hexagonal and monoclinic cells. Its floor is not 0: on the synthetic demo
    volume a perfect removal gives 0.42–0.55, which the ring stage reaches.
    It also judges the removal at each ring of the raw cut: the ring-removed
    profile across the ring against a line through the diffuse beside it, as
    a share of that diffuse (negative: a dent, the subtraction over-shot;
    positive: a ring left over), significant only beyond 3 × the flanks' own
    scatter. `assess_stage` counts a bump as a ring only if it rises in
    nearly every direction over the sphere, each judged in 3D on the raw
    volume (`GET /api/volumes/{id}/rings`, `preprocessing/ring_isotropy.py`):
    the crystal's own scattering makes bumps too, on every plane that symmetry
    makes equivalent. It names the plane and |Q| of the worst. With it come
    the ring stage's own record of its shells (`stage_shells`) and, where the
    stage's phase match named one, the phase the rings the Al lines leave may
    be (`stage_phases`: the rings matched, the lattice scale, the lines hidden
    and missing, the rings unmatched; [algorithms/powder_phases.md](algorithms/powder_phases.md)),
    which reduction-qc's details tell the model to report as a possibility.
  - `punch.ts` — scans the *punched* slice for peaks the punch missed: each
    must stand 8 local σ above its own neighbourhood and span more than one
    voxel. Spikes in noisy or sparse-count regions (the coverage edge: a
    neighbourhood a quarter exact zeros, or below a tenth of the slice's
    median level) are counted apart. With the cut known, each peak is classed
    at a lattice node (honouring the punch cell) or off-lattice, in a
    position the run's search left alone or not (the run's own punch record,
    read as labels on the cut, `GET /api/modulation/{id}/labels`, never the
    form), and sharp or broad by its FWHM: a broad
    one (≥ 5 voxels along a slice axis) is a diffuse maximum kept, not a punch
    candidate. It also summarises the fitted `BraggProfile`
    (resolution-limited fraction, measured widths, anisotropy).
  - `backfill.ts` — hole-rim seam magnitude (σ units), bright residual plugs, and
    a checkerboard-fraction that flags periodic interpolation artefacts.
  - `flatten.ts` — the per-|Q|-shell floors before and after the flatten, in
    thirds of |Q|, the largest leftover floor in σ, and the pedestal removed,
    over the run's own fit range and at its own floor percentile (the 25th by
    default), as the flattened file records them (`flatten_settings`). Over
    the outer half of the shells the counts reach, `floor_trend` (the
    floors' rank correlation with |Q|) and `floor_span_fraction` (their range
    against the diffuse level) catch a pedestal the σ test hides beside
    strong diffuse structure: on a cut, and with `volumePedestal` over the
    whole volume's shell floors (`GET /api/volumes/{id}/shell-floors`), which
    the flatten's verdict reads (plan 4.1).
  - `dpdf.ts` — feature SNR vs background, strong-feature anisotropy (covariance
    ratio + orientation), radial trend, and back-FFT consistency pass-through.
- **`verdicts/`** — the check-verdict module: what each check's measurements
  mean. Each check (the five stages, the window against the coverage, the
  symmetry, the fill's texture, a second grain, the UB) has one entry in
  `rules.ts` with its rule, the words its tool writes, the criterion the rule
  is stated as and a stage's goal. The tools that judge call `judge`, which
  gives an outcome: met, needs attention or not judged, with its reasons and
  the data's problems no setting fixes. A check the grid is too coarse for
  (the ring check's 3D test, the fills' texture: pipeline.md) is not judged
  for that reason, "grid too coarse", its measurement saying why in the
  result the model reads (`ring_rule`, a cut's `not_judged`). On such a grid
  the ring removal subtracts no ring it could not confirm, and the rings'
  evaluation says so first (`notice`, from the stage's diagnostics: how many,
  what the grid needs, and the two ways out, a remedy arm C reads without).
  The outcome
  travels beside the tool's result, never in the text the model reads. `verdicts` reads a run's
  outcomes: a reply's for `{{achieved}}` and the answer checks, a report's for
  its cards and its goal. A result recorded without its outcomes (a replay, a
  validation record) is read from its words and numbers (`recorded.ts`).
  Where two readers read the same check differently, the reader matrix
  (`readers.ts`, and `rules.ts` for the rules' own) names the rule, D1 to D18,
  and its comment says the one line that would make them agree; a test pins
  each, and the user decides them one by one.
- **`context/`** — `loadContext.ts` fetches one cut through every stage (H–K at
  L=0 and the ΔPDF z=0 section by default, any cut on request) plus the run's
  records; `pipelineContext.ts` folds the metrics into the budgeted JSON
  context a model without tools reads, and the dataset's summary a model with
  tools reads instead. **`prompts/`** — the system prompts (`SYSTEM`, the
  metrics' glossary, without tools; `CORE`, the core, with them) and the
  message builders. **`provider/`** — a
  dependency-free streaming client with function calling, OpenAI-compatible and
  through Ollama's own chat API (`/api/chat`), and Claude through Anthropic's
  SDK behind the same calls (`anthropic.ts`, loaded only when Anthropic is
  picked): system messages become the system prompt, a round's tool results go
  back in one user message, and a turn that called tools is replayed exactly as
  Claude returned it, thinking included. With Tools on, the first request alone
  is about 7.2k tokens and a full assessment that reads two skills about 26.3k
  with room for the reply (`__tests__/tokenBudget.test.ts`;
  `scripts/measure_pilot_context.sh` prints them), so on LM Studio
  the chat reads the context length the model was loaded with
  (`/api/v0/models`) and, below 32k (`TOOLS_CONTEXT`, 32,768), says how far to
  raise it (`loadedContext`, `contextWarning`). The 32k is guidance: the
  window guard below goes by the window the model has. Before each request `provider/window.ts` estimates its
  tokens (`tokens.ts`): prose at 3.5 characters a token, data at 1.4 (tool
  results, call arguments and the fenced context JSON: a tokenizer may give
  every digit its own token), a result's rows of bare values at 1.2, and a
  skill's Markdown as `read_skill` returns it at 3.0 (under the 3.3 to 4.1
  local tokenizers read), scaled by the largest ratio of the server's own
  counts to that estimate. Ollama goes through `/api/chat` with
  `options.num_ctx`: the length the model already runs with when it holds the
  request and 6k for the reply (another app may be using the model, and any
  other length reloads it under them, `/api/ps`), else the smallest of 8k, 16k,
  32k, 64k and 128k that does, never below what the model last ran with and
  within the longest context `/api/show` reports. A request that cannot fit is
  not sent. A reply that runs out of room ends with a note and runs none of its
  cut-off calls. A reply the server could not parse (a tool call in the wrong
  syntax) is asked again, up to twice. A request that fails the way a server on
  a shared machine does is asked again after a pause of 5 s, then 20 s
  (`recovery.ts`): the model crashed or was unloaded, or the connection dropped
  (twice each), the server ran out of memory or sent nothing, 5 min before a
  reply began or 2 min within one (once each). What still fails ends the reply
  with a note that says what happened and what to do; its steps and text stay,
  and the evals record the failure's kind apart from a wrong answer.
  **`settings.ts`** — a localStorage store (provider, model, one key per
  provider's server, temperature, vision and tools opt-ins).
- **Tools** (`tools/`, `agent.ts`) — with *Tools* on, a reply is an agent loop:
  the browser runs each call the model makes against the same API the viewers
  use, sends the JSON back, and the model continues — up to twelve rounds. Every
  argument is checked; a bad call comes back to the model as an error it can
  correct. The transcript lists each call, which opens to its arguments and
  result, and a long one shows a live line while it runs. As each measuring or
  assessing call finishes, the console moves to the figure it looked at
  (*Follow*, on by default; `tools/openView.ts`): the cleanup page at its cut (a
  stage's worst plane for `assess_stage`, the H–K plane through the hole
  farthest outside its range for `texture_check`), the 3D-ΔPDF at its
  section, the Bragg profile with its peak selected, the Q–R band transform
  for the back-FFT check, or the Execution page for the run log. Each step's *Show* reopens its figure. While the panel
  is open, the cards the agent is on breathe a blue edge (`llm/highlight.ts`,
  `.ai-glow`): those a running step works on (narrowed to the stage a run or a
  tuning run is on), then those its answer mentions, for 8 s after the reply.
  The cleanup, 3D-ΔPDF and Q–R views, the Bragg profile panels, the Execution
  stages and log, and the Configure stage boxes all take it. A model or server
  that refuses tools gets the plain request and a note saying so. Each tool
  declares its facts beside its definition (`tools/facts.ts`): whether it only
  reads or acts, and on what; the verdicts it settles for the answer checks;
  the questions a local model is offered it for; its line in the transcript;
  the cards it lights; whether a reply that ran it gets a report; the skill it
  waits for. The agent loop, the answer checks, the report, the transcript,
  the highlights and the evals read them there instead of keeping their own
  lists of tool names; the model never sees them.
  - *Reading*: `describe_dataset`, `current_view`, `measure_reciprocal_cut`,
    `measure_dpdf_cut`, `line_profile`, `bragg_peaks`, `consistency_details`,
    `compare_datasets`, `configure_settings`, `run_log` (the last run's log).
  - *Assessing* — the checks the system prompt asks of every run, the five
    stages and the data's own problems that `{{achieved}}` reads
    (`assess_stage`, `radial_profile`, `texture_check`, `qmax_coverage`,
    `symmetry_check`, `grain_check` and `ub_check`):
    `assess_stage` judges a stage against its goal on the three principal
    planes (the tuning run's own evaluation, `tune/evaluate.ts`);
    `radial_profile` puts the stages' |Q|-shell medians side by side (rings
    left or diffuse dented); `texture_check` (`metrics/texture.ts`) asks
    whether the fills sit systematically above or below the range their rims
    allow, over every punch hole of the volume, each with its 3-D rim (a
    lattice-periodic pattern; flagged at a median ≥ 0.5σ and ≥ a fifth of the
    level with ≥ 75 % of holes one way; not judged on a grid too coarse for the
    rims; [the fills' texture](pipeline.md#the-fills-texture)), and whether the
    punch and backfill add variation around each |Q| shell, on cuts;
    `qmax_coverage` gives the share of the
    ΔPDF window's weight on unmeasured space, read from the ΔPDF's provenance
    (≲ 10⁻³ is clean), with the window's shape and scale. On a file without it,
    it compares how far the forward transform's window reaches in |Q| (the |Q|
    band if set, else the box faces, the coverage edge when tapered to it, or
    the box corners for a flat separable window) with the |Q| where shells
    stop being 95 % measured. With the window fitted to the coverage (the
    support on, an auto or ellipsoid window) the backend keeps at most 10⁻³ of
    its weight on unmeasured space by construction, so that weight, or the
    taper's reach, is its own target, not a check: the verdict says so, and
    judges where the counts end and a band that is set, which needs attention
    past the counts' edges. The coverage is measured once, in Python, on the
    raw volume's |Q| shells in 3D (`analysis/coverage.py`, served by both
    adapters: `GET /api/volumes/{id}/coverage` and the webbridge's
    `volume_coverage_json`); the principal planes only show where. It gives
    where the counts begin and end in |Q|, where a shell's voxels stop being
    mostly measured, finite and non-zero, with the box's nearest face. A
    volume that stores zeros for unmeasured space marks them measured: the
    window's support, the measured voxels, then runs past the counts, and no
    taper to the coverage follows them. It suggests the |Q| band
    they allow, and checks a band that is set. The Configure page shows the
    same edges under its |Q| band, with a *From raw data* button that sets
    the band to them. `symmetry_check` (`metrics/symmetry.ts`)
    compares a ΔPDF x–y section with its images under the cell's in-plane
    operations (hexagonal: six-, three-, two-fold and the a ↔ b mirror;
    orthogonal: the mirrors and the two-fold, and the four-fold when a = b), on
    the FFT's oblique grid; an
    operation the data were symmetrised with holds to ~10⁻³ or better.
    `grain_check` (`metrics/grains.ts`) takes the off-lattice peaks the
    punch's search recorded and groups them into orbits of the declared
    symmetry (from the volume's metadata). It tests the strongest two ways:
    against the Bragg nodes, where an orbit within a quarter of the node
    spacing is a displaced Bragg peak whose offset over |Q| bounds the
    rotation from below; and as a rotated copy of the Bragg lattice, a second
    grain, judged against the same search at random directions. A rotation
    under 2° is the UB, not a grain. `ub_check`
    (`analysis/ub_refine.py`, `GET /api/volumes/{id}/ub?cell=…&q_max=…`)
    measures each Bragg node's peak centre on the raw volume (the punch cell
    gives the nodes) and fits the UB that puts the centres on their nodes.
    On a volume symmetrised under its declared operations it fits only the
    changes that commute with them, since a misorientation is hidden there
    as rings. Elsewhere it fits the rotation and the cell. The cell is
    constrained by the declared symmetry; an unsymmetrised export declares
    none, so it takes the symmetry of the symmetrised export that names it
    as its `source_file`. Of a volume without a unit cell it says that
    neither its UB nor the origin of its grid was checked. It reports the
    peaks' offset along Q relative to |Q| by |Q| band and direction: an offset
    that changes with |Q| along a direction is not a UB error (see
    [UB refinement](algorithms/ub_refinement.md)). It also reports the peaks'
    mean offset from their nodes in r.l.u., before and after the fit: a UB
    error averages out over a centrosymmetric set of nodes and the fit removes
    it, while a shifted HKL origin moves every peak by one vector that stays,
    fitted beside the UB where the peaks clearly show it, which it then names
    as the origin's shift. `dpdf_peaks`
    (`analysis/dpdf_features.py`, `GET /api/deltapdf/{id}/features`) lists the
    3D-ΔPDF's strongest extrema from the whole volume: local extrema above a
    few robust σ (default 5) outside the origin's disk, one per ± pair, each
    with its vector in Å and in lattice units (to a fraction of a voxel), its
    sign and its size in σ (without a unit cell in the file: in lattice units
    alone, with no length). The copies of one correlation are one entry: the
    extrema that are images of one another under the point group the raw
    file declares, else those of one sign, length and size (without a cell,
    where lengths cannot be compared, each ± pair by itself; see
    [the ΔPDF's features](algorithms/delta_pdf.md#the-strongest-features-grouped-by-the-declared-symmetry-2026-10-19)).
  - *Display*: `dpdf_contrast` optimises the 3D-ΔPDF viewer's colour range in
    one call (the page's Auto rule, measured on the centre sections), reports the
    robust σ, the strongest feature and what the 99.5th and 99.97th percentiles
    would give, and warns when a range the user asks for is brighter than the
    optimum, where the FFT ripple shows. It acts: it sets the viewer's limit.
  - *The ΔPDF's σ*: every size the ΔPDF tools give in σ is in a robust σ
    (1.4826 × the median absolute deviation) outside the origin's disk, but
    each tool takes it over its own values, and its result says which
    (`sigma_of`, from `SIGMA_OF` in `metrics/dpdf.ts`): `measure_dpdf_cut` the
    section measured, `compare_datasets` that section on each dataset,
    `assess_stage` pdf each centre section its own, `dpdf_contrast` the three
    centre sections together, and `dpdf_peaks` the volume (its reading). On
    the validation's dev cases the volume's σ is 0.58 to 0.96 of the x–y
    section's through the origin, so a size in σ from one tool is no size in
    σ from another (plan 4.10).
  - *Acting*: `update_settings` (the method choices and thresholds in
    `tune/catalog.ts`, and the sample facts the tuner never proposes, the
    sample's modulation, one setting of the Configure page's four fields
    (`{"k": "1/3, 0, 0", "form": "planes"}`, `"none"` or `"default"`, the
    backend's own, which declares none too), and
    the punch cell, only when the user's latest
    message names them: the agent loop hands that message to the tools, and a
    change to a fact it does not name is refused, the call's other changes
    made; see [Guardrails](#guardrails)),
    `run_pipeline` (as the Run button: the console moves to the Execution page;
    without `from_stage` it computes what is missing, with it it recomputes from
    that stage on, and makes a stage before it again only where that stage's
    output is missing or its record says it no longer follows from its input
    and settings, as the Configure page's stage track marks it),
    `tune_pipeline` (below), and `show_in_viewer` (it acts on
    the view, as `dpdf_contrast` does). Neither run starts while another is
    going, and *Stop* cancels the one the model started.
  - *Marking*: `mark_region` (THY-44) marks a finding in the slice views for
    you to look at: a box or an ellipsoid (centre and half-widths) or up to 12
    points (satellites at h ± q, say), in r.l.u. on a cleanup stage's output
    (`raw`, `rings`, `punch`, `backfill`, `flatten`) or in Å along a, b, c on
    the ΔPDF (`pdf`; in units of a, b, c when the file has no unit cell), with a short label. No mark without its evidence
    (`llm/markEvidence.ts`): it cites the calls whose results show the region,
    as an answer cites a number (`dpdf_peaks`, or `dpdf_peaks.features.0`), and
    each must be a measuring tool's call (its facts' `measures`: not a skill,
    the listing, the view, the settings, the log or the run's verdict) that ran
    in this conversation, holds the field it names, and was not made stale by
    a run that recomputed the marked stage; a session file's steps never
    count. A region that is empty, outside the volume, or on a stage with no
    output is refused too, with why, before anything moves. Otherwise the
    console draws it and moves to it (`state/marks.ts`): the cleanup page cuts
    across the region's thinnest axis in Å⁻¹ (or on the plane holding most of
    its points), the 3D-ΔPDF cuts its three sections through it, and a view
    zooms only where the region is too small to see or out of view. The
    result says what was drawn: the views and cuts (on the cleanup page, every
    stage's view on that plane), how many points each holds, what the volume
    cut off, whether it zoomed, the evidence by step, and the mark's id
    (M1, …), which the answer names; an answer that names an id no call
    returned goes back ([Guardrails](#guardrails)). The same mark again is
    the same mark.
- **Report** (`report/`, `components/ReportView.tsx`) — a reply that assessed,
  tuned or ran the pipeline gets a *Report* button. The report is measured
  afresh when opened (`report/collect.ts` runs the agent's own tools:
  `describe_dataset`, `assess_stage` for every stage, `texture_check`,
  `qmax_coverage`, `symmetry_check`, and `grain_check` once the punch has run),
  so its numbers never depend on which tools
  the model called or on its wording. The check-verdict module judges each
  card from the outcomes those tools return (`verdicts/`, the report's reader),
  and `report/report.ts` assembles the cards' headlines and details around
  them and lists every miss as a caveat, and the punch's question for you
  when its sharp peaks off the lattice bunch at one fraction.
  `report/figures.ts` draws the cleanup stages on one shared scale and the
  ΔPDF sections with the page's Auto, axes at their real angle.
  `report/render.ts` writes it as a self-contained HTML page (inline styles
  and PNGs; *Print / PDF* uses the browser's print) and as Markdown. Both open
  on the goal, each check's verdict and numbers, the limitations that bear on
  them, the model's answer (a labelled summary) and the figures; the
  provenance — each check's criterion and measures, the dataset, the tuning
  trials, the agent's steps, the settings and the standing notes — follows in
  one *Details and provenance* section, collapsed on the page (*Print / PDF*
  opens it, and the downloaded page prints it open from the browser's own
  Print too, by a print style: Chrome/Edge 131+, Safari 18.4+, Firefox 143+)
  and in full in the Markdown. A tool call of the agent's that failed is among
  the limitations ("The agent's texture_check call failed: …"), since the
  part of a card it would have measured is then missing; the ΔPDF card's
  numbers give the round trip's fit as the tuner does: r, its even part and
  the odd share (what reads r below 1 on unsymmetrised data), and the
  normalised RMS.
- **Tuning** (`tune/`, the `tune_pipeline` tool) — the chat starts it when asked
  for the best result, and shows each stage's trials under that reply
  (`components/TuneProgress.tsx`). It runs the pipeline one stage at a time (rings →
  punch → backfill → flatten → ΔPDF). For each stage it runs the user's
  settings, asks the model for up to *n − 1* alternatives, runs each, measures
  every trial on the three principal planes (`tune/evaluate.ts`), and asks the
  model which trial best meets the stage's goal (`tune/prompts.ts` states each
  goal and its trade-off, e.g. no leftover peaks *without* punching more
  diffuse). The chosen settings go to the Configure page. The model can only
  change the settings in `tune/catalog.ts` — method choices and thresholds, not
  facts about the sample (supercell, the modulation, magnetic ion, |Q|
  band) — and every proposal is checked against it before anything runs.
  The tool's report holds every trial's changes and numbers, marking a trial
  whose numbers equal the current settings' as `no_effect`, so the model
  quotes the comparison rather than recalling it. A trial past a hard limit
  of its stage is no candidate while the user's settings keep it
  (`outOfBounds`). Today that is a ΔPDF window with more than 10⁻³ of its
  weight on unmeasured reciprocal space, the limit the backend's own window
  keeps. The ΔPDF stage also reports its x–y section's worst in-plane
  symmetry break, and the stage's note says why a trial was left out. When every tuned stage
  keeps the current settings, the later stages are not re-run.
  **Trials never touch `processed/`** (`nebula3d.server.tuning`). Each run gets
  a folder beside it, `tuning/<run>/`; each trial runs into
  `tuning/<run>/trials/<stage>-<n>/`, reading its input from the run's own
  chain, `tuning/<run>/processed/` (or from `processed/` for the stages before
  the run's first one — `run_pipeline(inputs=…)`). Keeping a trial copies its
  files into the chain, where the next stage reads them, and deletes the
  stage's trial folders; untuned stages between tuned ones are re-run once into
  the chain. A trial is measured through a dataset view of it,
  `<id>~tune~<run>~<stage>-<n>`, so every slice, Bragg-profile and
  back-FFT-check endpoint serves it unchanged; the chain, `<id>~tune~<run>`, is
  listed after its dataset in the sidebar once a stage is kept. The browser
  build does the same in its virtual file system (`webbridge.run`/`run_async`
  with `tuning_run`/`tuning_trial`, `tuning_start_json`,
  `tuning_promote_json`). `tests/test_tuning_runs.py` checks, through the
  library, the server's job processes and the bridge, that a tuning run leaves
  every file in `processed/` byte-identical.
- **Vision** (`render/sliceImage.ts`) — when enabled and the model is
  vision-capable, the rendered slice PNG is attached to stage reviews so the
  model can literally assess the image alongside the numbers.
