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

### Who can see what?

People see only what your access rules allow. When you use the source's access rules, Arien-One carries them across. It applies the rules inside its search index, so nobody gets results, hints or figures from documents they can't open. A document stays out of search when Arien-One has no rule that says who can read it. In release testing, 24,000 requests from people without access returned nothing.

![An index split into access partitions, each with its own row set and ranking statistics. A caller searches only the partitions that match their labels.](images/permissions-inside-the-index.png)

When an AI agent acts for a named person, it sees only what that person can see, within limits you set when you add the agent.

### What is stored, and how is it protected?

- **A searchable copy of your documents,** in the storage you set up. Use encrypted storage, as you would for a database.
- **Credentials for your sources and model providers,** encrypted when you save them in Arien-One's secret store.
- **A record of every answer:** who asked, what was searched and what evidence came back. The audit trail links records so you can check for changes.

### What your team looks after

- Where Arien-One runs and who can reach it over the network.
- Encrypted connections: put it behind your usual load balancer or proxy for HTTPS.
- Encrypted disks and storage, backups, and how long data is kept.
- Who holds the administrator credentials.

fineSample looks after the software: building it securely, signing every release so you can confirm it came from us, listing every component it contains, and fixing vulnerabilities.

## Known limitations

- Arien-One doesn't provide HTTPS itself. Your proxy or load balancer does.
- The SharePoint and SAP connectors are in early access.
- Windows isn't supported.
- On a Mac, depending on how you download it, macOS may ask you to approve it on first run.
- Arien-One is pre-1.0, so fixes ship only in the latest release.

Questions that aren't vulnerabilities: hello@finesample.com
