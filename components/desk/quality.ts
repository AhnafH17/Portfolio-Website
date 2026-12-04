/* The desk's render budget. The look (lights, halos, environment) is fixed
   for the session the moment the canvas mounts: switching it later rebuilt
   every shader mid-scroll (a 2-3 s freeze). What adapts at runtime is the
   render scale while the camera moves, and, as a last resort, an even
   half-rate cadence (see DeskCanvas's FramePacer). */

export type DeskQuality = 'full' | 'light';

export const DESK_BUDGETS = {
  full: { dpr: 2, environment: 256 },
  // Phones read the monitor UIs at their holds; below ~1.6x the text goes soft.
  light: { dpr: 1.6, environment: 64 },
} satisfies Record<DeskQuality, { dpr: number; environment: number }>;

/** Render scale while moving, as a fraction of the resting pixel ratio.
 *  Pinned at 1: lowering it blurred the monitor text for the whole camera
 *  move. A device that can't keep up falls to an even half rate instead
 *  (FramePacer), so the screens stay sharp at all times. */
export const MOVE_SCALE_FLOOR = 1;
export const MOVE_SCALE_STEPS = [1] as const;
/** The resting pixel ratio comes back this long after the camera stops. */
export const SETTLE_MS = 220;
/** GPU time a full-scale frame may take before scale drops (ms). */
export const FRAME_GPU_BUDGET = 9;

/** The resting pixel ratio for a feature set. */
export const restDpr = (quality: DeskQuality) => Math.min(Math.max(1, devicePixelRatio || 1), DESK_BUDGETS[quality].dpr);

/** The move scale to start from, given a measured full-scale frame (ms). */
export function startScale(frameMs: number) {
  if (!(frameMs > 0)) return 1;
  // GPU cost follows pixel count, so scale with the square root.
  const want = Math.sqrt(FRAME_GPU_BUDGET / frameMs);
  return MOVE_SCALE_STEPS.find((s) => s <= want) ?? MOVE_SCALE_FLOOR;
}

export function deskDevicePreferences() {
  const hints = navigator as Navigator & { deviceMemory?: number; connection?: { saveData?: boolean } };
  return {
    static: Boolean(hints.connection?.saveData || (hints.deviceMemory && hints.deviceMemory <= 2)),
    // Phones and tablets keep their lighter look. Weak laptops no longer
    // drop features: the measured probe and adaptive scale pay for them.
    light: matchMedia('(pointer: coarse)').matches,
  };
}
