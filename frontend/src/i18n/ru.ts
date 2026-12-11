// The texts live in ru.json (also read by Django to list and check partner overrides).
import data from "./ru.json";
import type { MessageKey } from "./uk";

export const ru: Record<MessageKey, string> = data;
