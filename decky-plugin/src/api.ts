// What the upkeep script writes in ~/upkeep, and how to ask it for something. The backend is main.py.
import { callable } from "@decky/api";
import { useEffect, useState } from "react";
import { APP_NAME } from "./name";

export type Phase = "clear" | "caution" | "alert" | "evasion" | "standby";
export type Health = "ok" | "fail" | "warn" | "unknown" | "off";
export type Line = { time: string; text: string; source?: string };
export type Suspect = {
  key: string; name: string; from?: string | null; to?: string | null; since?: string | null; bars: number; word: string; why: string;
};
export type Verdict = {
  sure: boolean; bars: number; word: string; cause: string | null; suspects: Suspect[]; cleared: { name: string; why: string }[];
  prove: string | null; first: string | null; scope: string; known_good: boolean;
};
export type Fix = { do: string; title: string; text: string; save?: string; items?: string[]; page?: string };
export type Older = { save: string; version: string | null; time: string; good: boolean };
export type Plugin = {
  key: string; name: string; version: string | null; source: "store" | "github" | "upkeep" | "other"; repo: string | null;
  off: boolean; held: boolean; self: boolean; fix: boolean; state: Health; text: string; since: string | null; older: Older[];
};
export type SavedItem = { key: string; name: string; version: string | null; same: boolean; have: boolean; gone?: boolean };
export type Save = { id: string; time: string; why: string; good: boolean; kind: string; items: SavedItem[]; changes: number; notes: string[] };
export type ManualPage = { id: string; title: string; wrong: string; why: string; steps: { text: string; cmd?: string }[]; tested: string };
export type Status = {
  version: string; os: string; os_name: string; time: string; phase: Phase; headline: string; line: string;
  watch: { from: string; until: string; text: string } | null;
  checks: { id: string; name: string; state: Health; text: string }[];
  notes: (Line & { key: string; name: string })[];
  broken: { key: string; name: string; text: string; kind: string; events: Line[]; times: number }[];
  verdict: Verdict | null; fixes: Fix[]; happens: Record<string, string[]>;
  proof: { key: string; name: string; bad: string; good: string; time: string } | null;
  undo: { text: string; time: string; do?: string; steam?: boolean } | null; // do: what Undo does (load, on, off)
  steam: {
    version: string; waiting: string | null; held: boolean; ours: boolean; held_days: number | null; copies: string[]; auto: boolean;
    since: string | null;
  };
  decky: { version: string; since: string | null; skip: string | null; older: string[] };
  system: { version: string };
  equipment: Plugin[]; updates: Record<string, string>; reported: string[]; saves: Save[]; manual: ManualPage[];
  last_good: string | null; rescue: boolean; log: { time: string; state: string; text: string }[];
};
export type Row = {
  name: string; old?: string | null; new?: string | null; status: string; note?: string | null; key?: string | null;
  held?: boolean; locked?: boolean; warn?: string | null; dir?: string; source?: string; self_updates?: boolean;
};
export type Issue = {
  name: string; problem: string; reason?: string | null; action?: string | null; action_detail?: string | null;
  hint?: string | null; log?: string | null; phase?: string | null;
};
export type Report = {
  generated: string; health_checked?: string | null; partial?: boolean; issues: Issue[]; system: Row[]; plugins: Row[];
  flatpaks: Row[]; runtimes_updated: number; health: { ok: boolean; state?: Health; text: string }[];
};
export type Step = { key: string; name: string; group: string; state: string; percent?: number | null; detail?: string | null };
export type Progress = { kind: string; running: boolean; started: string; updated: string; items: Step[] };
export type Action = { action: string; ok: boolean; message: string; time: string };
export type Answer = { ok: boolean; message: string };
export type Switch = "UPDATE_SYSTEM" | "UPDATE_FLATPAKS" | "UPDATE_DECKY" | "UPDATE_PLUGINS" | "RESCUE_SCREEN" | "SLEEP_AFTER_WAKE";
export type Distro = "bazzite" | "steamos";
export type Setup = {
  done: boolean; distro: Distro; detected: Distro | null; installed: boolean; cli: string; rescue: string | null;
  switches: Record<Switch, boolean>; held: string[]; plain: boolean;
};
export type Schedule = { frequency: string; hour: number; minute: number; weekday: string; next_run?: string | null };
export type RollbackInfo = { current: string | null; held: string | null; fits: string | null; target: { version: string; source: string } | null };
export type News = Partial<Files>;
type Files = { status: Status | null; progress: Progress | null; action: Action | null; check: Report | null; report: Report | null };
type Poll = { stamps: Record<string, string>; busy: boolean } & Partial<Files>;

const poll = callable<[Record<string, string>], Poll>("poll");
const start = callable<[string[]], Answer>("start");
export const hello = callable<[], void>("hello");
export const rollbackInfo = callable<[], RollbackInfo | null>("rollback_info");
export const wasSeen = callable<[string, string], boolean>("was_seen");
export const markSeen = callable<[string, string], void>("mark_seen");
export const getSetup = callable<[], Setup>("get_setup");
export const setDistro = callable<[Distro], Setup>("set_distro");
export const setSwitch = callable<[Switch, boolean], Setup>("set_switch");
export const setPlain = callable<[boolean], Setup>("set_plain");
export const setHeld = callable<[string, boolean], Setup>("set_held");
const rescueArt = callable<[], Record<string, string>>("rescue_art");
export const getSchedule = callable<[], Schedule>("get_schedule");
export const setSchedule = callable<[string, number, number, string], Schedule>("set_schedule");

export const failed = (e: unknown) => console.error("Upkeep", e);
export const ms = (iso?: string | null) => (iso ? new Date(iso).getTime() : 0);

/** Everything the screens show. Lives outside the panel, because Decky throws the panel away when the menu closes. */
export const live = {
  status: null, progress: null, action: null, check: null, report: null,
  busy: false,
  loaded: false, // the backend answered at least once
  asked: 0, // when the last request went out, until its work shows up
  what: "", // and what it was
  notice: null, // how the last request ended
} as Files & { busy: boolean; loaded: boolean; asked: number; what: string; notice: Answer | null };

const watchers = new Set<() => void>();
const changed = () => watchers.forEach((f) => f());
export const panelOpen = () => watchers.size > 0;

/** Draws the calling component again whenever something in `live` changes. */
export function useLive() {
  const [, again] = useState(0);
  useEffect(() => {
    const f = () => again((n) => n + 1);
    watchers.add(f);
    look();
    return () => void watchers.delete(f);
  }, []);
  return live;
}

let stamps: Record<string, string> = {};
let timer: ReturnType<typeof setTimeout> | undefined;
let looking = false;
let stopped = true;
let worked = 0; // when a job was last seen working
let onNews: (files: News) => void = () => {};

/** Is the upkeep script still watching whether a fix held? A note left in the file from an earlier one doesn't count. */
export const watching = () => ms(live.status?.watch?.until) > Date.now();

/** How long until the next look. This is all the panel does while its menu is closed, so it is kept rare:
 *  every second only while you are looking at something that moves. */
function pace() {
  const going = live.busy || live.asked > 0 || watching();
  return panelOpen() ? (going ? 1000 : 3000) : going ? 5000 : 60000;
}

/** Asks for what changed, now and then again. */
async function look() {
  if (looking || stopped) return;
  looking = true;
  clearTimeout(timer);
  try {
    const { stamps: now, busy, ...files } = await poll(stamps);
    const first = !live.loaded;
    const news = Object.keys(files).length > 0;
    stamps = now;
    Object.assign(live, files);
    // The work a request asked for has begun or ended, or never came.
    const begun = Math.max(ms(files.progress?.started), ms(files.action?.time));
    if (live.asked && begun > live.asked - 2000) live.asked = 0;
    // A job that is working may be the one that was asked for, or one it has to wait for. Either way something
    // is happening, so the wait for an answer only counts while everything is quiet.
    if (busy) worked = Date.now();
    if (live.asked && Date.now() > Math.max(live.asked, worked) + 45000) {
      live.asked = 0;
      tell({ ok: false, message: "Nothing happened. Try again, or restart the PC." });
    }
    if (news || first || busy !== live.busy) {
      live.busy = busy;
      live.loaded = true;
      onNews(files); // also when a job only began or ended: what was held back for it can be said now
      changed();
    }
  } catch (e) {
    failed(e);
  }
  looking = false;
  if (!stopped) timer = setTimeout(look, pace());
}

export function begin(news: (files: News) => void) {
  onNews = news;
  stopped = false;
  look();
}

export function end() {
  stopped = true;
  clearTimeout(timer);
}

/** Say something at the bottom of the panel. */
export function tell(notice: Answer | null) {
  live.notice = notice;
  changed();
}

/** Ask the upkeep script to do something. It checks the request itself and runs it on its own. */
export async function ask(...words: string[]) {
  live.asked = Date.now();
  live.what = words[0];
  tell(null);
  let a: Answer;
  try {
    a = await start(words);
  } catch (e) {
    failed(e);
    a = { ok: false, message: "Decky didn't answer. Try again in a moment." };
  }
  if (!a.ok) {
    live.asked = 0;
    tell(a);
  }
  look();
  return a.ok;
}

// What is over in seconds, or goes on in the background. The rest gets the whole screen.
const SMALL = ["scan", "boot", "check", "report", "hold", "release", "save", "good"];

/** The job that is going on now, if it is one worth showing on the whole screen. */
export function bigJob(): Progress | null {
  const p = live.progress;
  return live.busy && p?.running && !SMALL.includes(p.kind) ? p : null;
}
/** One like that was asked for, but hasn't said anything yet. */
export const starting = () => live.asked > 0 && !SMALL.includes(live.what);
export const jobRunning = (kind: string) => !!(live.busy && live.progress?.running && live.progress.kind === kind);

const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
const SHORTCUT = 1073741824; // Steam's number for a program you added yourself

/** Puts the rescue screen in the Steam library, which is also how Upkeep opens it. If it is there already, it is put right. */
export async function addRescue(path: string) {
  const { appStore, SteamClient } = window as any;
  const apps = SteamClient.Apps;
  const folder = path.slice(0, path.lastIndexOf("/"));
  const old = appStore?.allApps?.find((a: any) => a.app_type === SHORTCUT && a.display_name === APP_NAME);
  const id: number = old?.appid ?? (await apps.AddShortcut(APP_NAME, path, folder, ""));
  await pause(1500); // Steam needs a moment before it takes the rest
  apps.SetShortcutName(id, APP_NAME);
  apps.SetShortcutExe(id, `"${path}"`);
  apps.SetShortcutStartDir(id, `"${folder}"`);
  const art = await rescueArt();
  for (const kind in art) await apps.SetCustomArtworkForApp(id, art[kind], "png", Number(kind));
  await pause(1500); // until it is in Steam's file, where the upkeep script looks
}
