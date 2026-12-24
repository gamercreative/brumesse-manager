# Brumesse on a Linux server

For a server with no screen, such as an Ubuntu Server mini PC: Brumesse runs there as a systemd
user service, and a Mac's window controls it over the network (see [Linking machines](LINKING.md)). Models run
on the CPU in RAM. Fans, the GPU memory limit, stay awake and Hermes desktop are Mac-only and don't
appear for a Linux machine.

1. Python 3.9 or newer (Ubuntu 22.04 and later have it), and the engines you want:
   [Ollama](https://ollama.com/download/linux) (its installer creates `ollama.service`),
   llama.cpp's `llama-server` in `~/.local/bin`, `/usr/local/bin` or `~/llama.cpp/build/bin`, Hermes.
2. Clone this folder, then from it: `./install-linux.sh --ollama`
   - installs and starts the `brumesse.service` user unit (no sudo);
   - `--ollama` installs a small root-owned helper (`/usr/local/lib/brumesse/ollama-helper`) and a
     sudo rule that lets you run only that helper without a password. It can start, stop and
     restart `ollama.service` and write Brumesse's `OLLAMA_*` settings into a systemd drop-in,
     nothing else. Leave the flag out if Brumesse shouldn't touch Ollama.
3. The script then prints what is still yours to decide:
   - `sudo loginctl enable-linger $USER`, so Brumesse starts at boot without anyone logging in;
   - `sudo usermod -aG systemd-journal $USER`, so Brumesse can read Ollama's log.

If Brumesse crashes, systemd starts her again, and what you had stopped stays stopped. After 3 restarts in half
an hour it leaves her off; look at the journal, then `systemctl --user reset-failed brumesse` and
`systemctl --user start brumesse`. A service installed before version 2.10 gets this limit when you run
`./install-linux.sh` again.

llama.cpp runs in its own transient user unit (`brumesse-llama`), so restarting Brumesse never
stops the model. `systemctl --user status brumesse brumesse-llama` and
`journalctl --user -u brumesse` show what they're doing. `./install-linux.sh --uninstall` removes
the service (your settings stay).
