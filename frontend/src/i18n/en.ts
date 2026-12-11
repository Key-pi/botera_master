// The texts live in en.json (also read by Django to list and check partner overrides).
import data from "./en.json";
import type { MessageKey } from "./uk";

export const en: Record<MessageKey, string> = data;
