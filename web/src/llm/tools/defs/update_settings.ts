// update_settings: changes settings on the Configure page, for the next run. It
// acts, and waits for the skill of each stage it changes (its facts' gate). A
// fact about the sample changes only when the user's latest message names it
// (tune/catalog.ts: namesSampleFact): a change to one it does not name is
// refused, and the rest of the call runs. A fact may hold more than one of the
// page's fields (the sample's modulation holds four): the model reads and
// writes it as one setting (SampleParam). The symmetry average's settings, the
// sample's Laue class above all, it never changes: it refuses them, and the
// model suggests a class to the user instead (SYMMETRY_AVERAGE_SETTINGS). The
// raw edge trim, a data choice no fact about the sample, changes the same way a
// fact does: only when the user's latest message names it (USER_CHOICE_PARAMS).
//
// The app's own call for an Apply card the user clicked carries a click grant
// (llm/consent.ts) for the card's exact changes: it lifts the guards for
// those changes alone, once, and also reaches the settings only the user sets
// (tune/userSettings.ts: the symmetry average's, the |Q| band, the magnetic
// ion). A model's call never carries one, so for the model nothing here
// changes: the same refusals, in the same words.

import { autoSettings, patchSettingsOf, writeDecisionSettings } from "../../../state/configWrites";
import { tailHeld, TAIL_REFUSAL, writeAutoSettings } from "../../auto/settingsWrites";
import { noteAgentEdit } from "../../../state/agentEdits";
import { settingsOf, type PipelineConfig } from "../../../state/pipelineStore";
import {
  allowedValues,
  displayValue,
  isSampleFact,
  isUserChoice,
  namesSampleFact,
  namesUserChoice,
  SAMPLE_PARAMS,
  sampleFactRefusal,
  SYMMETRY_AVERAGE_SETTINGS,
  symmetryAverageRefusal,
  toFormValue,
  TUNE_PARAMS,
  TUNE_STAGES,
  USER_CHOICE_PARAMS,
  userChoiceRefusal,
  type TuneStage,
} from "../../tune/catalog";
import { grantCovers, redeemGrant } from "../../consent";
import { checkUserSettings, userSetting, type UserSetting } from "../../tune/userSettings";
import { keysOf } from "../facts";
import { checkIdle, unique } from "../shared/pipeline";
import { namesRingSetting, RING_SETTINGS, ringEvidenceRefusal, ringVerdictAllowsChange } from "../shared/ringGate";
import { settingTitle } from "../../apply/settingTitle";
import { ToolArgError, type ChatTool } from "../types";

/** A setting update_settings changes: a method choice or threshold of the catalog, or a fact about the sample. */
interface Settable extends UserSetting {
  stage: TuneStage;
  appliesWhen?: (s: PipelineConfig) => boolean;
}

const SETTABLE: Settable[] = [
  ...TUNE_PARAMS.map(
    (p): Settable => ({
      key: p.key,
      stage: p.stage,
      fields: [p.key],
      read: (s) => displayValue(p, s[p.key]),
      write: (value) => ({ [p.key]: toFormValue(p.key, value, p.stage) }),
      appliesWhen: p.appliesWhen,
    }),
  ),
  ...SAMPLE_PARAMS,
  ...USER_CHOICE_PARAMS,
];
const findSettable = (key: string): Settable | undefined => SETTABLE.find((p) => p.key === key);
const userSets = (key: string): boolean => (SYMMETRY_AVERAGE_SETTINGS as readonly string[]).includes(key);
/** A setting update_settings writes: its own, or, under a click grant alone, one only the user sets (its stage null: the symmetry average's). */
const settableOrUsers = (key: string): (Omit<Settable, "stage"> & { stage: TuneStage | null }) | undefined => findSettable(key) ?? userSetting(key);

// The stage of each setting, for the skill gate (skills.ts).
const SETTING_STAGE = new Map(SETTABLE.map((p) => [p.key, p.stage]));

// What update_settings does and when (THY-63 R2: a contract of at most 500
// characters, the lint's cap), and the catalogue of what it changes, the
// model's one source of the settings' names, values and ranges, beside it.
const CONTRACT =
  "Change settings on the Configure page for the next run_pipeline: only those the user named or agreed to, when they " +
  "ask for a change or to improve or tune the result; when unsure which they mean, ask. A fact about the sample changes " +
  "only when the user's latest message names it, never to improve a result. The magnetic ion, the |Q| band and the " +
  "symmetry average (the symmetry* settings) stay with the user: suggest a Laue class with your evidence. " +
  "Returns each change and the stage to rerun from.";

// A fact about the sample in a few words: its catalog help is the Configure page's.
const BRIEF: Record<string, string> = {
  modulation: 'satellites G ± m·k left alone (form points) or the planes through them (planes); order m 1–6; several k by ";"',
  punchSupercellH: "the punch's indexing cell along H: 2 on a doubled cell, the nodes between not punched",
  punchSupercellK: "along K",
  punchSupercellL: "along L",
  edgeTrim: "voxel layers off the raw coverage edge at load, default 1",
};
const brief = (p: { key: string; allowed: string; help: string }): string => `${p.key} (${p.allowed}; ${BRIEF[p.key] ?? p.help})`;

// What a method choice's values alone do not say: the Tail-following footprint
// is the user's own choice for a run (owner, D-159 B and D-160 A), the rule its
// catalog help gives the tuning prompts.
const METHOD_NOTE: Record<string, string> = { punchFootprint: "; tail only when the user asks" };

/** The settings update_settings changes: the method choices and thresholds, then the facts about the sample. */
const CATALOGUE =
  `${TUNE_PARAMS.map((p) => `${p.key} (${allowedValues(p)}${METHOD_NOTE[p.key] ?? ""})`).join(", ")}. ` +
  `Facts about the sample: ${[...SAMPLE_PARAMS, ...USER_CHOICE_PARAMS].map(brief).join(", ")}.`;

export const update_settings: ChatTool = {
  name: "update_settings",
  facts: {
    label: "Changed settings",
    acts: "settings",
    reachesBackend: false,
    invalidates: ["settings"],
    // The stages of the method choices and thresholds it changes.
    highlights: (args) => {
      const changes = args.changes && typeof args.changes === "object" ? Object.keys(args.changes) : [];
      return keysOf(changes.map((key) => TUNE_PARAMS.find((p) => p.key === key)?.stage));
    },
    // The stages of the settings it changes, the sample's facts included.
    gate: {
      doing: "change",
      stages: (args) => {
        const changes = args.changes;
        if (!changes || typeof changes !== "object" || Array.isArray(changes)) return [];
        return unique(Object.keys(changes).flatMap((k) => (SETTING_STAGE.has(k) ? [SETTING_STAGE.get(k)!] : [])));
      },
    },
  },
  description: `${CONTRACT}\n${CATALOGUE}`,
  parameters: {
    type: "object",
    properties: {
      changes: { type: "object", description: 'Setting → new value, e.g. {"punchMinSig": 6}' },
    },
    required: ["changes"],
  },
  run: async (args, ctx) => {
    // The click grant the app's own call for a card carries (llm/consent.ts),
    // used up here whatever follows; none on a model's call.
    const grant = redeemGrant(ctx);
    checkIdle();
    const changes = args.changes;
    if (!changes || typeof changes !== "object" || Array.isArray(changes) || !Object.keys(changes).length) {
      throw new ToolArgError("changes must be an object of setting → value");
    }
    // Keep the other changes. If all are refused the call fails.
    const message = ctx.userMessage ?? "";
    const ringHeld = (key: string): boolean => RING_SETTINGS.includes(key) && !namesRingSetting(message) && !ringVerdictAllowsChange(ctx);
    const tail = tailHeld(ctx.auto, changes as Record<string, unknown>, ctx.dataset.id);
    const edited = ctx.auto ? autoSettings.protectedFields(ctx.dataset.id) : [];
    const choices = new Set<string>();
    const refused: { setting: string; why: string }[] = [];
    const asked = Object.entries(changes).filter(([key, value]) => {
      // A click lifts each guard for exactly the setting and value it approved.
      const setting = settableOrUsers(key);
      if (setting && grantCovers(grant, key, value, setting.write)) return true;
      if (!findSettable(key) && !userSets(key)) {
        throw new ToolArgError(`${key} cannot be changed; these can: ${SETTABLE.map((q) => q.key).join(", ")}`);
      }
      let why: string;
      if (tail && key === "punchFootprint") why = TAIL_REFUSAL;
      else if (userSets(key)) why = symmetryAverageRefusal(key);
      else if (isSampleFact(key) && !namesSampleFact(message, key)) why = sampleFactRefusal(key);
      else if (ringHeld(key)) why = ringEvidenceRefusal(key);
      else if ((isUserChoice(key) && !namesUserChoice(message, key)) || setting?.fields.some((k) => edited.includes(k))) {
        choices.add(key);
        why = userChoiceRefusal(key);
      } else return true;
      refused.push({ setting: key, why });
      return false;
    });
    if (!asked.length) throw new Error(refused.map((r) => r.why).join(" "));
    const before = settingsOf(ctx.dataset.id);
    const patch: Partial<PipelineConfig> = {};
    const unchanged: string[] = [];
    try {
      for (const [key, value] of asked) {
        const fields = settableOrUsers(key)!.write(value);
        if (Object.entries(fields).every(([k, v]) => before[k as keyof PipelineConfig] === v)) unchanged.push(key);
        else Object.assign(patch, fields);
      }
      // Check user-only settings together, including both edges of the |Q| band.
      if (asked.some(([key]) => !findSettable(key))) checkUserSettings({ ...before, ...patch });
    } catch (e) {
      throw new ToolArgError((e as Error).message);
    }
    if (ctx.auto) writeAutoSettings(patch, ctx.dataset.id);
    else if (ctx.card) writeDecisionSettings(patch, false, ctx.dataset.id);
    else patchSettingsOf(ctx.dataset.id, patch);
    // The page shows the fields the agent changed (state/agentEdits.ts): UI only.
    noteAgentEdit(Object.keys(patch) as (keyof PipelineConfig)[], ctx.dataset.id);
    const after = settingsOf(ctx.dataset.id);
    const changed = asked.filter(([key]) => !unchanged.includes(key)).map(([key]) => {
      const p = settableOrUsers(key)!;
      return {
        setting: key,
        from: p.read(before),
        to: p.read(after),
        ...(p.appliesWhen && !p.appliesWhen(after) ? { note: "no effect with the current model" } : {}),
      };
    });
    const rerunFrom = TUNE_STAGES.find((st) => changed.some((c) => settableOrUsers(c.setting)!.stage === st));
    // The step's line names the settings as the console does; its result keeps the keys.
    const done = changed.length
      ? changed.map((c) => `${settingTitle(c.setting)} ${c.from} → ${c.to}`).join(", ")
      : `no change: ${unchanged.map(settingTitle).join(", ")} already set`;
    const summary = [done];
    const describe = (label: string, matches: (key: string) => boolean) => {
      const titles = refused.map((r) => r.setting).filter(matches).map(settingTitle);
      if (titles.length) summary.push(`refused, ${label}: ${titles.join(", ")}`);
    };
    describe("a fact about the sample", isSampleFact);
    describe("the user's to choose", (key) => choices.has(key));
    describe("the user's to set", userSets);
    describe("no 3D verdict of a powder ring left", ringHeld);
    return {
      result: {
        changed,
        ...(unchanged.length ? { already_set: unchanged } : {}),
        ...(refused.length ? { refused } : {}),
        rerun_from: rerunFrom ?? null,
      },
      summary: summary.join("; "),
    };
  },
};
