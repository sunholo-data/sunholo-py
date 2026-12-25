# Security

This project is no longer maintained. 0.146.2 is the final release. Earlier
versions have known vulnerabilities and should not be used.

## HTTP routes do not authenticate callers

`VACRoutes` (Flask) and `VACRoutesFastAPI` are designed to run behind something
that authenticates requests, such as Cloud Run IAM (`--no-allow-unauthenticated`)
or an authenticating proxy. Without that, anyone who can reach the port can call:

- `/vac/*`, which runs your VAC and spends your LLM budget
- `/openai/*` on FastAPI (Flask checks a Cloud Endpoints API key on these paths)
- `/mcp*`, which runs your VAC and any MCP tools you configured. The FastAPI
  version mounts its MCP server automatically when `fastmcp` is installed.

Do not expose these routes directly to the internet.

## Webhook channels

Email and Telegram webhooks are only verified if you set `webhook_secret`, and
WhatsApp only if you set `webhook_url`. Always set them.
