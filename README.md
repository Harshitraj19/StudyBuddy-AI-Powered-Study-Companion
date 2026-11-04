# 📚 StudyBuddy – AI-Powered Study Companion

> An intelligent web application that helps students study smarter — with AI-powered chat, PDF text extraction, weekly timetable management, smart study recommendations, and a day-by-day study plan generator.

---

## 📋 Table of Contents

1. [What is StudyBuddy?](#1-what-is-studybuddy)
2. [Features at a Glance](#2-features-at-a-glance)
3. [How the App Looks](#3-how-the-app-looks)
4. [Tech Stack](#4-tech-stack)
5. [Project Structure](#5-project-structure)
6. [File-by-File Explanation](#6-file-by-file-explanation)
   - [app.py](#61-apppy--the-flask-backend-server)
   - [pdf_extraction.py](#62-pdf_extractionpy--pdf-reader)
   - [routine_planner.py](#63-routine_plannerpy--study-plan-generator)
   - [chatbot_engine.py](#64-chatbot_enginepy--chatbot-utilities)
   - [pyq_analysis.py](#65-pyq_analysispy--previous-year-questions-analyser)
   - [Templates/index.html](#66-templatesindexhtml--the-frontend)
7. [API Endpoints Reference](#7-api-endpoints-reference)
8. [Setup and Installation](#8-setup-and-installation)
9. [Running the App](#9-running-the-app)
10. [How to Use Each Feature](#10-how-to-use-each-feature)
    - [Chat Tab](#101-chat-tab)
    - [Documents Tab](#102-documents-tab)
    - [Timetable Tab](#103-timetable-tab)
    - [Study Plan Tab](#104-study-plan-tab)
    - [Progress Tab](#105-progress-tab)
11. [API Keys – Where to Get Them](#11-api-keys--where-to-get-them)
12. [Data Storage](#12-data-storage)
13. [Troubleshooting](#13-troubleshooting)
14. [Future Improvements](#14-future-improvements)

---

## 1. What is StudyBuddy?

**StudyBuddy** is a full-stack web application built with **Python (Flask)** on the backend and plain **HTML/CSS/JavaScript** on the frontend.

It acts as a personal AI study assistant — you can:
- Ask it any academic question and get an AI-powered answer
- Upload a PDF (lecture notes, textbook chapter, etc.) and **ask questions directly about that PDF**
- Let the AI summarize your document for you
- Build a **weekly timetable** that saves to a file
- Generate a **day-by-day study plan** based on how many days you have before an exam
- Get a **smart recommendation** telling you exactly which subject to study right now, based on your current time and timetable

---

## 2. Features at a Glance

| Feature | Description |
|---------|-------------|
| 💬 **AI Chatbot** | Ask any study question; get complete, detailed, Markdown-formatted answers (Gemini) with follow-up context |
| 📄 **PDF Chat** | Ask questions about the **whole** PDF; answers cite page numbers. Very large PDFs use BM25 retrieval |
| 📝 **AI Summarize** | 4 styles: Detailed (section-by-section), Key points, Exam notes + flashcards + Q&A, Brief |
| 🔊 **Read Aloud** | Browser text-to-speech reads out AI responses |
| ⬇️ **Download** | Download extracted text or chat history as `.txt` files |
| 📅 **Weekly Timetable** | Visual Mon–Sun grid with hourly slots; click any cell to add a subject |
| 🔔 **Smart Recommendation** | "What should I study now?" — uses today's study plan session first, then your timetable |
| 🧠 **Smart Study Planner** | Priority/difficulty/confidence-aware, deadline-aware, time-blocked plan with spaced repetition, revision phase and mock tests |
| 📊 **Progress Tracker** | Tracks active study time, documents uploaded, questions asked, and daily streak (all automatic) |

---

## 3. How the App Looks

The UI is a **dark-themed, glassmorphic** design with:
- A top header with the StudyBuddy logo and a live "What should I study now?" button
- 5 navigation tabs: **Chat**, **Documents**, **Timetable**, **Study Plan**, **Progress**
- Smooth animations, gradient buttons, and hover effects
- Fully responsive for mobile screens

---

## 4. Tech Stack

### Backend
| Library | Purpose |
|---------|---------|
| **Flask** | Python web framework — serves HTML pages and handles API routes |
| **google-genai** | Google Gemini AI SDK — used for AI chat, PDF Q&A, and summarization |
| **serpapi** | Google Search API — fallback for chat if Gemini fails |
| **PyPDF2** | Extracts text content from uploaded PDF files |
| **pyttsx3** | Offline text-to-speech (only used by the standalone `chatbot_engine.py`) |
| **python-dotenv** | Loads API keys from the git-ignored `.env` file |

### Frontend
| Technology | Purpose |
|------------|---------|
| **HTML5** | Page structure |
| **CSS3** | All styling (dark theme, glassmorphism, animations) — no external CSS framework |
| **Vanilla JavaScript** | All interaction logic — tab switching, API calls, timetable grid, etc. |
| **Font Awesome 6** | Icons throughout the UI |
| **Google Fonts (Inter)** | Clean, modern typography |
| **marked + DOMPurify** | Renders AI answers as safe, formatted Markdown (headings, lists, tables, code) |

### Data Storage
| File | What it Stores |
|------|---------------|
| `progress_db.json` | User progress data (study time, documents, questions, streak) |
| `timetable.json` | Weekly timetable (day → time slot → subject name) |
| `uploads/` folder | Uploaded PDF files saved locally |

---

## 5. Project Structure

```
StudyBuddy-main/
│
├── app.py                    ← Flask server (main entry point)
├── ai_service.py             ← Gemini wrapper: retries, model fallback, auto-continue of long answers
├── pdf_extraction.py         ← PDF extraction (page markers), chunking, BM25 retrieval
├── routine_planner.py        ← Smart study-plan engine (scheduling algorithm)
├── chatbot_engine.py         ← Chatbot utilities (TTS, quiz, response generation)
├── pyq_analysis.py           ← Previous year questions keyword analyser
│
├── Templates/
│   └── index.html            ← Main frontend (ALL tabs, all CSS, all JS in one file)
│
├── uploads/                  ← Folder where uploaded PDFs are saved
├── progress_db.json          ← Auto-created: stores user progress data
├── timetable.json            ← Auto-created: stores the weekly timetable
├── study_plan.json           ← Auto-created: the last generated study plan
├── requirements.txt          ← Python dependencies
├── .env.example              ← Template for your API keys (copy to .env)
└── README.md                 ← This file
```

---

## 6. File-by-File Explanation

### 6.1 `app.py` — The Flask Backend Server

This is the **heart of the application**. It creates the Flask web server and defines all the URL routes (API endpoints) that the frontend JavaScript calls.

**Key sections inside `app.py`:**

#### Configuration
```python
SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY", "")   # loaded from .env
GEMINI_API_KEY  = os.getenv("GEMINI_API_KEY", "")
ai = AIService(GEMINI_API_KEY)                        # see ai_service.py
```
Keys are read from environment variables / the git-ignored `.env` file — never hard-code them. The AI service is created once at startup and reused across all routes.

#### Progress Data Helpers
```python
def load_progress_data()   # Reads progress_db.json
def save_progress_data()   # Writes updated data back to progress_db.json
```
Reads and writes `progress_db.json` which contains study time, documents count, questions count, and streak for the user.

#### Timetable Data Helpers
```python
def load_timetable()          # Reads timetable.json
def save_timetable_data()     # Writes timetable.json
```
Same pattern — reads/writes `timetable.json` which stores the weekly schedule.

#### Routes (API Endpoints)

| Route | Method | What it does |
|-------|--------|-------------|
| `/` | GET | Serves `index.html` |
| `/get_progress` | GET | Returns progress stats from `progress_db.json` |
| `/record_question` | POST | Increments the question counter in progress |
| `/record_document` | POST | Increments the document counter in progress |
| `/record_study_time` | POST | Heartbeat from the page: adds active study minutes and updates the streak |
| `/chat` | POST | General AI chat (with history) — Gemini first, SerpAPI web results as fallback |
| `/chat_with_pdf` | POST | PDF-aware chat — whole document (or retrieved excerpts) + history |
| `/upload_pdf` | POST | Receives a PDF file and saves it to `uploads/` folder |
| `/extract_text` | POST | Reads a PDF file and returns all its text |
| `/get_timetable` | GET | Returns the entire timetable from `timetable.json` |
| `/save_timetable` | POST | Saves the timetable JSON sent from the frontend |
| `/get_recommendation` | GET | Returns smartly chosen subject based on current time + timetable |
| `/generate_plan` | POST | Smart study plan (see `routine_planner.py`); saved to `study_plan.json` |
| `/get_plan` | GET | Returns the last generated plan |
| `/suggest_topics` | POST | AI breaks subjects into ordered sub-topics |
| `/get_routine` | POST | Legacy: the smart plan as one text line per day |
| `/summarize` | POST | Detailed / key-points / exam-notes / brief summaries (map-reduce for huge documents) |

#### How `/chat_with_pdf` Works
```
User sends: { question, context: "<pdf text with [Page N] markers>", doc_name, history }
    ↓
build_context():  ≤ 400k chars → the WHOLE document is sent
                  larger       → BM25 picks the most relevant chunks (+ neighbours, in order)
    ↓
Gemini (system prompt asks for complete, detailed answers with (Page N) citations,
        plus a "Beyond the document" section when the PDF only partly covers it)
    ↓
Returns: { response: "<Markdown answer>", context_mode: "full" | "retrieved" }
```
If an answer hits the output-token limit, `ai_service.py` automatically asks the model to continue and stitches the parts together, so answers are never cut off.

#### How `/get_recommendation` Works
0. If a study plan exists, it returns the session running **now** (or the next one today) from the plan
1. Otherwise gets the current day (e.g. "Monday") and current time (e.g. "14:00")
2. Looks up today's schedule in `timetable.json`
3. Finds the slot in progress right now, or the **next upcoming time slot**
4. Calculates how many minutes/hours until that slot
5. Returns: `{ recommendation: "Mathematics", time: "15:00", message: "Study Mathematics today at 15:00 (in 47 min)" }`
6. If today is done, it looks ahead to the next day that has entries

---

### 6.2 `pdf_extraction.py` — PDF Reader

```python
def process_pdf(file):          # text of every page, cleaned, with "[Page N]" markers
def build_context(text, q):     # whole text, or the BM25-retrieved relevant chunks for huge docs
def split_sections(text, size): # page-aligned sections for map-reduce summaries
```

**Input:** A binary file stream (from `io.BytesIO`)
**Output:** Cleaned text (hyphenation fixed, whitespace normalised) with page markers so answers can cite pages

This is called by the `/extract_text` route in `app.py`. The extracted text is then displayed in the Documents tab and optionally stored in the browser's memory for PDF chat.

---

### 6.3 `routine_planner.py` — Study Plan Generator

`build_study_plan(data)` analyses the input and builds a **time-blocked** plan instead of cycling subjects:

| Step | What the algorithm does |
|------|-------------------------|
| 1. Weighting | `weight = (0.6+0.2·priority) × (0.7+0.15·difficulty) × (1.7−0.2·confidence)` — important, hard, weak subjects get more time |
| 2. Capacity | Real minutes per day from weekday/weekend hours, the study window, **timetable commitments**, a light day, exam days and exam eves |
| 3. Demand | Time split by weight, but each subject only receives time **before its own exam date**; optional "hours needed" estimates are honoured and checked for feasibility |
| 4. Scheduling | Daily quota = required pace (remaining need ÷ remaining time before that subject's exam) — least-laxity / earliest-deadline-first — with a staleness bonus so no subject disappears for days |
| 5. Energy ordering | Hardest subjects go into the slots closest to your peak focus time; max 2 back-to-back sessions of one subject (interleaving) |
| 6. Spaced repetition | Every learning day schedules active-recall reviews at +1, +3 and +7 days |
| 7. Phases | Learning → final revision (~20% of each subject's window) → timed **mock test** before every exam |
| 8. Topic sequencing | Sub-topics (yours or AI-suggested) are spread in order over the actual sessions; revision cycles through all of them |

**Output:** `{ summary, subjects (hours/share/reasons), insights, warnings, days: [{date, phase, notes, events, sessions: [{start, end, kind, subject, label}]}] }`

`generate_routine(days_left, topics)` is kept for backwards compatibility and returns one text line per day.

---

### 6.4 `chatbot_engine.py` — Chatbot Utilities

This module contains helper functions that are **not directly used by Flask routes** but provide standalone utility:

| Function | What it does |
|----------|-------------|
| `speak(text)` | Uses `pyttsx3` to speak text aloud (offline, system-level TTS) |
| `load_routine(day_num)` | Reads `routine_day{N}.txt` files (legacy file-based routine) |
| `load_important_topics()` | Reads `important_topics.txt` (legacy important topic list) |
| `chatbot_response()` | Builds a morning greeting message with today's topics |
| `get_chatbot_reply(message)` | Simple keyword-based reply (motivate / topic / default) |
| `get_quiz_question()` | Returns a random MCQ from a small built-in quiz bank |

> **Note:** The TTS in chat uses the **browser's Web Speech API** (in JavaScript), not `pyttsx3`. The `chatbot_engine.py` TTS is for standalone console use.

---

### 6.5 `pyq_analysis.py` — Previous Year Questions Analyser

```python
def analyze_pyqs(file_path="pyqs.txt"):
    # Reads a text file containing previous year exam questions
    # Counts how often each keyword appears (OOP, recursion, pointers, etc.)
    # Sorts by frequency and prints results
```

This is a standalone utility. To use it:
1. Create a `pyqs.txt` file with your PYQ content
2. Run `python pyq_analysis.py` from the terminal
3. It will print which topics appear most frequently

This helps you identify **high-weightage topics** to prioritize in your study plan.

---

### 6.6 `Templates/index.html` — The Frontend

This single file contains **all CSS, all HTML structure, and all JavaScript** for the entire application. It is served by Flask when you visit `http://127.0.0.1:5000`.

#### Structure Overview

```
<head>
  CSS Variables (--primary, --bg, --card, etc.)
  Base styles (body, container, dark theme)
  Component styles (cards, buttons, chat bubbles, timetable, modals, toasts)
  Responsive media queries
</head>

<body>
  <header>        ← Logo + "What should I study now?" button
  <nav.tab-nav>   ← 5 tab buttons: Chat | Documents | Timetable | Study Plan | Progress
  <div#panel-chat>      ← Chat tab content
  <div#panel-docs>      ← PDF tools tab content  
  <div#panel-timetable> ← Weekly grid tab content
  <div#panel-plan>      ← Study plan tab content
  <div#panel-progress>  ← Stats tab content
  <div.tt-modal-overlay> ← Modal popup for editing timetable cells
  <div.toast-container>  ← Floating notifications

  <script>
    Global state object (pdfText, pdfName, pdfMode, chatHistory, timetable)
    switchTab()         ← Shows/hides tab panels
    toast()             ← Shows a notification popup
    sendMessage()       ← Sends chat to /chat or /chat_with_pdf
    appendMessage()     ← Adds a chat bubble to the UI
    showTyping()        ← Shows the animated "..." typing indicator
    extractText()       ← Calls /extract_text and stores PDF text
    summarizeExtracted() ← Calls /summarize on extracted text
    uploadPDF()         ← Calls /upload_pdf
    goToPdfChat()       ← Switches to Chat tab with PDF mode ON
    renderTimetable()   ← Draws the interactive weekly grid
    openTtModal()       ← Opens the cell-edit modal
    saveTimetable()     ← POSTs timetable to /save_timetable
    generateStudyPlan() ← Calls /get_routine, renders day cards
    fetchRecommendation() ← Calls /get_recommendation, updates sidebar
    loadProgress()      ← Calls /get_progress, updates stats UI
    init()              ← Runs on page load (loads timetable, recommendation, progress)
  </script>
</body>
```

#### CSS Design System

All colors and design tokens are defined as CSS variables:

```css
--primary:    #6c63ff   /* Purple — main action color */
--secondary:  #f093fb   /* Pink — secondary buttons */
--accent:     #4facfe   /* Blue — document/upload actions */
--success:    #00d084   /* Green — save/confirm actions */
--bg:         #0f0e17   /* Deep dark background */
--card:       rgba(255,255,255,0.04)  /* Glass card background */
--text:       #e8e6f0   /* Main text color */
--text-muted: #9692b0   /* Secondary/label text */
```

---

## 7. API Endpoints Reference

### `GET /`
Returns the main HTML page.

---

### `POST /chat`
**Body:** `{ "question": "What is Newton's second law?", "history": [{ "role": "user"|"ai", "text": "..." }] }`  
**Returns:** `{ "response": "Newton's second law states F = ma..." }`  
Uses Gemini AI first; falls back to SerpAPI Google Search if Gemini is unavailable.

---

### `POST /chat_with_pdf`
**Body:** `{ "question": "Summarize chapter 3", "context": "<extracted pdf text>", "doc_name": "notes.pdf", "history": [] }`
**Returns:** `{ "response": "Chapter 3 covers... (Page 12)", "context_mode": "full" }`
Gemini answers from the document, citing pages, and clearly labels any extra general knowledge.

---

### `POST /upload_pdf`
**Body:** `multipart/form-data` with a `file` field containing the PDF  
**Returns:** `{ "message": "PDF uploaded successfully!", "filename": "notes.pdf" }`

---

### `POST /extract_text`
**Body:** `multipart/form-data` with a `file` field  
**Returns:** `{ "text": "[Page 1]\n...", "stats": { "pages": 21, "words": 5245, "characters": 32169, "mode": "full" } }`

---

### `POST /summarize`
**Body:** `{ "text": "Long academic text here...", "mode": "detailed" | "key_points" | "exam_notes" | "brief" }`
**Returns:** `{ "summary": "<Markdown summary>", "mode": "detailed" }`
Detailed summaries scale with the document (≈18% of its length, 300–3500 words).

---

### `GET /get_timetable`
**Returns:** Full timetable JSON, e.g.:
```json
{
  "Monday": { "08:00": "Mathematics", "10:00": "Physics" },
  "Wednesday": { "14:00": "Chemistry" }
}
```

---

### `POST /save_timetable`
**Body:** Full timetable JSON (same structure as above)  
**Returns:** `{ "message": "Timetable saved successfully!" }`

---

### `GET /get_recommendation`
**Returns:**
```json
{
  "recommendation": "Physics",
  "day": "Monday",
  "time": "10:00",
  "message": "📚 Study Physics today at 10:00 (in 32 min)"
}
```

---

### `POST /generate_plan`
**Body:**
```json
{
  "exam_name": "Semester Finals", "exam_date": "2026-11-20",   // or "days_left": 14
  "daily_hours": 4, "weekend_hours": 6, "peak_time": "morning",
  "window_start": "08:00", "window_end": "22:00",
  "session_minutes": 50, "break_minutes": 10, "light_day": "Sunday",
  "respect_timetable": true, "ai_topics": true,
  "subjects": [
    { "name": "Maths", "priority": 5, "difficulty": 4, "confidence": 2,
      "topics": "Limits; Derivatives; Integrals", "exam_date": null, "hours": null }
  ]
}
```
**Returns:** the structured plan (see `routine_planner.py`).

### `POST /get_routine` (legacy)
**Body:** `{ "days_left": 7, "topics": ["Maths", "Physics", "Chemistry"] }`
**Returns:** `{ "routine": ["📅 Thu, 05 Nov 2026 → 08:00 - 08:50 Maths (...) | ...", ...], "plan": {...} }`

---

### `GET /get_progress`
**Returns:**
```json
{
  "study_time": "2h 30m",
  "documents": 3,
  "questions": 12,
  "streak": "5 days"
}
```

---

## 8. Setup and Installation

### Prerequisites
- Python 3.8 or higher
- pip (Python package manager)
- Internet connection (for Gemini AI and SerpAPI)

### Step 1: Clone / Download the Project
Download the project and navigate into it:
```
cd StudyBuddy-main
```

### Step 2: Create a Virtual Environment (Recommended)
```bash
python -m venv venv
```

Activate it:
- **Windows:** `venv\Scripts\activate`
- **Mac/Linux:** `source venv/bin/activate`

### Step 3: Install Dependencies
```bash
pip install -r requirements.txt
```

Full list of packages:

| Package | Install Command |
|---------|----------------|
| Flask | `pip install flask` |
| Google Gemini SDK | `pip install google-genai` |
| SerpAPI | `pip install google-search-results` |
| PyPDF2 | `pip install PyPDF2` |
| pyttsx3 | `pip install pyttsx3` |

### Step 4: Set Your API Keys
Copy `.env.example` to `.env` and fill in your keys (`.env` is git-ignored):
```
GEMINI_API_KEY=your_gemini_key_here
SERPAPI_API_KEY=your_serpapi_key_here
```
Optional: `GEMINI_MODEL` (default `gemini-3.5-flash`) and `GEMINI_FALLBACK_MODELS` let you switch models without touching code.
See [Section 11](#11-api-keys--where-to-get-them) for how to get these keys.

---

## 9. Running the App

```bash
python app.py
```

You will see output like:
```
 * Running on http://127.0.0.1:5000
 * Debug mode: on
```

Open your browser and go to:
```
http://127.0.0.1:5000
```

The app is now running locally. Keep the terminal open while you use the app.

---

## 10. How to Use Each Feature

### 10.1 Chat Tab

This is the default tab when you open the app.

**General Chat:**
1. Type any study question in the input box at the bottom
2. Press **Enter** (or click the send button)
3. The AI reply appears as a chat bubble
4. Use **Shift+Enter** to add a new line without sending

**Chat with a PDF:**
1. First go to the **Documents tab** and upload + extract a PDF
2. Come back to the **Chat tab**
3. A toggle bar will appear at the top showing your PDF's name
4. Toggle the switch to **ON** (PDF Mode ON)
5. Now every question you type will be answered based on your PDF's content

**Quick Actions (right sidebar):**
- **Upload & Extract PDF** — jumps to Documents tab
- **Summarize Last Answer** — asks AI to summarize its own last response
- **Read Aloud** — speaks the last AI response using your browser's TTS
- **Download Chat** — downloads the full conversation as a `.txt` file
- **Clear Chat** — wipes the chat history

**Today's Recommendation (right sidebar):**  
Shows which subject you should be studying right now — from today's study plan if you have one, otherwise from your timetable.

AI answers are rendered as formatted Markdown and are **complete and detailed** (follow-up questions keep the conversation context).

---

### 10.2 Documents Tab

**Uploading a PDF:**
1. Click the **upload zone** (or drag & drop your PDF onto it)
2. The filename appears at the bottom of the zone
3. Click **Upload PDF** to save it to the server

**Extracting Text:**
1. After selecting a PDF, click **Extract Text**
2. The extracted text appears in the scrollable box below
3. This text is also stored in the browser's memory for PDF chat

**Summarizing:**
1. After extracting, pick a **Summary style** (Detailed, Key points, Exam notes, Brief)
2. Click **Summarize** — the whole document is read (huge documents are summarised section by section, then merged)
3. The formatted summary is shown; use **Show extracted text** to go back, or **Download summary** (`.md`)

**Other actions:**
- **Read Aloud** — reads the summary (if shown) or the extracted text aloud
- **Download** — downloads the raw extracted text as a `.txt` file
- **Chat with PDF** — instantly switches to Chat tab with PDF mode turned ON

---

### 10.3 Timetable Tab

The timetable is a visual **Mon–Sun grid with time slots from 6 AM to 10 PM**.

**Adding a Subject:**
1. Click any cell (e.g. Monday at 09:00)
2. A modal popup appears
3. Type the subject name (e.g. "Mathematics")
4. Press Enter or click **Save**
5. The cell turns purple to show it has a subject

**Editing / Clearing a Cell:**
- Click the cell again → the modal opens with the current value
- Edit the text and save, OR click **Clear** to remove the subject

**Current Slot Highlighting:**
- The cell matching the current day + hour is highlighted in **green** automatically

**Saving the Timetable:**
- Click **Save Timetable** — this POSTs your timetable to the Flask server
- It is saved to `timetable.json` and persists even if you refresh the page
- The recommendation engine uses this saved timetable

**Clearing All:**
- Click **Clear All** to reset the entire grid (does not auto-save)

---

### 10.4 Study Plan Tab

**Generating a Smart Plan:**
1. Enter the **exam date** (or days until the exam), your weekday/weekend **study hours**, **best focus time**, study window, session length and an optional **light day**
2. Add each **subject** with its **priority** (exam weightage), **difficulty**, and your **confidence**. Optionally: its own exam date (if earlier), estimated hours, and topics in study order — or click **AI: suggest topics**
3. Keep **Avoid my weekly timetable commitments** ticked so classes in your timetable are never double-booked
4. Click **Generate Smart Plan**

**What you get:**
- Stats (study days, total hours, sessions, spaced reviews, mock tests) and a **time-allocation chart** with reasons
- **Insights & warnings** (e.g. "Maths gets 45% — high priority, low confidence", or "your estimates exceed the available time")
- A day-by-day, **time-blocked** schedule: Learn / Revise / Review / Drill / Mock-test sessions with exact times and topics
- Click a session to mark it **done** ✓
- **Add next 7 days to Timetable**, **Export to calendar (.ics)**, or **Download (.txt)**

**Get Recommendation:**
The right sidebar shows which session to study **right now**, taken from the plan (or your timetable).

---

### 10.5 Progress Tab

Displays 4 live statistics pulled from `progress_db.json`:

| Stat | What it tracks |
|------|---------------|
| ⏱️ Study Time | Total study time logged |
| 📄 Documents | Number of PDFs uploaded |
| ❓ Questions | Number of questions asked to the AI |
| 🔥 Streak | Consecutive study days |

Click **Refresh Stats** to pull the latest data from the server.

> **Note:** Everything is automatic. Study time counts minutes while the app is open and you are active (no idle time); the streak counts consecutive days with any activity.

---

## 11. API Keys — Where to Get Them

### Google Gemini API Key
1. Go to [https://aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey)
2. Sign in with your Google account
3. Click **Create API Key**
4. Copy the key and put it in `.env` as `GEMINI_API_KEY=...`

The free tier provides generous usage limits suitable for personal study use.

### SerpAPI Key
1. Go to [https://serpapi.com](https://serpapi.com)
2. Sign up for a free account
3. Go to your Dashboard → API Key
4. Copy the key and put it in `.env` as `SERPAPI_API_KEY=...`

The free tier gives 100 searches per month.

> SerpAPI is used as a **fallback only** — if Gemini is working, SerpAPI is not called.

---

## 12. Data Storage

StudyBuddy stores data in two plain JSON files on your computer. **No database, no cloud, no accounts required.**

### `progress_db.json`
Auto-created on first run. Structure:
```json
{
  "user_id_1": {
    "study_time": "2h 5m",
    "study_minutes": 125,
    "documents": 3,
    "questions": 12,
    "streak": "5 days",
    "active_days": ["2026-11-01", "2026-11-02"]
  }
}
```
You can manually edit this file to reset or adjust your stats.

### `study_plan.json`
The last generated smart plan (plus the form input, so it is restored when you reopen the app).

### `timetable.json`
Created when you click "Save Timetable". Structure:
```json
{
  "Monday": {
    "08:00": "Mathematics",
    "10:00": "Physics"
  },
  "Wednesday": {
    "14:00": "Chemistry",
    "16:00": "Biology"
  }
}
```

### `uploads/` folder
All uploaded PDFs are saved here. You can delete files from this folder manually to free up space.

---

## 13. Troubleshooting

### ❌ "ModuleNotFoundError: No module named 'flask'"
You haven't installed the dependencies. Run:
```bash
pip install -r requirements.txt
```

### ❌ "AI service is not configured" / AI errors
Your Gemini API key is missing or invalid. Check `GEMINI_API_KEY` in `.env`.
If you see `404 ... model is no longer available`, set a current model in `.env`, e.g. `GEMINI_MODEL=gemini-3.5-flash`.  
Get a valid key from [aistudio.google.com](https://aistudio.google.com/app/apikey).

### ❌ PDF extraction returns empty text
This happens with **scanned PDFs** (images of text). PyPDF2 can only extract text from text-based PDFs. Use a PDF with selectable text.

### ❌ "No timetable found" in recommendation
You haven't saved a timetable yet. Go to the **Timetable tab**, add some subjects, and click **Save Timetable**.

### ❌ The page loads but buttons don't work
Make sure Flask is still running in your terminal. If it crashed, restart with:
```bash
python app.py
```

### ❌ `SyntaxError` or `&&` error in PowerShell
On Windows PowerShell, use a semicolon instead of `&&`:
```powershell
cd "StudyBuddy-main"; python app.py
```

### ❌ Port 5000 already in use
Another process is using port 5000. Either kill it or change the port in `app.py`:
```python
app.run(debug=True, port=5001)
```
Then visit `http://127.0.0.1:5001`.

---

## 14. Future Improvements

Here are features that could be added to make StudyBuddy even better:

- [ ] **User Authentication** — Login system so multiple students can have separate progress/timetables
- [ ] **Pomodoro Timer** — Built-in 25/5 minute study-break timer
- [x] **Flashcard Generator** — "Exam notes" summary style includes flashcards and practice Q&A
- [ ] **Quiz Mode** — AI-generated MCQs from your uploaded PDF
- [ ] **Multi-PDF Support** — Chat with multiple documents at once
- [ ] **Push Notifications** — Browser notifications when a study session is about to start
- [x] **Study Time Tracker** — Auto-tracks active time spent using the app
- [ ] **PYQ Integration** — Upload previous year papers and auto-highlight repeated topics
- [ ] **Export to PDF** — Export study plan and timetable as a printable PDF
- [ ] **Mobile App** — React Native wrapper for iOS/Android

---

## 👨‍💻 Author

Built with ❤️ as an AI-powered study productivity tool. Powered by:
- **Google Gemini** (configurable model, default `gemini-3.5-flash`) for AI intelligence
- **Flask** for the web server
- **PyPDF2** for document processing

---

*Happy studying! 📚 Remember: consistency beats intensity.*
