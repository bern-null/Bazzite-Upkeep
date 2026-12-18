// Settings, the first start, and the last report.
import { FC, useEffect, useState } from "react";
import { Distro, Issue, Row, Schedule, Switch, failed, getSchedule, live, setDistro, setPlain, setSchedule, setSwitch, tell } from "./api";
import { Btn, Card, Sec, Spot, Toggle, tint } from "./look";
import { APP_NAME, TAGLINE } from "./name";
import { AddRescue, Choice, Empty, Nav, SYSTEM, Screen, Top, clock, day, many, plain, two, when } from "./screens";

// ---------------------------------------------------------------- settings

const FREQUENCIES: Choice[] = [
  { value: "daily", label: "Every day" }, { value: "every_other_day", label: "Every other day" }, { value: "weekly", label: "Every week" },
  { value: "manual", label: "Only when I say so" },
];
const DAYS: Choice[] = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d) => ({ value: d.slice(0, 3), label: d }));
const HOURS: Choice[] = Array.from({ length: 24 }, (_, h) => ({ value: h, label: `${two(h)}:00 (${h % 12 || 12} ${h < 12 ? "AM" : "PM"})` }));
const MINUTES: Choice[] = [0, 15, 30, 45].map((m) => ({ value: m, label: m ? `${m} past` : "On the hour" }));
const WHAT: [Switch, string][] = [["UPDATE_DECKY", "Decky"], ["UPDATE_PLUGINS", "Decky plugins"], ["UPDATE_FLATPAKS", "Apps"], ["UPDATE_SYSTEM", "System"]];

// Saving takes a second, and the screen is drawn anew after picking something: it waits for this then.
let saving: Promise<Schedule> | null = null;

export const Settings: Screen = ({ nav, s }) => {
  const { setup } = nav;
  const [plan, setPlan] = useState<Schedule | null | undefined>(undefined); // undefined: not known yet
  useEffect(() => {
    (saving ?? getSchedule()).then(setPlan, (e) => (failed(e), setPlan(null)));
  }, []);
  const choose = (title: string, options: Choice[], key: "frequency" | "weekday" | "hour" | "minute", first = false) => (
    <Btn row first={first} title={title} right={options.find((o) => o.value === plan![key])?.label ?? String(plan![key])} onPress={() =>
      nav.go({
        name: "pick", title, options, now: plan![key],
        pick: (value) => {
          const x = { ...plan!, [key]: value };
          saving = setSchedule(x.frequency, x.hour, x.minute, x.weekday);
          saving.catch((e) => (failed(e), tell({ ok: false, message: "The schedule couldn't be saved." }))).then(() => (saving = null));
        },
      })
    } />
  );
  const flip = (k: Switch) => () => nav.save(setSwitch(k, !setup.switches[k]));
  if (plan === undefined) return <Top title="Settings" />;
  return (
    <>
      <Top title="Settings" />
      <Sec title="Update by itself" />
      {plan && (
        <>
          {choose("How often", FREQUENCIES, "frequency", true)}
          {plan.frequency === "weekly" && choose("Day", DAYS, "weekday")}
          {plan.frequency !== "manual" && choose("Hour", HOURS, "hour")}
          {plan.frequency !== "manual" && choose("Minute", MINUTES, "minute")}
          <div className="d pad">
            {plan.frequency === "manual"
              ? "Upkeep only updates when you press a button. It still watches for trouble."
              : `Next time: ${plan.next_run ? when(plan.next_run) : "not planned yet"}. It waits while a game is open.`}
          </div>
        </>
      )}
      {WHAT.map(([k, name]) => (
        <Toggle key={k} title={name} on={setup.switches[k]} onPress={flip(k)} />
      ))}
      <Toggle title="Sleep again afterwards" sub="If the PC woke up just to update" on={setup.switches.SLEEP_AFTER_WAKE} onPress={flip("SLEEP_AFTER_WAKE")} />

      <Sec title="Rescue screen" />
      <div className="d pad">A full screen version that works without Decky. Upkeep opens it when Decky is down.</div>
      {s.rescue ? (
        <Toggle title="Open it by itself" on={setup.switches.RESCUE_SCREEN} onPress={flip("RESCUE_SCREEN")} />
      ) : setup.rescue ? (
        <AddRescue path={setup.rescue} />
      ) : (
        <div className="d warn pad">It isn't installed. Run install.sh again in Desktop Mode.</div>
      )}

      <Sec title="This panel" />
      <Toggle title="Plain look" sub="No moving parts and no scan lines" on={setup.plain} onPress={() => nav.save(setPlain(!setup.plain))} />
      <Btn row title="Which system" right={SYSTEM[setup.distro]} onPress={() => nav.go({ name: "setup" })} />
      <Btn row title="Last report" right={live.report ? day(live.report.generated) : "None yet"} onPress={() => nav.go({ name: "report" })} />
      <div className="d pad">{`${APP_NAME} ${s.version}`}</div>
    </>
  );
};

// ---------------------------------------------------------------- first start, and changing the system

/** `wrong`: another system than the one this PC looks like was picked, which is asked about first. That is a page
 *  of its own, so the cursor starts on its safe answer and B goes back to the choice. */
export const SetupPage: FC<{ nav: Nav; changing: boolean; wrong?: Distro }> = ({ nav, changing, wrong }) => {
  const { setup } = nav;
  const use = (d: Distro) => () => {
    nav.save(setDistro(d));
    nav.home();
  };
  if (wrong && setup.detected)
    return (
      <>
        <Top title="Are you sure?" />
        <div className="say">{`This PC looks like ${SYSTEM[setup.detected]}.`}</div>
        <div className="line">{`With ${SYSTEM[wrong]} picked, system updates use the wrong commands and fail.`}</div>
        <Btn first main title={`Use ${SYSTEM[setup.detected]}`} onPress={use(setup.detected)} />
        <Btn title={`Use ${SYSTEM[wrong]} anyway`} onPress={use(wrong)} />
      </>
    );
  return (
    <>
      <Top title={changing ? "System" : TAGLINE} right={changing ? undefined : ""} />
      {!changing && (
        <>
          <div className="say">{`Welcome to ${APP_NAME}.`}</div>
          <div className="line">It keeps Steam, Decky and your plugins up to date. When something breaks, it finds out what did it and puts it back.</div>
        </>
      )}
      <Card title="Which system is this?">{setup.detected ? `It looks like ${SYSTEM[setup.detected]}.` : "Upkeep couldn't tell. Pick the one you installed."}</Card>
      {(["bazzite", "steamos"] as Distro[]).map((d) => (
        <Btn key={d} title={SYSTEM[d]} first={d === (setup.detected ?? "bazzite")} main={d === setup.detected}
          right={changing && setup.distro === d ? "Now" : setup.detected === d ? "Found" : ""}
          onPress={setup.detected && setup.detected !== d ? () => nav.go({ name: "setup", id: d }) : use(d)} />
      ))}
      <div className="d foot">Made for Bazzite. It is built to work on SteamOS too, but nobody has tested it there yet.</div>
      {!setup.installed && <Missing />}
    </>
  );
};

export const Missing: FC = () => (
  <div className="card">
    <div className="k warn">One part is missing</div>
    The upkeep script isn't installed. In Desktop Mode, run install.sh from the bazzite-upkeep folder.
  </div>
);

// ---------------------------------------------------------------- the last report

function change(r: Row): [text: string, color: string] {
  const a = r.old ? plain(r.old) : "", b = r.new ? plain(r.new) : "";
  switch (r.status) {
    case "unchanged": return [a ? `${a}, no change` : "No change", "off"];
    case "unchecked": return [a ? `${a}, not checked` : "Not checked", "off"];
    case "rolled_back": return [`Went back to ${a}`, "warn"];
    case "available": return [`${b || "An update"} is out`, "warn"];
    case "staged": return [`${b || "New version"}, after a restart`, "warn"];
    case "error": return [a || "Failed", "fail"];
  }
  return [a && b ? `${a} → ${b}` : "Updated", "ok"];
}

const Problem: FC<{ i: Issue; first: boolean }> = ({ i, first }) => {
  const [open, setOpen] = useState(false);
  const lines = (i.log ?? "").split("\n");
  return (
    <>
      <Spot className="su" first={first}>
        <b>{i.name}</b>
        <div className="bad">{i.problem}</div>
        {[i.reason, i.action && `${i.action} ${i.action_detail ?? ""}`, i.hint].map((t, n) => t && <div key={n} className="d">{t}</div>)}
      </Spot>
      {i.log && <Btn row title={open ? "Hide the log" : "Show the log"} onPress={() => setOpen(!open)} />}
      {/* In pieces, so a controller can scroll through a long one */}
      {open && lines.map((_, n) => n % 8 === 0 && <Spot key={n} className="log"><pre>{lines.slice(n, n + 8).join("\n")}</pre></Spot>)}
    </>
  );
};

const Rows: FC<{ title: string; rows: Row[]; none: string }> = ({ title, rows, none }) => {
  const [all, setAll] = useState(false);
  // What changed comes first. The rest unfolds below its button, and the button stays where it is: one that went
  // away when it was pressed would take the controller's cursor with it.
  const top = rows.filter((r) => r.status !== "unchanged").slice(0, 6);
  const rest = rows.filter((r) => !top.includes(r));
  const one = (r: Row, n: number) => {
    const [text, color] = change(r);
    return (
      <Spot key={n} className="su">
        <div className="h">
          <b>{r.name}</b>
          <span className="how" style={{ color: tint(color) }}>{text}</span>
        </div>
        {r.note && <div className="d">{r.note}</div>}
      </Spot>
    );
  };
  return (
    <>
      <Sec title={title} />
      {top.map(one)}
      {rest.length > 0 && (
        <Btn row title={rest.some((r) => r.status !== "unchanged") ? `${rest.length} more` : `${rest.length} without changes`}
          right={all ? "Hide" : "Show"} onPress={() => setAll(!all)} />
      )}
      {all && rest.map(one)}
      {!rows.length && <div className="d pad">{none}</div>}
    </>
  );
};

export const ReportPage: Screen = ({ nav }) => {
  const r = live.report;
  if (!r) return <Empty nav={nav} title="Report" text="No report yet. There is one after the first update." />;
  return (
    <>
      <Top title="Report" />
      <div className="say">
        {r.issues.length ? `${many(r.issues.length, "thing")} to look at` : r.partial ? "The updates you picked are in and working" : "Everything is updated and working"}
      </div>
      <div className="d">{day(r.generated)}</div>
      {r.issues.map((i, n) => <Problem key={n} i={i} first={n === 0} />)}
      <Rows title="System and Decky" rows={r.system} none="Nothing" />
      <Rows title="Plugins" rows={r.plugins} none="No plugins installed" />
      <Rows title="Apps" rows={r.flatpaks} none="No app updates" />
      {r.runtimes_updated > 0 && <div className="d pad">{`And ${many(r.runtimes_updated, "shared part")} that apps run on`}</div>}
      {r.health.length > 0 && <Sec title="Checked afterwards" right={r.health_checked ? clock(r.health_checked) : ""} />}
      {r.health.map((h, n) => (
        <Spot key={n} className="su" style={{ color: tint(h.state ?? (h.ok ? "ok" : "warn")) }}>{h.text}</Spot>
      ))}
    </>
  );
};
