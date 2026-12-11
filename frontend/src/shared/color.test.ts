import { describe, expect, it } from "vitest";

import { accentPalette, contrast, parseHex, tintedPage } from "./color";

const WHITE = parseHex("#ffffff")!;
const DARK_SURFACE = parseHex("#1c1c1e")!;

describe("partner colors", () => {
  it("keeps a typical brand color as it is and picks the text on it", () => {
    const palette = accentPalette("#7b3fe4", "light")!;
    expect(palette.accent).toBe("#7b3fe4");
    expect(palette.onAccent).toBe("#ffffff");
    expect(contrast(parseHex(palette.accentText)!, WHITE)).toBeGreaterThanOrEqual(4.5);
  });

  it("darkens a pale color for text on a light page, dark text on its fill", () => {
    const palette = accentPalette("#ffd84d", "light")!;
    expect(palette.onAccent).toBe("#11141a");
    expect(contrast(parseHex(palette.accentText)!, WHITE)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(parseHex(palette.accent)!, WHITE)).toBeGreaterThanOrEqual(1.6);
  });

  it("lightens a deep color for text on a dark page", () => {
    const palette = accentPalette("#1a237e", "dark")!;
    expect(contrast(parseHex(palette.accentText)!, DARK_SURFACE)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(parseHex(palette.accent)!, DARK_SURFACE)).toBeGreaterThanOrEqual(1.6);
  });

  it("ignores what is not a color and tints the page lightly", () => {
    expect(accentPalette("red", "light")).toBeNull();
    expect(tintedPage("#eff0f3", "#7b3fe4", "light")).toBe("#e6e2f2");
  });
});
