import { describe, expect, it } from "vitest";

import {
  addDays,
  dayPart,
  formatDuration,
  formatLocalDate,
  formatMoney,
  formatTime,
  formatTimeRange,
  groupByMonth,
  localDateInput,
  localTimeInput,
  moneyInputValue,
  parseMoneyInput,
  todayIn,
  weekday,
} from "./format";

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

  it("reads money typed in hryvnias as kopecks and back", () => {
    expect(parseMoneyInput("450")).toBe(45_000);
    expect(parseMoneyInput("450,5")).toBe(45_050);
    expect(parseMoneyInput(" 1 200.05 ")).toBe(120_005);
    expect(parseMoneyInput("4.505")).toBeNull();
    expect(parseMoneyInput("-1")).toBeNull();
    expect(moneyInputValue(45_000)).toBe("450");
    expect(moneyInputValue(45_005)).toBe("450.05");
  });

  it("does calendar arithmetic on local dates", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2027-03-28", 1)).toBe("2027-03-29");
    expect(weekday("2026-12-14")).toBe(0);
    expect(weekday("2026-12-13")).toBe(6);
  });

  it("gives the partner-local date and time of a stored time", () => {
    // 22:30 UTC on the 31st is already the 1st in Kyiv.
    expect(localDateInput("2026-12-31T22:30:00+00:00", "Europe/Kyiv")).toBe("2027-01-01");
    expect(localTimeInput("2026-12-31T22:30:00+00:00", "Europe/Kyiv")).toBe("00:30");
  });
});

describe("times for the design", () => {
  const zone = "Europe/Kyiv";

  it("groups a time into its part of the partner's day", () => {
    expect(dayPart("2026-12-11T07:30:00Z", zone)).toBe("morning"); // 09:30 in Kyiv
    expect(dayPart("2026-12-11T10:00:00Z", zone)).toBe("afternoon"); // 12:00
    expect(dayPart("2026-12-11T15:00:00Z", zone)).toBe("evening"); // 17:00
  });

  it("formats a range and today's date in the partner's zone", () => {
    expect(formatTimeRange("2026-12-11T10:00:00Z", "2026-12-11T11:30:00Z", zone, "uk")).toBe("12:00–13:30");
    // 23:30 UTC is already the next day in Kyiv.
    expect(todayIn(zone, new Date("2026-12-11T23:30:00Z"))).toBe("2026-12-12");
  });
});
