/**
 * Remove markdown emphasis artifacts from AI-generated text that is rendered
 * as plain text (agent narration, notify texts, step-timeline messages).
 * Runs of two or more asterisks ("**bold**", "****") become empty so no
 * literal asterisks ever reach the UI.
 */
export function stripEmphasis(text?: string | null): string {
  if (!text) return '';
  return text.replace(/\*{2,}/g, '');
}
