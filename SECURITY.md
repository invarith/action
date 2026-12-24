# Security policy

If you find a security vulnerability in invarith, please report it to us privately, as this policy describes, and not in a public issue, pull request or discussion.

## What it covers

- **The GitHub Action,** this repository, and the invarith command-line tool it installs.
- **The invarith GitHub App.**
- **The hosted service** that the command-line tool, the action and the App call.
- **The website,** [invarith.ai](https://invarith.ai).

We fix vulnerabilities in the latest release of the action and the command-line tool.

The services invarith runs on, such as GitHub, Google Cloud, Cloudflare and Anthropic, aren't covered: report a vulnerability in one of them to its provider.

## How to report a vulnerability

Report it in either of these ways:

- **By email,** to [security@invarith.ai](mailto:security@invarith.ai).
- **Through GitHub's private vulnerability reporting,** on this repository: [report a vulnerability](https://github.com/invarith/action/security/advisories/new) on its **Security** tab. A report made there stays private to you and to us.

Please include:

- what's affected: the component, and its version, release or commit;
- how to reproduce the vulnerability, step by step, with a proof of concept if you have one;
- what you think an attacker could do with it;
- whether you'd like to be credited, and under what name.

If you came across someone else's code or data, describe it, and don't send it to us.

## What happens next

- **Within 3 business days,** we acknowledge your report.
- **Within 10 business days,** we tell you our assessment: whether we accept it as a vulnerability, how severe we think it is, and what we plan to do.
- **While we fix it,** we keep you informed, and we agree with you when it will be disclosed.

Business days are Monday to Friday, other than public holidays in the United States.

## Disclosure

Once a vulnerability is fixed, we publish a security advisory that describes it and the fix, on GitHub for the action and the command-line tool. Please keep the vulnerability confidential until then. We ask for up to 90 days from your report, and we'll agree a different date with you where a fix needs longer, or comes sooner.

## Credit

If you'd like, we credit you by name in the advisory. We don't pay for reports.

## Safe harbour

If you make a good-faith effort to follow this policy while you look for and report a vulnerability, we consider your research authorized. We won't take legal action against you or report you to law enforcement for it, and if anyone else takes legal action against you for it, we'll make it known that this policy authorized it.

A good-faith effort means that you:

- test only against your own accounts, repositories and installations of the App, and don't access, change or delete what belongs to anyone else; if you come across someone else's code or data, stop, tell us, and don't keep it;
- don't harm the service, or the people who use it: no denial-of-service testing, spam, or social engineering of our people or our customers;
- report the vulnerability to us promptly, and keep it confidential as this policy asks.
