<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner/bugbay-banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/banner/bugbay-banner-light.png">
  <img alt="bugBAY: One bay per product, where tickets move through lanes." src="docs/banner/bugbay-banner-light.png" width="100%">
</picture>

# bugBAY

![Drive it with Grok!](https://img.shields.io/badge/%E2%9C%A6-Drive%20it%20with%20Grok%21-6d28d9?style=for-the-badge&labelColor=b45309)

Working Pocket ROM — local bug and request bay. Exported as-is in its current working condition.

A Pocket ROM by Big Box, shared as part of [me & grok](https://github.com/meandgrok).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/bugbay-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/bugbay-light.png">
  <img alt="bugBAY desk showing tickets grouped into My turn, Agent&#x27;s turn, Talking, and Paused, with a product bay listed below." src="docs/screenshots/bugbay-light.png" width="100%">
</picture>

## Drive it with Grok!

bugBAY can be driven hands-free by an AI agent. Talk to your agent in chat
("file a bug in the Sample Game bay", "what tickets are waiting on me?")
and it can read the desk, file tickets, reply, and move tickets between
lanes through bugBAY's command-line tool, `prod/rqp_sys/rqp.py`.

And you can watch it happen. The bugBAY page has a **Follow** button (on by
default; clicking it shows "Following agents" or "Not following"). While
Follow is on, when an agent changes or points at a bay or ticket, your open
page jumps to that bay or ticket, and the page refreshes to show the change.
While you are writing a reply or have a dialog open, the page doesn't jump
away from you. Changes the Owner makes from the page don't move anyone's
view.

Grok is the agent this was built with, but it isn't tied to Grok: any AI
agent that can run commands in a terminal on your computer can drive it
the same way, using bugBAY's command-line tool.

A few things an agent can do from a terminal, while bugBAY is running:

```
python prod/rqp_sys/rqp.py file --bay CHI --kind BUG --body "The save button does nothing"
python prod/rqp_sys/rqp.py reply CHI·A --text "Fixed, ready to check"
python prod/rqp_sys/rqp.py lane CHI·A --to test
python prod/rqp_sys/rqp.py inbox --lane test
python prod/rqp_sys/rqp.py view goto CHI·A
```

New tickets always land in the discussion lane. An agent can move a ticket
from the run lane to the test lane; other lane moves, and changing priority,
sealing, reopening, or trashing a ticket, need the Owner to ask for that
exact change (`--owner-asked`). Writes move the open page unless the agent
adds `--no-focus`. `view goto` moves the page to a bay or ticket without
changing anything. `python prod/rqp_sys/rqp.py --help` lists every command.

## How to run standalone

bugBAY needs Python 3.10 or newer and has no other dependencies. It keeps its data (bays and tickets) in a store folder outside the app, chosen with the `REPREQ_STORE` environment variable. If `REPREQ_STORE` is not set, the server looks for the shared ROM data root and exits with an error when it is not found, so set it before starting.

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

bugBAY also runs as one of several Pocket ROMs on a shared Surface through the Pocket ROM launcher. In that setup `run.bat` starts it inside the deck host window; `run.bat` expects `ROM_DECK` to be present in the surrounding Pocket ROMs folder layout, so on its own it will report that the deck host is missing. For a standalone copy, use the commands above.

## Current condition

Working Pocket ROM — local bug and request bay. Exported as-is in its current working condition.

This export leaves out local runtime data (saved stores, settings kept in `*.local` files, environment files, and backups), so a fresh copy starts clean.

## Credits

Made by Big Box.

Repository: [meandgrok/repreq](https://github.com/meandgrok/repreq)
