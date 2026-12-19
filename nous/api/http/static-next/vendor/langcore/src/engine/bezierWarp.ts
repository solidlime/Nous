/**
 * Commercial-Grade Live2D Mathematical Deformation Primitives
 *
 * Implements the exact mathematical foundations used in Live2D Cubism & Inochi2D:
 * 1. 2D Cubic Bezier Warp Deformer (4x4 Bernstein polynomial surface FFD)
 * 2. 1D Cubic Bezier Path Deformer (for silky-smooth eyelids, lashes, brows & AIUEO lips)
 * 3. Live2D Physics3 Coupled Multi-Stage Pendulum Chain (N-node damped angular ODE)
 * 4. One-Euro Adaptive Low-Pass Filter (gold-standard jitter-free zero-lag face tracking)
 */

export interface Vec2 {
  x: number;
  y: number;
}

/** Bernstein cubic basis polynomials B_0..B_3(t) */
function bernstein3(t: number): [number, number, number, number] {
  const s = 1 - t;
  const s2 = s * s;
  const t2 = t * t;
  return [s2 * s, 3 * s2 * t, 3 * s * t2, t2 * t];
}

/**
 * Evaluates a 4x4 Cubic Bezier Warp Deformer (16 control-point delta offsets in pixels)
 * at normalized local ArtMesh coordinates (u, v) in [0, 1]^2.
 *
 * V'(u, v) = V(u, v) + sum_{i=0..3} sum_{j=0..3} B_i(u) * B_j(v) * dP_{j,i}
 */
export function evalCubicWarpDelta(
  u: number,
  v: number,
  gridDx: Float32Array | number[], // length 16 (row-major 4x4: j*4 + i)
  gridDy: Float32Array | number[]  // length 16
): [number, number] {
  const bu = bernstein3(u);
  const bv = bernstein3(v);
  let dx = 0;
  let dy = 0;
  for (let j = 0; j < 4; j++) {
    const wj = bv[j];
    const row = j * 4;
    for (let i = 0; i < 4; i++) {
      const w = wj * bu[i];
      dx += w * gridDx[row + i];
      dy += w * gridDy[row + i];
    }
  }
  return [dx, dy];
}

/**
 * Zero-GC variant of evalCubicWarpDelta that writes [dx, dy] into a preallocated output buffer.
 */
export function evalCubicWarpDeltaInto(
  u: number,
  v: number,
  gridDx: Float32Array | number[],
  gridDy: Float32Array | number[],
  out: Float32Array
): void {
  const su = 1 - u;
  const su2 = su * su;
  const u2 = u * u;
  const bu0 = su2 * su;
  const bu1 = 3 * su2 * u;
  const bu2 = 3 * su * u2;
  const bu3 = u2 * u;

  const sv = 1 - v;
  const sv2 = sv * sv;
  const v2 = v * v;
  const bv0 = sv2 * sv;
  const bv1 = 3 * sv2 * v;
  const bv2 = 3 * sv * v2;
  const bv3 = v2 * v;

  out[0] =
    bv0 * (bu0 * gridDx[0] + bu1 * gridDx[1] + bu2 * gridDx[2] + bu3 * gridDx[3]) +
    bv1 * (bu0 * gridDx[4] + bu1 * gridDx[5] + bu2 * gridDx[6] + bu3 * gridDx[7]) +
    bv2 * (bu0 * gridDx[8] + bu1 * gridDx[9] + bu2 * gridDx[10] + bu3 * gridDx[11]) +
    bv3 * (bu0 * gridDx[12] + bu1 * gridDx[13] + bu2 * gridDx[14] + bu3 * gridDx[15]);

  out[1] =
    bv0 * (bu0 * gridDy[0] + bu1 * gridDy[1] + bu2 * gridDy[2] + bu3 * gridDy[3]) +
    bv1 * (bu0 * gridDy[4] + bu1 * gridDy[5] + bu2 * gridDy[6] + bu3 * gridDy[7]) +
    bv2 * (bu0 * gridDy[8] + bu1 * gridDy[9] + bu2 * gridDy[10] + bu3 * gridDy[11]) +
    bv3 * (bu0 * gridDy[12] + bu1 * gridDy[13] + bu2 * gridDy[14] + bu3 * gridDy[15]);
}

/**
 * Evaluates a 1D Cubic Bezier curve displacement along u in [0, 1].
 * Ideal for upper/lower eyelashes, double-eyelid creases, eyebrows, and AIUEO lips.
 */
export function evalBezierPath1D(
  u: number,
  p0: number,
  p1: number,
  p2: number,
  p3: number
): number {
  const s = 1 - u;
  const s2 = s * s;
  const t2 = u * u;
  return s2 * s * p0 + 3 * s2 * u * p1 + 3 * s * t2 * p2 + t2 * u * p3;
}

/**
 * Live2D Cubism Physics3 Coupled Multi-Stage Pendulum Chain
 *
 * Models N chained segments (Node 0 = root/top, Node N-1 = tip/hem).
 * Each child segment receives inertial acceleration from its parent segment,
 * producing authentic cascading lag waves for hair strands, pleated skirts, and ribbons!
 */
export interface PendulumNodeConfig {
  length: number;       // effective segment length (longer = slower, wider arc)
  reaction: number;     // responsiveness to input/parent impulse
  damping: number;      // air resistance / convergence speed
  stiffness: number;    // gravity/restoring stiffness
  scale: number;        // output multiplier
}

// Strand limit, in output units (stage deflection * scale). Past STRAND_KNEE a strand meets its bend
// limit: stiffness rises to k*(1+STRAND_LIMIT_STIFFNESS) and damping to the critical value for that
// stiffness, like a strand pressed into the hair around it. The swing turns around without sticking
// and without bouncing back off the limit. The output eases into STRAND_OUTPUT_LIMIT instead of being clipped.
const STRAND_KNEE = 1.0;
const STRAND_OUTPUT_LIMIT = 1.25;
const STRAND_LIMIT_STIFFNESS = 20;
// Fixed integration step: the chain advances in exact 1/480 s steps at every frame rate, carries the
// remainder to the next frame, and outputs the state interpolated between its last two steps.
const STRAND_SUBSTEP = 1 / 480;

function strandOutput(y: number): number {
  const ay = Math.abs(y);
  if (ay <= STRAND_KNEE) return y;
  const span = STRAND_OUTPUT_LIMIT - STRAND_KNEE;
  const s = STRAND_KNEE + span * Math.tanh((ay - STRAND_KNEE) / span);
  return y < 0 ? -s : s;
}

interface PendulumNodeState {
  angle: number;        // current normalized deflection (-1..1)
  vel: number;          // angular velocity
  prevAngle: number;    // deflection one fixed step before `angle`
}

export class MultiPendulumChain {
  private nodes: PendulumNodeState[];
  private configs: PendulumNodeConfig[];
  // Time not yet integrated (in fixed steps, 0..1) and the inputs integrated over it.
  private pending = 0;
  private pendingTarget = 0;
  private pendingImpulse = 0;

  constructor(configs: PendulumNodeConfig[]) {
    this.configs = configs;
    this.nodes = configs.map(() => ({ angle: 0, vel: 0, prevAngle: 0 }));
  }

  public reset(): void {
    this.pending = this.pendingTarget = this.pendingImpulse = 0;
    for (const n of this.nodes) {
      n.angle = 0;
      n.vel = 0;
      n.prevAngle = 0;
    }
  }

  /**
   * Advances the coupled N-stage pendulum chain by dt seconds.
   * @param dt timestep (seconds)
   * @param targetAngle static gravity target (e.g. from head roll / body tilt)
   * @param rootImpulse dynamic inertial acceleration impulse from head/body velocity
   * @param stiffnessMult global stiffness multiplier from Studio Physics panel
   * @param dampingMult global damping multiplier from Studio Physics panel
   * @returns array of normalized deflections [-1..1] for each stage (root -> tip)
   */
  public step(
    dt: number,
    targetAngle: number,
    rootImpulse: number,
    stiffnessMult = 1,
    dampingMult = 1
  ): number[] {
    const out: number[] = new Array(this.nodes.length);
    this.stepInto(dt, targetAngle, rootImpulse, stiffnessMult, dampingMult, out);
    return out;
  }

  /**
   * Zero-GC variant of step() writing stage outputs into a preallocated array or Float32Array.
   */
  public stepInto(
    dt: number,
    targetAngle: number,
    rootImpulse: number,
    stiffnessMult = 1,
    dampingMult = 1,
    out: Float32Array | number[]
  ): void {
    const frameSteps = dt / STRAND_SUBSTEP;
    const total = this.pending + frameSteps;
    const steps = Math.floor(total + 1e-9);
    const h = STRAND_SUBSTEP;

    for (let s = 0; s < steps; s++) {
      // Each step sees the frame inputs averaged over its own fixed step, so a one-frame impulse
      // delivers the same push whatever the frame rate.
      const fresh = s === 0 ? 1 - this.pending : 1;
      const target = s === 0 ? this.pendingTarget + targetAngle * fresh : targetAngle;
      let parentAccel = s === 0 ? this.pendingImpulse + rootImpulse * fresh : rootImpulse;
      let parentAngle = target;

      for (let i = 0; i < this.nodes.length; i++) {
        const cfg = this.configs[i];
        const st = this.nodes[i];
        st.prevAngle = st.angle;

        // Coupled restoring force toward parent + inertial lag from parent acceleration
        const k = (cfg.stiffness * stiffnessMult) / Math.max(0.35, cfg.length);
        const c = cfg.damping * dampingMult;
        const limitK = k * STRAND_LIMIT_STIFFNESS;
        const knee = STRAND_KNEE / cfg.scale;
        const over = st.angle > knee ? st.angle - knee : st.angle < -knee ? st.angle + knee : 0;
        st.vel += ((parentAngle - st.angle) * k + parentAccel * cfg.reaction - over * limitK) * h;
        st.vel *= Math.exp(-(over === 0 ? c : Math.max(c, 2 * Math.sqrt(k + limitK))) * h);
        st.angle += st.vel * h;

        // Pass cascading parent motion + lag down to child segment (i + 1)
        const segVel = (st.angle - st.prevAngle) / h;
        parentAccel = parentAccel * 0.45 + segVel * 0.95;
        parentAngle = st.angle * 0.85 + target * 0.15;
      }
    }

    if (steps > 0) {
      this.pending = Math.max(0, total - steps);
      this.pendingTarget = targetAngle * this.pending;
      this.pendingImpulse = rootImpulse * this.pending;
    } else {
      this.pending = total;
      this.pendingTarget += targetAngle * frameSteps;
      this.pendingImpulse += rootImpulse * frameSteps;
    }
    for (let i = 0; i < this.nodes.length; i++) {
      const st = this.nodes[i];
      out[i] = strandOutput((st.prevAngle + (st.angle - st.prevAngle) * this.pending) * this.configs[i].scale);
    }
  }

  public getOutputs(): number[] {
    return this.nodes.map((n, i) =>
      strandOutput((n.prevAngle + (n.angle - n.prevAngle) * this.pending) * this.configs[i].scale)
    );
  }
}

/**
 * One-Euro Adaptive Low-Pass Filter (Casiez et al., CHI 2012)
 * Standard in pro VTuber face-tracking pipelines (VSeeFace / VBridger / Kalidokit):
 * eliminates micro-jitter when holding still while maintaining crisp zero-lag response on fast motion.
 */
export class OneEuroFilter {
  private xPrev: number | null = null;
  private dxPrev = 0;
  private minCutoff: number;
  private beta: number;
  private dCutoff: number;

  constructor(minCutoff = 1.6, beta = 0.06, dCutoff = 1.0) {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
  }

  private alpha(cutoff: number, dt: number): number {
    const tau = 1 / (2 * Math.PI * cutoff);
    return 1 / (1 + tau / Math.max(0.001, dt));
  }

  public setParams(minCutoff: number, beta: number): void {
    this.minCutoff = minCutoff;
    this.beta = beta;
  }

  public reset(): void {
    this.xPrev = null;
    this.dxPrev = 0;
  }

  public filter(x: number, dt: number): number {
    if (this.xPrev === null) {
      this.xPrev = x;
      return x;
    }
    const dx = (x - this.xPrev) / Math.max(0.001, dt);
    const ad = this.alpha(this.dCutoff, dt);
    const dxHat = ad * dx + (1 - ad) * this.dxPrev;
    const cutoff = this.minCutoff + this.beta * Math.abs(dxHat);
    const a = this.alpha(cutoff, dt);
    const xHat = a * x + (1 - a) * this.xPrev;
    this.xPrev = xHat;
    this.dxPrev = dxHat;
    return xHat;
  }
}
