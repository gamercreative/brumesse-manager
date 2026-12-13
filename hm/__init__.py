"""Brumesse engine: run and watch the local model stack on a Mac.

Modules, roughly in dependency order:

  paths, util, config, jobs, registry   plumbing (no knowledge of any engine)
  system                                memory, GPU limit, stay awake, network addresses
  gguf                                  reads GGUF headers (architecture, context, engram/MTP tensors)
  ollama, llama, hermes                 one module per thing the manager runs
  engines                               rules between engines (one engine at a time)
  library                               GGUF files + Ollama models, tuned llama.cpp presets
  processes, lifecycle, clients, remote everything built on top of the engines
  status, server, cli                   what the window and the terminal talk to
  migrate                               one-time move from the old name (Hermes Manager)

To add an engine: write a module that registers its card with @registry.component and its
actions with @registry.action, then import it in server.py. Nothing else needs to change.
"""

VERSION = "2.2"
