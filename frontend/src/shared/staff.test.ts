import { describe, expect, it } from "vitest";

import type { Me } from "../api/client";
import { staffOf } from "./staff";

const base = {
  roles: ["master"],
  language: "uk",
  partner: { name: "Salon", timezone: "Europe/Kyiv", language: "uk", currency: "UAH", has_several_masters: true },
} as unknown as Me;

describe("staffOf", () => {
  it("gives the owner every right", () => {
    const staff = staffOf({ ...base, staff: { is_owner: true, role_name: "", permissions: {}, masters: [] } } as Me);
    expect(staff.can("salon.settings")).toBe(true);
  });

  it("limits a team member to their role", () => {
    const staff = staffOf({
      ...base,
      staff: {
        is_owner: false,
        role_name: "Майстер",
        permissions: { "bookings.view": "own", "schedule.hours": "own" },
        own_master_id: "m1",
        masters: [{ id: "m1", name: "Anna", is_own: true }],
      },
    } as Me);
    expect(staff.can("bookings.view")).toBe(true);
    expect(staff.can("finance.penalties")).toBe(false);
    expect(staff.ownMasterId).toBe("m1");
    expect(staff.masters).toEqual([{ id: "m1", name: "Anna", isOwn: true }]);
  });
});
