from flask import Flask, render_template, request, jsonify
import os
import io
import re
import json
import logging
import datetime
import threading
from concurrent.futures import ThreadPoolExecutor

from werkzeug.utils import secure_filename
from google.genai.errors import APIError

try:  # load keys from a local .env file if python-dotenv is installed
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    from serpapi import GoogleSearch
except ImportError:  # SerpAPI is only an optional fallback
    GoogleSearch = None

# === HELPER MODULE IMPORTS ===
from ai_service import AIService, AIUnavailable, history_to_contents
from pdf_extraction import process_pdf, text_stats, build_context, split_sections, FULL_CONTEXT_CHARS
from routine_planner import build_study_plan, plan_to_text, PlanError, DAY_NAMES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("studybuddy")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, template_folder=os.path.join(BASE_DIR, "Templates"))

# =================== 🔑 CONFIGURATION & API KEYS ===================
# Keys are read from environment variables / the .env file (never hard-code them).
SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB uploads

ai = AIService(GEMINI_API_KEY)
if not ai.available:
    log.warning("Gemini is not available: %s", ai.error)

# =================== 📁 DATABASE FILES ===================
DB_FILE = os.path.join(BASE_DIR, "progress_db.json")
TIMETABLE_FILE = os.path.join(BASE_DIR, "timetable.json")
PLAN_FILE = os.path.join(BASE_DIR, "study_plan.json")
USER_ID = "user_id_1"
_db_lock = threading.Lock()


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json(path, data):
    """Atomic write: never leaves a half-written file behind."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    os.replace(tmp, path)


def load_progress_data():
    return _read_json(DB_FILE, {})


def save_progress_data(data):
    _write_json(DB_FILE, data)


def load_timetable():
    data = _read_json(TIMETABLE_FILE, {})
    return data if isinstance(data, dict) else {}


def save_timetable_data(data):
    _write_json(TIMETABLE_FILE, data)


# =================== 📊 PROGRESS HELPERS ===================
def _parse_study_time(text):
    m = re.match(r"\s*(\d+)h\s*(\d+)m", str(text or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else 0


def _streak(active_days):
    days = set(active_days or [])
    day = datetime.date.today()
    if day.isoformat() not in days:          # streak survives until the day ends
        day -= datetime.timedelta(days=1)
    n = 0
    while day.isoformat() in days:
        n += 1
        day -= datetime.timedelta(days=1)
    return n


def _user(db):
    u = db.setdefault(USER_ID, {})
    u.setdefault("documents", 0)
    u.setdefault("questions", 0)
    if "study_minutes" not in u:
        u["study_minutes"] = _parse_study_time(u.get("study_time"))
    u.setdefault("active_days", [])
    return u


def _public_progress(u):
    mins = int(u.get("study_minutes", 0))
    streak = _streak(u.get("active_days"))
    return {
        "study_time": f"{mins // 60}h {mins % 60}m",
        "study_minutes": mins,
        "documents": u.get("documents", 0),
        "questions": u.get("questions", 0),
        "streak": f"{streak} day{'s' if streak != 1 else ''}",
        "streak_days": streak,
    }


def update_progress(questions=0, documents=0, minutes=0):
    with _db_lock:
        db = load_progress_data()
        u = _user(db)
        u["questions"] = int(u.get("questions", 0)) + questions
        u["documents"] = int(u.get("documents", 0)) + documents
        u["study_minutes"] = int(u.get("study_minutes", 0)) + minutes
        today = datetime.date.today().isoformat()
        if today not in u["active_days"]:
            u["active_days"] = (u["active_days"] + [today])[-400:]
        u.update({k: v for k, v in _public_progress(u).items() if k in ("study_time", "streak")})
        save_progress_data(db)
        return _public_progress(u)


# =================== 🧠 PROMPTS ===================
CHAT_SYSTEM = """You are StudyBuddy, an expert and patient tutor for students.

Answer academic questions COMPLETELY and IN DEPTH - never give a one-line or truncated answer to a real question.
Format with Markdown:
- Begin with a direct 1-2 sentence answer.
- Then explain thoroughly using `##` headings and bullet points where useful: definitions, how/why it works,
  step-by-step reasoning or derivations, worked examples, real-world applications, and common mistakes.
- For programming questions give complete, runnable code in fenced code blocks and explain it.
- For maths show every step. Write formulas in plain text / Unicode (x², √, ∑, ∫, →) or inline code, NOT LaTeX.
- Use tables when comparing things.
- Finish with a short **Key takeaways** list.
Match length to intent: greetings or small talk get a short friendly reply; study questions get full, detailed answers.
Use the earlier conversation to understand follow-up questions."""

PDF_SYSTEM = """You are StudyBuddy, an expert tutor helping a student understand a document they uploaded.

Rules:
- Base the answer on the DOCUMENT. Be complete and detailed: cover EVERY relevant point the document makes about
  the question, explain it clearly, and include the definitions, steps, examples, data and lists it contains.
- Cite the pages you used, e.g. (Page 4), whenever [Page N] markers are present.
- If the document only partly answers the question, say so, answer what it covers, then add helpful general
  knowledge in a separate section titled "### Beyond the document".
- If the document does not cover the question at all, say that clearly first, then give a helpful general answer
  under "### Beyond the document".
- Use Markdown: headings, bullet lists, tables for comparisons, **bold** key terms. No LaTeX.
- Never stop mid-way. Finish with a short **Key takeaways** list."""

SUMMARY_SYSTEM = """You are an expert academic note-maker. You write accurate, faithful, well-organised study material
in Markdown. You never invent facts that are not in the source, and you never stop before the summary is complete.
Write formulas in plain text / Unicode, not LaTeX."""

SUMMARY_MODES = {
    "detailed": """Write a COMPREHENSIVE, DETAILED study summary of the text below - roughly {words} words (longer is fine
if the material needs it; do not drop important content). Use exactly this structure:

## Overview
What the text is about, its scope and purpose (one solid paragraph).

## Detailed Summary
Go through the material in its original order. For every major section/topic use a `###` heading and explain the key
ideas, arguments, processes, examples and results in full sentences.{pages}

## Key Concepts & Definitions
Bullet list - **Term**: clear explanation.

## Important Formulas, Facts & Figures
(Only if the text contains any.)

## Key Takeaways
5-10 bullets.

## Likely Exam Questions
5-8 questions this material could be examined on.""",

    "brief": """Write a clear, concise summary of the text below in 2 short paragraphs (about 150-250 words) that captures
the main idea, the most important points and the conclusion.""",

    "key_points": """Extract the KEY POINTS of the text below as a complete bullet-point list (typically 15-35 bullets),
grouped under `###` headings by topic in the original order. Every important idea, definition, fact, number and
conclusion must appear. Bold the key terms.{pages}""",

    "exam_notes": """Turn the text below into EXAM REVISION NOTES (roughly {words} words):

## Revision Notes
`###` heading per topic, with crisp bullet notes, definitions, formulas, step-by-step processes and mnemonics.{pages}

## Must-Remember Points
10-15 high-yield bullets.

## Flashcards
10-20 lines formatted as **Q:** … → **A:** …

## Practice Questions
5-10 exam-style questions, each followed by a model answer.""",
}


def _summary_prompt(mode, text, words_in_source, has_pages):
    target = int(max(300, min(3500, words_in_source * 0.18)))
    if mode == "exam_notes":
        target = int(max(500, min(4000, words_in_source * 0.22)))
    pages = " Mention page numbers like (Page N) for major sections." if has_pages else ""
    instructions = SUMMARY_MODES.get(mode, SUMMARY_MODES["detailed"]).format(words=target, pages=pages)
    return f"{instructions}\n\nTEXT:\n\"\"\"\n{text}\n\"\"\""


def _ai_error_response(key, e, status=500):
    if isinstance(e, AIUnavailable):
        return jsonify({key: "⚠️ AI service is not configured. Add GEMINI_API_KEY to your .env file."}), 503
    if isinstance(e, APIError):
        msg = getattr(e, "message", None) or str(e)
        code = getattr(e, "code", None)
        if code == 429:
            return jsonify({key: "⚠️ The AI is rate-limited right now. Please wait a few seconds and try again."}), 429
        return jsonify({key: f"⚠️ AI error: {msg}"}), status
    log.exception("Unexpected AI error")
    return jsonify({key: f"⚠️ Unexpected error: {e}"}), status


# =================== 🏠 BASE ROUTE ===================
@app.route("/")
def home():
    return render_template("index.html")


@app.errorhandler(413)
def too_large(_):
    return jsonify({"message": "File is too large (max 50 MB).", "error": "File is too large (max 50 MB)."}), 413


# =================== 📊 PROGRESS ROUTES ===================
@app.route("/get_progress", methods=["GET"])
def get_progress():
    with _db_lock:
        db = load_progress_data()
        return jsonify(_public_progress(_user(db)))


@app.route("/record_question", methods=["POST"])
def record_question():
    update_progress(questions=1)
    return jsonify({"message": "Question count updated."}), 200


@app.route("/record_document", methods=["POST"])
def record_document():
    update_progress(documents=1)
    return jsonify({"message": "Document count updated."}), 200


@app.route("/record_study_time", methods=["POST"])
def record_study_time():
    data = request.get_json(silent=True) or {}
    try:
        minutes = int(data.get("minutes", 1))
    except (TypeError, ValueError):
        minutes = 1
    minutes = max(0, min(minutes, 5))  # heartbeat: at most 5 minutes per call
    return jsonify(update_progress(minutes=minutes))


# =================== 💬 GENERAL CHAT ROUTE ===================
def _serp_fallback(question):
    if not (GoogleSearch and SERPAPI_API_KEY):
        return None
    results = GoogleSearch({"engine": "google", "q": question, "api_key": SERPAPI_API_KEY}).get_dict()
    parts = []
    box = results.get("answer_box") or {}
    for key in ("answer", "snippet", "result"):
        if box.get(key):
            parts.append(f"**{box[key]}**")
            break
    for r in (results.get("organic_results") or [])[:4]:
        if r.get("snippet"):
            parts.append(f"- {r['snippet']} ([{r.get('title', 'source')}]({r.get('link', '#')}))")
    if not parts:
        return None
    return "_AI is unavailable - here is what the web says:_\n\n" + "\n".join(parts)


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    user_question = str(data.get("question", "")).strip()
    if not user_question:
        return jsonify({"response": "No question received!"}), 400

    contents = history_to_contents(data.get("history"))
    contents.append({"role": "user", "parts": [{"text": user_question}]})

    error = None
    if ai.available:
        try:
            answer = ai.generate(contents, system=CHAT_SYSTEM)
            update_progress(questions=1)
            return jsonify({"response": answer})
        except Exception as e:
            error = e
            log.warning("Gemini chat failed, trying web fallback: %s", e)

    try:
        fallback = _serp_fallback(user_question)
        if fallback:
            update_progress(questions=1)
            return jsonify({"response": fallback})
    except Exception as e:
        log.warning("SerpAPI fallback failed: %s", e)
    return _ai_error_response("response", error or AIUnavailable(ai.error))


# =================== 📄 PDF CHAT ROUTE (Context-Aware) ===================
@app.route("/chat_with_pdf", methods=["POST"])
def chat_with_pdf():
    """Answers questions about the uploaded PDF using the full document (or the most relevant parts of it)."""
    data = request.get_json(silent=True) or {}
    user_question = str(data.get("question", "")).strip()
    pdf_context = str(data.get("context", ""))
    doc_name = str(data.get("doc_name", "the document"))[:120]

    if not user_question:
        return jsonify({"response": "No question received!"}), 400
    if not pdf_context.strip():
        return jsonify({"response": "No PDF content available. Please upload and extract a PDF first."}), 400

    context, mode = build_context(pdf_context, user_question)
    note = ("" if mode == "full" else
            "\n(The document is very long; the most relevant excerpts are shown, in reading order.)")

    contents = history_to_contents(data.get("history"))
    contents.append({"role": "user", "parts": [{"text":
        f"DOCUMENT: \"{doc_name}\"{note}\n<<<DOCUMENT START>>>\n{context}\n<<<DOCUMENT END>>>\n\n"
        f"STUDENT QUESTION: {user_question}\n\n"
        f"Give a complete, detailed answer based on the document."}]})

    try:
        answer = ai.generate(contents, system=PDF_SYSTEM)
        update_progress(questions=1)
        return jsonify({"response": answer, "context_mode": mode})
    except Exception as e:
        return _ai_error_response("response", e)


# =================== ⬆️ PDF UPLOAD ROUTE ===================
def _is_pdf(file):
    return file and file.filename and file.filename.lower().endswith(".pdf")


@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    if "file" not in request.files:
        return jsonify({"message": "No file uploaded!"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"message": "No selected file"}), 400
    if not _is_pdf(file):
        return jsonify({"message": "Only PDF files are supported."}), 400

    filename = secure_filename(file.filename) or "document.pdf"
    filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
    try:
        file.save(filepath)
        update_progress(documents=1)
        return jsonify({"message": f'PDF "{filename}" uploaded successfully!', "filename": filename})
    except Exception as e:
        return jsonify({"message": f"File save failed: {e}"}), 500


# =================== 📝 EXTRACT TEXT ROUTE ===================
@app.route("/extract_text", methods=["POST"])
def extract_text():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files["file"]
    if not _is_pdf(file):
        return jsonify({"error": "Only PDF files are supported."}), 400
    try:
        text = process_pdf(io.BytesIO(file.read()))
    except Exception as e:
        return jsonify({"error": f"PDF extraction error: {e}"}), 500
    if not text.strip():
        return jsonify({"error": "No selectable text found. This looks like a scanned/image PDF - "
                                 "run it through OCR first."}), 422
    stats = text_stats(text)
    stats["mode"] = "full" if len(text) <= FULL_CONTEXT_CHARS else "retrieval"
    return jsonify({"text": text, "stats": stats})


# =================== 📑 SUMMARIZE ROUTE ===================
@app.route("/summarize", methods=["POST"])
def summarize():
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    mode = data.get("mode", "detailed")
    if mode not in SUMMARY_MODES:
        mode = "detailed"
    if not text:
        return jsonify({"summary": "No text provided!"}), 400
    if not ai.available:
        return _ai_error_response("summary", AIUnavailable(ai.error))

    words = len(text.split())
    has_pages = "[Page " in text
    try:
        if len(text) <= FULL_CONTEXT_CHARS:
            summary = ai.generate(_summary_prompt(mode, text, words, has_pages), system=SUMMARY_SYSTEM)
        else:
            # Map-reduce for very large documents: detailed notes per section, then one combined summary.
            sections = split_sections(text, 150_000)

            def notes_for(idx_section):
                idx, section = idx_section
                prompt = (f"These are part {idx + 1} of {len(sections)} of a long document. Write detailed, faithful "
                          f"study notes covering EVERY topic in this part (headings + bullets, keep page numbers).\n\n"
                          f"TEXT:\n\"\"\"\n{section}\n\"\"\"")
                return ai.generate(prompt, system=SUMMARY_SYSTEM, thinking=False)

            with ThreadPoolExecutor(max_workers=4) as pool:
                notes = list(pool.map(notes_for, enumerate(sections)))
            combined = "\n\n".join(f"--- PART {i + 1} NOTES ---\n{n}" for i, n in enumerate(notes))
            summary = ai.generate(
                _summary_prompt(mode, combined, words, has_pages)
                + "\n\n(The text above is a set of section notes covering the whole document - merge them into one "
                  "coherent result without losing details.)",
                system=SUMMARY_SYSTEM,
            )
        return jsonify({"summary": summary, "mode": mode})
    except Exception as e:
        return _ai_error_response("summary", e)


# =================== 📅 TIMETABLE ROUTES ===================
@app.route("/get_timetable", methods=["GET"])
def get_timetable():
    return jsonify(load_timetable())


@app.route("/save_timetable", methods=["POST"])
def save_timetable():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"message": "No timetable data received"}), 400
    clean = {}
    for day, slots in data.items():
        if day not in DAY_NAMES or not isinstance(slots, dict):
            continue
        for time_slot, subject in slots.items():
            if re.fullmatch(r"\d{2}:\d{2}", str(time_slot)) and str(subject).strip():
                clean.setdefault(day, {})[time_slot] = str(subject).strip()[:80]
    try:
        save_timetable_data(clean)
        return jsonify({"message": "Timetable saved successfully!"})
    except Exception as e:
        return jsonify({"message": f"Failed to save timetable: {e}"}), 500


# =================== 🔔 SMART RECOMMENDATION ROUTE ===================
def _in(minutes):
    return f"in {minutes} min" if minutes < 60 else f"in {minutes // 60}h {minutes % 60}m"


def _plan_recommendation(now):
    plan = _read_json(PLAN_FILE, {})
    days = plan.get("days") or []
    today = now.date().isoformat()
    now_hm = now.strftime("%H:%M")
    for d in days:
        if d["date"] < today or not d.get("sessions"):
            continue
        sessions = d["sessions"]
        if d["date"] == today:
            for s in sessions:
                if s["start"] <= now_hm < s["end"]:
                    return {
                        "recommendation": s["subject"], "day": d["weekday"], "time": s["start"],
                        "detail": s.get("label", ""), "source": "plan",
                        "message": f"▶ Now: {s['subject']} until {s['end']} - {s.get('label', '')}".rstrip(" -"),
                    }
            for s in sessions:
                if s["start"] > now_hm:
                    h, m = map(int, s["start"].split(":"))
                    mins = h * 60 + m - (now.hour * 60 + now.minute)
                    return {
                        "recommendation": s["subject"], "day": d["weekday"], "time": s["start"],
                        "detail": s.get("label", ""), "source": "plan",
                        "message": f"📚 Next: {s['subject']} at {s['start']} ({_in(mins)}) - {s.get('label', '')}".rstrip(" -"),
                    }
            continue
        s = sessions[0]
        return {
            "recommendation": s["subject"], "day": d["weekday"], "time": s["start"],
            "detail": s.get("label", ""), "source": "plan",
            "message": f"✅ Today's plan is done! Next: {s['subject']} on {d['weekday']} at {s['start']}",
        }
    return None


def _timetable_recommendation(now, timetable):
    day_name = now.strftime("%A")
    now_min = now.hour * 60 + now.minute
    for time_slot, subject in sorted((timetable.get(day_name) or {}).items()):
        h, m = map(int, time_slot.split(":"))
        start = h * 60 + m
        if start <= now_min < start + 60:
            return {"recommendation": subject, "day": day_name, "time": time_slot, "source": "timetable",
                    "message": f"▶ Now: {subject} (started at {time_slot})"}
        if start > now_min:
            return {"recommendation": subject, "day": day_name, "time": time_slot, "source": "timetable",
                    "message": f"📚 Study {subject} today at {time_slot} ({_in(start - now_min)})"}
    for i in range(1, 8):
        next_day = (now + datetime.timedelta(days=i)).strftime("%A")
        if timetable.get(next_day):
            time_slot, subject = sorted(timetable[next_day].items())[0]
            prefix = "All done for today! " if timetable.get(day_name) else "Nothing scheduled today. "
            return {"recommendation": subject, "day": next_day, "time": time_slot, "source": "timetable",
                    "message": f"{prefix}Next: {subject} on {next_day} at {time_slot} 🎉"}
    return None


@app.route("/get_recommendation", methods=["GET"])
def get_recommendation():
    """Next subject to study: uses today's smart study plan first, then the weekly timetable."""
    now = datetime.datetime.now()
    rec = _plan_recommendation(now)
    if rec:
        return jsonify(rec)
    timetable = load_timetable()
    if not timetable:
        return jsonify({"recommendation": None,
                        "message": "No timetable or study plan yet. Create one to get recommendations!"})
    rec = _timetable_recommendation(now, timetable)
    if rec:
        return jsonify(rec)
    return jsonify({"recommendation": None, "message": "No upcoming subjects found in your timetable."})


# =================== 🗓️ SMART STUDY PLAN ROUTES ===================
TOPIC_PROMPT = """A student is preparing for: {exam}.
For each subject below, list 5-10 core sub-topics in the order they should be studied (foundations first,
advanced last). Keep each topic name short (max 6 words).
Subjects: {subjects}
Return ONLY a JSON object mapping each subject name exactly as given to an array of topic strings."""


def _suggest_topics(names, exam):
    result = ai.generate_json(TOPIC_PROMPT.format(exam=exam or "an upcoming exam", subjects=json.dumps(names)))
    out = {}
    if isinstance(result, dict):
        lower = {k.lower().strip(): v for k, v in result.items()}
        for n in names:
            topics = result.get(n) or lower.get(n.lower().strip())
            if isinstance(topics, list):
                out[n] = [str(t).strip()[:60] for t in topics if str(t).strip()][:12]
    return out


@app.route("/suggest_topics", methods=["POST"])
def suggest_topics():
    data = request.get_json(silent=True) or {}
    names = [str(n).strip() for n in data.get("subjects", []) if str(n).strip()][:25]
    if not names:
        return jsonify({"error": "No subjects given."}), 400
    try:
        return jsonify({"topics": _suggest_topics(names, data.get("exam"))})
    except Exception as e:
        return _ai_error_response("error", e)


def _busy_from_timetable():
    """Existing timetable entries are fixed commitments (entries created from a plan start with 📖)."""
    busy = {}
    for day, slots in load_timetable().items():
        hours = [t for t, v in (slots or {}).items() if not str(v).startswith("📖")]
        if hours:
            busy[day] = hours
    return busy


@app.route("/generate_plan", methods=["POST"])
def generate_plan():
    data = request.get_json(silent=True) or {}
    warnings = []
    subjects = data.get("subjects") or []

    if data.get("ai_topics") and ai.available:
        missing = [s["name"] for s in subjects if isinstance(s, dict) and s.get("name") and not s.get("topics")]
        if missing:
            try:
                topics = _suggest_topics(missing, data.get("exam_name"))
                for s in subjects:
                    if isinstance(s, dict) and s.get("name") in topics and not s.get("topics"):
                        s["topics"] = topics[s["name"]]
                        s["ai_topics"] = True
            except Exception as e:
                warnings.append(f"AI topic breakdown failed ({e}); generic study stages were used instead.")

    if data.get("respect_timetable", True):
        data["busy"] = _busy_from_timetable()

    try:
        plan = build_study_plan(data)
    except PlanError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        log.exception("Plan generation failed")
        return jsonify({"error": f"Could not generate plan: {e}"}), 500

    plan["warnings"] = warnings + plan["warnings"]
    plan["exam_name"] = str(data.get("exam_name", "")).strip()[:80]
    plan["generated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    plan["input"] = {k: v for k, v in data.items() if k != "busy"}
    plan["input"]["subjects"] = subjects
    try:
        _write_json(PLAN_FILE, plan)
    except Exception as e:
        log.warning("Could not save plan: %s", e)
    return jsonify(plan)


@app.route("/get_plan", methods=["GET"])
def get_plan():
    return jsonify(_read_json(PLAN_FILE, {}))


@app.route("/get_routine", methods=["POST"])
def get_routine():
    """Legacy endpoint: returns the smart plan as one text line per day."""
    data = request.get_json(silent=True) or {}
    try:
        days_left = int(data.get("days_left", 0))
    except (TypeError, ValueError):
        return jsonify({"routine": [], "error": "Invalid number of days."}), 400
    topics = data.get("topics", [])
    if days_left <= 0 or not topics:
        return jsonify({"routine": [], "error": "Provide valid days and topics."}), 400
    try:
        plan = build_study_plan({"days_left": days_left, "subjects": topics})
    except PlanError as e:
        return jsonify({"routine": [], "error": str(e)}), 400
    return jsonify({"routine": plan_to_text(plan), "plan": plan})


# =================== MAIN EXECUTION ===================
if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "1") == "1")
