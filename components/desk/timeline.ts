/* The desk's timing without three.js: the scroll DeskHero pins against
   and the power-on that follows the preloader. Kept apart from beats.ts so
   the page's first bundle doesn't carry three.js. */

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
export const ease = (v: number) => {
  const t = clamp01(v);
  return t * t * (3 - 2 * t);
};

/* The tour's scroll, in screens (stage heights) from the top of the pin:
   a short lead-in, about half a screen to the first monitor, a stop of one
   wheel notch at each monitor (CSS px, so it doesn't grow with the screen;
   a gentle swipe on phones), about 0.38 screens between monitors, then the
   pull-back with About rising over it for the last screen. No snapping. */
/** Scroll before the camera leaves the opening view. */
export const TOUR_START = 0.04;
const APPROACH = 0.48;
const TRAVEL = 0.38;
/** One wheel notch at each monitor (desktop), in CSS px. */
const HOLD_PX = 110;
/** Phones: a share of the screen, so a gentle swipe still reads it. */
const HOLD_PHONE = 0.12;
/** About starts rising this soon after the camera leaves the last monitor,
 *  so the pull-back and its entrance happen together. Its lead-in shade
 *  (34svh, globals.css) stays below the screen during the last stop. */
const RISE_DELAY = 0.3;

export interface Timeline {
  /** Each monitor's stop, [start, end] in screens. */
  holds: [number, number][];
  /** The middle of the first stop: where the #showcase anchor lands. */
  firstWork: number;
  /** Where About starts rising. */
  aboutRise: number;
  /** The pin's length: one screen after About starts rising, so About
   *  then fills it. */
  end: number;
}

/** The tour's timing for a stage `height` CSS px tall. */
export function tourTimeline(height: number, phone: boolean): Timeline {
  const hold = phone ? HOLD_PHONE : HOLD_PX / Math.max(1, height);
  const holds: [number, number][] = [];
  let at = TOUR_START + APPROACH;
  for (let i = 0; i < 3; i++) {
    holds.push([at, at + hold]);
    at += hold + TRAVEL;
  }
  const aboutRise = holds[2][1] + RISE_DELAY;
  return { holds, firstWork: (holds[0][0] + holds[0][1]) / 2, aboutRise, end: aboutRise + 1 };
}

/* The handover, in seconds from the moment the preloader's bars start to
   come away (Preloader sets `handover.start`; DeskModel and the preloader's
   line drawing both read the clock below, so they stay in step):
   - 0-0.8   the bars pull apart over the dark room; the drawing's lines sit
             exactly on the desk (same camera) and brighten;
   - 0.5-1.4 the room lights come up under the lines while they dissolve
             part by part, desk first; the drawn LED strip gives way to the
             real LED sweep at the same pixels; the screens power on left,
             centre, right where their outlines were. */
export const INTRO_END = 1.65;

/** Shared between the preloader and the desk: when the handover started
 *  (performance.now()), and whether the preloader carried the name into
 *  the hero heading (DeskHero then leaves the heading alone). */
export const handover: { start: number | null; name: boolean } = { start: null, name: false };

/** The scene's power-on at `seconds` into the handover (null: not revealed
 *  yet, so the room is dark). */
export function introAt(seconds: number | null) {
  const s = seconds ?? 0;
  const ramp = (start: number, length: number) => clamp01((s - start) / length);
  const screens = [0, 1, 2].map((i) => {
    const r = ramp(0.84 + i * 0.15, 0.26);
    // A short stutter as each panel catches, then a clean ramp.
    const flicker = r > 0.06 && r < 0.42 && Math.sin(s * 96 + i * 2.3) < -0.15 ? 0.3 : 1;
    return ease(r) * flicker;
  });
  return {
    sweep: seconds === null ? 0 : ease(ramp(0.5, 0.6)),
    screens,
    room: 0.05 + 0.95 * ease(ramp(0.55, 0.85)),
    done: s >= INTRO_END,
  };
}

/** The drawing's side of the handover: how bright its lines are (0-1 on
 *  top of the settled level), and each part's opacity, parts dissolving in
 *  drawing order (desk first) as the surfaces light up under them. */
export function outlineAt(seconds: number, part: number) {
  return {
    bright: ease((seconds - 0.25) / 0.3),
    opacity: 1 - ease((seconds - 0.62 - part * 0.065) / 0.42),
  };
}
