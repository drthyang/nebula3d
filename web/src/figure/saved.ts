// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Tsung-Han Yang
//
// After MOTIF (src/ui/settings.ts), by the same author: saved settings by name,
// kept in the browser and exported to or read from a small JSON file. They are
// a figure's look and layout (style.ts) and hold nothing of a volume.

import { applyValues, DEFAULT_STYLE, type FigureStyle } from "./style";

/** Version of the settings file; a file of a later one is refused rather than half read. */
export const SETTINGS_VERSION = 1;
const FORMAT = "figure-settings";

export interface SavedStyle {
  readonly name: string;
  readonly values: Readonly<Record<string, unknown>>;
}

export function settingsFileText(s: SavedStyle): string {
  return `${JSON.stringify({ nebula3d: FORMAT, version: SETTINGS_VERSION, name: s.name, values: s.values }, null, 1)}\n`;
}

/** Settings from a file's text; throws an Error in plain words when it is not one. */
export function readSettingsFile(text: string): SavedStyle {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error("This is not a NEBULA3D figure settings file (it is not JSON).");
  }
  const d = data as { nebula3d?: unknown; version?: unknown; name?: unknown; values?: unknown } | null;
  if (typeof d !== "object" || d === null || d.nebula3d !== FORMAT) throw new Error("This is not a NEBULA3D figure settings file.");
  if (typeof d.version !== "number" || d.version > SETTINGS_VERSION) {
    throw new Error(`These settings were written by a newer NEBULA3D (format ${String(d.version)}); this one reads format ${SETTINGS_VERSION}.`);
  }
  if (typeof d.values !== "object" || d.values === null || Array.isArray(d.values)) throw new Error("The settings file holds no settings.");
  const name = typeof d.name === "string" && d.name.trim() !== "" ? d.name.trim().slice(0, 60) : "Imported";
  return { name, values: d.values as Record<string, unknown> };
}

const STYLE_KEY = "nebula3d.figure.style";
const LIST_KEY = "nebula3d.figure.settings";
const START_KEY = "nebula3d.figure.settings.start";

function read(key: string): unknown {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? null : (JSON.parse(raw) as unknown);
  } catch {
    return null;
  }
}

/** False when the browser refuses (a private window, storage full). */
function write(key: string, value: unknown): boolean {
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** The settings kept in this browser. */
export function storedSettings(): SavedStyle[] {
  const list = read(LIST_KEY);
  return Array.isArray(list) ? list.filter((s): s is SavedStyle => isRecord(s) && typeof s.name === "string" && isRecord(s.values)) : [];
}
export const storeSettings = (list: readonly SavedStyle[]): boolean => write(LIST_KEY, list);

/** The name of the settings a figure opens with, or "". */
export function startName(): string {
  const v = read(START_KEY);
  return typeof v === "string" ? v : "";
}
export const setStartName = (name: string): boolean => write(START_KEY, name);

/** The look the page opens with: the settings marked for it, else the one left last, else the default. */
export function openingStyle(): FigureStyle {
  const start = storedSettings().find((s) => s.name === startName());
  const left = read(STYLE_KEY);
  return applyValues(DEFAULT_STYLE, start?.values ?? (isRecord(left) ? left : {})).style;
}
export const keepStyle = (style: FigureStyle): boolean => write(STYLE_KEY, style);
