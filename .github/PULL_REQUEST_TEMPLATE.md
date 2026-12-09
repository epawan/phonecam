## Summary

<!-- Describe the change and why it is needed. Link the issue if applicable. -->

## Verification

<!-- List the checks you ran and their results. For real-phone tests, include the OS, connection, and video app. -->

## Checklist

Check the items that apply to this change.

- [ ] The title follows Conventional Commits, for example `fix(core): keep the virtual camera open`.
- [ ] User-visible changes are recorded under **Unreleased** in `CHANGELOG.md`.
- [ ] The virtual camera stays open during connection switches and stream settings changes.
- [ ] Control API changes preserve compatibility with `/status` and `/set`.
- [ ] Windows changes preserve platform-specific import guards.
- [ ] Android remote changes build with `bash android/build.sh`.
