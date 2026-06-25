# DUX IQ Frontend

Expo Router / React Native Web frontend for the DUX IQ merchant experience.

## Main Commands

```bash
npm install
npm run web
npm run lint
npm run build
npm run test:e2e
```

## Runtime Configuration

`EXPO_PUBLIC_BACKEND_URL` controls the API origin for local development. In Docker/nginx deployment, leave it empty so browser calls use the same origin and `/api/*` is proxied to the backend container.

```bash
EXPO_PUBLIC_BACKEND_URL=http://localhost:8000
```

## Verified Flows

The Playwright suite covers:

- dashboard chat
- markdown and transaction-card rendering
- settlement contextual chat
- transactions and terminals chat entry points
- disputes chat and evidence upload
- resilience paths for API failures

Run:

```bash
npm run test:e2e
```

## Production Build

```bash
npm run build
```

The web export is written to `dist/` and served by `nginx` in the frontend Docker image.
