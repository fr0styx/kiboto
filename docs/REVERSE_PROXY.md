# Kiboto — Reverse Proxy & TLS Configuration Guide

This guide provides tested production configurations for exposing Kiboto through popular reverse proxies including **Nginx**, **Caddy**, **Traefik**, and **Nginx Proxy Manager**.

---

## 1. Critical Proxy Requirements

When proxying Kiboto, these are required:

1. **Disable Proxy Buffering on Server-Sent Events (SSE)**:
   The live telemetry stream (`/api/stats/stream`), the file transfer list and app logs push updates over a persistent HTTP connection. If your reverse proxy buffers responses, the dashboard will stall or appear disconnected. Kiboto sends `X-Accel-Buffering: no` on these streams, which Nginx honours; the blocks below make sure of it.
2. **Forward Client Headers**:
   `X-Forwarded-For` and `X-Forwarded-Proto` are required for IP-based rate limiting on login attempts and secure cookie handling.
3. **Tell Kiboto which proxy to believe**:
   Kiboto only trusts `X-Forwarded-*` headers from addresses in `TRUSTED_PROXIES` (default `127.0.0.1,::1`). Set it to your proxy's address or subnet, e.g. `TRUSTED_PROXIES=172.18.0.0/16`, or login lockout and the Secure cookie flag will use the proxy's address instead of the client's.
4. **Keep the Host header** (or set `CSRF_TRUSTED_ORIGINS`):
   Changes made in the browser are only accepted when their `Origin` matches the host Kiboto sees. Proxies that rewrite `Host` must send `X-Forwarded-Host`, or list the public URL in `CSRF_TRUSTED_ORIGINS=https://nas.example.com`.

---

## 2. Nginx Configuration

Save this block inside your Nginx server configuration (e.g. `/etc/nginx/conf.d/kiboto.conf` or in a SWAG site config):

```nginx
server {
    listen 443 ssl http2;
    server_name kiboto.yourdomain.com;

    # SSL certificates
    ssl_certificate     /etc/letsencrypt/live/kiboto.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/kiboto.yourdomain.com/privkey.pem;

    # Client body limit: Set to 0 (unlimited) or higher if using the File Explorer upload
    client_max_body_size 0;

    # Standard headers
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # General WebUI & REST API
    location / {
        proxy_pass http://192.168.1.100:8082;  # Replace with your NAS host IP
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }

    # CRITICAL: Disable buffering for SSE telemetry stream
    location ~ ^/api/(v1/)?stats/stream {
        proxy_pass http://192.168.1.100:8082;  # Replace with your NAS host IP
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 86400s;
        chunked_transfer_encoding off;
    }
}
```

---

## 3. Caddyfile (Caddy v2)

Caddy automatically handles TLS certificate issuance and HTTP/2. Add this block to your `Caddyfile`:

```caddy
kiboto.yourdomain.com {
    # Increase or disable body limit for large file uploads
    request_body {
        max_size 10GB
    }

    # Proxy all traffic to Kiboto
    reverse_proxy 192.168.1.100:8082 {  # Replace with your NAS host IP
        # Flush responses immediately for SSE stream
        flush_interval -1
    }
}
```

### 3b. HTTPS at home without a proxy

You may not need a proxy for HTTPS at all. Kiboto serves HTTPS on its own web port (`https://<nas-ip>:8082`)
with a certificate from a small certificate authority of its own, made at the first start. A browser
that opens `http://` from another device is sent on to `https://` on the same port; scripts, apps with
a token, requests through a proxy and the machine's own front panel stay on `http://`. Browsers warn
once until a device trusts that authority: **Settings → Away from home → Trust this NAS on your
devices** has the certificate and the steps for each kind of device. The redirect can be switched off
there. With a TLS proxy in front, `KIBOTO_BUILTIN_HTTPS=0` turns the built-in HTTPS off.

---

## 4. Traefik (Docker Labels)

If routing through Traefik v2/v3, add these labels to `docker-compose.yml`:

```yaml
services:
  kiboto:
    # ... other configuration ...
    labels:
      - "traefik.enable=true"
      - "traefik.http.routers.kiboto.rule=Host(`kiboto.yourdomain.com`)"
      - "traefik.http.routers.kiboto.entrypoints=websecure"
      - "traefik.http.routers.kiboto.tls.certresolver=letsencrypt"
      - "traefik.http.services.kiboto.loadbalancer.server.port=8082"
```

Traefik passes Server-Sent Events through as they come. Don't add a `buffering` middleware to this router: it holds whole responses back and stalls the live streams.

---

## 5. Nginx Proxy Manager (NPM)

If using the Unraid **Nginx Proxy Manager** GUI:
1. **Details Tab**:
   - Forward Hostname: IP of your NAS (e.g. `192.168.1.100` or host Docker IP)
   - Forward Port: `8082`
   - Turn **ON**: *Cache Assets*, *Block Common Exploits*, *Websockets Support*
2. **SSL Tab**:
   - Select your SSL Certificate.
   - Turn **ON**: *Force SSL*, *HTTP/2 Support*, *HSTS Enabled*
3. **Advanced Tab** (Add this to the custom configuration box to disable SSE buffering):
   ```nginx
   location ~ ^/api/(v1/)?stats/stream {
       proxy_pass http://$server:$port;
       proxy_http_version 1.1;
       proxy_set_header Connection "";
       proxy_buffering off;
       proxy_cache off;
       proxy_read_timeout 86400s;
   }
   ```
