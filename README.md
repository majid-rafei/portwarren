# PortWarren

A desktop app for people with many SSH connections and port forwards. It keeps
them organised, reconnects them when they drop, and gives you a shell on each
server. It runs on Linux and Windows.

- Connections in groups, with search and a tray menu
- Local (`-L`), remote (`-R`) and SOCKS (`-D`) forwards, each with its own switch
- Automatic reconnection with growing delays, also after sleep or a network change
- Warnings when two connections want the same local port
- Jump hosts and proxy commands
- Built-in terminal (xterm.js), several shells per connection
- Parallel links: spread a port's connections over several SSH connections
- Health checks that restart a link when it stalls
- Key or password login
- Import from `~/.ssh/config`; export and import as JSON
- A window that adapts from narrow to wide

PortWarren uses your system's `ssh`, so your keys, `ssh-agent` and
`known_hosts` work as usual. It never changes your SSH config. A password you
save goes into the system keyring (GNOME Keyring, Windows Credential Manager);
key passphrases are not stored.

## Download

Get the latest version from the
[releases page](https://github.com/majid-rafei/portwarren/releases/latest).
Both packages include Python and the libraries; you only need the OpenSSH client.

- **Ubuntu 22.04 or newer (64-bit):** `sudo apt install ./portwarren_<version>_amd64.deb`
- **Windows 10 / 11 (64-bit):** run `PortWarren-<version>-setup.exe`. The
  installer is not code-signed, so SmartScreen may warn you: choose
  **More info → Run anyway**.

## Run from source

You need the OpenSSH client and [uv](https://docs.astral.sh/uv/). uv fetches
Python and the libraries itself (several hundred MB on the first run).

### Ubuntu / Debian

```sh
sudo apt install openssh-client
curl -LsSf https://astral.sh/uv/install.sh | sh    # then open a new terminal
./run.sh
```

If the window does not open on an X11 session, install the library Qt needs:
`sudo apt install libxcb-cursor0`.

The tray icon needs the AppIndicator extension on GNOME. Ubuntu has it enabled;
on other GNOME desktops install "AppIndicator and KStatusNotifierItem Support".

### Windows 10 / 11 (PowerShell)

```powershell
ssh -V                            # should print an OpenSSH version
winget install astral-sh.uv       # then open a new PowerShell window
.\run.cmd
```

If `ssh` is missing, run this in an **administrator** PowerShell:

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0
```

## Using one folder from both systems (dual boot)

The code can be shared, but Python environments cannot. `run.sh` keeps the Linux
one in `~/.venvs/portwarren`; Windows uses `.venv` inside the folder. If you run
`uv` by hand on Linux, set this first:

```sh
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/portwarren"
```

Each system has its own `~/.ssh` folder and its own saved connections. To copy
connections across, use **File → Export connections**, then **File → Import connections** on the other
system. Check key paths after importing; `~/.ssh/...` works on both.

## First steps

1. **Import from SSH config**, or **+ New connection**. **Browse…** fills in the
   private key file or the proxy program. Other SSH options are under **Advanced**.
2. For a server you have not logged in to before, open the **Terminal** tab,
   press **+ New shell** and accept its key. The background connection cannot
   ask that question itself.
3. Add port forwards and press **Connect**.

Importing copies the hosts into PortWarren. Later edits to `~/.ssh/config` are
not picked up; import again after deleting the connection.

## Parallel links and health checks

**Connection → Parallel links** above 1 opens that many SSH connections. Your
applications still use one port; each new connection to it goes to the least
busy healthy link. One TCP connection stays on one link, so a single download
gets no faster. This applies to local and SOCKS forwards, and changing a forward
reconnects the links.

**Reconnection → Health check** sends a tiny request through every link at an
interval. After several unanswered checks the link is restarted, which cuts the
connections running through it. Set the interval to "off" to disable this.

## Keys, passwords and passphrases

The background connection cannot prompt for a passphrase, so a protected key
must be loaded into `ssh-agent`.

For a server without a key, type the password in the **Connection** tab and
save. It is used for the forwards and typed into the built-in terminal for you.
Accept a new server's key in the Terminal tab first. Saved passwords are not
part of exported connections. If the server refuses one, PortWarren stops
retrying so that your address is not banned. This needs OpenSSH 8.4 or newer
(`ssh -V`); older Windows 10 versions ship 8.1.

### Linux

```sh
ssh-add ~/.ssh/id_ed25519       # asks for the passphrase
ssh-add -l                      # lists loaded keys
```

GNOME's agent can remember the passphrase in your login keyring when it asks in
a dialog. If `ssh-add` says it cannot reach an agent, run
`eval "$(ssh-agent -s)"` and start PortWarren from that same terminal.

Create a key and copy it to a server:

```sh
ssh-keygen -t ed25519
ssh-copy-id -p 22 user@server
```

### Windows

Turn on the agent once, in an **administrator** PowerShell:

```powershell
Get-Service ssh-agent | Set-Service -StartupType Automatic
Start-Service ssh-agent
```

Then, in a normal PowerShell (the key stays loaded after a restart):

```powershell
ssh-add $env:USERPROFILE\.ssh\id_ed25519
ssh-add -l
```

Create a key and copy it to a Linux server:

```powershell
ssh-keygen -t ed25519
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh -p 22 user@server "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

## Open it like any other program

Add PortWarren to the applications menu once, after the setup above:

```sh
./run.sh --install-shortcut          # Linux
```

```powershell
.\run.cmd --install-shortcut         # Windows
```

Then search for **PortWarren** in the Ubuntu applications overview or the Windows
Start menu. Pin it to the dock or taskbar if you like. If it is already running
in the tray, the shortcut opens its window. **File → Show in applications menu**
adds or removes the entry, and so does `--remove-shortcut`. Run the install
command again if you move the project folder.

## Start at login

**File → Start at login** starts PortWarren in the tray. Connections with
"Connect when the app starts" then connect by themselves. If you move the
project folder, switch the option off and on again.

## Where things are stored

| System  | Folder                                                  |
|---------|---------------------------------------------------------|
| Linux   | `~/.config/portwarren/`                                 |
| Windows | `%APPDATA%\portwarren\`                                 |

`connections.json` holds your connections. It contains host names and user
names, so treat it as private. The `ssh/` folder holds the configs PortWarren
generates. Set `PORTWARREN_CONFIG_DIR` to use another folder.

## Troubleshooting

| Message | What to do |
|---|---|
| Host key verification failed | Open the Terminal tab once and accept the key. If the server was reinstalled: `ssh-keygen -R server`, or `ssh-keygen -R "[server]:port"` for a port other than 22. |
| Permission denied | Load the key with `ssh-add`, and check user and key file. |
| Port in use | Another program or an old `ssh` holds it. Linux: `ss -ltnp \| grep :8080`. Windows: `netstat -ano \| findstr :8080`. |
| Needs admin rights (Linux, port below 1024) | Use a higher port. |
| Port refused on Windows | It may be reserved: `netsh int ipv4 show excludedportrange protocol=tcp`. |
| Server refused (remote forward) | The server's `sshd` must allow TCP forwarding, and the port must be free there. |

The **Log** tab shows what `ssh` reported.

## How it behaves on each system

- **Linux:** one `ssh` process per connection. Forwards are added and removed
  with `ssh -O`, without reconnecting.
- **Windows:** Windows' OpenSSH lacks that feature, so each forward has its own
  `ssh` process and logs in separately. Strict servers may limit many logins.
- A forward opened on the server side listens on the server's loopback address
  unless its `sshd` allows otherwise (`GatewayPorts`).

## Development

```sh
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/portwarren"   # Linux, shared folder only
uv run pytest
```

The end-to-end tests start a private `sshd` on localhost. They are skipped if
none is installed (`sudo apt install openssh-server`), or point
`PORTWARREN_TEST_SSHD` at one. They do not run on Windows.

### Standalone build

PyInstaller builds for the system it runs on:

```sh
uv run --with pyinstaller pyinstaller --noconsole --name PortWarren --collect-data portwarren --collect-all keyring portwarren/__main__.py
```

The result is in `dist/PortWarren/`.

## Bundled software

`portwarren/assets/` includes [xterm.js](https://github.com/xtermjs/xterm.js)
and its fit addon, under the MIT licence (`assets/LICENSE-xterm.txt`).

## Licence

[MIT](LICENSE). Copyright © 2027 Majid Rafei.

The packaged builds also contain Python, [PySide6 and Qt](https://doc.qt.io/qtforpython-6/)
(LGPL v3) and other libraries under their own licences.
