# Contributing to Desktop Dashboard

Thanks for taking an interest in improving **Velpane**!

## Development Setup

```bash
git clone https://github.com/SolvexGG/velpane.git
cd velpane
make audit
```

To test the installer without modifying your system:

```bash
make dry-run
```

## Engineering Guidelines

1. **Respect Low-Spec Hardware**: Every new visual effect, background poller, or heavy feature must default to **OFF** and incur **0% idle CPU/RAM overhead** when disabled.
2. **Keep Dependencies Minimal**: Prefer the Python standard library, PyGObject (`GTK3`), and `pycairo`. Optional tools (such as `ffmpeg` for video backdrops) must fail gracefully when absent.
3. **Validate Before Opening a PR**: Run `make audit` to verify strict bytecode compilation, module imports, `install.sh` shell syntax, and the full `unittest` suite.

## Commit Style

We use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat(scope): short description`
- `fix(scope): short description`
- `docs(scope): short description`
- `refactor(scope): short description`
- `chore(scope): short description`
