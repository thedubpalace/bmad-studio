---
type: lesson
title: "bmad-studio frontend change not visible: web/dist not rebuilt"
tags: [defect, deploy, frontend, verification]
project: bmad-studio
agent: orchestrator
created: 2026-12-05T10:04:06+07:00
updated: 2026-12-05T10:04:06+07:00
status: active
seen: 1
---

## What happened

Changed hideDone default in ProjectsPage.tsx, tests passed, committed and pushed, but the user still saw the old behaviour

## Root cause

The service on 5024 serves the prebuilt web/dist; start-service.ps1 only builds when dist is missing, so pushing source changes does not update the running UI

## Rule next time

After any change under bmad-studio/web/src, run 'npm --prefix web run build' and confirm the served bundle hash changed (curl http://127.0.0.1:5024/) before reporting done
