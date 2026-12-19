/** Tab completion for the composer (08 §F1): which suggestion to show as ghost text. */
export interface Completion {
  /** The message the composer holds after Tab (keeps what the user typed). */
  full: string;
  /** The ghost part shown after the caret. */
  rest: string;
}

export function completionFor(text: string, completions: readonly string[]): Completion | null {
  if (!completions.length) return null;
  if (!text) return { full: completions[0], rest: completions[0] };
  if (!text.trim()) return null;
  const typed = text.toLocaleLowerCase();
  for (const c of completions) {
    if (c.length > text.length && c.toLocaleLowerCase().startsWith(typed)) {
      const rest = c.slice(text.length);
      return { full: text + rest, rest };
    }
  }
  return null;
}
