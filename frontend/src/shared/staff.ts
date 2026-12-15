import type { Me } from "../api/client";

/** Rights of the signed-in staff member (the owner has every right; `apps/team/permissions.py`). */
export interface Staff {
  isOwner: boolean;
  roleName: string;
  can: (code: string) => boolean;
  masters: { id: string; name: string; isOwn: boolean }[];
  ownMasterId: string | null;
}

export function staffOf(me: Me): Staff {
  const staff = me.staff;
  const permissions = staff?.permissions ?? {};
  return {
    isOwner: staff?.is_owner ?? true,
    roleName: staff?.role_name ?? "",
    can: (code) => staff == null || staff.is_owner || Boolean(permissions[code]),
    masters: (staff?.masters ?? []).map((item) => ({ id: item.id, name: item.name, isOwn: item.is_own })),
    ownMasterId: staff?.own_master_id ?? null,
  };
}

export type SalonSection = "masters" | "services" | "clients" | "finance" | "settings";

/** The Salon tab's sections this person's role opens (none: no tab). */
export function salonSections(staff: Staff): SalonSection[] {
  const sections: SalonSection[] = [];
  if (staff.can("salon.masters")) sections.push("masters");
  if (staff.can("salon.services")) sections.push("services");
  if (staff.can("clients.view")) sections.push("clients");
  if (staff.can("finance.reports")) sections.push("finance");
  if (staff.can("salon.settings")) sections.push("settings");
  return sections;
}
