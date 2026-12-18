// The pieces every screen is made of: buttons, switches, the radar, the radio call. Original art, drawn as SVG.
import { Focusable } from "@decky/ui";
import { CSSProperties, FC, ReactNode, createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Health, Phase, Status } from "./api";

const G = "#63e0b0", DIM = "#92b8a9", AMBER = "#f5c046", ORANGE = "#ff9f43", RED = "#ff6a55";
export const COLOR: Record<string, string> = {
  clear: G, caution: AMBER, alert: RED, evasion: ORANGE, standby: DIM, ok: G, warn: AMBER, fail: RED, unknown: DIM, off: DIM,
};
export const WORD: Record<Phase, string> = { clear: "ALL CLEAR", caution: "CAUTION", alert: "ALERT", evasion: "EVASION", standby: "STANDBY" };

// Eight little bars that make the four corner brackets around what is selected
const bar = `linear-gradient(${G},${G})`;
const corners =
  `background-image:${Array(8).fill(bar).join(",")};background-repeat:no-repeat;` +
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

/** The button that was pressed last, so that coming back to a page puts the cursor on it again. By its name, or by
 *  the `id` it was given when its name changes with what it shows ("See 2 updates"). */
export const pressed = { id: "" };
const Cursor = createContext<{ back?: string; free: () => boolean; leaving: () => void }>({ free: () => false, leaving: () => {} });

/** A button's id as a class name, to find it on the page again. (An id has spaces and more in it.) */
function mark(id?: string) {
  if (!id) return "";
  let h = 5381;
  for (let i = 0; i < id.length; i++) h = ((h * 33) ^ id.charCodeAt(i)) >>> 0;
  return `at-${h.toString(36)}`;
}

/** The frame around every screen. `screen` is another text for every other page, `back` the button to come back to. */
export const Skin: FC<{ plain: boolean; screen: string; back?: string; onBack?: () => void; children: ReactNode }> = ({
  plain, screen, back, onBack, children,
}) => {
  const root = useRef<HTMLDivElement>(null);
  const shown = useRef("");
  useEffect(() => void (shown.current = screen), [screen]);
  // A new page starts at its top. Coming back, the cursor scrolls to the button it goes to.
  useLayoutEffect(() => {
    for (let e = root.current?.parentElement; e && !back; e = e.parentElement) e.scrollTop = 0;
  }, [screen]);
  // A page that is already there keeps its cursor, so a new button can't slip under your thumb.
  const free = () => shown.current !== screen || !root.current?.querySelector(".f.gpfocus");
  // A button that did its job often goes away ("It works for me"), and the cursor would go with it: the controller
  // then moves nothing until the menu is closed and opened again. Every stop says so when it is taken off the
  // screen. If the cursor was in the panel then and is nowhere at all a moment later (not on something else:
  // you may have moved it out yourself), it is put on the button you came from, or on the page's first stop.
  const mending = useRef(false);
  const target = useRef(back);
  target.current = back;
  const leaving = () => {
    const r = root.current;
    if (mending.current || !r || !r.contains(r.ownerDocument.activeElement)) return;
    mending.current = true;
    setTimeout(() => {
      mending.current = false;
      const now = root.current, doc = now?.ownerDocument, at = doc?.activeElement;
      if (!now || !doc || (at && at !== doc.body)) return; // Steam found a place for it, or the menu is closed
      const stops = [...now.querySelectorAll<HTMLElement>(".f")], want = mark(target.current);
      (stops.find((e) => want && e.classList.contains(want)) ?? stops.find((e) => e.classList.contains("f1")) ?? stops[0])?.focus();
    }, 50);
  };
  return (
    <div ref={root} className={`bul ${plain ? "" : "scan moves"}`}>
      <style>{CSS}</style>
      <Cursor.Provider value={{ back, free, leaving }}>
        {/* B goes back one page. Without onBack it is left to Decky, which goes back to its list. */}
        <Focusable key={screen} noFocusRing {...({ autoFocus: true, focusableIfEmpty: true } as object)} {...(onBack ? { onCancelButton: onBack } : {})}>
          {children}
        </Focusable>
      </Cursor.Provider>
    </div>
  );
};

// ---------------------------------------------------------------- what you can select

type Press = {
  onPress?: () => void; first?: boolean; title?: string; id?: string; className?: string; style?: CSSProperties; ok?: string; children: ReactNode;
};

/** Anything the controller can land on. With nothing to press it is still a stop, so long text can be scrolled. */
export const Spot: FC<Press> = ({ onPress, first, title, id = title, className, style, ok, children }) => {
  const { back, free, leaving } = useContext(Cursor);
  const [auto] = useState(() => (back ? back === id : !!first) && free());
  // Said while this stop is still on the screen, which is when it can still be seen to hold the cursor.
  useLayoutEffect(() => leaving, []);
  const press = () => {
    pressed.id = id ?? "";
    onPress?.();
  };
  return (
    <Focusable
      className={`f ${first ? "f1" : ""} ${mark(id)} ${className ?? ""}`}
      style={style}
      noFocusRing
      {...({ focusable: true, autoFocus: auto } as object)}
      {...(onPress ? { onActivate: press, onOKActionDescription: ok ?? "Select" } : {})}
    >
      {children}
    </Focusable>
  );
};

export const Btn: FC<{
  title: string; sub?: string | null; onPress: () => void; main?: boolean; row?: boolean; best?: boolean; right?: string; off?: boolean; first?: boolean;
  id?: string;
}> = ({ title, sub, onPress, main, row, best, right, off, first, id }) => (
  <Spot first={first} title={title} id={id} className={`b ${main ? "main" : ""} ${row ? "row" : ""} ${off ? "no" : ""}`} onPress={off ? () => {} : onPress}>
    <div>
      {best && <span className="best">BEST FIX</span>}
      <div className="lb">{title}</div>
      {sub && <div className="d">{sub}</div>}
    </div>
    {right && <span className="rt">{right}</span>}
    {row && <i className="go" />}
  </Spot>
);

export const Toggle: FC<{ title: string; sub?: string | null; on: boolean; onPress: () => void; first?: boolean }> = ({ title, sub, on, onPress, first }) => (
  <Spot className="b row" onPress={onPress} first={first} title={title} ok={on ? "Turn off" : "Turn on"}>
    <div>
      <div className="lb">{title}</div>
      {sub && <div className="d">{sub}</div>}
    </div>
    <span className={`sw ${on ? "on" : ""}`} role="switch" aria-checked={on} aria-label={title} />
  </Spot>
);

/** One line of equipment: press the name for its page, or the switch beside it to pick it. */
export const Gear: FC<{ name: string; version: string; tags?: [string, string][]; note?: string | null; onOpen?: () => void; picked?: boolean; onPick?: () => void }> = ({
  name, version, tags = [], note, onOpen, picked, onPick,
}) => (
  <Focusable className="eq" flow-children="row">
    <Spot className="what" onPress={onOpen} title={name} ok="Open">
      <div>
        <b>{name}</b> <span className="ver">{version}</span>
      </div>
      {tags.length > 0 && (
        <div className="tags">
          {tags.map(([text, color]) => (
            <span key={text} className="tg" style={{ color: COLOR[color] }}>{text}</span>
          ))}
        </div>
      )}
      {note && <div className="d">{note}</div>}
    </Spot>
    {onPick && (
      <Spot className="pick" onPress={onPick} ok={picked ? "Leave out" : "Pick"}>
        <span className={`sw ${picked ? "on" : ""}`} role="switch" aria-checked={!!picked} aria-label={name} />
      </Spot>
    )}
  </Focusable>
);

export const Sec: FC<{ title: string; right?: string }> = ({ title, right }) => (
  <div className="k sec">
    <span>{title}</span>
    {right && <i>{right}</i>}
  </div>
);

export const Card: FC<{ title: string; children: ReactNode; stop?: boolean; first?: boolean }> = ({ title, children, stop, first }) => {
  const inside = (
    <>
      <div className="k">{title}</div>
      {children}
    </>
  );
  return stop ? <Spot className="card" first={first}>{inside}</Spot> : <div className="card">{inside}</div>;
};

/** Numbered steps, or one of them with the command that goes with it. */
export const Steps: FC<{ steps: string[]; from?: number; cmd?: string }> = ({ steps, from = 1, cmd }) => (
  <Spot className="steps">
    {steps.map((text, n) => (
      <div key={n}>
        <i>{from + n}</i>
        {text}
        {cmd && <code>{cmd}</code>}
      </div>
    ))}
  </Spot>
);

export const Note: FC<{ ok: boolean; text: string }> = ({ ok, text }) => (
  <Spot className="note" style={{ color: ok ? G : AMBER }}>
    <Shape phase={ok ? "clear" : "caution"} />
    <div>{text}</div>
  </Spot>
);

// ---------------------------------------------------------------- drawings

export const Shape: FC<{ phase: Phase }> = ({ phase }) => (
  <svg viewBox="0 0 28 28" aria-hidden="true">
    {phase === "clear" ? (
      <circle cx="14" cy="14" r="9" />
    ) : (
      <path d={{ caution: "M14,3 26,24H2Z", alert: "M14,1 27,14 14,27 1,14Z", evasion: "M9,2H19L26,9V19L19,26H9L2,19V9Z", standby: "M3,3H25V25H3Z" }[phase]} />
    )}
  </svg>
);

/** Squeezed to the width it has in a narrow font, in case Steam doesn't have one. */
const fit = (text: string, perLetter: number) => ({ textLength: text.length * perLetter, lengthAdjust: "spacingAndGlyphs" });
const Word: FC<{ text: string }> = ({ text }) => (
  <svg className="word" viewBox={`0 0 ${text.length * 16.8} 32`} preserveAspectRatio="xMinYMid meet" role="img" aria-label={text}>
    <text y="26.5" {...fit(text, 16.8)}>{text}</text>
  </svg>
);

export const Banner: FC<{ phase: Phase; word?: string; small?: string; right: string }> = ({ phase, word, small, right }) => (
  <div className="ban" style={{ color: COLOR[phase] }}>
    <div className={phase === "alert" || phase === "evasion" ? "blink" : ""}>
      <Shape phase={phase} />
    </div>
    <Word text={word ?? WORD[phase]} />
    <span className="bt">
      {small && <small>{small}</small>}
      {right}
    </span>
  </div>
);

export const Bars: FC<{ n: number }> = ({ n }) => (
  <span className="bars" aria-hidden="true">
    {[0, 1, 2, 3, 4].map((i) => (
      <i key={i} className={i < n ? "on" : ""} />
    ))}
  </span>
);

const at = (cx: number, cy: number, r: number, deg: number) => [cx + r * Math.cos((deg * Math.PI) / 180), cy + r * Math.sin((deg * Math.PI) / 180)];

/** Every part of the PC: plugins in the middle, Decky and Steam around them, the system outside. */
export const Radar: FC<{ s: Status }> = ({ s }) => {
  const [cx, cy] = [138, 92];
  const broken = new Set(s.broken.map((b) => b.key));
  const kinds = new Set(s.broken.map((b) => b.kind));
  const cause = s.verdict?.cause;
  const hot = COLOR[s.phase];
  const grid = useMemo(() => {
    let d = "";
    for (let x = 18; x < 276; x += 24) d += `M${x},0V184`;
    for (let y = 20; y < 184; y += 24) d += `M0,${y}H276`;
    return d;
  }, []);
  const parts: [string, number, number, boolean][] = [
    ["STEAM", 60, -38, cause === "steam" || cause === "pair"],
    ["DECKY", 39, 24, cause === "decky" || cause === "pair" || kinds.has("menu") || kinds.has("service")],
    [(s.os_name || "System").toUpperCase(), 82, 152, cause === "system"],
  ];
  return (
    <svg viewBox="0 0 276 184" role="img" aria-label={`Radar: Steam, Decky and ${s.equipment.length} plugins`}
      style={{ width: "100%", border: "1px solid var(--ln2)", background: "#04100c", margin: "10px 0" }}>
      <path d={grid} stroke="#0c2a21" fill="none" />
      {[82, 60, 39].map((r) => (
        <circle key={r} cx={cx} cy={cy} r={r} stroke="#235444" fill="none" />
      ))}
      <g className="sweep" style={{ transformOrigin: `${cx}px ${cy}px` }}>
        <path d={`M${cx},${cy}L${cx},${cy - 82}A82,82 0 0 0 ${at(cx, cy, 82, -118).join(",")}Z`} fill={G} fillOpacity=".08" />
        <path d={`M${cx},${cy}V${cy - 82}`} stroke={G} strokeOpacity=".75" strokeWidth="1.2" />
      </g>
      {s.equipment.map((e, i) => {
        const [x, y] = at(cx, cy, 33 * Math.sqrt((i + 0.5) / s.equipment.length), i * 137.508);
        return broken.has(e.key) ? (
          <path key={e.key} d={`M${x},${y - 5}l5,5l-5,5l-5,-5z`} fill={hot} />
        ) : e.off ? (
          <rect key={e.key} x={x - 2} y={y - 2} width="4" height="4" fill="none" stroke={DIM} />
        ) : (
          <circle key={e.key} cx={x} cy={y} r="2.3" fill={COLOR[e.state]} />
        );
      })}
      {parts.map(([name, r, deg, bad]) => {
        const [x, y] = at(cx, cy, r, deg);
        const left = deg > 90;
        return (
          <g key={name} fill={bad ? hot : G}>
            {bad ? <path d={`M${x},${y - 7.5}l7.6,13h-15.2z`} /> : <rect x={x - 4} y={y - 4} width="8" height="8" />}
            <text x={left ? x - 10 - name.length * 6.6 : x + 12} y={y + 4} {...fit(name, 6.6)} fill={bad ? hot : DIM}
              style={{ font: "700 12px var(--c)" }}>{name}</text>
          </g>
        );
      })}
    </svg>
  );
};

const scan = Array.from({ length: 37 }, (_, n) => `M0,${n * 3 + 1}H96`).join("");

/** The voice on the radio. */
export const Operator: FC<{ talking: boolean }> = ({ talking }) => (
  <svg className={`face ${talking ? "talking" : ""}`} viewBox="0 0 96 112" aria-hidden="true">
    {[
      ["M0,0H96V112H0Z", "#0b2a20"], ["M0,84 22,70 30,0H66L74,70 96,84V112H0Z", "#0f3a2c"], ["M4,112 12,90 34,80H62L84,90 92,112Z", "#2f8a6b"],
      ["M48,80H62L84,90 92,112H48Z", "#256f56"], ["M34,80 48,96 62,80 58,70H38Z", "#17513e"], ["M38,60H58V76L48,86 38,76Z", "#48b48d"],
      ["M28,34 33,18H63L68,34 66,54 56,68H40L30,54Z", "#6fdcb1"], ["M48,18H63L68,34 66,54 56,68H48Z", "#4fbd94"],
      ["M25,30 30,12 40,6H58L67,12 71,30 60,25H36Z", "#1d6a52"], ["M48,6H58L67,12 71,30 60,25H48Z", "#175441"],
      ["M27,33H69L66,44H52L48,40 44,44H30Z", "#06120e"], ["M31,35.5H45L43,41H33Z", "#e6fff5"], ["M51,35.5H65L63,41H53Z", "#a9f0d3"],
      ["M47,44 45,52H51Z", "#3a9c79"],
    ].map(([d, fill]) => (
      <path key={d} d={d} fill={fill} />
    ))}
    <rect className="mouth" x="42" y="58" width="13" height="2.6" fill="#0c3527" />
    <path d="M21,33h8v17h-8zM67,33h8v17h-8zM37,61h6v4h-6z" fill="#0a2019" />
    <path d="M25,34C24,-2 72,-2 71,34" fill="none" stroke="#0a2019" strokeWidth="3.5" />
    <path d="M25,49C26,62 33,64 40,63" fill="none" stroke="#0a2019" strokeWidth="2.5" />
    <path d={scan} stroke="#020907" strokeOpacity=".35" />
  </svg>
);

/** The four layers of the PC, with the one to look at in red. */
export const Stack: FC<{ bad: string | null }> = ({ bad }) => (
  <svg className="face" viewBox="0 0 96 112" aria-hidden="true">
    <path d="M0,0H96V112H0Z" fill="#0b2a20" />
    <path d="M0,112 48,40 96,112Z" fill="#0f3a2c" />
    {[["system", 82], ["steam", 62], ["decky", 42], ["plugin", 22]].map(([name, top]) => {
      const y = top as number;
      const hot = name === bad;
      const [face, left, right, edge] = hot ? ["#ff6f5a", "#b5341f", "#8f2514", "#ffd0c7"] : ["#1f7358", "#134c3a", "#0e3a2c", "#4fbd94"];
      return (
        <g key={name}>
          <path d={`M14,${y}V${y + 8}L48,${y + 24}V${y + 16}Z`} fill={left} />
          <path d={`M82,${y}V${y + 8}L48,${y + 24}V${y + 16}Z`} fill={right} />
          <path d={`M48,${y - 16} 82,${y} 48,${y + 16} 14,${y}Z`} fill={face} stroke={edge} strokeWidth={hot ? 1.4 : 0.8} />
          {hot && <path className="blink" d={`M45.6,${y - 9}h4.8l-1,9.5h-2.8zM46,${y + 3}h4v4h-4z`} fill="#2a0903" />}
        </g>
      );
    })}
    <path d={scan} stroke="#020907" strokeOpacity=".35" />
  </svg>
);

const ON: Record<string, string> = {
  "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g",
};

/** Seven-segment digits. */
export const Lcd: FC<{ text: string; color?: string }> = ({ text, color = G }) => {
  const h = 1.9, g = 0.7, [w, t] = [18, 32];
  const across = (x: number, y: number) => {
    const [a, b] = [x + h + g, x + w - h - g];
    return `M${a},${y}L${a + h},${y - h} ${b - h},${y - h} ${b},${y} ${b - h},${y + h} ${a + h},${y + h}Z`;
  };
  const down = (x: number, y0: number, y1: number) => {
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
    const seg: Record<string, string> = {
      a: across(x, h), g: across(x, t / 2), d: across(x, t - h), f: down(x + h, h, t / 2), b: down(x + w - h, h, t / 2),
      e: down(x + h, t / 2, t - h), c: down(x + w - h, t / 2, t - h),
    };
    for (const k in seg) (ON[ch] ?? "").includes(k) ? (lit += seg[k]) : (dark += seg[k]);
    x += w + 4;
  }
  return (
    <svg className="lcd" viewBox={`-4 -1 ${x + 2} ${t + 2}`} role="img" aria-label={text}>
      <g transform="skewX(-6)">
        <path d={dark} fill="#0e2c22" />
        <path d={lit} fill={color} />
      </g>
    </svg>
  );
};

/** Words that appear as if somebody is saying them. */
export const Talk: FC<{ text: string; still: boolean; onDone: (done: boolean) => void }> = ({ text, still, onDone }) => {
  const [n, setN] = useState(still ? text.length : 0);
  useEffect(() => {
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
  // The rest is there but invisible, so the buttons under it don't move
  return (
    <div aria-label={text}>
      {text.slice(0, n)}
      <span style={{ opacity: 0 }}>{text.slice(n)}</span>
    </div>
  );
};

export const tint = (state: Health | string) => COLOR[state] ?? DIM;
