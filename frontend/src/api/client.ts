import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Me = Schemas["MeOut"];
export type AppointmentDetail = Schemas["AppointmentDetailOut"];
export type AppointmentSummary = Schemas["AppointmentOut"];
export type Proposal = Schemas["ProposalOut"];
export type DateOption = Schemas["DateOptionOut"];
export type SlotOption = Schemas["SlotOptionOut"];
export type Calendar = Schemas["CalendarOut"];
export type CalendarEntry = Schemas["CalendarEntryOut"];
export type MasterAppointment = Schemas["MasterAppointmentDetailOut"];
export type MasterAppointmentSummary = Schemas["MasterAppointmentOut"];
export type PenaltyOffer = Schemas["PenaltyOfferOut"];
export type MasterService = Schemas["MasterServiceOut"];
export type Conflict = Schemas["ConflictOut"];

/** An API error with the stable code the server sends (MINI_APP_PLAN.md > Error codes). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string[]> = {},
  ) {
    super(message);
  }
}

let sessionToken: string | null = null;

export function setSessionToken(token: string | null): void {
  sessionToken = token;
}

const auth: Middleware = {
  onRequest({ request }) {
    if (sessionToken) request.headers.set("Authorization", `Bearer ${sessionToken}`);
    return request;
  },
};

export const api = createClient<paths>({ baseUrl: "" });
api.use(auth);

type Result<T> = { data?: T; error?: unknown; response: Response };

/** Unwrap an openapi-fetch result or throw ApiError. */
export async function call<T>(request: Promise<Result<T>>): Promise<T> {
  const { data, error, response } = await request;
  if (response.ok && data !== undefined) return data;
  const body = (error ?? {}) as { code?: string; message?: string; fields?: Record<string, string[]> };
  throw new ApiError(
    response.status,
    body.code ?? "network_error",
    body.message ?? response.statusText,
    body.fields ?? {},
  );
}

/** A new key per user action; the same key is reused if that action is retried. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
