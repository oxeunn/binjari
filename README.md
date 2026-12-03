<p align="center">
  <img src="docs/icon.png" alt="" width="128" height="128">
</p>

<h1 align="center">Binjari</h1>

<p align="center">
  <b>See every GPU on your lab's servers at a glance: which ones are free, and who is running what.</b><br>
  A desktop app for macOS and Windows. Nothing to install on the servers.
</p>

<p align="center">
  <a href="https://github.com/oxeunn/binjari/releases/latest/download/Binjari.dmg"><img alt="Download for macOS" src="https://img.shields.io/badge/Download-macOS-2EA44F?style=for-the-badge&logo=apple&logoColor=white"></a>
  <a href="https://github.com/oxeunn/binjari/releases/latest/download/Binjari-Setup.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/Download-Windows-0078D4?style=for-the-badge&logo=windows&logoColor=white"></a>
</p>

<p align="center">
  <a href="https://github.com/oxeunn/binjari/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/oxeunn/binjari?label=release"></a>
  <a href="https://github.com/oxeunn/binjari/actions/workflows/build.yml"><img alt="Build" src="https://github.com/oxeunn/binjari/actions/workflows/build.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="Binjari showing three servers with their GPUs, users, and running commands">
</p>

*Binjari* (빈자리) is Korean for "an empty seat". It is for the moment before you launch a job, when you need to know whose run is on which GPU and where there is room for yours.

## Features

- **One window for all your servers.** A card per server with CPU load, RAM, disk, and every GPU's utilization, memory, temperature, and the last ten minutes of activity. Choose two, three (the default), or four columns under the **settings** button; more servers wrap onto the next rows. Every card is the height of a four-GPU server, and a server with more GPUs gets a wider card with its GPUs four to a column. To rearrange, drag a card by its title row onto another card: the two trade places and the rest stay put.
- **Who is running what.** Each busy GPU shows a chip per user with the memory they hold. Hover a chip to see the full commands they run, such as `python -u -m train --config ~/configs/h64.yaml`; data-loader workers fold into one line.
- **Free at a glance.** A GPU using under 1 GiB of memory and under 10% utilization is marked `free`. The header counts them, and clicking the count lists where they are.
- **Manage servers in the app.** Add, edit, and remove servers from the window: name, address, user, port, and password. Servers that accept your SSH key need no password. Binjari can also make a key of its own and install it on a server, which takes the password once and stores nothing.
- **A desktop widget (macOS).** Add **Free GPUs** from the widget gallery to see each server's GPUs on the desktop: green when free, otherwise filled by utilization, with who is using it in the large size. Closing the window keeps Binjari running in the background, so the widget stays current; click Binjari in the Dock to show the window again, and quit with **Binjari → Quit** (Cmd+Q). When Binjari is not running, the widget says so.
- **Reconnects when your network changes.** When you switch Wi-Fi, connect or drop a VPN, or wake the computer, Binjari opens fresh connections and retries unreachable servers right away instead of waiting out their backoff.
- **Updates itself.** When a newer release is out, Binjari downloads it in the background, checks it against the release's checksum, and offers **Restart to update**. If you keep working, it installs when you quit.
- **Agentless.** Binjari connects over SSH and runs `nvidia-smi` and `ps` every 10 seconds. Nothing is installed or left running on the servers.

## Install

Download from the [latest release](https://github.com/oxeunn/binjari/releases/latest). The app carries everything it needs, so there is nothing else to install.

### macOS

1. Open `Binjari.dmg` and drag **Binjari** into **Applications**.
2. The first time you open it, macOS may say it cannot verify the developer. Open **System Settings → Privacy & Security**, scroll down, and click **Open Anyway**. Binjari is signed ad hoc but not notarized by Apple, so macOS asks once.

Requires an Apple silicon Mac (M1 or later) running macOS 11 or later.

### Windows

1. Run `Binjari-Setup.exe`. It installs for your account only, with no administrator rights, and adds **Binjari** to the Start menu.
2. If Windows SmartScreen says it protected your PC, click **More info → Run anyway**. The installer is not code-signed, so Windows warns once.

Requires 64-bit Windows 10 or 11. The window is drawn by Microsoft Edge WebView2, which comes with Windows.

To uninstall, use **Settings → Apps**. Your server list and passwords are kept.

### Updates

After the first install there is nothing to download by hand: Binjari updates itself as described above. If it cannot (for example, it runs from the DMG or from a folder you cannot write to), the notice links to the release page instead.

### Verify the download

Each file in a release has a matching `.sha256`.

```sh
shasum -a 256 Binjari.dmg                       # macOS
certutil -hashfile Binjari-Setup.exe SHA256      # Windows
```

## Getting started

1. Open Binjari and click **+ Add server**.
2. Enter a short name (`lab-a100`), the host name or IP address, your user name, and the port if it is not 22.
3. Enter the password, or leave it empty if the server accepts your SSH key.

The card fills in within a few seconds. To edit a server (its name, address, user, port, or password) or remove it, use the **⋯** menu on its card.

## Where your data lives

| What | Where |
| --- | --- |
| Server list | macOS: `~/Library/Application Support/Binjari/ssh_config`<br>Windows: `%APPDATA%\Binjari\ssh_config` |
| Passwords | macOS Keychain or Windows Credential Manager: one entry, service `Binjari`, account `passwords` |
| Binjari's SSH key | `id_ed25519` and `id_ed25519.pub` next to the server list |
| View settings | `settings.json` next to the server list |
| What the widget shows | `widget.json` next to the server list (server names, GPU use, and user names; no addresses or passwords). The widget can read only this file. |
| Logs | `logs/binjari.log` next to the server list |

The server list uses the OpenSSH config format, so you can edit it by hand; the app shows servers in the file's order. To reach the same servers with `ssh <name>` from a terminal, add this line to the top of `~/.ssh/config` on macOS:

```sshconfig
Include "~/Library/Application Support/Binjari/ssh_config"
```

## Gentle on your servers

- **One connection per server.** Each SSH connection stays open and is reused for every refresh.
- **No failed logins.** When a password is stored, Binjari logs in with the password only, so no rejected key attempts land in the server's auth log.
- **Backs off when a server is down.** A server that fails is retried after 1, 2, 4, and up to 15 minutes, so a wrong password cannot trip fail2ban. Changing its password retries at once. A network change also retries at once, except a server that refused the login: that one waits out its backoff on any network.

## Security

- The window talks to a local web server on `127.0.0.1` with a random port. Other machines on your network cannot reach it.
- Adding, removing, and changing passwords require a token that is created fresh each time the app starts.
- To notice new versions, Binjari asks GitHub for the latest release when it starts and every 12 hours. The request carries nothing but the app's version. Updates come only from this repository's releases and must match the published SHA-256 checksum before they install.
- Command lines are shown in full. That is the same information `ps` shows any user on the server, but if someone passes a secret on the command line, Binjari shows it too.

## Troubleshooting

- **A server shows "Unreachable".** Check that `ssh user@host` works from a terminal on the same computer.
- **macOS asks for your login password for "Binjari".** Binjari is asking to read its saved passwords. Enter your Mac login password and choose **Always Allow**. Since all passwords share one keychain entry, this happens at most once after each update.
- **Cards say "Waiting for keychain access".** Keychain access was denied, so Binjari connects to no server rather than fall back to SSH keys, which would log failed logins on servers that take only passwords. Click **Retry now** on any card to be asked again.
- **Something else is wrong.** Read the log (see [Where your data lives](#where-your-data-lives)). To log every request too, start Binjari with the environment variable `BINJARI_DEBUG=1`.

Bugs and ideas are welcome in [Issues](https://github.com/oxeunn/binjari/issues).

## Build from source

You need [uv](https://docs.astral.sh/uv/).

```sh
uv run binjari                  # open the app window
uv run binjari --no-window      # serve on a free port and print the URL
uv run binjari --status         # print one status snapshot as JSON
uv run scripts/demo.py          # the dashboard with made-up servers, for UI work
uv run --group dev pytest       # tests
uv run python verification/login_attempts.py   # exhaustive check of SSH login attempts (see .claude/skills/verify-login-attempts)
```

To build the installers:

| Platform | Command | Output |
| --- | --- | --- |
| macOS (needs Xcode) | `packaging/macos/build_app.sh` | `dist/Binjari.dmg` |
| Windows | `uv run --group build pyinstaller --noconfirm packaging/binjari.spec`<br>then `iscc /DAppVersion=1.0.0 packaging\windows\binjari.iss` with [Inno Setup](https://jrsoftware.org/isinfo.php) | `dist\Binjari-Setup.exe` |

### Releasing

GitHub Actions tests every push and builds both installers. To publish a release, set `__version__` in `src/binjari/__init__.py`, then push a matching tag:

```sh
git tag v1.0.0 && git push origin v1.0.0
```

The workflow builds and smoke-tests the DMG and the Windows installer, installs the latter silently and starts it, then attaches both, with their checksums, to a new release.

### Project layout

```
src/binjari/
  app.py            window, local web server, the 10-second poller, and the network watch (entry point)
  probe.py          collects nvidia-smi, ps, and system figures over SSH
  inventory.py      the server list and the passwords in the system keychain
  widget.py         writes widget.json and asks macOS to redraw the widget
  dashboard.html    the page
packaging/
  binjari.spec      PyInstaller: bundles Python and the libraries into the app
  macos/            build_app.sh (sign, DMG), dmg_settings.py, icons
  macos/widget/     the widget (SwiftUI), its build script, and render.sh to draw it to PNGs
  windows/          binjari.iss (Inno Setup installer), icon
  make_icon.py      draws every icon
scripts/demo.py     serves the dashboard with sample data
tests/
.github/workflows/build.yml
```

## License

[MIT](LICENSE)
