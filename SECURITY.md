# Security policy

If you find a security vulnerability in invarith, please report it to us privately, as this policy describes, and not in a public issue, pull request or discussion.

## What it covers

- **The GitHub Action,** this repository, and the invarith tools it installs: the command-line tool, the verifier, and the runtimes that run checks beside your code.
- **The invarith GitHub App.**
- **The hosted service** that the tools, the action and the App call.
- **The website,** [invarith.ai](https://invarith.ai).

We fix vulnerabilities in the latest release of the action and its tools.

How invarith configures and uses the cloud, hosting and model providers it runs on is covered. A vulnerability in a provider's own product isn't: report it to that provider. A vulnerability in a third-party package invarith uses goes to that package's maintainers; tell us too, if it affects invarith.

## How to report a vulnerability

Report it in either of these ways:

- **By email,** to [security@invarith.ai](mailto:security@invarith.ai).
- **Through GitHub's private vulnerability reporting,** on this repository: [report a vulnerability](https://github.com/invarith/action/security/advisories/new) on its **Security** tab. Your report stays private, to you, this repository's admins and the people they add to it, until we publish an advisory for it.

Please include:

- what's affected: the component, and its version, release or commit;
- how to reproduce the vulnerability, step by step, with a proof of concept if you have one;
- what you think an attacker could do with it;
- whether you'd like to be credited, and under what name.

If you came across someone else's code or data, tell us where it was and what kind it was, without quoting or sending it.

## What happens next

- **Within 3 business days,** we acknowledge your report.
- **Within 10 business days,** we tell you our assessment: whether we accept it as a vulnerability, how severe we think it is, and what we plan to do.
- **While we fix it,** we keep you informed, and tell you when it's fixed.

Business days are Monday to Friday, other than public holidays in the United States.

## Disclosure

Please keep the vulnerability confidential until we tell you it's fixed, or until 90 days after your report, whichever comes first, unless we agree another date with you. If we decline your report, you may disclose it once we've told you so.

Once a vulnerability is fixed, we publish a security advisory on this repository that describes it and the fix: for the action and its tools, always; for the App, the hosted service and the website, where you need to act or your data was affected.

## Credit

If you'd like, we credit you by name in the advisory. A report made through GitHub comes with a credit GitHub offers you, which you can accept or decline. We don't pay for reports.

## Safe harbour

If you make a good-faith effort to follow this policy while you look for and report a vulnerability, we consider your research authorized:

- we won't take legal action against you or report you to law enforcement for it, and if anyone else takes legal action against you for it, we'll make it known that this policy authorized it;
- we waive any restriction in our terms or licences that would otherwise prohibit it, such as on analysing our tools;
- we consider it authorized under anti-circumvention laws, such as the US Digital Millennium Copyright Act, and we won't bring a claim against you under them for it.

Using the services invarith runs on as an ordinary user or customer, to test invarith and how it configures and uses them, is research on invarith. Research on those providers' own products and infrastructure, or on anyone else's systems or repositories, isn't, and we can't authorize it.

A good-faith effort means that you:

- test only against your own accounts, repositories and installations of the App, and the website, invarith.ai, sending its contact form no more than a few test submissions; don't access, change or delete what belongs to anyone else, and if you come across someone else's code or data, stop, tell us, and don't keep it, nor any secret of ours beyond what you need to show the vulnerability;
- don't harm the service, or the people who use it: no denial-of-service testing, spam, or social engineering of our people or our customers;
- report the vulnerability to us promptly, and keep it confidential as this policy asks.
