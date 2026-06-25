# Native Device Checklist

These checks stay manual until a dedicated mobile-native E2E runner is added.

## iOS / Android

- Launch the Expo app against the live backend.
- Select a real merchant from the login screen.
- Open chat from dashboard, settlements, transactions, terminals, and disputes.
- Confirm the keyboard does not cover the input row in the chat modal.
- Confirm the close button remains reachable after a long chat scroll.
- On disputes, use camera capture and gallery pick once each.
- Verify successful receipt upload and failed upload handling on device.
- Confirm permission prompts are shown only when needed and failure states are recoverable.
