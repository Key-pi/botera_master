import { describe, expect, it } from "vitest";

import { ApiError } from "../api/client";
import { en } from "./en";
import { errorMessage, normalizeLanguage, setTextOverrides, translate } from "./index";
import { ru } from "./ru";
import { uk } from "./uk";

describe("i18n", () => {
  it("has every key in every language", () => {
    const keys = Object.keys(uk).sort();
    expect(Object.keys(ru).sort()).toEqual(keys);
    expect(Object.keys(en).sort()).toEqual(keys);
  });

  it("has a message for every API error code the app shows", () => {
    for (const code of [
      "not_authenticated",
      "init_data_invalid",
      "partner_unavailable",
      "not_a_client",
      "not_found",
      "request_in_progress",
      "too_many_requests",
      "validation_error",
    ]) {
      expect(errorMessage("uk", new ApiError(400, code, "x"))).toBe(
        translate("uk", `errors.${code}` as keyof typeof uk),
      );
    }
    expect(errorMessage("en", new Error("boom"))).toBe(en["errors.default"]);
  });

  it("fills parameters and falls back to Ukrainian", () => {
    expect(translate("en", "booking.slots", { count: 3 })).toBe("3 free");
    expect(normalizeLanguage("de")).toBe("uk");
  });

  it("prefers the partner's own wording in its language", () => {
    setTextOverrides({ uk: { "booking.slots": "{count} віконець" } });
    expect(translate("uk", "booking.slots", { count: 2 })).toBe("2 віконець");
    expect(translate("en", "booking.slots", { count: 2 })).toBe("2 free");
    setTextOverrides(undefined);
    expect(translate("uk", "booking.slots", { count: 2 })).toBe(uk["booking.slots"].replace("{count}", "2"));
  });
});
