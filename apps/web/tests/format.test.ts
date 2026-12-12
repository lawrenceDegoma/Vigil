import { describe, expect, it } from "vitest";
import { ago, clock, clockFace, dayHeading, dayLabel, duration, listNames, mediaLength, shortDate, until } from "../src/lib/format";
import { parseRoute } from "../src/lib/route";

const LA = "America/Los_Angeles";
// 2026-12-11 10:00 PST
const NOW = new Date("2026-12-11T18:00:00Z");

describe("clock", () => {
  it("shows household time, not UTC", () => {
    expect(clock("2026-12-11T16:51:00Z", LA)).toBe("8:51 am");
    expect(clockFace("2026-12-11T03:40:00Z", LA)).toEqual({ time: "7:40", suffix: "pm" });
  });
});

describe("dayLabel", () => {
  it("names today and yesterday in the household zone", () => {
    expect(dayLabel("2026-12-11T16:51:00Z", LA, NOW)).toBe("today");
    // 2026-12-11 07:51 UTC is still Dec 10 in Los Angeles
    expect(dayLabel("2026-12-11T07:51:00Z", LA, NOW)).toBe("yesterday");
  });
  it("uses the weekday within a week, the date after", () => {
    expect(dayLabel("2026-12-09T03:40:00Z", LA, NOW)).toBe("Tue 8");
    expect(dayLabel("2026-11-25T14:16:00Z", LA, NOW)).toBe("Nov 25");
    expect(dayLabel("2025-11-25T14:16:00Z", LA, NOW)).toBe("Nov 25, 2025");
  });
  it("headings are capitalised and carry the month within a week", () => {
    expect(dayHeading("2026-12-11T16:51:00Z", LA, NOW)).toBe("Today");
    expect(dayHeading("2026-12-09T03:40:00Z", LA, NOW)).toBe("Tue Dec 8");
    expect(dayHeading("2026-11-25T14:16:00Z", LA, NOW)).toBe("Nov 25");
  });
});

describe("durations", () => {
  it("formats seconds, minutes and hours", () => {
    expect(duration(34.4)).toBe("34 s");
    expect(duration(161)).toBe("2 min 41 s");
    expect(duration(120)).toBe("2 min");
    expect(duration(3900)).toBe("1 h 5 min");
    expect(mediaLength(161)).toBe("2:41");
  });
  it("relative times", () => {
    expect(ago("2026-12-11T17:59:30Z", NOW)).toBe("just now");
    expect(ago("2026-12-11T17:57:00Z", NOW)).toBe("3 min ago");
    expect(ago("2026-12-11T15:00:00Z", NOW)).toBe("3 h ago");
    expect(until("2026-12-11T18:03:00Z", NOW)).toBe("in 3 min");
    expect(until("2026-12-11T17:00:00Z", NOW)).toBe("now");
  });
  it("short dates", () => {
    expect(shortDate("2027-01-10T18:00:00Z", LA, NOW)).toBe("Jan 10, 2027");
    expect(shortDate("2026-12-30T18:00:00Z", LA, NOW)).toBe("Dec 30");
  });
});

describe("names", () => {
  it("joins with and, without repeats", () => {
    expect(listNames(["Alex"])).toBe("Alex");
    expect(listNames(["Alex", "Sam", "Alex"])).toBe("Alex and Sam");
    expect(listNames(["A", "B", "C"])).toBe("A, B and C");
  });
});

describe("routes", () => {
  it("accepts only known routes and real ids", () => {
    const id = "55f713b8-99af-4d3c-bcd5-37a658789993";
    expect(parseRoute(`#/alert/${id}`)).toEqual({ name: "alert", id });
    expect(parseRoute("#/alert/not-an-id")).toEqual({ name: "home" });
    expect(parseRoute("#/monitor")).toEqual({ name: "monitor" });
    expect(parseRoute("#access_token=x")).toEqual({ name: "home" });
  });
});
