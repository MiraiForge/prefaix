import { describe, expect, it } from "vitest";
import {
  assessIdleMemoryBudget,
  assessTimingBudget,
  IDLE_RSS_LIMIT_BYTES,
  type IdleMemoryMeasurement,
  type TimingMeasurements,
} from "../../scripts/performance-budget.js";

const limitMiB = IDLE_RSS_LIMIT_BYTES / 1024 / 1024;
const measured: readonly IdleMemoryMeasurement[] = [
  { stage: "fresh", rssMiB: 56.53 },
  { stage: "post-use", rssMiB: 60 },
  { stage: "post-burst", rssMiB: 60.47 },
];

describe("idle-memory budget policy", () => {
  it("reports Node 26's approved overrun without discarding measurements", () => {
    expect(assessIdleMemoryBudget("v26.7.0", measured)).toMatchObject({
      status: "allowlisted",
      nodeMajor: 26,
      limitBytes: 60_000_000,
      overBudget: measured.slice(1),
      exception: { nodeMajor: 26, scope: "daemon idle RSS" },
    });
  });

  it.each([
    "v22.19.0",
    "v24.21.0",
    "v27.0.0",
    "v126.7.0",
    "unknown",
    "26.invalid",
  ])("keeps the original byte budget enforced on %s", (version) => {
    expect(assessIdleMemoryBudget(version, measured)).toMatchObject({
      status: "failed",
      limitBytes: 60_000_000,
      exception: null,
    });
  });

  it("requires strictly less than 60 MB on runtimes without an exception", () => {
    expect(
      assessIdleMemoryBudget("v24.21.0", [{ stage: "fresh", rssMiB: limitMiB }])
        .status,
    ).toBe("failed");
    expect(
      assessIdleMemoryBudget("v24.21.0", [
        { stage: "fresh", rssMiB: limitMiB - 0.001 },
      ]).status,
    ).toBe("passed");
  });

  it("reports an actual pass when Node 26 meets the original budget", () => {
    expect(
      assessIdleMemoryBudget("v26.7.0", [{ stage: "fresh", rssMiB: 50 }]),
    ).toMatchObject({ status: "passed", overBudget: [], exception: null });
  });

  it.each([NaN, Infinity, 0, -1])(
    "does not allowlist invalid RSS %s",
    (rssMiB) => {
      expect(() =>
        assessIdleMemoryBudget("v26.7.0", [{ stage: "fresh", rssMiB }]),
      ).toThrow("Invalid daemon RSS measurement");
    },
  );
});

const hostedMac = { platform: "darwin", cpuModel: "Apple M1 (Virtual)" };
// CI run 50578218980 on main (macos-15, Node 22) missed hello p50 by 2 ms.
const slowHostedRun: TimingMeasurements = {
  helloP50: 62.01,
  helloP95: 81.29,
  firstTokenP50: 98.22,
};
const withinBudget: TimingMeasurements = {
  helloP50: 45.8,
  helloP95: 59.7,
  firstTokenP50: 77.1,
};

describe("timing budget policy", () => {
  it("allowlists a virtualized macOS overrun under 1.5x without calling it a pass", () => {
    expect(assessTimingBudget(hostedMac, slowHostedRun)).toEqual({
      status: "allowlisted",
      virtualizedMacos: true,
      limitsMs: { helloP50: 60, helloP95: 120, firstTokenP50: 100 },
      overBudget: ["helloP50"],
      exception: {
        scope: "virtualized macOS timing",
        ceilingsMs: { helloP50: 90, helloP95: 180, firstTokenP50: 150 },
        reason:
          "Allan approved 1.5x timing headroom for virtualized macOS CI runners.",
      },
    });
  });

  it.each([
    ["linux", "AMD EPYC 7763 64-Core Processor"],
    ["linux", "QEMU Virtual CPU version 2.5+ (Virtual)"],
    ["darwin", "Apple M1 Pro"],
    ["darwin", "Apple M2 Max"],
    ["darwin", "Apple M1 (Virtual) Pro"],
  ])("keeps the original budgets on %s %s", (platform, cpuModel) => {
    expect(
      assessTimingBudget({ platform, cpuModel }, slowHostedRun),
    ).toMatchObject({
      status: "failed",
      virtualizedMacos: false,
      overBudget: ["helloP50"],
      exception: null,
    });
  });

  it("reports an actual pass on any host within the original budgets", () => {
    for (const host of [
      hostedMac,
      { platform: "linux", cpuModel: "AMD EPYC 7763 64-Core Processor" },
    ]) {
      expect(assessTimingBudget(host, withinBudget)).toMatchObject({
        status: "passed",
        overBudget: [],
        exception: null,
      });
    }
  });

  it("treats each budget as a strict upper bound", () => {
    const linux = { platform: "linux", cpuModel: "x" };
    expect(
      assessTimingBudget(linux, {
        helloP50: 60,
        helloP95: 120,
        firstTokenP50: 100,
      }).overBudget,
    ).toEqual(["helloP50", "helloP95", "firstTokenP50"]);
    expect(
      assessTimingBudget(linux, {
        helloP50: 59.99,
        helloP95: 119.99,
        firstTokenP50: 99.99,
      }).status,
    ).toBe("passed");
  });

  it.each([
    ["helloP50", 90],
    ["helloP95", 180],
    ["firstTokenP50", 150],
  ] as const)(
    "fails virtualized macOS when %s reaches its %dms ceiling",
    (metric, ceiling) => {
      const result = assessTimingBudget(hostedMac, {
        ...slowHostedRun,
        [metric]: ceiling,
      });
      expect(result).toMatchObject({ status: "failed", exception: null });
      expect(
        assessTimingBudget(hostedMac, {
          ...slowHostedRun,
          [metric]: ceiling - 0.01,
        }).status,
      ).toBe("allowlisted");
    },
  );

  it.each([NaN, Infinity, 0, -1])(
    "does not allowlist an invalid timing %s",
    (value) => {
      expect(() =>
        assessTimingBudget(hostedMac, { ...slowHostedRun, helloP95: value }),
      ).toThrow("Invalid helloP95 timing measurement");
    },
  );
});
