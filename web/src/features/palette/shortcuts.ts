/** Every shortcut of DESIGN §13, for the `?` help. */
import { modKey } from "@/lib/keys";

export interface Shortcut {
  keys: string[];
  label: string;
}

export function shortcutGroups(): { title: string; shortcuts: Shortcut[] }[] {
  return [
    {
      title: "Run grid",
      shortcuts: [
        { keys: ["J", "K"], label: "Next or previous row" },
        { keys: ["H", "L"], label: "Previous or next column" },
        { keys: ["↑", "↓", "←", "→"], label: "Move, when the grid has focus" },
        { keys: ["↵"], label: "Inspect the selected cell" },
        { keys: ["Esc"], label: "Back to the grid" },
        { keys: ["/"], label: "Go to the filters" },
        { keys: ["Space"], label: "Pause or resume, when the grid has focus" },
      ],
    },
    {
      title: "Answers (run and review)",
      shortcuts: [
        { keys: ["A"], label: "Accept" },
        { keys: ["E"], label: "Edit" },
        { keys: ["X"], label: "Reject" },
        { keys: ["R"], label: "Re-run" },
        { keys: ["J", "K"], label: "Next or previous answer in the review queue" },
      ],
    },
    {
      title: "Gallery",
      shortcuts: [
        { keys: ["J", "K"], label: "Next or previous line of pictures" },
        { keys: ["H", "L"], label: "Previous or next picture" },
        { keys: ["Space"], label: "Select" },
        { keys: ["↵"], label: "Open large" },
        { keys: ["←", "→"], label: "Other pictures of the cell, when open" },
        { keys: ["A"], label: "Approve" },
        { keys: ["X"], label: "Reject" },
        { keys: ["R"], label: "Retry" },
        { keys: ["S"], label: "Retry with the same seed" },
        { keys: ["/"], label: "Go to the filters" },
      ],
    },
    {
      title: "Everywhere",
      shortcuts: [
        { keys: [modKey("K")], label: "Command palette" },
        { keys: ["?"], label: "This help" },
      ],
    },
  ];
}
