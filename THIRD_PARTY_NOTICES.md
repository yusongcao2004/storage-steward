# Third-party components

This repository contains its application source and dependency declarations, not vendored Python environments, cloud credentials, rclone binaries or compiled application bundles. Dependencies retain their own licenses.

| Component | Use | Upstream |
|---|---|---|
| rclone | Provider protocols, OAuth, transfers and content readback | https://github.com/rclone/rclone |
| MCP Python SDK | stdio MCP server | https://github.com/modelcontextprotocol/python-sdk |
| FastAPI / Starlette | Loopback HTTP service | https://github.com/fastapi/fastapi |
| Uvicorn | ASGI server | https://github.com/encode/uvicorn |
| HTTPX | Local service client | https://github.com/encode/httpx |
| pypdf | Bounded text extraction | https://github.com/py-pdf/pypdf |
| pytest | Tests using generated files | https://github.com/pytest-dev/pytest |
| Gitleaks | Publication audit; not shipped as runtime code | https://github.com/gitleaks/gitleaks |

The Codex manifest/skill packaging follows the official plugin specification. This is an independent project, not an official product of OpenAI or any cloud storage provider.

