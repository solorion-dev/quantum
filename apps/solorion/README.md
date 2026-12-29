# Solorion App (`Solorion-v0.1-development`)

Official unified Solorion app for **Windows** (Electron) and **Android** (Capacitor) from one React 19 + TypeScript + Vite codebase inside the `solorion-dev/quantum` monorepo (`apps/solorion/`).

## Features (MVP)
- **Existing Solorion/Quantum Auth** — Tailscale identity headers / Hub session cookie + `/api/login` (no separate password database).
- **Dashboard** — Tritium online status, active announcement banner, CPU/RAM/swap/load/uptime, GPUs/VRAM, storage bars, backups, and alerts.
- **Services** — Live registry & probes with category filters, search, Tailscale-first + LAN secondary links, and safe read-only log viewer (`GET /api/logs`, no unrestricted shell).
- **Mail (Read-only MVP)** — Calls existing `hub-api` MCP mail tools (`quantum_mail_mailboxes`, `quantum_mail_list`, `quantum_mail_read`) via Bearer worker key. Links directly to Roundcube (`https://mail.solorion.dev`) to compose/send.
- **Tasks** — Connects directly to the self-hosted Tracker (`tracker-board` `:8443` / `:7654`) for browsing, filtering, viewing, and updating `TRK-*` items.
- **Updates & Info** — Live editor for the Estate Announcement banner (`GET`/`PUT /api/announcement`, admin RBAC enforced server-side).
- **Settings** — Tailscale/LAN URLs, preference toggle, masked MCP key (local only, never logged), Obsidian Dark / Solorion Light theme, connection test, and version/channel display (`Solorion-v0.1-development`).

## Commands
```bash
npm install
npm run dev          # local Vite dev server (http://127.0.0.1:5178)
npm run typecheck    # TypeScript strict check
npm test             # Vitest unit tests
npm run build        # Production dist/ (base: './')
npm run test:e2e     # Playwright Chromium E2E + Windows & Android screenshots
```

## Windows Packaging (Electron)
```bash
npm run desktop:setup
npm run desktop:dev
npm run desktop:build   # Builds NSIS installer + portable .exe in release/
```

> Code-signing certificates and public distribution require Scott's explicit approval.

## Android Packaging (Capacitor)
```bash
npm i @capacitor/core @capacitor/android @capacitor/cli
npm run build
npm run cap:add-android
npm run cap:sync
```

> Release keystore signing and Play Store / APK publishing require Scott's explicit approval.
