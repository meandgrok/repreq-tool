![REPREQ](header.png)

# REPREQ

Working Pocket ROM — local bug and request bay. Exported as-is in its current working condition.

A Pocket ROM by Big Box, shared as part of [me & grok](https://github.com/meandgrok).

## How to run standalone

REPREQ needs Python 3.10 or newer and has no other dependencies. It keeps its data (bays and tickets) in a store folder outside the app, chosen with the `REPREQ_STORE` environment variable. If `REPREQ_STORE` is not set, the server looks for the shared ROM data root and exits with an error when it is not found, so set it before starting.

From the repository root:

**Windows (Command Prompt)**

```bat
set REPREQ_STORE=.\local-store
python prod\rqp_sys\server.py
```

**Windows (PowerShell)**

```powershell
$env:REPREQ_STORE = ".\local-store"
python prod\rqp_sys\server.py
```

**macOS / Linux**

```sh
export REPREQ_STORE=./local-store
python3 prod/rqp_sys/server.py
```

The server creates the store folder if it does not exist and prints the address it is listening on. By default that is `http://127.0.0.1:43193/` (this computer only). Set `REPREQ_PORT` to use a different port.

## Running on a shared Surface

REPREQ also runs as one of several Pocket ROMs on a shared Surface through the Pocket ROM launcher. In that setup `run.bat` starts it inside the deck host window; `run.bat` expects `ROM_DECK` to be present in the surrounding Pocket ROMs folder layout, so on its own it will report that the deck host is missing. For a standalone copy, use the commands above.

`run-lan.bat` starts a phone/LAN copy on port 43194, which only starts when a passphrase is present in `prod/lan.local`. That file is local configuration and is not included in this export.

## Current condition

Working Pocket ROM — local bug and request bay. Exported as-is in its current working condition.

This export leaves out local runtime data (saved stores, settings kept in `*.local` files, environment files, and backups), so a fresh copy starts clean.

## Credits

Made by Big Box.

Repository: [meandgrok/repreq](https://github.com/meandgrok/repreq)
