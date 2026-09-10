# Security and privacy

This is an early macOS tool that can modify files after approval. Start with disposable fixtures and maintain independent backups of irreplaceable data.

## Reporting

Use this repository's GitHub **Security → Report a vulnerability** entry for sensitive reports when available. Do not publish credentials, tokens, catalog databases, private file paths, document contents, cloud metadata sidecars, or unredacted screenshots in issues. If private reporting is unavailable, open an issue asking for a private contact channel without including exploit details or personal data.

## Boundaries

- The dashboard binds to loopback and requires a private bearer token. Do not share the URL fragment, expose the port through a proxy/tunnel, or enable remote access without a separate authentication design.
- Local state, cloud credentials and OAuth secrets live outside the source tree in a per-user directory. Filesystem permissions protect against other ordinary accounts; they do not protect against malware running as the same user. rclone password obscuring is not vault encryption.
- The built-in content preview does not execute file instructions. Codex tools must preserve user approvals and treat all file contents as untrusted data.
- Copies require complete content readback. Removing local originals requires a separate explicit confirmation and re-verification. No automatic cloud deletion endpoint is exposed.
- Cloud sidecars preserve original relative names, extended attributes, ACLs and other metadata. These can be sensitive. They are not anonymized or end-to-end encrypted by this project.
- Indexes and recovery records are local. Losing the only archived copy or these records can limit recovery; this tool does not replace versioned, independently stored backups.
- Actual cloud permissions, provider behavior, filesystem metadata and device removal must be validated in the deployment environment.

## Contributing safely

Keep runtime directories, databases, logs, credentials and generated app bundles out of Git. Use temporary files and fictitious document contents in tests. Scan both the working tree and Git history with Gitleaks before publishing. Git author and committer fields are public; use an appropriate non-personal identity or GitHub noreply address.

