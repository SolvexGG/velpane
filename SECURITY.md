# Security Policy

## Supported Versions

Only the latest commit on `main` receives security updates.

## Handling Secrets & API Keys

- Never commit `secrets.env`, `.env`, or personal API keys to the repository.
- User API keys are stored locally in `~/.config/desktop-dashboard/secrets.env` with `chmod 600` permissions.

## Reporting a Vulnerability

If you discover a security vulnerability (such as command injection, privilege escalation, or secret exposure):

1. **Do not** open a public GitHub issue with exploit details.
2. Use GitHub's **Private Vulnerability Reporting** ("Security" tab -> "Report a vulnerability") on this repository.
3. Include reproduction steps, affected file(s), and any suggested mitigation.

We aim to acknowledge reports within 72 hours.
