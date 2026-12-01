# Security

## Reporting a problem

Please **don't open a public issue** for security problems. Report them privately through
[GitHub's security advisories](https://github.com/Predator04/PrismLume/security/advisories/new).
You'll get a reply within a few days, and a fixed release as soon as one is ready.

Only the latest release gets security fixes. The app's **Update now** button installs it.

## How PrismLume protects you

PrismLume is meant to run on a trusted home network. It is not designed to be exposed directly
to the internet; use a VPN such as Tailscale to reach it from outside.

- **Requests from other websites are blocked.** A page you visit can't control your lights or change your settings; there is an Origin check and a Host-header check against DNS rebinding.
- **Commands only go to your own bulbs**, never to an address that a request names.
- **Optional PIN.** It's stored as a salted PBKDF2 hash and locks out after repeated wrong guesses. The session cookie is signed with a random secret unique to each install.
- **Crash-safe, validated data.** Imported backups and saved settings are checked before use.
- **Updates come only from this repository's GitHub releases** over HTTPS, and are checked for size and file type before being installed. Each release lists the SHA-256 of `PrismLume.exe`.
- **Docker** runs as an ordinary user, not root.

Your Govee API key (optional) is stored only in `config.json` next to the app. It's never logged and never sent anywhere except Govee's own API.
