---
name: Bug report
about: Report unexpected PhoneCam behavior
title: "bug: "
labels: bug
---

## What happened?

## What did you expect?

## Steps to reproduce

1.
2.

## Environment

- PhoneCam version, release tag, or commit
- Installation method
- Desktop OS and version, plus kernel version on Linux
- Phone model and Android version
- Connection method (USB or Wireless debugging)
- Video app or browser, if relevant

## Diagnostics

If available, share `phonecam status` output or use `phonecam-cli.exe status` with the
Windows zip. While PhoneCam is running, the default API endpoint for status is
`http://127.0.0.1:7748/v2/status`. Remove device serial numbers, IP addresses, and other
personal details before posting.

<details>
<summary>Relevant log output</summary>

For background sessions, look for `phonecam.log` in the runtime directory. On Linux this
defaults to `$XDG_RUNTIME_DIR/phonecam`, or `/tmp/phonecam` if `XDG_RUNTIME_DIR` is unset.
On Windows it defaults to `%LOCALAPPDATA%\PhoneCam\run`. If you started PhoneCam in a
terminal, include the relevant terminal output.

</details>
