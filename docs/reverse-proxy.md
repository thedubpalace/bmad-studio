# Running bmad-studio behind a reverse proxy

bmad-studio binds `127.0.0.1:5024` only. To reach it from elsewhere, put a reverse proxy (for example
Nginx Proxy Manager) in front of it. This page lists the settings the proxy and bmad-studio must agree on.

**Recommended: give bmad-studio its own host name** (for example `studio.example.org`). Serving it under a
subpath of a host that also serves other apps is supported technically, but see
[Subpath on a shared host](#subpath-on-a-shared-host) before you do it.

## 1. Start uvicorn without proxy headers

Both launchers already do this:

- `start-service.ps1` runs uvicorn with `--no-proxy-headers`.
- `bmad-studio serve` calls `uvicorn.run(..., proxy_headers=False)`.

Why: by default uvicorn trusts `X-Forwarded-For` from `127.0.0.1` and replaces `request.client.host` with the
forwarded address before bmad-studio sees the request. bmad-studio then never sees the proxy as the peer, so
`BMAD_STUDIO_TRUSTED_PROXIES` never matches and every `X-Forwarded-*` header is ignored. If you start uvicorn
another way, pass `--no-proxy-headers` yourself.

## 2. Settings (`.env`)

| Variable | Value behind a proxy |
|---|---|
| `BMAD_STUDIO_TRUSTED_PROXIES` | Comma-separated list of the proxy's address **exactly as bmad-studio sees the TCP peer** (`request.client.host`), for example `127.0.0.1` when the proxy runs on the same machine, or the Docker gateway IP such as `172.17.0.1`. The comparison is an exact string match: no CIDR ranges, no host names. |
| `BMAD_STUDIO_COOKIE_SECURE` | `1` when users reach the proxy over HTTPS. |

If bmad-studio receives `X-Forwarded-For` while `BMAD_STUDIO_TRUSTED_PROXIES` is empty, or
`X-Forwarded-Proto: https` while `BMAD_STUDIO_COOKIE_SECURE` is off, it prints one
`WARNING: ... reverse proxy headers without ...` line and writes a `proxy_misconfigured` audit event.

## 3. Headers bmad-studio reads

These are **acted on only when the TCP peer is listed in `BMAD_STUDIO_TRUSTED_PROXIES`**. From any other peer
they change no decision. One exception: bmad-studio also checks `X-Forwarded-For` and `X-Forwarded-Proto` from
**every** peer, only to raise the misconfiguration warning in section 2.

| Header | Used for |
|---|---|
| `X-Forwarded-For` | Client IP for the login rate limit and the audit log (rightmost hop that is not a trusted proxy). |
| `X-Forwarded-Host` | Extra host names accepted by the `Origin` check on mutations. Send the public host name. |
| `X-Forwarded-Proto` | Only for the misconfiguration warning in section 2. |
| `X-Forwarded-Prefix` | Subpath the app is served under (see below). |

## 4. Serving under a subpath (`X-Forwarded-Prefix`)

To serve the UI at `https://host/studio/`:

1. **The proxy must strip the prefix.** bmad-studio routes at `/` (`/api/...`, `/assets/...`, `/health`, SPA
   deep links). A request for `https://host/studio/api/session` must reach bmad-studio as `/api/session`.
2. **The proxy must send `X-Forwarded-Prefix: /studio`** on every request.
3. The proxy's address must be in `BMAD_STUDIO_TRUSTED_PROXIES` (section 2).

What bmad-studio does with the prefix:

- It adds `<meta name="bmad-base" content="/studio" />` to the HTML shell and rewrites the shell's
  `"/assets/...` references to `"/studio/assets/...`. The web client then prefixes every API call and uses the
  prefix as the router basename, so links and deep links stay under `/studio`.
- Stylesheets reference images with URLs relative to the stylesheet (the Vite build is configured for this), so
  they work under any prefix without rewriting.
- The shell response carries `Vary: X-Forwarded-Prefix`.

Accepted values: one or more `/segment` parts, each made of `A-Z a-z 0-9 _ -`. Surrounding whitespace and a
trailing `/` are removed. Anything else (quotes, `<`, `//`, `..`, `%`, spaces, `?`, `#`, a full URL, `/` alone)
is ignored and the app is served as if at the root.

Example Nginx location:

```nginx
location /studio/ {
    proxy_pass http://127.0.0.1:5024/;          # trailing slash strips /studio
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Prefix /studio;
}
```

## Subpath on a shared host

Every app served under the same host name shares one browser origin. The session cookie is set with
`Path=/` today, so the browser sends it to every app on that host, and a script running in any other app on
the same host can call bmad-studio's API as the signed-in user. The per-app session and CSRF isolation in the
architecture (AD-4) assumes each app has its own origin.

Whether a subpath on a shared host is allowed, and whether the cookie should then be scoped to the prefix,
is an open architecture decision (review `ab26aa7`, item B3). Until it is decided, use a dedicated host name.
