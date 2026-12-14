# Connor for Orca

A right-sidebar panel listing every running Connor: project, session, live state, which one has the
mic and its reply speed. Buttons give the mic to one Connor (or mute all), set its speed (0.5x, 1x,
1.5x) and jump to its terminal in Orca (or to the workspace of its folder). A status bar item names
the Connor that has the mic; pressing it passes the mic to the next one. Two palette commands do the
same: "Connor: pasar el micrófono al siguiente" and "Connor: silenciar todos".

The worker (`src/worker.ts`) reads and writes Connor's registry in `~/.local/state/connor`
(`CONNOR_STATE_DIR` overrides it) with the same rules as `connor/instances.py` (`src/registry.ts`),
checks it every second and pushes changes to the panel.

## Install

```sh
orca plugin install ./integrations/orca     # from a clone of the connor repo; Orca asks you to approve it
```

It asks for `workspace:read` (find the workspace of a Connor's folder) and `workspace:write` (focus its
terminal or open that workspace), and runs a Node worker on your machine.

## Develop

```sh
orca plugin test .            # src/*.test.ts(x)
orca plugin check .           # renders the panel in each src/panel.check.ts scenario
orca plugin dev watch . --check --shot .orca/shots
orca plugin dev request . connor.list
```
