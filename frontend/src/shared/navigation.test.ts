import { describe, expect, it } from "vitest";

import { botIdFromLocation, startFromLocation } from "../platform/telegram";
import { initialMode, routesFromStartParam } from "./navigation";

describe("entry", () => {
  it("reads the partner bot id from /app/<bot id>/", () => {
    expect(botIdFromLocation({ pathname: "/app/123456789/", search: "" })).toBe(123456789);
    expect(botIdFromLocation({ pathname: "/app/", search: "?bot=42" })).toBe(42);
    expect(botIdFromLocation({ pathname: "/app/x/", search: "" })).toBeNull();
  });

  it("reads the route hint a bot button adds to the address", () => {
    expect(startFromLocation({ search: "?start=m_0123456789abcdef0123456789abcdef" })).toBe(
      "m_0123456789abcdef0123456789abcdef",
    );
    expect(startFromLocation({ search: "" })).toBeNull();
  });

  it("opens a booking from the bot's start parameter", () => {
    const routes = routesFromStartParam("a_0123456789abcdef0123456789abcdef");
    expect(routes.at(-1)).toEqual({ name: "appointment", id: "01234567-89ab-cdef-0123-456789abcdef" });
    expect(routesFromStartParam("book").at(-1)).toEqual({ name: "book" });
    expect(routesFromStartParam("anything else")).toEqual([{ name: "home" }]);
  });

  it("opens the master's appointment card and picks the side by the link", () => {
    const routes = routesFromStartParam("m_0123456789abcdef0123456789abcdef");
    expect(routes.at(-1)).toEqual({ name: "masterAppointment", id: "01234567-89ab-cdef-0123-456789abcdef" });
    expect(initialMode(["master"], null)).toBe("master");
    expect(initialMode(["client"], "m_0123456789abcdef0123456789abcdef")).toBe("client");
    expect(initialMode(["client", "master"], "a_0123456789abcdef0123456789abcdef")).toBe("client");
    expect(initialMode(["client", "master"], "cal")).toBe("master");
    expect(initialMode(["client", "master"], null)).toBe("master");
  });
});
