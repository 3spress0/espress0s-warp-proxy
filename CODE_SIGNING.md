# Code signing policy

**Status: proposed.** EWP is preparing for SignPath's free open-source program. SignPath approval, signing integration, and a Foundation-signed release are not confirmed. Do not treat an existing release as SignPath-signed.

If approved, free code signing would be provided by [SignPath.io](https://signpath.io/), with a certificate from the [SignPath Foundation](https://signpath.org/). Only the EWP executable built in CI from this repository's public source may be submitted. ProxyBridge, Cloudflare WARP, and their installers or drivers are not EWP signing artifacts.

## Proposed roles and safeguards

- **Author/committer:** [3spress0](https://github.com/3spress0), repository maintainer.
- **Reviewer:** 3spress0 reviews external contributions before merge, including changes to release workflows and dependencies.
- **Signing approver:** 3spress0 manually checks the exact tag, commit, version metadata, CI results and artifact provenance before approving each signing request.
- All accounts with these roles must use MFA for GitHub and SignPath before signing starts. Enrollment is not verified here.

## Build and verification

The checked-in [release workflow](.github/workflows/release.yml) builds from a Git tag using Windows, Python 3.12/Tk 8.6 and PyInstaller, and publishes a SHA-256 checksum. This makes the build steps public; it is not a claim of byte-for-byte reproducibility or an Authenticode signature. The [unsigned Windows preview workflow](.github/workflows/preview.yml) builds and uploads the executable as a CI artifact without publishing a release. The eventual signing workflow must use an identifiable CI artifact from the exact release commit, require manual approval, and verify and hash the final **signed** bytes before publication. A checksum alone cannot verify publisher identity. See the [SignPath program conditions](https://signpath.org/terms).

See also [EWP's privacy policy](PRIVACY.md) and [uninstall instructions](UNINSTALL.md).

After SignPath approves the project, configure its GitHub trusted-build integration and a manual release signing policy using the [official instructions](https://docs.signpath.io/trusted-build-systems/github). The signing organization and project identifiers and restricted CI token must be issued by SignPath; do not commit them to source. Until these are configured, no signing request is made.
