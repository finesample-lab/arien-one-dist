# Security

This page covers how to report a vulnerability in Arien-One and what Arien-One does to keep your data where it should be. It is written for the security reviewer who has to approve a trial, as well as for researchers.

## Reporting a vulnerability

Report privately, through either channel:

- **GitHub:** use "Report a vulnerability" on this repository's Security tab.
- **Email:** bot@finesample.com

Please don't open a public issue, pull request or discussion for a security problem.

A useful report includes the release you downloaded (for example `v0.1.0-rc.5`), the platform, the configuration involved with secrets removed, steps to reproduce, and what an attacker gains. A short proof of concept helps more than a long write-up. If you're unsure whether something is a vulnerability, send it anyway.

### What happens next

- We acknowledge your report within 2 business days.
- We send an initial assessment, including whether we can reproduce it and how severe we think it is, within 7 days.
- We keep you updated at least every 14 days until it's resolved.
- We fix confirmed issues in a new release and publish a GitHub Security Advisory, with a CVE where one applies.
- We coordinate the disclosure date with you. Our default is 90 days from your report, sooner once a fixed release is out.
- We credit you in the advisory unless you ask us not to.

### Safe harbour

We won't pursue legal action against research done in good faith under this policy: testing only against deployments you own or are authorised to test, avoiding harm to other people's data, and giving us a reasonable chance to fix the problem before you disclose it.

## Supported versions

Arien-One is in release candidates. Only the latest release receives security fixes. Upgrade to it before reporting, and confirm the problem is still present.

### Verifying releases

Starting with rc.7, fineSample signs the release manifest, executables, model pack, client packages and container image with a dedicated release key. The private key stays in our signing service. The SHA-256 of the fineSample PEM public key is `ded9b6180eb00c5fe60edbe936e207ccc703e3b765526f48c7e83f586c20fa11`. Compare it with the fingerprint in fineSample’s DNS TXT record (`dig +short TXT _arien-release-key.finesample.com`) before you use it. Follow the installation guide to verify the signed manifest and the files you download. For containers, verify the signature on the image digest.

Releases through rc.6 use the GitHub Actions signing identity listed in their installation guides. If a signature or fingerprint differs, stop installation and report the release version and file name through a private channel above.

### Reproducibility of rc.7 builds

Two clean builds of each Linux executable produced byte-identical files on x86-64 and ARM64. The macOS ARM64 executable was not byte-reproducible. Apple Clang 16.0.0 chose different registers when compiling the same AWS-LC source. The following SHA-256 applies only to rc.7 on macOS. For rc.7.1 use the entry for your platform in the signed release manifest.

```text
b6be48a0282d320d35dc12759a8fe5df3a74f4129af5a7059949d1ec24868eef
```

## Scope

In scope: the `a-one` executables, the container image, the model pack, `install.sh`, the Python and TypeScript clients, and the connector examples in `connectors/`.

Out of scope:

- vulnerabilities in your own infrastructure, identity provider or sources;
- findings that need an attacker to already hold the owner token, an operator credential or the master key;
- denial of service from sending more traffic than the deployment was sized for;
- issues only reproducible on a release older than the latest.

## How Arien-One protects your data

Arien-One runs on your own servers or cloud account. fineSample doesn't operate it and receives nothing from it. Technical detail for your engineers is in [ARCHITECTURE.md](ARCHITECTURE.md).

### Does any data leave our environment?

Only to places you set up. Arien-One connects to your data sources, your storage and, if you choose, an AI model provider you register. It sends no usage data, crash reports or update checks to fineSample or anyone else. You can check this yourself: the quickstart runs with networking switched off and still answers questions.

Before evidence goes to an outside AI model, Arien-One checks that the model is approved for that kind of data. Personal details such as card numbers, email addresses and phone numbers can be masked or left out when data is loaded.

### How are connectors contained?

Connectors run in separate processes. Each source declares the credentials, files and network destinations its connector needs. On Linux, namespaces restrict networking and Landlock limits file access. In a container, use the [connector profiles](#connector-profiles).

On macOS, Arien-One uses the system sandbox. It reads what it needs at startup, then clears its startup environment. Connectors cannot read those startup secrets. Other programs running under the same macOS account can still expose their startup environments. Run Arien-One under its own account. On a Mac, a connector run with Homebrew Python needs `/opt/homebrew` in `read_paths`.

Mount the owner token as a secret file and set `ARIEN_OWNER_TOKEN_FILE` to its path. Keep credentials out of command arguments. A connector that cannot start in isolation stays stopped. Setting `isolation = false` on a source removes these protections and logs a warning each time its connector starts. See the [connector contract](CONNECTOR-CONTRACT.md#connector-isolation).

In a container, connectors need two profiles that ship with the release: `connector-seccomp.json`, and on hosts with AppArmor, `connector-apparmor`. Each is Docker's default profile with only what connector isolation needs added. Load the AppArmor profile on the host and run with both:

```sh
sudo install -m 0644 connector-apparmor /etc/apparmor.d/arien-connector
sudo apparmor_parser -r -W /etc/apparmor.d/arien-connector
docker run --security-opt seccomp=connector-seccomp.json --security-opt apparmor=arien-connector ...
```

On Kubernetes, set both as `Localhost` profiles in the container's `securityContext`. On Ubuntu 24.04 outside a container, give `a-one` an AppArmor profile that allows user namespaces. [Run connectors in a container](INSTALL.md#run-connectors-in-a-container) gives the details for each. Containers without connectors need none of this.

Plain HTTP is served only on the loopback address unless you allow it, for a load balancer in front that handles HTTPS. Without a certificate or that setting, Arien-One won't start on any other address.

### Connector profiles

`connector-seccomp.json` is the seccomp profile for running Arien-One in a container: pass `--security-opt seccomp=connector-seccomp.json` to `docker run`. With it, Arien-One gives each connector its own user, network and mount namespaces without extra capabilities.

The [release profile](connector-seccomp.json) has SHA-256 `2f0c18fda01f22bdabf71634e4614c1c2aa49b175952330e8f2caf16707dcf37`. [Verify it against the signed manifest](INSTALL.md#run-connectors-in-a-container) before use.

The profile starts with Docker’s default profile from Moby (`profiles/seccomp/default.json`, Apache License 2.0, SHA-256 `6416b47770785a41ac59073cdc77d9fe98517df2799dc83ef207e622de3053f6`) with three rules added at the end of `syscalls`:

- `unshare` is allowed only with exactly `CLONE_NEWUSER | CLONE_NEWNET | CLONE_NEWNS` as its flags (argument 0 equal to 1342308352).
- `mount` is allowed with exactly `MS_REC | MS_PRIVATE` as its flags (argument 3 equal to 278528), to make the connector's mounts private.
- `mount` is allowed with exactly `MS_BIND` as its flags (argument 3 equal to 4096), to bind the connector's own hosts file over `/etc/hosts`.

The [AppArmor profile](connector-apparmor) has SHA-256 `e452fc36070cbec310485eb9357bddc68a5f6e251e22b7da27e4b3a551c49296`. It is Docker's default AppArmor profile, `docker-default`, generated from moby's `profiles/apparmor/template.go` at tag `apparmor/v0.3.1` (Apache License 2.0, SHA-256 `3e10fd44140c527b01c70fb0e79b05c1f9a128b9b31a59c9627b497b8dfba475`) under the name `arien-connector`, with these changes:

- `userns,` allows creating the connector's user namespace. It needs AppArmor ABI 4.0, which mediates unix sockets, io_uring and message queues separately, so `unix,`, `io_uring,` and `mqueue,` keep what Docker's profile allows.
- Docker's `deny mount,` is replaced by the same two mounts the seccomp profile allows: making the connector's mounts private, and binding its own hosts file over `/etc/hosts`.

The kernel allows these mounts only inside the connector's new namespaces. Every other rule in both profiles is Docker's, unchanged. The profiles' own comments record the same origin.

### Who can see what?

People see only what your access rules allow. When you use the source's access rules, Arien-One carries them across. It applies the rules inside its search index, so nobody gets results, hints or figures from documents they can't open. A document stays out of search when Arien-One has no rule that says who can read it.

![An index split into access partitions, each with its own row set and ranking statistics. A caller searches only the partitions that match their labels.](images/permissions-inside-the-index.png)

When an AI agent acts for a named person, it sees only what that person can see, within limits you set when you add the agent.

### What is stored, and how is it protected?

- **A searchable copy of your documents,** in the storage you set up. Use encrypted storage, as you would for a database.
- **Credentials for your sources and model providers,** encrypted when you save them in Arien-One's secret store.
- **A record of every answer:** who asked, what was searched and what evidence came back. The audit trail links records so you can check for changes.
- **Erasing a person** makes the details encrypted with their key unreadable, while the rest of the audit record stays intact and can still be checked.

### What your team looks after

- Where Arien-One runs and who can reach it over the network.
- Encrypted connections: give Arien-One a certificate and key to serve HTTPS itself, or put it behind your usual load balancer, which can authenticate itself to Arien-One with a client certificate.
- Encrypted disks and storage, backups, and how long data is kept.
- Who holds the administrator credentials.

fineSample looks after the software: building it securely, signing every release so you can confirm it came from us, listing every component it contains, and fixing vulnerabilities.

## Known limitations

- A collection's revision number is shared by everyone who can query it. A reader can tell that something in a collection changed, though not what changed or who can see it.
- On a Mac, connectors can see that a file exists and its size, though not read it, outside the paths they are allowed.
- Connector isolation on Linux needs user namespaces and Landlock. In a container, run with the connector seccomp profile and, on hosts with AppArmor, the connector AppArmor profile that ship with the release.
- The SharePoint and SAP connectors are in early access.
- Windows isn't supported.
- On a Mac, depending on how you download it, macOS may ask you to approve it on first run.
- Arien-One is pre-1.0, so fixes ship only in the latest release.

Questions that aren't vulnerabilities: hello@finesample.com
