# Chat Formatting Rendering

## What was broken

The mobile frontend chat was showing assistant answers as plain text. If the backend returned markdown-style content like `**bold**`, lists, headings, or tables, users saw the raw symbols instead of formatted output.

## What changed

The chat renderer in `IQ/frontend/src/components/DuxIQChat.tsx` now converts common markdown patterns into native UI elements:

- bold text
- headings
- bullet lists
- numbered lists
- block quotes
- simple markdown tables

Tables are also rendered in a more readable assistant-style layout:

- alternating row backgrounds
- numeric alignment from markdown table syntax like `---:`
- status values such as `SUCCESS`, `FAILED`, and `SETTLED` shown as pills
- a cleaner bordered container instead of raw pipe-separated text

For transaction-style and settlement-style tables on mobile, the renderer now prefers stacked cards over a wide horizontal grid. This makes answers like "last 10 transactions" easier to scan on a phone.

The parser is also tolerant of looser ASCII pipe tables, not only perfect markdown tables. That matters because model responses may vary slightly in spacing or trailing pipes even when the content is clearly tabular.

This keeps the same DUX IQ chat design, but the answers read more like modern assistant products instead of raw markdown.

## How to verify

1. Open the frontend chat.
2. Send a prompt that returns formatted content, or use the E2E mock prompt `formatting test`.
3. Confirm that:
   - bold text does not show raw `**`
   - lists appear as actual list rows
   - generic tables render in a bordered grid
   - transaction/settlement tables render as stacked cards
   - normal plain-text answers still look unchanged

## Noise vs real issues

- Real issue: raw markdown markers like `**text**` appearing in chat bubbles.
- Not this issue: browser extension warnings, Expo dev overlay messages, or unrelated network errors from unavailable backend routes.
