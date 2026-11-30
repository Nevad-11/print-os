// Appearance choices of Settings › General that are applied on <html> (see App.tsx and styles.css).

export const ACCENTS = ["blue", "violet", "pink", "red", "orange", "green", "teal"] as const;
/** Main colour: accents, gradients, background tint and logo. */
export type Accent = (typeof ACCENTS)[number];
/** Glass effect of the panels: none, light (default) or strong. */
export type Glass = "off" | "light" | "strong";
