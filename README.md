# Personal Assistant Mark 1 🤖

ระบบผู้ช่วยส่วนตัวเน้นใช้งานจริง (Single-User, Ultra-Low Friction, Deterministic First) รองรับคำสั่งภาษาไทย เวลาสัมพัทธ์ (`Asia/Bangkok`, `UTC+7`), การสั่งงานด้วยเสียง (Web Speech API `th-TH`), และโหมด **AI Operator** จำลองการขยับเมาส์ค้นหา/จัดการข้อมูลและรัน E2E QA อัตโนมัติ

---

## รันบน GitHub ได้ 3 รูปแบบทันที

### 1. รันหน้าเว็บทันทีผ่าน GitHub Pages (ไม่ต้องตั้งค่าเซิร์ฟเวอร์ — ใช้ไมโครโฟนจริงได้ 100%)
เมื่อเปิดใช้งาน **GitHub Pages** (Settings → Pages → Source: **GitHub Actions**) ระบบจะ Deploy หน้าเว็บจากโฟลเดอร์ `docs/` อัตโนมัติทุกครั้งที่ Push เข้า `main`:
- **Live Web Console (Voice + AI Operator QA):** `https://joyboy2680.github.io/mark1-assistant/`
- รองรับการกดปุ่ม **🎙 พูดสั่งงาน** ด้วยเสียงภาษาไทยผ่านเบราว์เซอร์โดยตรง (เช่น *"เพิ่มงาน โทรหาคุณแม่ พรุ่งนี้ 9 โมงเช้า งานด่วน"*)
- รองรับปุ่ม **▶ รันทดสอบระบบอัตโนมัติ (Full QA)** ให้เมาส์ AI ทดสอบครบ 8 ขั้นตอน

### 2. รัน Python FastAPI Backend จริงบนคลาวด์ด้วย GitHub Codespaces (1 คลิก)
กดปุ่ม **Code → Codespaces → Create codespace on main** บนหน้า GitHub:
- ระบบจะอ่านไฟล์ `.devcontainer/devcontainer.json` ติดตั้ง Python 3.12 + FastAPI + SQLite Sandbox และเปิดหน้าเว็บพร้อม API จริงที่พอร์ต `8000` ให้โดยอัตโนมัติ

### 3. รันชุดทดสอบอัตโนมัติทุกครั้งด้วย GitHub Actions CI
ไฟล์ `.github/workflows/ci-and-deploy.yml` จะรัน `pytest -v` ทดสอบทั้ง Webhook Security, Idempotency, และการแปลงวันที่ภาษาไทย/พ.ศ. อัตโนมัติทุก Commit

---

## โครงสร้างโปรเจกต์ (Step 1: Deterministic Spine & Fast-Path)

```text
mark1-assistant/
├── .devcontainer/devcontainer.json      # 1-Click GitHub Codespaces
├── .github/workflows/ci-and-deploy.yml  # Pytest CI + Auto-Deploy GitHub Pages
├── docs/index.html                      # Standalone Voice + AI Operator Web Console (GitHub Pages)
├── supabase/migrations/
│   └── 001_init_schema.sql              # PostgreSQL schema (tasks + inbox_logs)
└── backend/                             # Python 3.12 + FastAPI + Pydantic V2
    ├── app/
    │   ├── main.py                      # FastAPI entrypoint (/health, /webhook/telegram, /)
    │   ├── routers/                     # Telegram webhook & local web sandbox routes
    │   ├── services/                    # Deterministic Fast-Path & spoken Thai normalizer
    │   ├── repositories/                # Supabase PostgreSQL pooler & SQLite repositories
    │   └── utils/thai_datetime.py       # Thai relative date, weekday & Buddhist Era engine
    └── tests/                           # 16 automated unit & integration tests
```

## รันบนเครื่องตัวเอง (Local Setup)

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
.venv/bin/pytest -v
.venv/bin/uvicorn app.main:app --reload --port 8000
```
