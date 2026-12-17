# Solorion Node — MVP (Phase 1)

One installable background program that enrolls any computer into the
Solorion fleet: owner-approved enrollment, a per-device mTLS identity
issued by a small hub CA, an MCP-shaped tool surface (shell, files,
screenshot, system info), a hub-side device registry, and an audit log
of every dispatched call. Design: `~/workspace/solorion-node/DESIGN.md`
(Cooper VM) / TRK-0866.

## Pieces

| Binary | Role |
|---|---|
| `solorion-hub` | Hub daemon for Tritium: CA, registry, enrollment server, mTLS dispatch server, localhost admin API, audit log. Plus the owner CLI (`code`, `devices`, `approve`, `call`). |
| `solorion-node` | Node agent for any machine: `enroll`, `run`, and a service wrapper (`install`/`start`/`stop`/... via kardianos/service). |

## Flow

1. Hub runs on Tritium: `solorion-hub serve --state ~/solorion-hub-state`
   - enrollment HTTPS on `:8801`, dispatch mTLS on `:8802`, admin API on `127.0.0.1:8803`.
2. Owner mints a one-time code (10-minute TTL): `solorion-hub code`
3. On the new machine:
   `solorion-node enroll --hub https://<hub>:8801 --code XXXX-XXXXX --hub-dispatch <hub>:8802`
   The node generates its keypair on-device (the private key never
   leaves), sends a CSR, and waits as a **pending** device.
4. Owner approves: `solorion-hub devices` then `solorion-hub approve <device-id>`.
   The hub CA signs the device certificate; the node picks it up.
5. `solorion-node run` — the node dials the hub dispatch port with its
   client certificate and holds the connection open (outbound-only).
   The hub routes tool calls down it and writes every call to
   `audit.jsonl` in the hub state dir.

Device identity: the device ID is derived from the node's public key
(`dev-<sha256 fingerprint>`), so identity is bound to the keypair.

## Transports

- `tcp` (default): mTLS over any reachable network path — on the fleet
  today that is the machines' existing Tailscale connections.
- `tsnet`: the node embeds Tailscale (`tailscale.com/tsnet`) and dials
  the hub through its own program-level tailnet identity. Requires a
  Tailscale auth key in `TS_AUTHKEY` (or prior tsnet state) — minting
  keys automatically via an OAuth client is the one Phase 1 piece that
  needs Tailscale admin setup on Scotty's account; see the build
  report. The device-certificate layer is identical either way, by
  design (design §4: the cert layer is independent of the tailnet
  layer).

## Tools (MCP-shaped: initialize / tools/list / tools/call)

`shell_exec`, `file_read`, `file_list`, `file_write`, `screenshot`,
`system_info`. The hub enforces the capability each tool needs
(`shell`, `files`, `screenshot`) against the capabilities the device
advertised at enrollment.

Screenshot honesty: Windows capture works when the agent runs in an
interactive user session (a Session 0 service cannot see the desktop —
design §3's two-process split is Phase 3). On a headless Linux node the
tool returns a clear "no desktop session" error rather than a fake
image.

## Known MVP caveats

- Enrollment bootstrap skips TLS verification for the two enrollment
  calls only; the one-time code is the shared secret for that exchange
  (Teleport-style token join). The CA certificate returned by the hub
  is pinned for all dispatch traffic.
- The admin API is plain HTTP bound to 127.0.0.1 on the hub host.
- Revocation (design §4's triple action), self-update, telemetry
  shipping, SSH endpoint, and the session-helper tray are Phase 2/3.
