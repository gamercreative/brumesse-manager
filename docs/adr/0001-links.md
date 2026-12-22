# ADR 0001: safe links between machines

Status: proposed 2026-12-22 for review, and built in the same pull request (phase 2.4, version 2.7).

## The problem

Up to 2.6 every linked machine holds the same pairing key, and requests travel as plain HTTP. They are signed, so
nobody can forge or replay one, but:

- Anyone on the same Wi-Fi can read the answers: prompts, logs, and the llama.cpp API key.
- Every linked machine may do the same things. There is no "look, but don't touch".
- Removing one machine means a new key, and linking all the others again.

## The decision

### One key per device

Each machine that may control this one is a **device** in this machine's `remote.json`, with an id, a name, its own
random 192-bit key and its rights. Revoking deletes the record. The file is read on every request, so that works at once.

| Right | Lets the device |
|---|---|
| `view` | read status, pages, panels, the allowed logs and benchmarks. Every device has it |
| `engine` | run the actions marked `engine`, edit presets, run benchmarks, and see model API keys |
| `chat` | use every `/api/chat` route, while `chat_enabled` and `chat_remote` are on too |

A new device gets `view` and `engine`, which is what a linked machine can do today, except chat. Chat is a tick box.
Actions marked `system` stay on the machine itself, whatever the rights.

**One guard.** `_Base.dispatch` checks the right before a route runs. A route doesn't have to ask for one: anything
under `/api/chat` needs `chat`, any other `POST` needs `engine`, any other `GET` needs `view`. So a new route that
forgets about rights gets the strict answer.

### What is signed

HMAC-SHA256 with the device's key over: a version label, the device id, method, path with query, time, a one-time nonce
and the hash of the body. The key itself is sent never. The 60-second window and the nonce check stay as they were.
The name the runner shows and logs comes from its own record, not from what the caller says it is.

### Encryption

The runner speaks only TLS (1.2 or later). It makes its own certificate once, with the `openssl` command, which macOS and
Ubuntu Server both ship with. Python's standard library can use a certificate but not make one. The certificate and its
private key are one file in the state folder, mode 600.

No authority vouches for that certificate. The **pairing code** does: it carries the SHA-256 fingerprint of the
certificate, together with the device's id and key. The configurator finishes the TLS handshake, compares the
fingerprint, and only then sends the request. This is called pinning, and SSH does the same with `known_hosts`. SSH
usually trusts the first key it sees. Here even the first connection is checked, because the fingerprint came with the code.

```mermaid
sequenceDiagram
    participant You
    participant Pro as Pro (runner)
    participant Air as Air (configurator)
    You->>Pro: Add a device "Air", choose its rights
    Pro-->>You: Pairing code, shown once
    You->>Air: Paste the address and the code
    Air->>Pro: TLS handshake
    Pro-->>Air: Certificate
    Note over Air: Fingerprint differs from the code?<br/>Stop. Nothing was sent.
    Air->>Pro: Signed request, encrypted
    Note over Pro: Known device? Signature, time, nonce?<br/>Does it have the right?
    Pro-->>Air: Answer, encrypted
```

The configurator never falls back to plain HTTP. When something speaks plain HTTP to the runner, the runner reads
nothing into it, runs nothing, and answers "update Brumesse", which an older window can show.

The code is a password: whoever has it is that device. The window shows it once, no route returns it again, and it is
never logged. Lost it? Revoke the device and add it again.

## Getting from the old pairing to the new one

| Runner | Configurator | What happens |
|---|---|---|
| 2.7 | 2.7, linked before | The old link moves over by itself, with `view` and `engine`. For chat, pair again |
| 2.7 | 2.5.1 | Refused, with "update Brumesse on the machine you're controlling from" |
| 2.5.1 | 2.7 | Refused, with "update Brumesse there". Nothing is sent |
| 2.7 | 2.7, never linked | Pair with a code |

**How an old link moves over.** An old link has the shared key but no fingerprint. Both sides know that key, so the
runner can prove its certificate with it: the configurator sends a random number, and the runner answers with an HMAC,
under the shared key, of that number and its fingerprint. Someone in the middle has a different certificate and can't make
that proof. The configurator then stores the fingerprint and pins it from then on. That random number is the only thing
ever sent before a fingerprint is checked, and it says nothing about you.

The shared key shows up on the Devices page as "Older links", and can be revoked like any device. No new one is ever made.

For akram's machines: the Air and the Pro aren't linked yet, so update both and pair once with a code.

## What this doesn't cover

- **The models' own ports.** Qwen Code or Hermes on the Air talk to llama.cpp (8080) or Ollama (11434) on the Pro
  directly, in plain HTTP. This protects Brumesse's link, not those. Use Tailscale or a trusted network for them.
- A stolen state folder. It holds the keys, as it does today. Revoke the device on the runner.
- Work a device started before it was revoked goes on: a queued chat turn, a running benchmark.

## Alternatives

- **Tailscale only.** Encrypted and simple, but the home server must work without it (decided earlier).
- **TLS client certificates instead of HMAC.** One mechanism fewer, but every machine would need a certificate, and the
  signature, replay check and tests we have would be thrown away.
- **Encrypting with the shared key ourselves.** No `openssl` needed, but the standard library has no cipher, and
  home-made encryption is how such things go wrong.
- **Trust the first certificate seen.** No fingerprint in the code, but the first connection is then open to a middleman.
- **Keep plain HTTP for old links.** Easier to move over, but every runner would keep an unencrypted door open.
- **Codes that expire.** Safer if a code leaks before its first use. Left out: the Devices page shows a device that never
  connected, and one click revokes it.
