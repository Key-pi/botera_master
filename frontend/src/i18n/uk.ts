// The texts live in uk.json (also read by Django to list and check partner overrides).
import uk from "./uk.json";

export { uk };
export type MessageKey = keyof typeof uk;
