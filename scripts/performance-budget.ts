export const IDLE_RSS_LIMIT_BYTES = 60_000_000;

export interface IdleMemoryMeasurement {
  readonly stage: "fresh" | "post-use" | "post-burst";
  readonly rssMiB: number;
}

export interface IdleMemoryBudgetResult {
  readonly status: "passed" | "allowlisted" | "failed";
  readonly nodeMajor: number | null;
  readonly limitBytes: number;
  readonly limitMiB: number;
  readonly overBudget: readonly IdleMemoryMeasurement[];
  readonly exception: {
    readonly nodeMajor: 26;
    readonly scope: "daemon idle RSS";
    readonly reason: string;
  } | null;
}

export function assessIdleMemoryBudget(
  nodeVersion: string,
  measurements: readonly IdleMemoryMeasurement[],
): IdleMemoryBudgetResult {
  const match = /^v?(\d+)\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/u.exec(nodeVersion);
  const nodeMajor = match === null ? null : Number(match[1]);
  const limitMiB = IDLE_RSS_LIMIT_BYTES / 1024 / 1024;
  for (const measurement of measurements) {
    if (!Number.isFinite(measurement.rssMiB) || measurement.rssMiB <= 0) {
      throw new Error(
        `Invalid daemon RSS measurement for ${measurement.stage}`,
      );
    }
  }
  const overBudget = measurements.filter(({ rssMiB }) => rssMiB >= limitMiB);
  // Allan explicitly approved the Node 26 idle-RSS exception. Every other
  // runtime and all timing/throughput budgets retain their existing gates.
  const allowlisted = nodeMajor === 26 && overBudget.length > 0;
  return {
    status:
      overBudget.length === 0
        ? "passed"
        : allowlisted
          ? "allowlisted"
          : "failed",
    nodeMajor,
    limitBytes: IDLE_RSS_LIMIT_BYTES,
    limitMiB,
    overBudget,
    exception: allowlisted
      ? {
          nodeMajor: 26,
          scope: "daemon idle RSS",
          reason: "Allan approved the Node 26 memory-budget exception.",
        }
      : null,
  };
}

/** DESIGN §9 timing budgets. Each is a strict upper bound, in milliseconds. */
export const TIMING_BUDGETS_MS = {
  helloP50: 60,
  helloP95: 120,
  firstTokenP50: 100,
} as const;

/**
 * GitHub's hosted macOS runners are virtualized M1 machines, and a bare Node
 * process that only spawns and connects a socket has measured above the 60 ms
 * hello budget on them by itself. Allan approved this much timing headroom for
 * them on 2026-12-20. Real Macs and Linux keep the original budgets.
 */
export const VIRTUALIZED_MACOS_HEADROOM = 1.5;

export type TimingMetric = keyof typeof TIMING_BUDGETS_MS;
export type TimingMeasurements = Readonly<Record<TimingMetric, number>>;

export interface TimingBudgetResult {
  readonly status: "passed" | "allowlisted" | "failed";
  readonly virtualizedMacos: boolean;
  readonly limitsMs: TimingMeasurements;
  readonly overBudget: readonly TimingMetric[];
  readonly exception: {
    readonly scope: "virtualized macOS timing";
    readonly ceilingsMs: TimingMeasurements;
    readonly reason: string;
  } | null;
}

/** Hosted macOS runners report their CPU as, for example, "Apple M1 (Virtual)". */
export function isVirtualizedMacos(
  platform: string,
  cpuModel: string,
): boolean {
  return platform === "darwin" && /\(Virtual\)$/u.test(cpuModel.trim());
}

export function assessTimingBudget(
  host: { readonly platform: string; readonly cpuModel: string },
  measured: TimingMeasurements,
): TimingBudgetResult {
  const metrics = Object.keys(TIMING_BUDGETS_MS) as TimingMetric[];
  for (const metric of metrics) {
    if (!Number.isFinite(measured[metric]) || measured[metric] <= 0) {
      throw new Error(`Invalid ${metric} timing measurement`);
    }
  }
  const overBudget = metrics.filter(
    (metric) => measured[metric] >= TIMING_BUDGETS_MS[metric],
  );
  const virtualizedMacos = isVirtualizedMacos(host.platform, host.cpuModel);
  const ceilingsMs = {
    helloP50: TIMING_BUDGETS_MS.helloP50 * VIRTUALIZED_MACOS_HEADROOM,
    helloP95: TIMING_BUDGETS_MS.helloP95 * VIRTUALIZED_MACOS_HEADROOM,
    firstTokenP50: TIMING_BUDGETS_MS.firstTokenP50 * VIRTUALIZED_MACOS_HEADROOM,
  };
  // An overrun is allowlisted, never reported as a pass, and only while every
  // timing stays under its ceiling.
  const allowlisted =
    virtualizedMacos &&
    overBudget.length > 0 &&
    metrics.every((metric) => measured[metric] < ceilingsMs[metric]);
  return {
    status:
      overBudget.length === 0
        ? "passed"
        : allowlisted
          ? "allowlisted"
          : "failed",
    virtualizedMacos,
    limitsMs: TIMING_BUDGETS_MS,
    overBudget,
    exception: allowlisted
      ? {
          scope: "virtualized macOS timing",
          ceilingsMs,
          reason:
            "Allan approved 1.5x timing headroom for virtualized macOS CI runners.",
        }
      : null,
  };
}
