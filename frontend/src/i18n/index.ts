import { createContext, useContext } from "react";

import { ApiError } from "../api/client";
import { en } from "./en";
import { ru } from "./ru";
import { uk, type MessageKey } from "./uk";

export type { MessageKey } from "./uk";
export const LANGUAGES = ["uk", "ru", "en"] as const;
export type Language = (typeof LANGUAGES)[number];

const DICTIONARIES: Record<Language, Record<MessageKey, string>> = { uk, ru, en };

export function normalizeLanguage(value: string | null | undefined): Language {
  return (LANGUAGES as readonly string[]).includes(value ?? "") ? (value as Language) : "uk";
}

/** The partner's own wording (admin > Bot > Mini App > Texts), from `/me`. */
let overrides: Partial<Record<string, Record<string, string>>> = {};

export function setTextOverrides(value: Partial<Record<string, Record<string, string>>> | undefined): void {
  overrides = value ?? {};
}

export function translate(
  language: Language,
  key: MessageKey,
  params: Record<string, string | number> = {},
): string {
  const template = overrides[language]?.[key] ?? DICTIONARIES[language][key] ?? uk[key];
  return template.replace(/\{(\w+)\}/g, (match, name: string) =>
    name in params ? String(params[name]) : match,
  );
}

/** A user-facing message for any error, by the server's stable error code. */
export function errorMessage(language: Language, error: unknown): string {
  if (error instanceof ApiError) {
    const key = `errors.${error.code}` as MessageKey;
    if (key in uk) return translate(language, key, { message: error.message });
  }
  return translate(language, "errors.default");
}

export interface I18n {
  language: Language;
  t: (key: MessageKey, params?: Record<string, string | number>) => string;
}

export const I18nContext = createContext<I18n>({
  language: "uk",
  t: (key, params) => translate("uk", key, params),
});

export function useI18n(): I18n {
  return useContext(I18nContext);
}
