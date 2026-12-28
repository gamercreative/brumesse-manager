# Contributing

Thanks for helping. Small, focused changes are the easiest to take in. For a bigger one, open an issue first,
so we can agree on the idea before you write it.

## Report a problem

Open an [issue](https://github.com/gamercreative/brumesse-manager/issues/new/choose). Look through a log before
you paste it: it can hold names of files and machines. Never paste a pairing code or an API key.

If you found a way around a protection (the local token, the links between machines, what an agent may do),
please don't describe it in public. Open an issue that only says you found one, and we'll agree on a private
way to send the details.

## Run it from a copy

This starts a second Brumesse with its own empty settings, beside the one you use:

```bash
T=$(mktemp -d)
HOME=$T XDG_CONFIG_HOME=$T/c XDG_STATE_HOME=$T/s python3 manager.py serve --port 18799
```

Then open <http://127.0.0.1:18799>. On a Mac, `./build-app.sh` builds the app around your copy.

## Test it

```bash
T=$(mktemp -d); HOME=$T XDG_CONFIG_HOME=$T/c XDG_STATE_HOME=$T/s python3 -m unittest discover -s tests
for f in $(git ls-files 'ui/js'); do node --input-type=module --check < "$f" || echo "BAD $f"; done
swiftc -typecheck app/main.swift        # macOS only
```

With Node.js installed, the first line also tests the window's JavaScript. GitHub runs all of this on Linux and
macOS, and opens every page in a real browser (`tests/smoke/window.mjs`).

## Rules

1. The app is Python 3.9 standard library and plain JavaScript. No build step and no new dependency.
2. Imports point down the layers in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). What differs per system goes in
   `hm/platform/`.
3. Text from an agent, a repo or a linked machine is untrusted: `esc()` or `textContent`.
4. Commands run as argument lists, never through a shell.
5. Keys are never logged, sent to the window or saved in the settings.
6. A bug fix comes with a test that fails without it.
7. What you can see follows [docs/DESIGN.md](docs/DESIGN.md): its tones, one of its four signs, one light on a page.

By sending a change you agree that it is licensed under the [Apache License 2.0](LICENSE), like the rest.

## Add an engine or a page

To add an engine (LM Studio, MLX, vLLM, …), write `hm/<engine>.py`:

- Register a card with `@component("key", "Label", order)`.
- Register its actions with `@action("start:key", scope="engine")`, or `scope="system"` for anything a linked
  machine must not do.
- Import it in `hm/server.py`.
- If it needs a command of the system, add it to `hm/platform/` and call it through `P`. An action only some
  machines can do takes `needs="<feature>"`.

The Overview then shows the card with Start, Restart and Stop, the terminal gets `start key`, and linked machines
get exactly the actions marked `engine`.

A new page is usually Python only: `registry.page(...)` plus `@registry.panel(...)` functions that return data.
It can also be a drop-in folder, see [modules/README.md](modules/README.md). A page that needs its own controls is
a file in `ui/js/pages/`, registered with `custom=True` and listed in `CUSTOM` in `ui/js/main.js`.
