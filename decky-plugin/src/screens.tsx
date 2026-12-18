// The panel's screens. They only show what the upkeep script found, and send it a request when you press something.
import { FC, ReactNode, useEffect, useState } from "react";
import {
  Distro, Plugin, Progress, Report, RollbackInfo, Row, Save, SavedItem, Setup, Status, Switch, addRescue, ask, failed, jobRunning, live, ms,
  rollbackInfo, setHeld, tell,
} from "./api";
import { Banner, Bars, Btn, Card, Gear, Lcd, Operator, Radar, Sec, Spot, Stack, Steps, Talk, Toggle, tint } from "./look";
import { APP_NAME, TAGLINE } from "./name";

export type Choice = { value: string | number; label: string };
/** A screen, with what it needs to know. `from` is the button that was pressed on it, to come back to. */
export type Page = {
  name: string; id?: string; from?: string; title?: string; steps?: string[]; words?: string[]; warn?: string | null;
  options?: Choice[]; now?: string | number; pick?: (value: any) => void;
};
export type Nav = { go: (page: Page) => void; back: () => void; home: () => void; setup: Setup; save: (change: Promise<Setup>) => void };
export type Screen = FC<{ nav: Nav; s: Status; page: Page }>;

// ---------------------------------------------------------------- words

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const two = (n: number) => String(n).padStart(2, "0");
export const clock = (iso?: string | null) => (iso ? `${two(new Date(iso).getHours())}:${two(new Date(iso).getMinutes())}` : "--:--");
export const many = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
export const plain = (version?: string | null) => (version ?? "?").replace(/^v(?=\d)/, "");
export const SYSTEM: Record<Distro, string> = { bazzite: "Bazzite", steamos: "SteamOS" };

export function day(iso?: string | null): string {
  if (!iso) return "?";
  const d = new Date(iso), start = new Date();
  start.setHours(0, 0, 0, 0);
  const ahead = Math.floor((d.getTime() - start.getTime()) / 86400000);
  const name = ahead === 0 ? "Today" : ahead === -1 ? "Yesterday" : ahead === 1 ? "Tomorrow" : `${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return `${name}, ${clock(iso)}`;
}

/** The same, in the middle of a sentence. */
export const when = (iso?: string | null) => day(iso).replace(/^(Today|Yesterday|Tomorrow)/, (word) => word.toLowerCase());

export const Top: FC<{ title: string; right?: string }> = ({ title, right = "B  Back" }) => (
  <div className="top">
    <span>{title}</span>
    <span className="mono">{right}</span>
  </div>
);

/** A page with nothing on it any more, or nothing yet. */
export const Empty: FC<{ nav: Nav; title: string; text: string }> = ({ nav, title, text }) => (
  <>
    <Top title={title} />
    <div className="say">{text}</div>
    <Btn first title="Back" onPress={nav.back} />
  </>
);

const Fact: FC<{ name: string; children: ReactNode }> = ({ name, children }) => (
  <div className="fact">
    <span className="d">{name}</span>
    <span>{children}</span>
  </div>
);

// ---------------------------------------------------------------- what can be updated

type Offer = { key: string; name: string; from: string; to: string; note?: string | null; warn?: string | null; held?: boolean };

/** {key: update} from the last update check, without what went in since. */
export function offers(s: Status, check: Report | null = live.check): Record<string, Offer> {
  const found: Record<string, Offer> = {};
  for (const r of check ? [...check.system, ...check.plugins, ...check.flatpaks] : []) {
    const gone = (r.key === "decky" || r.key?.startsWith("plugin:")) && !(r.key in s.updates);
    if (r.status === "available" && r.key && !r.locked && !gone)
      found[r.key] = { key: r.key, name: r.name, from: r.old ? plain(r.old) : "", to: r.new ? plain(r.new) : "", note: r.note, warn: r.warn, held: r.held };
  }
  if (check?.runtimes_updated)
    found.runtimes = { key: "runtimes", name: "Shared parts", from: "", to: `${check.runtimes_updated} to update`, note: "Your apps run on them" };
  return found;
}

/** A newer Decky that can't go in on this PC, if the last check found one. It is told, but it can't be picked. */
function barred(s: Status, check: Report | null = live.check): Row | undefined {
  return check?.system.find((r) => r.key === "decky" && r.status === "available" && r.locked && plain(r.old) === plain(s.decky.version));
}

/** The setting that says whether an update of this kind goes in by itself. */
const kind = (key: string): Switch =>
  key === "system" ? "UPDATE_SYSTEM" : key === "decky" ? "UPDATE_DECKY" : key.startsWith("plugin:") ? "UPDATE_PLUGINS" : "UPDATE_FLATPAKS";

/** The plugins that can be told as not working: the ones that are on. */
const tellable = (s: Status) => s.equipment.filter((e) => !e.off && e.source !== "upkeep");

/** What pressing Undo does: a plugin is turned back on or off, or the copies from before go back in (Steam too, at times). */
function undoSteps(s: Status): string[] {
  const u = s.undo!;
  const turn = u.do === "on" || u.do === "off";
  const steps = s.happens[u.steam ? "steam" : turn ? u.do! : "load"] ?? [];
  return [`${u.text}. This turns that around.`, ...(turn ? steps : steps.slice(1))];
}

function confirmUpdate(nav: Nav, s: Status, keys: string[]) {
  const all = offers(s);
  const restarts = keys.some((k) => k === "decky" || k.startsWith("plugin:"));
  nav.go({
    name: "confirm",
    title: keys.length === 1 ? `Update ${all[keys[0]]?.name ?? "it"}?` : `Install ${keys.length} updates?`,
    steps: [
      ...(restarts ? s.happens.run ?? [] : ["The updates are downloaded and installed. Decky keeps running."]),
      ...(keys.includes("system") ? ["The system update is used after the next restart of the PC."] : []),
    ],
    warn: keys.map((k) => all[k]?.warn).find(Boolean),
    words: ["update", ...keys],
  });
}

function confirmHold(nav: Nav, on: boolean) {
  nav.go(
    on
      ? {
          name: "confirm", title: "Keep Steam on this version?", words: ["hold"],
          steps: [
            "Steam stops updating itself, so Decky and your plugins keep fitting.",
            "It gets no security fixes meanwhile, so don't keep this forever.",
            "You can let it update again under Equipment, Steam.",
          ],
        }
      : {
          name: "confirm", title: "Let Steam update again?", words: ["release"],
          steps: [
            "Steam updates itself the next time it starts.",
            "Update Decky right after that. The old one may not fit the new Steam.",
            "Upkeep keeps a copy of the Steam you have now, so you can go back.",
          ],
        },
  );
}

/** Adds the rescue screen to the Steam library. Upkeep can only open it from there. */
export const AddRescue: FC<{ path: string }> = ({ path }) => {
  const [adding, setAdding] = useState(false);
  const add = async () => {
    setAdding(true);
    try {
      await addRescue(path);
      await ask("scan");
    } catch (e) {
      failed(e);
      tell({ ok: false, message: "Steam didn't take it. Restart the PC and try again." });
    }
    setAdding(false);
  };
  return (
    <Btn title={adding ? "Adding it..." : "Add the rescue screen"} off={adding} onPress={add}
      sub="Puts it in your library. Then it can open by itself when Decky is down." />
  );
};

// ---------------------------------------------------------------- 1. situation

export const Situation: Screen = ({ nav, s }) => {
  const v = s.verdict;
  const updates = Object.values(offers(s)).filter((o) => !o.held).length;
  const looking = jobRunning("scan") || jobRunning("boot") || live.asked > 0;
  const suspect = v?.suspects.find((x) => x.key === v.cause);
  const last = s.saves[0];
  return (
    <>
      <Top title={TAGLINE} right={looking ? "Looking..." : ""} />
      <Banner phase={s.phase} small={v ? "since" : "checked"} right={clock(v ? v.first : s.time)} />
      <div className="say">{s.headline}</div>
      {!v && <div className="line">{s.line}</div>}
      <Radar s={s} />
      {v && (
        <>
          <Card title="Cause">
            <div className="v">{suspect && v.sure ? `${suspect.name} ${plain(suspect.to ?? "")}` : v.sure ? "Steam and Decky don't fit together" : "Not sure yet"}</div>
            <div className="conf">
              <Bars n={v.bars} />
              <span>{v.word}</span>
            </div>
          </Card>
          <Btn first main title="Answer the call" sub="What happened, and how to fix it" onPress={() => nav.go({ name: "call" })} />
        </>
      )}
      {!v && s.notes.length > 0 && (
        <>
          <Card title="What it printed" stop>
            {s.notes.slice(0, 3).map((n, k) => (
              <div key={k} className="d">{`${n.name}: ${n.text}`}</div>
            ))}
          </Card>
          <Btn first main title="It works for me" sub="Upkeep remembers that this is normal" onPress={() => ask("good")} />
        </>
      )}
      {!v && s.notes.length === 0 && s.steam.waiting && !s.steam.held && (
        <Btn first main title="Keep the Steam I have" sub="Or do nothing, and let it update" onPress={() => confirmHold(nav, true)} />
      )}
      {s.phase === "clear" && (
        <>
          {last?.good && last.changes === 0 && (
            <Card title="Saved">
              <div className="v">This setup, as a save point</div>
              <div className="d">{`${day(last.time)}. Go back to it if an update breaks something.`}</div>
            </Card>
          )}
          <Btn first main id="updates" title={updates ? `See ${many(updates, "update")}` : "Check for updates"} onPress={() => {
            if (!updates) ask("check");
            nav.go({ name: "equipment" });
          }} />
        </>
      )}
      {s.undo && (
        <Btn title="Undo the last fix" sub={s.undo.text} onPress={() =>
          nav.go({ name: "confirm", title: "Undo the last fix?", words: ["undo"], steps: undoSteps(s) })
        } />
      )}
      {!v && !s.rescue && nav.setup.rescue && <AddRescue path={nav.setup.rescue} />}
      <Btn first title="Look again" sub="Takes a few seconds and changes nothing" off={looking} onPress={() => ask("scan")} />
      <div className="menu">
        <Btn row title="Evidence" right={v ? "Who did it" : "What was checked"} onPress={() => nav.go({ name: "evidence" })} />
        <Btn row title="Equipment" right={updates ? many(updates, "update") : many(s.equipment.length, "plugin")} onPress={() => nav.go({ name: "equipment" })} />
        <Btn row title="Save points" right={`${s.saves.length} saved`} onPress={() => nav.go({ name: "saves" })} />
        <Btn row title="Do it yourself" right="Step by step" onPress={() => nav.go({ name: "manual" })} />
        <Btn row title="Settings" right="Schedule, reports" onPress={() => nav.go({ name: "settings" })} />
        <Btn row title="Something else not working?" sub="Some plugins break without leaving an error" onPress={() => nav.go({ name: "broken" })} />
      </div>
    </>
  );
};

// ---------------------------------------------------------------- 2. the call

/** Which layer of the PC to show in red: the cause, or else what failed. */
function layer(s: Status): string | null {
  const cause = s.verdict && s.verdict.bars > 1 ? s.verdict.cause ?? s.verdict.suspects[0]?.key : null;
  if (cause) return cause === "pair" ? "steam" : cause.startsWith("plugin:") ? "plugin" : cause;
  return s.broken.some((b) => b.kind === "menu" || b.kind === "service") ? "decky" : s.broken.length ? "plugin" : null;
}

export const Call: Screen = ({ nav, s }) => {
  const [done, setDone] = useState(false);
  const v = s.verdict;
  if (!v) return <Empty nav={nav} title="Call" text="That one is solved." />;
  const press = (fix: Status["fixes"][number]) => {
    const items = fix.items ?? [];
    if (fix.do === "manual") return nav.go({ name: "manual", id: fix.page });
    if (fix.do === "run") return confirmUpdate(nav, s, items);
    const words = fix.do === "load" ? ["load", fix.save ?? "", ...items] : fix.do === "off" ? ["off", ...items] : [fix.do];
    nav.go({ name: "confirm", title: `${fix.title}?`, steps: s.happens[fix.do === "load" && items.includes("steam") ? "steam" : fix.do], words });
  };
  return (
    <>
      <Top title="Call" />
      <div className="codec">
        <Operator talking={!done} />
        <div className="mid">
          <small>Broke at</small>
          <Lcd text={clock(v.first)} />
          <Bars n={v.bars} />
          <span className="warn">{v.word}</span>
        </div>
        <Stack bad={layer(s)} />
      </div>
      <Spot className="talk">
        <Talk text={`${s.headline}. ${s.line}`} still={nav.setup.plain} onDone={setDone} />
      </Spot>
      {s.fixes.map((f, n) => (
        <Btn key={n} first={n === 0} main={n === 0} best={n === 0} title={f.title} sub={f.text} onPress={() => press(f)} />
      ))}
      <Btn title="Show me the evidence" onPress={() => nav.go({ name: "evidence" })} />
      <div className="d foot">Upkeep saves what you have now before it changes anything, and it never does this while a game is open.</div>
    </>
  );
};

// ---------------------------------------------------------------- 3. evidence

/** In pieces of eight lines, so that a controller can scroll through a long one. */
const Log: FC<{ lines: { time: string; text: string; color: string }[] }> = ({ lines }) => (
  <>
    {lines.map((_, from) => from % 8 === 0 && (
      <Spot key={from} className="log">
        {lines.slice(from, from + 8).map((l, n) => {
          const d = new Date(l.time);
          return (
            <div key={n}>
              <time>{d.toDateString() === new Date().toDateString() ? clock(l.time) : `${MONTHS[d.getMonth()].slice(0, 3)} ${d.getDate()}`}</time>
              <span style={{ color: l.color }}>{l.text}</span>
            </div>
          );
        })}
      </Spot>
    ))}
  </>
);

const Named: FC<{ name: string; word: string; color: string; first?: boolean; children: ReactNode }> = ({ name, word, color, first, children }) => (
  <Spot className="su" first={first}>
    <div className="h">
      <b>{name}</b>
      <span className="st" style={{ color }}>{word}</span>
    </div>
    {children}
  </Spot>
);

export const Evidence: Screen = ({ s }) => {
  const v = s.verdict;
  const said = [
    ...s.broken.flatMap((b) => b.events.slice(0, 3).map((e) => ({ time: e.time, text: `${b.name}: ${e.text}`, color: "#ffab9e" }))),
    ...(v?.suspects ?? []).filter((x) => x.since).map((x) => ({ time: x.since!, text: `${x.name} changed to ${plain(x.to)}`, color: "#f8d688" })),
  ].sort((a, b) => ms(a.time) - ms(b.time));
  return (
    <>
      <Top title="Evidence" />
      {v?.suspects.map((x, n) => (
        <Named key={x.key} name={x.name} word={x.word} first={n === 0} color={tint(x.bars > 3 ? "fail" : x.bars > 1 ? "warn" : "off")}>
          {x.to && <div className="ver">{x.from ? `${plain(x.from)} → ${plain(x.to)}` : plain(x.to)}</div>}
          <div className="d">{x.why}</div>
        </Named>
      ))}
      {v?.cleared.map((x, n) => (
        <Named key={x.name} name={x.name} word="Ruled out" first={n === 0 && !v.suspects.length} color={tint("ok")}>
          <div className="d">{x.why}</div>
        </Named>
      ))}
      {v && (
        <>
          <Sec title="What the logs say" />
          {said.length ? <Log lines={said} /> : <div className="d pad">Nothing. Some programs stop without a word.</div>}
          {v.prove && <Card title="What would prove it" stop>{v.prove}</Card>}
        </>
      )}
      {!v && s.checks.map((c, n) => (
        <Named key={c.id} name={c.name} first={n === 0} color={tint(c.state)}
          word={c.state === "ok" ? "Fine" : c.state === "fail" ? "Broken" : c.state === "warn" ? "Look" : "No answer"}>
          <div className="d">{c.text}</div>
        </Named>
      ))}
      {s.proof && (
        <Card title="Proven on this PC" stop>
          <div>{`${s.proof.name} ${plain(s.proof.bad)} was the cause. ${plain(s.proof.good)} works.`}</div>
          <div className="d">{day(s.proof.time)}</div>
        </Card>
      )}
      <Sec title="Last results" />
      <Log lines={s.log.map((l) => ({ ...l, color: l.state === "good" ? "#a3ecd0" : l.state === "bad" ? "#ffab9e" : "#d6f1e6" }))} />
    </>
  );
};

// ---------------------------------------------------------------- 4. equipment

// Which updates are switched on, and which lists are unfolded. Kept here, so that leaving the page doesn't forget it,
// and neither does a new look for updates: what you left out stays out until it went in or is no longer offered.
const picks = { on: {} as Record<string, boolean>, open: {} as Record<string, boolean> };

export const Equipment: Screen = ({ nav, s }) => {
  const [, again] = useState(0);
  const { open } = picks;
  const check = live.check;
  const all = offers(s);
  // What is on hold starts switched off, and so does what Settings says not to update by itself.
  for (const k in all) picks.on[k] ??= !all[k].held && nav.setup.switches[kind(k)];
  if (check) for (const k in picks.on) if (!(k in all)) delete picks.on[k];
  const chosen = Object.keys(all).filter((k) => picks.on[k]);
  const restarts = chosen.some((k) => k === "decky" || k.startsWith("plugin:"));
  const newer = barred(s);
  const checking = jobRunning("check") || live.asked > 0;
  const rows: Record<string, Row> = {};
  check?.plugins.forEach((r) => (rows[`plugin:${r.dir}`] = r));

  const flip = (which: Record<string, boolean>, key: string) => () => {
    which[key] = !which[key];
    again((n) => n + 1);
  };
  const offered = (o: Offer, tags: [string, string][] = [], onOpen?: () => void, note = o.note) => (
    <Gear key={o.key} name={o.name} version={o.from && o.to ? `${o.from} → ${o.to}` : o.to || "update ready"} tags={tags} note={note} onOpen={onOpen}
      picked={!!picks.on[o.key]} onPick={flip(picks.on, o.key)} />
  );

  const one = (e: Plugin) => {
    const row = rows[e.key], o = all[e.key], tags: [string, string][] = [];
    if (e.off) tags.push(["Off", "off"]);
    else if (e.state === "fail") tags.push(["Not working", "fail"]);
    else if (e.state === "warn") tags.push(["Printed an error", "warn"]);
    if (e.held) tags.push(["Kept on this version", "off"]);
    if (e.self) tags.push(["Updates itself", "off"]);
    if (e.fix) tags.push(["Has your changes", "ok"]);
    if (row?.status === "unchecked") tags.push(["Not checked", "off"]);
    if (!o && row?.status === "available" && row.locked) tags.push([`${plain(row.new)} is out`, "warn"]);
    const note = row && row.status !== "unchanged" && row.note !== "Usually updates itself" ? row.note : null;
    const page = () => nav.go({ name: "item", id: e.key });
    return o ? offered(o, tags, page, note) : <Gear key={e.key} name={e.name} version={plain(e.version)} tags={tags} note={note} onOpen={page} />;
  };

  const group = (title: string, list: Plugin[]) => {
    const special = (e: Plugin) => e.key in all || e.off || e.held || e.state === "fail" || e.state === "warn" || rows[e.key]?.status === "available";
    const top = list.filter(special), rest = list.filter((e) => !special(e));
    const unknown = rest.filter((e) => rows[e.key]?.status === "unchecked").length;
    const n = list.filter((e) => e.key in all).length;
    return (
      <>
        <Sec title={title} right={n ? many(n, "update") : ""} />
        {top.map(one)}
        {rest.length > 0 && (
          <Btn row right={open[title] ? "Hide" : "Show"} onPress={flip(open, title)}
            title={`${top.length ? `${rest.length} more` : many(rest.length, "plugin")}${!check ? "" : unknown ? `, ${unknown} not checked` : ", up to date"}`} />
        )}
        {open[title] && rest.map(one)}
      </>
    );
  };

  const self = check?.system.find((r) => r.name === APP_NAME);
  const system = check?.system.find((r) => r.name === s.os_name);
  const apps = Object.values(all).filter((o) => o.key.startsWith("flatpak:") || o.key === "runtimes");
  const others = apps.length + (all.system ? 1 : 0);
  return (
    <>
      <Top title="Equipment" />
      {Object.keys(all).length > 0 && !checking && (
        <Btn first main id="selected" title={`Update selected (${chosen.length})`} off={!chosen.length}
          sub={restarts ? "Makes a save point first" : chosen.length ? "Decky keeps running" : "Nothing is picked"}
          onPress={() => confirmUpdate(nav, s, chosen)} />
      )}
      <Btn first title={checking ? "Looking for updates..." : "Check for updates"} off={checking} onPress={() => ask("check")}
        sub={check ? `Last time: ${when(check.generated)}` : "Installs nothing"} />
      {check?.issues.map((i, n) => (
        <div key={n} className="d warn pad">{`${i.name}: ${i.reason ?? i.problem}`}</div>
      ))}

      <Sec title="Steam and Decky" />
      <Gear name="Steam" version={s.steam.version} onOpen={() => nav.go({ name: "steam" })}
        tags={s.steam.held ? [["Held back", "warn"]] : s.steam.waiting ? [["Update waiting", "warn"]] : []}
        note={s.steam.held ? "It can't update itself, so Decky keeps working." : s.steam.waiting ? "Goes in when Steam restarts." : null} />
      {all.decky ? (
        offered(all.decky, all.decky.held ? [["On hold", "warn"]] : [], () => nav.go({ name: "decky" }))
      ) : (
        <Gear name="Decky" version={plain(s.decky.version)} onOpen={() => nav.go({ name: "decky" })}
          tags={newer ? [[`${plain(newer.new)} is out`, "warn"]] : []} note={newer?.note} />
      )}

      {group("Decky store", s.equipment.filter((e) => e.source === "store" || e.source === "other"))}
      {group("GitHub", s.equipment.filter((e) => e.source === "github" || e.source === "upkeep"))}
      {self?.status === "available" && <div className="d warn pad">{self.note}</div>}

      <Sec title="System and apps" right={others ? many(others, "update") : ""} />
      {all.system ? (
        offered(all.system)
      ) : (
        <Gear name={s.os_name} version={plain(s.system.version)} note={system?.note} tags={system?.status === "staged" ? [["Restart to finish", "warn"]] : []} />
      )}
      {apps.map((o) => offered(o))}
      {!apps.length && check && <div className="d pad">Your apps are up to date</div>}

      <Btn title="Update everything now" sub="Without looking first. Skips what you keep on its version" onPress={() =>
        nav.go({
          name: "confirm", title: "Update everything?", words: ["update"],
          steps: ["Upkeep looks for updates and installs them all.", ...(s.happens.run ?? [])],
        })
      } />
    </>
  );
};

export const Item: Screen = ({ nav, s, page }) => {
  const e = s.equipment.find((x) => x.key === page.id);
  if (!e) return <Empty nav={nav} title="Equipment" text="That plugin isn't installed any more." />;
  const o = offers(s)[e.key];
  const kept = nav.setup.held.some((n) => n.toLowerCase() === e.name.toLowerCase());
  const facts = (
    <Card title="What you have" stop>
      <Fact name="Version">{plain(e.version)}</Fact>
      <Fact name="From">{e.source === "store" ? "Decky store" : e.source === "other" ? "Added by hand" : "GitHub"}</Fact>
      {e.since && <Fact name="Since">{day(e.since)}</Fact>}
      <Fact name="Last check">
        <span style={{ color: tint(e.state) }}>{e.text || "Not tested yet"}</span>
      </Fact>
    </Card>
  );
  if (e.source === "upkeep")
    return (
      <>
        <Top title={e.name} />
        {facts}
        <div className="d foot">This panel. Upkeep also looks for newer versions of itself, but installing one needs your password, so that part is yours.</div>
      </>
    );
  return (
    <>
      <Top title={e.name} />
      {facts}
      {o && <Btn first main title={`Update to ${o.to}`} sub={o.note} onPress={() => confirmUpdate(nav, s, [e.key])} />}
      {e.older.map((old, n) => (
        <Btn key={old.save} first={!o && n === 0} title={`Go back to ${plain(old.version)}`} sub={`Saved ${when(old.time)}.${old.good ? " It worked then." : ""}`}
          onPress={() =>
            nav.go({
              name: "confirm", title: `Go back to ${e.name} ${plain(old.version)}?`, steps: s.happens.load, words: ["load", old.save, e.key],
            })
          } />
      ))}
      {!e.older.length && <div className="d pad">No older copy yet. Upkeep keeps one before every update.</div>}
      {e.fix && (
        <Btn title="Put my changes back" sub="Runs your own script for this plugin" onPress={() =>
          nav.go({ name: "confirm", title: "Put your changes back?", steps: s.happens.fix, words: ["fix", e.key] })
        } />
      )}
      <Btn first={!o && !e.older.length} title={e.off ? "Turn it on" : "Turn it off"} sub={e.off ? null : "Its settings stay"} onPress={() =>
        nav.go({
          name: "confirm", title: `Turn ${e.name} ${e.off ? "on" : "off"}?`, steps: s.happens[e.off ? "on" : "off"], words: [e.off ? "on" : "off", e.key],
        })
      } />
      {!e.off && (
        <Btn title="It isn't working" sub="Upkeep looks for the cause" onPress={() => {
          // Along with what was told before, as far as the "Not working?" page still shows it: a plugin that is
          // off or gone by now is not sent again.
          const others = [...tellable(s).map((x) => x.key), "other"];
          ask("report", e.key, ...s.reported.filter((k) => k !== e.key && others.includes(k)));
          nav.home();
        }} />
      )}
      <Toggle title="Keep this version" on={kept} sub={e.self ? "It also updates itself. Upkeep can't stop that." : "Upkeep leaves it alone when it updates the rest"}
        onPress={() => nav.save(setHeld(e.name, !kept).then((setup) => (ask("scan"), setup)))} />
    </>
  );
};

export const SteamPage: Screen = ({ nav, s }) => {
  const st = s.steam;
  const older = st.copies
    .filter((v) => v !== st.version)
    .map((v) => ({ v, save: s.saves.find((x) => x.items.some((i) => i.key === "steam" && i.version === v)) }))
    .filter((x): x is { v: string; save: Save } => !!x.save);
  return (
    <>
      <Top title="Steam" />
      <Card title="What you have" stop>
        <Fact name="Version">{st.version}</Fact>
        {st.since && <Fact name="Since">{day(st.since)}</Fact>}
        <Fact name="Updates">{st.held ? `Held back${st.held_days ? ` for ${many(st.held_days, "day")}` : ""}` : "Steam updates itself"}</Fact>
        {st.waiting && !st.held && <Fact name="Waiting">{`${st.waiting}, at the next start`}</Fact>}
        <Fact name="Saved copies">{st.copies.length ? st.copies.join(", ") : "None yet"}</Fact>
      </Card>
      {st.held ? (
        <Btn first title="Let Steam update again" sub={st.ours ? "Decky may need an update right after" : "This was set by hand, so the steps are under Do it yourself"}
          onPress={() => (st.ours ? confirmHold(nav, false) : nav.go({ name: "manual", id: "hold" }))} />
      ) : (
        <Btn first title="Keep this version" sub="Stops Steam from updating itself" onPress={() => confirmHold(nav, true)} />
      )}
      {older.map((x) => (
        <Btn key={x.v} title={`Go back to Steam ${x.v}`} sub={`Saved ${when(x.save.time)}`}
          onPress={() => nav.go(st.auto ? { name: "save", id: x.save.id } : { name: "manual", id: "steam" })} />
      ))}
      <Btn title="Do it yourself" sub="The steps for this PC" onPress={() => nav.go({ name: "manual", id: "steam" })} />
    </>
  );
};

export const DeckyPage: Screen = ({ nav, s }) => {
  const o = offers(s).decky;
  const newer = barred(s);
  return (
    <>
      <Top title="Decky" />
      <Card title="What you have" stop>
        <Fact name="Version">{plain(s.decky.version)}</Fact>
        {s.decky.since && <Fact name="Since">{day(s.decky.since)}</Fact>}
        {s.decky.skip && <Fact name="Skipping">{plain(s.decky.skip)}</Fact>}
        {newer && <Fact name="Newer">{`${plain(newer.new)} is out`}</Fact>}
      </Card>
      {newer?.note && <div className="d warn pad">{`${newer.note}, so Upkeep leaves it out.`}</div>}
      {o && <Btn first={!o.held} main={!o.held} title={`Update to ${o.to}`} sub={o.note} onPress={() => confirmUpdate(nav, s, ["decky"])} />}
      <Btn first={!o || o.held} title="Restart Decky" sub="Helps when a plugin acts up" onPress={() =>
        nav.go({ name: "confirm", title: "Restart Decky?", steps: s.happens.restart, words: ["restart"] })
      } />
      <Btn title="Go back one version" sub="If a Decky update broke something" onPress={() => nav.go({ name: "rollback" })} />
      <Btn title="Put a fresh copy in" sub="The same version, if its files are damaged" onPress={() =>
        nav.go({ name: "confirm", title: "Put a fresh copy in?", steps: s.happens.repair, words: ["repair"] })
      } />
    </>
  );
};

export const Rollback: Screen = ({ nav, s }) => {
  const [info, setInfo] = useState<RollbackInfo | null | undefined>(undefined); // undefined: still looking
  useEffect(() => {
    rollbackInfo().then(setInfo, (e) => (failed(e), setInfo(null)));
  }, []);
  const to = info?.target;
  if (info === undefined)
    return (
      <>
        <Top title="Go back one Decky" />
        <div className="say">Looking for an earlier version...</div>
      </>
    );
  if (!to) return <Empty nav={nav} title="Go back one Decky" text={info ? "There is no earlier Decky to go back to." : "Upkeep couldn't find out. Try again later."} />;
  const crash = info?.fits === "crash";
  return (
    <>
      <Top title="Go back one Decky" />
      <Card title="Goes back to" stop>
        <div className="v">{`${plain(info?.current)} → ${plain(to.version)}`}</div>
        <div className="d">{to.source === "download" ? "From Decky's own page. There is no saved copy." : "From a copy that Upkeep saved."}</div>
        {crash && <div className="bad">It doesn't start on the Steam you have. Go back to a save point with both instead.</div>}
      </Card>
      <Steps steps={s.happens.rollback ?? []} />
      <Btn first main off={crash} title={`Go back to ${plain(to.version)}`} onPress={() => {
        ask("rollback");
        nav.home();
      }} />
    </>
  );
};

// ---------------------------------------------------------------- 5. save points

export const Saves: Screen = ({ nav, s }) => {
  const saving = jobRunning("save") || live.asked > 0;
  return (
    <>
      <Top title="Save points" />
      <div className="d">Made whenever everything works, and before anything changes. Pick one to go back.</div>
      {s.saves.map((x, n) => (
        <Btn key={x.id} id={x.id} row first={n === 0} title={day(x.time)} right={x.good ? "Worked" : ""} onPress={() => nav.go({ name: "save", id: x.id })}
          sub={`${x.why}. ${x.changes ? many(x.changes, "difference") : "Same as now"}`} />
      ))}
      {!s.saves.length && <div className="say">None yet. The first one comes when everything works.</div>}
      <Btn title={saving ? "Saving..." : "Make one now"} off={saving} first={!s.saves.length} onPress={() => ask("save")} />
    </>
  );
};

export const SavePage: Screen = ({ nav, s, page }) => {
  const save = s.saves.find((x) => x.id === page.id);
  const panel = s.equipment.find((e) => e.source === "upkeep")?.key;
  const diff = (save?.items ?? []).filter((i) => !i.same && i.key !== panel);
  const can = (i: SavedItem) => i.have && (i.key !== "steam" || s.steam.auto);
  const [on, setOn] = useState<Record<string, boolean>>(() => Object.fromEntries(diff.map((i) => [i.key, can(i) && !i.gone])));
  if (!save) return <Empty nav={nav} title="Save point" text="That save point is gone. Upkeep only keeps the newest ones." />;
  // Steam and Decky only fit in pairs, so they go back together.
  const pair = diff.filter((i) => ["steam", "decky"].includes(i.key) && can(i));
  const together = pair.length === 2;
  const keys = diff.filter((i) => on[i.key]).map((i) => i.key);
  const now = (key: string) => (key === "steam" ? s.steam.version : key === "decky" ? s.decky.version : s.equipment.find((e) => e.key === key)?.version);
  const line = (i: SavedItem) => {
    const flip = () => setOn({ ...on, ...Object.fromEntries((together && pair.includes(i) ? pair : [i]).map((x) => [x.key, !on[i.key]])) });
    return (
      <Gear key={i.key} name={i.name} picked={on[i.key]} onPick={can(i) ? flip : undefined} onOpen={can(i) ? flip : undefined}
        version={i.gone ? `${plain(i.version)}, removed since` : now(i.key) === i.version ? `${plain(i.version)}, the saved copy` : `${plain(now(i.key))} → ${plain(i.version)}`}
        note={!i.have ? "There is no copy of this one" : can(i) ? null : "Upkeep can only do this one in Bazzite's Game Mode. The steps are under Do it yourself."} />
    );
  };
  const same = save.items.length - diff.length;
  return (
    <>
      <Top title="Save point" />
      <div className="say">{day(save.time)}</div>
      <div className="d">{[save.why, ...save.notes.slice(0, 1)].join(". ")}</div>
      {!diff.length && <div className="line pad">Everything in it is the way it is now, so there is nothing to go back to.</div>}
      {diff.length > 0 && (
        <Btn first main off={!keys.length} title={`Go back (${keys.length})`} sub="Saves what you have now first, so you can undo it" onPress={() =>
          nav.go({
            name: "confirm", title: `Go back to ${when(save.time)}?`, steps: s.happens[on.steam ? "steam" : "load"], words: ["load", save.id, ...keys],
          })
        } />
      )}
      {diff.length > 0 && <Sec title="Choose what goes back" />}
      {together && (
        <div className="pair">
          <div className="k warn">These two move together</div>
          {pair.map(line)}
        </div>
      )}
      {diff.filter((i) => !together || !pair.includes(i)).map(line)}
      {same > 0 && <div className="d pad">{`${same} ${same === 1 ? "part is" : "parts are"} the same as now`}</div>}
    </>
  );
};

// ---------------------------------------------------------------- 6. do it yourself

export const Manual: Screen = ({ nav, s, page }) => {
  const m = s.manual.find((x) => x.id === page.id);
  if (!m)
    return (
      <>
        <Top title="Do it yourself" />
        <div className="d">{`What Upkeep can't undo by itself, with the steps for ${s.os_name}.`}</div>
        {s.manual.map((x, n) => (
          <Btn key={x.id} row first={n === 0} title={x.title} onPress={() => nav.go({ name: "manual", id: x.id })} />
        ))}
      </>
    );
  return (
    <>
      <Top title="Do it yourself" />
      <Card title="What went wrong" stop first>
        <div className="v">{m.title}</div>
        <div className="d">{m.wrong}</div>
      </Card>
      <Card title="Can Upkeep undo it?" stop>{m.why}</Card>
      {m.steps.length > 0 && <Sec title="What you can do" />}
      {m.steps.map((step, n) => (
        <Steps key={n} from={n + 1} steps={[step.text]} cmd={step.cmd} />
      ))}
      <div className="d foot">{m.tested}</div>
    </>
  );
};

// ---------------------------------------------------------------- something else not working

export const Broken: Screen = ({ nav, s }) => {
  const [on, setOn] = useState<Record<string, boolean>>(() => Object.fromEntries(s.reported.map((k) => [k, true])));
  // Only what is on this page is sent. What was told earlier may be off or gone by now.
  const shown = tellable(s);
  const keys = [...shown.map((e) => e.key), "other"].filter((k) => on[k]);
  const flip = (k: string) => () => setOn({ ...on, [k]: !on[k] });
  const send = (...words: string[]) => () => {
    ask(...words);
    nav.home();
  };
  return (
    <>
      <Top title="Not working?" />
      <div className="d">Some plugins break without leaving an error. Turn on the ones that look broken to you.</div>
      {shown.map((e, n) => (
        <Toggle key={e.key} first={n === 0} title={e.name} on={!!on[e.key]} onPress={flip(e.key)} />
      ))}
      <Toggle title="Something else" sub="Outside Decky" on={!!on.other} onPress={flip("other")} />
      <Btn main off={!keys.length} title="Look for the cause" onPress={send("report", ...keys)} />
      {s.reported.length > 0 && <Btn title="Everything works again" onPress={send("good")} />}
    </>
  );
};

// ---------------------------------------------------------------- asking first, picking, and working

export const Confirm: Screen = ({ nav, page }) => (
  <>
    <Top title="Ready?" />
    <div className="say">{page.title}</div>
    {page.warn && (
      <div className="card alarm">
        <div className="k bad">Careful</div>
        {page.warn}
      </div>
    )}
    <Steps steps={page.steps ?? []} />
    <Btn first={!page.warn} main={!page.warn} title="Go ahead" onPress={() => {
      ask(...(page.words ?? []));
      nav.home();
    }} />
    <Btn first={!!page.warn} title="Not now" onPress={nav.back} />
  </>
);

export const Pick: Screen = ({ nav, page }) => (
  <>
    <Top title={page.title ?? "Pick one"} />
    {page.options?.map((o) => (
      <Btn key={o.value} row first={o.value === page.now} title={o.label} right={o.value === page.now ? "Now" : ""} onPress={() => {
        page.pick?.(o.value);
        nav.back();
      }} />
    ))}
  </>
);

const DOING: Record<string, [string, string]> = {
  done: ["Done", "ok"], error: ["Failed", "fail"], skipped: ["Skipped", "off"], waiting: ["Waiting", "off"], working: ["Working", "evasion"],
};

/** Draws the calling component again every second. */
function useSeconds() {
  const [, again] = useState(0);
  useEffect(() => {
    const t = setInterval(() => again((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
}

export const Working: FC<{ p: Progress | null; s: Status | null }> = ({ p, s }) => {
  useSeconds();
  const left = Math.ceil((ms(s?.watch?.until) - Date.now()) / 1000);
  const secs = Math.max(0, Math.floor((Date.now() - (p ? ms(p.started) : live.asked)) / 1000));
  const watching = !!p && left > 0;
  return (
    <>
      <Top title={TAGLINE} right="" />
      {watching ? (
        <Banner phase="evasion" small="seconds" right={String(left)} />
      ) : (
        <Banner phase="evasion" word={p?.kind === "update" ? "UPDATING" : "WORKING"} right={`${Math.floor(secs / 60)}:${two(secs % 60)}`} />
      )}
      <div className="say">{watching ? `${s?.watch?.text}.` : p ? "Don't turn the PC off." : "Starting..."}</div>
      <div className="line">{watching ? "Watching for new crashes." : "Decky may restart on the way. This menu closes then, but the work goes on."}</div>
      {watching && s && <Radar s={s} />}
      {p?.items.map((i, n) => {
        const [word, color] = DOING[i.state] ?? ["", "off"];
        const busy = i.state === "working";
        return (
          <Spot key={i.key} className="work" first={n === 0} style={{ color: tint(color) }}>
            <i className={busy ? "blink" : ["done", "error"].includes(i.state) ? "full" : ""} />
            <span className="name">{i.name}</span>
            <span>{busy && i.percent != null ? `${i.percent}%` : word}</span>
            {busy && (
              <div className="track">
                <div className={i.percent == null ? "slide" : ""} style={i.percent == null ? undefined : { width: `${i.percent}%` }} />
              </div>
            )}
            {i.detail && <div className="d">{i.detail}</div>}
          </Spot>
        );
      })}
    </>
  );
};
