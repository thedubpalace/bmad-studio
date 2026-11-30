# bmad-studio

Web UI ครอบ BMAD Method ให้ config pipeline, เพิ่ม agent และ customize flow ตามโปรเจกต์ได้

สถานะ: bootstrapped (ยังไม่มีโค้ด) — requirements/design/architecture จัดการผ่านระบบ Veda
(`C:/Users/thedu/code/veda/.veda/projects/bmad-studio/`)

- Local port (วางแผน): 5024
- Health check (วางแผน): `GET http://127.0.0.1:5024/health`
- Reverse proxy / subpath (`X-Forwarded-Prefix`, `--no-proxy-headers`, `BMAD_STUDIO_TRUSTED_PROXIES`): see [docs/reverse-proxy.md](docs/reverse-proxy.md)
