const manifest = {"name":"Bernal's Upkeep Launcher"};
const API_VERSION = 3;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
}
catch {
    api = internalAPIConnection.connect(1, manifest.name);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
if (api._version != API_VERSION) {
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version ${api._version}. Some features may not work.`);
}
const callable = api.callable;
const toaster = api.toaster;
const definePlugin = (fn) => {
    return (...args) => {
        return fn(...args);
    };
};

const APP_NAME = "Bernal's Upkeep Launcher";
const TAGLINE = "Tactical Upkeep Action";

const poll = callable("poll");
const start = callable("start");
const hello = callable("hello");
const rollbackInfo = callable("rollback_info");
const wasSeen = callable("was_seen");
const markSeen = callable("mark_seen");
const getSetup = callable("get_setup");
const setDistro = callable("set_distro");
const setSwitch = callable("set_switch");
const setPlain = callable("set_plain");
const setHeld = callable("set_held");
const rescueArt = callable("rescue_art");
const getSchedule = callable("get_schedule");
const setSchedule = callable("set_schedule");
const failed = (e) => console.error("Upkeep", e);
const ms = (iso) => (iso ? new Date(iso).getTime() : 0);
const live = {
    status: null, progress: null, action: null, check: null, report: null,
    busy: false,
    loaded: false,
    asked: 0,
    what: "",
    notice: null,
};
const watchers = new Set();
const changed = () => watchers.forEach((f) => f());
const panelOpen = () => watchers.size > 0;
function useLive() {
    const [, again] = SP_REACT.useState(0);
    SP_REACT.useEffect(() => {
        const f = () => again((n) => n + 1);
        watchers.add(f);
        look();
        return () => void watchers.delete(f);
    }, []);
    return live;
}
let stamps = {};
let timer;
let looking = false;
let stopped = true;
let worked = 0;
let onNews = () => { };
const watching = () => ms(live.status?.watch?.until) > Date.now();
function pace() {
    const going = live.busy || live.asked > 0 || watching();
    return panelOpen() ? (going ? 1000 : 3000) : going ? 5000 : 60000;
}
async function look() {
    if (looking || stopped)
        return;
    looking = true;
    clearTimeout(timer);
    try {
        const { stamps: now, busy, ...files } = await poll(stamps);
        const first = !live.loaded;
        const news = Object.keys(files).length > 0;
        stamps = now;
        Object.assign(live, files);
        const begun = Math.max(ms(files.progress?.started), ms(files.action?.time));
        if (live.asked && begun > live.asked - 2000)
            live.asked = 0;
        if (busy)
            worked = Date.now();
        if (live.asked && Date.now() > Math.max(live.asked, worked) + 45000) {
            live.asked = 0;
            tell({ ok: false, message: "Nothing happened. Try again, or restart the PC." });
        }
        if (news || first || busy !== live.busy) {
            live.busy = busy;
            live.loaded = true;
            onNews(files);
            changed();
        }
    }
    catch (e) {
        failed(e);
    }
    looking = false;
    if (!stopped)
        timer = setTimeout(look, pace());
}
function begin(news) {
    onNews = news;
    stopped = false;
    look();
}
function end() {
    stopped = true;
    clearTimeout(timer);
}
function tell(notice) {
    live.notice = notice;
    changed();
}
async function ask(...words) {
    live.asked = Date.now();
    live.what = words[0];
    tell(null);
    let a;
    try {
        a = await start(words);
    }
    catch (e) {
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
const SMALL = ["scan", "boot", "check", "report", "hold", "release", "save", "good"];
function bigJob() {
    const p = live.progress;
    return live.busy && p?.running && !SMALL.includes(p.kind) ? p : null;
}
const starting = () => live.asked > 0 && !SMALL.includes(live.what);
const jobRunning = (kind) => !!(live.busy && live.progress?.running && live.progress.kind === kind);
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const SHORTCUT = 1073741824;
async function addRescue(path) {
    const { appStore, SteamClient } = window;
    const apps = SteamClient.Apps;
    const folder = path.slice(0, path.lastIndexOf("/"));
    const old = appStore?.allApps?.find((a) => a.app_type === SHORTCUT && a.display_name === APP_NAME);
    const id = old?.appid ?? (await apps.AddShortcut(APP_NAME, path, folder, ""));
    await pause(1500);
    apps.SetShortcutName(id, APP_NAME);
    apps.SetShortcutExe(id, `"${path}"`);
    apps.SetShortcutStartDir(id, `"${folder}"`);
    const art = await rescueArt();
    for (const kind in art)
        await apps.SetCustomArtworkForApp(id, art[kind], "png", Number(kind));
    await pause(1500);
}

const G = "#63e0b0", DIM = "#92b8a9", AMBER = "#f5c046", ORANGE = "#ff9f43", RED = "#ff6a55";
const COLOR = {
    clear: G, caution: AMBER, alert: RED, evasion: ORANGE, standby: DIM, ok: G, warn: AMBER, fail: RED, unknown: DIM, off: DIM,
};
const WORD = { clear: "ALL CLEAR", caution: "CAUTION", alert: "ALERT", evasion: "EVASION", standby: "STANDBY" };
const bar = `linear-gradient(${G},${G})`;
const corners = `background-image:${Array(8).fill(bar).join(",")};background-repeat:no-repeat;` +
    "background-size:13px 3px,3px 13px,13px 3px,3px 13px,13px 3px,3px 13px,13px 3px,3px 13px;" +
    "background-position:0 0,0 0,100% 0,100% 0,0 100%,0 100%,100% 100%,100% 100%;";
const CSS = `
.bul{--p:#06130f;--p2:#0b211a;--ln:#24594a;--ln2:#14362c;--g:${G};--tx:#d6f1e6;--dm:${DIM};--am:${AMBER};--or:${ORANGE};--rd:${RED};
--c:"Barlow Semi Condensed","Roboto Condensed","Nimbus Sans Narrow","Liberation Sans Narrow","Arial Narrow","Motiva Sans",sans-serif;
--m:"Noto Sans Mono","DejaVu Sans Mono",Consolas,monospace;
position:relative;margin-top:-16px;min-height:calc(100vh - 130px);padding:12px 12px 24px;background:var(--p);color:var(--tx);font-size:14px;line-height:1.42}
.bul *{box-sizing:border-box}
.bul svg{display:block}
.bul.scan:after{content:"";position:absolute;inset:0;pointer-events:none;background:repeating-linear-gradient(0deg,rgba(0,0,0,.2) 0 1px,transparent 1px 3px)}
.bul .top{display:flex;justify-content:space-between;align-items:center;font:700 13px/1.1 var(--c);letter-spacing:.12em;color:var(--g);border-bottom:1px solid var(--ln);padding:0 0 9px;margin:0 0 12px;text-transform:uppercase}
.bul .mono{font-family:var(--m);font-size:12px;letter-spacing:0;color:var(--dm);font-weight:400;white-space:nowrap}
.bul .ban{display:flex;align-items:center;gap:9px;border:1px solid;padding:8px 9px;background:repeating-linear-gradient(135deg,rgba(0,0,0,0) 0 7px,rgba(255,255,255,.05) 7px 14px)}
.bul .ban svg{height:22px;flex:none;fill:currentColor}
.bul .ban .word{height:32px;flex:1;min-width:0;font:700 31px/1 var(--c)}
.bul .ban .bt{font:400 14px/1.15 var(--m);text-align:right;background:var(--p);padding:2px 4px}
.bul .ban small,.bul .mid small{display:block;font:400 11px/1.2 "Motiva Sans",sans-serif;color:var(--dm)}
.bul .say{font-size:17px;line-height:1.3;margin:11px 0 3px;color:#fff}
.bul .line{margin:0 0 10px}
.bul .card{background:var(--p2);border:1px solid var(--ln2);padding:9px 11px;margin:10px 0}
.bul .k{font:700 12px/1.3 var(--c);letter-spacing:.07em;color:var(--g);text-transform:uppercase;display:flex;justify-content:space-between;gap:8px}
.bul .sec{border-bottom:1px solid var(--ln);padding:0 0 5px;margin:18px 0 0;font-size:13px}
.bul .k i{font-style:normal;font-weight:400;color:var(--dm);text-transform:none;letter-spacing:0}
.bul .v{font-size:16px;line-height:1.35}
.bul .d{color:var(--dm);font-size:13px;line-height:1.4}
.bul .warn{color:var(--am)}
.bul .bad{color:var(--rd)}
.bul .pad{padding:8px}
.bul .foot{margin-top:10px}
.bul .alarm{border-color:var(--rd)}
.bul .menu{margin-top:12px;border-top:1px solid var(--ln2)}
.bul .fact{display:flex;justify-content:space-between;gap:12px;padding:2px 0}
.bul .fact>.d{white-space:nowrap}
.bul .fact>span:last-child{text-align:right;overflow-wrap:anywhere}
.bul .bars{display:inline-flex;gap:3px}
.bul .bars i{width:14px;height:8px;border:1px solid var(--am);opacity:.4}
.bul .bars i.on{background:var(--am);opacity:1}
.bul .conf{display:flex;align-items:center;gap:9px;color:var(--am);font-size:13px;margin-top:3px}
.bul .f{outline:none;border-radius:0}
.bul .b{display:flex;align-items:center;gap:10px;min-height:44px;background-color:var(--p2);border:1px solid var(--ln2);padding:8px 12px;margin-top:8px;cursor:pointer}
.bul .b>div:first-child{flex:1;min-width:0}
.bul .b .d{font-size:12.5px;line-height:1.35}
.bul .b.main{background-color:#11402f;border-color:#2c7a60}
.bul .b.main .lb{font-size:15.5px;color:#fff}
.bul .b.main .d{color:#b3dccb}
.bul .b.row{background-color:transparent;border-width:0 0 1px;margin:0;padding:8px 8px}
.bul .b.no{opacity:.5}
.bul .go{width:7px;height:7px;border:solid var(--dm);border-width:1.5px 1.5px 0 0;transform:rotate(45deg);flex:none}
.bul .rt{color:var(--dm);font-size:13px;white-space:nowrap}
.bul .best{display:inline-block;font:700 12px/1 var(--c);letter-spacing:.04em;color:#06130f;background:var(--g);padding:3px 6px;margin:2px 0 5px}
.bul .f.gpfocus,.bul .f:focus-visible{${corners}}
.bul .tags{display:flex;flex-wrap:wrap;gap:5px;margin:4px 0 2px}
.bul .tg{font:700 12px/1 var(--c);letter-spacing:.02em;border:1px solid;padding:3px 5px;white-space:nowrap}
.bul .st{font:700 12.5px/1 var(--c);letter-spacing:.04em;border:1.5px solid;padding:4px 6px;text-transform:uppercase;white-space:nowrap;align-self:flex-start}
.bul .sw{flex:none;width:44px;height:24px;border:1.5px solid #4b8a75;background:#0a1f18;position:relative}
.bul .sw:after{content:"";position:absolute;left:3px;top:3px;width:14px;height:15px;background:#6f9a8a;transition:left .12s}
.bul .sw.on{background:#1b6a50;border-color:var(--g)}
.bul .sw.on:after{left:24px;background:#eafff6}
.bul .eq{display:flex;align-items:stretch;border-bottom:1px solid var(--ln2)}
.bul .eq .what{flex:1;min-width:0;padding:8px;cursor:pointer;min-height:44px}
.bul .eq .pick{flex:none;display:flex;align-items:center;padding:0 8px;cursor:pointer}
.bul .eq b,.bul .su b{font-weight:600;color:#fff}
.bul .ver{font:12px/1.4 var(--m);color:var(--dm);overflow-wrap:anywhere}
.bul .pair{border:1px solid var(--am);margin:12px 0 4px}
.bul .pair .k{padding:6px 8px 0}
.bul .pair .eq:last-child{border:0}
.bul .codec{display:grid;grid-template-columns:78px 1fr 78px;gap:7px;align-items:center;border:1px solid var(--ln);background:#04100c;padding:7px}
.bul .mid{text-align:center;display:flex;flex-direction:column;align-items:center;gap:5px;min-width:0}
.bul .face{width:100%;border:1px solid #3a8d70}
.bul .lcd{width:100%;max-width:104px}
.bul .talk{font-size:15.5px;line-height:1.45;margin:12px 0 4px;padding:4px 6px}
.bul .su{padding:9px 8px;border-bottom:1px solid var(--ln2)}
.bul .su .h{display:flex;justify-content:space-between;align-items:center;gap:8px}
.bul .su .how{font-size:13px;text-align:right}
.bul .log{margin:6px 0 4px;padding:4px 6px}
.bul .log>div{display:grid;grid-template-columns:62px 1fr;gap:8px;font-size:13px;line-height:1.35;padding:3px 0}
.bul .log time{font:12px/1.5 var(--m);color:var(--dm)}
.bul .log span{overflow-wrap:anywhere}
.bul .steps{margin:8px 0;padding:6px}
.bul .steps>div{position:relative;padding:0 0 9px 32px;min-height:30px}
.bul .steps>div>i{position:absolute;left:0;top:0;width:22px;height:22px;border:1.5px solid var(--g);color:var(--g);font:700 13px/19px var(--c);text-align:center}
.bul code{display:block;font:12px/1.45 var(--m);background:#020907;border:1px solid var(--ln2);padding:7px 9px;margin-top:5px;color:#eafff6;overflow-wrap:anywhere;user-select:text}
.bul pre{font:10.5px/1.4 var(--m);white-space:pre-wrap;overflow-wrap:anywhere;margin:0;color:var(--dm)}
.bul .work{display:grid;grid-template-columns:14px 1fr auto;gap:2px 9px;align-items:center;padding:7px 8px}
.bul .work>i{width:12px;height:12px;border:1.5px solid}
.bul .work>.full{background:currentColor}
.bul .work .name{color:var(--tx)}
.bul .work .d{grid-column:2/4}
.bul .track{grid-column:2/4;height:4px;background:var(--ln2);position:relative;overflow:hidden}
.bul .track>div{position:absolute;inset:0 auto 0 0;background:var(--or)}
.bul .last{position:sticky;bottom:0;z-index:2;background:var(--p);padding-top:10px}
.bul .note{display:flex;gap:9px;align-items:center;border:1px solid;padding:8px 10px;margin:0 0 12px}
.bul .note svg{width:18px;height:18px;flex:none;fill:currentColor}
.bul .note div{color:#fff}
/* Moving in steps, so Steam draws them a dozen times a second instead of sixty */
@keyframes bul-turn{to{transform:rotate(360deg)}}
@keyframes bul-blink{to{opacity:.3}}
@keyframes bul-slide{from{transform:translateX(-100%)}to{transform:translateX(286%)}}
@keyframes bul-talk{to{transform:translateY(-1px) scaleY(1.9)}}
.bul.moves .sweep{animation:bul-turn 7s steps(84) infinite}
.bul.moves .blink{animation:bul-blink 1s steps(2,jump-none) infinite}
.bul.moves .slide{animation:bul-slide 1.6s steps(24) infinite;width:35%}
.bul.moves .talking .mouth{animation:bul-talk .24s steps(2,jump-none) infinite;transform-origin:48px 59px}
@media(prefers-reduced-motion:reduce){.bul *{animation:none!important;transition:none!important}}
`;
const pressed = { id: "" };
const Cursor = SP_REACT.createContext({ free: () => false, leaving: () => { } });
function mark(id) {
    if (!id)
        return "";
    let h = 5381;
    for (let i = 0; i < id.length; i++)
        h = ((h * 33) ^ id.charCodeAt(i)) >>> 0;
    return `at-${h.toString(36)}`;
}
const Skin = ({ plain, screen, back, onBack, children, }) => {
    const root = SP_REACT.useRef(null);
    const shown = SP_REACT.useRef("");
    SP_REACT.useEffect(() => void (shown.current = screen), [screen]);
    SP_REACT.useLayoutEffect(() => {
        for (let e = root.current?.parentElement; e && !back; e = e.parentElement)
            e.scrollTop = 0;
    }, [screen]);
    const free = () => shown.current !== screen || !root.current?.querySelector(".f.gpfocus");
    const mending = SP_REACT.useRef(false);
    const target = SP_REACT.useRef(back);
    target.current = back;
    const leaving = () => {
        const r = root.current;
        if (mending.current || !r || !r.contains(r.ownerDocument.activeElement))
            return;
        mending.current = true;
        setTimeout(() => {
            mending.current = false;
            const now = root.current, doc = now?.ownerDocument, at = doc?.activeElement;
            if (!now || !doc || (at && at !== doc.body))
                return;
            const stops = [...now.querySelectorAll(".f")], want = mark(target.current);
            (stops.find((e) => want && e.classList.contains(want)) ?? stops.find((e) => e.classList.contains("f1")) ?? stops[0])?.focus();
        }, 50);
    };
    return (window.SP_REACT.createElement("div", { ref: root, className: `bul ${plain ? "" : "scan moves"}` },
        window.SP_REACT.createElement("style", null, CSS),
        window.SP_REACT.createElement(Cursor.Provider, { value: { back, free, leaving } },
            window.SP_REACT.createElement(DFL.Focusable, { key: screen, noFocusRing: true, ...{ autoFocus: true, focusableIfEmpty: true }, ...(onBack ? { onCancelButton: onBack } : {}) }, children))));
};
const Spot = ({ onPress, first, title, id = title, className, style, ok, children }) => {
    const { back, free, leaving } = SP_REACT.useContext(Cursor);
    const [auto] = SP_REACT.useState(() => (back ? back === id : !!first) && free());
    SP_REACT.useLayoutEffect(() => leaving, []);
    const press = () => {
        pressed.id = id ?? "";
        onPress?.();
    };
    return (window.SP_REACT.createElement(DFL.Focusable, { className: `f ${first ? "f1" : ""} ${mark(id)} ${className ?? ""}`, style: style, noFocusRing: true, ...{ focusable: true, autoFocus: auto }, ...(onPress ? { onActivate: press, onOKActionDescription: ok ?? "Select" } : {}) }, children));
};
const Btn = ({ title, sub, onPress, main, row, best, right, off, first, id }) => (window.SP_REACT.createElement(Spot, { first: first, title: title, id: id, className: `b ${main ? "main" : ""} ${row ? "row" : ""} ${off ? "no" : ""}`, onPress: off ? () => { } : onPress },
    window.SP_REACT.createElement("div", null,
        best && window.SP_REACT.createElement("span", { className: "best" }, "BEST FIX"),
        window.SP_REACT.createElement("div", { className: "lb" }, title),
        sub && window.SP_REACT.createElement("div", { className: "d" }, sub)),
    right && window.SP_REACT.createElement("span", { className: "rt" }, right),
    row && window.SP_REACT.createElement("i", { className: "go" })));
const Toggle = ({ title, sub, on, onPress, first }) => (window.SP_REACT.createElement(Spot, { className: "b row", onPress: onPress, first: first, title: title, ok: on ? "Turn off" : "Turn on" },
    window.SP_REACT.createElement("div", null,
        window.SP_REACT.createElement("div", { className: "lb" }, title),
        sub && window.SP_REACT.createElement("div", { className: "d" }, sub)),
    window.SP_REACT.createElement("span", { className: `sw ${on ? "on" : ""}`, role: "switch", "aria-checked": on, "aria-label": title })));
const Gear = ({ name, version, tags = [], note, onOpen, picked, onPick, }) => (window.SP_REACT.createElement(DFL.Focusable, { className: "eq", "flow-children": "row" },
    window.SP_REACT.createElement(Spot, { className: "what", onPress: onOpen, title: name, ok: "Open" },
        window.SP_REACT.createElement("div", null,
            window.SP_REACT.createElement("b", null, name),
            " ",
            window.SP_REACT.createElement("span", { className: "ver" }, version)),
        tags.length > 0 && (window.SP_REACT.createElement("div", { className: "tags" }, tags.map(([text, color]) => (window.SP_REACT.createElement("span", { key: text, className: "tg", style: { color: COLOR[color] } }, text))))),
        note && window.SP_REACT.createElement("div", { className: "d" }, note)),
    onPick && (window.SP_REACT.createElement(Spot, { className: "pick", onPress: onPick, ok: picked ? "Leave out" : "Pick" },
        window.SP_REACT.createElement("span", { className: `sw ${picked ? "on" : ""}`, role: "switch", "aria-checked": !!picked, "aria-label": name })))));
const Sec = ({ title, right }) => (window.SP_REACT.createElement("div", { className: "k sec" },
    window.SP_REACT.createElement("span", null, title),
    right && window.SP_REACT.createElement("i", null, right)));
const Card = ({ title, children, stop, first }) => {
    const inside = (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement("div", { className: "k" }, title),
        children));
    return stop ? window.SP_REACT.createElement(Spot, { className: "card", first: first }, inside) : window.SP_REACT.createElement("div", { className: "card" }, inside);
};
const Steps = ({ steps, from = 1, cmd }) => (window.SP_REACT.createElement(Spot, { className: "steps" }, steps.map((text, n) => (window.SP_REACT.createElement("div", { key: n },
    window.SP_REACT.createElement("i", null, from + n),
    text,
    cmd && window.SP_REACT.createElement("code", null, cmd))))));
const Note = ({ ok, text }) => (window.SP_REACT.createElement(Spot, { className: "note", style: { color: ok ? G : AMBER } },
    window.SP_REACT.createElement(Shape, { phase: ok ? "clear" : "caution" }),
    window.SP_REACT.createElement("div", null, text)));
const Shape = ({ phase }) => (window.SP_REACT.createElement("svg", { viewBox: "0 0 28 28", "aria-hidden": "true" }, phase === "clear" ? (window.SP_REACT.createElement("circle", { cx: "14", cy: "14", r: "9" })) : (window.SP_REACT.createElement("path", { d: { caution: "M14,3 26,24H2Z", alert: "M14,1 27,14 14,27 1,14Z", evasion: "M9,2H19L26,9V19L19,26H9L2,19V9Z", standby: "M3,3H25V25H3Z" }[phase] }))));
const fit = (text, perLetter) => ({ textLength: text.length * perLetter, lengthAdjust: "spacingAndGlyphs" });
const Word = ({ text }) => (window.SP_REACT.createElement("svg", { className: "word", viewBox: `0 0 ${text.length * 16.8} 32`, preserveAspectRatio: "xMinYMid meet", role: "img", "aria-label": text },
    window.SP_REACT.createElement("text", { y: "26.5", ...fit(text, 16.8) }, text)));
const Banner = ({ phase, word, small, right }) => (window.SP_REACT.createElement("div", { className: "ban", style: { color: COLOR[phase] } },
    window.SP_REACT.createElement("div", { className: phase === "alert" || phase === "evasion" ? "blink" : "" },
        window.SP_REACT.createElement(Shape, { phase: phase })),
    window.SP_REACT.createElement(Word, { text: word ?? WORD[phase] }),
    window.SP_REACT.createElement("span", { className: "bt" },
        small && window.SP_REACT.createElement("small", null, small),
        right)));
const Bars = ({ n }) => (window.SP_REACT.createElement("span", { className: "bars", "aria-hidden": "true" }, [0, 1, 2, 3, 4].map((i) => (window.SP_REACT.createElement("i", { key: i, className: i < n ? "on" : "" })))));
const at = (cx, cy, r, deg) => [cx + r * Math.cos((deg * Math.PI) / 180), cy + r * Math.sin((deg * Math.PI) / 180)];
const Radar = ({ s }) => {
    const [cx, cy] = [138, 92];
    const broken = new Set(s.broken.map((b) => b.key));
    const kinds = new Set(s.broken.map((b) => b.kind));
    const cause = s.verdict?.cause;
    const hot = COLOR[s.phase];
    const grid = SP_REACT.useMemo(() => {
        let d = "";
        for (let x = 18; x < 276; x += 24)
            d += `M${x},0V184`;
        for (let y = 20; y < 184; y += 24)
            d += `M0,${y}H276`;
        return d;
    }, []);
    const parts = [
        ["STEAM", 60, -38, cause === "steam" || cause === "pair"],
        ["DECKY", 39, 24, cause === "decky" || cause === "pair" || kinds.has("menu") || kinds.has("service")],
        [(s.os_name || "System").toUpperCase(), 82, 152, cause === "system"],
    ];
    return (window.SP_REACT.createElement("svg", { viewBox: "0 0 276 184", role: "img", "aria-label": `Radar: Steam, Decky and ${s.equipment.length} plugins`, style: { width: "100%", border: "1px solid var(--ln2)", background: "#04100c", margin: "10px 0" } },
        window.SP_REACT.createElement("path", { d: grid, stroke: "#0c2a21", fill: "none" }),
        [82, 60, 39].map((r) => (window.SP_REACT.createElement("circle", { key: r, cx: cx, cy: cy, r: r, stroke: "#235444", fill: "none" }))),
        window.SP_REACT.createElement("g", { className: "sweep", style: { transformOrigin: `${cx}px ${cy}px` } },
            window.SP_REACT.createElement("path", { d: `M${cx},${cy}L${cx},${cy - 82}A82,82 0 0 0 ${at(cx, cy, 82, -118).join(",")}Z`, fill: G, fillOpacity: ".08" }),
            window.SP_REACT.createElement("path", { d: `M${cx},${cy}V${cy - 82}`, stroke: G, strokeOpacity: ".75", strokeWidth: "1.2" })),
        s.equipment.map((e, i) => {
            const [x, y] = at(cx, cy, 33 * Math.sqrt((i + 0.5) / s.equipment.length), i * 137.508);
            return broken.has(e.key) ? (window.SP_REACT.createElement("path", { key: e.key, d: `M${x},${y - 5}l5,5l-5,5l-5,-5z`, fill: hot })) : e.off ? (window.SP_REACT.createElement("rect", { key: e.key, x: x - 2, y: y - 2, width: "4", height: "4", fill: "none", stroke: DIM })) : (window.SP_REACT.createElement("circle", { key: e.key, cx: x, cy: y, r: "2.3", fill: COLOR[e.state] }));
        }),
        parts.map(([name, r, deg, bad]) => {
            const [x, y] = at(cx, cy, r, deg);
            const left = deg > 90;
            return (window.SP_REACT.createElement("g", { key: name, fill: bad ? hot : G },
                bad ? window.SP_REACT.createElement("path", { d: `M${x},${y - 7.5}l7.6,13h-15.2z` }) : window.SP_REACT.createElement("rect", { x: x - 4, y: y - 4, width: "8", height: "8" }),
                window.SP_REACT.createElement("text", { x: left ? x - 10 - name.length * 6.6 : x + 12, y: y + 4, ...fit(name, 6.6), fill: bad ? hot : DIM, style: { font: "700 12px var(--c)" } }, name)));
        })));
};
const scan = Array.from({ length: 37 }, (_, n) => `M0,${n * 3 + 1}H96`).join("");
const Operator = ({ talking }) => (window.SP_REACT.createElement("svg", { className: `face ${talking ? "talking" : ""}`, viewBox: "0 0 96 112", "aria-hidden": "true" },
    [
        ["M0,0H96V112H0Z", "#0b2a20"], ["M0,84 22,70 30,0H66L74,70 96,84V112H0Z", "#0f3a2c"], ["M4,112 12,90 34,80H62L84,90 92,112Z", "#2f8a6b"],
        ["M48,80H62L84,90 92,112H48Z", "#256f56"], ["M34,80 48,96 62,80 58,70H38Z", "#17513e"], ["M38,60H58V76L48,86 38,76Z", "#48b48d"],
        ["M28,34 33,18H63L68,34 66,54 56,68H40L30,54Z", "#6fdcb1"], ["M48,18H63L68,34 66,54 56,68H48Z", "#4fbd94"],
        ["M25,30 30,12 40,6H58L67,12 71,30 60,25H36Z", "#1d6a52"], ["M48,6H58L67,12 71,30 60,25H48Z", "#175441"],
        ["M27,33H69L66,44H52L48,40 44,44H30Z", "#06120e"], ["M31,35.5H45L43,41H33Z", "#e6fff5"], ["M51,35.5H65L63,41H53Z", "#a9f0d3"],
        ["M47,44 45,52H51Z", "#3a9c79"],
    ].map(([d, fill]) => (window.SP_REACT.createElement("path", { key: d, d: d, fill: fill }))),
    window.SP_REACT.createElement("rect", { className: "mouth", x: "42", y: "58", width: "13", height: "2.6", fill: "#0c3527" }),
    window.SP_REACT.createElement("path", { d: "M21,33h8v17h-8zM67,33h8v17h-8zM37,61h6v4h-6z", fill: "#0a2019" }),
    window.SP_REACT.createElement("path", { d: "M25,34C24,-2 72,-2 71,34", fill: "none", stroke: "#0a2019", strokeWidth: "3.5" }),
    window.SP_REACT.createElement("path", { d: "M25,49C26,62 33,64 40,63", fill: "none", stroke: "#0a2019", strokeWidth: "2.5" }),
    window.SP_REACT.createElement("path", { d: scan, stroke: "#020907", strokeOpacity: ".35" })));
const Stack = ({ bad }) => (window.SP_REACT.createElement("svg", { className: "face", viewBox: "0 0 96 112", "aria-hidden": "true" },
    window.SP_REACT.createElement("path", { d: "M0,0H96V112H0Z", fill: "#0b2a20" }),
    window.SP_REACT.createElement("path", { d: "M0,112 48,40 96,112Z", fill: "#0f3a2c" }),
    [["system", 82], ["steam", 62], ["decky", 42], ["plugin", 22]].map(([name, top]) => {
        const y = top;
        const hot = name === bad;
        const [face, left, right, edge] = hot ? ["#ff6f5a", "#b5341f", "#8f2514", "#ffd0c7"] : ["#1f7358", "#134c3a", "#0e3a2c", "#4fbd94"];
        return (window.SP_REACT.createElement("g", { key: name },
            window.SP_REACT.createElement("path", { d: `M14,${y}V${y + 8}L48,${y + 24}V${y + 16}Z`, fill: left }),
            window.SP_REACT.createElement("path", { d: `M82,${y}V${y + 8}L48,${y + 24}V${y + 16}Z`, fill: right }),
            window.SP_REACT.createElement("path", { d: `M48,${y - 16} 82,${y} 48,${y + 16} 14,${y}Z`, fill: face, stroke: edge, strokeWidth: hot ? 1.4 : 0.8 }),
            hot && window.SP_REACT.createElement("path", { className: "blink", d: `M45.6,${y - 9}h4.8l-1,9.5h-2.8zM46,${y + 3}h4v4h-4z`, fill: "#2a0903" })));
    }),
    window.SP_REACT.createElement("path", { d: scan, stroke: "#020907", strokeOpacity: ".35" })));
const ON = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g",
};
const Lcd = ({ text, color = G }) => {
    const h = 1.9, g = 0.7, [w, t] = [18, 32];
    const across = (x, y) => {
        const [a, b] = [x + h + g, x + w - h - g];
        return `M${a},${y}L${a + h},${y - h} ${b - h},${y - h} ${b},${y} ${b - h},${y + h} ${a + h},${y + h}Z`;
    };
    const down = (x, y0, y1) => {
        const [a, b] = [y0 + g, y1 - g];
        return `M${x},${a}L${x + h},${a + h} ${x + h},${b - h} ${x},${b} ${x - h},${b - h} ${x - h},${a + h}Z`;
    };
    let x = 0, lit = "", dark = "";
    for (const ch of text) {
        if (ch === ":") {
            lit += `M${x + 1},8.5h4v4h-4zM${x + 1},19.5h4v4h-4z`;
            x += 8;
            continue;
        }
        const seg = {
            a: across(x, h), g: across(x, t / 2), d: across(x, t - h), f: down(x + h, h, t / 2), b: down(x + w - h, h, t / 2),
            e: down(x + h, t / 2, t - h), c: down(x + w - h, t / 2, t - h),
        };
        for (const k in seg)
            (ON[ch] ?? "").includes(k) ? (lit += seg[k]) : (dark += seg[k]);
        x += w + 4;
    }
    return (window.SP_REACT.createElement("svg", { className: "lcd", viewBox: `-4 -1 ${x + 2} ${t + 2}`, role: "img", "aria-label": text },
        window.SP_REACT.createElement("g", { transform: "skewX(-6)" },
            window.SP_REACT.createElement("path", { d: dark, fill: "#0e2c22" }),
            window.SP_REACT.createElement("path", { d: lit, fill: color }))));
};
const Talk = ({ text, still, onDone }) => {
    const [n, setN] = SP_REACT.useState(still ? text.length : 0);
    SP_REACT.useEffect(() => {
        if (still || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
            setN(text.length);
            onDone(true);
            return;
        }
        setN(0);
        onDone(false);
        const began = Date.now();
        const t = setInterval(() => {
            const now = Math.floor((Date.now() - began) / 18);
            setN(now);
            if (now >= text.length) {
                clearInterval(t);
                onDone(true);
            }
        }, 50);
        return () => clearInterval(t);
    }, [text, still]);
    return (window.SP_REACT.createElement("div", { "aria-label": text },
        text.slice(0, n),
        window.SP_REACT.createElement("span", { style: { opacity: 0 } }, text.slice(n))));
};
const tint = (state) => COLOR[state] ?? DIM;

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const two = (n) => String(n).padStart(2, "0");
const clock = (iso) => (iso ? `${two(new Date(iso).getHours())}:${two(new Date(iso).getMinutes())}` : "--:--");
const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const plain = (version) => (version ?? "?").replace(/^v(?=\d)/, "");
const SYSTEM = { bazzite: "Bazzite", steamos: "SteamOS" };
function day(iso) {
    if (!iso)
        return "?";
    const d = new Date(iso), start = new Date();
    start.setHours(0, 0, 0, 0);
    const ahead = Math.floor((d.getTime() - start.getTime()) / 86400000);
    const name = ahead === 0 ? "Today" : ahead === -1 ? "Yesterday" : ahead === 1 ? "Tomorrow" : `${MONTHS[d.getMonth()]} ${d.getDate()}`;
    return `${name}, ${clock(iso)}`;
}
const when = (iso) => day(iso).replace(/^(Today|Yesterday|Tomorrow)/, (word) => word.toLowerCase());
const Top = ({ title, right = "B  Back" }) => (window.SP_REACT.createElement("div", { className: "top" },
    window.SP_REACT.createElement("span", null, title),
    window.SP_REACT.createElement("span", { className: "mono" }, right)));
const Empty = ({ nav, title, text }) => (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
    window.SP_REACT.createElement(Top, { title: title }),
    window.SP_REACT.createElement("div", { className: "say" }, text),
    window.SP_REACT.createElement(Btn, { first: true, title: "Back", onPress: nav.back })));
const Fact = ({ name, children }) => (window.SP_REACT.createElement("div", { className: "fact" },
    window.SP_REACT.createElement("span", { className: "d" }, name),
    window.SP_REACT.createElement("span", null, children)));
function offers(s, check = live.check) {
    const found = {};
    for (const r of check ? [...check.system, ...check.plugins, ...check.flatpaks] : []) {
        const gone = (r.key === "decky" || r.key?.startsWith("plugin:")) && !(r.key in s.updates);
        if (r.status === "available" && r.key && !r.locked && !gone)
            found[r.key] = { key: r.key, name: r.name, from: r.old ? plain(r.old) : "", to: r.new ? plain(r.new) : "", note: r.note, warn: r.warn, held: r.held };
    }
    if (check?.runtimes_updated)
        found.runtimes = { key: "runtimes", name: "Shared parts", from: "", to: `${check.runtimes_updated} to update`, note: "Your apps run on them" };
    return found;
}
function barred(s, check = live.check) {
    return check?.system.find((r) => r.key === "decky" && r.status === "available" && r.locked && plain(r.old) === plain(s.decky.version));
}
const kind = (key) => key === "system" ? "UPDATE_SYSTEM" : key === "decky" ? "UPDATE_DECKY" : key.startsWith("plugin:") ? "UPDATE_PLUGINS" : "UPDATE_FLATPAKS";
const tellable = (s) => s.equipment.filter((e) => !e.off && e.source !== "upkeep");
function undoSteps(s) {
    const u = s.undo;
    const turn = u.do === "on" || u.do === "off";
    const steps = s.happens[u.steam ? "steam" : turn ? u.do : "load"] ?? [];
    return [`${u.text}. This turns that around.`, ...(turn ? steps : steps.slice(1))];
}
function confirmUpdate(nav, s, keys) {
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
function confirmHold(nav, on) {
    nav.go(on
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
        });
}
const AddRescue = ({ path }) => {
    const [adding, setAdding] = SP_REACT.useState(false);
    const add = async () => {
        setAdding(true);
        try {
            await addRescue(path);
            await ask("scan");
        }
        catch (e) {
            failed(e);
            tell({ ok: false, message: "Steam didn't take it. Restart the PC and try again." });
        }
        setAdding(false);
    };
    return (window.SP_REACT.createElement(Btn, { title: adding ? "Adding it..." : "Add the rescue screen", off: adding, onPress: add, sub: "Puts it in your library. Then it can open by itself when Decky is down." }));
};
const Situation = ({ nav, s }) => {
    const v = s.verdict;
    const updates = Object.values(offers(s)).filter((o) => !o.held).length;
    const looking = jobRunning("scan") || jobRunning("boot") || live.asked > 0;
    const suspect = v?.suspects.find((x) => x.key === v.cause);
    const last = s.saves[0];
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: TAGLINE, right: looking ? "Looking..." : "" }),
        window.SP_REACT.createElement(Banner, { phase: s.phase, small: v ? "since" : "checked", right: clock(v ? v.first : s.time) }),
        window.SP_REACT.createElement("div", { className: "say" }, s.headline),
        !v && window.SP_REACT.createElement("div", { className: "line" }, s.line),
        window.SP_REACT.createElement(Radar, { s: s }),
        v && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Card, { title: "Cause" },
                window.SP_REACT.createElement("div", { className: "v" }, suspect && v.sure ? `${suspect.name} ${plain(suspect.to ?? "")}` : v.sure ? "Steam and Decky don't fit together" : "Not sure yet"),
                window.SP_REACT.createElement("div", { className: "conf" },
                    window.SP_REACT.createElement(Bars, { n: v.bars }),
                    window.SP_REACT.createElement("span", null, v.word))),
            window.SP_REACT.createElement(Btn, { first: true, main: true, title: "Answer the call", sub: "What happened, and how to fix it", onPress: () => nav.go({ name: "call" }) }))),
        !v && s.notes.length > 0 && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Card, { title: "What it printed", stop: true }, s.notes.slice(0, 3).map((n, k) => (window.SP_REACT.createElement("div", { key: k, className: "d" }, `${n.name}: ${n.text}`)))),
            window.SP_REACT.createElement(Btn, { first: true, main: true, title: "It works for me", sub: "Upkeep remembers that this is normal", onPress: () => ask("good") }))),
        !v && s.notes.length === 0 && s.steam.waiting && !s.steam.held && (window.SP_REACT.createElement(Btn, { first: true, main: true, title: "Keep the Steam I have", sub: "Or do nothing, and let it update", onPress: () => confirmHold(nav, true) })),
        s.phase === "clear" && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            last?.good && last.changes === 0 && (window.SP_REACT.createElement(Card, { title: "Saved" },
                window.SP_REACT.createElement("div", { className: "v" }, "This setup, as a save point"),
                window.SP_REACT.createElement("div", { className: "d" }, `${day(last.time)}. Go back to it if an update breaks something.`))),
            window.SP_REACT.createElement(Btn, { first: true, main: true, id: "updates", title: updates ? `See ${many(updates, "update")}` : "Check for updates", onPress: () => {
                    if (!updates)
                        ask("check");
                    nav.go({ name: "equipment" });
                } }))),
        s.undo && (window.SP_REACT.createElement(Btn, { title: "Undo the last fix", sub: s.undo.text, onPress: () => nav.go({ name: "confirm", title: "Undo the last fix?", words: ["undo"], steps: undoSteps(s) }) })),
        !v && !s.rescue && nav.setup.rescue && window.SP_REACT.createElement(AddRescue, { path: nav.setup.rescue }),
        window.SP_REACT.createElement(Btn, { first: true, title: "Look again", sub: "Takes a few seconds and changes nothing", off: looking, onPress: () => ask("scan") }),
        window.SP_REACT.createElement("div", { className: "menu" },
            window.SP_REACT.createElement(Btn, { row: true, title: "Evidence", right: v ? "Who did it" : "What was checked", onPress: () => nav.go({ name: "evidence" }) }),
            window.SP_REACT.createElement(Btn, { row: true, title: "Equipment", right: updates ? many(updates, "update") : many(s.equipment.length, "plugin"), onPress: () => nav.go({ name: "equipment" }) }),
            window.SP_REACT.createElement(Btn, { row: true, title: "Save points", right: `${s.saves.length} saved`, onPress: () => nav.go({ name: "saves" }) }),
            window.SP_REACT.createElement(Btn, { row: true, title: "Do it yourself", right: "Step by step", onPress: () => nav.go({ name: "manual" }) }),
            window.SP_REACT.createElement(Btn, { row: true, title: "Settings", right: "Schedule, reports", onPress: () => nav.go({ name: "settings" }) }),
            window.SP_REACT.createElement(Btn, { row: true, title: "Something else not working?", sub: "Some plugins break without leaving an error", onPress: () => nav.go({ name: "broken" }) }))));
};
function layer(s) {
    const cause = s.verdict && s.verdict.bars > 1 ? s.verdict.cause ?? s.verdict.suspects[0]?.key : null;
    if (cause)
        return cause === "pair" ? "steam" : cause.startsWith("plugin:") ? "plugin" : cause;
    return s.broken.some((b) => b.kind === "menu" || b.kind === "service") ? "decky" : s.broken.length ? "plugin" : null;
}
const Call = ({ nav, s }) => {
    const [done, setDone] = SP_REACT.useState(false);
    const v = s.verdict;
    if (!v)
        return window.SP_REACT.createElement(Empty, { nav: nav, title: "Call", text: "That one is solved." });
    const press = (fix) => {
        const items = fix.items ?? [];
        if (fix.do === "manual")
            return nav.go({ name: "manual", id: fix.page });
        if (fix.do === "run")
            return confirmUpdate(nav, s, items);
        const words = fix.do === "load" ? ["load", fix.save ?? "", ...items] : fix.do === "off" ? ["off", ...items] : [fix.do];
        nav.go({ name: "confirm", title: `${fix.title}?`, steps: s.happens[fix.do === "load" && items.includes("steam") ? "steam" : fix.do], words });
    };
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Call" }),
        window.SP_REACT.createElement("div", { className: "codec" },
            window.SP_REACT.createElement(Operator, { talking: !done }),
            window.SP_REACT.createElement("div", { className: "mid" },
                window.SP_REACT.createElement("small", null, "Broke at"),
                window.SP_REACT.createElement(Lcd, { text: clock(v.first) }),
                window.SP_REACT.createElement(Bars, { n: v.bars }),
                window.SP_REACT.createElement("span", { className: "warn" }, v.word)),
            window.SP_REACT.createElement(Stack, { bad: layer(s) })),
        window.SP_REACT.createElement(Spot, { className: "talk" },
            window.SP_REACT.createElement(Talk, { text: `${s.headline}. ${s.line}`, still: nav.setup.plain, onDone: setDone })),
        s.fixes.map((f, n) => (window.SP_REACT.createElement(Btn, { key: n, first: n === 0, main: n === 0, best: n === 0, title: f.title, sub: f.text, onPress: () => press(f) }))),
        window.SP_REACT.createElement(Btn, { title: "Show me the evidence", onPress: () => nav.go({ name: "evidence" }) }),
        window.SP_REACT.createElement("div", { className: "d foot" }, "Upkeep saves what you have now before it changes anything, and it never does this while a game is open.")));
};
const Log = ({ lines }) => (window.SP_REACT.createElement(window.SP_REACT.Fragment, null, lines.map((_, from) => from % 8 === 0 && (window.SP_REACT.createElement(Spot, { key: from, className: "log" }, lines.slice(from, from + 8).map((l, n) => {
    const d = new Date(l.time);
    return (window.SP_REACT.createElement("div", { key: n },
        window.SP_REACT.createElement("time", null, d.toDateString() === new Date().toDateString() ? clock(l.time) : `${MONTHS[d.getMonth()].slice(0, 3)} ${d.getDate()}`),
        window.SP_REACT.createElement("span", { style: { color: l.color } }, l.text)));
}))))));
const Named = ({ name, word, color, first, children }) => (window.SP_REACT.createElement(Spot, { className: "su", first: first },
    window.SP_REACT.createElement("div", { className: "h" },
        window.SP_REACT.createElement("b", null, name),
        window.SP_REACT.createElement("span", { className: "st", style: { color } }, word)),
    children));
const Evidence = ({ s }) => {
    const v = s.verdict;
    const said = [
        ...s.broken.flatMap((b) => b.events.slice(0, 3).map((e) => ({ time: e.time, text: `${b.name}: ${e.text}`, color: "#ffab9e" }))),
        ...(v?.suspects ?? []).filter((x) => x.since).map((x) => ({ time: x.since, text: `${x.name} changed to ${plain(x.to)}`, color: "#f8d688" })),
    ].sort((a, b) => ms(a.time) - ms(b.time));
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Evidence" }),
        v?.suspects.map((x, n) => (window.SP_REACT.createElement(Named, { key: x.key, name: x.name, word: x.word, first: n === 0, color: tint(x.bars > 3 ? "fail" : x.bars > 1 ? "warn" : "off") },
            x.to && window.SP_REACT.createElement("div", { className: "ver" }, x.from ? `${plain(x.from)} → ${plain(x.to)}` : plain(x.to)),
            window.SP_REACT.createElement("div", { className: "d" }, x.why)))),
        v?.cleared.map((x, n) => (window.SP_REACT.createElement(Named, { key: x.name, name: x.name, word: "Ruled out", first: n === 0 && !v.suspects.length, color: tint("ok") },
            window.SP_REACT.createElement("div", { className: "d" }, x.why)))),
        v && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Sec, { title: "What the logs say" }),
            said.length ? window.SP_REACT.createElement(Log, { lines: said }) : window.SP_REACT.createElement("div", { className: "d pad" }, "Nothing. Some programs stop without a word."),
            v.prove && window.SP_REACT.createElement(Card, { title: "What would prove it", stop: true }, v.prove))),
        !v && s.checks.map((c, n) => (window.SP_REACT.createElement(Named, { key: c.id, name: c.name, first: n === 0, color: tint(c.state), word: c.state === "ok" ? "Fine" : c.state === "fail" ? "Broken" : c.state === "warn" ? "Look" : "No answer" },
            window.SP_REACT.createElement("div", { className: "d" }, c.text)))),
        s.proof && (window.SP_REACT.createElement(Card, { title: "Proven on this PC", stop: true },
            window.SP_REACT.createElement("div", null, `${s.proof.name} ${plain(s.proof.bad)} was the cause. ${plain(s.proof.good)} works.`),
            window.SP_REACT.createElement("div", { className: "d" }, day(s.proof.time)))),
        window.SP_REACT.createElement(Sec, { title: "Last results" }),
        window.SP_REACT.createElement(Log, { lines: s.log.map((l) => ({ ...l, color: l.state === "good" ? "#a3ecd0" : l.state === "bad" ? "#ffab9e" : "#d6f1e6" })) })));
};
const picks = { on: {}, open: {} };
const Equipment = ({ nav, s }) => {
    var _a;
    const [, again] = SP_REACT.useState(0);
    const { open } = picks;
    const check = live.check;
    const all = offers(s);
    for (const k in all)
        (_a = picks.on)[k] ?? (_a[k] = !all[k].held && nav.setup.switches[kind(k)]);
    if (check)
        for (const k in picks.on)
            if (!(k in all))
                delete picks.on[k];
    const chosen = Object.keys(all).filter((k) => picks.on[k]);
    const restarts = chosen.some((k) => k === "decky" || k.startsWith("plugin:"));
    const newer = barred(s);
    const checking = jobRunning("check") || live.asked > 0;
    const rows = {};
    check?.plugins.forEach((r) => (rows[`plugin:${r.dir}`] = r));
    const flip = (which, key) => () => {
        which[key] = !which[key];
        again((n) => n + 1);
    };
    const offered = (o, tags = [], onOpen, note = o.note) => (window.SP_REACT.createElement(Gear, { key: o.key, name: o.name, version: o.from && o.to ? `${o.from} → ${o.to}` : o.to || "update ready", tags: tags, note: note, onOpen: onOpen, picked: !!picks.on[o.key], onPick: flip(picks.on, o.key) }));
    const one = (e) => {
        const row = rows[e.key], o = all[e.key], tags = [];
        if (e.off)
            tags.push(["Off", "off"]);
        else if (e.state === "fail")
            tags.push(["Not working", "fail"]);
        else if (e.state === "warn")
            tags.push(["Printed an error", "warn"]);
        if (e.held)
            tags.push(["Kept on this version", "off"]);
        if (e.self)
            tags.push(["Updates itself", "off"]);
        if (e.fix)
            tags.push(["Has your changes", "ok"]);
        if (row?.status === "unchecked")
            tags.push(["Not checked", "off"]);
        if (!o && row?.status === "available" && row.locked)
            tags.push([`${plain(row.new)} is out`, "warn"]);
        const note = row && row.status !== "unchanged" && row.note !== "Usually updates itself" ? row.note : null;
        const page = () => nav.go({ name: "item", id: e.key });
        return o ? offered(o, tags, page, note) : window.SP_REACT.createElement(Gear, { key: e.key, name: e.name, version: plain(e.version), tags: tags, note: note, onOpen: page });
    };
    const group = (title, list) => {
        const special = (e) => e.key in all || e.off || e.held || e.state === "fail" || e.state === "warn" || rows[e.key]?.status === "available";
        const top = list.filter(special), rest = list.filter((e) => !special(e));
        const unknown = rest.filter((e) => rows[e.key]?.status === "unchecked").length;
        const n = list.filter((e) => e.key in all).length;
        return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Sec, { title: title, right: n ? many(n, "update") : "" }),
            top.map(one),
            rest.length > 0 && (window.SP_REACT.createElement(Btn, { row: true, right: open[title] ? "Hide" : "Show", onPress: flip(open, title), title: `${top.length ? `${rest.length} more` : many(rest.length, "plugin")}${!check ? "" : unknown ? `, ${unknown} not checked` : ", up to date"}` })),
            open[title] && rest.map(one)));
    };
    const self = check?.system.find((r) => r.name === APP_NAME);
    const system = check?.system.find((r) => r.name === s.os_name);
    const apps = Object.values(all).filter((o) => o.key.startsWith("flatpak:") || o.key === "runtimes");
    const others = apps.length + (all.system ? 1 : 0);
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Equipment" }),
        Object.keys(all).length > 0 && !checking && (window.SP_REACT.createElement(Btn, { first: true, main: true, id: "selected", title: `Update selected (${chosen.length})`, off: !chosen.length, sub: restarts ? "Makes a save point first" : chosen.length ? "Decky keeps running" : "Nothing is picked", onPress: () => confirmUpdate(nav, s, chosen) })),
        window.SP_REACT.createElement(Btn, { first: true, title: checking ? "Looking for updates..." : "Check for updates", off: checking, onPress: () => ask("check"), sub: check ? `Last time: ${when(check.generated)}` : "Installs nothing" }),
        check?.issues.map((i, n) => (window.SP_REACT.createElement("div", { key: n, className: "d warn pad" }, `${i.name}: ${i.reason ?? i.problem}`))),
        window.SP_REACT.createElement(Sec, { title: "Steam and Decky" }),
        window.SP_REACT.createElement(Gear, { name: "Steam", version: s.steam.version, onOpen: () => nav.go({ name: "steam" }), tags: s.steam.held ? [["Held back", "warn"]] : s.steam.waiting ? [["Update waiting", "warn"]] : [], note: s.steam.held ? "It can't update itself, so Decky keeps working." : s.steam.waiting ? "Goes in when Steam restarts." : null }),
        all.decky ? (offered(all.decky, all.decky.held ? [["On hold", "warn"]] : [], () => nav.go({ name: "decky" }))) : (window.SP_REACT.createElement(Gear, { name: "Decky", version: plain(s.decky.version), onOpen: () => nav.go({ name: "decky" }), tags: newer ? [[`${plain(newer.new)} is out`, "warn"]] : [], note: newer?.note })),
        group("Decky store", s.equipment.filter((e) => e.source === "store" || e.source === "other")),
        group("GitHub", s.equipment.filter((e) => e.source === "github" || e.source === "upkeep")),
        self?.status === "available" && window.SP_REACT.createElement("div", { className: "d warn pad" }, self.note),
        window.SP_REACT.createElement(Sec, { title: "System and apps", right: others ? many(others, "update") : "" }),
        all.system ? (offered(all.system)) : (window.SP_REACT.createElement(Gear, { name: s.os_name, version: plain(s.system.version), note: system?.note, tags: system?.status === "staged" ? [["Restart to finish", "warn"]] : [] })),
        apps.map((o) => offered(o)),
        !apps.length && check && window.SP_REACT.createElement("div", { className: "d pad" }, "Your apps are up to date"),
        window.SP_REACT.createElement(Btn, { title: "Update everything now", sub: "Without looking first. Skips what you keep on its version", onPress: () => nav.go({
                name: "confirm", title: "Update everything?", words: ["update"],
                steps: ["Upkeep looks for updates and installs them all.", ...(s.happens.run ?? [])],
            }) })));
};
const Item = ({ nav, s, page }) => {
    const e = s.equipment.find((x) => x.key === page.id);
    if (!e)
        return window.SP_REACT.createElement(Empty, { nav: nav, title: "Equipment", text: "That plugin isn't installed any more." });
    const o = offers(s)[e.key];
    const kept = nav.setup.held.some((n) => n.toLowerCase() === e.name.toLowerCase());
    const facts = (window.SP_REACT.createElement(Card, { title: "What you have", stop: true },
        window.SP_REACT.createElement(Fact, { name: "Version" }, plain(e.version)),
        window.SP_REACT.createElement(Fact, { name: "From" }, e.source === "store" ? "Decky store" : e.source === "other" ? "Added by hand" : "GitHub"),
        e.since && window.SP_REACT.createElement(Fact, { name: "Since" }, day(e.since)),
        window.SP_REACT.createElement(Fact, { name: "Last check" },
            window.SP_REACT.createElement("span", { style: { color: tint(e.state) } }, e.text || "Not tested yet"))));
    if (e.source === "upkeep")
        return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Top, { title: e.name }),
            facts,
            window.SP_REACT.createElement("div", { className: "d foot" }, "This panel. Upkeep also looks for newer versions of itself, but installing one needs your password, so that part is yours.")));
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: e.name }),
        facts,
        o && window.SP_REACT.createElement(Btn, { first: true, main: true, title: `Update to ${o.to}`, sub: o.note, onPress: () => confirmUpdate(nav, s, [e.key]) }),
        e.older.map((old, n) => (window.SP_REACT.createElement(Btn, { key: old.save, first: !o && n === 0, title: `Go back to ${plain(old.version)}`, sub: `Saved ${when(old.time)}.${old.good ? " It worked then." : ""}`, onPress: () => nav.go({
                name: "confirm", title: `Go back to ${e.name} ${plain(old.version)}?`, steps: s.happens.load, words: ["load", old.save, e.key],
            }) }))),
        !e.older.length && window.SP_REACT.createElement("div", { className: "d pad" }, "No older copy yet. Upkeep keeps one before every update."),
        e.fix && (window.SP_REACT.createElement(Btn, { title: "Put my changes back", sub: "Runs your own script for this plugin", onPress: () => nav.go({ name: "confirm", title: "Put your changes back?", steps: s.happens.fix, words: ["fix", e.key] }) })),
        window.SP_REACT.createElement(Btn, { first: !o && !e.older.length, title: e.off ? "Turn it on" : "Turn it off", sub: e.off ? null : "Its settings stay", onPress: () => nav.go({
                name: "confirm", title: `Turn ${e.name} ${e.off ? "on" : "off"}?`, steps: s.happens[e.off ? "on" : "off"], words: [e.off ? "on" : "off", e.key],
            }) }),
        !e.off && (window.SP_REACT.createElement(Btn, { title: "It isn't working", sub: "Upkeep looks for the cause", onPress: () => {
                const others = [...tellable(s).map((x) => x.key), "other"];
                ask("report", e.key, ...s.reported.filter((k) => k !== e.key && others.includes(k)));
                nav.home();
            } })),
        window.SP_REACT.createElement(Toggle, { title: "Keep this version", on: kept, sub: e.self ? "It also updates itself. Upkeep can't stop that." : "Upkeep leaves it alone when it updates the rest", onPress: () => nav.save(setHeld(e.name, !kept).then((setup) => (ask("scan"), setup))) })));
};
const SteamPage = ({ nav, s }) => {
    const st = s.steam;
    const older = st.copies
        .filter((v) => v !== st.version)
        .map((v) => ({ v, save: s.saves.find((x) => x.items.some((i) => i.key === "steam" && i.version === v)) }))
        .filter((x) => !!x.save);
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Steam" }),
        window.SP_REACT.createElement(Card, { title: "What you have", stop: true },
            window.SP_REACT.createElement(Fact, { name: "Version" }, st.version),
            st.since && window.SP_REACT.createElement(Fact, { name: "Since" }, day(st.since)),
            window.SP_REACT.createElement(Fact, { name: "Updates" }, st.held ? `Held back${st.held_days ? ` for ${many(st.held_days, "day")}` : ""}` : "Steam updates itself"),
            st.waiting && !st.held && window.SP_REACT.createElement(Fact, { name: "Waiting" }, `${st.waiting}, at the next start`),
            window.SP_REACT.createElement(Fact, { name: "Saved copies" }, st.copies.length ? st.copies.join(", ") : "None yet")),
        st.held ? (window.SP_REACT.createElement(Btn, { first: true, title: "Let Steam update again", sub: st.ours ? "Decky may need an update right after" : "This was set by hand, so the steps are under Do it yourself", onPress: () => (st.ours ? confirmHold(nav, false) : nav.go({ name: "manual", id: "hold" })) })) : (window.SP_REACT.createElement(Btn, { first: true, title: "Keep this version", sub: "Stops Steam from updating itself", onPress: () => confirmHold(nav, true) })),
        older.map((x) => (window.SP_REACT.createElement(Btn, { key: x.v, title: `Go back to Steam ${x.v}`, sub: `Saved ${when(x.save.time)}`, onPress: () => nav.go(st.auto ? { name: "save", id: x.save.id } : { name: "manual", id: "steam" }) }))),
        window.SP_REACT.createElement(Btn, { title: "Do it yourself", sub: "The steps for this PC", onPress: () => nav.go({ name: "manual", id: "steam" }) })));
};
const DeckyPage = ({ nav, s }) => {
    const o = offers(s).decky;
    const newer = barred(s);
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Decky" }),
        window.SP_REACT.createElement(Card, { title: "What you have", stop: true },
            window.SP_REACT.createElement(Fact, { name: "Version" }, plain(s.decky.version)),
            s.decky.since && window.SP_REACT.createElement(Fact, { name: "Since" }, day(s.decky.since)),
            s.decky.skip && window.SP_REACT.createElement(Fact, { name: "Skipping" }, plain(s.decky.skip)),
            newer && window.SP_REACT.createElement(Fact, { name: "Newer" }, `${plain(newer.new)} is out`)),
        newer?.note && window.SP_REACT.createElement("div", { className: "d warn pad" }, `${newer.note}, so Upkeep leaves it out.`),
        o && window.SP_REACT.createElement(Btn, { first: !o.held, main: !o.held, title: `Update to ${o.to}`, sub: o.note, onPress: () => confirmUpdate(nav, s, ["decky"]) }),
        window.SP_REACT.createElement(Btn, { first: !o || o.held, title: "Restart Decky", sub: "Helps when a plugin acts up", onPress: () => nav.go({ name: "confirm", title: "Restart Decky?", steps: s.happens.restart, words: ["restart"] }) }),
        window.SP_REACT.createElement(Btn, { title: "Go back one version", sub: "If a Decky update broke something", onPress: () => nav.go({ name: "rollback" }) }),
        window.SP_REACT.createElement(Btn, { title: "Put a fresh copy in", sub: "The same version, if its files are damaged", onPress: () => nav.go({ name: "confirm", title: "Put a fresh copy in?", steps: s.happens.repair, words: ["repair"] }) })));
};
const Rollback = ({ nav, s }) => {
    const [info, setInfo] = SP_REACT.useState(undefined);
    SP_REACT.useEffect(() => {
        rollbackInfo().then(setInfo, (e) => (failed(e), setInfo(null)));
    }, []);
    const to = info?.target;
    if (info === undefined)
        return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Top, { title: "Go back one Decky" }),
            window.SP_REACT.createElement("div", { className: "say" }, "Looking for an earlier version...")));
    if (!to)
        return window.SP_REACT.createElement(Empty, { nav: nav, title: "Go back one Decky", text: info ? "There is no earlier Decky to go back to." : "Upkeep couldn't find out. Try again later." });
    const crash = info?.fits === "crash";
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Go back one Decky" }),
        window.SP_REACT.createElement(Card, { title: "Goes back to", stop: true },
            window.SP_REACT.createElement("div", { className: "v" }, `${plain(info?.current)} → ${plain(to.version)}`),
            window.SP_REACT.createElement("div", { className: "d" }, to.source === "download" ? "From Decky's own page. There is no saved copy." : "From a copy that Upkeep saved."),
            crash && window.SP_REACT.createElement("div", { className: "bad" }, "It doesn't start on the Steam you have. Go back to a save point with both instead.")),
        window.SP_REACT.createElement(Steps, { steps: s.happens.rollback ?? [] }),
        window.SP_REACT.createElement(Btn, { first: true, main: true, off: crash, title: `Go back to ${plain(to.version)}`, onPress: () => {
                ask("rollback");
                nav.home();
            } })));
};
const Saves = ({ nav, s }) => {
    const saving = jobRunning("save") || live.asked > 0;
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Save points" }),
        window.SP_REACT.createElement("div", { className: "d" }, "Made whenever everything works, and before anything changes. Pick one to go back."),
        s.saves.map((x, n) => (window.SP_REACT.createElement(Btn, { key: x.id, id: x.id, row: true, first: n === 0, title: day(x.time), right: x.good ? "Worked" : "", onPress: () => nav.go({ name: "save", id: x.id }), sub: `${x.why}. ${x.changes ? many(x.changes, "difference") : "Same as now"}` }))),
        !s.saves.length && window.SP_REACT.createElement("div", { className: "say" }, "None yet. The first one comes when everything works."),
        window.SP_REACT.createElement(Btn, { title: saving ? "Saving..." : "Make one now", off: saving, first: !s.saves.length, onPress: () => ask("save") })));
};
const SavePage = ({ nav, s, page }) => {
    const save = s.saves.find((x) => x.id === page.id);
    const panel = s.equipment.find((e) => e.source === "upkeep")?.key;
    const diff = (save?.items ?? []).filter((i) => !i.same && i.key !== panel);
    const can = (i) => i.have && (i.key !== "steam" || s.steam.auto);
    const [on, setOn] = SP_REACT.useState(() => Object.fromEntries(diff.map((i) => [i.key, can(i) && !i.gone])));
    if (!save)
        return window.SP_REACT.createElement(Empty, { nav: nav, title: "Save point", text: "That save point is gone. Upkeep only keeps the newest ones." });
    const pair = diff.filter((i) => ["steam", "decky"].includes(i.key) && can(i));
    const together = pair.length === 2;
    const keys = diff.filter((i) => on[i.key]).map((i) => i.key);
    const now = (key) => (key === "steam" ? s.steam.version : key === "decky" ? s.decky.version : s.equipment.find((e) => e.key === key)?.version);
    const line = (i) => {
        const flip = () => setOn({ ...on, ...Object.fromEntries((together && pair.includes(i) ? pair : [i]).map((x) => [x.key, !on[i.key]])) });
        return (window.SP_REACT.createElement(Gear, { key: i.key, name: i.name, picked: on[i.key], onPick: can(i) ? flip : undefined, onOpen: can(i) ? flip : undefined, version: i.gone ? `${plain(i.version)}, removed since` : now(i.key) === i.version ? `${plain(i.version)}, the saved copy` : `${plain(now(i.key))} → ${plain(i.version)}`, note: !i.have ? "There is no copy of this one" : can(i) ? null : "Upkeep can only do this one in Bazzite's Game Mode. The steps are under Do it yourself." }));
    };
    const same = save.items.length - diff.length;
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Save point" }),
        window.SP_REACT.createElement("div", { className: "say" }, day(save.time)),
        window.SP_REACT.createElement("div", { className: "d" }, [save.why, ...save.notes.slice(0, 1)].join(". ")),
        !diff.length && window.SP_REACT.createElement("div", { className: "line pad" }, "Everything in it is the way it is now, so there is nothing to go back to."),
        diff.length > 0 && (window.SP_REACT.createElement(Btn, { first: true, main: true, off: !keys.length, title: `Go back (${keys.length})`, sub: "Saves what you have now first, so you can undo it", onPress: () => nav.go({
                name: "confirm", title: `Go back to ${when(save.time)}?`, steps: s.happens[on.steam ? "steam" : "load"], words: ["load", save.id, ...keys],
            }) })),
        diff.length > 0 && window.SP_REACT.createElement(Sec, { title: "Choose what goes back" }),
        together && (window.SP_REACT.createElement("div", { className: "pair" },
            window.SP_REACT.createElement("div", { className: "k warn" }, "These two move together"),
            pair.map(line))),
        diff.filter((i) => !together || !pair.includes(i)).map(line),
        same > 0 && window.SP_REACT.createElement("div", { className: "d pad" }, `${same} ${same === 1 ? "part is" : "parts are"} the same as now`)));
};
const Manual = ({ nav, s, page }) => {
    const m = s.manual.find((x) => x.id === page.id);
    if (!m)
        return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Top, { title: "Do it yourself" }),
            window.SP_REACT.createElement("div", { className: "d" }, `What Upkeep can't undo by itself, with the steps for ${s.os_name}.`),
            s.manual.map((x, n) => (window.SP_REACT.createElement(Btn, { key: x.id, row: true, first: n === 0, title: x.title, onPress: () => nav.go({ name: "manual", id: x.id }) })))));
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Do it yourself" }),
        window.SP_REACT.createElement(Card, { title: "What went wrong", stop: true, first: true },
            window.SP_REACT.createElement("div", { className: "v" }, m.title),
            window.SP_REACT.createElement("div", { className: "d" }, m.wrong)),
        window.SP_REACT.createElement(Card, { title: "Can Upkeep undo it?", stop: true }, m.why),
        m.steps.length > 0 && window.SP_REACT.createElement(Sec, { title: "What you can do" }),
        m.steps.map((step, n) => (window.SP_REACT.createElement(Steps, { key: n, from: n + 1, steps: [step.text], cmd: step.cmd }))),
        window.SP_REACT.createElement("div", { className: "d foot" }, m.tested)));
};
const Broken = ({ nav, s }) => {
    const [on, setOn] = SP_REACT.useState(() => Object.fromEntries(s.reported.map((k) => [k, true])));
    const shown = tellable(s);
    const keys = [...shown.map((e) => e.key), "other"].filter((k) => on[k]);
    const flip = (k) => () => setOn({ ...on, [k]: !on[k] });
    const send = (...words) => () => {
        ask(...words);
        nav.home();
    };
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Not working?" }),
        window.SP_REACT.createElement("div", { className: "d" }, "Some plugins break without leaving an error. Turn on the ones that look broken to you."),
        shown.map((e, n) => (window.SP_REACT.createElement(Toggle, { key: e.key, first: n === 0, title: e.name, on: !!on[e.key], onPress: flip(e.key) }))),
        window.SP_REACT.createElement(Toggle, { title: "Something else", sub: "Outside Decky", on: !!on.other, onPress: flip("other") }),
        window.SP_REACT.createElement(Btn, { main: true, off: !keys.length, title: "Look for the cause", onPress: send("report", ...keys) }),
        s.reported.length > 0 && window.SP_REACT.createElement(Btn, { title: "Everything works again", onPress: send("good") })));
};
const Confirm = ({ nav, page }) => (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
    window.SP_REACT.createElement(Top, { title: "Ready?" }),
    window.SP_REACT.createElement("div", { className: "say" }, page.title),
    page.warn && (window.SP_REACT.createElement("div", { className: "card alarm" },
        window.SP_REACT.createElement("div", { className: "k bad" }, "Careful"),
        page.warn)),
    window.SP_REACT.createElement(Steps, { steps: page.steps ?? [] }),
    window.SP_REACT.createElement(Btn, { first: !page.warn, main: !page.warn, title: "Go ahead", onPress: () => {
            ask(...(page.words ?? []));
            nav.home();
        } }),
    window.SP_REACT.createElement(Btn, { first: !!page.warn, title: "Not now", onPress: nav.back })));
const Pick = ({ nav, page }) => (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
    window.SP_REACT.createElement(Top, { title: page.title ?? "Pick one" }),
    page.options?.map((o) => (window.SP_REACT.createElement(Btn, { key: o.value, row: true, first: o.value === page.now, title: o.label, right: o.value === page.now ? "Now" : "", onPress: () => {
            page.pick?.(o.value);
            nav.back();
        } })))));
const DOING = {
    done: ["Done", "ok"], error: ["Failed", "fail"], skipped: ["Skipped", "off"], waiting: ["Waiting", "off"], working: ["Working", "evasion"],
};
function useSeconds() {
    const [, again] = SP_REACT.useState(0);
    SP_REACT.useEffect(() => {
        const t = setInterval(() => again((n) => n + 1), 1000);
        return () => clearInterval(t);
    }, []);
}
const Working = ({ p, s }) => {
    useSeconds();
    const left = Math.ceil((ms(s?.watch?.until) - Date.now()) / 1000);
    const secs = Math.max(0, Math.floor((Date.now() - (p ? ms(p.started) : live.asked)) / 1000));
    const watching = !!p && left > 0;
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: TAGLINE, right: "" }),
        watching ? (window.SP_REACT.createElement(Banner, { phase: "evasion", small: "seconds", right: String(left) })) : (window.SP_REACT.createElement(Banner, { phase: "evasion", word: p?.kind === "update" ? "UPDATING" : "WORKING", right: `${Math.floor(secs / 60)}:${two(secs % 60)}` })),
        window.SP_REACT.createElement("div", { className: "say" }, watching ? `${s?.watch?.text}.` : p ? "Don't turn the PC off." : "Starting..."),
        window.SP_REACT.createElement("div", { className: "line" }, watching ? "Watching for new crashes." : "Decky may restart on the way. This menu closes then, but the work goes on."),
        watching && s && window.SP_REACT.createElement(Radar, { s: s }),
        p?.items.map((i, n) => {
            const [word, color] = DOING[i.state] ?? ["", "off"];
            const busy = i.state === "working";
            return (window.SP_REACT.createElement(Spot, { key: i.key, className: "work", first: n === 0, style: { color: tint(color) } },
                window.SP_REACT.createElement("i", { className: busy ? "blink" : ["done", "error"].includes(i.state) ? "full" : "" }),
                window.SP_REACT.createElement("span", { className: "name" }, i.name),
                window.SP_REACT.createElement("span", null, busy && i.percent != null ? `${i.percent}%` : word),
                busy && (window.SP_REACT.createElement("div", { className: "track" },
                    window.SP_REACT.createElement("div", { className: i.percent == null ? "slide" : "", style: i.percent == null ? undefined : { width: `${i.percent}%` } }))),
                i.detail && window.SP_REACT.createElement("div", { className: "d" }, i.detail)));
        })));
};

const FREQUENCIES = [
    { value: "daily", label: "Every day" }, { value: "every_other_day", label: "Every other day" }, { value: "weekly", label: "Every week" },
    { value: "manual", label: "Only when I say so" },
];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d) => ({ value: d.slice(0, 3), label: d }));
const HOURS = Array.from({ length: 24 }, (_, h) => ({ value: h, label: `${two(h)}:00 (${h % 12 || 12} ${h < 12 ? "AM" : "PM"})` }));
const MINUTES = [0, 15, 30, 45].map((m) => ({ value: m, label: m ? `${m} past` : "On the hour" }));
const WHAT = [["UPDATE_DECKY", "Decky"], ["UPDATE_PLUGINS", "Decky plugins"], ["UPDATE_FLATPAKS", "Apps"], ["UPDATE_SYSTEM", "System"]];
let saving = null;
const Settings = ({ nav, s }) => {
    const { setup } = nav;
    const [plan, setPlan] = SP_REACT.useState(undefined);
    SP_REACT.useEffect(() => {
        (saving ?? getSchedule()).then(setPlan, (e) => (failed(e), setPlan(null)));
    }, []);
    const choose = (title, options, key, first = false) => (window.SP_REACT.createElement(Btn, { row: true, first: first, title: title, right: options.find((o) => o.value === plan[key])?.label ?? String(plan[key]), onPress: () => nav.go({
            name: "pick", title, options, now: plan[key],
            pick: (value) => {
                const x = { ...plan, [key]: value };
                saving = setSchedule(x.frequency, x.hour, x.minute, x.weekday);
                saving.catch((e) => (failed(e), tell({ ok: false, message: "The schedule couldn't be saved." }))).then(() => (saving = null));
            },
        }) }));
    const flip = (k) => () => nav.save(setSwitch(k, !setup.switches[k]));
    if (plan === undefined)
        return window.SP_REACT.createElement(Top, { title: "Settings" });
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Settings" }),
        window.SP_REACT.createElement(Sec, { title: "Update by itself" }),
        plan && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            choose("How often", FREQUENCIES, "frequency", true),
            plan.frequency === "weekly" && choose("Day", DAYS, "weekday"),
            plan.frequency !== "manual" && choose("Hour", HOURS, "hour"),
            plan.frequency !== "manual" && choose("Minute", MINUTES, "minute"),
            window.SP_REACT.createElement("div", { className: "d pad" }, plan.frequency === "manual"
                ? "Upkeep only updates when you press a button. It still watches for trouble."
                : `Next time: ${plan.next_run ? when(plan.next_run) : "not planned yet"}. It waits while a game is open.`))),
        WHAT.map(([k, name]) => (window.SP_REACT.createElement(Toggle, { key: k, title: name, on: setup.switches[k], onPress: flip(k) }))),
        window.SP_REACT.createElement(Toggle, { title: "Sleep again afterwards", sub: "If the PC woke up just to update", on: setup.switches.SLEEP_AFTER_WAKE, onPress: flip("SLEEP_AFTER_WAKE") }),
        window.SP_REACT.createElement(Sec, { title: "Rescue screen" }),
        window.SP_REACT.createElement("div", { className: "d pad" }, "A full screen version that works without Decky. Upkeep opens it when Decky is down."),
        s.rescue ? (window.SP_REACT.createElement(Toggle, { title: "Open it by itself", on: setup.switches.RESCUE_SCREEN, onPress: flip("RESCUE_SCREEN") })) : setup.rescue ? (window.SP_REACT.createElement(AddRescue, { path: setup.rescue })) : (window.SP_REACT.createElement("div", { className: "d warn pad" }, "It isn't installed. Run install.sh again in Desktop Mode.")),
        window.SP_REACT.createElement(Sec, { title: "This panel" }),
        window.SP_REACT.createElement(Toggle, { title: "Plain look", sub: "No moving parts and no scan lines", on: setup.plain, onPress: () => nav.save(setPlain(!setup.plain)) }),
        window.SP_REACT.createElement(Btn, { row: true, title: "Which system", right: SYSTEM[setup.distro], onPress: () => nav.go({ name: "setup" }) }),
        window.SP_REACT.createElement(Btn, { row: true, title: "Last report", right: live.report ? day(live.report.generated) : "None yet", onPress: () => nav.go({ name: "report" }) }),
        window.SP_REACT.createElement("div", { className: "d pad" }, `${APP_NAME} ${s.version}`)));
};
const SetupPage = ({ nav, changing, wrong }) => {
    const { setup } = nav;
    const use = (d) => () => {
        nav.save(setDistro(d));
        nav.home();
    };
    if (wrong && setup.detected)
        return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Top, { title: "Are you sure?" }),
            window.SP_REACT.createElement("div", { className: "say" }, `This PC looks like ${SYSTEM[setup.detected]}.`),
            window.SP_REACT.createElement("div", { className: "line" }, `With ${SYSTEM[wrong]} picked, system updates use the wrong commands and fail.`),
            window.SP_REACT.createElement(Btn, { first: true, main: true, title: `Use ${SYSTEM[setup.detected]}`, onPress: use(setup.detected) }),
            window.SP_REACT.createElement(Btn, { title: `Use ${SYSTEM[wrong]} anyway`, onPress: use(wrong) })));
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: changing ? "System" : TAGLINE, right: changing ? undefined : "" }),
        !changing && (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement("div", { className: "say" }, `Welcome to ${APP_NAME}.`),
            window.SP_REACT.createElement("div", { className: "line" }, "It keeps Steam, Decky and your plugins up to date. When something breaks, it finds out what did it and puts it back."))),
        window.SP_REACT.createElement(Card, { title: "Which system is this?" }, setup.detected ? `It looks like ${SYSTEM[setup.detected]}.` : "Upkeep couldn't tell. Pick the one you installed."),
        ["bazzite", "steamos"].map((d) => (window.SP_REACT.createElement(Btn, { key: d, title: SYSTEM[d], first: d === (setup.detected ?? "bazzite"), main: d === setup.detected, right: changing && setup.distro === d ? "Now" : setup.detected === d ? "Found" : "", onPress: setup.detected && setup.detected !== d ? () => nav.go({ name: "setup", id: d }) : use(d) }))),
        window.SP_REACT.createElement("div", { className: "d foot" }, "Made for Bazzite. It is built to work on SteamOS too, but nobody has tested it there yet."),
        !setup.installed && window.SP_REACT.createElement(Missing, null)));
};
const Missing = () => (window.SP_REACT.createElement("div", { className: "card" },
    window.SP_REACT.createElement("div", { className: "k warn" }, "One part is missing"),
    "The upkeep script isn't installed. In Desktop Mode, run install.sh from the bazzite-upkeep folder."));
function change(r) {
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
const Problem = ({ i, first }) => {
    const [open, setOpen] = SP_REACT.useState(false);
    const lines = (i.log ?? "").split("\n");
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Spot, { className: "su", first: first },
            window.SP_REACT.createElement("b", null, i.name),
            window.SP_REACT.createElement("div", { className: "bad" }, i.problem),
            [i.reason, i.action && `${i.action} ${i.action_detail ?? ""}`, i.hint].map((t, n) => t && window.SP_REACT.createElement("div", { key: n, className: "d" }, t))),
        i.log && window.SP_REACT.createElement(Btn, { row: true, title: open ? "Hide the log" : "Show the log", onPress: () => setOpen(!open) }),
        open && lines.map((_, n) => n % 8 === 0 && window.SP_REACT.createElement(Spot, { key: n, className: "log" },
            window.SP_REACT.createElement("pre", null, lines.slice(n, n + 8).join("\n"))))));
};
const Rows = ({ title, rows, none }) => {
    const [all, setAll] = SP_REACT.useState(false);
    const top = rows.filter((r) => r.status !== "unchanged").slice(0, 6);
    const rest = rows.filter((r) => !top.includes(r));
    const one = (r, n) => {
        const [text, color] = change(r);
        return (window.SP_REACT.createElement(Spot, { key: n, className: "su" },
            window.SP_REACT.createElement("div", { className: "h" },
                window.SP_REACT.createElement("b", null, r.name),
                window.SP_REACT.createElement("span", { className: "how", style: { color: tint(color) } }, text)),
            r.note && window.SP_REACT.createElement("div", { className: "d" }, r.note)));
    };
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Sec, { title: title }),
        top.map(one),
        rest.length > 0 && (window.SP_REACT.createElement(Btn, { row: true, title: rest.some((r) => r.status !== "unchanged") ? `${rest.length} more` : `${rest.length} without changes`, right: all ? "Hide" : "Show", onPress: () => setAll(!all) })),
        all && rest.map(one),
        !rows.length && window.SP_REACT.createElement("div", { className: "d pad" }, none)));
};
const ReportPage = ({ nav }) => {
    const r = live.report;
    if (!r)
        return window.SP_REACT.createElement(Empty, { nav: nav, title: "Report", text: "No report yet. There is one after the first update." });
    return (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
        window.SP_REACT.createElement(Top, { title: "Report" }),
        window.SP_REACT.createElement("div", { className: "say" }, r.issues.length ? `${many(r.issues.length, "thing")} to look at` : r.partial ? "The updates you picked are in and working" : "Everything is updated and working"),
        window.SP_REACT.createElement("div", { className: "d" }, day(r.generated)),
        r.issues.map((i, n) => window.SP_REACT.createElement(Problem, { key: n, i: i, first: n === 0 })),
        window.SP_REACT.createElement(Rows, { title: "System and Decky", rows: r.system, none: "Nothing" }),
        window.SP_REACT.createElement(Rows, { title: "Plugins", rows: r.plugins, none: "No plugins installed" }),
        window.SP_REACT.createElement(Rows, { title: "Apps", rows: r.flatpaks, none: "No app updates" }),
        r.runtimes_updated > 0 && window.SP_REACT.createElement("div", { className: "d pad" }, `And ${many(r.runtimes_updated, "shared part")} that apps run on`),
        r.health.length > 0 && window.SP_REACT.createElement(Sec, { title: "Checked afterwards", right: r.health_checked ? clock(r.health_checked) : "" }),
        r.health.map((h, n) => (window.SP_REACT.createElement(Spot, { key: n, className: "su", style: { color: tint(h.state ?? (h.ok ? "ok" : "warn")) } }, h.text)))));
};

const SCREENS = {
    main: Situation, call: Call, evidence: Evidence, equipment: Equipment, item: Item, steam: SteamPage, decky: DeckyPage, rollback: Rollback,
    saves: Saves, save: SavePage, manual: Manual, broken: Broken, confirm: Confirm, pick: Pick, settings: Settings, report: ReportPage,
};
const MAIN = { name: "main" };
const place = { pages: [MAIN], left: 0 };
const Content = () => {
    const { status, notice, loaded } = useLive();
    const [setup, setSetup] = SP_REACT.useState(null);
    const [lost, setLost] = SP_REACT.useState(false);
    const [pages, setPages] = SP_REACT.useState(() => (Date.now() - place.left < 60000 ? place.pages : [MAIN]));
    const page = pages[pages.length - 1];
    const job = bigJob();
    const where = `${pages.length} ${page.name} ${page.id ?? ""}`;
    const screen = setup && !setup.done ? `first ${where}` : job || starting() ? "working" : where;
    SP_REACT.useEffect(() => {
        let tries = 0, gone = false, again;
        const get = () => getSetup().then((got) => gone || setSetup(got), (e) => (failed(e), gone || (++tries < 5 ? (again = setTimeout(get, 2000)) : setLost(true))));
        get();
        return () => void ((gone = true), clearTimeout(again));
    }, []);
    SP_REACT.useEffect(() => {
        place.pages = pages;
        return () => void (place.left = Date.now());
    }, [pages]);
    const turn = (next) => {
        tell(null);
        setPages(next);
    };
    const nav = {
        go: (p) => turn((all) => [...all.slice(0, -1), { ...all[all.length - 1], from: pressed.id }, p]),
        back: () => turn((all) => (all.length > 1 ? all.slice(0, -1) : all)),
        home: () => turn(() => [MAIN]),
        setup: setup,
        save: (change) => void change.then(setSetup, (e) => (failed(e), tell({ ok: false, message: "That couldn't be saved." }))),
    };
    const Now = SCREENS[page.name] ?? Situation;
    let inside;
    if (lost)
        inside = window.SP_REACT.createElement("div", { className: "say" }, "This panel's background part doesn't answer. Restart the PC. If that doesn't help, run install.sh again in Desktop Mode.");
    else if (!setup || !loaded)
        inside = window.SP_REACT.createElement("div", { className: "say" }, "One moment...");
    else if (!setup.done || page.name === "setup")
        inside = window.SP_REACT.createElement(SetupPage, { nav: nav, changing: setup.done, wrong: page.name === "setup" ? page.id : undefined });
    else if (screen === "working")
        inside = window.SP_REACT.createElement(Working, { p: job, s: status });
    else if (!setup.installed)
        inside = (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement(Top, { title: TAGLINE, right: "" }),
            window.SP_REACT.createElement(Missing, null)));
    else if (!status)
        inside = (window.SP_REACT.createElement(window.SP_REACT.Fragment, null,
            window.SP_REACT.createElement("div", { className: "say" }, "Nothing to show yet."),
            window.SP_REACT.createElement("div", { className: "line" }, "Upkeep takes its first look about two minutes after Steam starts.")));
    else
        inside = window.SP_REACT.createElement(Now, { nav: nav, s: status, page: page });
    return (window.SP_REACT.createElement(Skin, { plain: !!setup?.plain, screen: screen, back: page.from, onBack: pages.length > 1 && screen !== "working" ? nav.back : undefined },
        inside,
        notice && (window.SP_REACT.createElement("div", { className: "last" },
            window.SP_REACT.createElement(Note, { ok: notice.ok, text: notice.message })))));
};
function say(ok, message) {
    if (panelOpen())
        return tell({ ok, message });
    toaster.toast({ title: APP_NAME, body: message, onClick: () => DFL.Navigation.OpenQuickAccessMenu(DFL.QuickAccessTab.Decky) });
}
async function news({ action, status }) {
    try {
        if (action && Date.now() - ms(action.time) < 15 * 60000 && !(await wasSeen("action", action.time))) {
            await markSeen("action", action.time);
            if (action.action !== "scan" || !action.ok)
                say(action.ok, action.message);
            if (action.action === "update" && live.report)
                await markSeen("report", live.report.generated);
        }
        const trouble = status?.phase === "alert" ? `${status.verdict?.first} ${status.headline}` : null;
        if (trouble && !(await wasSeen("trouble", trouble))) {
            await markSeen("trouble", trouble);
            if (!panelOpen())
                say(false, `${status.headline}. Open me to fix it.`);
        }
        const report = jobRunning("update") ? null : live.report;
        const issues = report?.issues.filter((i) => i.phase !== "health") ?? [];
        if (issues.length && !(await wasSeen("report", report.generated))) {
            await markSeen("report", report.generated);
            say(false, issues.length === 1 ? `${issues[0].name}: ${issues[0].problem}` : `${issues.length} things in the last update need a look.`);
        }
    }
    catch (e) {
        failed(e);
    }
}
const Icon = () => (window.SP_REACT.createElement("svg", { viewBox: "0 0 24 24", width: "1em", height: "1em", fill: "none", stroke: "currentColor", strokeWidth: "2" },
    window.SP_REACT.createElement("circle", { cx: "12", cy: "12", r: "10" }),
    window.SP_REACT.createElement("circle", { cx: "12", cy: "12", r: "5" }),
    window.SP_REACT.createElement("path", { d: "M12,12L19,5" }),
    window.SP_REACT.createElement("circle", { cx: "7.5", cy: "9", r: "1.2", fill: "currentColor", stroke: "none" })));
var index = definePlugin(() => {
    const beat = () => void hello().catch(failed);
    beat();
    const heart = setInterval(beat, 5 * 60000);
    let line = Promise.resolve();
    begin((files) => void (line = line.then(() => news(files))));
    return {
        name: APP_NAME,
        titleView: (window.SP_REACT.createElement("div", { className: DFL.staticClasses.Title, style: { fontSize: 16, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" } }, APP_NAME)),
        content: window.SP_REACT.createElement(Content, null),
        icon: window.SP_REACT.createElement(Icon, null),
        onDismount() {
            clearInterval(heart);
            end();
        },
    };
});

export { index as default };
//# sourceMappingURL=index.js.map
