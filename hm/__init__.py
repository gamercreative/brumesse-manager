"""Brumesse engine: run and watch the local model stack on a machine (macOS now, Linux next).

Modules, roughly in dependency order:

  platform                              everything that differs per OS (hm/platform/darwin.py, ...)
  paths, util, config, jobs, registry   plumbing (no knowledge of any engine)
  secure                                certificates and encryption for linked machines
  system                                memory, GPU limit, stay awake, network addresses
  gguf                                  reads GGUF headers (architecture, context, engram/MTP tensors)
  ollama, llama, hermes                 one module per thing the manager runs
  engines                               rules between engines (one engine at a time)
  library                               GGUF files + Ollama models, tuned llama.cpp presets
  comeback                              herself after a crash
  processes, lifecycle, clients, remote everything built on top of the engines
  logbook_store, logbook, reports,      the logs sorted into patterns, reports about them, and the
  logbook_page                          page for both
  chat_store, chat_proc, chat_git,      chats and turns, running programs for them, their branches,
  chat_agents, chat_worker              the agents, and the queue
  status, server, cli                   what the window and the terminal talk to

To add an engine: write a module that registers its card with @registry.component and its
actions with @registry.action, then import it in server.py. Nothing else needs to change.
OS commands (launchctl, systemctl, sysctl, ...) belong in hm/platform/, never in an engine module;
an action or card that only some machines can do passes needs="<feature>".
"""

VERSION = "2.10"
