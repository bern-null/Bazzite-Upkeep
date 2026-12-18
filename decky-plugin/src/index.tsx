import { Navigation, QuickAccessTab, staticClasses } from "@decky/ui";
import { definePlugin, toaster } from "@decky/api";
import { FC, useEffect, useState } from "react";
import { Distro, News, Setup, begin, bigJob, end, failed, getSetup, hello, jobRunning, live, markSeen, ms, panelOpen, starting, tell, useLive, wasSeen } from "./api";
import { Note, Skin, pressed } from "./look";
import { APP_NAME, TAGLINE } from "./name";
import {
  Broken, Call, Confirm, DeckyPage, Equipment, Evidence, Item, Manual, Nav, Page, Pick, Rollback, SavePage, Saves, Screen, Situation, SteamPage, Top, Working,
} from "./screens";
import { Missing, ReportPage, Settings, SetupPage } from "./settings";

const SCREENS: Record<string, Screen> = {
  main: Situation, call: Call, evidence: Evidence, equipment: Equipment, item: Item, steam: SteamPage, decky: DeckyPage, rollback: Rollback,
  saves: Saves, save: SavePage, manual: Manual, broken: Broken, confirm: Confirm, pick: Pick, settings: Settings, report: ReportPage,
};
const MAIN: Page = { name: "main" };

// Where you were, so that closing the menu for a moment doesn't lose your place.
const place = { pages: [MAIN], left: 0 };

const Content: FC = () => {
  const { status, notice, loaded } = useLive();
  const [setup, setSetup] = useState<Setup | null>(null);
  const [lost, setLost] = useState(false);
  const [pages, setPages] = useState<Page[]>(() => (Date.now() - place.left < 60000 ? place.pages : [MAIN]));
  const page = pages[pages.length - 1];
  const job = bigJob();
  // Another text for every other page, the first start among them: a page that is new puts the cursor on its main button.
  const where = `${pages.length} ${page.name} ${page.id ?? ""}`;
  const screen = setup && !setup.done ? `first ${where}` : job || starting() ? "working" : where;

  useEffect(() => {
    // Right after Decky restarted, the background part may need a moment before it answers.
    let tries = 0, gone = false, again: ReturnType<typeof setTimeout>;
    const get = () =>
      getSetup().then(
        (got) => gone || setSetup(got),
        (e) => (failed(e), gone || (++tries < 5 ? (again = setTimeout(get, 2000)) : setLost(true))),
      );
    get();
    return () => void ((gone = true), clearTimeout(again));
  }, []);
  useEffect(() => {
    place.pages = pages;
    return () => void (place.left = Date.now());
  }, [pages]);

  const turn = (next: (all: Page[]) => Page[]) => {
    tell(null);
    setPages(next);
  };
  const nav: Nav = {
    go: (p) => turn((all) => [...all.slice(0, -1), { ...all[all.length - 1], from: pressed.id }, p]),
    back: () => turn((all) => (all.length > 1 ? all.slice(0, -1) : all)),
    home: () => turn(() => [MAIN]),
    setup: setup!,
    save: (change) => void change.then(setSetup, (e) => (failed(e), tell({ ok: false, message: "That couldn't be saved." }))),
  };

  const Now = SCREENS[page.name] ?? Situation;
  let inside;
  if (lost) inside = <div className="say">This panel's background part doesn't answer. Restart the PC. If that doesn't help, run install.sh again in Desktop Mode.</div>;
  else if (!setup || !loaded) inside = <div className="say">One moment...</div>;
  else if (!setup.done || page.name === "setup") inside = <SetupPage nav={nav} changing={setup.done} wrong={page.name === "setup" ? (page.id as Distro | undefined) : undefined} />;
  else if (screen === "working") inside = <Working p={job} s={status} />;
  else if (!setup.installed)
    inside = (
      <>
        <Top title={TAGLINE} right="" />
        <Missing />
      </>
    );
  else if (!status)
    inside = (
      <>
        <div className="say">Nothing to show yet.</div>
        <div className="line">Upkeep takes its first look about two minutes after Steam starts.</div>
      </>
    );
  else inside = <Now nav={nav} s={status} page={page} />;

  return (
    <Skin plain={!!setup?.plain} screen={screen} back={page.from} onBack={pages.length > 1 && screen !== "working" ? nav.back : undefined}>
      {inside}
      {notice && (
        <div className="last">
          <Note ok={notice.ok} text={notice.message} />
        </div>
      )}
    </Skin>
  );
};

/** Say it in the panel if it is open, otherwise with a message on the screen. */
function say(ok: boolean, message: string) {
  if (panelOpen()) return tell({ ok, message });
  toaster.toast({ title: APP_NAME, body: message, onClick: () => Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky) });
}

/** Something new was written: tell it once, also when it happened while Decky was restarting. */
async function news({ action, status }: News) {
  try {
    if (action && Date.now() - ms(action.time) < 15 * 60000 && !(await wasSeen("action", action.time))) {
      await markSeen("action", action.time);
      if (action.action !== "scan" || !action.ok) say(action.ok, action.message);
      if (action.action === "update" && live.report) await markSeen("report", live.report.generated);
    }
    const trouble = status?.phase === "alert" ? `${status.verdict?.first} ${status.headline}` : null;
    if (trouble && !(await wasSeen("trouble", trouble))) {
      await markSeen("trouble", trouble);
      if (!panelOpen()) say(false, `${status!.headline}. Open me to fix it.`);
    }
    // One update tells its story once. While it is still working its report waits, and when it is done its own
    // result has said it (see above). What is left is the update that ran by itself, at night.
    const report = jobRunning("update") ? null : live.report;
    const issues = report?.issues.filter((i) => i.phase !== "health") ?? [];
    if (issues.length && !(await wasSeen("report", report!.generated))) {
      await markSeen("report", report!.generated);
      say(false, issues.length === 1 ? `${issues[0].name}: ${issues[0].problem}` : `${issues.length} things in the last update need a look.`);
    }
  } catch (e) {
    failed(e);
  }
}

const Icon: FC = () => (
  <svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" strokeWidth="2">
    <circle cx="12" cy="12" r="10" />
    <circle cx="12" cy="12" r="5" />
    <path d="M12,12L19,5" />
    <circle cx="7.5" cy="9" r="1.2" fill="currentColor" stroke="none" />
  </svg>
);

export default definePlugin(() => {
  // That this runs proves that Decky's menu works in this Steam, so the upkeep script is told now and then.
  const beat = () => void hello().catch(failed);
  beat();
  const heart = setInterval(beat, 5 * 60000);
  // One at a time: two that overlap could both find the same thing not yet said, and say it twice.
  let line: Promise<void> = Promise.resolve();
  begin((files) => void (line = line.then(() => news(files))));
  return {
    name: APP_NAME,
    titleView: (
      <div className={staticClasses.Title} style={{ fontSize: 16, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
        {APP_NAME}
      </div>
    ),
    content: <Content />,
    icon: <Icon />,
    onDismount() {
      clearInterval(heart);
      end();
    },
  };
});
