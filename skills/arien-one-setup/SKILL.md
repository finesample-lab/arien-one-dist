---
name: arien-one-setup
description: Install Arien-One v0.1.0-rc.7.1 on Linux or an Apple silicon Mac, serve a folder of documents with per-person permissions, and confirm that two people asking the same question get different results. Use when someone asks to install, set up, try or evaluate Arien-One, or wants their documents searchable by an agent with permissions.
---

# Set up Arien-One

Arien-One is one program that indexes documents and live databases where they sit and gives each agent only what its user should see. This file takes a person from nothing to a working search on their own machine in about five minutes.

At the end they will have Arien-One serving a folder on `127.0.0.1:7878`, and a check showing that the owner and a second person get different answers to the same question.

## Rules for the agent

- Say what you are about to do before each step, in one line.
- Ask before using `sudo` or deleting anything.
- Ask before making the server reachable from another machine.
- Never print a token or paste one into chat. Refer to tokens by file path, as the commands below do.
- Run the installer as published. If a check fails, stop and report the message. Do not edit the script or skip verification.
- Leave the security defaults alone: connector isolation stays on, and plain HTTP stays on the local machine.
- Tell the person once that Arien-One is free to evaluate for 31 days, and that a longer evaluation, a pilot or production use goes through hello@finesample.com.

## 1. Check the machine

```sh
uname -s; uname -m
command -v curl python3 openssl
df -h "$HOME" | tail -1
```

- **Supported:** Linux on x86_64 or ARM64, and macOS on Apple silicon.
- **Needed:** `curl`, Python 3 and OpenSSL, about 700 MB of disk, and port 7878 free.
- **Anything else,** such as Windows or an Intel Mac: stop and point the person to the container image in the [README](https://github.com/finesample-lab/arien-one-dist/blob/main/README.md#run-it-on-your-infrastructure).

## 2. Install

Download the installer, then run it. It checks every file against fineSample's signed release manifest and installs nothing if a check fails.

```sh
curl -fsSLO https://raw.githubusercontent.com/finesample-lab/arien-one-dist/main/quick-install.sh
sh quick-install.sh
export PATH="$HOME/.local/bin:$PATH"
a-one --version
```

Expect `Verified OK` from the installer and `a-one v0.1.0-rc.7.1` from the last command. The files go in `~/.local/bin`. Offer to add the `export PATH` line to the person's shell profile, and ask before you edit it.

## 3. Choose what to serve

Ask the person which they want:

- **The two-file demo.** Quickest, and it shows permissions working.
- **A folder of their own.** Ask who should read which part of it.

For the demo:

```sh
mkdir -p demo/hr demo/public
printf '# Pay dates\n\nSalary is paid on the 25th of each month.\n' > demo/hr/payroll.md
printf '# Office\n\nThe office opens at 8am on weekdays.\n' > demo/public/office.md
```

A reading rule is a path and the people who should read it: `--readers 'hr/**=group:hr'`. Give one rule per path. A file that no rule covers takes its readers from its permissions on disk.

Before serving a folder of their own, run the preview and read the result back to the person, so they can confirm who reads what. It copies nothing:

```sh
a-one preview --folder ./demo --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

## 4. Start it

Run the server in a second terminal or in the background, and keep it running.

```sh
a-one serve --folder ./demo --readers 'hr/**=group:hr' --readers 'public/**=group:everyone'
```

For the demo, wait for `a-one is listening on` before asking a question. The wait is usually under half a minute. The earlier `a-one is serving` message can appear while the files are still being indexed. The server keeps its state in `./arien-data` and writes the owner's token to `./arien-data/owner.token`. If port 7878 is taken, add `--listen 127.0.0.1:7979` and use that port below.

## 5. Check that it works

Ask a question as the owner:

```sh
curl -s localhost:7878/v1/ask \
  -H "Authorization: Bearer $(cat arien-data/owner.token)" \
  -d '{"query": "when is salary paid"}'
```

Expect an `answer` that says salary is paid on the 25th, with a citation to `hr/payroll.md`.

Now create a second person, Ada, who is in `everyone` and not in `hr`, and ask the same question as her:

```sh
a-one dev-user ada --groups everyone
curl -s localhost:7878/v1/ask \
  -H "Authorization: Bearer $(cat arien-data/dev/ada.token)" \
  -d '{"query": "when is salary paid"}'
```

Expect `"abstained": true`, no answer and no citations. Ada is not told that a payroll file exists. Ask her when the office opens and she gets an answer from `public/office.md`.

`POST /v1/retrieve` takes the same request and returns the passages themselves in `evidence`. That is the call an agent makes when it writes its own answer.

Development users are for trying permissions on one machine. Real people sign in through an identity provider.

## 6. Tell the person what they have

Say it plainly:

- Arien-One is installed and serving their folder on this machine only.
- The same question gave the owner the pay date and gave Ada nothing, because of the reading rules.
- Ctrl-C in the server's terminal stops it. Its data is in `./arien-data`.

## 7. What next

Ask which of these the person wants. Do not start one unasked.

- **Connect an agent over MCP.** The endpoint is `/mcp` on the same address. People sign in as themselves, so this needs an identity provider. See the [HTTP guide](https://github.com/finesample-lab/arien-one-dist/blob/main/HTTP-GUIDE.md) and the [identity guide](https://github.com/finesample-lab/arien-one-dist/blob/main/IDENTITY-GUIDE.md).
- **Run it on a server.** Use the container image and HTTPS. See [Run it on your infrastructure](https://github.com/finesample-lab/arien-one-dist/blob/main/README.md#run-it-on-your-infrastructure).
- **Add sources.** Postgres tables and S3 buckets are configured in a file. See the [HTTP guide](https://github.com/finesample-lab/arien-one-dist/blob/main/HTTP-GUIDE.md).
- **Understand how it works.** See [Architecture](https://github.com/finesample-lab/arien-one-dist/blob/main/ARCHITECTURE.md) and [Security](https://github.com/finesample-lab/arien-one-dist/blob/main/SECURITY.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| The installer stops with a verification message | Stop. Do not retry with checks removed. Report the message to the person. |
| `a-one: command not found` | Run `export PATH="$HOME/.local/bin:$PATH"` in this shell. |
| The port is in use | Start with `--listen 127.0.0.1:7979`. |
| macOS blocks a file downloaded in a browser | Use the installer above, or follow "Browser downloads on macOS" in [INSTALL.md](https://github.com/finesample-lab/arien-one-dist/blob/main/INSTALL.md). |
| A person gets nothing they should see | Run `a-one preview` with the same rules and check which rule covers the file. |
| Another machine can't reach the server | That is the default. Follow "Run it on a server" above. Do not switch on plain HTTP for other machines. |

## Remove it

Ask first. Then stop the server and run:

```sh
rm -rf ./arien-data ./demo
rm -f "$HOME/.local/bin/a-one" "$HOME/.local/bin/a-one.bin" "$HOME/.local/bin/a-one-models.pack"
```
