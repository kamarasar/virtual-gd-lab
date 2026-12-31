# Virtual GD Lab (Demo)

A simple, single-laptop **virtual group discussion (GD)** web app with an **AI evaluator** using:

- **Backend:** Python 3.11+, FastAPI, SQLite
- **Frontend:** Plain HTML, CSS, JavaScript (served by FastAPI — no frontend framework)
- **Live audio:** LiveKit server in dev mode (`livekit-server --dev`), `livekit-client` JS SDK, `livekit-api` Python package
- **Speech-to-text:** `faster-whisper` (`base`, CPU, `int8`, `vad_filter=True`) running locally
- **Evaluator:** Gemini API via `google-genai` SDK with structured Pydantic JSON output

No Docker is required.

---

## Folder Structure

```text
virtual_gd_lab/
├── .env.example
├── requirements.txt
├── seed.py
├── run.py
├── app/
│   ├── config.py           # .env loading
│   ├── db.py               # SQLite schema & connection helper
│   ├── auth.py             # Demo login signed cookie + role/assignment checks
│   ├── schemas.py          # Request & Gemini Pydantic schemas
│   ├── livekit_utils.py    # Room-scoped LiveKit JWT generation
│   ├── whisper_service.py  # Local faster-whisper, offset merge, Python stats
│   ├── evaluator.py        # Gemini API evaluator + sample Tamil-English transcript
│   └── main.py             # FastAPI routes, background eval task, static hosting
├── static/
│   ├── index.html          # Demo login (choose 1 staff or 6 students)
│   ├── staff.html          # Staff dashboard & review UI
│   ├── student.html        # Student dashboard (consent, join, own result)
│   ├── room.html           # Audio-only LiveKit room + MediaRecorder
│   ├── css/style.css
│   └── js/                 # api.js, login.js, staff.js, student.js, room.js
├── tests/
│   └── test_smoke.py       # Step-by-step smoke tests
└── data/                   # Created at runtime (gd_lab.db, recordings/)
```

---

## Setup & Run (Windows — PowerShell)

### 1. Install LiveKit Server
Download the Windows binary from LiveKit releases (`livekit_windows_amd64.zip`), extract `livekit-server.exe` into a folder on your `PATH`, or run it directly from where you extracted it.

### 2. Create Python venv and install dependencies
```powershell
cd virtual_gd_lab
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure `.env`
```powershell
Copy-Item .env.example .env
```
Edit `.env` and set your `GEMINI_API_KEY` (and confirm `GEMINI_MODEL=gemini-3.8-flash`). The default LiveKit values match `livekit-server --dev`.

### 4. Seed demo users (1 staff, 6 students)
```powershell
python seed.py
```

### 5. Run LiveKit (Terminal 1)
```powershell
livekit-server --dev
```

### 6. Run the web app (Terminal 2)
```powershell
cd virtual_gd_lab
.\.venv\Scripts\Activate.ps1
python run.py
```
Open **http://localhost:8000** in your browser.

---

## Setup & Run (Linux)

### 1. Install LiveKit Server
```bash
curl -sSL https://get.livekit.io | bash
```

### 2. Create Python venv and install dependencies
```bash
cd virtual_gd_lab
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure `.env`
```bash
cp .env.example .env
# Edit .env to add your GEMINI_API_KEY
```

### 4. Seed demo users
```bash
python seed.py
```

### 5. Run LiveKit (Terminal 1)
```bash
livekit-server --dev
```

### 6. Run the web app (Terminal 2)
```bash
cd virtual_gd_lab
source .venv/bin/activate
python run.py
```
Open **http://localhost:8000** in your browser.

---

## Demo Flow

1. **Login** as **Staff (`STAFF01`)** on `http://localhost:8000`.
2. **Create a session** (topic, duration, assign **2 to 6** students).
   - *Shortcut without audio/LiveKit:* Click **Run Sample Data Evaluation** to evaluate a fake Tamil-English mixed transcript (4 students, including 1 low-speech student marked `insufficient_data`).
3. Open incognito/separate browser tabs and **login as assigned students** (`STU01`, `STU02`, etc.).
4. Check the **recording consent** box and click **Join Audio Room**.
5. Speak in the audio-only room (each browser locally records `webm/opus` with the offset from server session start time).
6. Staff clicks **End Session** — connected student browsers automatically stop recording and upload (with automatic retries + manual Retry button).
7. Staff clicks **Evaluate** — runs in a FastAPI background task:
   - `faster-whisper` (`base`, CPU, `int8`, `vad_filter=True`) transcribes each file
   - Offset is added to every segment and all segments are merged chronologically
   - Python calculates `speaking_seconds`, `turns`, `words`, and `participation` score (1–5)
   - Gemini evaluates `content_relevance`, `clarity_of_ideas`, `listening_and_response`, and `leadership` using **student IDs only** (no real names)
8. Staff reviews transcript + evidence quotes, edits `final_scores`, saves, and clicks **Publish Results**.
9. Each student can view **only their own published result**.

---

## Running Tests

```bash
python -m unittest discover -s tests -v
```
