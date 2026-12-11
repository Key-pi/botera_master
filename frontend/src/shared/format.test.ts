import { describe, expect, it } from "vitest";

import { formatDuration, formatLocalDate, formatMoney, formatTime, groupByMonth } from "./format";

describe("format", () => {
  it("shows kopecks as hryvnias", () => {
    expect(formatMoney(40_000, "UAH", "en")).toContain("400");
    expect(formatMoney(12_345, "UAH", "en")).toContain("123.45");
  });

  it("shows times in the partner time zone", () => {
    // 08:00 UTC is 10:00 in Kyiv in winter.
    expect(formatTime("2026-12-12T08:00:00+00:00", "Europe/Kyiv", "en")).toBe("10:00");
  });

  it("keeps a partner-local date on its day in any device time zone", () => {
    expect(formatLocalDate("2026-12-31", "en")).toContain("31");
  });

  it("formats durations", () => {
    expect(formatDuration(90, "uk")).toBe("1 год 30 хв");
    expect(formatDuration(60, "en")).toBe("1 h");
    expect(formatDuration(45, "ru")).toBe("45 мин");
  });

  it("groups dates by month in order", () => {
    const groups = groupByMonth([{ date: "2026-12-30" }, { date: "2026-12-31" }, { date: "2027-01-02" }]);
    expect(groups.map(([month, items]) => [month, items.length])).toEqual([
      ["2026-12", 2],
      ["2027-01", 1],
    ]);
  });
});
