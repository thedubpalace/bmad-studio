# Defect tracking — convention การบันทึก defect

defect ของ Veda บันทึกเป็น **lesson ใน agent-memory ที่มี tag `defect`** — ไม่มี storage หรือ schema ใหม่ (REQ-071)
bmad-studio อ่าน vault แบบอ่านอย่างเดียวเพื่อแสดงรายการ/สถานะ (AD-15) และไม่เขียน/แก้ note ใด ๆ

## defect คืออะไร

- note ที่ frontmatter `type: lesson`, `tags` มี `defect` (เทียบตัวพิมพ์เล็ก-ใหญ่ไม่ต่างกัน) และ `status` ไม่ใช่ `superseded`
- เติม tag บอกชนิดอย่างน้อยหนึ่งตัว เช่น `deploy`, `frontend`, `verification`, `backend`, `docs`
- ฟิลด์เดิมของ lesson ครบตามที่ defect ต้องมี: `project`, `agent` (ผู้พบ/ผู้บันทึก: user/reviewer/orchestrator/agent อื่น),
  `## What happened`, `## Root cause`, `## Rule next time` — rule เขียนเป็นคำสั่งที่ทำซ้ำได้ (คำสั่ง/test/checklist)
- lesson ที่ไม่มี tag `defect` ไม่ถูกนับ (ไม่ back-fill อัตโนมัติ)

## ใครบันทึก เมื่อไร

| ใคร | เมื่อไร |
| --- | --- |
| ผู้พบ defect (agent ใดก็ได้) | ก่อนปิดงานที่พบ defect นั้น |
| reviewer | เมื่อส่ง story กลับ `in-progress` เพราะ defect (อ้าง `reviews/<story-id>.md` ใน `--what`) |
| orchestrator | เมื่อผู้ใช้รายงาน defect |

## บันทึกอย่างไร

ใช้คำสั่ง `add lesson` เดิมของ agent-memory พร้อม tag `defect`:

```
node "<AGENT_MEMORY_ROOT>/cli.js" add lesson --agent <agent> --project <project> \
  --title "<short>" --what "<what happened>" --cause "<root cause>" --rule "<rule next time>" \
  --tags defect,defect-tracking,<kind>
```

- tag `defect-tracking` ทำให้ lesson ตรง topic `defect-tracking` ของ briefing **ทุก agent** — ถ้ามีแค่ `defect`
  lesson ที่ developer บันทึก (`--agent developer`) จะไม่อยู่ใน briefing ของ reviewer (agent ไม่ตรง) ดูหัวข้อ
  "Briefing และ promote" ด้านล่าง

- `<AGENT_MEMORY_ROOT>` = ค่า `BMAD_STUDIO_AGENT_MEMORY_ROOT` ใน `.env` ของ bmad-studio (block `defect-tracking`
  ใน CLAUDE.md ใส่ path จริงให้เมื่อตั้งค่าแล้ว)
- **exit code 3** = มี lesson คล้ายอยู่แล้ว ไม่มีอะไรถูกเขียน — อ่าน candidate ที่ CLI พิมพ์แล้วรันคำสั่งเดิมซ้ำพร้อม
  - `--bump <path>` ถ้าเป็นเรื่องเดียวกัน (seen +1, ไม่สร้างไฟล์ใหม่) — **defect ซ้ำต้อง bump ห้ามสร้างซ้ำ**
  - `--new` ถ้าต่างกันจริง
- ตรวจก่อนเขียนได้ด้วย `node "<AGENT_MEMORY_ROOT>/cli.js" similar --title "..." --rule "..."` (ไม่เขียนอะไร)

## Fix และ Verification

ไม่มีฟิลด์ใหม่ — ใช้หัวข้อใน body และ tag:

- `## Fix` — ข้อความอิสระที่มี commit SHA ของการแก้ (hex ตัวพิมพ์เล็ก 7–40 ตัว และต้องมีตัวเลขอย่างน้อยหนึ่งตัว —
  คำอังกฤษอย่าง `effaced`/`defaced` จึงไม่ถูกนับ)
- `## Verification` — คำสั่ง/test ที่ยืนยันว่าไม่เกิดซ้ำ
- tag `fixed` — บอกว่าแก้แล้ว (มีหรือไม่มี SHA ก็ได้); เมื่อมี tag นี้ SHA ที่อยู่ใน `## What happened` ก็ถูกนับเป็น
  fix commit ด้วย (amendment ของ AD-16) — token ในหัวข้อนี้ต้องมีทั้งตัวเลขและตัวอักษร a–f
  (ตัวเลขล้วนอย่างวันที่/จำนวนไม่นับ)

ใส่ตอนบันทึก: ถ้าแก้แล้วตอนบันทึก ให้เติม tag `fixed` ใน `--tags` และถ้ามี commit ให้อ้าง SHA ไว้ใน `--what`
— bmad-studio จะแสดง SHA นั้นเป็นลิงก์ fix (`add lesson` ของ CLI ไม่มี option สร้างหัวข้อ `## Fix`/`## Verification`);
lesson ที่ไม่มี tag `fixed` จะไม่เก็บ SHA จาก `## What happened` (กันข้อความที่บังเอิญเป็น hex)
fix/verification ที่เกิด **หลัง** บันทึก ให้เจ้าของ vault เติมหัวข้อ `## Fix`/`## Verification` หรือ tag `fixed`
ใน agent-memory UI — **agent ห้ามแก้ note เดิมนอกจาก `--bump`** (กติกาของ agent-memory)

## สถานะ (AD-16)

คำนวณที่ฟังก์ชันเดียวใน bmad-studio ตามลำดับความสำคัญ:

1. **prevented** — lesson ถูก promote แล้ว (`promoted_to` ไม่ว่าง; เจ้าของ vault ตั้ง) หรือมี `## Verification` ที่ไม่ว่าง
2. **fixed** — มี commit SHA ใน `## Fix` หรือมี tag `fixed` (ลิงก์ fix = SHA ใน `## Fix` + SHA ใน `## What happened` เมื่อมี tag `fixed`)
3. **open** — นอกจากนั้น

และ: `seen` จาก frontmatter (ไม่มี/ผิดรูป = 1); `recurring` เมื่อ `seen >= 2`; recurring ที่ยังไม่ promote =
"ควร promote" — การ promote ทำโดยคนหรือ orchestrator ด้วย `promote` ของ agent-memory เท่านั้น
หลักฐาน (`reviews/<name>.md`, `retros/<name>.md`) ที่อ้างใน note ถูกจับและชี้ไปยัง `.veda/projects/<project>/`

## Briefing และ promote (REQ-072)

- **ตอน dispatch developer/reviewer ให้ orchestrator ใส่ topic `defect-tracking`** ใน prompt
  (agent อ่าน `node "<AGENT_MEMORY_ROOT>/cli.js" briefing --agent <agent> --project <project> --topic defect-tracking`)
  — rule ของ defect ของโปรเจกต์นั้นอยู่ใน briefing ของทั้ง developer และ reviewer
- rule ของ defect ต้องชี้ไปยังขั้นตรวจที่ทำซ้ำได้ (คำสั่ง/test/checklist) ตัวอย่าง:
  **"build web แล้วเช็ค bundle hash ที่ served ก่อนรายงาน done"** — `npm --prefix web run build` แล้วเทียบชื่อไฟล์
  `assets/index-<hash>.js` ใน `index.html` ที่ `http://127.0.0.1:5024/` เสิร์ฟ ก่อน/หลังแก้
- defect ที่ซ้ำ (seen ≥ 2) และยังไม่ promote แสดงในหน้า Defects ว่า "Ready to promote" พร้อมคำสั่งให้ copy:
  `node "<AGENT_MEMORY_ROOT>/cli.js" promote lessons/<file>.md --topic defect-tracking --project <project>`
  (backend สร้างคำสั่ง; ไม่แสดงเมื่อ path ของ note หรือชื่อโปรเจกต์มีอักขระนอก `A-Z a-z 0-9 . _ -`) — คนหรือ
  orchestrator เป็นคนรัน bmad-studio ไม่ execute; strategy ที่ได้ใช้ scope project/agent ของ lesson เดิม
- ตรวจซ้ำได้ด้วย `tests/test_defect_briefing.py` (สร้าง vault ชั่วคราว บันทึกด้วยคำสั่งข้างบน แล้วเช็ค briefing
  ของ developer/reviewer ทั้งก่อนและหลัง promote — ไม่แตะ vault จริง)

## Defect check ตอนปิด story/epic (REQ-075)

- **ปิด story:** reviewer หรือ orchestrator ตรวจว่า defect ที่พบระหว่างงานถูกบันทึกแล้ว (lesson tag `defect`) และมี
  fix ref (commit SHA + tag `fixed`) ก่อนตั้ง story `done` — ตัวที่ยังไม่มี fix ref ให้ระบุใน review ว่าค้าง
- **ปิด epic:** retro (`bmad-retrospective`) รวมรายการ defect ของ epic — ดูได้ที่หน้า `/p/<name>/defects`
- หน้าสถานะ `/p/<name>` มีแถว "Defects · N open · M recurring" ใต้ "Next step" (โหลดแยก ไม่ block หน้า)
- เป็นขั้นตรวจ ไม่ใช่ gate: defect ไม่เปลี่ยนสถานะของขั้นใดใน flow (AD-13) และ bmad-studio ไม่ตั้ง flag ใด ๆ
  (`requirementsReady`/`designReady`/`planReady`) — ข้อความนี้เข้า CLAUDE.md ผ่าน proposal ของ block เท่านั้น

## ตัวอย่าง

lesson จริง "bmad-studio frontend change not visible: web/dist not rebuilt" (2026-12-05) เป็น defect ได้โดยเพิ่มแค่
tag `defect` (มี `deploy`, `frontend`, `verification` อยู่แล้ว) — การเติม tag ให้ note จริงเป็นขั้นของเจ้าของ vault
ตัวอย่างที่ผ่าน parser อยู่ที่ `tests/fixtures/defects/web-dist-not-rebuilt.md`

## CLAUDE.md

สรุป convention นี้ถูกใส่ใน CLAUDE.md ของ veda เป็น marker block `bmad-studio:defect-tracking` ผ่านหน้า Proposals
(`/changes`) ของ bmad-studio เท่านั้น (preview + confirm, AD-9) — ไม่มีทางเขียน CLAUDE.md นอก pipeline นั้น
