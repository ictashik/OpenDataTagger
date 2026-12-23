/** Single-key shortcuts never fire while the user is typing (DESIGN §13). */

const TEXT_ENTRY =
  "input, textarea, select, [contenteditable=''], [contenteditable='true'], " +
  "[role='textbox'], [role='combobox'], [role='listbox'], [role='menu']";

export function isShortcut(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.isComposing) return false;
  if (event.metaKey || event.ctrlKey || event.altKey) return false;
  if (event.target instanceof Element && event.target.closest(TEXT_ENTRY)) return false;
  // A dialog has the keyboard to itself.
  return document.querySelector("[role='dialog'], [role='alertdialog']") === null;
}

/** Enter and Space already mean something on these. */
export function isOnControl(event: KeyboardEvent): boolean {
  return (
    event.target instanceof Element &&
    event.target.closest("a[href], button, summary, [role='button']") !== null
  );
}
